"""人工小题。穷举日历与票号子集，不复用动态规划的转移、剪枝或状态。"""

from itertools import combinations
from random import Random
from types import SimpleNamespace

import pytest

from experiments.linyi_frontier.crosscheck import solve


STEP = 21600
CLOCK = dict(step=STEP, ready=0, due=2 * STEP, response=1, gate=2, work=3, each=1)


def _case(count, boxes):
    return SimpleNamespace(count=count, ledger={i: (b, 0, 0) for i, b in enumerate(boxes, 1)})


def _yes(group):
    return 1


def _enumerate(case, scans, days, clock, deadlines, classify):
    calendar = range(0, 86400 * days + clock["due"], clock["step"])
    answers = [None, None]

    def visit(remaining, slot, trips, wait, proved):
        if not remaining:
            for k in range(2 if proved else 1):
                if answers[k] is None or (trips, wait) < answers[k]:
                    answers[k] = trips, wait
            return
        if slot == len(calendar) or trips == case.count:
            return
        visit(remaining, slot + 1, trips, wait, proved)
        t = calendar[slot]
        for size in range(1, len(remaining) + 1):
            for group in combinations(remaining, size):
                if remaining[0] not in group or remaining.index(group[-1]) > size:
                    continue
                if any(t < scans[i - 1] + clock["ready"] for i in group):
                    continue
                depart = t + clock["response"] + clock["gate"] + clock["work"]
                depart += sum(case.ledger[i][0] * clock["each"] for i in group)
                if any(depart > deadlines[i - 1] or depart - scans[i - 1] > clock["due"]
                       for i in group):
                    continue
                status = classify(group)
                if status == -1:
                    continue
                rest = [i for i in remaining if i not in group]
                delay = sum(depart - scans[i - 1] for i in group)
                visit(rest, slot + 1, trips + 1, wait + delay, proved and status == 1)

    visit(list(range(1, len(scans) + 1)), 0, 0, 0, True)
    return tuple(answers)


def test_idle_to_save_a_trip_even_when_two_trips_wait_less():
    args = _case(2, [1, 1]), (0, 10), 1, CLOCK, (STEP + 8,) * 2
    assert solve(*args, lambda g: int(len(g) == 1)) == ((1, 2 * STEP + 6), (2, STEP + 4))
    assert solve(*args, lambda g: int(len(g) == 2)) == ((1, 2 * STEP + 6),) * 2
    assert solve(*args, lambda g: 0) == ((1, 2 * STEP + 6), None)


def test_equal_trip_counts_have_different_minimum_wait():
    def classify(group):
        if len(group) > 2:
            return -1
        return int(len(group) == 1 or group == (2, 3))

    args = _case(2, [1] * 3), (0,) * 3, 1, CLOCK, (2 * STEP,) * 3
    assert solve(*args, classify) == ((2, STEP + 23), (2, 2 * STEP + 23))


def test_deadline_for_nonhead_forces_one_skip_and_head_is_mandatory():
    args = _case(2, [1] * 3), (0,) * 3, 1, CLOCK
    assert solve(*args, (STEP + 7, STEP + 7, 8), _yes) == ((2, STEP + 23),) * 2
    assert solve(*args, (STEP + 7, STEP + 7, 7), _yes) == (None, None)


def test_two_skips_cannot_create_a_certificate():
    def classify(group):
        if len(group) > 2:
            return -1
        return int(group in ((1, 4), (2, 3)))

    args = _case(2, [1] * 4), (0,) * 4, 1, CLOCK, (2 * STEP,) * 4
    assert solve(*args, classify) == ((2, 2 * STEP + 32), None)


def test_calendar_and_deadline_boundaries():
    case = _case(1, [1])
    clock = dict(CLOCK, ready=10)
    assert solve(case, (STEP - 10,), 1, clock, (STEP + 7,), _yes) == ((1, 17),) * 2
    assert solve(case, (STEP - 10,), 1, clock, (STEP + 6,), _yes) == (None, None)
    assert solve(case, (STEP - 10,), 1, dict(clock, due=16), (STEP + 7,), _yes) == (None, None)
    zero = dict(clock, due=STEP, ready=1, response=0, work=0, gate=0, each=0)
    assert solve(case, (86400,), 1, zero, (86400 + STEP,), _yes) == (None, None)


def test_no_quota_and_insufficient_quota():
    assert solve(_case(0, []), (), 1, CLOCK, (), _yes) == ((0, 0),) * 2
    assert solve(_case(0, [2]), (0,), 1, CLOCK, (STEP,), _yes) == (None, None)

    def classify(group):
        assert len(group) <= 3  # 所有三票组均严格不可装。
        return -1 if len(group) >= 3 else 1

    args = _case(2, [1] * 5), (0,) * 5, 1, CLOCK, (2 * STEP,) * 5
    assert solve(*args, classify) == (None, None)


def test_invalid_model_contract():
    with pytest.raises(ValueError, match="step"):
        solve(_case(1, [STEP - 6]), (0,), 1, CLOCK, (STEP,), _yes)
    with pytest.raises(ValueError, match="scans"):
        solve(_case(2, [1, 2]), (2, 1), 1, CLOCK, (STEP,) * 2, _yes)
    with pytest.raises(ValueError, match="deadlines"):
        solve(_case(1, [1]), (0,), 1, CLOCK, (), _yes)
    with pytest.raises(ValueError, match="classify"):
        solve(_case(1, [1]), (0,), 1, CLOCK, (STEP,), lambda g: -2)


def test_exhaustive_schedules_on_seeded_small_cases():
    rng = Random(31927)
    for trial in range(120):
        n = rng.randint(1, 6)
        case = _case(rng.randint(1, 4), [rng.randint(1, 4) for _ in range(n)])
        scans = tuple(sorted(rng.randrange(7) * (STEP // 2) for _ in range(n)))
        deadlines = tuple(s + rng.choice((STEP, STEP + 9, 2 * STEP)) for s in scans)
        clock = dict(CLOCK, ready=rng.choice((0, 1, STEP // 2)), each=rng.randint(0, 3))
        capacity = rng.randint(3, 10)

        def classify(group):
            if sum(case.ledger[i][0] for i in group) > capacity:
                return -1
            return int((sum(i * i for i in group) + trial) % 3 != 0)

        args = case, scans, 1, clock, deadlines, classify
        assert solve(*args) == _enumerate(*args), trial
