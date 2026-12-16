"""LY-OWN 金额上界的手算微例。"""

import json
import unittest

from experiments.linyi_own.concentration import analyze


def _inputs():
    def profile(key, net, stop="L07-P01", **changes):
        row = dict(id=key, stop=stop, lane=stop[:3], netFreightFen=net, channel="STANDARD",
                   hard=False, solo=True, requiresDeclaration=False, kind="LOOSE")
        return {**row, **changes}

    profiles = [
        profile("toy-a", 200_000),
        profile("toy-declaration", 100_000, requiresDeclaration=True),
        profile("toy-expert", 50_000, channel="EXPERT", kind="FORM"),
        profile("toy-negative", -250_000),
        profile("toy-second-point", 100_000, "L07-P02"),
        profile("toy-isolated", 1_000_000, "L08-P01", channel="ISO", hard=True),
    ]
    stream = [[i, i] for i in range(6)] + [
        [86_400, 0], [86_400, 6], [86_404, 4], [29 * 86_400 + 4, 4],
    ]
    orders = [
        dict(id=f"toy-order-{i}", arrival_s=arrival, day=arrival // 86_400, base=profiles[j % 6]["id"])
        for i, (arrival, j) in enumerate(stream)
    ]
    vehicles = dict(templates=[
        dict(code=f"v-{length}", source="CONTRACT", mm=[length, 2000, 2000], cost_fen=i * 100_000)
        for i, length in enumerate((4200, 6800, 9600, 13_000, 17_500), 1)
    ] + [dict(code="unused-hire", source="HIRED", mm=[4200, 2000, 2000], cost_fen=1)])
    return profiles, stream, orders, vehicles


class ConcentrationTests(unittest.TestCase):
    def test_daily_point_and_lane_money_bounds(self):
        result = analyze(*_inputs())
        scenarios = result["scenarios"]
        templates = scenarios["firstDailyTemplate"]
        strict = templates["strict"]
        self.assertEqual(strict["pointDay"]["groupCount"], 90)
        self.assertEqual(strict["laneDay"]["groupCount"], 60)
        self.assertEqual(strict["pointDay"]["maxNetFreightFen"], 200_000)
        self.assertEqual(templates["ordinary"]["pointDay"]["maxNetFreightFen"], 300_000)
        self.assertEqual(templates["nonIso"]["pointDay"]["maxNetFreightFen"], 350_000)
        self.assertEqual(strict["laneDay"]["maxNetFreightFen"], 300_000)
        self.assertEqual(strict["laneDay"]["maxStartDay"], 0)
        self.assertEqual(strict["laneDay"]["maxGroup"], "L07")
        self.assertEqual(strict["pointDay"]["contracts"]["4200"]["gapFen"], 200_000)

        copies = scenarios["allCopies"]["strict"]["pointDay"]
        self.assertEqual((copies["maxStartDay"], copies["maxEndDay"], copies["maxGroup"]), (1, 1, "L07-P01"))
        self.assertEqual(copies["maxNetFreightFen"], 400_000)
        self.assertEqual(copies["contracts"]["4200"],
                         dict(feeFen=100_000, thresholdFen=400_000, passingGroupCount=1, gapFen=0))
        self.assertEqual(copies["contracts"]["6800"]["passingGroupCount"], 0)
        self.assertEqual(len(copies["contracts"]), 5)
        self.assertEqual(result["inputCountsByDay"]["firstDailyTemplate"][:3], [6, 2, 0])
        self.assertEqual(result["inputCountsByDay"]["allCopies"][:3], [6, 3, 0])
        self.assertNotIn("toy-", json.dumps(result, allow_nan=False))

    def test_adjacent_days_window_and_zero_groups(self):
        result = analyze(*_inputs())
        strict = result["scenarios"]["firstDailyTemplate"]["strict"]
        self.assertEqual(strict["pointAdjacentDays"]["groupCount"], 29 * 3)
        self.assertEqual(strict["laneAdjacentDays"]["groupCount"], 29 * 2)
        self.assertEqual(strict["pointAdjacentDays"]["maxNetFreightFen"], 400_000)
        pair = strict["laneAdjacentDays"]
        self.assertEqual((pair["maxStartDay"], pair["maxEndDay"]), (0, 1))
        self.assertEqual(pair["maxNetFreightFen"], 600_000)
        self.assertEqual(pair["contracts"]["9600"]["passingGroupCount"], 1)
        private = result["private"]["allCopies"]["strict"]
        self.assertEqual(private["pointDay"][2]["maxNetFreightFen"], 0)
        self.assertEqual(private["laneDay"][4]["maxNetFreightFen"], 0)
        self.assertEqual(private["pointAdjacentDays"][-2],
                         dict(startDay=28, endDay=29, group="L07-P02", maxNetFreightFen=100_000))

    def test_invalid_mapping_units_and_repeat_markers(self):
        cases = (
            ("profile cents", lambda p, s, o, v: p[0].update(netFreightFen=20.0)),
            ("lane", lambda p, s, o, v: p[0].update(lane="L08")),
            ("channel", lambda p, s, o, v: p[0].update(hard=True)),
            ("profile id", lambda p, s, o, v: p[1].update(id=p[0]["id"])),
            ("order id", lambda p, s, o, v: o[1].update(id=o[0]["id"])),
            ("order day", lambda p, s, o, v: o[0].update(day=False)),
            ("arrival", lambda p, s, o, v: o[0].update(arrival_s=1)),
            ("order base", lambda p, s, o, v: o[0].update(base=p[1]["id"])),
            ("index bound", lambda p, s, o, v: s[7].__setitem__(1, len(p) * 2)),
            ("extra first", lambda p, s, o, v: s[7].__setitem__(1, 0)),
            ("copy before first", lambda p, s, o, v: s[6].__setitem__(1, 6)),
            ("incomplete day 0", lambda p, s, o, v: (s.pop(0), o.pop(0))),
            ("horizon", lambda p, s, o, v: s[-1].__setitem__(0, 30 * 86_400)),
            ("order count", lambda p, s, o, v: o.pop()),
            ("catalog length", lambda p, s, o, v: v["templates"][0]["mm"].__setitem__(0, 4.2)),
            ("contract coverage", lambda p, s, o, v: v["templates"].pop(0)),
            ("fee cents", lambda p, s, o, v: v["templates"][0].update(cost_fen=True)),
        )
        for label, corrupt in cases:
            with self.subTest(label=label), self.assertRaises(ValueError):
                args = _inputs()
                corrupt(*args)
                analyze(*args)
