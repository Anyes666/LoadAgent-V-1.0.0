"""Tiny synthetic rule checks. No enterprise or public group results baked in."""
from copy import deepcopy
from math import prod
import unittest

from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle, Order, HERE, read
from experiments.linyi_public_fifo.fifo import audit_customers, decide, replay, try_load
from experiments.linyi_public_fifo.verify import check_layout, reproduce, verify_negative, verify_replay

C = read(HERE / "design.json")["clock"]
V = Vehicle(6, 4, 4, 900)
T = Kind(3, 2, 2, 100, 1, 10000000)


def example(q=(1, 1), k=3, kind=T, car=V):
    return Case(car, k, {1: kind}, {i: {1: n} for i, n in enumerate(q, 1)},
                {i: (n, kind.mass100*n, prod(kind[:3])*n) for i, n in enumerate(q, 1)})


class Check(unittest.TestCase):
    def test_stack_and_frozen_stats(self):
        case = example()
        plan = replay(case, [1, 2], 1, C)
        self.assertEqual(plan["trips"][0]["stats"]["cross"], 1)
        self.assertEqual([p[5] for p in plan["trips"][0]["placement"]], [0, 2])
        self.assertTrue(verify_replay(case, [1, 2], 1, C, plan)["full"])

    def test_release_boundary_and_ledger(self):
        case = example((2, 2, 1))
        scans = [12600, 12601, 14401]
        plan = replay(case, scans, 1, C)
        event = plan["events"][1]
        self.assertEqual((event["seen"], event["ready"], event["queue"]), (2, [1], [1, 2]))
        self.assertEqual(plan["trips"][0]["exit"], 14400+2260+60)
        self.assertEqual(plan["trips"][1]["orders"], [2, 3])
        verify_replay(case, scans, 1, C, plan)

    def test_no_future_change(self):
        a = replay(example((1, 2, 1)), [50, 14401, 20000], 1, C)
        b = replay(example((1, 6, 7)), [50, 20001, 35555], 1, C)
        self.assertEqual(a["events"][:2], b["events"][:2])
        self.assertEqual(a["trips"][0], b["trips"][0])

    def test_one_use_only_across_midnight(self):
        case = example(k=1)
        scans = [100, 86401]
        plan = replay(case, scans, 2, C)
        self.assertEqual(verify_replay(case, scans, 2, C, plan)["unsent"], [2])
        self.assertEqual(plan["events"][7]["stop"]["reason"], "NO_BUDGET")

    def test_deadline_inclusive_and_late_stops(self):
        t = C["due"]
        exact = Order(1, 2290, {1: 1})
        trip, stop = decide([exact, Order(2, 2291, {1: 1})], t, 3, 0, {1: T}, V, C)
        self.assertEqual(trip["exit"], exact.scan+C["due"])
        self.assertEqual((trip["orders"], stop["reason"]), ([1], "DEADLINE"))
        trip, stop = decide([exact._replace(scan=2289)], t, 3, 0, {1: T}, V, C)
        self.assertIsNone(trip)
        self.assertEqual(stop["reason"], "DEADLINE")

    def test_previous_dock(self):
        r, _ = decide([Order(1, 1, {1: 2})], 14400, 3, 18000, {1: T}, V, C)
        self.assertEqual((r["dock"], r["exit"]), (18000, 18475))

    def test_reject_keeps_prior_load_and_does_not_skip(self):
        case = example((7, 2, 1), kind=T._replace(height=1))
        result = replay(case, [1, 2, 3], 1, C)
        self.assertEqual(result["trips"][0]["orders"], [1])
        self.assertEqual(result["events"][1]["stop"]["reason"], "FLOOR")
        self.assertEqual(result["trips"][1]["orders"], [2, 3])
        verify_replay(case, [1, 2, 3], 1, C, result)

    def test_rotation_and_contact_threshold(self):
        car = Vehicle(6, 4, 4, 1000)
        for bearing, expected in ((500000, "PLACED"), (499999, "FLOOR")):
            # Equal to one mass unit spread over a base of 20 cells, or just below.
            kind = Kind(4, 5, 2, 100, 0, bearing)
            why, _, p = try_load([Order(1, 0, {1: 2})], {1: kind}, car)
            self.assertEqual(why, expected)
            if p:
                self.assertEqual(p[0][6:8], [5, 4])

    def test_unresolved_is_not_infeasible(self):
        car = Vehicle(6, 5, 4, 1000)
        # First placement takes 4x3 and gets stuck. Two 3x4 rectangles do fit.
        kind = Kind(4, 3, 3, 100, 0, 1)
        case = example((2,), kind=kind, car=car)
        self.assertEqual(audit_customers(case)[0]["reason"], "UNRESOLVED")
        check_layout(case, [1], [[1,1,1,0,0,0,3,4,3],[1,1,2,3,0,0,3,4,3]])

    def test_audit_hard_reasons(self):
        for kind, count, result in [(T, 9, "VOLUME"), (T._replace(height=1), 9, "FLOOR"),
                                    (T._replace(mass100=901), 1, "MASS"),
                                    (T._replace(height=5), 1, "DIMENSION"),
                                    (Kind(4,1,3,100,0,1), 5, "PLACED")]:
            case = example((count,), kind=kind)
            report = audit_customers(case)
            self.assertEqual(report[0]["reason"], result)
            verify_negative(case, report, [1] if result == "FLOOR" else [])

    def test_midline_vs_area(self):
        car = Vehicle(10, 5, 4, 5000)
        case = example((3,), kind=Kind(6, 2, 3, 100, 0, 1), car=car)
        r = audit_customers(case)
        self.assertEqual(r[0]["reason"], "MIDLINE")
        self.assertEqual(r[0]["stats"]["required_width"], 6)
        self.assertLessEqual(r[0]["stats"]["floor"], 50)
        verify_negative(case, r, [])

    def test_exact_volume_and_dimensions(self):
        case = example((1,), kind=Kind(6,4,4,900,0,1))
        self.assertEqual(audit_customers(case)[0]["reason"], "PLACED")
        case = example((2,), kind=Kind(6,4,4,100,0,1))
        self.assertEqual(audit_customers(case)[0]["reason"], "VOLUME")

    def test_bad_support_overlap_bounds_identity(self):
        case = example()
        p = replay(case, [1, 2], 1, C)["trips"][0]["placement"]
        for at, value in ((5, 1), (5, 0), (3, 4), (0, 1), (6, 2)):
            wrong = deepcopy(p)
            wrong[1][at] = value
            with self.assertRaises(ValueError):
                check_layout(case, [1, 2], wrong)

    def test_corrupt_log_is_rejected(self):
        case = example()
        for section, idx, key, value in (("events", 1, "ready", []), ("trips", 0, "exit", 1),
                                         ("ledger", 0, "trip", 2), ("trips", 0, "orders", [2, 1])):
            p = replay(case, [1, 2], 1, C)
            p[section][idx][key] = value
            with self.assertRaises(ValueError):
                verify_replay(case, [1, 2], 1, C, p)

    def test_small_coordinate_scan_against_edge_method(self):
        for length in range(1, 7):
            for width in range(1, 6):
                for n in range(1, 9):
                    case = example((n,), kind=Kind(length, width, 2, 10, 0, 1000000))
                    actual = try_load([Order(1, 0, {1:n})], case.kinds, V)
                    self.assertEqual(actual, reproduce(case, [1]))
