"""Synthetic vehicle registers and CHECK manifests only."""
from datetime import timedelta
import json

import pytest

from experiments.linyi_service import history, observed_scale as scale


VEHICLE = dict(mm=[17500, 2400, 3100], limit_mm3=120_000_000_000, payload_g=40_000_000)
STOP = "private-point"


def _batch(**overrides):
    return dict.fromkeys(history.CAR_MONEY) | dict(
        发车部门="private-origin", 到达部门="private-destination",
        发车时间=history.PRIOR_CUTOFF - timedelta(seconds=1), 到达时间=None, 任务号=None,
        车长="17.5", 车辆来源="合同", 备注="private-note", 车牌号="private-plate", 司机="private-driver",
        总单数=13, 装车件数=120, 装车重量=4500, 装车体积="23.75",
        总运费=5100, 运费=5000, 车费合计=2000, 单车毛利=3000,
    ) | overrides


def _ledger():
    orders, trips = [], []
    for i, amount in enumerate((299999, 300000, 300001)):
        key = f"private-trip-{i}"
        a, b = f"private-{i}-A", f"private-{i}-B"
        for side, oid, net in (("A", a, 100000), ("B", b, amount-100000)):
            orders.append(dict(id=oid, stop=STOP, trip=key, exit=100, side=side, pieces=2,
                               weightG=1250, declaredMm3=725_000_000, netFreightFen=net))
        account = dict(A=dict(n=1, netFreightFen=100000), B=dict(n=1, netFreightFen=amount-100000))
        trips.append(dict(id=key, orders=[a, b], stop=STOP, account=account,
                          grossG=5000, tareG=2500, declaredMm3=1_450_000_000))
    orders.append(dict(orders[0], id="private-held", exit=None, trip=None, netFreightFen=9876543))
    return dict(id="CHECK", branch="check", mix=True, orders=orders, trips=trips,
                summary=dict(n=7, shipped=6, trips=3))


def _run(monkeypatch, f09, f10):
    tables = dict(F09=f09, F10=f10)
    arm = _ledger()
    cohort = arm["orders"]
    aliases = []

    def identity(pin, group):
        assert cohort is group
        pin("ops", None, "digest", "source")
        return {k: dict(valid=len(v)) for k, v in tables.items()}, {}, {}, {"private-destination": STOP}

    def rows(pin, registry, hashes, source, key, fields):
        pin("inc_" + source, None)
        return [(i, f"private-{source}-{i}", {k: row[k] for k in fields})
                for i, row in enumerate(tables[source], 2)]

    monkeypatch.setattr(history, "_identity", identity)
    monkeypatch.setattr(history, "_rows", rows)
    out = scale.analyze(lambda *args: aliases.append(args), cohort, arm, VEHICLE)
    assert aliases[0] == ("scale_ops", None, "digest", "source")
    assert [a[0] for a in aliases] == ["scale_ops", "scale_F09", "scale_F10"]
    public = json.dumps(out, allow_nan=False, ensure_ascii=False)
    assert all(s not in public for s in ("private-", "B001", "9876543", "F09:2", "F10:2"))
    return out


def test_cross_export_repeats_and_missing_amounts(monkeypatch):
    out = _run(monkeypatch, [
        _batch(任务号="private-duplicate"), _batch(任务号="  ", 运费="4999.99"),
        _batch(任务号="private-one", 运费=None), _batch(任务号="private-two", 车费合计=0),
    ], [
        _batch(任务号="private-duplicate", 发车时间=history.PRIOR_CUTOFF, 车费合计=None),
        _batch(任务号="private-three", 到达部门="private-other", 单车毛利=None),
        _batch(发车时间=None), _batch(车费合计=None),
    ])
    h = out["history"]
    assert h["prior"] == 6 and h["prior_unpriced"] == h["departure_unknown"] == 1
    assert h["tasks"]["multi_batches"] == 2 and h["tasks"]["missing_fee_with_priced_sibling"] == 1
    priced = h["prior_priced"]
    assert (priced["n"], priced["three_known"], priced["three_unknown"], priced["three_pass"]) == (5, 3, 2, 2)
    assert priced["missing_task"] == priced["multi_task_batches"] == 1
    assert priced["typical"]["freight_fen"] == dict(n=4, unknown=1, median=500000)
    assert priced["typical"]["registered_margin_fen"] == dict(n=4, unknown=1, median=300000)
    assert h["matched_prior_priced"]["n"] == 4
    assert h["prior_priced_unique_task"]["n"] == 3
    assert h["matched_prior_priced_unique_task"]["n"] == 2
    assert h["prior_priced_all_pass"]["multi_task_batches"] == 1
    unique_pass = h["matched_prior_priced_unique_task_all_pass"]
    assert unique_pass["n"] == 1
    assert all(v == dict(n=1, unknown=0, median=None) for v in unique_pass["typical"].values())


def test_scale_units_threshold_and_manifest_boundaries(monkeypatch):
    out = _run(monkeypatch, [_batch(任务号=f"private-{i}") for i in range(3)], [])
    group = out["history"]["matched_prior_priced_unique_task_all_pass"]
    assert {k: x["median"] for k, x in group["typical"].items()} == dict(
        tickets=13, pieces=120, kg=4500, m3=23.75, total_freight_fen=510000, freight_fen=500000,
        registered_margin_fen=300000, fee_fen=200000)
    c = out["check"]
    assert (c["n"], c["cohort"], c["shipped"], c["excluded"]) == (3, 7, 6, 1)
    assert c["net_at_goal_before_cost"] == 2
    assert c["actual_margin_fen"] is c["actual_fee_fen"] is None
    assert {k: x["median"] for k, x in c["typical"].items()} == dict(
        tickets=2, pieces=4, kg=2.5, m3=1.45, net_freight_fen=300000)


def test_reject_duplicate_ticket_or_changed_net_revenue():
    arm = _ledger()
    arm["trips"][1]["orders"][0] = arm["trips"][0]["orders"][0]
    with pytest.raises(ValueError, match="重复"):
        scale._check(arm["orders"], arm)
    arm = _ledger()
    arm["trips"][0]["account"]["B"]["netFreightFen"] += 1
    with pytest.raises(ValueError, match="netFreightFen"):
        scale._check(arm["orders"], arm)
