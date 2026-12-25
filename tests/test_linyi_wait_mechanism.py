"""Small synthetic cases exercising a single interrupted decision."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle
from experiments.linyi_six_recheck.policy import simulate
from experiments.linyi_six_recheck.journal import journal
from experiments.linyi_six_recheck.review import validate as original_review
from experiments.linyi_six_recheck.run import without_time
from experiments.linyi_wait_mechanism.inputs import category, pin
from experiments.linyi_wait_mechanism.replay import replay
from experiments.linyi_wait_mechanism.review import read_branch, validate
from experiments.linyi_wait_mechanism.run import schedule

CLOCK = dict(step=10, ready=10, response=2, gate=1, work=3, each=2, due=60)
LIMIT = Budget(0,1)


def tiny(n, count=2):
    tickets = {i:{1:1} for i in range(1,n+1)}
    return Case(Vehicle(3,3,1,10), count, {1:Kind(1,1,1,1,0,0)}, tickets, dict.fromkeys(tickets, (1,1,1)))


def run(scans, cut, count=2):
    case = tiny(len(scans), count)
    ref, base = simulate("G1",case,scans,0,CLOCK,LIMIT,lambda *unused: None)
    original_review(case, scans, 0, CLOCK, "G1", ref, base, LIMIT)
    with TemporaryDirectory() as dr:
        path = Path(dr)/"trial.gz"
        with journal(path) as store:
            trace, log = replay(case,scans,0,CLOCK,cut,LIMIT,store)
        events, checked, slots = read_branch(path, scans, CLOCK["step"])
        assert events == trace and checked == log
    report = validate(case,scans,0,CLOCK,cut,events,log,LIMIT,ref,slots)
    return ref, events, log, slots, report


class OneHold(unittest.TestCase):
    def test_registered_limits_and_anchors(self):
        cfg = pin()
        self.assertEqual(cfg["panels"]["waits"],71)
        self.assertEqual(cfg["panels"]["main_waits"]+cfg["panels"]["protected_waits"],71)
        self.assertEqual(cfg["checker"],"LY-LOAD-CHECK-1.1")

    def test_new_wait_can_appear_without_using_old_suffix(self):
        ref, ev, _, _, stats = run([0,5,15,25],1)
        self.assertEqual([r["slot"]for r in ref if r["action"]=="WAIT"],[1,3])
        self.assertEqual([r["slot"]for r in ev if r["action"]=="WAIT"],[2])
        self.assertEqual(ev[1]["sent"],ref[1]["certified"])
        self.assertEqual(stats["unsent"],[4])

    def test_second_wait_does_not_rewind_first(self):
        ref, ev, _, _, stats = run([0,5,15,25],3)
        self.assertEqual(without_time(ref[:3]),without_time(ev[:3]))
        self.assertEqual(ev[3]["sent"],[3])
        self.assertEqual(stats["holds"],1)

    def test_unrevealed_registration_cannot_change_branch_at_cut(self):
        x = run([0,5,15,25],1,3)[1]
        y = run([0,5,26,36],1,3)[1]
        self.assertEqual(without_time(x[:2]),without_time(y[:2]))
        self.assertNotEqual(without_time(x[2:]),without_time(y[2:]))

    def test_query_cannot_move_even_when_already_registered(self):
        scans = [0,5,15,25]
        ref, ev, queries, slots, _ = run(scans,1)
        self.assertEqual(slots,[1,2,2])
        with self.assertRaisesRegex(ValueError,"query slot"):
            validate(tiny(4),scans,0,CLOCK,1,ev,queries,LIMIT,ref,[1,1,2])
        with self.assertRaisesRegex(ValueError,"slot coverage"):
            validate(tiny(4),scans,0,CLOCK,1,ev,queries,LIMIT,ref,slots[:2])

    def test_guard_bad_epoch(self):
        for cut in (-1,True,1.0,6):
            with self.subTest(cut=cut),self.assertRaisesRegex(ValueError,"cut"):
                replay(tiny(2),[0,5],0,CLOCK,cut,LIMIT,lambda *unused: None)
        with self.assertRaisesRegex(ValueError,"nothing certified"):
            replay(tiny(2),[0,5],0,CLOCK,0,LIMIT,lambda *unused: None)

    def test_not_a_wait(self):
        ref, _ = simulate("G1",tiny(2),[0,0],0,CLOCK,LIMIT,lambda *unused: None)
        ev, log = replay(tiny(2),[0,0],0,CLOCK,1,LIMIT,lambda *unused: None)
        with self.assertRaisesRegex(ValueError,"reference wait"):
            validate(tiny(2),[0,0],0,CLOCK,1,ev,log,LIMIT,ref)

    def test_cannot_silently_drop_a_case_from_the_schedule(self):
        base = dict(full=True, trips=2, holds=0)
        eq = dict(base,holds=1)
        self.assertEqual(category(base,eq),"same_trips")
        self.assertEqual(category(dict(base,full=False),eq),"restored")
        with self.assertRaisesRegex(ValueError,"case totals"):
            schedule({"a":{"G0":base,"G1":eq}},{"a":[dict(slot=1,action="WAIT")]},pin()["panels"])


if __name__ == "__main__":
    unittest.main()
