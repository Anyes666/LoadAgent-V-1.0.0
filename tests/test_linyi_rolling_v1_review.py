"""Only synthetic manifests. Never open an archived trajectory or registration file."""
from math import prod

import pytest

from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle
from experiments.linyi_rolling_v1 import policy, review, simulation


CLOCK = dict(ready=1800, step=14400, due=172800, response=1800, gate=45, work=415, each=30)
SMALL = Kind(10, 10, 20, 500000, 0, 0)


def _run(arm, scans, *, count=3, kinds=None, cap=None, budget=Budget(), **clock):
    kinds = kinds or [SMALL]*len(scans)
    types = dict(enumerate(kinds, 1))
    orders = {i: {i: 1} for i in types}
    totals = {i: (1, k.mass100, prod(k[:3])) for i, k in types.items()}
    case = Case(Vehicle(60, 25, 30, 1259500), count, types, orders, totals)
    clock = {**CLOCK, **clock}
    candidates = []

    def collect(kind, row):
        if kind == "candidate":
            candidates.append(row)

    events = simulation.simulate(case, scans, 1, clock, arm, collect, budget, cap)
    return dict(case=case, scans=scans, days=1, clock=clock, arm=arm, events=events,
                candidates=candidates, budget=budget, cap=cap)


@pytest.mark.parametrize("arm", ["G0", "P", "G1", "T0", "J0"])
def test_known_pending_and_later_arrivals(arm, monkeypatch):
    data = _run(arm, [12600, 14400, 14401])
    monkeypatch.setattr(policy.Policy, "decide", lambda *_: pytest.fail("review called policy"))
    monkeypatch.setattr(policy, "check", lambda *_: pytest.fail("review searched again"))
    stats = review.validate(**data)
    slot = data["events"][1]
    if arm in ("G0", "P"):
        assert slot["sent"] == [1] and stats["waits"] == [4090, 16720, 16719]
    else:
        assert slot["forecast"] == [1, 2] and slot["choice"] == "WAIT"
        assert data["events"][2]["sent"] == [1, 2]
        assert stats["waits"] == [18520, 16720, 31089]
    assert stats == dict(trips=2, waits=stats["waits"], unknown=0, late=0, fallback=0)


def test_same_score_order_and_full_tail():
    data = _run("J0", [0]*5)
    event = data["events"][1]
    assert [p["route"][-1] for p in event["paths"]] == [
        ["S0", [5]], ["S0", [4]], ["S0", [5]], ["S0", [4]]]
    assert event["selected"] == [0] and event["meter"]["hits"] == 2
    assert review.validate(**data)["waits"] == [16720, 16720, 31120, 31120, 45490]
    event["selected"] = [1]
    with pytest.raises(ValueError, match="selected"):
        review.validate(**data)


@pytest.mark.parametrize("cap", [0, 1, 7, 8, 9])
def test_budget_charges_cache_hit_and_discards_partial_winner(cap):
    data = _run("P", [0]*5, cap=cap)
    event = data["events"][1]
    assert event["meter"].get("extra", 0) == cap
    assert (event["fallback"] == "CAP") == (cap < 9)
    assert event["selected"] == ([] if cap < 9 else [0])
    assert review.validate(**data)["fallback"] == int(cap < 9)+int(cap < 3)
    data["cap"] = cap-1 if cap else 1
    with pytest.raises(ValueError):
        review.validate(**data)


def test_incomplete_is_not_a_cap_and_unsent_is_not_zero():
    data = _run("J0", [0, 0, 0], count=1)
    assert data["events"][1]["fallback"] == "INCOMPLETE"
    assert data["events"][2]["action"] == "NO_BUDGET"
    assert review.validate(**data) == dict(trips=1, waits=[16720, 16720, None], late=0, unknown=0, fallback=0)


def test_impossible_geometry_without_solver_is_unknown():
    kinds = [Kind(30, 25, 30, 100, 0, 0), Kind(50, 15, 30, 100, 0, 0)]
    data = _run("G0", [0, 0], kinds=kinds, budget=Budget(0, 0))
    assert review.validate(**data) == dict(trips=2, waits=[16690, 31090], unknown=1, late=0, fallback=0)
    assert data["events"][1]["rejected"] == {"real_UNRESOLVED": 1}
    data["candidates"][0]["result"].update(verdict="INFEASIBLE", reason="NO_PACKING")
    with pytest.raises(ValueError):
        review.validate(**data)


def test_cross_slot_dock_deadline_and_blocked_head():
    heavy = SMALL._replace(mass100=700000)
    data = _run("G0", [0, 0], each=15000, kinds=[heavy]*2, due=47075)
    assert review.validate(**data)["waits"] == [31660, 47075]
    data = _run("G0", [0, 0], each=15000, kinds=[heavy]*2, due=47074)
    assert review.validate(**data)["waits"] == [31660, None]
    assert data["events"][2]["rejected"] == {"real_DEADLINE": 1}


@pytest.mark.parametrize("change", [
    lambda e, c: e[1].update(head=True),
    lambda e, c: e[1].update(pending=1),
    lambda e, c: e[1].update(sent=[1, 3]),
    lambda e, c: e[1].update(budget=2),
    lambda e, c: e[1].update(exit=16721),
    lambda e, c: e[1].update(forecast=[1, 2, 6]),
    lambda e, c: e[1].update(alt=[1, 4]),
    lambda e, c: e[1]["meter"].update(hits=1),
    lambda e, c: e[1]["paths"][0].update(peak_rank=2),
    lambda e, c: e[1]["paths"][1].update(exit_sum_from_call=1),
    lambda e, c: e[1]["paths"][2]["route"].pop(),
    lambda e, c: e[1]["layout"][0].__setitem__(3, 61),
    lambda e, c: c[2]["result"]["layout"][0].__setitem__(5, 1),
    lambda e, c: c[2].update(scope="real"),
    lambda e, c: c[2].update(tickets=[3, 6]),
    lambda e, c: c[0].update(ns=True),
    lambda e, c: c.reverse(),
    lambda e, c: c.append(c[-1]),
    lambda e, c: c.pop(),
    lambda e, c: e.pop(),
])
def test_reject_mutated_event_or_certificate(change):
    data = _run("J0", [0]*5+[14401])
    change(data["events"], data["candidates"])
    with pytest.raises(ValueError):
        review.validate(**data)


def test_wait_cap_retains_original_anchor_and_does_not_require_equal_timings():
    data = _run("T0", [0, 14400], cap=1)
    event = data["events"][1]
    assert event["fallback"] == "CAP" and event["action"] == "WAIT" and len(event["paths"]) == 1
    assert data["events"][2]["meter"]["hits"] == 1
    event["ns"] = 0
    event["meter"]["geometry_ns"] = 1
    data["candidates"][0]["ns"] = 2
    assert review.validate(**data) == dict(trips=1, waits=[31120, 16720], late=0, unknown=0, fallback=1)
    event["fallback"] = None
    with pytest.raises(ValueError, match="fallback"):
        review.validate(**data)
