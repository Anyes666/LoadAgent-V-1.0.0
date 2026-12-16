from itertools import combinations
from unittest import TestCase
from experiments.linyi_loading_rules.boundary import (intervals,relax,MOVE,WORK,TARGET,levels,LOOK,measure,
   refund_ceiling,count_columns)


class Checking(TestCase):
    def test_endpoint(self):
        self.assertEqual(LOOK,170540)
        self.assertEqual(intervals([170,170,170+LOOK,171+LOOK]),[(0,3),(2,4),(3,4)])
        with self.assertRaises(ValueError):
            intervals([1,0])

    def test_each_subset(self):
        dims=[(125000,210000000),(80000,460000000),(210000,500000000),(6000,60000000)]
        cash=[(28500,-600,24300),(12500,8700,8900),(18500,15300,15850),(21000,23450,19400)]
        entries=[(*d,(*cs,cs[0]+cs[1])) for d,cs in zip(dims,cash)]
        limits=[(200000,700000000),(400000,970000000)]
        ranges=[(0,3),(1,4),(2,4),(3,4)]
        cuts=relax(entries,ranges,[(0,0),(100000,50),(200000,0),(0,300)],limits)
        for bounds,(m,c) in zip(cuts,limits):
            for ub,(lo,hi) in zip(bounds,ranges):
                for n in range(1+hi-lo):
                    for batch in combinations(entries[lo:hi],n):
                        if sum(z[0] for z in batch)<=m and sum(z[1] for z in batch)<=c:
                            for h in range(4):
                                self.assertGreaterEqual(ub[h],sum(z[2][h] for z in batch))
        with self.assertRaises(ValueError):
            relax(entries,ranges,[(0,-1)],limits)

    def test_joint_equality(self):
        fee=300000
        a=fee+TARGET
        c=fee+MOVE
        b=fee+WORK
        self.assertEqual(levels((a,c,b,a+c),fee)[:5],(True,False,False,False,False))
        self.assertFalse(levels((a,c+1,b,a+c),fee)[2])
        self.assertEqual(levels((a,c+1,b,a+c+1),fee)[:5],(True,True,True,True,False))
        self.assertTrue(levels((a,c+1,b+TARGET,a+c+1),fee)[4])

    def test_minimum_bill(self):
        rows=[dict(i=i,work=80+10*i,price=p,bus=0) for i,p in enumerate([1,500,300,50,70])]
        def paid(ids):
            if not ids:
                return 0
            return max(sum(rows[i]["price"] for i in ids),12090+2*sum(rows[i]["work"] for i in ids))
        ids=list(range(len(rows)))
        for val in (1,13000,60000):
            rows[0]["price"]=val
            amt=paid(ids)
            credit=refund_ceiling(rows,[dict(ids=ids,purchase=amt,topup=0)])
            for n in range(len(rows)+1):
                for batch in combinations(ids,n):
                    self.assertGreaterEqual(sum(credit[i] for i in batch),amt-paid(set(ids)-set(batch)))

    def test_pillars(self):
        def z(h,w):
            return dict(grossG=w,mm=[700,500,h],liftMm=85)
        low=z(500,60000)
        self.assertEqual(count_columns([low]*3,1585,3,120000),1)
        self.assertEqual(count_columns([low]*3,1584,3,120000),2)
        self.assertEqual(count_columns([low]*3,1585,3,119999),2)
        self.assertEqual(count_columns([z(501,60001)]*3,2600,3,120000),2)
        self.assertEqual(count_columns([low]*3,1585,3,59999),3)
        p=dict(kind="LOOSE",units=[low]*3,recipe={"topProhibited":False})
        mode=dict(box="OLD",topG=120000,layers=3)
        self.assertEqual(measure(p,dict(gate="LM"),mode,1585),750*550)
        p["recipe"]["topProhibited"]=True
        self.assertEqual(measure(p,dict(gate="LM"),mode,1585),3*750*550)
