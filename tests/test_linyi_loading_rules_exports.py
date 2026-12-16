from unittest import TestCase
from experiments.linyi_loading_rules.exports import encode,money


class TextAudit(TestCase):
    def test_money(self):
        self.assertEqual([money(i) for i in (0,-100,-1,1,None)],["0.00","-1.00","-0.01","0.01",""])

    def test_excel(self):
        self.assertEqual(encode([["列","格"],["a,b",None]]).decode("utf-8-sig"),'列,格\r\n"a,b",\r\n')
        for x in ([["表"],["=1+1"]],[["表","头"],[3]]):
            with self.assertRaises(ValueError):
                encode(x)
