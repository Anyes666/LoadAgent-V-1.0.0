"""Final slot diagnostics must never override the recorded dispatch."""
from types import SimpleNamespace
import unittest

from experiments.linyi_six_recheck.diagnose import prefix, lookup_requests


class Diagnose(unittest.TestCase):
    def test_unknown_larger_is_not_a_proof(self):
        case = SimpleNamespace(ledger={i:(1,) for i in (1,2,3)})
        def probe(seq):
            return ("UNRESOLVED" if len(seq)>1 else "PLACED","test")
        result = prefix([1,2,3],case,[0]*3,0,dict(work=1,each=2,due=5),probe)
        self.assertEqual(result, dict(prefix=[1],exit=3,unknown_larger=[2],checks=[
            [3,"DEADLINE","clock"],[2,"UNRESOLVED","test"],[1,"PLACED","test"]]))

    def test_already_departed_and_not_ready_are_excluded(self):
        case = SimpleNamespace(customers={1:[],2:[],3:[],4:[]})
        events = [dict(slot=0, sent=[1], budget=2, action="SEND"),
                  dict(slot=1, sent=[], budget=1, action="WAIT", forecast=[2,3]),
                  dict(slot=2, sent=[2], budget=1, action="SEND")]
        tasks = list(lookup_requests(events,case,[0,1,8,20],dict(step=10,ready=5)))
        self.assertEqual([(k,p) for k,_,p in tasks],[("forecast",[2,3]),("terminal",[2,3])])

    def test_no_certified_prefix(self):
        z = prefix([1],SimpleNamespace(ledger={1:(2,)}),[0],10,dict(work=0,each=1,due=9),
                   lambda seq: self.fail("deadline should precede geometry"))
        self.assertIsNone(z["exit"])
        self.assertEqual(z["prefix"],[])


if __name__ == "__main__":
    unittest.main()
