import unittest
from itertools import product,combinations
from experiments.linyi_lane_scale.intervals import (
    LOOK,DAY,DUE,FIX,minimum_count,starts,deferred,marginal_caps,prefixes,strengthen,sums)
from experiments.linyi_lane_scale.mechanics import Ticket,Vehicle,bill,ceil
from experiments.linyi_lane_scale.proof import values


def examples(prices,work):
    ext=[dict(work=w,price=p,bus=0,preWait=0,readyWait=0,postWait=0,transfer=2000)
         for p,w in zip(prices,work)]
    before=bill(sum(prices),sum(work),len(ext))
    buses=[dict(ids=list(range(len(ext))),purchase=sum(prices),extra=12090+2*sum(work),
                topup=before-sum(prices))]
    return ext,buses,before


class Windows(unittest.TestCase):
    def test_decision_boundary(self):
        from experiments.linyi_lane_scale.intervals import open_at,cancel_spans
        self.assertTrue(open_at(14,{"call":14}))
        self.assertFalse(open_at(15,{"call":14}))
        stamps=[1,1,14,15]
        z=[(s,None,i,None) for i,s in enumerate(stamps)]
        self.assertEqual(cancel_spans(stamps,z,[{"call":k} for k in (11,14,15,16)])[0],(1,0,3))

    def test_paired_bound(self):
        from experiments.linyi_lane_scale.supports import confirm,mass_volume
        v=Vehicle(4250,2050,2300,2000000,10000000000,400000,2,DUE)
        t=Ticket(0,"S",32000,600000,1000000000,1000000,100,300,100,10,40,((1000,1000,1500),))
        rows=[(i,t,i,values(t,50000,2200)) for i in range(4)]
        z=sums(rows)
        mass_volume(rows,[(0,0,4)],[z],v,[(50000,25),(100000,0)])
        confirm(rows,[row[3] for row in rows],v,z)
        self.assertGreaterEqual(z["a"],3*t.net)
        self.assertLess(z["a"],4*t.net)
        self.assertGreaterEqual(z["ac"],3*rows[0][3][3])

    def test_refund_bound(self):
        ctr=0
        for prices in product((0,42,201,5000,12490,45000),repeat=3):
            ext,buses,before=examples(prices,[20,150,30])
            caps=marginal_caps(ext,buses)
            self.assertEqual(sum(caps.values()),before)
            for bits in product((0,1),repeat=3):
                keep=[x for x,b in zip(ext,bits) if b==0]
                cost=bill(sum(x["price"] for x in keep),sum(x["work"] for x in keep),len(keep))
                self.assertLessEqual(before-cost,sum(caps[i] for i,b in enumerate(bits) if b))
                ctr+=1
        self.assertEqual(ctr,1728)

    def test_settled(self):
        a,b,_=examples([27,10],[10,20])
        b[0]["topup"]+=1
        with self.assertRaises(ValueError):
            marginal_caps(a,b)

    def test_intervals(self):
        self.assertEqual(starts([0,0,LOOK,LOOK+1]),[(0,0,3),(LOOK,2,4),(LOOK+1,3,4)])
        self.assertEqual(len(deferred([])),30)
        time=2*DAY+14400
        self.assertEqual(deferred([time-LOOK-1,time-LOOK,time,time+1])[1],(time,1,3))
        with self.assertRaises(ValueError):
            starts([11,10])

    def test_k_and_wait(self):
        rows=[]
        for j,n in enumerate([230000,270000,1,50000,44800]):
            t=Ticket(j,"S",n,10,20,40,100+j*27,300,100,10,40,())
            rows.append((0,t,j,values(t,9000,3000)))
        self.assertEqual(minimum_count(rows,500000),2)
        self.assertEqual(minimum_count(rows,500001),3)
        self.assertIsNone(minimum_count(rows,900000))
        for n in range(1,len(rows)+1):
            for sub in combinations(rows,n):
                for k in range(1,n+1):
                    exact=n*ceil(FIX+sum(y[1].sec for y in sub),18)
                    lower=sum(ceil(FIX+y[1].sec,18)+(k-1)*(y[1].sec//18) for y in sub)
                    self.assertLessEqual(lower,exact)
        got=prefixes(rows,[(0,0,5),(1,1,4)],200,[10,20,550])
        self.assertEqual(got[0],sums(rows))
        self.assertEqual(got[1],sums(rows[1:4]))

    def test_late(self):
        v=Vehicle(6000,2200,2300,1000000,4000000000,400000,2,DUE)
        e,b,_=examples([560000],[100])
        t=Ticket(0,"S",700000,10,20,40,100,300,100,10,40,())
        r=[(0,t,0,values(t,562000,2000))]
        self.assertIsNone(strengthen(r,DUE,LOOK-99,v,e,b))
        self.assertEqual(strengthen(r,DUE,LOOK-100,v,e,b)["lowCount"],1)
        self.assertEqual(strengthen(r,FIX+100,None,v,e,b)["lowCount"],1)
        self.assertIsNone(strengthen(r,FIX+99,None,v,e,b))
