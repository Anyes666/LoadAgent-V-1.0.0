"""同点收入和固定单列上界的手算边界。"""
from copy import deepcopy
import json
import unittest

from experiments.linyi_own.necessary import audit


DAY = 86_400
GATE = 1_123_048


def _profile(key, net, lengths=(5000, 4000), stop="L07-P01", **changes):
    units = [dict(mm=[length, 100, 100], grossG=20) for length in lengths]
    return dict(id=key, stop=stop, lane=stop[:3], netFreightFen=net, channel="STANDARD",
                hard=False, solo=True, requiresDeclaration=False, kind="LOOSE",
                pieces=3, weightG=15*len(units), units=units,
                packed=[sum(lengths)*10_000, 20*len(units), 1]) | changes


def _inputs(profiles, stream, scans):
    truck = dict(code="CONTRACT_17500", source="CONTRACT", mm=[17500, 2400, 2900],
                 payload_g=200, limit_mm3=449_999_999, cost_fen=823_048)
    hire = dict(truck, code="HIRED_17500", source="HIRED", cost_fen=1)
    events = [[s+99, s+100, s+500, -1, s+200, a, s, s+8] for (a, _), s in zip(stream, scans, strict=True)]
    return profiles, stream, dict(templates=[hire, truck]), events


def _copies():
    profiles = [_profile("toy-a", 280_762), _profile("toy-b", -10),
                _profile("toy-c", GATE, requiresDeclaration=True),
                _profile("toy-d", GATE, kind="FORM", channel="EXPERT"),
                _profile("toy-e", GATE, stop="L07-P02", hard=True, channel="ISO")]
    stream = [[0, i] for i in range(5)] + [[DAY, 0], [DAY, 5], [DAY, 5]]
    return _inputs(profiles, stream, [20, 10, 50, 60, 70, DAY+10, DAY+10, 2*DAY+10])


class NecessaryTests(unittest.TestCase):
    def test_adjacent_exception_and_price_arithmetic(self):
        args = _copies()
        before = deepcopy(args)
        result = audit(*args)
        self.assertEqual(args, before)
        summary = result["summary"]
        self.assertEqual(summary["thresholdFen"], GATE)
        self.assertEqual(summary["adjacentDays"], dict(groupCount=58, passingGroupCount=1,
                         commonWindowCount=1, maxNetFreightFen=GATE))
        row, = result["private"]["adjacentExceptions"]
        prices = {"200": 740_048, "300": 548_548, "400": 690_000}
        self.assertEqual(row, dict(stop="L07-P01", day0=0, day1=1, tickets=5, pieces=15, units=10,
                         netFreightFen=GATE-10, positiveNetFreightFen=GATE, weightG=150,
                         packedG=200, packedMm3=450_000_000, singleLaneMm=45_450,
                         lengthExceeded=True, payloadExceeded=False, volumeExceeded=True,
                         earliestScanEndS=18, latestScanEndS=2*DAY+18, earliestExitS=2*DAY+18,
                         latestExitS=2*DAY+18, commonWindow=True, byPriceFen=prices, fixedLaneFen=548_548))
        variants = summary["scan48h"]
        self.assertEqual(variants["firstCopies"]["maxNetFreightFen"], GATE//2)
        both = variants["allCopies"]
        self.assertEqual((both["windowCount"], both["tickets"]), (4, 5))
        self.assertEqual((both["passingStopCount"], both["fixedLanePassingStopCount"]), (1, 0))
        self.assertEqual(both["maxByPriceFen"], prices)
        self.assertEqual(both["maxFixedLaneFen"], 548_548)
        self.assertEqual(result["private"]["scan48h"]["allCopies"][1]["windowCount"], 0)
        self.assertNotIn("L07", json.dumps(summary, allow_nan=False))
        self.assertNotIn("toy-", json.dumps(result, allow_nan=False))

    def test_three_arrival_days_exact_48h_and_one_second_later(self):
        args = _inputs([_profile("a", 400_000, (1000,))], [[d*DAY, 0] for d in range(3)],
                       [300, DAY+300, 2*DAY+300])
        summary = audit(*args)["summary"]
        self.assertEqual(summary["adjacentDays"]["passingGroupCount"], 0)
        scan = summary["scan48h"]["firstCopies"]
        self.assertEqual((scan["maxFixedLaneFen"], scan["fixedLanePassingStopCount"]), (1_200_000, 1))
        args[3][-1][6] += 1
        self.assertEqual(audit(*args)["summary"]["scan48h"]["allCopies"]["maxNetFreightFen"], 800_000)

    def test_adjacent_days_without_common_time_and_boundary_length(self):
        args = _inputs([_profile("a", GATE//2, (8575,))], [[0, 0], [DAY, 0]], [10, 2*DAY+11])
        result = audit(*args)
        row, = result["private"]["adjacentExceptions"]
        self.assertFalse(row["commonWindow"])
        self.assertFalse(row["lengthExceeded"])
        self.assertEqual((row["singleLaneMm"], row["fixedLaneFen"]), (17_200, GATE))
        self.assertEqual(result["summary"]["scan48h"]["allCopies"]["passingStopCount"], 0)

    def test_minimum_is_taken_within_each_window(self):
        args = _inputs([_profile("a", 900_000, (29_950,)), _profile("b", 600_000, (950,))],
                       [[0, 0], [0, 1]], [10, 2*DAY+11])
        scan = audit(*args)["summary"]["scan48h"]["firstCopies"]
        self.assertEqual(scan["maxFixedLaneFen"], 600_000)
        self.assertGreater(min(scan["maxByPriceFen"].values()), scan["maxFixedLaneFen"])

    def test_invalid_units_timing_and_copy_markers(self):
        for corrupt in (
            lambda p,s,v,e: e.pop(),
            lambda p,s,v,e: e[0].__setitem__(6, -1),
            lambda p,s,v,e: e[0].__setitem__(0, 27),
            lambda p,s,v,e: e[0].__setitem__(6, 20.0),
            lambda p,s,v,e: s[-1].__setitem__(1, 0),
            lambda p,s,v,e: s[-1].__setitem__(1, 10),
            lambda p,s,v,e: p[0]["units"][0]["mm"].__setitem__(0, 0),
            lambda p,s,v,e: p[0]["packed"].__setitem__(1, 1),
            lambda p,s,v,e: v["templates"][1].update(cost_fen=823_047),
        ):
            args = _copies()
            corrupt(*args)
            with self.subTest(corrupt=corrupt), self.assertRaises(ValueError):
                audit(*args)
