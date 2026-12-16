import unittest
from itertools import combinations,product
from experiments.linyi_lane_scale.proof import axis,budgets,transformed,envelope,limit,FIELDS
from experiments.linyi_lane_scale.mechanics import Ticket,Vehicle


class Certificates(unittest.TestCase):
    def test_axis_all_chains(self):
        tested=0
        for d in range(1,10):
            for n in range(1,min(4,d)+1):
                for cuts in combinations(range(1,d),n-1):
                    points=(0,)+cuts+(d,)
                    for k in (0,1,2,3,4,5,6,10,32):
                        self.assertLessEqual(sum(axis(b-a,d,k) for a,b in zip(points,points[1:])),k or d)
                        tested+=1
        self.assertGreater(tested,2000)
        self.assertEqual(axis(5,10,1),0)
        with self.assertRaises(ValueError):
            axis(11,10,1)

    def test_rectangles(self):
        # All pairs of non-overlapping rectangles on a small grid, including T-junctions.
        rects=[(a,b,c,d) for a,b in combinations(range(5),2) for c,d in combinations(range(4),2)]
        def apart(u,v):
            return u[0]>=v[1] or u[1]<=v[0] or u[2]>=v[3] or u[3]<=v[2]
        def val(r,i,j):
            return axis(r[1]-r[0],4,i)*axis(r[3]-r[2],3,j)
        for i,j in product((0,1,2,4,6),(0,1,3,4)):
            cost={r:val(r,i,j) for r in rects}
            for a,b in combinations(rects,2):
                if apart(a,b):
                    self.assertLessEqual(cost[a]+cost[b],(i or 4)*(j or 3))
            # Five rectangles in a pinwheel with no full-length cut through the box.
            pin=[(0,3,2,3),(3,4,1,3),(1,4,0,1),(0,1,0,2),(1,3,1,2)]
            self.assertLessEqual(sum(cost[r] for r in pin),(i or 4)*(j or 3))

    def test_turns(self):
        v=Vehicle(17500,2400,2900,40000000,128625000000,823048,2,172800)
        t=Ticket(1,"example",81000,2145000,2736000000,2625000,316,1062,7000,1,1,
                 ((1250,1050,1225),)*2)
        x=transformed(t,v,"P",{})
        y=transformed(t,v,"TURN",{})
        z=transformed(t,v,"EITHER",{})
        self.assertEqual(x[7],5000)
        self.assertTrue(all(a>=c and b>=c for a,b,c in zip(x,y,z)))
        self.assertEqual(budgets(v)[7],69000)
        self.assertEqual(81000*69000//5000,1117800)
        self.assertIsNone(transformed(t,v._replace(height=100),"EITHER",{}))
        self.assertIsNone(transformed(t,v._replace(width=1100),"TURN",{}))

    def test_negative_terms_and_zero_demand(self):
        r=[((1,0),(25,)*10),((1,1),(-5,)*10)]
        c,b=envelope(r,(3,1))
        self.assertTrue(all(v==75 for v in c.values()))
        self.assertEqual(b["a"],"g")
        self.assertTrue(all(n==0 for n in envelope([],())[0].values()))

    def test_exact_coin(self):
        def caps(f,g):
            a=f+300000
            b=f+2427
            c=f+1597+g
            return dict(zip(FIELDS,[a,b,c,a+c,2*a+c,a+2*c,b+c,0,0,0]))
        self.assertEqual(limit(caps(500000,1)),500000)
        self.assertEqual(limit(caps(500000,0)),499999)
        self.assertEqual(limit(caps(500000,1),300000),200000)
        self.assertEqual(limit(caps(500000,1)|{"aac":1801597}),399999)
