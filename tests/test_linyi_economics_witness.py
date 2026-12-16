"""Small synthetic cases for the portable accounting witness."""
import unittest

from experiments.linyi_economics import witness as w


def _fixture():
    raw, packed = [320000000, 100000, 1], [500000000, 150000, 1]
    profile = dict(id="A", lane="L", stop="P", kind="BUNDLE", channel="STANDARD", risk="CASE",
                   pieces=1, weightG=100000, declaredMm3=320000000, netFreightFen=30000,
                   freightFen=35000, raw=raw, packed=packed,
                   units=[dict(pieces=1, netG=100000, tareG=50000, grossG=150000, mm=[500, 1000, 1000])])
    jobs = [dict(op="UNLOAD", seconds=90, roles=["PORTER", "MOVER"]),
            dict(op="SCAN", seconds=8, roles=["RFID"]),
            dict(op="REVIEW", seconds=1, roles=["REVIEW"]),
            dict(op="HANDOFF", seconds=100, roles=["PORTER", "MOVER"])]
    plain = dict(book=raw, raw=raw, jobs=jobs)
    bulk = dict(book=packed, raw=raw, jobs=jobs[:3] + [dict(op="BIND", seconds=1, roles=["HAND"])] + jobs[3:])
    pools = dict(REVIEW=6, TECH=1, INSPECTOR=1, PORTER=7, EXPERT=4, ISOTECH=7, HAND=2, CARRIER=1)
    model = dict(stream=[[0, 0]], plain=[plain, plain], bulk={"0": bulk}, resources=dict(pools=pools),
                 templates=[dict(net=30000, stop="P", eligible=True, g=150000, v=500000000, pack=500, paid=92)],
                 rules=dict(roles=list(pools), window=14400, delay=7200, deadline=172800,
                            target=300000, gate=45, dock=415))
    ext = dict(i=0, order="A", base="A", lane="L", point="P", kind="BUNDLE", channel="STANDARD",
               risk="CASE", day=0, first=True, prepared=False, arrival=0, unload=1, scan=99,
               ready=100, call=14300, handover=14400, cutoff=28800, exit=36000, limit=172899,
               late=False, penalty=None, bus=0, pool=0, trip=-1, loadStart=29215, loadEnd=29315,
               qty=1, grams=100000, cube=320000000, net=30000, gross=35000, book=raw, price=3200,
               transfer=2000, work=100, paidS=191, packing=0, preWait=1, readyWait=789, postWait=1200)
    local = dict(ext, prepared=True, ready=101, call=100800, handover=100900, cutoff=115200,
                 exit=122400, loadStart=115615, loadEnd=115715, book=packed, price=5000,
                 paidS=192, packing=500, readyWait=5595, postWait=1195)
    bus = dict(bus=0, ids=[0], cut=28800, departure=36000, pool=0, poolKey="P/STANDARD/N",
               load=[100000, 320000000, 1, 100, 0], cap=[200000, 600000000, 2, 200, 0],
               net=30000, gross=35000, qty=1, purchase=3200, labor=290, vehicleWait=12000,
               extra=12290, inc=-9090, topup=9090, fullFee=823048, minBase=309090,
               minOther=1132138, requiredPrior=300000)
    delayed = dict(bus, cut=115200, departure=122400, load=[150000, 500000000, 1, 100, 0],
                   purchase=5000, inc=-7290, topup=7290, minBase=307290, minOther=1130338)
    return [ext], [local], [bus], [delayed], model, [profile], [32000, 1]


class LedgerWitnessTests(unittest.TestCase):
    def test_ticket_rounding_and_minimum_wait(self):
        self.assertEqual([w._wait(s) for s in (0, 1, 18, 19)], [0, 1, 1, 2])
        self.assertEqual(2 * w._quote(1, 500000, [1, 1]), 2)
        self.assertEqual(w._quote(2, 1000000, [1, 1]), 1)
        self.assertEqual(w._quote(1599999999, 1, [1, 1]), 0)
        self.assertEqual(w._quote(1600000000, 1, [1, 1]), 1)
        with self.assertRaises(ValueError):
            w._wait(-1)

    def test_payroll_boundary(self):
        end = 30 * 86400
        self.assertEqual(w._payroll(0)["lastLocal"], end)
        self.assertEqual(w._payroll(end)["shifts"], 90)
        self.assertEqual(w._payroll(end + 1)["salary"], 91 * 28800 * 29)

    def test_controlled_pair_and_exact_cutoff(self):
        result = w._verify(*_fixture())
        self.assertTrue(all(type(v) is int for v in result.values()))
        self.assertEqual(result["ext_topup60"], 3090)
        self.assertEqual(result["local_topup0"], 0)
        self.assertEqual(result["ext_profit"], 30000 - 2000 - 12290 - 1990 - 29 * 2592000)
        self.assertEqual(result["local_noWait"], 30000 - 2000 - 500 - 5000 - 29 * 2592000)
        self.assertEqual(result["ext_directOnly"], 30000 - 2000 - 12290 - 1990 - 191)
        self.assertEqual(result["prepared_readyWait"], 4806)
        self.assertEqual(result["prepared_postWait"], -5)
        self.assertEqual(result["others_preWait"], 0)
        self.assertEqual(result["costDelta"], 5301)
        self.assertEqual(result["profitDelta"], -5301)
        self.assertEqual((result["grams2"], result["cube2"]), (1600, 2000))
        self.assertEqual((result["price2"], result["group2"]), (-3600, 0))
        self.assertEqual(result["topupLocalGroupExtPrice"], 9090)
        self.assertEqual(result["topupExtGroupLocalPrice"], 7290)
        self.assertEqual(w._split(4, 8, 5, 6), (3, 5))

    def test_crossed_floor_uses_original_work(self):
        rows, _, buses, *_ = _fixture()
        # The hypothetical price can cover the original labor plus wait.
        _, crossed = w._buses(rows, [dict(price=12291, work=10000)], buses)
        self.assertEqual(crossed, 0)

    def test_invalid_ledgers_fail_closed(self):
        for side, key, bad in ((0, "preWait", True), (0, "cutoff", 14400), (0, "order", "B"),
                               (1, "work", 101), (1, "paidS", 191), (1, "packing", 499),
                               (1, "price", 4999), (2, "ids", [0, 0]), (2, "purchase", 3199),
                               (3, "topup", 7289), (3, "load", [150000, 500000000, True, 100, 0])):
            with self.subTest(side=side, key=key), self.assertRaises(ValueError):
                data = _fixture()
                data[side][0][key] = bad
                w._verify(*data)
        with self.assertRaisesRegex(ValueError, "unassigned"):
            data = _fixture()
            data[2].clear()
            w._verify(*data)
        with self.assertRaisesRegex(ValueError, "DEV scope"):
            w.verify_ledger(*_fixture())
