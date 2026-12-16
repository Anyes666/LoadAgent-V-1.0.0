import unittest
from itertools import combinations_with_replacement

from experiments.linyi_lane_scale.mechanics import (
    Vehicle,Ticket,ceil,bill,width_use,fitting,select,ticket_price,TARGET,FIX,DUE)
from experiments.linyi_lane_scale.scale import capacity,cadence,whole_mix,billing_examples,qtile

V=Vehicle(4250,2050,2000,10000000,16000000000,400000,2,172800)


def sample(j,n,dx=1000,dy=1000,g=1000000):
    return Ticket(j,"L01-P01",n,g,10**9,dx*dy,45,300,100,3200*g,11000,((dx,dy,1000),))


class Mechanics(unittest.TestCase):
    def test_sources(self):
        for name in ("STRICT","IDENTITY","PHYSICAL","STANDARD","EXPERT","ISO"):
            x=dict(cohort=name,registered=True)
            self.assertEqual(select(x,"MATCH1"),name=="STRICT")
            self.assertEqual(select(x,"S"),name=="STRICT")
            self.assertEqual(select(x,"B1"),name not in ("ISO","EXPERT"))
            self.assertFalse(select(x,"B1",False))
        self.assertFalse(select(dict(cohort="STRICT",registered=False),"MATCH1"))
        with self.assertRaises(ValueError):
            select(dict(cohort="STRICT"),"?")

    def test_billing(self):
        self.assertEqual(ticket_price(3200000000,1000000,[7,2]),4)
        self.assertEqual(ticket_price(3200000001,1,[7,2]),4)
        self.assertEqual(ticket_price(1,999999,[7,2]),3)
        with self.assertRaises(ValueError):
            ticket_price(0,1,[7,2])
        self.assertEqual([bill(0,0,0),bill(30,10,1),bill(13000,1,1)],[0,12110,13000])
        with self.assertRaises(ValueError):
            bill(1,0,0)

    def test_equal_weight_opposite_sign(self):
        result=billing_examples([753730100000,32905377],[V._replace(fee=823048)])["artificial"]
        self.assertEqual([(x["n"],x["g"],x["v"]) for x in result],[(38,34720000,95550000000)]*2)
        self.assertEqual([x["listFen"] for x in result],[795281,947604])
        self.assertEqual([x["charge"]//3200 for x in result],[34720000,41370000])

    def test_edges(self):
        self.assertEqual(ceil(0,9),0)
        self.assertEqual(ceil(10,9),2)
        self.assertEqual(qtile(list(range(30)),90),26)
        self.assertTrue(fitting(sample(1,20,4000,2000),V))
        self.assertFalse(fitting(sample(1,20,4000,2001),V))
        self.assertFalse(fitting(sample(1,20)._replace(sec=DUE-FIX+1),V))
        self.assertTrue(fitting(sample(1,20)._replace(sec=DUE-FIX),V))
        self.assertEqual(width_use(sample(1,30,200,1000),V,1),0)
        self.assertEqual(width_use(sample(1,30,200,1001),V,1),200)
        self.assertEqual(width_use(sample(1,30,200,2000),V,3),600)

    def test_absence(self):
        self.assertIsNone(whole_mix([],V)["meanNeed"])
        self.assertIsNone(whole_mix([],V)["netCapacityPass"])
        self.assertIsNone(capacity([],V,[1])["minOrders"])
        self.assertIsNone(cadence(None,V,1)["fleetMinimum"])
        self.assertIsNone(whole_mix([sample(1,1)],V)["needPost"])

    def test_mix(self):
        x=sample(0,100000)
        from fractions import Fraction
        u=x._replace(g=3000001)
        ratio=whole_mix([u],V)["minRevenueMultiplier"]
        self.assertEqual(Fraction(*ratio),Fraction(700000*3000001,100000*10000000))
        r=whole_mix([x],V)
        self.assertEqual(r["meanRounded"],7)
        self.assertEqual(r["meanNeed"],[700000,100000])
        self.assertTrue(r["netCapacityPass"])
        r=capacity([x],V,[1,2,3])
        self.assertEqual(r["netCeiling"],800000)
        self.assertEqual(r["minMassG"],7000000)
        self.assertEqual(r["minOrders"],7)
        self.assertFalse(capacity([x._replace(net=87499)],V,[1])["capacityA"])
        self.assertTrue(capacity([x._replace(net=87500)],V,[1])["capacityA"])

    def test_capacity_envelope(self):
        items=[sample(1,80000),sample(2,310000,2000,1800),sample(3,10000,700,501)]
        result=capacity(items,V,[1,2,3,4])
        checked=0
        for n in range(1,11):
            for group in combinations_with_replacement(items,n):
                if (sum(t.area for t in group)>V.area or sum(t.g for t in group)>V.mass or
                    any(sum(width_use(t,V,k) for t in group)>k*(V.length-250) for k in [1,2,3,4])):
                    continue
                checked+=1
                self.assertLessEqual(sum(t.net for t in group),result["netCeiling"])
                self.assertLessEqual(sum(t.worked for t in group)-2427,result["workedCeiling"])
                if sum(t.net for t in group)>=V.fee+TARGET:
                    self.assertGreaterEqual(n,result["minOrders"])
        self.assertGreater(checked,20)

    def test_returns(self):
        self.assertEqual(cadence(0,V,1)["fleetMinimum"],3)
        self.assertEqual(cadence(0,V,2)["fleetMinimum"],2)
        self.assertEqual(cadence(165317,V,1)["fleetMinimum"],4)
        self.assertEqual(cadence(165317,V,1)["maxWithTwo"],16)
        self.assertEqual(cadence(0,V,7)["maxWithTwo"],4)
        self.assertEqual(cadence(0,V._replace(turn=DUE-FIX),1)["fleetMinimum"],2)
        with self.assertRaises(ValueError):
            cadence(0,V,0)


if __name__=="__main__":
    unittest.main()
