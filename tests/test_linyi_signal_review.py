"""Hand-built LY-SIGNAL examples. Audit a JSON round trip, then corrupt one field."""
import json

import pytest

from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_signal.policy import simulate
from experiments.linyi_signal.review import validate


CLOCK = dict(ready=1800, step=14400, due=172800, response=1800, gate=45, work=415, each=30)


def _boxes(widths, height=30, quota=3):
    return single_boxes([(60, w, height, 1000) for w in widths], quota)


def _trace(arm="J", case=None, scans=None, cap=128, clock=CLOCK):
    case = case or _boxes([5, 20, 7, 5, 13])
    if scans is None:
        scans = (0,)*len(case.customers)
    candidates = []

    def emit(tag, row):
        if tag == "candidate":
            candidates.append(row)

    budget = Budget(0, 0)
    events = simulate(case, scans, 1, clock, arm, emit, budget, cap)
    events, candidates = json.loads(json.dumps([events, candidates]))
    return dict(case=case, scans=scans, days=1, clock=clock, arm=arm, events=events,
                candidates=candidates, budget=budget, cap=cap)


@pytest.mark.parametrize("arm", ["R", "V", "D", "L", "J"])
def test_real_queue_follows_release_not_original(arm):
    data = _trace(arm)
    first, second = data["events"][1:3]
    assert first["original"]["sent"] == [1, 3, 4]
    if arm in ("L", "J"):
        assert first["why"] == "REDUCE" and first["sent"] == [1, 2]
        assert first["details"] == dict(options=1, protected=[3, 4, 5])
        assert second["why"] == "KEEP_PLEDGE" and second["sent"] == [3, 4, 5]
        assert [q["scope"] for q in first["queries"]] == ["old_tail", "replace", "protected"]
        assert validate(**data) == dict(trips=2, waits=[16720, 16720, 31150, 31150, 31150],
                                        late=0, unknown=0, fallback=0)
    else:
        assert first["sent"] == [1, 3, 4] and second["head"] == 2
        assert validate(**data)["trips"] == 3


def test_replace_same_count_at_inclusive_deadline():
    case = _boxes([5, 5, 10, 10, 10, 10])
    data = _trace("L", case, clock={**CLOCK, "due": 31150})
    row = data["events"][1]
    assert row["why"] == "REPLACE" and row["sent"] == [1, 3, 4]
    assert validate(**data)["waits"] == [16750, 31150, 16750, 16750, 31150, 31150]
    short = _trace("L", case, clock={**CLOCK, "due": 31149})
    assert short["events"][1]["why"] == "NO_OPTION"
    assert None in validate(**short)["waits"]


@pytest.mark.parametrize("widths,reason", [
    ([5, 10, 10, 10, 20], "NO_PAIR"),
    ([5, 5, 10, 10, 10, 10], "REPLACE"),
])
def test_tied_pairs_use_lexicographic_front_and_require_both_certificates(widths, reason):
    data = _trace("L", _boxes(widths, height=10))
    row = data["events"][1]
    assert row["why"] == reason and row["details"]["options"] == 2
    assert [q["tickets"] for q in row["queries"] if q["scope"] == "replace"] == [[1, 2, 4], [1, 3, 4]]
    assert row["queries"][2]["result"]["verdict"] == "INFEASIBLE"
    assert validate(**data)["trips"] == (3 if reason == "NO_PAIR" else 2)
    queries = row["queries"]
    row["queries"] = queries[:1] + queries[3:] + queries[1:3]
    with pytest.raises(ValueError):
        validate(**data)


def test_stop_after_old_tail_fits():
    data = _trace("J", _boxes([10, 10, 10, 5]))
    first = data["events"][1]
    assert first["why"] == "OLD_FITS" and [q["scope"] for q in first["queries"]] == ["old_tail"]
    assert validate(**data)["trips"] == 2


@pytest.mark.parametrize("arrival", [15000, 27900])
def test_pledge_overrides_longer_load_or_wait(arrival):
    case = _boxes([5, 20, 7, 5, 12, 1])
    data = _trace("J", case, (0, 0, 0, 0, 0, arrival))
    row = data["events"][2]
    assert row["original"]["sent"] == ([3, 4, 5, 6] if arrival == 15000 else [])
    assert row["why"] == "HONOR_PLEDGE" and row["sent"] == [3, 4, 5]
    assert validate(**data)["waits"] == [16720, 16720, 31150, 31150, 31150, 45490-arrival]
    row.update(why="KEEP_PLEDGE", sent=row["original"]["sent"])
    with pytest.raises(ValueError):
        validate(**data)


@pytest.mark.parametrize("arm,height,why", [
    ("V", 10, "PROJECT_ONE"), ("V", 30, "ADVANCE"), ("D", 10, "ADVANCE"),
    ("J", 30, "ADVANCE"), ("L", 10, "R"), ("R", 30, "R"),
])
def test_projection_only_copies_registered_ready_tickets(arm, height, why):
    data = _trace(arm, _boxes([14, 4], height), (1000, 13500))
    row = data["events"][1]
    assert row["original"]["action"] == "WAIT" and row["why"] == why
    if arm in ("D", "J"):
        assert [q["tickets"] for q in row["queries"]] == [[1, 2, 10**9+1], [2, 10**9+1]]
    else:
        assert not row["queries"]
    waits = [15690, 17590] if why == "ADVANCE" else [30120, 17620]
    assert validate(**data)["waits"] == waits


@pytest.mark.parametrize("first,reason", [(0, "NO_RECENT"), (1, "ADVANCE"), (12600, "ADVANCE")])
def test_copy_window_open_left_closed_right(first, reason):
    data = _trace("D", _boxes([14, 4, 2]), (first, 13500, 14401))
    assert data["events"][1]["why"] == reason
    assert validate(**data)["late"] == 0


def test_projected_joint_fit_is_not_a_real_dispatch():
    data = _trace("D", _boxes([4, 4]), (1000, 13500))
    row = data["events"][1]
    assert row["why"] == "PROJECT_ONE" and row["queries"][0]["result"]["verdict"] == "PLACED"
    assert validate(**data)["waits"] == [30120, 17620]
    row.update(layout=row["queries"][0]["result"]["layout"])
    with pytest.raises(ValueError):
        validate(**data)


@pytest.mark.parametrize("arm,why", [("D", "PROJECT_BLOCK"), ("V", "PROJECT_HEAVY")])
def test_part_of_pending_fits_but_projected_tail_does_not(arm, why):
    data = _trace(arm, _boxes([14, 4, 10]), (1000, 13500, 14000))
    assert data["events"][1]["why"] == why
    assert validate(**data)["trips"] == 2


@pytest.mark.parametrize("quota", [0, 1])
def test_quota_and_unshipped_tickets(quota):
    data = _trace("J", _boxes([14, 4], quota=quota), (1000, 13500))
    assert data["events"][1]["why"] == "R"
    assert validate(**data)["waits"] == ([30120, 17620] if quota else [None, None])


def test_empty_calendar_and_corrupt_inputs():
    data = _trace("J", _boxes([], quota=0))
    assert validate(**data) == dict(trips=0, waits=[], late=0, unknown=0, fallback=0)
    data = _trace()
    for altered in (dict(cap=129), dict(cap=True), dict(arm="G1"), dict(scans=[1, 0, 0, 0, 0]),
                    dict(scans=[0, 0, 0, 0, 86400]), dict(clock={**CLOCK, "ready": 14401})):
        with pytest.raises(ValueError):
            validate(**{**data, **altered})
    data["case"].ledger[1] = (True, *data["case"].ledger[1][1:])
    with pytest.raises(ValueError):
        validate(**data)


@pytest.mark.parametrize("cap", [0, 1, 2])
def test_exact_exhaustion_discards_partial_move(cap):
    data = _trace(cap=cap)
    row = data["events"][1]
    assert row["why"] == row["fallback"] == "CAP" and len(row["queries"]) == cap
    assert row["sent"] == row["original"]["sent"]
    assert validate(**data)["fallback"] == 1
    data["cap"] += 1
    with pytest.raises(ValueError):
        validate(**data)


def test_unresolved_projection_keeps_wait():
    case = single_boxes([(36, 11, 30, 1000), (36, 5, 30, 1000)])
    data = _trace("D", case, (1000, 13500))
    row = data["events"][1]
    assert row["why"] == "UNKNOWN" and row["action"] == "WAIT"
    assert validate(**data)["unknown"] == 1
    row["queries"][0]["result"]["solver"].update(status="INFEASIBLE")
    with pytest.raises(ValueError):
        validate(**data)


def test_unresolved_old_tail_is_rechecked_on_next_slot():
    case = single_boxes([(60, 12, 10, 1000), (60, 13, 10, 1000),
                         (30, 25, 10, 1000), (50, 15, 10, 1000)])
    data = _trace("L", case)
    row = data["events"][1]
    assert row["why"] == "UNKNOWN" and row["sent"] == [1, 2]
    assert validate(**data)["unknown"] == 2


@pytest.mark.parametrize("change", [
    lambda r: r["details"].update(copy=[2]),
    lambda r: r["queries"][0].update(tickets=[1, 2, 3]),
    lambda r: r["queries"][0].update(tickets=[1, 2, 10**9+2]),
    lambda r: r["queries"][1]["result"]["stats"].update(mass100=123),
    lambda r: r["queries"][1]["result"]["layout"][0].__setitem__(0, 1),
    lambda r: r.update(sent=[10**9+1]),
    lambda r: r.update(layout=r["queries"][1]["result"]["layout"]),
    lambda r: r.update(why="PROJECT_ONE", action="WAIT", sent=[]),
])
def test_reject_forged_projection_or_future_ticket(change):
    data = _trace("J", _boxes([14, 4, 1]), (1000, 13500, 14401))
    change(data["events"][1])
    with pytest.raises(ValueError):
        validate(**data)


@pytest.mark.parametrize("change", [
    lambda e, q: e.pop(),
    lambda e, q: q.pop(),
    lambda e, q: q.append(q[0]),
    lambda e, q: q.reverse(),
    lambda e, q: e[1]["original"]["base"]["timing"].update(overhead_ns=-1),
    lambda e, q: e[1]["original"].update(sent=[1, 2]),
    lambda e, q: e[1]["queries"].reverse(),
    lambda e, q: e[1]["queries"].pop(),
    lambda e, q: e[1]["queries"].append(e[1]["queries"][0]),
    lambda e, q: e[1]["queries"][0].update(scope="replace"),
    lambda e, q: e[1]["queries"][0].update(slot=1),
    lambda e, q: e[1]["queries"][0].update(ns=False),
    lambda e, q: e[1]["queries"][0].update(ns=e[1]["ns"]),
    lambda e, q: e[1]["queries"][0]["result"].update(nodes=1),
    lambda e, q: e[1]["queries"][1]["result"].update(layout=[]),
    lambda e, q: e[1]["queries"][2]["result"]["layout"][0].__setitem__(3, 1),
    lambda e, q: e[1]["details"].update(options=True),
    lambda e, q: e[1]["details"]["protected"].pop(),
    lambda e, q: e[1].update(ns=e[1]["original"]["ns"]-1),
    lambda e, q: e[1].update(fallback="CAP"),
    lambda e, q: e[1].update(why="REPLACE"),
    lambda e, q: e[1].update(unknown=False),
    lambda e, q: e[1].update(sent=[1, 3, 4]),
    lambda e, q: e[1].update(exit=16750),
    lambda e, q: e[1].update(layout=e[1]["original"]["layout"]),
    lambda e, q: e[2].update(head=2),
    lambda e, q: e[2].update(why="R"),
    lambda e, q: e[2].update(extra=None),
])
def test_reject_changed_decision_or_missing_evidence(change):
    data = _trace()
    change(data["events"], data["candidates"])
    with pytest.raises(ValueError):
        validate(**data)
