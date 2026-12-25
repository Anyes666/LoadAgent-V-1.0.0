"""用人工票穷举所有班次和子集，核对面积松弛的部分发运上限与见证。"""
from collections import Counter
from itertools import combinations
from math import prod
from random import Random

import pytest

from experiments.linyi_joint_check.policy import Ticket
from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle
from experiments.linyi_visible_capacity.screen import View, assess, partial


CLOCK = dict(step=20, ready=1, response=1, gate=1, work=1, each=1, due=65)
CAR = Vehicle(3, 2, 2, 6)
KINDS = {
    1: Kind(1, 3, 1, 2, 0, 100000),  # 旋转后可装，只有此型可两层
    2: Kind(2, 2, 1, 1, 0, 0),
    3: Kind(1, 1, 1, 5, 0, 0),
    4: Kind(4, 1, 1, 1, 0, 0),  # 超长
    5: Kind(1, 1, 1, 1, 0, 0),
}


def _tickets(rows, scans):
    return tuple(Ticket(i * 3, scan, dict(Counter(row)), len(row),
                        sum(KINDS[k].mass100 for k in row),
                        sum(prod(KINDS[k][:3]) for k in row))
                 for i, (row, scan) in enumerate(zip(rows, scans, strict=True), 1))


def _enumerate(jobs, first, c):
    """穷举至最后一票截止，允许任意空班。保留所有可行前缀，包括主动停止。"""
    end = max((t.scan + c["due"] for t in jobs), default=0)
    plans = {}

    def visit(queue, slot, path):
        plans[path] = len(jobs) - len(queue)
        now = slot * c["step"]
        if not queue or now > end:
            return
        visit(queue, slot + 1, path)
        for size in range(1, len(queue) + 1):
            for group in combinations(queue, size):
                if queue[0] not in group:
                    continue
                if sum(i < group[-1] and i not in group for i in queue) > 1:
                    continue
                boxes = Counter()
                for i in group:
                    boxes.update(jobs[i - 1].demand)
                exit_time = now + c["response"] + c["gate"] + c["work"] + c["each"] * boxes.total()
                if any(now < jobs[i - 1].scan + c["ready"] or
                       exit_time > jobs[i - 1].scan + c["due"] for i in group):
                    continue
                # 独立按上述五种人工箱型直接计数，同型跨票合并后才取整。
                a, b, d, bad, e = (boxes[k] for k in range(1, 6))
                if bad or 2*a + b + 5*d + e > 6 or 3*a + 4*b + d + e > 12:
                    continue
                if 3*((a + 1)//2) + 4*b + d + e > 6:
                    continue
                visit([i for i in queue if i not in group], slot + 1, path + ((slot, group),))

    visit(list(range(1, len(jobs) + 1)), first, ())
    return plans


def _check(jobs, quota, first=1, c=CLOCK, action=(), layout=()):
    kinds = {k: KINDS[k] for t in jobs for k in t.demand}
    view = View(first - 1, CAR, quota, c, kinds, jobs)
    left = tuple(t for t in jobs if t.number not in action)
    budget = quota - int(bool(action))
    local = Case(CAR, budget, kinds, {i: t.demand for i, t in enumerate(left, 1)},
                 {i: t[3:] for i, t in enumerate(left, 1)})
    plans = _enumerate(left, first, c)
    best = max(n for path, n in plans.items() if len(path) <= budget)
    minimum = min((len(path) for path, n in plans.items() if n == len(left)), default=None)
    expected = "IMPOSSIBLE" if minimum is None else "SHORT" if minimum > budget else "OPEN"

    def verify(plan, count, limit, public=False):
        indices = {t.number if public else i: i for i, t in enumerate(left, 1)}
        path = tuple((slot, tuple(indices[j] for j in group)) for slot, group in plan)
        assert len(path) <= limit and plans[path] == count

    result = partial(local, tuple(t.scan for t in left), c, first)
    assert result["max_sent"] == best
    verify(result["relaxed_plan"], best, budget)
    # 分层数值按恰好用车数统计，全部发完即可停止。
    last = min(budget, max(map(len, plans))) if minimum is None else min(budget, minimum)
    assert result["max_by_used"] == [
        max(n for path, n in plans.items() if len(path) == used) for used in range(last + 1)]

    report = assess(view, action, layout)
    assert (report["known_left"], report["quota"]) == (len(left), budget)
    assert (report["state"], report["area"]) == (expected, minimum)
    assert report["lower_missing"] == len(left) - best
    verify(report["public_plan"], best, budget, public=True)
    if minimum is None:
        assert report["plan"] == []
    else:
        verify(report["plan"], len(left), minimum)
    return best


@pytest.mark.parametrize("rows,scans,quota,due,expected", [
    ([], [], 0, 65, 0),
    ([(5,)], [0], 0, 65, 0),
    ([(4,), (5,), (5,)], [0, 0, 0], 3, 65, 0),  # 超长队首不能丢弃
    ([(5,), (4,), (5,), (5,)], [0]*4, 2, 65, 3),  # 跳过后仍在队首
    ([(3,), (3,), (5,)], [0]*3, 1, 65, 2),  # 必须取非连续子集
    ([(3,), (3,), (3,), (5,)], [0]*4, 1, 65, 1),  # 不能连跳两票
    ([(1,), (1,), (5, 5)], [0]*3, 1, 65, 3),  # 合并同型，重量恰好达限
    ([(2,), (2,)], [0, 0], 1, 65, 1),  # 体积足够，面积超限
    ([(5,), (5, 5)], [0, 39], 1, 46, 2),  # 首班可发但等待更优，离场恰逢截止
    ([(5,), (5, 5)], [0, 39], 1, 45, 1),
    ([(5,), (5, 5)], [0, 40], 1, 46, 1),  # 晚一秒齐备
    ([(5,), (5,)], [0, 19], 2, 23, 0),  # 队首超期，后票无法绕过
    # 恰用一车可跳过第 2 票发四票，恰用两车须首班发前两票，次班只来得及发一票。
    ([(5,), (3,), (5,), (5,), (5,)], [0, 0, 17, 17, 17], 2, 27, 4),
])
def test_partial_boundaries(rows, scans, quota, due, expected):
    assert _check(_tickets(rows, scans), quota, c=dict(CLOCK, due=due)) == expected


def test_current_dispatch_consumes_quota_and_remaps_the_skipped_ticket():
    jobs = _tickets([(5,), (3,), (5,), (3,), (5,)], [0]*5)
    layout = [(3, 5, 1, 0, 0, 0, 1, 1, 1), (9, 5, 1, 1, 0, 0, 1, 1, 1)]
    assert _check(jobs, 2, first=2, action=(3, 9), layout=layout) == 2


def test_seeded_small_queues_against_every_feasible_prefix():
    rng = Random(20261217)
    for _ in range(120):
        n = rng.randint(1, 5)
        rows = [rng.choice(((1,), (2,), (3,), (5,), (1, 5), (5, 5))) for _ in range(n)]
        scans = sorted(rng.choices([0, 1, 18, 19, 20, 39, 40, 41, 59], k=n))
        c = dict(CLOCK, ready=rng.randrange(3), due=rng.randint(20, 85))
        _check(_tickets(rows, scans), rng.randint(0, n), rng.randint(1, 3), c)
