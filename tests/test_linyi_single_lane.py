"""Synthetic boundary cases only. No access to enterprise data."""
import copy
import math
import unittest

from experiments.linyi_single_lane.analysis import compare, contrasts
from experiments.linyi_single_lane.geometry import area, bound, individual, footprint
from experiments.linyi_single_lane.replay import Replay, money
from experiments.linyi_continuous.economics import policy


def truck(length,fee):
    return dict(mm=[length,2450,3000],door_mm=[2400,2900],quantity=2,response_s=1800,turn_s=172800,
                payload_g=30000000,limit_mm3=length*2450*3000,cost_fen=fee)


def setup():
    return dict(gate=45,dock=415,unit=30,deadline=172800,lift=2000000,lift_mm=85,days=27,
                price=policy(),fleet=[truck(13000,730000),truck(17500,823048)],cadence=14400)


def order(i, t=0, mm=(500,500,500), pieces=1, grams=10000):
    return dict(i=i,mm=mm,scan=t,pieces=pieces,grams=grams,declared=math.prod(mm)*pieces,
                outer=math.prod(mm)*pieces,freight=3000)


class SingleLane(unittest.TestCase):
    def test_capacity_and_clearances(self):
        s=setup()
        v=s["fleet"][1]
        a=order(0,mm=(17200,2300,2815),grams=2000000)
        self.assertEqual(individual(a,v,s),[])
        self.assertEqual(area(v),footprint(a))
        self.assertIn("door",individual(dict(a,mm=(17200,2301,2815)),v,s))
        self.assertIn("door",individual(dict(a,mm=(17200,2300,2816)),v,s))
        self.assertIn("lift",individual(dict(a,grams=2000001),v,s))
        self.assertIn("mass",individual(dict(a,grams=30000001),v,s))

    def test_grid_not_just_area(self):
        s=setup()
        v=s["fleet"][1]
        q=order(0,mm=(1000,1200,600),pieces=17)
        self.assertLess(footprint(q),area(v))
        self.assertEqual(individual(q,v,s),["grid"])
        self.assertEqual(individual(q,v,s,"two"),[])

    def test_visible_only_and_cost_pair(self):
        z=[order(0),order(1,1)]
        sim=Replay(z,setup())
        r=compare(sim,z,0,{},True)
        self.assertEqual(r["trace"]["trips"][0]["ids"],[0])
        self.assertEqual(r["branches"][0]["trace"]["trips"][0]["ids"],[0,1])
        self.assertEqual(contrasts([r])["cheaper"],1)
        self.assertEqual(contrasts([r])["dearer"],1)
        self.assertEqual([money(t,200) for t in (0,1,18,19)],[0,1,1,2])
        self.assertEqual(len(sim.run(z,1800)["trips"]),1)

    def test_no_infeasible_cost_comparison(self):
        z=[order(0,mm=(9864,2466,206)),order(1)]
        r=compare(Replay(z,setup()),z,0,{},True)
        self.assertEqual(r["trace"]["unresolved"],[0])
        self.assertIsNone(r["branches"][0]["diff"])
        self.assertEqual(r["score"]["open"],1)
        only=z[:1]
        self.assertEqual(compare(Replay(only,setup()),only,0,{},True)["score"]["exits"],0)

    def test_deadline_inclusive(self):
        s=setup()
        for sec,late in [(172800,0),(172801,1)]:
            q=[order(0,t=172800+1800+45+415+30-sec)]
            r=compare(Replay(q,s),q,160000,{},False)
            self.assertEqual((r["score"]["max_age"],r["score"]["late"]),(sec,late))

    def test_same_wave_conflicts_and_changed_cents(self):
        z=[order(0),order(1,25)]
        sim=Replay(z,setup())
        clean=sim.run(z,0,observe=True)
        for change in ["duplicate","vehicle","timing","bad_price","collision"]:
            r=copy.deepcopy(clean)
            a,b=r["trips"]
            if change=="duplicate":
                r["unresolved"].append(0)
            elif change=="vehicle":
                b["vehicle"]=a["vehicle"]
            elif change=="timing":
                b["exit"]+=1
            elif change=="bad_price":
                b["cost"]["work"]-=1
            else:
                a["positions"][0][1]=0
            with self.assertRaises(ValueError):
                sim.audit(z,r,{})

    def test_finite_fleet_and_floor_feedback(self):
        z=[order(i,0,(12000,1800,100)) for i in range(6)]
        s=setup()
        sim=Replay(z,s)
        r=compare(sim,z,0,{},True)
        self.assertTrue(r["trace"]["states"][0]["time_proved"])
        self.assertEqual(r["score"]["late"],2)
        self.assertGreaterEqual(r["trace"]["trips"][4]["call"],r["trace"]["trips"][0]["free"])
        self.assertEqual(bound(z,s)["upper_trips"],[4,4])

    def test_heuristic_shelf_failure_stays_unknown(self):
        # Narrow then deep pieces. FIFO shelves cannot reuse leftover depth.
        z=[order(i,0,(x,200,500)) for i,x in enumerate([6000,6500,7000])]
        r=compare(Replay(z,setup()),z,0,{},True)
        v=r["trace"]["states"][0]
        self.assertTrue(v["time_changed"])
        self.assertFalse(v["time_proved"])
        self.assertFalse(v["raw_excluded"])


if __name__ == "__main__":
    unittest.main()
