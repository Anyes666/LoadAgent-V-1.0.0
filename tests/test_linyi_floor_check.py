"""Artificial tests, including distinctions between weight, area and a realizable layout."""
from copy import deepcopy
from itertools import product
from math import prod
from unittest import TestCase
from unittest.mock import patch

from experiments.linyi_public_fifo.inputs import Case, Kind, Vehicle, read, digest
from experiments.linyi_joint_check.policy import Rule, Ticket, simulate as old_simulate
from experiments.linyi_joint_check.review import review as archived_review
from experiments.linyi_floor_check.policy import FloorRule, minimum_area, simulate
from experiments.linyi_floor_check.inputs import DESIGN, PROTOCOL, HERE, protected
from experiments.linyi_floor_check.review import review

C = read(HERE/"design.json")["clock"]
TRUCK = Vehicle(6,4,4,2000)
KINDS = {
    1:Kind(4,4,1,100,0,0), 2:Kind(2,4,1,100,0,0), 3:Kind(5,3,1,100,0,0),
    4:Kind(3,3,1,100,0,0), 5:Kind(5,1,1,100,0,0), 6:Kind(5,4,2,100,1,500000),
    7:Kind(5,4,2,100,1,499999), 8:Kind(5,4,3,100,1,500000), 9:Kind(2,1,1,1901,0,0),
}


def sample(types, cap=6):
    kinds = {i:k for i,k in enumerate(types,1)}
    demand = {i:{k:1} for i,k in kinds.items()}
    ledger = {i:(1,KINDS[k].mass100,prod(KINDS[k][:3])) for i,k in kinds.items()}
    return Case(TRUCK,cap,KINDS,demand,ledger)


def jobs(types, clock):
    case = sample(types)
    return [Ticket(i,s,case.customers[i],*case.ledger[i]) for i,s in enumerate(clock,1)]


def check(arm, types, times, num=6, days=1):
    case = sample(types,num)
    dispatch = simulate if arm.startswith("F") else old_simulate
    data = dispatch(arm,case,times,days,C)
    verified = review(case,times,days,C,arm,data)
    if not arm.startswith("F"):
        assert archived_review(case,times,days,C,arm,data) == verified
    return data,verified


class AreaAblation(TestCase):
    def test_registry_and_inheritance(self):
        self.assertEqual([digest(HERE/"design.json"),digest(HERE/"protocol.md")],[DESIGN,PROTOCOL])
        self.assertIs(FloorRule.decide,Rule.decide)
        self.assertIs(FloorRule.geometry,Rule.geometry)
        with self.assertRaises(ValueError):
            FloorRule("V0", TRUCK,KINDS,C)

    def test_per_type_mass_pressure_height_and_odd_count(self):
        for types,area in [([6],20),([6,6],20),([6,6,6],40),([6,6,6,6],40),
                           ([7,7],40),([8,8],40),([6,7],40),([6,6,5],25)]:
            self.assertEqual(minimum_area(jobs(types,range(len(types))),KINDS,TRUCK),area)

    def test_cross_ticket_pairing_and_bearing_boundary(self):
        tr,stats=check("F0",[6,6],[1,2])
        self.assertEqual((tr[1]["stats"]["floor"],tr[1]["stats"]["cross"],stats["trips"]),(20,1,1))
        self.assertEqual(tr[1]["layout"][1][5],2)
        self.assertEqual(check("F0",[7,7],[1,2])[1]["trips"],2)

    def test_exact_area_can_fail_no_trial_before_selection(self):
        rule=FloorRule("F1",TRUCK,KINDS,C)
        q=jobs([3,4,5],[1,2,3])
        with patch.object(rule,"geometry",side_effect=AssertionError("layout leakage")):
            self.assertEqual(rule.shortlist(q,2000)[0],q[:2])
            self.assertEqual(rule.shortlist(q[:2],2000,[1],[2])[0],q[:2])
        t,_=check("F0",[3,4,5],[1,2,3])
        g,_=check("G0",[3,4,5],[1,2,3])
        self.assertEqual((t[1]["proposed"],t[1]["returned"],t[1]["sent"]),([1,2],[[2,"UNRESOLVED"]],[1]))
        self.assertEqual(g[1]["sent"],[1,3])

    def test_strict_area_overflow_can_change_dispatch(self):
        v,_=check("V0",[1,1,2],[1,2,3])
        f,_=check("F0",[1,1,2],[1,2,3])
        self.assertEqual(v[1]["sent"],[1])
        self.assertEqual(f[1]["sent"],[1,3])
        self.assertEqual(f[1]["rejected"],{"FLOOR":2})
        self.assertEqual(f[2]["head"],2)

    def test_area_distinguishes_two_forecast_failure_modes(self):
        for types,actions in [([1,1],["WAIT","SEND","SEND"]),([3,4],["WAIT","WAIT","SEND"]),
                              ([1,2],["WAIT","WAIT","WAIT"])]:
            results = [check(arm,types,[1,14000])[0][1]["action"] for arm in ("V1","F1","G1")]
            self.assertEqual(results,actions)
        x,s=check("F1",[3,4],[1,14000])
        self.assertEqual((x[1]["forecast"],x[2]["sent"],s["new_boarded"]),([1,2],[1],0))

    def test_filter_priority(self):
        d,_=check("F0",[1,9],[1,2])
        self.assertEqual(d[1]["rejected"],{"MASS":1})
        d,_=check("F0",[8,8],[1,2])
        self.assertEqual(d[1]["rejected"],{"VOLUME":1})
        d,_=check("F0",[7,7],[1,2])
        self.assertEqual(d[1]["rejected"],{"FLOOR":1})

    def test_deadline_equality_and_late(self):
        rule=FloorRule("F1",TRUCK,KINDS,C)
        e=rule.decide(jobs([1,2],[2290,172799]),172800,1,0)
        self.assertEqual((e["action"],e["exit"]),("SEND",175090))
        self.assertEqual(e["forecast_rejections"],{"DEADLINE":1})
        self.assertEqual(rule.decide(jobs([1],[2289]),172800,1,0)["action"],"BLOCKED")

    def test_cannot_predict_future_or_wait_twice(self):
        a,_=check("F1",[5,5,5],[1,13001,28001])
        b,_=check("F1",[5,5,1],[1,13001,35000])
        clean=lambda d:{k:v for k,v in d.items()if k!="ns"}
        self.assertEqual(clean(a[1]),clean(b[1]))
        self.assertEqual((a[1]["action"],a[2]["action"]),("WAIT","SEND"))
        self.assertEqual(a[1]["forecast"],[1,2])

    def test_keep_all_and_no_head_bypass(self):
        d,_=check("F1",[1,2,2],[1,2,14000])
        self.assertEqual(d[1]["sent"],[1,2])
        d,_=check("F0",[1,1,1,2],[1,2,3,4])
        self.assertEqual(d[1]["sent"],[1])

    def test_last_budget_and_cross_midnight_no_reset(self):
        d,s=check("F0",[1,2],[11,86401],1,2)
        self.assertEqual((s["unsent"],d[7]["action"]),([2],"NO_BUDGET"))
        self.assertNotIn("wait_s",protected(s))
        self.assertNotIn("max_s",protected(s))

    def test_validator_rejects_bad_fields_and_non_integer_ids(self):
        d,_=check("F1",[1,2],[1,13001])
        for t,name,v in [(1,"forecast",[1]),(1,"head",True),(1,"invented",1),(2,"layout",[]),
                         (2,"budget",4),(2,"exit",0),(2,"sent",[1]),(1,"ns",-1),(1,"action","SEND")]:
            bad=deepcopy(d)
            bad[t][name]=v
            with self.assertRaises(ValueError):
                review(sample([1,2]),[1,13001],1,C,"F1",bad)

    def test_same_data_independent_review(self):
        for kinds in product((1,2,5,6),repeat=3):
            for arm in ("V0","F0","G0","V1","F1","G1"):
                d,s=check(arm,kinds,[1,13001,14500])
                self.assertTrue(s["full"])
                self.assertEqual(sorted(i for row in d for i in row["sent"]),[1,2,3])
