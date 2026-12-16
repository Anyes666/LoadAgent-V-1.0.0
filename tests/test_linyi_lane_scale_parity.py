import unittest
from experiments.linyi_lane_scale.parity import parity, interval
from experiments.linyi_lane_scale.mechanics import ticket_price
from itertools import product


class Quote(unittest.TestCase):
    def test_strict(self):
        self.assertEqual(parity(883153,53720,[0]*5)["firstStrict"],829434)
        self.assertEqual(parity(100,2,[5,4,4])["firstStrict"],94)
        self.assertEqual(parity(100,2,[5,4,4])["everyStrict"],95)
        self.assertEqual(parity(100,2,[-5,-4,-4])["firstStrict"],103)
        with self.assertRaises(ValueError):
            parity(1,4,[2])

    def test_rounding_bound(self):
        for rate in ([753730100000,32905377],[7,2],[10001,2]):
            for a,b,c in product((1,500000,1000000),repeat=3):
                t=[(a,b*3200),(b,c*3200),(c,a*3200)]
                z=interval(sum(v[0] for v in t),sum(v[1] for v in t),len(t),rate)
                actual=sum(ticket_price(v,g,rate) for g,v in t)
                self.assertTrue(z["minList"]<=actual<=z["maxList"])
