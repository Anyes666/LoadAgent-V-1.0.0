"""Handwritten traces only. No dispatch implementation, load search or archived inputs."""
from collections import Counter
from copy import deepcopy
from math import prod

import pytest

from experiments.linyi_early_dispatch.review import _Replay, validate
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle


CLOCK = dict(ready=1800, step=43200, due=129600, response=1800, gate=45, work=415, each=30)


def _trace(mode="early"):
    # At the first decision only tickets 1, 2 are ready. Ticket 3 can fit beside 1.
    # In the unknown variant, 1+2 passes the area bound but has no legacy placement.
    unknown = mode == "unknown"
    dims = [(30, 25), (50, 15), (10, 10)] if unknown else [(60, 16), (60, 12), (60, 9)]
    kinds = {i: Kind(*shape, 30, 1000, 0, 0) for i, shape in enumerate(dims, 1)}
    case = Case(Vehicle(60, 25, 30, 10000), 2, kinds, {i: {i: 1} for i in kinds},
                {i: (1, 1000, prod(k[:3])) for i, k in kinds.items()})
    events, candidates = [], []

    def slot(index, quota, ready=0, pending=0, head=None):
        event = dict(slot=index, budget=quota, ready=ready, pending=pending, head=head,
                     certified=[], forecast=[], choice="EMPTY", action="EMPTY", sent=[], meter={},
                     rejected={}, ns=1000, timing={}, why="NO_PERMIT", paths={}, fallback=None, screen=None,
                     phase_counts=dict(primary={}, permit={}, early={}, hold={}))
        events.append(event)
        return event

    def witness(index, phase, group, offsets, ns):
        floor = sum(prod(kinds[i][:2]) for i in group)
        stats = dict(boxes=len(group), mass100=len(group)*1000, volume=30*floor,
                     cross=0, columns=len(group), floor=floor)
        layout = [[i, i, 1, x, y, 0, *kinds[i][:3]] for i, (x, y) in zip(group, offsets)]
        result = dict(verdict="PLACED", reason="PLACED", method="ORIGINAL", stats=stats,
                      layout=layout, nodes=0, solver={}, stages={})
        if not offsets:
            result.update(verdict="UNRESOLVED", reason="UNRESOLVED", method="CP_SAT",
                          layout=None, solver={"status": "DISABLED"})
        candidates.append(dict(slot=index, phase=phase, scope="real" if phase in ("primary", "permit") else "look",
                               tickets=group, result=result, ns=ns))
        return result

    def release(event, group, result, dock, end):
        event.update(choice="S0", action="SEND", sent=group, certified=list(group), dock=dock,
                     exit=end, stats=deepcopy(result["stats"]), layout=deepcopy(result["layout"]))

    slot(0, 2)
    e = slot(1, 2, 2, 1, 1)
    e.update(certified=[1], forecast=[1, 3], choice="WAIT", action="WAIT",
             why={"early": "EARLY", "base": "BASE", "cap": "CAP", "unknown": "UNKNOWN"}[mode])
    e["screen"] = dict(ready_ids=[1, 2], pending_ids=[3], left_ids=[2, 3], hold_left_ids=[2],
                       ready_floor=1680, first_floor=960, permit_floor=1500, left_floor=1260,
                       hold_left_floor=720, ready_mass100=2000, ready_volume=50400,
                       bounds=["VOLUME", "FLOOR"], first_slack=2, permit_slack=1)
    e["phase_counts"]["primary"] = dict(candidates=2, logical=1, checks=1, geometry_ns=10)
    e["phase_counts"]["permit"] = dict(candidates=2, logical=1, checks=1, geometry_ns=11)
    e["rejected"] = dict(real_VOLUME=2)
    pair = [(0, 0), (0, 16)]
    if unknown:
        pair = [(0, 0), (30, 0)]
        e["screen"].update(ready_floor=1500, first_floor=750, permit_floor=850, left_floor=850,
                           hold_left_floor=750, ready_volume=45000, bounds=[])
        e["phase_counts"]["primary"].update(logical=2, checks=2, geometry_ns=19, unknown=1, touches=1)
        e["rejected"] = dict(real_VOLUME=1, real_UNRESOLVED=1)
        witness(1, "primary", [1, 2], [], 9)
    first = witness(1, "primary", [1], [(0, 0)], 10)
    permit = witness(1, "permit", [1, 3], pair, 11)
    if mode in ("early", "cap"):
        witness(1, "early", [2, 3], [(0, 0), (0, 12)], 12)
        witness(1, "hold", [1, 3], pair, 13)
        e["phase_counts"]["early"] = dict(candidates=1, logical=1, extra=1, checks=1, geometry_ns=12)
        e["phase_counts"]["hold"] = dict(candidates=4, logical=1, extra=1, checks=1, geometry_ns=13)
        e["rejected"]["look_VOLUME"] = 2
        if mode == "cap":
            e["fallback"] = "CAP"
        else:
            witness(1, "hold", [2], [(0, 0)], 14)
            e["phase_counts"]["hold"].update(logical=2, extra=2, checks=2, geometry_ns=27)
            e["paths"] = dict(early=dict(loads=[[1], [2, 3]], exits=[45490, 88720], left=[]),
                              hold=dict(loads=[[1, 3], [2]], exits=[88720, 131890], left=[]))
            release(e, [1], first, 45045, 45490)
    if mode == "early":
        second = slot(2, 1, 2, 0, 2)
        result = witness(2, "primary", [2, 3], [(0, 0), (0, 12)], 15)
        release(second, [2, 3], result, 88245, 88720)
        second["phase_counts"]["primary"] = dict(candidates=1, logical=1, checks=1, geometry_ns=15)
        slot(3, 0)
    else:
        second = slot(2, 2, 3, 0, 1)
        release(second, [1, 3], permit, 88245, 88720)
        second["phase_counts"]["primary"] = dict(candidates=3, logical=1, hits=1)
        second["rejected"] = dict(real_VOLUME=2)
        if unknown:
            second["phase_counts"]["primary"].update(logical=2, hits=2, touches=1)
            second["rejected"] = dict(real_VOLUME=1, real_UNRESOLVED=1)
        third = slot(3, 1, 1, 0, 2)
        result = witness(3, "primary", [2], [(0, 0)], 16)
        release(third, [2], result, 131445, 131890)
        third["phase_counts"]["primary"] = dict(candidates=1, logical=1, checks=1, geometry_ns=16)
    slot(4, 0)
    for event in events:
        event["meter"] = dict(sum(map(Counter, event["phase_counts"].values()), Counter()))
    return dict(case=case, scans=[3600, 4200, 43000], days=1, clock=CLOCK, arm="G1" if mode == "base" else "E1",
                events=events, candidates=candidates, budget=Budget(0, 0), cap=2 if mode == "cap" else 128)


@pytest.mark.parametrize("mode", ["early", "base", "cap", "unknown"])
def test_ordered_witnesses_and_waits(mode):
    waits = [41890, 84520, 45720] if mode == "early" else [85120, 127690, 45720]
    assert validate(**_trace(mode)) == dict(trips=2, waits=waits, late=0, unknown=int(mode == "unknown"),
                                           fallback=int(mode == "cap"))


@pytest.mark.parametrize("change", [
    lambda e, c: c.reverse(),
    lambda e, c: c.pop(),
    lambda e, c: c.append(c[0]),
    lambda e, c: c[2].update(scope="real"),
    lambda e, c: c[3].update(phase="early"),
    lambda e, c: c[0].update(slot=True),
    lambda e, c: c[0].update(ns=-1),
    lambda e, c: c[1].update(ns=20),
    lambda e, c: c[3].update(tickets=[3, 1]),
    lambda e, c: c[2]["result"]["layout"][1].__setitem__(4, 10),
    lambda e, c: c[2]["result"].update(nodes=1),
    lambda e, c: e.pop(),
    lambda e, c: e[1].update(why="QUOTA"),
    lambda e, c: e[1]["screen"].update(ready_floor=1500),
    lambda e, c: e[1]["screen"].update(permit_slack=True),
    lambda e, c: e[1]["screen"].update(pending_ids=[3, 4]),
    lambda e, c: e[1]["paths"]["hold"]["loads"].reverse(),
    lambda e, c: e[1]["paths"]["early"]["exits"].pop(),
    lambda e, c: e[1]["meter"].update(hits=1),
    lambda e, c: e[1]["phase_counts"]["early"].update(extra=0),
    lambda e, c: e[1]["phase_counts"]["hold"].update(geometry_ns=26),
    lambda e, c: e[1].update(sent=[1, 3]),
    lambda e, c: e[2].update(budget=2),
    lambda e, c: e[2]["layout"][0].__setitem__(5, 1),
])
def test_reject_altered_evidence(change):
    data = _trace()
    change(data["events"], data["candidates"])
    with pytest.raises(ValueError):
        validate(**data)


def test_cap_preserves_attempt_count_and_cache_hit_preserves_unknown_touch():
    data = _trace("cap")
    data["events"][1]["phase_counts"]["hold"]["candidates"] -= 1
    with pytest.raises(ValueError, match="phase_counts"):
        validate(**data)
    data = _trace("unknown")
    del data["events"][2]["meter"]["touches"]
    with pytest.raises(ValueError, match="meter"):
        validate(**data)


@pytest.mark.parametrize("bearing,expected", [(99999, 2000), (100000, 1000)])
def test_minimum_floor_merges_same_type_across_tickets_at_bearing_threshold(bearing, expected):
    case = Case(Vehicle(60, 25, 30, 10000), 2, {1: Kind(50, 20, 15, 1000, 0, bearing)},
                {1: {1: 1}, 2: {1: 1}}, {1: (1, 1000, 15000), 2: (1, 1000, 15000)})
    replay = _Replay(case, CLOCK, "E1", [], Budget(0, 0), 128)
    assert replay._floor([1, 2]) == expected
