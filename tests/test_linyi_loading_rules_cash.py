"""Small schedules with coincident deadlines, shared floors and ties."""
from unittest import TestCase
from experiments.linyi_loading_rules.cash import wait,buy,bill,rebate,quote
from experiments.linyi_loading_rules.physical import box_attrs, carton


class AccountingChecks(TestCase):
    def test_wait_and_charges_rounding(self):
        self.assertEqual([wait(n) for n in [0,1,17,18,19,2260]],[0,1,1,1,2,126])
        self.assertRaises(ValueError,wait,-1)
        self.assertEqual(buy(1600000000,1,[3,1]),2)
        self.assertEqual(buy(1,500000,[3,1]),2)
        self.assertRaises(ValueError,buy,0,42,[3,1])

    def test_partial_physical_shrink_and_eligibility(self):
        p=dict(pieces=1,kind="BUNDLE",packed=[450000000,14000,1],weightG=11000,
            units=[dict(pieces=1,articleMm=[800,600,300])],declaredMm3=143000000)
        r=dict(gate="B1",cohort="STRICT")
        self.assertEqual(box_attrs(p,r,"C36"),(450000000,14000,500,0))
        self.assertEqual(box_attrs(p,r,"C65"),(144000000,11000,0,360))
        self.assertRaises(ValueError,box_attrs,dict(p,pieces=2),r,"C65")
        self.assertFalse(carton("LM","C65"))
        self.assertRaises(ValueError,carton,"L1","other")

    def test_no_work_no_money_when_empty_and_partial_floor(self):
        rows=[dict(work=100,bus=0),dict(work=120,bus=0)]
        buses=[dict(ids=[0,1])]
        self.assertEqual(bill([],[],[]),0)
        self.assertEqual(rebate([1],buses,[2000,3000],rows)["refunded"],240)
        self.assertEqual(rebate([0,1],buses,[2000,3000],rows)["refunded"],12530)
        self.assertRaises(ValueError,rebate,[0,0],buses,[2,3],rows)
        self.assertRaises(ValueError,bill,[0,0],[1],rows)

    def test_strict_saving_and_inclusive_margin(self):
        acc=dict(state="OK",avoid=100,additional=110,refunded=210,work=10,
                 released=15,net=300200,direct=300000)
        self.assertFalse(quote(acc,200)["joint"])
        self.assertTrue(quote(dict(acc,refunded=211),200)["joint"])
        self.assertEqual(quote(acc,200)["marginStar"],0)
        self.assertIsNone(quote(dict(acc,state="NOT_READY"),200))
        self.assertFalse(quote(dict(acc,refunded=211,net=300199),200)["joint"])
