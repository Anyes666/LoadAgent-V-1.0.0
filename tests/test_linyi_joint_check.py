"""Synthetic controls for timing, visibility, geometry, rollback and paired review."""
from copy import deepcopy
from itertools import combinations, product
from math import prod
import unittest

from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle, read
from experiments.linyi_joint_check.source import HERE
from experiments.linyi_joint_check.policy import Ticket, Rule, choices, simulate
from experiments.linyi_joint_check.review import review

C = read(HERE/"design.json")["clock"]
MODES = ("V0", "V1", "G0", "G1")
TRUCK = Vehicle(6, 4, 4, 2000)
SIZES = {1: Kind(4, 4, 1, 100, 0, 0), 2: Kind(2, 4, 1, 100, 0, 0),
         3: Kind(2, 2, 1, 100, 1, 10000000), 4: Kind(4, 4, 1, 1100, 1, 0)}


def sample(numbers, budget=8):
    items = {j+1:k for j,k in enumerate(numbers)}
    return Case(TRUCK, budget, SIZES, {j:{k:1} for j,k in items.items()},
                {j:(1,SIZES[k].mass100,prod(SIZES[k][:3])) for j,k in items.items()})


def pair(arm, kinds, scans, budget=8, days=1):
    case = sample(kinds, budget)
    data = simulate(arm, case, scans, days, C)
    return data, review(case, scans, days, C, arm, data)


class PolicyTest(unittest.TestCase):
    def test_every_allowed_manifest_and_order(self):
        for n in range(1,10):
            pool = list(range(1,n+1))
            brute = [o for size in range(n,0,-1) for o in combinations(pool,size)
                     if o[0] == 1 and o[-1] <= size+1]
            self.assertEqual([tuple(x)for x in choices(pool)], brute)

    def test_never_skip_first_or_two_middle_tickets(self):
        for arm in MODES:
            tr, _ = pair(arm, [1,1,1,2],[1,2,3,4])
            self.assertEqual(tr[1]["sent"], [1])

    def test_geometry_can_change_choice(self):
        for arm in MODES:
            tr, s = pair(arm,[1,1,2],[1,2,3])
            self.assertTrue(s["full"])
            if arm.startswith("G"):
                self.assertEqual(tr[1]["sent"], [1,3])
                self.assertEqual(tr[2]["head"], 2)
                self.assertEqual(s["bypasses"], 1)
            else:
                self.assertEqual(tr[1]["proposed"], [1,2,3])
                self.assertEqual(tr[1]["returned"], [[3,"FLOOR"],[2,"FLOOR"]])
                self.assertEqual(tr[1]["sent"], [1])

    def test_known_pending_only_one_extra_slot(self):
        for arm in MODES:
            tr,s = pair(arm,[3,3,3],[1,13001,28001])
            if arm.endswith("1"):
                self.assertEqual((tr[1]["action"],tr[2]["action"]),("WAIT","SEND"))
                self.assertEqual(tr[1]["forecast"], [1,2])
                self.assertEqual(tr[2]["sent"],[1,2])
                self.assertEqual(s["holds"], 1)
            else:
                self.assertEqual(s["holds"],0)
                self.assertEqual(s["trips"],3)

    def test_unchanged_visible_prefix_no_future_leak(self):
        for arm in MODES:
            x,_ = pair(arm,[1,1],[1,14401])
            y,_ = pair(arm,[1,2],[1,43201])
            for t in (0,1):
                self.assertEqual({k:v for k,v in x[t].items()if k!="ns"},
                                 {k:v for k,v in y[t].items()if k!="ns"})
            self.assertEqual(x[1]["action"],"SEND")

    def test_volume_forecast_may_not_fit(self):
        v,sv = pair("V1",[1,1],[1,14000])
        g,sg = pair("G1",[1,1],[1,14000])
        self.assertEqual((v[1]["action"],g[1]["action"]),("WAIT","SEND"))
        self.assertEqual(sv["forecast_not_kept"],1)
        self.assertEqual(sv["new_boarded"],0)
        self.assertEqual(sg["holds"],0)
        self.assertTrue(sv["full"] and sg["full"])

    def test_deadline_ignores_unsafe_wait(self):
        for arm in MODES:
            policy=Rule(arm,TRUCK,SIZES,C)
            t=172800
            job=Ticket(1,2290,{1:1},1,100,16)
            second=Ticket(2,t-1,{2:1},1,100,8)
            e=policy.decide([job,second],t,2,0)
            self.assertEqual(e["exit"], t+2290)
            self.assertEqual(e["action"], "SEND")
            self.assertEqual(policy.decide([job._replace(scan=2289)],t,2,0)["action"],"BLOCKED")

    def test_no_budget_midnight_reset(self):
        for arm in MODES:
            tr,s=pair(arm,[1,2],[10,86401],1,2)
            self.assertFalse(s["full"])
            self.assertEqual(s["unsent"],[2])
            self.assertEqual(tr[7]["action"],"NO_BUDGET")

    def test_just_ready_and_just_visible(self):
        for arm in MODES:
            tr,_ = pair(arm,[3,3,3,3],[12600,12601,14400,14401])
            self.assertEqual((tr[1]["ready"],tr[1]["pending"]),(1,2))
            if arm.endswith("1"):
                self.assertEqual(tr[1]["forecast"],[1,2,3])

    def test_cannot_wait_swapping_out_current_cargo(self):
        # Load 1+2 now. Waiting for 3 would require dropping 2.
        tr,_=pair("G1",[1,2,2],[1,2,14000])
        self.assertEqual(tr[1]["sent"],[1,2])
        self.assertEqual(tr[1]["forecast"],[])

    def test_reject_forged_hold_or_geometry(self):
        tr,_=pair("G1",[1,2],[1,14000])
        for t,k,value in [(1,"forecast",[1]),(2,"sent",[1]),(1,"action","SEND"),(2,"exit",0),(2,"layout",[])]:
            bad=deepcopy(tr)
            bad[t][k]=value
            with self.assertRaises(ValueError):
                review(sample([1,2]),[1,14000],1,C,"G1",bad)

    def test_both_deciders_can_select_capacity_bypass(self):
        for arm in MODES:
            tr,_=pair(arm,[4,4,2],[1,2,3])
            self.assertEqual(tr[1]["sent"],[1,3])
            self.assertGreater(tr[1]["rejected"]["MASS"],0)

    def test_synthetic_differential(self):
        for cargo in product((1,2,3), repeat=3):
            for arm in MODES:
                trace,summary=pair(arm,cargo,[1,13000,14500])
                self.assertTrue(summary["full"])
                self.assertEqual(sorted(i for e in trace for i in e["sent"]),[1,2,3])
