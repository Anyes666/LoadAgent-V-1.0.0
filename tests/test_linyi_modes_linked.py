"""历史交叉筛查只用构造票和登记行测试。"""
from datetime import datetime, timedelta
import json

import pytest

from experiments.linyi_modes import linked


START = datetime(2025, 7, 1)
END = START + timedelta(hours=48)
SECOND = timedelta(seconds=1)
GOOD = (START, START)


def _data(*groups):
    tickets, departures, registered = [], [], {}
    for i, (times, amounts) in enumerate(groups):
        key, destination = f"private-batch-{i}", "private-stop"
        departures.append(linked.timing.Departure(i, key, destination, END))
        tickets.extend(linked.timing.Waybill(key, destination, *t) for t in times)
        registered[i] = amounts
    tickets.append(linked.timing.Waybill(key, "private-mismatch", None, None))
    loads = linked.trips._linked_loads([(t.destination, t.batch_key, 1, 1.5, 0.1) for t in tickets], departures)
    return tickets, departures, loads, registered


PASS = (100, 3100, 3000, 5, 30000, 95.55, 4)


def test_registration_is_counted_once_and_caps_are_parallel():
    result = linked._aggregate(*_data(
        ([GOOD, (END, END)], PASS),
        ([GOOD], (0, 3000, 3000, 4, 40000, 128.625, 3)),
        ([GOOD], (0, 3000, 3000, 1, 2, 128.626, 1)),
    ))
    assert "private" not in json.dumps(result, allow_nan=False)
    loads = result["loads"]
    assert loads["waybills"] == dict(registered=8, linked=4, unlinked=4, linked_share=.5, unlinked_share=.5)
    assert loads["pieces"]["unlinked"] == 6
    assert loads["kg"]["unlinked"] == 69996
    assert loads["m3"]["unlinked"] == 352.401
    assert result["funnel"]["within_48h"]["passed"] == 3
    small, large = (result["capacity"][k] for k in ("13m", "17.5m"))
    assert small["entered"] == large["entered"] == 3
    assert (small["passed"], small["over_kg"], small["over_m3"]) == (1, 1, 2)
    assert (large["passed"], large["over_kg"], large["over_m3"]) == (2, 0, 1)


def test_missing_amounts_mixed_clocks_and_first_exclusion():
    result = linked._aggregate(*_data(
        ([GOOD], (0, 3000, 2999.99, *PASS[3:])),
        ([GOOD], (100, 3099.99, 3000, *PASS[3:])),
        ([GOOD], (None, 3100, 3000, *PASS[3:])),
        ([GOOD, (START, None)], PASS),
        ([GOOD, (START, START - SECOND)], PASS),
        ([GOOD, (START, END + SECOND)], PASS),
        ([GOOD, (START - SECOND, START)], PASS),
        ([GOOD, (None, START), (END + SECOND, None)], PASS),
    ))
    for gate, expected in zip(("reported", "difference", "ordered", "within_48h"),
                              [(8, 7, 0, 1), (7, 5, 1, 1), (5, 1, 1, 3), (1, 0, 0, 1)], strict=True):
        step = result["funnel"][gate]
        assert tuple(step[k] for k in ("entered", "passed", "unknown", "failed")) == expected
        assert step["all_pass"] + step["all_unknown"] + step["all_fail"] == 8
    assert result["ordered_and_within_48h"] == 3
    assert result["timely_by_margin"]["difference"] == dict(passed=1, unknown=1, failed=1)
    assert result["capacity"]["17.5m"]["entered"] == 0


@pytest.mark.parametrize("bad", [
    (1, 20, 20, 4), (5, 2.99, 20, 4), (5, 20, .19, 4), (5, 20, 20, 1),
    (5, 20, None, 4), (5, -1, 20, 4), (5.5, 20, 20, 4),
])
def test_other_batches_cannot_offset_invalid_loads(bad):
    with pytest.raises(ValueError, match="载量|整数"):
        linked._aggregate(*_data(([GOOD, GOOD], (*PASS[:3], *bad)), ([GOOD], PASS)))


def test_synthetic_frozen_denominators_and_drift(monkeypatch):
    groups = [([GOOD] * (19 if i < 10 else 18), (100, 3100, 3000, 21, 50, 10, 20)) for i in range(51)]
    tickets, departures, loads, registered = _data(*groups)
    tickets.extend([linked.timing.Waybill(None, None, None, None)] * (1769 - len(tickets)))
    counts = {"F01": len(tickets)}
    clock = dict(linked.timing._summarize(tickets, departures), scope="mock", cohort_waybills_by_source=counts)
    batch = dict(linked.trips._summarize(loads, registered), scope="mock", cohort_waybills=len(tickets))
    monkeypatch.setattr(linked.history, "_archive", lambda: (clock, batch, {"trip_manifest": "mock"}))
    monkeypatch.setattr(linked.history, "_inputs", lambda pins: ())
    monkeypatch.setattr(linked.history, "_read", lambda pins: (tickets, counts, departures, loads, registered))
    result = linked.build()
    assert result["capacity"]["13m"]["passed"] == 51
    assert result["verified_joint_rate"] is result["scan_to_exit_within_48h"] is None
    assert "private" not in json.dumps(result, allow_nan=False)
    batch["linked_waybills"] += 1
    with pytest.raises(ValueError, match="封存"):
        linked.build()
