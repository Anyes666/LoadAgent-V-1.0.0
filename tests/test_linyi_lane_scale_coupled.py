"""Artificial invoices, no real identifiers or reads from research folders."""
from unittest import TestCase
from experiments.linyi_lane_scale.coupled import endpoints,robust,bill_counterexample
from experiments.linyi_lane_scale.mechanics import CHARGE


class UniformRate(TestCase):
    def test_endpoints(self):
        self.assertEqual(endpoints(3,3),[3,3])
        self.assertIsNone(endpoints(4,3))
        self.assertEqual(endpoints(0,1),[0,1])
        for i in (-1,False,5.2):
            with self.assertRaises(ValueError):
                endpoints(i,10)

    def test_lower_bound_and_strict_boundary(self):
        for retained,hand,q in ((0,0,25437),(0,2000,23249),(53720,0,23890),(53720,2000,21701)):
            with self.subTest(q=q):
                x=dict(bills=38,rawG=34720000,rawV=95550000000,cashCost=883153)
                other=retained+38*hand
                case=dict(retained=retained,transferPerBill=hand,other=other,sufficientRateFen=q,
                          lowerSavings=795277+other-x["cashCost"])
                v=robust(x,case)
                self.assertGreater(v["atLeastSaved"],0)
                ex=v["counter"]
                self.assertEqual(ex["firstG"]*37+ex["lastG"],x["rawG"])
                self.assertEqual(ex["firstV"]*37+ex["lastV"],x["rawV"])
                self.assertEqual(q-1,ex["price"])
                for rate in (q-1,q):
                    amount=other
                    for k in ("first",)*37+("last",):
                        a,b=divmod(max(3200*ex[k+"G"],ex[k+"V"])*rate,CHARGE)
                        amount+=a+(b>=CHARGE//2)
                    if rate==q:
                        self.assertGreaterEqual(amount-x["cashCost"],v["atLeastSaved"])
                    else:
                        self.assertEqual(amount,ex["cost"])
                        self.assertLessEqual(amount,x["cashCost"])
                case["other"]+=1
                with self.assertRaises(ValueError):
                    robust(x,case)

    def test_counter_fails_closed(self):
        with self.assertRaises(ValueError):
            bill_counterexample(99999,0,883153,34720000,95550000000,38)
        with self.assertRaises(ValueError):
            bill_counterexample(23248,76000,883153,34720000,95550000000,37)
