"""Synthetic boundary checks for the post-acceptance ceilings."""
from fractions import Fraction
from itertools import product
from unittest import TestCase
from experiments.linyi_economics.capacity_limit import ceiling, margins, daily_rows, metadata, factors


class CapacityProof(TestCase):
    def test_each_small_integer_combination_is_below_the_bound(self):
        rows = [(800,5,1),(822,7,3),(101,1,4)]
        for dim in [1,2]:
            for cap in [1,3,5,9,17]:
                proof = ceiling(rows,dim,cap)
                for n in product(range(4),repeat=3):
                    if sum(k*r[dim] for k,r in zip(n,rows))<=cap:
                        self.assertLessEqual(sum(k*r[0] for k,r in zip(n,rows)), proof["upperFen"])

    def test_empty_different_from_zero(self):
        self.assertIsNone(ceiling([],1,9))
        self.assertEqual(ceiling([(0,3,5)],1,9)["upperFen"], 0)

    def test_compare_on_whole_cents(self):
        truck=dict(cost_fen=800000,mm=[10250,2000,2200])
        below=margins([(1099999,10000,10000000)],truck)
        at=margins([(1100000,10000,10000000)],truck)
        self.assertFalse(below["line"]["target"])
        self.assertTrue(at["line"]["target"])
        self.assertEqual(at["line"]["marginA"],300000)
        self.assertTrue(below["projection"]["target"])

    def test_ratio_rounding_is_downwards(self):
        proof=ceiling([(5,3,3),(3,11,7)],1,10)
        self.assertEqual(proof,dict(ratio=[5,3],upperFen=16))
        self.assertRaises(ValueError,ceiling,[(1,0,2)],1,9)

    def test_multi_unit_gap_is_per_unit(self):
        units=[dict(mm=[800,600,900],grossG=1100,pieces=2) for i in range(3)]
        item=dict(units=units,pieces=6,packed=[1296000000,3300,1],area=1440000,netFreightFen=1200)
        self.assertEqual(metadata(item),(1200,2550,1440000))
        self.assertEqual(2550+250,150*2+800*3+50*2)

    def test_daily_first_might_be_outside_window(self):
        data=[(0,1,False),(0,1,False),(1,1,True),(1,2,True),(1,2,False)]
        self.assertEqual(daily_rows(data,{1}),([1,2],[1,1,2],[1,1,2,2]))
        self.assertRaises(ValueError,daily_rows,[(0,1,True),(0,1,True)],set())

    def test_price_units(self):
        coeff=factors(dict(mass_yuan_t=[150],cube_yuan_m3=[75],mixed=[]),[125])
        self.assertEqual(list(coeff[1]),[Fraction(3,200),0,0])
        self.assertEqual(coeff[2][1]*10**9,7500)
        self.assertEqual(coeff[3][2]*10**6,12500)
        self.assertRaises(ValueError,factors,dict(mass_yuan_t=[],cube_yuan_m3=[],mixed=[]),[-1])
