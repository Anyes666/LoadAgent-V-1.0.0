"""便携复算器的合成边界和错账测试，不读取业务资料。"""
import unittest

from experiments.linyi_modes import verify_modes as verify


POOL = dict(key="P/STANDARD/N", cap=[100, 1000, 2, 6740, 0], fee=10000, anchor=None, quota=1)


def row(release=14400, limit=172900, grams=70):
    return [release, limit, 0, grams, 900, 10, -1, 0, 0, 0, 0]


def unsent():
    return dict(i=0, day=0, order="X", base="X", lane="L", risk="OTHER", kind="LOOSE",
                point="P", channel="STANDARD", route="NORMAL", status=6,
                arrival=0, unload=18, scan=100, limit=172900, ready=14371, call=14390, handover=14400,
                cutoff=None, bus=None, loadStart=None, loadEnd=None, exit=None, roadProxyS=None,
                etaProxy=None, receipt=None, finalSafety=None, pool=0, qty=2, grams=70, cube=900,
                book=None, work=0, length=0, paidS=21, packing=0, netInput=700, grossInput=800,
                net=0, gross=0, transfer=2000, readyWait=2, preWait=1, postWait=8806, price=0, penalty=None)


class VerifyModesTest(unittest.TestCase):
    def test_integer_round_half_up_per_ticket(self):
        self.assertEqual(verify.price(500000, 0, (1, 1)), 1)
        self.assertEqual(verify.price(499999, 0, (1, 1)), 0)
        self.assertEqual(verify.price(0, 1600000000, (1, 1)), 1)
        self.assertEqual(verify.price(500000, 0, (1, 1)) * 2, 2)
        self.assertEqual(verify.price(1000000, 0, (1, 1)), 1)

    def test_flow_order_and_duplicate_keys(self):
        t = unsent()
        with self.assertRaisesRegex(ValueError, "duplicate order"):
            verify.identify([dict(t, i=i) for i in range(verify.WINDOWS[1])], 1)
        with self.assertRaisesRegex(ValueError, "mismatch in i"):
            verify.identify([dict(t, i=1)] * verify.WINDOWS[1], 1)
        with self.assertRaisesRegex(ValueError, "duplicate JSON"):
            verify.unique([("x", 0), ("x", 1)])

    def test_cutoff_equality_and_strict_appointment(self):
        same = [[14400, 0]]
        self.assertEqual(verify.manifest([row()], same, [POOL], "D")[0], [1])
        with self.assertRaisesRegex(ValueError, "empty C4"):
            verify.manifest([row()], same, [POOL], "C4I")
        self.assertEqual(verify.manifest([row()], [[28800, 0]], [POOL], "C4E")[0], [1])
        with self.assertRaisesRegex(ValueError, "C4 appointment"):
            verify.manifest([row()], [[43200, 0]], [POOL], "C4E")

    def test_exact_scan_deadline_and_one_second_late(self):
        offers = [[165700, 0]]
        self.assertEqual(verify.manifest([row()], offers, [POOL], "A")[0], [1])
        self.assertEqual(verify.manifest([row(limit=172899)], offers, [POOL], "A")[0], [6])

    def test_capacity_in_every_axis(self):
        for j, cap in enumerate((69, 899, 0, 9, 4)):
            limits = [100, 1000, 2, 6740, 5]
            limits[j] = cap
            q = row()
            q[6:] = [0, 70, 900, 5, 10]
            states, used = verify.manifest([q], [[14400, 0]], [dict(POOL, cap=limits)], "R")
            self.assertEqual((states, used), ([5], {}))

    def test_fifo_never_skips_head_or_splits(self):
        rows = [row(14400, grams=10), row(14300), row(14300)]
        states, used = verify.manifest(rows, [[14400, 0]], [dict(POOL, cap=[100, 9999, 9, 6740, 0])], "M2")
        self.assertEqual(states, [6, 1, 6])
        self.assertEqual(used[0][0], [1])

    def test_unsent_keeps_costs_and_no_income(self):
        t = unsent()
        verify.ticket(t, row(), 6, "D", [POOL])
        for k, value in dict(net=1, gross=1, price=1, bus=0, postWait=0, transfer=0, exit=21600,
                             book=[900, 70, 1], scan=101, limit=172901, receipt=True, netInput=7.0).items():
            with self.subTest(field=k), self.assertRaises(ValueError):
                verify.ticket({**t, k: value}, row(), 6, "D", [POOL])

    def test_bus_membership_loading_and_topup(self):
        t = dict(unsent(), status=1, cutoff=14400, bus=0, loadStart=14815, loadEnd=14825,
                 exit=21600, work=10, net=700, gross=800, price=2)
        load = [70, 900, 1, 10, 0]
        b = dict(bus=0, ids=[0], pool=0, poolKey=POOL["key"], load=load, cap=POOL["cap"],
                 cut=14400, departure=21600, net=700, gross=800, qty=2, purchase=2, labor=110,
                 vehicleWait=12000, extra=12110, inc=-12108, topup=12108, fullFee=10000,
                 minBase=312108, minOther=322108, after=None, diffAfter=None, goalBoth=None,
                 preloadRef=None, confirmedMargin=None, safety=None, loadCertified=None)
        args = (0, [14400, 0], ([0], load), POOL)
        verify.bus(b, *args, [t])
        for k, value in dict(ids=[0, 0], topup=0, purchase=1, pool=1, cut=0, extra=0).items():
            with self.subTest(field=k), self.assertRaises(ValueError):
                verify.bus({**b, k: value}, *args, [t])
        with self.assertRaisesRegex(ValueError, "loadStart"):
            verify.bus(b, *args, [dict(t, loadStart=14816)])
        with self.assertRaisesRegex(ValueError, "ids"):
            verify.bus(dict(b, ids=[False]), *args, [t])
