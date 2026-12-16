"""Synthetic workbook rows only. No enterprise data or scheduling engine."""

from datetime import timedelta
from decimal import Decimal
import json

import pytest

from experiments.linyi_service import historical_check as hc
from experiments.linyi_service import history


VEHICLE = dict(mm=[17500, 2450, 3000], door_mm=[2400, 2900],
               limit_mm3=120_000_000_000, payload_g=40_000_000)
STOP = "L01-P01"
BEFORE = history.PRIOR_CUTOFF - timedelta(microseconds=1)


def _batch(**overrides):
    return dict.fromkeys(history.CAR_MONEY) | dict(
        发车部门="sensitive-department", 到达部门="sensitive-destination", 发车时间=history.PRIOR_CUTOFF,
        到达时间=None, 任务号=None, 车长="17.500", 车辆来源="合同", 备注="sensitive-contact",
        总单数=3, 装车件数=24, 装车重量=40_000, 装车体积=120, 车牌号="sensitive-plate",
        司机="sensitive-driver",
    ) | overrides


def _run(monkeypatch, tables, *, goal=300000):
    inventory = {k: {"valid": len(v)} for k, v in tables.items()}
    cohort = [{"id": "private-ticket-id", "stop": STOP}]
    aliases = []

    def identity(pin, rows):
        assert rows is cohort
        for label in ("ops", "payload", "fit", "inventory", "index", "road_point_map"):
            pin(label, None)
        return inventory, {}, {}, {"sensitive-destination": STOP}

    def rows(pin, registry, hashes, source, key, fields):
        assert registry is inventory and key == "发车批次"
        pin("inc_" + source, None)
        return [(i, f"sensitive-{source}-{i}", {k: row[k] for k in fields})
                for i, row in enumerate(tables[source], 2)]

    monkeypatch.setattr(history, "_identity", identity)
    monkeypatch.setattr(history, "_rows", rows)
    public, private = hc.dual_proxy(lambda alias, *args: aliases.append(alias), cohort, VEHICLE, goal=goal)
    assert aliases == ["physical_" + x for x in (
        "ops", "payload", "fit", "inventory", "index", "road_point_map", "F09", "F10",
    )]
    assert "sensitive" not in json.dumps((public, private), allow_nan=False, ensure_ascii=False)
    for identifier in (STOP, "private-ticket-id", "B001", "F09:2", "F10:2"):
        assert identifier not in json.dumps(public, ensure_ascii=False)
    return public, private["batches"]


def test_threshold_intersections_group_scope_and_controlled_rows(monkeypatch):
    public, batches = _run(monkeypatch, {
        "F09": [_batch(发车时间=BEFORE, 任务号="sensitive-shared-task", 装车体积=125,
                       总运费=5000, 运费="4999.99", 单车毛利=3000, 车费合计=2000)],
        "F10": [
            _batch(到达部门="sensitive-other-point", 装车重量=41000, 总运费="5000.01", 运费="5000.02",
                   单车毛利=3500, 车费合计=2000),
            _batch(发车时间=BEFORE, 车长="13", 任务号="sensitive-shared-task", 总运费=7000,
                   运费=7000, 单车毛利=3100),
            _batch(发车时间=None, 车长="", 总运费=3000, 单车毛利=2999, 车费合计=0),
            _batch(到达部门="sensitive-other-point", 车长="9.6", 总运费=90, 运费=90,
                   单车毛利=-10, 车费合计=100),
        ],
    })
    groups = public["groups"]
    assert {k: v["n"] for k, v in groups.items()} == dict(
        all=5, prior=2, matched=3, matched_prior=2, registered_17_5=2,
        registered_17_5_prior=1, other_length=2, unknown_length=1,
    )
    assert public["scope"]["cohort_stop_count"] == 1
    assert public["tasks"] == dict(with_task=2, distinct_tasks=1, multi_tasks=1, multi_batches=2,
                                   missing_fee_with_priced_sibling=1)
    summary = groups["all"]
    assert summary["amounts"] == dict(
        total_freight_less_fee=dict(n=4, pass_count=3, below_count=1, unknown=1),
        freight_less_fee=dict(n=3, pass_count=1, below_count=2, unknown=2),
        registered_margin=dict(n=5, pass_count=3, below_count=2, unknown=0),
    )
    assert summary["pairwise"]["total_freight_less_fee__registered_margin"] == dict(
        n=4, both_pass=2, left_only=1, right_only=0, neither_pass=1, threshold_agree=3, amount_equal=2,
    )
    assert summary["pairwise"]["freight_less_fee__registered_margin"] == dict(
        n=3, both_pass=1, left_only=0, right_only=1, neither_pass=1, threshold_agree=2, amount_equal=1,
    )
    assert summary["all_three"] == dict(n=3, unknown=2, all_pass=1, all_below=1, mixed=1,
                                        threshold_agree=2, amount_equal=1)
    assert batches["B001"] == dict(
        row="F09:2", departed_before_cutoff=True, registered_17_5=True, matched_point=True,
        threshold=dict(total_freight_less_fee=True, freight_less_fee=False, registered_margin=True),
        volume_relation="exceeds", weight_relation="within",
    )
    assert batches["B002"]["row"] == "F10:2"
    assert batches["B002"]["volume_relation"] == "within"
    assert batches["B002"]["weight_relation"] == "exceeds"
    assert batches["B002"]["departed_before_cutoff"] is False
    assert batches["B003"]["threshold"] == dict(total_freight_less_fee=None, freight_less_fee=None,
                                                registered_margin=True)
    assert batches["B003"]["registered_17_5"] is False
    assert batches["B004"]["departed_before_cutoff"] is None
    assert batches["B004"]["registered_17_5"] is None
    assert batches["B004"]["volume_relation"] is None

    load = public["nominal_17_5"]
    assert load["n"] == load["either_exceeds"] == 2
    assert load["within_both"] == load["combined_unknown"] == load["any_quantity_unknown"] == 0
    assert load["volume_m3"] == dict(within=1, exceeds=1, unknown=0, observed_excess_total="5")
    assert load["weight_kg"] == dict(within=1, exceeds=1, unknown=0, observed_excess_total="1000")


def test_nominal_joint_state_preserves_unknown_quantity_and_exact_excess():
    result = hc._nominal_summary([
        (None, Decimal("0.002")), (Decimal("-3.1"), None), (Decimal(0), Decimal(0)), (None, None),
    ], VEHICLE)
    assert result["either_exceeds"] == result["within_both"] == 1
    assert result["combined_unknown"] == 2 and result["any_quantity_unknown"] == 3
    assert result["volume_m3"] == dict(within=2, exceeds=0, unknown=2, observed_excess_total="0")
    assert result["weight_kg"] == dict(within=1, exceeds=1, unknown=2, observed_excess_total="0.002")
    empty = hc._nominal_summary([], VEHICLE)
    assert empty["volume_m3"]["observed_excess_total"] is None
    assert empty["weight_kg"]["observed_excess_total"] is None


def test_goal_can_be_set_in_exact_fen(monkeypatch):
    public, batches = _run(monkeypatch, {
        "F09": [], "F10": [_batch(总运费="3000.01", 运费=3000, 单车毛利=None, 车费合计=0)],
    }, goal=300001)
    assert public["scope"]["goal_fen"] == 300001
    assert batches["B001"]["threshold"] == dict(total_freight_less_fee=True, freight_less_fee=False,
                                                registered_margin=None)
    with pytest.raises(ValueError, match="正整数分"):
        hc.dual_proxy(None, [], VEHICLE, goal=True)
    with pytest.raises(ValueError, match="冻结"):
        hc.dual_proxy(None, [], dict(VEHICLE, payload_g=0))
