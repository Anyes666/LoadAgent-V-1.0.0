import unittest
from itertools import product
from experiments.linyi_lane_scale.integral import certificate,cut,remainder,repeat_bound
from experiments.linyi_lane_scale.diagnosis import min_success,realized


class Bounds(unittest.TestCase):
    def test_rounding(self):
        self.assertEqual(repeat_bound([(81000,8),(4500,1)],108)["upper"],1071000)
        self.assertEqual(repeat_bound([(14,10),(2,2)],9)["upper"],9)
        with self.assertRaises(ValueError):
            repeat_bound([(10,0)],1)

    def test_light(self):
        small=[(6000,63000,1),(6000,63000,1),(9000,126000,2),(1000,11000,1)]
        r=remainder(small)
        self.assertEqual(r["above"],3000)
        self.assertEqual(cut(r,10000000,3),16500)
        self.assertEqual(cut(r,63000,10000),6000)
        self.assertEqual(cut(r,0,10000),0)
        self.assertEqual(cut(remainder([]),500,20),0)

    def test_tiny_enumeration(self):
        samples=[(103000,31,8),(163000,59,16),(140000,50,20),(9000,2,2),(6000,1,1),(3900,1,1)]
        for g,u in product((23,55,111),(8,33,48)):
            proof=certificate(samples,g,u,220090)
            for flags in product((0,1),repeat=len(samples)):
                net,z,x=[sum(t[h]*f for t,f in zip(samples,flags)) for h in range(3)]
                if z<=g and x<=u:
                    self.assertLessEqual(net,proof["netCap"])

    def test_probability(self):
        self.assertEqual(min_success(7436,-24341),7660)
        self.assertEqual(min_success(7436,-63317),8950)
        self.assertEqual(min_success(1,-1),5001)
        self.assertIsNone(min_success(1,None))
        self.assertIsNone(min_success(-1,-1))

    def test_five(self):
        a={j:11 for j in range(5)}
        b={j:-16 for j in range(5)}
        result=realized(list(a),a,b)
        self.assertEqual([r["count"] for r in result],[1,5,10,10,5,1])
        self.assertEqual([r["min"] for r in result],[55,28,1,-26,-53,-80])
        b[4]=None
        self.assertIsNone(realized(list(a),a,b))
