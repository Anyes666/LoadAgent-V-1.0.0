"""Tiny, constructed tests only. No business data or external service."""
from dataclasses import asdict
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle
from experiments.linyi_joint_check.policy import Rule
from experiments.linyi_floor_check.policy import FloorRule
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_loading_check.integration import CheckedG1
from experiments.linyi_six_recheck.inputs import pin
from experiments.linyi_six_recheck.journal import journal, parse, read_trace
from experiments.linyi_six_recheck.policy import make_rule, simulate
from experiments.linyi_six_recheck.review import validate
from experiments.linyi_six_recheck.run import check_queries, execution_order, without_time

ARMS = ["V0", "F0", "G0", "V1", "F1", "G1"]
CLOCK = dict(step=20, response=0, gate=0, work=0, each=1, ready=0, due=10)


def case_of(shapes, demands, truck=Vehicle(3, 3, 2, 100), k=1):
    kinds = {j: Kind(*dims, 1, 1, 0, 0) for j, dims in enumerate(shapes, 1)}
    jobs = dict(enumerate(demands, 1))
    ledger = {j:(sum(q.values()), sum(q.values()), sum(n*prod(kinds[t][:3]) for t,n in q.items()))
              for j,q in jobs.items()}
    return Case(truck, k, kinds, jobs, ledger)


def run_one(case, arm, scans=None, clock=CLOCK, budget=Budget()):
    scans = scans or [0]*len(case.customers)
    rows = []
    events, candidates = simulate(arm, case, scans, 0, clock, budget, lambda *args: rows.append(args))
    a,b = parse(rows, scans, clock["step"])
    stats = validate(case, scans, 0, clock, arm, a, b, budget)
    assert (a,b) == (events,candidates)
    return events, candidates, stats


class Six(unittest.TestCase):
    def test_registry(self):
        cfg = pin()
        self.assertEqual(cfg["display"], ARMS)
        self.assertEqual(cfg["budget"], asdict(Budget()))
        self.assertEqual(cfg["validation"]["tickets"], 80*6*60)

    def test_rotation_and_inherited_methods(self):
        for i in range(40):
            for p in (0, 1):
                self.assertEqual(sorted(execution_order(ARMS, i, p)), sorted(ARMS))
        case = case_of([(2, 2)], [{1: 1}])
        for arm in ARMS:
            q = make_rule(arm, case.vehicle, case.kinds, CLOCK, Budget(), lambda *args: None)
            self.assertIs(type(q).decide, Rule.decide)
            self.assertIs(type(q).geometry, CheckedG1.geometry)
            self.assertIs(type(q).shortlist, FloorRule.shortlist if arm[0] == "F" else Rule.shortlist)

    def test_early_geometry_not_leaked_to_volume_or_floor(self):
        case = case_of([(2, 2), (1, 1)], [{1: 1}, {1: 1}, {2: 1}])
        for arm in ARMS:
            events, queries, stats = run_one(case, arm)
            self.assertEqual(queries[0]["tickets"], [1,2,3])
            self.assertEqual(queries[0]["result"]["reason"], "NO_PACKING")
            sent = [1,3] if arm[0] == "G" else [1]
            self.assertEqual(events[0]["sent"], sent)
            self.assertEqual(stats["returns"], 0 if arm[0] == "G" else 2)

    def test_only_floor_rejects_before_geometry(self):
        case = case_of([(2, 2), (1, 1)], [{1: 1}, {1: 2}, {2: 1}])
        for arm in ARMS:
            events, qs, _ = run_one(case, arm)
            self.assertEqual(events[0]["sent"], [1] if arm[0] == "V" else [1,3])
            self.assertEqual(qs[0]["tickets"], [1,3] if arm[0] == "F" else [1,2,3])

    def test_every_arm_requires_same_rescue(self):
        case = case_of([(2, 2), (3, 1)], [{1: 1, 2: 4}], Vehicle(4, 4, 1, 5))
        archive = {}
        for arm in ARMS:
            events, log, stats = run_one(case, arm)
            self.assertEqual(events[0]["sent"], [1])
            self.assertEqual(log[0]["result"]["method"], "SKYLINE")
            self.assertTrue(stats["full"])
            check_queries(1, log, archive)
            miss, unseen, no = run_one(case, arm, budget=Budget(0, 0))
            self.assertEqual(unseen[0]["result"]["verdict"], "UNRESOLVED")
            self.assertEqual(miss[0]["action"], "BLOCKED")
            self.assertEqual(no["unsent"], [1])
        self.assertEqual(len(archive), 1)
        with self.assertRaisesRegex(ValueError, "different answer"):
            check_queries(1, unseen, archive)

    def test_wait_for_visible_only_and_no_cache_leak(self):
        case = case_of([(1, 1)], [{1: 1}]*3, k=2)
        clock = dict(CLOCK, ready=5, due=80)
        for arm in ARMS:
            a, _, _ = run_one(case, arm, [0, 17, 28], clock)
            b, _, _ = run_one(case, arm, [0, 17, 44], clock)
            self.assertEqual(without_time(a[:2]), without_time(b[:2]))
            self.assertEqual(a[1]["forecast"], [1,2] if arm[1] == "1" else [])
            self.assertEqual(a[1]["action"], "WAIT" if arm[1] == "1" else "SEND")

    def test_truncation_and_future_ticket_detection(self):
        for data in [[], [("slot_start",0)], [("event", {"slot":0})], [("unknown",[])],
                     [("slot_start",0), ("candidate_start", [1]), ("event", {"slot":0})]]:
            with self.assertRaises(ValueError):
                parse(data)
        with self.assertRaisesRegex(ValueError, "unrevealed"):
            parse([("slot_start",0), ("candidate_start",[1])], [1], 20)

    def test_roundtrip_and_no_overwrite(self):
        with TemporaryDirectory() as folder:
            base = Path(folder)
            (base/"traces").mkdir()
            path = base/"traces"/"synthetic_F1.jsonl.gz"
            with journal(path) as emit:
                emit("slot_start",0)
                emit("event",dict(slot=0))
            self.assertEqual(read_trace(base, "synthetic", "F1"), ([dict(slot=0)], []))
            with self.assertRaises(FileExistsError):
                with journal(path):
                    pass


if __name__ == "__main__":
    unittest.main()
