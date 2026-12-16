"""仅使用构造数据检查历史参照的分母、保密与异常路径。"""
from datetime import datetime, timedelta
import json

import pytest

from experiments.linyi_calibration import history


def test_full_margin_and_common_denominators():
    loads = {k: [(1, 2, 3)] for k in range(4)}
    registered = {i: (*money, 2, 3, 4, 2) for i, money in enumerate([
        (100, 3100, 2999.99), (100, 3099.99, 3000), (None, 3100, 3100), (0, 0, None)])}
    original = history.trips._summarize(loads, registered)["money"]
    result = history._money(original, registered)
    assert (result["reported_n"], result["reported_ge"]) == (3, 2)
    assert result["common_denominator_batches"] == result["missing_either_measure_batches"] == 2
    assert result["reported_ge_common"] == result["difference_ge_common"] == 1
    assert result["at_or_above_threshold_common_batches"]["both_ge"] == 0
    assert result["field_coverage_batches"]["N_transport_fee"]["zero"] == 1
    with pytest.raises(ValueError, match="共同分母"):
        history._money(dict(original, common_denominator_batches=3), registered)


def test_build_only_returns_aggregates_and_rechecks_archive(monkeypatch):
    clock = history.timing
    start = datetime(2025, 7, 1)
    end = start + timedelta(hours=48)
    key, stop = "private-batch", "private-end"
    points = {stop: "L01-P01", "private-other": "L01-P02", "private-last": "L02-P01"}
    tickets = [
        clock.Waybill(key, stop, start, start),
        clock.Waybill(key, stop, start-timedelta(seconds=1), start),
        clock.Waybill(key, stop, end+timedelta(seconds=1), start),
        clock.Waybill(key, stop, start, None),
        clock.Waybill(key, "private-other", start, end),
    ]
    departures = [clock.Departure(3, key, stop, end)]
    loads = history.trips._linked_loads([(t.destination, t.batch_key, 1, 2, 3) for t in tickets], departures)
    registered = {3: (100, 200, 3000, 10, 30, 40, 8)}
    counts = {"F01": len(tickets)}
    baseline = dict(clock._summarize(tickets, departures), scope="test", opened_days=1,
                    cohort_waybills_by_source=counts)
    batch = dict(history.trips._summarize(loads, registered), scope="test", cohort_waybills=len(tickets))
    monkeypatch.setattr(history, "_archive", lambda: (baseline, batch, {}))
    monkeypatch.setattr(history, "_inputs", lambda pins: ({}, {}, points))
    monkeypatch.setattr(history, "_read", lambda *args: (tickets, counts, departures, loads, registered))
    result = history.build()
    assert "private" not in json.dumps(result, allow_nan=False)
    assert result["network"] == dict(candidate=dict(stops=3, lanes=2), cohort=dict(stops=2, lanes=1),
                                     linked=dict(stops=1, lanes=1))
    assert result["linked_waybills"] == 4 and result["linked_f08_batches"] == 1
    assert result["raw"]["nonnegative"] == 3 and result["raw"]["reversed_interval"] == 1
    ordered = result["ordered"]
    assert ordered["nonnegative"] == 2 and ordered["within_48h"] == ordered["equal_to_48h"] == 1
    assert ordered["excluded_reversed_chain"] == ordered["unobserved"] == ordered["strictly_over_48h"] == 1
    assert result["verified_joint_rate"] is None and result["money"]["reported_ge"] == 1
    batch["linked_waybills"] = 5
    with pytest.raises(ValueError, match="封存"):
        history.build()


def test_hash_drift_rejected(tmp_path):
    path = tmp_path / "mock.json"
    path.write_bytes(b"{}")
    with pytest.raises(ValueError, match="哈希"):
        history._pinned(path, "0"*64)
