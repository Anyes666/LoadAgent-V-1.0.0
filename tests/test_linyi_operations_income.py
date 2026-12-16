"""Synthetic accounting checks. Never open an enterprise file."""
import json

import pytest

from experiments.linyi_operations import income


def test_grouped_income_is_a_bound_without_pooling_across_destinations():
    rows = [{"合计运费": v, "stop": k} for k, v in zip("AAB", [100_000, 200_001, 299_999])]
    assert income._bounds(rows, None)["max_pass"] == 2
    assert income._bounds(rows, "stop") == {
        "groups": 2, "max_pass": 1, "below_groups": 1, "below_tickets": 1, "below_fen": 299_999,
    }
    with pytest.raises(ValueError, match="invalid gross"):
        income._bounds([{"合计运费": None}], None)


def test_threshold_counts_only_complete_triples_and_includes_equality():
    rows = [{"总运费": 400_000, "车费合计": fee, "单车毛利": gross}
            for fee, gross in [(100_000, 300_000), (100_000, -1), (100_001, 300_000),
                               (100_001, 299_999), (None, 0), (0, None)]]
    assert income._threshold(rows, "总运费") == {
        "n": 4, "pass_n": 2, "profit_pass_n": 2, "exact": 2,
        "cross": {"pass_pass": 1, "pass_fail": 1, "fail_pass": 1, "fail_fail": 1},
    }


def test_tickets_reconcile_without_exposing_identifiers_or_rounding(monkeypatch):
    raw = {k: "" for k in income.TICKET}
    raw.update(合计运费="40.01", 现付=10, 到付="30.01", 现返=2, 欠返=3, 送货费=5, 结算外转费=1,
               净运费="29.01", 结算干线费=41, 结算状态="未结算", 目的网点="private-destination")
    extra = dict(raw, 合计运费="40.015", 到付="30.015", 净运费="29.015")
    monkeypatch.setattr(income, "_rows", lambda *a: [(2, "private-key", raw), (3, "extra", extra)])
    refs = {2: {"ticket": "C0001"}}
    tickets = {"C0001": dict(lane="L01", stop="L01-P01", kind="FORM")}
    fees = {"C0001": dict(freightFen=4001, netFreightFen=2901, reportedTicketFen=None, settledLineFen=4100)}
    args = (None, {"F11": {"valid": 2}}, {}, refs, tickets, fees)
    whole, rows, _ = income._tickets(*args)
    assert whole["subfen_rows"] == 1
    assert whole["payments"] == whole["net"] == {"n": 2, "exact": 2}
    sub = income._cohort_summary(rows)
    assert sub["margin"] == {"n": 0, "exact": 0}
    assert sub["amounts"]["代收运费"] == {"n": 0, "sum_fen": None}
    assert sub["line_gt_freight"] == sub["line_gt_net"] == 1
    assert "private" not in json.dumps([rows, sub, whole])
    fees["C0001"]["freightFen"] = 4002
    with pytest.raises(ValueError, match="ledger mismatch"):
        income._tickets(*args)
    raw.update(合计运费="40.015")
    with pytest.raises(ValueError, match="精确"):
        income._tickets(*args)


def test_vehicle_reconciliation_cutoff_and_nullable_cost(monkeypatch):
    raw = {k: "" for k in income.CAR}
    raw.update(车长=13.75, 到达部门="private-destination", 车费合计=100, 现付车费=75, 现付油卡费=25,
               现付车费结算状态="已结算", 现付油卡费结算状态="未结算", 整车信息费=10,
               发车时间="2026-03-31 23:59:59", 到达时间="2026-04-01 00:00:00")
    missing = dict(raw, 车长="", 车费合计="", 现付车费="", 现付油卡费="", 发车时间="2026-04-01 00:00:00")
    records = {"F09": [(2, "private-batch", raw)], "F10": [(2, "private-other", missing)]}
    monkeypatch.setattr(income, "_rows", lambda pin, inventory, hashes, source, *args: records[source])
    args = (None, {k: {"valid": 1} for k in records}, {}, {"private-destination"})
    rows = income._vehicles(*args)
    summary = income._vehicle_summary(rows)
    assert summary["payments"] == {"n": 1, "exact": 1}
    assert summary["by_length"] == {"13.75": {"n": 1, "priced": 1}, "unknown": {"n": 1, "priced": 0}}
    assert summary["before_cutoff"]["departed_before"] == {"n": 1, "priced": 1}
    assert summary["before_cutoff"]["paired_before"] == {"n": 0, "priced": 0}
    assert rows[1]["车费合计"] is None
    assert "private" not in json.dumps([rows, summary])
    records["F10"] = records["F09"]
    with pytest.raises(ValueError, match="duplicate vehicle"):
        income._vehicles(*args)
