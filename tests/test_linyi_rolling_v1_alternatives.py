"""Small artificial histories only. Tests never open the archived experiment."""
import json
from collections import Counter
from math import prod

import pytest

from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle
from experiments.linyi_rolling_v1 import alternatives as a


CLOCK = dict(step=14400, ready=1800, work=415, each=30, due=172800)
SCANS = [1234, 3456, 4567, 5678]
SMALL = Kind(10, 10, 15, 200, 0, 10**7)


def cargo(*kinds):
    types = {i: k for i, k in enumerate(dict.fromkeys(kinds), 1)}
    group = {k: i for i, k in types.items()}
    jobs = {i: {group[k]: 1} for i, k in enumerate(kinds, 1)}
    ledger = {i: (1, k.mass100, prod(k[:3])) for i, k in enumerate(kinds, 1)}
    return Case(Vehicle(60, 25, 30, 1259500), 2, types, jobs, ledger)


def event(sent, head=1, ready=4, slot=1):
    dock = slot * 14400 + 1845
    return dict(action="SEND", slot=slot, sent=sent, head=head, ready=ready, pending=0, budget=2,
                stats={"boxes": len(sent)}, dock=dock, exit=dock+415+30*len(sent))


def frame():
    return next(a._frames("xA", SCANS, [event([1, 2])], CLOCK))


def test_all_omissions_exclude_original_and_preserve_history():
    scans = SCANS + [12560, 13200]
    events = [event([1, 2, 4], ready=5), event([3, 5], head=3, ready=3, slot=2)]
    one, two = a._frames("xB", scans, events, CLOCK)
    assert a._pool(one) == [[1, 2, 3], [1, 3, 4]]
    assert two["ready"] == [3, 5, 6]
    assert a._pool(two) == [[3, 6]]
    with pytest.raises(ValueError, match="queue"):
        list(a._frames("xB", scans, [event([1, 4], ready=5)], CLOCK))


@pytest.mark.parametrize("first,third,reason", [
    (SMALL, SMALL, "PLACED"),
    (SMALL, SMALL._replace(mass100=1259301), "MASS"),
    (Kind(39, 20, 17, 100, 0, 0), Kind(39, 20, 17, 100, 0, 0), "FLOOR"),
    (Kind(60, 20, 25, 100, 0, 0), Kind(60, 20, 25, 100, 0, 0), "VOLUME"),
    (Kind(30, 25, 17, 100, 0, 0), Kind(50, 15, 17, 100, 0, 0), "NO_PACKING"),
])
def test_bounds_and_verified_positions(first, third, reason):
    case = cargo(first, SMALL, third, SMALL)
    f = frame()
    row = a._record(case, SCANS, CLOCK, f, [1, 3], {}, a.Budget())
    s = a._review_slot(case, SCANS, CLOCK, f, [row], {}, a.Budget())
    result = row["result"]
    assert result["reason"] == reason
    if reason == "PLACED":
        assert s["first_alternative"] == [1, 3]
        assert result["stats"]["cross"] == 1 and result["stats"]["floor"] == 100
        assert result["layout"][1][5] == 15
    else:
        assert s["status"] == "NO_ALTERNATIVE" and result["layout"] is None


def test_readiness_and_deadline_equality():
    f = frame()
    case = cargo(*([SMALL]*4))
    c = dict(CLOCK, due=f["exit"]-SCANS[0])
    assert a._timing(case, SCANS, c, f, [1, 3]) == 0
    with pytest.raises(ValueError, match="deadline"):
        a._timing(case, SCANS, dict(c, due=c["due"]-1), f, [1, 3])
    with pytest.raises(ValueError, match="ready"):
        a._timing(case, [0, 0, 12601, 12601], CLOCK, f, [1, 3])


def test_unknown_and_missing_are_not_negatives():
    assert a._classify(Counter(INFEASIBLE=10, NO_RECORD=1)) == "UNRESOLVED"
    assert a._classify(Counter(PLACED=1, UNRESOLVED=1)) == "HAS_ALTERNATIVE"
    case = cargo(Kind(30, 25, 17, 100, 0, 0), SMALL, Kind(50, 15, 17, 100, 0, 0), SMALL)
    # Deliberately disable rescue attempts for this synthetic example.
    budget = a.Budget(max_nodes=0, deterministic_limit=0)
    f = frame()
    row = a._record(case, SCANS, CLOCK, f, [1, 3], {}, budget)
    s = a._review_slot(case, SCANS, CLOCK, f, [row], {}, budget)
    assert s["status"] == "UNRESOLVED" and s["counts"]["INFEASIBLE"] == 0
    assert s["first_alternative"] is None
    with pytest.raises(ValueError, match="solver"):
        a._review_slot(case, SCANS, CLOCK, f, [row], {}, a.Budget())


def test_round_trip_checks_identity_order_and_coordinates(tmp_path, monkeypatch):
    f = next(a._frames("xA", SCANS, [event([1, 2, 3])], CLOCK))
    monkeypatch.setattr(a, "_history", lambda *_: ([f], {}, a.Budget()))
    monkeypatch.setattr(a, "_controls", lambda slots: None)
    inputs = {"xA": (cargo(*([SMALL]*4)), SCANS, 1)}
    summary = a.audit(inputs, CLOCK, tmp_path, lambda s: None)
    assert summary == a.verify(inputs, CLOCK, tmp_path)
    assert summary["positions"] == 2 and summary["checked_boxes"] == 6
    assert summary["slot_counts"]["HAS_ALTERNATIVE"] == 1
    assert summary["prior_slot_counts"]["UNRESOLVED"] == 1
    with pytest.raises(ValueError, match="empty"):
        a.audit(inputs, CLOCK, tmp_path, lambda s: None)
    p = tmp_path/"positions.jsonl"
    lines = p.read_text().splitlines(keepends=True)
    assert len(lines) == 2 and "scan" not in lines[0] and "dock" not in lines[0]
    for bad in ([lines[0]], [lines[1], lines[0]], [lines[0]]*2, lines+[lines[0]]):
        p.write_text("".join(bad))
        with pytest.raises(ValueError):
            a.verify(inputs, CLOCK, tmp_path)
    damaged = json.loads(lines[0])
    damaged["result"]["layout"][0][3] = 70
    p.write_text(json.dumps(damaged)+"\n"+lines[1])
    with pytest.raises(ValueError, match="placement|boundary"):
        a.verify(inputs, CLOCK, tmp_path)
