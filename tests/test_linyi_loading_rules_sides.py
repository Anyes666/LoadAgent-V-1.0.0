import unittest
from experiments.linyi_loading_rules.sides import alternative,preload,same_ticket


class Separate(unittest.TestCase):
    def test_round(self):
        a=alternative(5000,345,6000,60000,420,700,120)
        # 420 s: waiting 700 fen and 840 fen at terminal, gate 75 fen.
        self.assertEqual((a["full"],a["noRefund"],a["directDelta"]),(-56615,-56960,-57575))
        self.assertEqual((a["AFen"],a["BFen"],a["afterWorkFen"]),(-54000,None,-57155))
        self.assertEqual(a["sameRefundStrictFee"],3384)
        self.assertFalse(a["actualDispatch"])

    def test_payment_missing(self):
        self.assertIsNone(alternative(-50,130,100,20,420,130,0)["sameRefundStrictFee"])
        for charge in (True,-1,None):
            with self.assertRaises(ValueError):
                alternative(0,charge,0,50,520,0,0)

    def test_preload(self):
        cargo=dict(baseRawV=2300*2800*9000+1,baseRawG=30)
        v=dict(mm=[17500,2450,3000])
        self.assertEqual(preload(cargo,v,90)["mm"][0],10001)
        self.assertEqual(preload(cargo,v,100)["xyz"],[8349,75,0])
        for fill in (-1,0,101,True):
            with self.assertRaises(ValueError):
                preload(cargo,v,fill)
        with self.assertRaises(ValueError):
            same_ticket(dict(day=1),{},dict(i=6),{},{},dict(day=1))
