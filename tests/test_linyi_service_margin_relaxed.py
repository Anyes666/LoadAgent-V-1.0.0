"""人工小题。独立穷举票到班次的全部映射，包括空班和无效车单。"""
from collections import Counter
from itertools import product
from random import Random
from types import SimpleNamespace

import pytest

from experiments.linyi_service_margin.relaxed import prepare


STEP = 43200
CLOCK = dict(step=STEP, ready=0, due=2 * STEP, response=1, gate=2, work=3, each=1)
MODES = ("volume", "area", "flat")


def _case(rows, kinds, vehicle=(4, 3, 2, 10), quota=4):
    customers = dict(enumerate(rows, 1))
    ledger = {}
    for i, row in customers.items():
        mass = sum(kinds[k][3] * q for k, q in row.items())
        volume = sum(kinds[k][0] * kinds[k][1] * kinds[k][2] * q for k, q in row.items())
        ledger[i] = sum(row.values()), mass, volume
    return SimpleNamespace(vehicle=vehicle, count=quota, kinds=kinds, customers=customers, ledger=ledger)


def _score(case, clock, scans, days, deadlines, mode, assignment):
    calendar = range(0, days * 86400 + clock["due"], clock["step"])
    length, width, height, capacity = case.vehicle
    slots = sorted(set(assignment))
    if len(slots) > case.count:
        return None
    remaining = list(case.customers)
    wait = 0
    for k in slots:
        if k not in range(len(calendar)):
            return None
        group = [i for i in remaining if assignment[i - 1] == k]
        if remaining[0] not in group or len(set(remaining[:remaining.index(group[-1])]) - set(group)) > 1:
            return None
        if sum(case.ledger[i][1] for i in group) > capacity:
            return None
        if sum(case.ledger[i][2] for i in group) > length * width * height:
            return None
        contents = Counter()
        for i in group:
            contents.update(case.customers[i])
            remaining.remove(i)
        if mode != "volume":
            area = 0
            for kind, q in contents.items():
                x, y, z, m, _, b = case.kinds[kind]
                if z > height or not ((x <= length and y <= width) or (y <= length and x <= width)):
                    return None
                if mode == "area" and z <= height // 2 and m * 10**7 <= b * x * y * 100:
                    q -= q // 2
                area += q * x * y
            if area > length * width:
                return None
        t = calendar[k]
        exit_s = t + clock["response"] + clock["gate"] + clock["work"] + clock["each"] * contents.total()
        for i in group:
            scan = scans[i - 1]
            if scan + clock["ready"] > t or exit_s > deadlines[i - 1] or exit_s - scan > clock["due"]:
                return None
            wait += exit_s - scan
    return len(slots), wait


def test_all_assignments_on_small_cases_and_reusable_manifest():
    rng = Random(314159)
    kinds = {1: (3, 2, 1, 2, 1, 40000), 2: (1, 2, 1, 1, 0, 20000), 3: (1, 1, 2, 2, 0, 500000)}
    for trial in range(45):
        n = 1 + trial % 5
        rows = [Counter(rng.choices(list(kinds), k=rng.randint(1, 3))) for _ in range(n)]
        case = _case(rows, kinds, quota=rng.randint(1, 4))
        clock = dict(CLOCK, ready=rng.randint(0, 3), each=rng.randint(0, 3))
        solver = prepare(case, clock)
        for _ in range(2):
            scans = sorted(rng.choice([0, 0, 1, STEP - 1, STEP, STEP + 1]) for _ in rows)
            deadlines = [s + rng.choice([STEP + 8, 2 * STEP, 3 * STEP]) for s in scans]
            for mode in MODES:
                args = case, clock, scans, 1, deadlines, mode
                scores = (_score(*args, plan) for plan in product(range(4), repeat=n))
                best = min((x for x in scores if x is not None), default=None)
                result = solver.solve(scans, 1, deadlines, mode)
                if best is None:
                    assert result is None
                    continue
                assert set(result) == {"trips", "total_wait_s", "loads"}
                assert (result["trips"], result["total_wait_s"]) == best
                loads = result["loads"]
                assert len(loads) == result["trips"]
                assert [r["slot"] for r in loads] == sorted({r["slot"] for r in loads})
                assert all(set(r) == {"slot", "tickets"} and r["tickets"] == sorted(r["tickets"]) for r in loads)
                tickets = sorted((i, r["slot"]) for r in loads for i in r["tickets"])
                assert [i for i, _ in tickets] == list(range(1, n + 1))
                assert _score(*args, [k for _, k in tickets]) == best


def test_more_trips_in_prefix_can_be_essential_to_finish_before_deadline():
    kinds = {k: (1, 1, 1, k, 0, 0) for k in (4, 6, 10)}
    case = _case([{k: 1} for k in (6, 6, 4, 4, 10)], kinds)
    clock = dict(CLOCK, due=6 * STEP)
    scans = (0, 0, 2 * STEP, 2 * STEP, 2 * STEP)
    solver = prepare(case, clock)
    for mode in MODES:
        limits = [6 * STEP] * 5
        assert solver.solve(scans, 1, limits, mode)["trips"] == 3
        # 两车发完前四票时，最早只剩班次 4。多发一车可腾出班次 3。
        limits[-1] = 3 * STEP + 7
        answer = solver.solve(scans, 1, limits, mode)
        assert answer["loads"] == [dict(slot=j, tickets=g) for j, g in enumerate([[1], [2], [3, 4], [5]])]
        case.count = 3
        assert prepare(case, clock).solve(scans, 1, limits, mode) is None


def test_one_skip_is_allowed_but_two_skips_and_bypassing_head_are_forbidden():
    case = _case([{1: 1}] * 4, {1: (1, 1, 1, 5, 0, 0)})
    solver = prepare(case, CLOCK)
    for urgent in (2, 3, 4):
        limits = [2 * STEP] * 4
        limits[urgent - 1] = 8
        result = solver.solve([0] * 4, 1, limits, "volume")
        if urgent == 4:
            assert result is None
        else:
            assert result["loads"][0] == dict(slot=0, tickets=[1, urgent])
        limits[urgent - 1] = 7
        assert solver.solve([0] * 4, 1, limits, "volume") is None


def test_ready_and_exit_boundaries_closed_calendar_and_idle_for_fewer_trips():
    unit = {1: (1, 1, 1, 1, 0, 0)}
    case = _case([{1: 1}], unit)
    clock = dict(CLOCK, ready=10)
    plan = prepare(case, clock)
    assert plan.solve([STEP - 10], 1, [STEP + 7], "flat")["total_wait_s"] == 17
    assert plan.solve([STEP - 10], 1, [STEP + 6], "flat") is None
    assert plan.solve([STEP - 9], 1, [STEP + 7], "flat") is None
    assert prepare(case, dict(clock, due=16)).solve([STEP - 10], 1, [STEP + 7], "flat") is None
    assert plan.solve([4 * STEP - 10], 1, [5 * STEP], "volume") is None
    pair = prepare(_case([{1: 1}] * 2, unit), CLOCK)
    result = pair.solve([0, 1], 1, [2 * STEP] * 2, "volume")
    assert result == dict(trips=1, total_wait_s=2 * STEP + 15, loads=[dict(slot=1, tickets=[1, 2])])


@pytest.mark.parametrize("bearing,height,possible", [(25000, 2, True), (24999, 2, False), (25000, 1, False)])
def test_stacking_pools_tickets_but_checks_bearing_and_height(bearing, height, possible):
    # 单箱须旋转入车，两层承压临界值恰好为 25000。四箱须跨票配对才能合车。
    case = _case([{1: 3}, {1: 1}], {1: (2, 4, 1, 2, 1, bearing)}, vehicle=(8, 2, height, 20))
    plan = prepare(case, CLOCK)
    result = plan.solve([0, 0], 1, [2 * STEP] * 2, "area")
    if possible:
        assert result["trips"] == 1
    else:
        assert result is None
    assert plan.solve([0, 0], 1, [2 * STEP] * 2, "flat") is None


def test_double_height_can_bind_when_total_volume_still_fits():
    # 四箱总体积 64 小于车容 72。单层只能摆三箱，两层高度 4 超过车高 3。
    case = _case([{1: 3}, {1: 1}], {1: (2, 4, 2, 2, 0, 25000)}, vehicle=(12, 2, 3, 20))
    plan = prepare(case, CLOCK)
    assert plan.solve([0, 0], 1, [2 * STEP] * 2, "volume")["trips"] == 1
    assert plan.solve([0, 0], 1, [2 * STEP] * 2, "area")["trips"] == 2


def test_sixty_unit_tickets_have_three_distinct_known_optima():
    clock = dict(CLOCK, step=1000, due=10000)
    case = _case([{1: 1}] * 60, {1: (1, 1, 1, 1, 0, 100000)}, vehicle=(10, 1, 3, 100), quota=6)
    plan = prepare(case, clock)
    for mode, capacity in zip(MODES, (30, 20, 10)):
        # 达到容量下界时每车必满，最小等待要求从零班起连续出车。
        trips = 60 // capacity
        wait = sum(capacity * (k * 1000 + 6 + capacity) for k in range(trips))
        result = plan.solve([0] * 60, 1, [10000] * 60, mode)
        assert (result["trips"], result["total_wait_s"]) == (trips, wait)
        assert [len(row["tickets"]) for row in result["loads"]] == [capacity] * trips
        assert sorted(i for row in result["loads"] for i in row["tickets"]) == list(range(1, 61))


def test_same_dimensions_cannot_merge_different_kinds_and_no_hidden_geometry():
    kind = (2, 4, 1, 2, 0, 25000)
    case = _case([{1: 1}, {2: 1}], {1: kind, 2: kind}, vehicle=(4, 2, 2, 10))
    plan = prepare(case, CLOCK)
    for mode, expected in zip(MODES, (1, 2, 2)):
        assert plan.solve([0, 0], 1, [2 * STEP] * 2, mode)["trips"] == expected
    # 两个 2×2 正方形都能单独放进 3×3，面积总和也不超限，但无法并排摆下。
    loose = prepare(_case([{1: 2}], {1: (2, 2, 1, 1, 0, 0)}, vehicle=(3, 3, 1, 10)), CLOCK)
    assert loose.solve([0], 1, [STEP], "flat")["trips"] == 1
    for dims in ((5, 1, 1), (1, 1, 3)):
        over = prepare(_case([{1: 1}], {1: (*dims, 1, 0, 0)}), CLOCK)
        assert over.solve([0], 1, [STEP], "volume")["trips"] == 1
        for mode in ("area", "flat"):
            assert over.solve([0], 1, [STEP], mode) is None


def test_empty_batch_quota_and_bad_inputs():
    empty = prepare(_case([], {}, quota=0), CLOCK)
    assert empty.solve([], 0, [], "area") == dict(trips=0, total_wait_s=0, loads=[])
    case = _case([{1: 1}] * 2, {1: (1, 1, 1, 2, 0, 0)}, quota=0)
    solver = prepare(case, CLOCK)
    assert solver.solve([0, 0], 1, [STEP] * 2, "area") is None
    with pytest.raises(ValueError, match="mode"):
        solver.solve([0, 0], 1, [STEP] * 2, "physical")
    with pytest.raises(ValueError, match="scans"):
        solver.solve([1, 0], 1, [STEP] * 2, "area")
    with pytest.raises(ValueError, match="deadlines"):
        solver.solve([0, 0], 1, [STEP], "area")
    with pytest.raises(ValueError, match="step"):
        prepare(case, dict(CLOCK, step=8))
    case.ledger[1] = (1, 2, 3)
    with pytest.raises(ValueError, match="ledger"):
        prepare(case, CLOCK)
