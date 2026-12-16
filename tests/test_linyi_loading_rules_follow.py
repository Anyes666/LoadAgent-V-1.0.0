import unittest
from itertools import product
from experiments.linyi_loading_rules.follow import slices,verify_bounds,masks


class Sections(unittest.TestCase):
    def test_width_bound(self):
        for k in (1,2,3):
            for widths in product(range(1,9),repeat=4):
                if sum(widths)<=12:
                    self.assertLessEqual(sum(slices(12,w,k) for w in widths),k)
        self.assertEqual(slices(2350,1175,1),0)
        self.assertEqual(slices(2350,1176,1),1)
        self.assertEqual(slices(2350,1050,2),1)
        with self.assertRaises(ValueError):
            slices(0,1,1)

    def test_ties(self):
        ext=[dict(scan=x,call=y,exit=z,first=True) for x,y,z in [(0,5,8),(0,7,9),(7,8,9),(8,10,11),(10,11,12)]]
        a=masks(list(range(5)),ext,list(range(5)),[2,3,4])
        self.assertEqual(a["call"],[0,1,2])
        self.assertEqual(a["exit"],[0,1,2,3])
        self.assertEqual(a["without3"],[0,1])
        self.assertEqual(a["first"],a["window"])

    def test_area(self):
        truck=dict(mm=[2000,1200,1000],door_mm=[1100,950],payload_g=200000,limit_mm3=200000000)
        rul=([(0,0)],[100000])
        self.assertEqual(verify_bounds([],rul,truck),[[0]*4]*3)
        values=[(1,100,(50000,50000,50000,100000),[920000]*4+[1400000]*3)]*2
        a,b,c=verify_bounds(values,rul,truck)
        self.assertEqual(a,b)
        self.assertTrue(all(x>=y for x,y in zip(a,c)))
        self.assertEqual(c[0],90375)
