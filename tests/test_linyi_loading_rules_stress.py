from unittest import TestCase
from experiments.linyi_loading_rules.stress import change,impact


class Charge(TestCase):
    def setUp(self):
        self.visit=dict(day=1,service=421,exit=2266,call=0,refund=101,combinedZero=-13,directZero=-41,
                        baseSlack=3,localSlack=19,workProxy=300008)

    def test_increment(self):
        a=change(self.visit,0,False,50,2)
        self.assertEqual((a["full"],a["direct"],a["balance"]),(35,7,300006))
        q=change(self.visit,3,True,100,0)
        self.assertEqual((q["terminal"],q["cargo"],q["handoverDelay"]),(11,39,6))
        self.assertTrue(q["onTime"])
        self.assertFalse(change(self.visit,4,False,100,0)["onTime"])
        self.assertTrue(impact([self.visit],True,3)["timely"])

    def test_bad_values(self):
        for d,p,f in [(-1,60,0),(5,101,0),(0,75,True),(1,1,-3)]:
            with self.assertRaises(ValueError):
                change(self.visit,d,True,p,f)
