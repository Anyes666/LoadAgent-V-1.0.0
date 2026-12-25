"""Synthetic orders. No enterprise data are read."""
import copy
import json
import unittest
from pathlib import Path
from experiments.linyi_handling_units.model import prepare, reasons, HandlingReplay
from experiments.linyi_handling_units.verify import audit, verify_goods
from experiments.linyi_continuous.economics import policy

CFG=json.loads((Path(__file__).parents[1]/"experiments/linyi_handling_units/design.json").read_text(encoding="utf-8"))
S=dict(gate=45,dock=415,unit=30,deadline=172800,lift=2000000,lift_mm=85,cadence=14400,price=policy(),
       fleet=[dict(mm=[l,2450,3000],door_mm=[2400,2900],quantity=2,response_s=1800,turn_s=172800,
                   payload_g=g,limit_mm3=l*2450*3000,cost_fen=f) for l,g,f in
                   [(13000,30000000,730000),(17500,40000000,823048)]])


def bill(n=4,g=120000,vol=500000000,mm=None,i=0):
    return dict(i=i,pieces=n,grams=g,declared=vol,mm=mm or [500,500,500],outer=vol,scan=0)


class TestUnits(unittest.TestCase):
    def test_registered_count(self):
        q=bill(n=1,g=2025001,vol=5000000000)
        intact=prepare(q,"板","D2",CFG,S)
        self.assertEqual(intact["mm"],[2440,1220,1680])
        self.assertIn("lift",reasons(intact,S["fleet"][1],S))
        pack=prepare(q,"板","M2",CFG,S)
        self.assertEqual(pack["mass"],[1012501,1012500])
        self.assertEqual(pack["source_n"],1)
        verify_goods(q,pack,"板",CFG,"M2")
        self.assertIn("height",reasons(prepare(q,"板","S2",CFG,S),S["fleet"][1],S))

    def test_unknown_not_split(self):
        q=bill(n=2,g=4200000,vol=200000000)
        for c in CFG["cases"]:
            a=prepare(q,"设备",c,CFG,S)
            self.assertEqual(a["pieces"],2)
            self.assertIn("lift",reasons(a,S["fleet"][1],S))

    def test_stack_limit(self):
        for grams,count in [(120000,1),(120002,2)]:
            a=prepare(bill(2,grams,100000000),"塑料","D2",CFG,S)
            self.assertEqual(len(a["columns"]),count)
        a=prepare(bill(3,180003,100000000),"餐盒","D3",CFG,S)
        self.assertEqual(len(a["columns"]),2)
        self.assertEqual(len(prepare(dict(bill(),no_stack=True),"餐盒","D3",CFG,S)["columns"]),4)
        self.assertEqual(len(prepare(bill(),"其他","D3",CFG,S)["columns"]),4)

    def test_height_and_lift(self):
        a=prepare(bill(2,50000,200000000,[700,700,1100]),"塑料","D2",CFG,S)
        self.assertEqual(len(a["columns"]),2)
        a=prepare(bill(2,50000,200000000,[1500,1500,1408]),"塑料","D2",CFG,S)
        self.assertEqual(len(a["columns"]),2)

    def test_odd_last_timing_and_tampering(self):
        src=bill(3,90000,375000000)
        a=prepare(src,"餐盒","D2",CFG,S)
        verify_goods(src,a,"餐盒",CFG,"D2")
        r=HandlingReplay([a],S).trace([a],1800)
        x,_=audit([a],r)
        self.assertEqual([x["lifts"],x["stacked_lifts"],x["timely"]],[3,1,1])
        self.assertEqual(r["trips"][0]["exit"]-r["trips"][0]["dock"],505)
        for key in ["mass","position","cost","duplicate"]:
            q=copy.deepcopy(a)
            t=copy.deepcopy(r)
            if key=="mass":
                q["mass"][0]+=1
            elif key=="position":
                t["trips"][0]["positions"][0][1]=0
            elif key=="cost":
                t["trips"][0]["cost"]["work"]-=1
            else:
                t["unresolved"].append(0)
            with self.assertRaises(ValueError):
                audit([q],t)

    def test_mixed_eligibility(self):
        a=prepare(bill(1,2100000,100000000),"设备","D2",CFG,S)
        b=prepare(bill(i=1),"餐盒","D2",CFG,S)
        r=HandlingReplay([a,b],S).trace([a,b],1800)
        self.assertEqual(audit([a,b],r)[1],["held","timely"])
