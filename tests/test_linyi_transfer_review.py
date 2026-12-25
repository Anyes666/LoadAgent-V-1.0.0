"""Synthetic transcripts only. Corrupt one field at a time after serialization."""
import json

import pytest

from experiments.linyi_early_dispatch.hands import example_inputs
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_rolling_v1.examples import fixtures, single_boxes
from experiments.linyi_rolling_v1.panel import _record
from experiments.linyi_transfer.policy import simulate
from experiments.linyi_transfer.review import validate


CLOCK = dict(ready=1800, step=14400, due=172800, response=1800, gate=45, work=415, each=30)


def _saving():
    # Skipping 2 moves one more box to the first truck. Two tickets leave 30s
    # later, three leave 30s earlier, and the second load is smaller.
    case = single_boxes([(60, w, 30, 1000) for w in (12, 9, 6, 6, 4)])
    case.customers[3] = {next(iter(case.customers[3])): 2}
    case.ledger[3] = tuple(2*n for n in case.ledger[3])
    return case, (0,)*5


def _trace(inputs=None, arm="G2", cap=128, clock=CLOCK):
    case, scans = inputs or _saving()
    candidates = []

    def emit(tag, row):
        if tag == "candidate":
            candidates.append(row)

    budget = Budget(0, 0)
    events = simulate(case, scans, 1, clock, arm, emit, budget, cap)
    events, candidates = json.loads(json.dumps([events, candidates]))
    return dict(case=case, scans=scans, days=1, clock=clock, arm=arm, events=events,
                candidates=candidates, budget=budget, cap=cap)


@pytest.mark.parametrize("arm", ["G1", "R", "G2", "E1", "E2"])
def test_actual_wait_drives_next_slot(arm):
    data = _trace(example_inputs()["quiet"], arm)
    stats = validate(**data)
    rows = data["events"]
    old = _record(data["case"], data["scans"], 1, CLOCK, rows, data["candidates"])
    assert all(value == old[k] for k, value in stats.items())
    assert (rows[1]["action"] == "WAIT") == (arm in ("G1", "G2"))
    assert (rows[1]["exchange"]["reason"] == "EARLY") == (arm == "R")
    assert rows[2]["head"] == (1 if arm in ("G1", "G2") else 2)
    if arm == "R":
        assert rows[1]["base"]["action"] == "WAIT" and rows[1]["sent"] == [1]


@pytest.mark.parametrize("arm", ["G2", "E2"])
def test_saving_uses_new_layout_and_rechecks_tail_as_real(arm):
    data = _trace(arm=arm)
    e = data["events"][1]
    assert e["base"]["sent"] == [1, 2] and e["sent"] == [1, 3]
    assert e["exchange"]["reason"] == "SAVE_WAIT" and e["exchange"]["chosen"] == 1
    assert [(q["scope"], q["tickets"]) for q in data["candidates"]] == [
        ("real", [1, 2]), ("tail", [3, 4, 5]), ("swap", [1, 3]), ("tail", [2, 4, 5]),
        ("real", [2, 4, 5])]
    assert validate(**data) == dict(trips=2, waits=[16750, 31150, 16750, 31150, 31150],
                                    late=0, unknown=0, fallback=0)


def test_third_candidate_rescues_infeasible_tail():
    data = _trace(fixtures()["extra_third"])
    x = data["events"][1]["exchange"]
    assert x["chosen"] == 2 and x["reason"] == "RESCUE"
    assert [t["result"] for t in x["trials"]] == [
        ["PLACED", "VOLUME"], ["PLACED", "VOLUME"], ["PLACED", "PLACED"]]
    assert validate(**data)["trips"] == 2


@pytest.mark.parametrize("overrides,reason", [
    (dict(due=31149), "KEEP"), (dict(due=31150), "RESCUE"),
    (dict(work=14310), "SAVE_WAIT"), (dict(work=14311), "KEEP"),
])
def test_deadline_and_next_dock_are_inclusive(overrides, reason):
    data = _trace(clock={**CLOCK, **overrides})
    assert data["events"][1]["exchange"]["reason"] == reason
    assert validate(**data)["late"] == 0


def test_heavier_tail_blocks_otherwise_faster_exchange():
    case, scans = _saving()
    k = next(iter(case.customers[2]))
    case.kinds[k] = case.kinds[k]._replace(mass100=200001)
    case.ledger[2] = (1, 200001, case.ledger[2][2])
    data = _trace((case, scans))
    assert data["events"][1]["exchange"]["reason"] == "KEEP"
    assert validate(**data)["waits"] == [16720, 16720, 31180, 31180, 31180]


@pytest.mark.parametrize("history", [False, True])
def test_peak_includes_completed_tickets(history):
    # Saving 30s in total adds 30s to the last ticket's wait. It is admissible
    # only when an earlier pair of tickets has already waited longer.
    previous = [(60, 10, 30, 1000)] * 2 if history else []
    case = single_boxes(previous + [(60, 7, 30, 1000), (60, 4, 30, 1000), (60, 11, 30, 2000)])
    i = len(previous) + 2
    case.customers[i] = {next(iter(case.customers[i])): 2}
    case.ledger[i] = tuple(2*n for n in case.ledger[i])
    scans = (0, 13500, 37000, 37000, 37000) if history else (0,)*3
    data = _trace((case, scans))
    event = data["events"][3 if history else 1]
    assert event["exchange"]["reason"] == ("SAVE_WAIT" if history else "KEEP")
    assert max(validate(**data)["waits"]) == (31120 if history else 31090)


@pytest.mark.parametrize("cap", [0, 1, 2])
def test_exhaustion_aborts_at_exact_query(cap):
    data = _trace(cap=cap)
    e = data["events"][1]
    x = e["exchange"]
    assert x["reason"] == "CAP" and x["trials"][-1]["result"][-1] == "CAP"
    assert x["meter"].get("checks", 0) == cap and e["sent"] == [1, 2]
    assert validate(**data)["fallback"] == 1
    data["cap"] += 1
    with pytest.raises(ValueError):
        validate(**data)


def test_unknown_tail_aborts_before_first_swap():
    case = single_boxes([(60, 12, 30, 1000), (60, 13, 30, 1000),
                         (30, 25, 30, 1000), (50, 15, 30, 1000)])
    data = _trace((case, (0,)*4))
    x = data["events"][1]["exchange"]
    assert x["reason"] == "UNKNOWN" and x["meter"]["unknown"] == 1 and len(x["trials"]) == 1
    assert validate(**data)["unknown"] == 2  # The next primary must query this pair again.
    x["trials"][0]["result"][1] = "NO_PACKING"
    with pytest.raises(ValueError):
        validate(**data)


@pytest.mark.parametrize("change", [
    lambda e, q: q.reverse(),
    lambda e, q: q.pop(1),
    lambda e, q: q.append(q[1]),
    lambda e, q: q[1].update(scope="real"),
    lambda e, q: q[2].update(phase="primary"),
    lambda e, q: q[2].update(slot=True),
    lambda e, q: q[2].update(tickets=[1, 2]),
    lambda e, q: q[3].update(ns=-1),
    lambda e, q: q[3]["result"]["stats"].update(boxes=2),
    lambda e, q: q[3]["result"]["layout"][0].__setitem__(3, 1),
    lambda e, q: q[2]["result"].update(nodes=1),
    lambda e, q: e.pop(),
    lambda e, q: e[1].update(ns=e[1]["base"]["ns"]-1),
    lambda e, q: e[1]["base"]["timing"].update(overhead_ns=-1),
    lambda e, q: e[1]["base"].update(certified=[1, 3]),
    lambda e, q: e[1]["exchange"].update(chosen=True),
    lambda e, q: e[1]["exchange"].update(reason="RESCUE"),
    lambda e, q: e[1]["exchange"]["trials"].reverse(),
    lambda e, q: e[1]["exchange"]["trials"][0]["tail"].pop(),
    lambda e, q: e[1]["exchange"]["trials"][1]["exits"].reverse(),
    lambda e, q: e[1]["exchange"]["meter"].update(extra=1),
    lambda e, q: e[1]["meter"].update(checks=3),
    lambda e, q: e[1].update(layout=e[1]["base"]["layout"]),
    lambda e, q: e[1].update(sent=[1, 2]),
    lambda e, q: e[1].update(choice="S0"),
    lambda e, q: e[1].update(exit=16720),
    lambda e, q: e[2].update(head=3),
])
def test_tampering_is_rejected(change):
    data = _trace()
    change(data["events"], data["candidates"])
    with pytest.raises(ValueError):
        validate(**data)
