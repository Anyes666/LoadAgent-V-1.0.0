"""Arrival, two fixed clocks, first visible eligible ticket and origin gate."""
import unittest
from experiments.linyi_viability.inputs import declare
from experiments.linyi_viability.native import source

class Declaration(unittest.TestCase):
    def setUp(self):
        def bill(point="P",same=True,allow=True,fit=True):
            return dict(stop=point,same=same,eligible=allow,fit={"room":fit})
        self.ps=[bill(same=False),bill(point="B"),bill(fit=False),bill(allow=False),bill()]
        self.seq=[[22000,2],[22000,3],[24000,1],[37000,0],[38000,0],[57600,4],[80000,4],
                  [2*86400+2,9],[2*86400+57601,4]]
    def pick(self,k="point",at=57600):
        return declare(self.seq,self.ps,{0,2},at,"P",k)
    def test_same_day(self):
        self.assertEqual(self.pick(),[3])
    def test_exact_boundary(self):
        self.assertEqual(self.pick("origin"),[5])
    def test_end_day_and_daily_copy(self):
        self.assertEqual(self.pick("origin",100800),[5,8])
        self.assertEqual(self.pick("point",100800),[3,8])
    def test_visibility(self):
        self.assertEqual(declare(self.seq[:5],self.ps,{0},57600,"P","origin"),[])
        self.assertEqual(declare(self.seq,self.ps,{1},100800,"P","origin"),[])
    def test_no_added(self):
        self.assertEqual(self.pick("none"),[])
    def test_bad_clock(self):
        with self.assertRaises(ValueError):
            self.pick("point",57601)
    def test_ple_source(self):
        raw=source()
        self.assertIn("coLocated && timeS<=meeting(i)",raw)
        self.assertIn('int day=(timeS-offsetS())/86400;',raw)
        self.assertNotIn('elapsed+100800',raw)
        self.assertNotIn("class Bay {",raw)
