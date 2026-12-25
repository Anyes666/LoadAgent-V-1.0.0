"""Independent integer-grid oracle, old pass-through, model and release regressions."""
import unittest
from dataclasses import replace
from copy import deepcopy
from itertools import combinations_with_replacement
from unittest.mock import patch

from experiments.linyi_public_fifo.inputs import Case, Kind, Order, Vehicle
from experiments.linyi_loading_check.blocks import tile
from experiments.linyi_loading_check.integration import audit_result, replay, validate
from experiments.linyi_public_fifo.fifo import try_load
from experiments.linyi_loading_check.checker import Budget, check
from experiments.linyi_loading_check.exact import decide
from experiments.linyi_loading_check.skyline import witness


def brute(shapes, length, width):
    """Every grid placement in both orientations. No skyline or CP used."""
    if sum(a*b for a, b in shapes) > length*width:
        return False
    grids = []
    for shape in shapes:
        masks = set()
        for a, b in {shape, shape[::-1]}:
            for x in range(length-a+1):
                for y in range(width-b+1):
                    masks.add(sum(1 << (u*width+v) for u in range(x, x+a) for v in range(y, y+b)))
        grids.append(sorted(masks))
    grids.sort(key=len)

    def test(i, occupied):
        return i == len(grids) or any(not mask & occupied and test(i+1, mask | occupied)
                                     for mask in grids[i])

    return test(0, 0)


def sample(shapes, length=4, width=4):
    kinds = {j: Kind(a, b, 1, 1, 0, 0) for j, (a, b) in enumerate(shapes, 1)}
    return [Order(1, 0, dict.fromkeys(kinds, 1))], kinds, Vehicle(length, width, 1, 100)


def windmill():
    # Largest item in the middle. A corner constraint on the largest is unsafe.
    return sample([(2, 2)] + [(3, 1)]*4)


class Check(unittest.TestCase):
    def test_small_oracle(self):
        count = fits = impossible = 0
        for size in range(1, 5):
            for shapes in combinations_with_replacement([(1, 1), (1, 2), (1, 3), (2, 2), (2, 3), (1, 4)], size):
                fit = brute(shapes, 4, 3)
                args = sample(shapes, 4, 3)
                model, positions, _ = decide(shapes, 4, 3, 0.5, 0)
                self.assertEqual(model, "PLACED" if fit else "INFEASIBLE", shapes)
                if fit:
                    seen = set()
                    for (a, b), (x, y, w, h) in zip(shapes, positions, strict=True):
                        self.assertEqual(sorted((a, b)), sorted((w, h)))
                        for u in range(x, x+w):
                            for v in range(y, y+h):
                                self.assertTrue(0 <= u < 4 and 0 <= v < 3)
                                self.assertNotIn((u, v), seen)
                                seen.add((u, v))
                result = check(*args)
                self.assertEqual(result.verdict, model)
                self.assertEqual(result.layout is not None, fit)
                count += 1
                fits += int(fit)
                impossible += int(not fit)
        self.assertEqual(count, 209)
        self.assertTrue(fits and impossible)

    def test_interchangeable_and_rotated(self):
        for a, b, rects in [(4, 4, [(2, 2)]*4), (3, 3, [(1, 2)]*4), (4, 4, [(2, 2)]+[(3, 1)]*4)]:
            status, positions, _ = decide(rects, a, b, 1, 0)
            self.assertEqual(status, "PLACED")
            self.assertEqual(len(positions), len(rects))
            if a == 3:
                self.assertEqual(len({p[2:] for p in positions}), 2)
            elif rects[1] == (3, 1):
                self.assertEqual(positions[0][:2], (1, 1))

    def test_proven_failure_at_adequate_area(self):
        jobs, kinds, truck = sample([(2, 2), (2, 2)], 3, 3)
        result = check(jobs, kinds, truck)
        self.assertEqual(result.verdict, "INFEASIBLE")
        self.assertEqual(result.contract()[0], "NO_PACKING")
        self.assertEqual(result.solver["status"], "INFEASIBLE")
        self.assertIsNone(result.layout)

    def test_hard_bounds_precede_search(self):
        kind = Kind(2, 2, 2, 3, 1, 0)
        for box, num, reason in [(Vehicle(4, 4, 2, 2), 1, "MASS"), (Vehicle(2, 2, 2, 9), 2, "VOLUME"),
                                 (Vehicle(1, 8, 2, 9), 1, "DIMENSION"), (Vehicle(3, 2, 5, 9), 2, "FLOOR")]:
            ans = check([Order(1, 0, {1: num})], {1: kind}, box)
            self.assertEqual((ans.verdict, ans.reason, ans.nodes), ("INFEASIBLE", reason, 0))
            self.assertIsNone(ans.layout)

    def test_cross_and_bearing_at_equality(self):
        group = [Order(99, 0, {1: 1}), Order(7, 999, {1: 1})]
        vehicle = Vehicle(2, 2, 4, 2)
        for bearing, verdict in [(24999, "INFEASIBLE"), (25000, "PLACED")]:
            res = check(group, {1: Kind(2, 2, 2, 1, 1, bearing)}, vehicle)
            self.assertEqual(res.verdict, verdict)
            if res.layout:
                self.assertEqual([b[0] for b in res.layout], [99, 7])
                self.assertEqual(res.stats["cross"], 1)

    def test_no_mixed_or_third_layer(self):
        t = Kind(2, 2, 1, 1, 0, 100000)
        for demand in [{1: 3}, {1: 1, 2: 1}]:
            ans = check([Order(8, 0, demand)], {1: t, 2: t}, Vehicle(2, 2, 3, 5))
            self.assertEqual((ans.verdict, ans.reason), ("INFEASIBLE", "FLOOR"))

    def test_old_coordinates_unchanged(self):
        args = sample([(3, 2), (2, 1)])
        with patch("experiments.linyi_loading_check.checker.witness", side_effect=AssertionError):
            self.assertEqual(check(*args).contract(), try_load(*args))

    def test_two_independent_recoveries(self):
        args = windmill()
        self.assertEqual(try_load(*args)[0], "UNRESOLVED")
        for mode, method in [(Budget(500, 0), "SKYLINE"), (Budget(0, 1), "CP_SAT")]:
            first = check(*args, mode)
            self.assertEqual((first.verdict, first.method), ("PLACED", method))
            self.assertEqual(first, check(*args, mode))
            self.assertLessEqual(first.nodes, mode.max_nodes)

    def test_cutoff_is_neither_negative_nor_permission(self):
        for budget in [Budget(0, 0), Budget(1, 0), Budget(0, 1e-9)]:
            ans = check(*windmill(), budget)
            self.assertEqual(ans.contract()[0], "UNRESOLVED")
            self.assertEqual(ans.verdict, "UNRESOLVED")
            self.assertIsNone(ans.layout)

    def test_bad_witness_is_error(self):
        with patch("experiments.linyi_loading_check.checker.witness",
                   return_value=([(0, 0, 2, 2)] + [(0, 0, 3, 1)]*4, {"SKYLINE": 1})):
            with self.assertRaisesRegex(ValueError, "overlap"):
                check(*windmill())
        with patch("experiments.linyi_loading_check.checker.decide", side_effect=RuntimeError("broken")):
            with self.assertRaisesRegex(RuntimeError, "broken"):
                check(*windmill(), Budget(0, 1))

    def test_input_is_not_a_physical_rejection(self):
        jobs, kinds, truck = windmill()
        for malformed in [[], jobs*2, [Order(True, 0, {1: 2})], [Order(1, 0, {})],
                          [Order(2, 0, {1: True})], [Order(2, 0, {1: 0})], [Order(2, 0, {6: 2})]]:
            with self.assertRaises(ValueError):
                check(malformed, kinds, truck)
        for field in [dict(length=-1), dict(fragile=2), dict(bearing7=-1), dict(height=False)]:
            with self.assertRaises(ValueError):
                check(jobs, {**kinds, 1: kinds[1]._replace(**field)}, truck)
        with self.assertRaises(ValueError):
            check(jobs, kinds, truck._replace(width=0))

    def test_invalid_budget(self):
        for args in [(False, 0), (0, float("nan")), (-2, 0), (2, 0, -1), (0, float("inf"))]:
            with self.assertRaises(ValueError):
                Budget(*args)

    def test_relabel_ticket_and_clock(self):
        jobs, kinds, truck = windmill()
        a = check(jobs, kinds, truck)
        b = check([Order(54, 111, jobs[0].demand)], kinds, truck)
        self.assertEqual([p[1:] for p in a.layout], [p[1:] for p in b.layout])
        self.assertTrue(all(p[0] == 54 for p in b.layout))

    def test_budget_accounting(self):
        self.assertEqual(witness([(4, 2)], 4, 2, 0), (None, {}))
        for n in (1, 5, 500):
            plan, used = witness([(2, 2), (2, 2)], 3, 3, n)
            self.assertIsNone(plan)
            self.assertLessEqual(sum(used.values()), n)

    def test_rescue_cross_ticket_support(self):
        kinds = {1: Kind(2, 2, 1, 1, 0, 25000), 2: Kind(3, 1, 2, 1, 0, 0)}
        jobs = [Order(1, 0, {1: 1, 2: 4}), Order(2, 4, {1: 1})]
        truck = Vehicle(4, 4, 2, 6)
        self.assertEqual(try_load(jobs, kinds, truck)[0], "UNRESOLVED")
        for budget in (Budget(500, 0), Budget(0, 1)):
            answer = check(jobs, kinds, truck, budget)
            self.assertEqual(answer.stats["cross"], 1)
            self.assertEqual([p[:6] for p in answer.layout if p[1] == 1],
                             [[1, 1, 1, 1, 1, 0], [2, 1, 1, 1, 1, 1]])

    def test_tile_restores_order_and_rotation(self):
        for shapes in [[(2, 1)]*8, [(4, 2), (1, 4), (2, 1), (1, 2)],
                       [(4, 4)], [(1, 2)]*2+[(3, 4)]]:
            rects, nodes = tile(shapes, 4, 4, 200)
            self.assertLessEqual(nodes, 200)
            cells = set()
            for p, (x, y, a, b) in zip(shapes, rects, strict=True):
                self.assertEqual(sorted((a, b)), sorted(p))
                cells.update((u, v) for u in range(x, x+a) for v in range(y, y+b))
            self.assertEqual(cells, {(i, j) for i in range(4) for j in range(4)})
        for n in range(8):
            _, used = tile([(2, 1)]*8, 4, 4, n)
            self.assertLessEqual(used, n)
        self.assertIsNone(tile([(3, 1)]*4+[(2, 2)], 4, 4, 100)[0])
        self.assertIsNone(tile([(1, 1)], 2, 1, 100)[0])

    def test_tamper_proof_and_unknown(self):
        jobs, kinds, truck = sample([(2, 2)]*2, 3, 3)
        case = Case(truck, 1, kinds, {1: jobs[0].demand}, {1: (2, 2, 8)})
        b = Budget(0, 1)
        answer = check(jobs, kinds, truck, b)
        audit_result(case, [1], answer, b)
        for fake in (replace(answer, solver={}), replace(answer, solver={"status": "INFEASIBLE"}),
                     replace(answer, nodes=100), replace(answer, verdict="UNRESOLVED"),
                     replace(answer, method="RESTART")):
            with self.assertRaises(ValueError):
                audit_result(case, [1], fake, b)
        unknown = check(jobs, kinds, truck, Budget(0, 0))
        audit_result(case, [1], unknown, Budget(0, 0))
        with self.assertRaises(ValueError):
            audit_result(case, [1], replace(unknown, solver={}), b)
        with self.assertRaises(ValueError):
            replace(unknown, reason="MASS").contract()

    def test_synthetic_dispatch_journal_and_tampering(self):
        case = Case(Vehicle(2, 2, 1, 10), 1, {1: Kind(1, 1, 1, 1, 0, 0)},
                    {1: {1: 2}, 2: {1: 2}}, {1: (2, 2, 2), 2: (2, 2, 2)})
        clock = dict(step=100, response=0, gate=0, work=1, each=1, ready=1, due=500)
        entries = []
        args = case, [0, 150], 0, clock
        b = Budget(30, 1)
        result = replay(*args, b, lambda k, v: entries.append((k, deepcopy(v))))
        self.assertEqual([x for k, x in entries if k == "event"], result["events"])
        self.assertEqual([x for k, x in entries if k == "candidate"], result["candidates"])
        self.assertEqual(result["stats"]["unsent"], [2])
        self.assertEqual(result["events"][1]["sent"], [1])
        changed = deepcopy(result["events"])
        changed[1]["sent"].append(2)
        with self.assertRaises(ValueError):
            validate(*args, changed, result["candidates"], b)
        with self.assertRaises(ValueError):
            validate(*args, result["events"], [], b)
        altered = deepcopy(result["candidates"])
        altered[0]["result"]["layout"][0][3] = -1
        with self.assertRaises(ValueError):
            validate(*args, result["events"], altered, b)

    def test_failed_attempt_leaves_start_record(self):
        case = Case(Vehicle(2, 2, 1, 10), 1, {1: Kind(1, 1, 1, 1, 0, 0)},
                    {1: {1: 2}}, {1: (2, 2, 2)})
        clock = dict(step=100, response=0, gate=0, work=1, each=1, ready=0, due=500)
        entries = []
        with patch("experiments.linyi_loading_check.integration.check", side_effect=RuntimeError("injected")):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                replay(case, [0], 0, clock, Budget(), lambda *args: entries.append(args))
        self.assertEqual(entries, [("slot_start", 0), ("candidate_start", [1])])


if __name__ == "__main__":
    unittest.main()
