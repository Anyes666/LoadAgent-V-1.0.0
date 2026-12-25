"""人工构造 R、T 前缀和补位名单。只用已有的物理验装器生成单份证据。"""
from copy import deepcopy
from dataclasses import asdict

import pytest

from experiments.linyi_loading_check.checker import Budget, check
from experiments.linyi_public_fifo.inputs import DAY, Order
from experiments.linyi_rolling_v1.examples import single_boxes
from experiments.linyi_shadow_fill.review import validate


CLOCK = dict(ready=1800, step=14400, due=172800, response=1800, gate=45, work=415, each=30)
SMALL = (5, 5, 15, 1000)
LARGE = (36, 13, 30, 1000)
BUDGET = Budget(0, 0)


def _query(case, group):
    tickets = [Order(i, 0, case.customers[i]) for i in group]
    result = check(tickets, case.kinds, case.vehicle, BUDGET)
    return dict(tickets=list(group), result=asdict(result), ns=0)


def _send(case, slot, group):
    layout = _query(case, group)["result"]["layout"]
    assert layout
    return dict(sent=list(group), layout=layout, exit=slot*14400 + 2260 + len(layout)*30)


def _data(specs, releases, *, mode="F", cap=128, scans=None, quota=4, due=172800, doubles=()):
    case = single_boxes(specs, quota)
    for i in doubles:
        case.customers[i] = {next(iter(case.customers[i])): 2}
        case.ledger[i] = tuple(2*x for x in case.ledger[i])
    scans = scans or [1000] + [13500]*(len(specs)-1)
    ticks = range(0, DAY+due, 14400)
    reference = [dict(slot=k, sent=[]) for k in range(len(ticks))]
    for k, group in releases.items():
        reference[k].update(_send(case, k, group))
    once = [dict(slot=0, why="R", sent=[], unknown=0, fallback=None),
            dict(slot=1, why="ADVANCE", unknown=0, fallback=None, **_send(case, 1, [1]))]
    rows = [dict(slot=k, budget=quota-1, owed=[], why="IDLE", sent=[], exit=None, layout=[],
                 queries=[], fallback=None, unknown=0) for k in range(2, len(ticks))]
    return dict(case=case, scans=scans, days=1, clock=dict(CLOCK, due=due), mode=mode,
                rows=rows, budget=BUDGET, cap=cap, reference=reference, once=once)


def _event(data, k, owed, why, sent=(), queries=(), unknown=0, fallback=None):
    case = data["case"]
    row = data["rows"][k-2]
    row.update(owed=owed, why=why, queries=[_query(case, g) for g in queries],
               unknown=unknown, fallback=fallback)
    if sent:
        row.update(_send(case, k, sent))
        for later in data["rows"][k-1:]:
            later["budget"] -= 1
    return row


def test_prefix_stops_at_advance_and_subset_lowers_only_the_unsupported_box():
    data = _data([(60, 5, 15, 1000, 10**8)]*4, {2: [1, 2, 3, 4]}, cap=0)
    data["once"][0].update(unknown=2, fallback="CAP")
    data["once"][1].update(unknown=1)

    def prefix(rows):
        yield from rows
        raise AssertionError("读取了 T 后缀")

    data["once"] = prefix(data["once"])
    reference = deepcopy(data["reference"])
    row = _event(data, 2, [2, 3, 4], "COVER", [2, 3, 4])
    row["layout"] = [[2, 1, 1, 0, 0, 0, 60, 5, 15], [3, 1, 1, 0, 5, 0, 60, 5, 15],
                     [4, 1, 1, 0, 5, 15, 60, 5, 15]]
    assert validate(**data) == dict(trips=2, waits=[15690, 17650, 17650, 17650],
                                    late=0, unknown=3, fallback=1)
    assert data["reference"] == reference


def _fill(mode="F"):
    data = _data([SMALL, LARGE, SMALL, SMALL, SMALL], {2: [1, 2], 3: [3]}, mode=mode,
                 scans=[1000, 13500, 27000, 27001, 28801])
    if mode == "F":
        _event(data, 2, [2], "COVER", [2, 3], [[2, 3]])
        _event(data, 3, [], "PAID")
    else:
        _event(data, 2, [2], "COVER", [2])
        _event(data, 3, [3], "COVER", [3])
    return data


def test_guarded_order_ready_boundary_and_paid_departure():
    assert validate(**_fill("P"))["waits"] == [15690, 17590, 18490, None, None]
    assert validate(**_fill())["waits"] == [15690, 17620, 4120, None, None]


@pytest.mark.parametrize("cap,last,unknown,fallback", [
    (0, False, 0, "CAP"), (1, False, 1, "CAP"), (2, True, 1, None),
])
def test_unresolved_then_cap_only_if_another_search_is_required(cap, last, unknown, fallback):
    data = _data([SMALL, LARGE, LARGE, SMALL], {2: [1, 2]}, cap=cap)
    _event(data, 2, [2], "COVER", [2, 4] if last else [2], [[2, 3], [2, 4]][:cap],
           unknown=unknown, fallback=fallback)
    summary = validate(**data)
    assert (summary["unknown"], summary["fallback"]) == (unknown, int(not last))
    assert (summary["waits"][3] is not None) == last


def test_unresolved_followed_by_free_subset_does_not_trigger_cap():
    data = _data([SMALL, LARGE, LARGE], {2: [1, 2]}, cap=1)
    _event(data, 2, [2], "COVER", [2], [[2, 3]], unknown=1)
    assert validate(**data)["fallback"] == 0


def test_area_failure_requires_a_query_and_does_not_end_the_search():
    flat = (60, 14, 10, 1000)
    data = _data([SMALL, flat, flat, SMALL], {2: [1, 2]})
    row = _event(data, 2, [2], "COVER", [2, 4], [[2, 3], [2, 4]])
    assert row["queries"][0]["result"]["reason"] == "FLOOR"
    assert validate(**data)["waits"] == [15690, 17620, None, 17620]
    row["queries"].pop(0)
    with pytest.raises(ValueError):
        validate(**data)


@pytest.mark.parametrize("box", [(6, 5, 10, 8000), (60, 14, 30, 1000)])
def test_mass_and_volume_filter_before_charging(box):
    data = _data([SMALL, box, box], {2: [1, 2]}, cap=0)
    _event(data, 2, [2], "COVER", [2])
    assert validate(**data)["waits"][1] == 17590


@pytest.mark.parametrize("due", [18548, 18549])
def test_deadline_filters_recovery_but_accepts_equality(due):
    data = _data([SMALL]*3, {2: [1, 3]}, scans=[12600, 12601, 12601], due=due, doubles=[2])
    if due == 18548:
        _event(data, 2, [3], "BLOCKED")
        for later in data["rows"][1:]:
            later["owed"] = [3]
        assert validate(**data)["waits"] == [4090, None, None]
    else:
        _event(data, 2, [3], "RECOVER", [2, 3], [[2, 3]])
        assert validate(**data)["waits"] == [4090, 18549, 18549]


def test_fewer_boxes_precede_ticket_order_at_equal_size():
    data = _data([SMALL, LARGE, SMALL, SMALL], {2: [1, 2]}, doubles=[1, 3])
    _event(data, 2, [2], "COVER", [2, 4], [[2, 4]])
    assert validate(**data)["waits"] == [15720, 17620, None, 17620]


@pytest.mark.parametrize("mode", ["P", "F"])
def test_recovery_can_leave_after_r_and_prefers_more_tickets(mode):
    data = _data([SMALL]*5, {2: [1, 3]}, mode=mode, doubles=[2])
    _event(data, 2, [3], "RECOVER", [2, 3, 4, 5], [[2, 3, 4, 5]])
    assert validate(**data)["waits"] == [15690] + [17710]*4


def test_owed_survives_idle_and_cap_still_allows_recovery():
    wide = (60, 14, 30, 1000)
    data = _data([SMALL, wide, wide, SMALL, SMALL], {2: [1, 3], 4: [2, 4]}, cap=0)
    _event(data, 2, [3], "BLOCKED")
    _event(data, 3, [3], "IDLE")
    _event(data, 4, [2, 3, 4], "RECOVER", [2, 4], fallback="CAP")
    for later in data["rows"][3:]:
        later["owed"] = [3]
    assert validate(**data)["waits"] == [15690, 46420, None, 46420, None]


def test_exhausted_actual_quota_keeps_owed_tickets():
    data = _data([SMALL, LARGE, SMALL], {2: [1, 2], 3: [3]}, mode="P", quota=2)
    _event(data, 2, [2], "COVER", [2])
    _event(data, 3, [3], "NO_TRUCK")
    for later in data["rows"][2:]:
        later["owed"] = [3]
    assert validate(**data)["waits"] == [15690, 17590, None]


@pytest.mark.parametrize("change", [
    lambda d: d.update(mode="P"),
    lambda d: d.update(cap=True),
    lambda d: d["rows"].pop(),
    lambda d: d["rows"].append(None),
    lambda d: d["once"][1].update(why="R"),
    lambda d: d["once"][1].update(sent=[2]),
    lambda d: d["reference"][2].update(slot=3),
    lambda d: d["rows"][0].update(unknown=False),
    lambda d: d["rows"][0].update(budget=3.0),
    lambda d: d["rows"][0].update(owed=[2, 3]),
    lambda d: d["rows"][0].update(sent=[2, 4]),
    lambda d: d["rows"][0].update(exit=31121),
    lambda d: d["rows"][0].update(fallback="CAP"),
    lambda d: d["rows"][0].update(extra=0),
    lambda d: d["rows"][0]["layout"][0].__setitem__(3, 1),
    lambda d: d["rows"][0]["queries"][0].update(ns=False),
    lambda d: d["rows"][0]["queries"][0].update(tickets=[2, 5]),
    lambda d: d["rows"][0]["queries"][0]["result"]["stats"].update(boxes=3),
    lambda d: d["rows"][0]["queries"][0]["result"].update(layout=[]),
    lambda d: d["rows"][0]["queries"].clear(),
    lambda d: d["rows"][0]["queries"].append(d["rows"][0]["queries"][0]),
    lambda d: d["rows"][1].update(why="IDLE"),
    lambda d: d["scans"].__setitem__(2, 27001),
    lambda d: d["case"].ledger.update({2: (2, 100000, 14040)}),
])
def test_reject_tampering(change):
    data = _fill()
    change(data)
    with pytest.raises(ValueError):
        validate(**data)
