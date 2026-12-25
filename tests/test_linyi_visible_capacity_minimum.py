"""仅用人工票、人工时钟验证可见队列下界。"""
import json
from math import prod

import pytest

from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle
from experiments.linyi_visible_capacity.minimum import analyze


CLOCK = dict(step=100, ready=0, due=400, response=1, gate=2, work=3, each=1)
UNIT = Kind(1, 1, 1, 1, 0, 0)
TRUCK = Vehicle(4, 2, 2, 10)


def _case(rows, kinds=None, vehicle=TRUCK, count=2):
    kinds = {1: UNIT} if kinds is None else kinds
    customers = dict(enumerate(rows, 1))
    ledger = {i: (sum(row.values()), sum(q * kinds[k][3] for k, q in row.items()),
                  sum(q * prod(kinds[k][:3]) for k, q in row.items()))
              for i, row in customers.items()}
    return Case(vehicle, count, kinds, customers, ledger)


def test_empty_queue_and_no_remaining_vehicles():
    assert analyze(_case([], count=0), [], CLOCK, 30) == dict(
        pooled=0, volume=0, area=0, plan=[], state="OPEN")
    result = analyze(_case([{1: 1}], count=0), [0], CLOCK, 0)
    assert result == dict(pooled=1, volume=1, area=1, plan=[[0, [1]]], state="SHORT")
    assert json.loads(json.dumps(result)) == result


def test_first_slot_moves_but_old_deadline_does_not():
    case = _case([{1: 1}])
    assert analyze(case, [0], dict(CLOCK, due=107), 1)["plan"] == [[1, [1]]]
    for due, first in [(106, 1), (107, 2), (107, 10**12)]:
        assert analyze(case, [0], dict(CLOCK, due=due), first) == dict(
            pooled=1, volume=None, area=None, plan=[], state="IMPOSSIBLE")


def test_future_registration_still_controls_release_to_the_second():
    case = _case([{1: 1}] * 2)
    c = dict(CLOCK, ready=5, due=111)
    assert analyze(case, [0, 95], c, 0)["plan"] == [[1, [1, 2]]]
    assert analyze(case, [0, 96], c, 0)["plan"] == [[1, [1]], [2, [2]]]
    assert analyze(case, [0, 96], dict(c, due=110), 0)["state"] == "IMPOSSIBLE"


def test_far_calendar_at_exact_midnight_with_zero_service_and_zero_slack():
    c = dict(CLOCK, response=0, gate=0, work=0, each=0, due=0)
    scan = 86400 * 10**12
    assert analyze(_case([{1: 1}]), [scan], c, 0)["plan"] == [[scan // 100, [1]]]


def test_must_keep_head_and_can_leave_only_one_hole():
    kinds = {m: UNIT._replace(mass100=m) for m in (4, 5, 6)}
    result = analyze(_case([{m: 1} for m in (6, 6, 4, 4)], kinds), [0] * 4, CLOCK, 0)
    assert result == dict(pooled=2, volume=2, area=2, plan=[[0, [1, 3]], [1, [2, 4]]], state="OPEN")
    # 若绕开队首，或连跳两票，便能错误地安排为两车。
    case = _case([{m: 1} for m in (6, 5, 5, 4)], kinds)
    result = analyze(case, [0] * 4, CLOCK, 0)
    assert (result["pooled"], result["volume"], result["area"], result["state"]) == (2, 3, 3, "SHORT")
    assert sorted(i for _, group in result["plan"] for i in group) == [1, 2, 3, 4]


@pytest.mark.parametrize("bearing,height,trips", [(25000, 2, 1), (24999, 2, 2), (25000, 1, 2)])
def test_cross_ticket_stacking_requires_bearing_and_height(bearing, height, trips):
    # 单箱须水平旋转。两票各一箱，承压临界值等于 25000。
    box = Kind(2, 4, 1, 2, 1, bearing)
    case = _case([{1: 1}] * 2, {1: box}, TRUCK._replace(height=height), count=1)
    result = analyze(case, [0, 0], CLOCK, 0)
    assert result["pooled"] == result["area"] == trips
    assert result["volume"] == (1 if height == 2 else 2)
    assert result["state"] == ("OPEN" if trips == 1 else "SHORT")


def test_different_kinds_cannot_share_a_stack_and_single_ticket_cannot_split():
    box = Kind(2, 4, 1, 2, 0, 25000)
    case = _case([{1: 1, 2: 1}], {1: box, 2: box})
    assert analyze(case, [0], CLOCK, 0) == dict(
        pooled=2, volume=1, area=None, plan=[], state="IMPOSSIBLE")


def test_height_and_bearing_do_not_authorize_a_third_layer():
    case = _case([{1: 1}] * 3, {1: Kind(4, 2, 1, 2, 0, 100000)},
                 TRUCK._replace(height=3))
    result = analyze(case, [0, 0, 0], CLOCK, 0)
    assert (result["pooled"], result["volume"], result["area"]) == (2, 1, 2)


def test_pooled_volume_still_counts_all_of_an_oversize_box():
    case = _case([{1: 1}], {1: UNIT._replace(height=17)})
    assert analyze(case, [0], CLOCK, 0) == dict(
        pooled=2, volume=None, area=None, plan=[], state="IMPOSSIBLE")


@pytest.mark.parametrize("dims", [(5, 1, 1), (1, 1, 3), (1, 5, 1)])
def test_oversize_box_fails_area_only(dims):
    case = _case([{1: 1}], {1: Kind(*dims, 1, 0, 0)})
    assert analyze(case, [0], CLOCK, 0) == dict(
        pooled=1, volume=1, area=None, plan=[], state="IMPOSSIBLE")


def test_exact_integer_ceiling_and_unsplittable_overweight_order():
    capacity = 2**54
    case = _case([{1: 1}], {1: UNIT._replace(mass100=capacity + 1)},
                 TRUCK._replace(payload100=capacity))
    assert analyze(case, [0], CLOCK, 0) == dict(
        pooled=2, volume=None, area=None, plan=[], state="IMPOSSIBLE")


def test_open_is_no_geometric_guarantee_and_unseen_kinds_are_ignored():
    # 两个 2×2 底面无法并排放进 3×3，面积松弛仍允许。未用的箱型不能影响结果。
    case = _case([{1: 2}], {1: Kind(2, 2, 1, 1, 0, 0), 2: None}, Vehicle(3, 3, 1, 10))
    assert analyze(case, [0], CLOCK, 0)["state"] == "OPEN"


def test_reject_bad_clocks_and_dimensions_even_when_quota_zero():
    case = _case([{1: 1}] * 2, count=0)
    for scans in (None, [0], [1, 0], [-1, 0], [0, False], [0.0, 1]):
        with pytest.raises(ValueError, match="scans"):
            analyze(case, scans, CLOCK, 0)
    for value in (-1, True, 1.0):
        with pytest.raises(ValueError, match="first_slot"):
            analyze(case, [0, 0], CLOCK, value)
        with pytest.raises(ValueError, match="count"):
            analyze(case._replace(count=value), [0, 0], CLOCK, 0)
    for field in CLOCK:
        with pytest.raises(ValueError):
            analyze(case, [0, 0], dict(CLOCK, **{field: False}), 0)
    with pytest.raises(ValueError, match="step"):
        analyze(case, [0, 0], dict(CLOCK, step=8), 0)
    with pytest.raises(ValueError, match="step"):
        analyze(case, [0, 0], {}, 0)
    for invalid in (case._replace(vehicle=TRUCK._replace(length=4.0)),
                    case._replace(vehicle=TRUCK[:3]),
                    case._replace(kinds={1: UNIT._replace(width=True)}),
                    case._replace(kinds={1: UNIT[:3]}),
                    case._replace(kinds={1: UNIT._replace(fragile=2)}),
                    case._replace(kinds={}),
                    case._replace(ledger={1: (1, 1, 1), 2: (1, 1, 1.0)}),
                    case._replace(customers={1: {1: 1}, 3: {1: 1}})):
        with pytest.raises(ValueError):
            analyze(invalid, [0, 0], CLOCK, 0)
