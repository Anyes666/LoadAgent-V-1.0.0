"""手算微例。无文件输入，不导入装载或优化模块。"""
import json
import unittest

from experiments.linyi_own.bounds import analyze


def bill(i=1, net=190, stop="L07-P01", **changes):
    p = dict(id=f"private-ticket-{i}", lane=stop[:3], stop=stop, weightG=1000,
             declaredMm3=2_000_000, netFreightFen=net, freightFen=net+40, intakeN=1,
             solo=True, hard=False, auto=True, requiresDeclaration=False,
             kind="LOOSE", channel="STANDARD")
    return {**p, **changes}


def fleet():
    return dict(templates=[
        dict(source="CONTRACT", code="A", mm=[4200, 2000, 2000], cost_fen=100),
        dict(source="CONTRACT", code="B", mm=[13000, 2300, 2700], cost_fen=730_000),
        dict(source="SLOT", code="C", mm=[2100, 2000, 2000], cost_fen=1),
        dict(source="HIRED", code="D", mm=[4200, 2000, 2000], cost_fen=1),
    ])


def history():
    return [dict(ref=f"private-anchor-{i}", stop="L07-P01", mm=13000, fee=730_000,
                 issues=[]) for i in range(2)]


class BoundsTests(unittest.TestCase):
    def test_tiers_and_point_lane_denominators(self):
        profiles = [
            bill(),  # 190 - 90 = 100
            bill(2, 10, auto=False),  # 10 - 302 < 0，整票可以不取
            bill(3, 387, auto=False, requiresDeclaration=True, intakeN=2),  # 387 - 347 = 40
            bill(4, 305, auto=False, kind="FORM", channel="EXPERT"),  # 305 - 302 = 3
            bill(5, 900_000, "L08-P01", auto=False, hard=True, solo=False,
                 kind="RISK", channel="ISO"),
            bill(6, 170, "L07-P02"),  # 同线不同点，80
        ]
        result = analyze(profiles, fleet(), history())
        self.assertNotIn("private-", json.dumps(result, allow_nan=False))
        self.assertEqual((result["inputCount"], result["pointCount"], result["laneCount"]), (6, 3, 2))
        for key, count, expected in (("strict", 2, 100), ("ordinary", 3, 140), ("nonIso", 4, 143)):
            tier = result["tiers"][key]
            point = tier["points"]["L07-P01"]
            self.assertEqual((point["count"], point["maxPayableFen"]), (count, expected))
            self.assertEqual(tier["points"]["L08-P01"]["count"], 0)
            self.assertEqual(tier["lanes"]["L07"]["maxPayableFen"], expected + 80)
            self.assertEqual(tier["total"], tier["lanes"]["L07"])
            self.assertEqual(set(tier["contracts"]), {"4200", "13000"})
        strict = result["tiers"]["strict"]
        self.assertEqual(strict["points"]["L07-P01"], dict(
            count=2, weightG=2000, declaredMm3=4_000_000, netFreightFen=200,
            freightFen=280, laborFen=392, maxPayableFen=100))
        m = strict["contracts"]["4200"]
        self.assertEqual((m["pointsAtBreakEven"], m["pointsPositive"], m["lanesPositive"]), (1, 0, 1))
        self.assertEqual(m["focusGapFen"], 0)
        history13 = result["anchor13m"]
        self.assertEqual(history13["matchedCount"], 2)
        self.assertFalse(history13["isQuote"])
        self.assertEqual(history13["byTier"]["strict"],
                         dict(gapFen=729_900, netGapFen=729_800, grossGapFen=729_720))

    def test_legacy_target_and_never_mix_points(self):
        result = analyze([bill(1, 300_190), bill(2, 300_189, "L08-P01")], fleet(), [])
        m = result["tiers"]["strict"]["contracts"]["4200"]
        self.assertEqual((m["pointsAtLegacyTarget"], m["lanesAtLegacyTarget"]), (1, 1))
        self.assertEqual(m["focusGapFen"], -300_000)
        self.assertIsNone(result["anchor13m"]["feeFen"])

    def test_restrict_historical_scope(self):
        for changes in (dict(stop="L07-P02"), dict(mm=13750), dict(fee=729_999),
                        dict(issues=["mass"])):
            rows = history()
            rows[1].update(changes)
            self.assertEqual(analyze([bill()], fleet(), rows)["anchor13m"]["byTier"], {})
        result = analyze([bill(stop="L08-P01")], fleet(), history())
        self.assertEqual(result["anchor13m"]["byTier"], {})
        self.assertIsNone(result["tiers"]["strict"]["contracts"]["13000"]["focusGapFen"])

    def test_malformed_or_duplicate_records(self):
        trucks = fleet()
        trucks["templates"].append(dict(trucks["templates"][0], code="duplicate-length"))
        a = history()
        missing = bill()
        del missing["netFreightFen"]
        for args in (([], fleet(), []), ([bill(), bill()], fleet(), []), ([missing], fleet(), []),
                     ([bill(stop="unsafe")], fleet(), []), ([bill(auto=None)], fleet(), []),
                     ([bill(weightG=True)], fleet(), []), ([bill(hard=True)], fleet(), []),
                     ([bill()], {}, []), ([bill()], trucks, []), ([bill()], fleet(), [a[0], a[0]])):
            with self.assertRaises(ValueError):
                analyze(*args)
