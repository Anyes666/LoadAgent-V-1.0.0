"""仅使用人工票据。小网格按每票的班次向量穷举，独立检查目标和见证路径。"""

from itertools import product
from types import SimpleNamespace

import pytest

from experiments.linyi_service_margin.delay import solve


STEP = 14_400
CLOCK = dict(step=STEP, due=172_800, ready=1800, response=1800, gate=45, work=415, each=30)


def _case(boxes, quota):
    return SimpleNamespace(count=quota, ledger={i: (b, 0, 0) for i, b in enumerate(boxes, 1)})


def _yes(group):
    return 1


def test_same_slot_later_exit_and_fewer_than_target():
    args = _case([1, 1], 2), [0, 0], 1, CLOCK, [16690, 31090], _yes
    assert solve(*args, 1, True, True) == dict(
        delta_s=30, trips=1, total_wait_s=33440, loads=[dict(slot=1, tickets=[1, 2])])
    assert solve(*args, 3, True, True) == dict(
        delta_s=0, trips=2, total_wait_s=47780,
        loads=[dict(slot=1, tickets=[1]), dict(slot=2, tickets=[2])])


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_cross_slot_cap_is_on_actual_exit_seconds(offset):
    # 两车均须恰好占 25 格，首车只能取 1、2。第 3、4 票因此跨一班。
    # R 原车单为 (1,3,4)、(2)、(5)。调换首末票箱数改变两车的作业时间差。
    widths = (0, 5, 20, 7, 5, 13)
    boxes = [2, 1, 1, 1, 2 + offset]
    clock = dict(CLOCK, each=1)

    def classify(group):
        return 1 if sum(widths[i] for i in group) <= 25 else -1

    reference = [16664, 31061, 16664, 16664, 45462 + offset]
    args = _case(boxes, 3), [0] * 5, 1, clock, reference, classify, 2
    assert solve(*args, True, True) is None
    result = solve(*args, False, True)
    if offset > 0:
        assert result is None
    else:
        assert result == dict(
            delta_s=STEP + offset, trips=2, total_wait_s=2 * 16663 + 3 * (31064 + offset),
            loads=[dict(slot=1, tickets=[1, 2]), dict(slot=2, tickets=[3, 4, 5])])


def test_peak_binds_and_readiness_is_inclusive():
    # 第 2 票恰在第一班齐备。若上限为 16690 秒，第 1 票不能多等 30 秒。
    args = _case([1, 1], 2), [1, STEP], 1, dict(CLOCK, ready=0)
    assert solve(*args, [16690, 31090], _yes, 1, False, True) is None
    assert solve(*args, [16690, 45490], _yes, 1, True, True)["delta_s"] == 30
    assert solve(*args[:3], CLOCK, [16690, 45490], _yes, 1, True, True) is None


def test_unknown_is_optimistic_only_and_does_not_prune_larger_groups():
    args = _case([1, 1], 2), [0, 0], 1, CLOCK, [16690, 31090]

    def singles(g):
        return int(len(g) == 1)

    assert solve(*args, singles, 1, True, False)["delta_s"] == 30
    assert solve(*args, singles, 1, True, True) is None
    assert solve(*args, lambda g: int(len(g) == 2), 1, True, True)["delta_s"] == 30
    assert solve(*args, lambda g: -1, 2, True, False) is None


def test_must_include_head_and_cannot_skip_two():
    args = _case([1] * 4, 2), [0] * 4, 1, CLOCK, [31090] * 4

    def one_skip(group):
        return int(group in ((1, 3), (2, 4)))

    def two_skips_or_missing_head(group):
        return int(group in ((1, 4), (2, 3)))

    # 同一 31090 秒上限装两票须 31120 秒，不能把两车塞入一班。
    assert solve(*args, one_skip, 2, True, True) is None
    args = (*args[:4], [31120] * 4)
    assert solve(*args, one_skip, 2, True, True)["loads"] == [
        dict(slot=1, tickets=[1, 3]), dict(slot=2, tickets=[2, 4])]
    assert solve(*args, two_skips_or_missing_head, 2, True, True) is None


def test_quota_empty_calendar_and_input_contract():
    assert solve(_case([], 0), [], 1, CLOCK, [], _yes, 0, True, True) == dict(
        delta_s=0, trips=0, total_wait_s=0, loads=[])
    case = _case([1], 1)
    assert solve(case, [0], 1, CLOCK, [16690], _yes, 0, False, True) is None
    assert solve(_case([1], 0), [0], 1, CLOCK, [16690], _yes, 1, False, True) is None
    zero_lag = dict(CLOCK, response=0, gate=0, work=0, each=0, due=STEP)
    assert solve(case, [0], 0, zero_lag, [STEP], _yes, 1, True, True) is None
    assert solve(case, [0], 1, zero_lag, [STEP], _yes, 1, True, True)["delta_s"] == 0
    with pytest.raises(ValueError, match="step"):
        solve(case, [0], 1, dict(CLOCK, each=STEP - 2260), [16690], _yes, 1, True, True)
    with pytest.raises(ValueError, match="reference"):
        solve(case, [0], 1, CLOCK, [172801], _yes, 1, True, True)
    with pytest.raises(ValueError, match="scans"):
        solve(_case([1, 1], 2), [1, 0], 1, CLOCK, [16690] * 2, _yes, 1, True, True)
    with pytest.raises(ValueError, match="classify"):
        solve(case, [0], 1, CLOCK, [16690], lambda g: -2, 1, True, True)


def _enumerate(boxes, scans, reference, classify, same_slot, certified):
    peak = max(b - a for a, b in zip(scans, reference))
    # 第 4 班为最后一个原班。最迟多等四小时，逐票任取第 0 至 5 班。
    for slots in product(range(6), repeat=4):
        remaining = [1, 2, 3, 4]
        exits = [0] * 4
        path = []
        for slot in sorted(set(slots)):
            group = tuple(i for i in remaining if slots[i - 1] == slot)
            if remaining[0] not in group or remaining.index(group[-1]) > len(group):
                break
            if classify(group) < int(certified):
                break
            if any(scans[i - 1] + 1800 > slot * STEP for i in group):
                break
            end = slot * STEP + 2260 + 30 * sum(boxes[i - 1] for i in group)
            for i in group:
                remaining.remove(i)
                exits[i - 1] = end
            path.append((slot, group))
        else:
            if any(t - a > min(172800, peak) for t, a in zip(exits, scans)):
                continue
            if same_slot and any(t // STEP > b // STEP for t, b in zip(exits, reference)):
                continue
            delta = max(0, max(t - b for t, b in zip(exits, reference)))
            if delta <= 14400:
                yield delta, len(path), sum(exits) - sum(scans), tuple(path)


@pytest.mark.parametrize("same_slot,certified", list(product((True, False), repeat=2)))
def test_exhaustive_ticket_slot_grid(same_slot, certified):
    for boxes in product((1, 2), repeat=4):
        case = _case(boxes, 4)
        reference = [i * STEP + 2260 + 30 * b for i, b in enumerate(boxes, 1)]

        def classify(group):
            if sum(boxes[i - 1] for i in group) > 4:
                return -1
            return int(len(group) == 1 or sum(group) % 3 != 0)

        for scans in ([0] * 4, [0, 500, 12601, 27001]):
            paths = list(_enumerate(boxes, scans, reference, classify, same_slot, certified))
            for target in (1, 2, 3, 4):
                valid = [p for p in paths if p[1] <= min(case.count, target)]
                result = solve(case, scans, 1, CLOCK, reference, classify, target, same_slot, certified)
                if not valid:
                    assert result is None
                    continue
                assert result["delta_s"] == min(p[0] for p in valid)
                path = tuple((v["slot"], tuple(v["tickets"])) for v in result["loads"])
                assert (result["delta_s"], result["trips"], result["total_wait_s"], path) in valid
