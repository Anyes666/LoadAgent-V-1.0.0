"""只使用人工箱型和时钟。小例子逐班逐子集穷举，不调用主求解器。"""
from itertools import combinations, product
from unittest import TestCase

from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle
from experiments.linyi_visible_capacity.independent import audit


CLOCK = dict(step=10, ready=1, response=1, gate=1, work=1, each=1, due=34)
CAR = Vehicle(3, 2, 2, 7)
KINDS = {1: Kind(1, 3, 1, 3, 1, 100000),  # 须旋转，恰好能叠两层
         2: Kind(2, 2, 2, 2, 0, 0),
         3: Kind(1, 2, 1, 5, 0, 0)}


def _case(types, count=1, kinds=KINDS, car=CAR):
    return Case(car, count, kinds, {i: {k: 1} for i, k in enumerate(types, 1)}, {})


def _brute(types, scans, first_slot):
    """每票一箱，只有 1 型可叠。枚举等待、派车及所有选票组合。"""
    def load(ids):
        a, b, d = ([types[i-1] for i in ids].count(k) for k in (1, 2, 3))
        return 3*a + 2*b + 5*d, 3*a + 8*b + 2*d, 3*((a+1)//2) + 4*b + 2*d

    def schedule(q, slot, area):
        if not q:
            return []
        if 10*slot + 4 > scans[q[0]-1] + 34:
            return None
        best = schedule(q, slot + 1, area)
        for size in range(1, len(q)+1):
            for group in combinations(q, size):
                if q[0] not in group or sum(i < group[-1] and i not in group for i in q) > 1:
                    continue
                if any(10*slot < scans[i-1]+1 or 10*slot+3+size > scans[i-1]+34 for i in group):
                    continue
                m, v, f = load(group)
                if m > 7 or v > 12 or (area and f > 6):
                    continue
                tail = schedule([i for i in q if i not in group], slot+1, area)
                if tail is not None and (best is None or 1 + len(tail) < len(best)):
                    best = [[slot, list(group)], *tail]
        return best

    queue = list(range(1, len(types)+1))
    m, v, f = load(queue)
    pooled = max((m+6)//7, (v+11)//12, (f+5)//6)
    light = schedule(queue, first_slot, False)
    plan = schedule(queue, first_slot, True)
    return dict(pooled=pooled, volume=None if light is None else len(light),
                area=None if plan is None else len(plan), plan=plan or [],
                state="IMPOSSIBLE" if plan is None else "SHORT" if len(plan) > 1 else "OPEN")


class IndependentAudit(TestCase):
    def test_all_tiny_type_sequences_and_slot_subsets(self):
        for n in range(1, 5):
            for types in product((1, 2, 3), repeat=n):
                for scans, first in [([0]*n, 0), ([0, 9, 10, 21][:n], 2)]:
                    with self.subTest(types=types, scans=scans, first=first):
                        self.assertTrue(audit(_case(types), scans, CLOCK, first, _brute(types, scans, first)))

    def test_empty_visible_queue_and_zero_budget(self):
        answer = dict(pooled=0, volume=0, area=0, plan=[], state="OPEN")
        self.assertTrue(audit(_case([], 0), [], CLOCK, 7, answer))
        answer = dict(pooled=1, volume=1, area=1, plan=[[1, [1, 2]]], state="SHORT")
        self.assertTrue(audit(_case([1, 1], 0), [0, 0], CLOCK, 0, answer))

    def test_aggregate_then_round_and_exact_bearing_boundary(self):
        # 两个跨票的 1 型共占 3，另有一个不叠放的 3 型。
        kinds = {**KINDS, 3: KINDS[3]._replace(mass100=1)}
        answer = dict(pooled=1, volume=1, area=1, plan=[[1, [1, 2, 3]]], state="OPEN")
        self.assertTrue(audit(_case([1, 1, 3], kinds=kinds), [0]*3, CLOCK, 1, answer))
        kinds[1] = kinds[1]._replace(bearing7=99999)
        case = _case([1, 1, 3], kinds=kinds)
        split = dict(pooled=2, volume=1, area=2, plan=[[1, [1, 3]], [2, [2]]], state="SHORT")
        self.assertTrue(audit(case, [0]*3, CLOCK, 1, split))

    def test_area_witness_cannot_use_volume_only(self):
        kinds = {1: Kind(2, 2, 1, 1, 0, 0), 2: Kind(1, 1, 1, 1, 0, 0)}
        case = _case([1, 2, 1], kinds=kinds)
        answer = dict(pooled=2, volume=1, area=2, plan=[[1, [1, 2]], [2, [3]]], state="SHORT")
        self.assertTrue(audit(case, [0]*3, CLOCK, 1, answer))
        with self.assertRaisesRegex(ValueError, "最低占地"):
            audit(case, [0]*3, CLOCK, 1, dict(answer, plan=[[1, [1, 3]], [2, [2]]]))

    def test_dimension_failure_and_exact_mass(self):
        impossible = dict(pooled=1, volume=1, area=None, plan=[], state="IMPOSSIBLE")
        for box in (Kind(4, 1, 1, 1, 0, 0), Kind(1, 1, 3, 1, 0, 0)):
            self.assertTrue(audit(_case([1], kinds={1: box}), [0], CLOCK, 0, impossible))
        limit = 2**54
        cases = _case([1, 2], kinds={1: Kind(1, 1, 1, limit, 0, 0), 2: Kind(1, 1, 1, 1, 0, 0)},
                      car=Vehicle(3, 2, 2, limit))
        answer = dict(pooled=2, volume=2, area=2, plan=[[1, [1]], [2, [2]]], state="SHORT")
        self.assertTrue(audit(cases, [0, 0], CLOCK, 1, answer))

    def test_preannouncement_and_original_deadline(self):
        case = _case([1, 1])
        exact = dict(CLOCK, due=15)
        answer = dict(pooled=1, volume=1, area=1, plan=[[1, [1, 2]]], state="OPEN")
        self.assertTrue(audit(case, [0, 9], exact, 0, answer))
        impossible = dict(pooled=1, volume=None, area=None, plan=[], state="IMPOSSIBLE")
        self.assertTrue(audit(case, [0, 9], exact, 2, impossible))
        self.assertTrue(audit(case, [0, 9], dict(exact, due=14), 0, impossible))
        with self.assertRaisesRegex(ValueError, "齐备或截止"):
            audit(case, [0, 9], exact, 0, dict(answer, plan=[[0, [1, 2]]]))

    def test_reject_forged_results_and_queue_transitions(self):
        kinds = {1: Kind(1, 1, 1, 4, 0, 0), 2: Kind(1, 1, 1, 3, 0, 0)}
        case = _case([1, 1, 2, 2], kinds=kinds)
        answer = dict(pooled=2, volume=2, area=2, plan=[[1, [1, 3]], [2, [2, 4]]], state="SHORT")
        self.assertTrue(audit(case, [0]*4, CLOCK, 1, answer))
        for bad in (dict(area=1), dict(volume=None), dict(pooled=2.0), dict(state="OPEN"),
                    dict(plan=[[1, [1, 4]], [2, [2, 3]]]), dict(plan=[[1, [2, 3]], [2, [1, 4]]]),
                    dict(plan=[[1, [1, 3]], [1, [2, 4]]]), dict(plan=[[1, [1, 3]], [2, [2, 3]]]),
                    dict(plan=[[1, [1, 3]], [2, [2]]]), dict(plan=[[1, [1, 2]], [2, [3, 4]]])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                audit(case, [0]*4, CLOCK, 1, dict(answer, **bad))
