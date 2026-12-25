"""Synthetic evidence only. Adapt known old traces by hand, independently of the new policy."""
import json

import pytest

from experiments.linyi_guarded.review import _floor_possible, validate
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_signal.policy import simulate
from experiments.linyi_signal.review import validate as audit_old


CLOCK = dict(ready=1800, step=14400, due=172800, response=1800, gate=45, work=415, each=30)


def _boxes(*widths, height=30, quota=3):
    return single_boxes([(60, w, height, 1000) for w in widths], quota)


def _trace(arm="D1", old="D", case=None, scans=(1000, 13500), cap=128, due=172800):
    case = case or _boxes(14, 4)
    clock = dict(CLOCK, due=due)
    budget = Budget(0, 0)

    def run(name):
        candidates = []

        def emit(tag, item):
            if tag == "candidate":
                candidates.append(item)

        rows = simulate(case, scans, 1, clock, name, emit, budget, cap)
        rows, candidates = json.loads(json.dumps([rows, candidates]))
        audit_old(case, scans, 1, clock, name, rows, candidates, budget, cap)
        return rows, candidates

    reference, _ = run("R")
    events, candidates = run(old)
    first = events[1]
    if first["why"] != "R":
        first["details"]["lead"] = 0
    if arm in ("C1", "A1", "U1") and old == "D" and first["queries"]:
        assert first["queries"].pop(0)["scope"] == "together"
    return dict(case=case, scans=scans, days=1, clock=clock, arm=arm, events=events,
                candidates=candidates, budget=budget, cap=cap, reference=reference)


@pytest.mark.parametrize("arm,old,scopes", [
    ("V1", "V", []), ("C1", "D", ["projected_tail"]), ("A1", "D", ["projected_tail"]),
    ("D1", "D", ["together", "projected_tail"]),
])
def test_advance_dispatches_real_prefix_only(arm, old, scopes):
    data = _trace(arm, old)
    row = data["events"][1]
    assert row["why"] == "ADVANCE" and row["sent"] == [1]
    assert [q["scope"] for q in row["queries"]] == scopes
    assert validate(**data) == dict(trips=2, waits=[15690, 17590], late=0, unknown=0, fallback=0)


@pytest.mark.parametrize("arm,old,trips", [
    ("V1", "V", 1), ("C1", "V", 1), ("A1", "D", 2), ("D1", "D", 2), ("U1", "V", 1),
])
def test_low_boxes_pass_volume_but_fail_floor(arm, old, trips):
    data = _trace(arm, old, _boxes(14, 4, height=10))
    assert validate(**data)["trips"] == trips


@pytest.mark.parametrize("widths", [(1, 12, 1), (12, 1, 1)])
def test_one_passing_deletion_vetoes_u1_regardless_of_position(widths):
    data = _trace("U1", "R", _boxes(*widths), (1000, 1200, 13500))
    row = data["events"][1]
    row.update(why="PROJECT_ONE", details=dict(lead=0, copy=[1, 2]))
    assert validate(**data)["trips"] == 1
    data["arm"] = "A1"
    with pytest.raises(ValueError):
        validate(**data)


def test_u1_removes_entire_virtual_ticket_even_when_it_has_two_boxes():
    # Real widths 10+10+1 fit. Removing just one of the two copies of the
    # width-10 box would leave width 31 and change the decision.
    case = _boxes(10, 1)
    case.customers[1] = {1: 2}
    case.ledger[1] = tuple(2 * x for x in case.ledger[1])
    data = _trace("U1", "R", case)
    data["events"][1].update(why="PROJECT_ONE", details=dict(lead=0, copy=[1]))
    assert validate(**data)["trips"] == 1


def test_u1_requires_failure_after_each_whole_virtual_ticket_deletion():
    data = _trace("U1", "D", _boxes(10, 10, 4, height=10), (1000, 1200, 13500))
    row = data["events"][1]
    assert row["queries"][0]["tickets"] == [3, 10**9 + 1, 10**9 + 2]
    assert row["sent"] == [1, 2] and validate(**data)["trips"] == 2
    row["queries"][0]["tickets"].pop()
    with pytest.raises(ValueError):
        validate(**data)


def test_floor_checks_rotation_height_bearing_pairing_and_odd_counts():
    for spec, possible in [((25, 60, 30, 1), True), ((26, 26, 1, 1), False),
                           ((61, 1, 1, 1), False), ((1, 1, 31, 1), False)]:
        assert _floor_possible(single_boxes([spec]), (1,)) is possible
    for height, bearing, possible in [(15, 10**7, True), (15, 10**7 - 1, False), (16, 10**7, False)]:
        case = single_boxes([(60, 20, height, 1200, bearing)] * 3)
        assert _floor_possible(case, (1, 2)) is possible
        assert not _floor_possible(case, (1, 2, 3))


def test_current_reference_departure_cannot_cancel_prior_lead():
    data = _trace("V1", "V", _boxes(14, 4, 1), (1000, 13500, 27900))
    assert [r["sent"] for r in data["reference"][1:3]] == [[], [1, 2]]
    row = data["events"][2]
    assert row["action"] == "WAIT"
    row.update(why="LEAD", details=dict(lead=1))
    assert validate(**data)["trips"] == 2
    row.update(why="NO_RECENT", details=dict(lead=0, copy=[]))
    with pytest.raises(ValueError):
        validate(**data)


@pytest.mark.parametrize("scan,copy", [(0, []), (1, [1]), (12600, [1])])
def test_copy_window_and_hidden_continuation(scan, copy):
    data = _trace(case=_boxes(14, 4, 1), scans=(scan, 13500, 14401))
    row = data["events"][1]
    assert row["details"] == dict(lead=0, copy=copy)
    assert validate(**data)["late"] == 0
    row["details"]["copy"].append(3)
    with pytest.raises(ValueError):
        validate(**data)


@pytest.mark.parametrize("arm,old,due,why", [
    ("V1", "V", 18549, "PROJECT_HEAVY"), ("C1", "D", 18549, "PROJECT_BLOCK"),
    ("D1", "D", 18548, "PROJECT_LATE"), ("A1", "D", 18548, "PROJECT_LATE"),
])
def test_deadline_precedes_tail_check_and_accepts_equality(arm, old, due, why):
    data = _trace(arm, old, _boxes(14, 4, 10), (12600, 12601, 12601), due=due)
    assert data["events"][1]["why"] == why
    assert validate(**data)["waits"] == [18520, 18519, None]


@pytest.mark.parametrize("cap", [0, 1])
def test_cap_keeps_original_action(cap):
    data = _trace(cap=cap)
    assert data["events"][1]["action"] == "WAIT"
    assert validate(**data)["fallback"] == 1
    data["cap"] += 1
    with pytest.raises(ValueError):
        validate(**data)


def test_unresolved_is_counted_and_never_used_as_infeasibility():
    data = _trace(case=single_boxes([(36, 11, 30, 1000), (36, 5, 30, 1000)]))
    assert data["events"][1]["why"] == "UNKNOWN"
    assert validate(**data)["unknown"] == 1


def test_unresolved_base_candidate_suppresses_guard_even_when_permit_exists():
    case = single_boxes([(36, 11, 30, 1000)] * 2 + [(36, 5, 30, 1000)])
    data = _trace(case=case, scans=(1000, 13500, 13500))
    first = data["events"][1]
    assert first["action"] == "WAIT" and first["original"]["meter"]["touches"] == 1
    assert first["details"] == {} and first["queries"] == []
    # The next slot reuses the unresolved result from cache without a second charge.
    assert validate(**data)["unknown"] == 1
    first.update(why="NO_RECENT", details=dict(lead=0, copy=[]))
    with pytest.raises(ValueError):
        validate(**data)


def test_a1_rejects_overweight_even_when_volume_and_floor_fit():
    case = single_boxes([(5, 5, 5, 6500), (5, 5, 5, 1000)])
    data = _trace("A1", "D", case)
    assert data["events"][1]["why"] == "ADVANCE"
    assert validate(**data)["trips"] == 2


@pytest.mark.parametrize("quota", [0, 1])
def test_no_guard_or_prediction_when_quota_low(quota):
    data = _trace(case=_boxes(14, 4, quota=quota))
    assert validate(**data)["trips"] == quota
    data["events"][1]["details"]["lead"] = 0
    with pytest.raises(ValueError):
        validate(**data)


@pytest.mark.parametrize("change", [
    lambda d: d["reference"].pop(),
    lambda d: d["reference"][0].update(slot=1),
    lambda d: d["candidates"].pop(),
    lambda d: d["candidates"].reverse(),
    lambda d: d["candidates"].append(d["candidates"][0]),
    lambda d: d["events"][1]["original"].update(sent=[1]),
    lambda d: d["events"][1]["details"].update(lead=False),
    lambda d: d["events"][1]["queries"].reverse(),
    lambda d: d["events"][1]["queries"][0].update(tickets=[1, 2, 3]),
    lambda d: d["events"][1]["queries"][1]["result"].update(layout=[]),
    lambda d: d["events"][1].update(sent=[10**9 + 1]),
    lambda d: d["events"][1].update(ns=0),
    lambda d: d["events"][1].update(unknown=False),
    lambda d: d.update(arm="D"),
])
def test_reject_altered_evidence(change):
    data = _trace()
    change(data)
    with pytest.raises(ValueError):
        validate(**data)
