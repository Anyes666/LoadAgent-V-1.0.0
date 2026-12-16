"""纯构造账。仅使用任意数字和虚构标签，不读交付包或业务文件。"""
import json
import unittest

from experiments.linyi_lane_scale import backup as b


RATE = [1000000, 1]  # 以下小体积样例按质量每克一分
CAP = [25000, 1000000000, 3, 6740, 0]


def example():
    rows, buses, n0, n2, visits = [], [], [], [], []
    match = dict(focus=[], visits=[], oldBusRemoval=[])

    def bus(prices, handover, cut):
        i, j = len(rows), len(buses)
        for k, price in enumerate(prices):
            start = cut + 415 + 100 * k
            rows.append(dict(i=i + k, bus=j, pool=0, day=day, point="test-point", base="test-name",
                             arrival=offset, unload=offset, scan=offset + 1000, first=True, trip=-1, qty=1,
                             channel="STANDARD", prepared=False, ready=handover - 100, call=handover - 100,
                             work=100, handover=handover, cutoff=cut, loadStart=start, loadEnd=start + 100,
                             exit=cut + 7200, limit=offset + 173800, late=False, book=[2000, price, 1],
                             grams=price, net=5000, price=price, paidS=400, packing=0, transfer=2000, preWait=0,
                             readyWait=0, postWait=(cut + 7200 - handover + 17) // 18))
        n, total = len(prices), sum(prices)
        buses.append(dict(bus=j, pool=0, poolKey="test-point/STANDARD/N", ids=list(range(i, i + n)),
                          cut=cut, departure=cut + 7200, cap=CAP.copy(), load=[total, 2000 * n, n, 100 * n, 0],
                          purchase=total, extra=12090 + 200 * n, topup=max(0, 12090 + 200 * n - total),
                          conditionalPurchase=False))

    for day in range(0, 30, 7):
        offset = day * 86400
        i, j, price = len(rows), len(buses), 3008 if day == 28 else 3006
        bus([price, 20000], offset + 10000, offset + 14400)
        bus([5000], offset + 101000, offset + 115200)
        call, scan = offset + 100800, offset + 1000
        solo, finish = call + 2260, call + 2360
        common = dict(day=day, ref="H09", stop="test-point", baseTickets=38, baseNet=1200000,
                      baseRawG=100000, baseRawV=2000000, fee=823048, residual=10000, call=call,
                      dock=call + 1845, vehicleWait=75, baseLimitProxy=offset + 172800, onTime=True, passes=True)
        ready = 3138 if day == 28 else 3137
        n0.append(dict(**common, ids=[], exit=solo, load=0, baseWait=4788, unloadLabor=830,
                       stopWait=692, ownB=331000, mass=100000, cube=2000000))
        n2.append(dict(**common, ids=[i], exit=finish, load=100, baseWait=5016, unloadLabor=1030,
                       stopWait=859, ownB=330000, mass=100100 + price, cube=2003000, localDirect=912 + ready))
        gains = dict(transfer=2000, price=price, packing=-300, preWait=0, readyWait=-ready, postWait=513)
        amount = sum(gains.values())
        match["focus"].append(dict(i=i, day=day, oldBus=j, base="test-name", point="test-point",
                                   net=5000, g=price, qty=1, book=[3000, price + 100, 1],
                                   oldScan=scan, arrival=offset, scan=scan, ready=call - 18 * ready,
                                   call=call, loadStart=solo, loadEnd=finish, exit=finish, waitS=18 * ready,
                                   shiftS=finish - offset - 21600, before=20600, after=finish - scan,
                                   gains=gains, onTicket=amount, paidDelta=80))
        match["visits"].append(dict(day=day, call=call, ids=[i], delayed=100, onTicket=amount,
                                    fixedRoster=amount - 595, truckDelta=-595, direct=amount - 875))
        match["oldBusRemoval"].append(dict(ids=[i], empty=False, savedTopup=0, oldPaid=20000 + price,
                                           newPaid=20000))
        visits.append(dict(day=day + 1, call=call, scan=scan, exit=finish, service=515, net=5000,
                           ticket=amount, extra=dict(baseWait=228, vehicleWait=0, unloadLabor=200, stopWait=167),
                           combinedZero=amount - 595 - price, refund=price, combined=amount - 595,
                           localSlack=70640, baseSlack=69640, workProxy=330000, baseWorkProxy=331000))
    grid = []
    for d, charge in ((0, 0), (300, 1724)):
        for p, gain, minimum in ((0, -7596, -1520), (50, -80, -16), (100, 7436, 1487)):
            grid.append(dict(seconds=d, stage="both", refundPct=p, allFull=gain - 5 * charge,
                             minFull=minimum - charge, lowest=330000 - charge - 2 * d,
                             charged=charge * 5, refund=15032 * p // 100, timely=True))
    delays = dict(grid=grid, visits=[dict(v, directZero=v["combinedZero"] - 280) for v in visits])
    return rows, buses, match, n0, n2, RATE, dict(frozen=7436, zero=-7596, visits=visits), delays, b.GRID


class Backup(unittest.TestCase):
    def test_positive_nonparticipation(self):
        row=b._combine(dict(gainFen=-50,extraEachEndS=0),
            dict(gainFen=40,mode="SHARED",refundPct=100,noticeLagS=0,missing=0,late=0),
            [dict(gainFen=-50)],[dict(gainFen=40)],[0,100])
        self.assertEqual(row["strictBps"],0)

    def test_five_and_pairing(self):
        args = example()
        before = json.dumps(args)
        summary, detail = b.analyze(*args)
        self.assertEqual(json.dumps(args), before)
        self.assertNotIn("test-", json.dumps([summary, detail]))
        self.assertEqual([len(summary[k]) for k in ("success", "failure", "grid")], [12, 32, 96])
        self.assertEqual([len(detail[k]) for k in ("visits", "success", "failure")], [5, 60, 160])
        self.assertEqual(summary["success"][6]["refundFen"], 4 * 2104 + 2105)  # 每次向下取分
        self.assertEqual(summary["success"][-3]["gainFen"], 7436)
        self.assertEqual(summary["success"][-3]["minFen"], 1487)
        shared = summary["failure"][-8]
        self.assertEqual(shared["rebookFen"], 1000)  # 原班已补到保底，只增加五次两岗各100秒
        self.assertEqual(shared["topupChangeFen"], 1000 - 15532)
        self.assertEqual(summary["failure"][-4]["rebookFen"], 5 * 12290)
        r = detail["failure"][-40]
        self.assertEqual((r["handoverS"], r["loadStartS"], r["loadEndS"]), (101001, 115715, 115815))
        self.assertEqual(r["gainFen"], 3006 - 200 - 300 - 3687)
        a = summary["grid"][-24]
        p = a["strictBps"]
        self.assertGreater(p * 7436 + (10000 - p) * a["failureFen"], 0)
        self.assertLessEqual((p - 1) * 7436 + (10001 - p) * a["failureFen"], 0)
        self.assertEqual((a["oneWorstFen"], a["oneBestFen"]), (7436 - 1487 + r["gainFen"],) * 2)

    def test_unfulfilled_branch_stays_unpriced(self):
        report, _ = b.analyze(*example())
        result = report["grid"][-21]
        self.assertEqual((result["late"], result["missing"]), (4, 1))
        for k in ("strictBps", "failureFen", "oneBestFen", "oneWorstFen"):
            self.assertIsNone(result[k])
        self.assertEqual([r["fen100"] for r in result["expected"]], [None] * 5 + [743600])
        self.assertEqual(report["failure"][-1]["late"], 5)
        self.assertIsNone(report["failure"][-1]["gainFen"])

    def test_strict_cut_tier_and_deadline(self):
        ext, buses, matches, *_ = example()
        lanes, caps = b._index(ext, buses, RATE)
        f = matches["focus"][0]
        booking = b._booking(ext[0], f, (lanes, caps), RATE, "SOLO", 115100)
        self.assertEqual((booking["handoverS"], booking["cutS"]), (115200, 129600))
        visit = dict(day=1, callS=100800, readyS=60000, limitS=136800, maxRefundFen=4000,
                     preWaitFen=50, packingFen=300, originalWaitFen=[100, 0, 0])
        self.assertEqual(b._failure(visit, booking, 100, 14300)["status"], "OK")
        visit["limitS"] -= 1
        self.assertIsNone(b._failure(visit, booking, 100, 14300)["gainFen"])
        f["book"][1] = 25001
        caps["L"] = [50000, *CAP[1:]]
        self.assertIsNone(b._booking(ext[0], f, (lanes, caps), RATE, "SHARED", 100800))
        self.assertEqual(b._booking(ext[0], f, (lanes, caps), RATE, "SOLO", 100800)["tier"], "L")
        self.assertEqual(b._buy([1600, 1, 1], [500000, 1]), 1)
        self.assertEqual(b._bill(0, 0), 0)

    def test_corrupt_receipts_rejected(self):
        for mutate in (lambda a: a[1][0].update(topup=1),
                       lambda a: a[2]["focus"][0].update(call=1),
                       lambda a: a[2]["focus"][0].update(book=[1, 1, 1]),
                       lambda a: a[2]["oldBusRemoval"][0].update(newPaid=1),
                       lambda a: a[7]["grid"][0].update(allFull=1)):
            args = example()
            mutate(args)
            with self.assertRaises(ValueError):
                b.analyze(*args)

    def test_frozen_tail_and_strict_positive_threshold(self):
        ext, buses, matches, *_ = example()
        index = b._index(ext, buses, RATE)
        f = matches["focus"][0]
        # 包装后的工作量、体积、重量或票数中任意一项超出班内余量均须跳过。
        for axis, blocked in enumerate((CAP[0] - 3105, CAP[1] - 2999, CAP[2], 6641)):
            buses[1]["load"] = [5000, 2000, 1, 100, 0]
            buses[1]["load"][axis] = blocked
            next_bus = b._booking(ext[0], f, index, RATE, "SHARED", 100800)
            self.assertGreater(next_bus["cutS"], 115200)
        win = dict(gainFen=10, extraEachEndS=0)
        loss = dict(gainFen=-10, late=0, missing=0, mode="SHARED", refundPct=100, noticeLagS=0)
        mixed = b._combine(win, loss, [dict(gainFen=n) for n in (9, 1)],
                           [dict(gainFen=n) for n in (-9, -1)], [50])
        self.assertEqual(mixed["strictBps"], 5001)
        self.assertEqual(mixed["expected"][0]["fen100"], 0)
        self.assertEqual((mixed["oneBestFen"], mixed["oneWorstFen"]), (8, -8))
