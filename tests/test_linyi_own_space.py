"""合成整票和预装块。无需企业数据、装车搜索或仿真。"""
from copy import deepcopy
from math import prod
import json
import unittest

from experiments.linyi_calibration import pack
from experiments.linyi_modes import layout
from experiments.linyi_own.space import audit


TRUCK = dict(mm=[6000, 2450, 3000], door_mm=[2300, 2600],
             payload_g=5_000_000, limit_mm3=40_000_000_000)
PRELOAD = dict(grams=700_000, mm3=2200 * 2600 * 999 + 1)


def profile(mass=1000, volume=400_000_000, pieces=1):
    p = dict(id="private-template", pieces=pieces, weightG=mass, declaredMm3=volume,
             kind="NEW", hard=False, realClearance=False, reason=None)
    k, recipe = pack.grade(p, dict(hold=False, family="COMPACT"), 120_000)
    p.update(kind=k, recipe=recipe, units=list(pack.make_units(p, k, recipe)))
    p["packed"] = [sum(prod(u["mm"]) for u in p["units"]),
                   sum(u["grossG"] for u in p["units"]), 1]
    return p


class SpaceTests(unittest.TestCase):
    def test_preload_ceiling_capacity_and_empty(self):
        empty = audit(TRUCK, None, [])
        self.assertEqual((empty["ok"], empty["errors"], empty["stageChecks"]), (False, ["EMPTY"], []))
        result = audit(TRUCK, PRELOAD, [])
        self.assertTrue(result["ok"])
        self.assertEqual(result["units"], [layout.block(TRUCK, PRELOAD)])
        self.assertEqual((result["cubeMm3"], result["massG"], result["loadS"]),
                         (5_720_000_000, 700_000, 0))
        self.assertEqual(result["stageChecks"], [dict(stage="PRELOAD", count=1, massG=700_000,
            moment2Gmm=[700_000 * 9600, 700_000 * 2450], centered=True, required=True)])
        limited = dict(TRUCK, limit_mm3=PRELOAD["mm3"], payload_g=699_999, door_mm=[2299, 2599])
        self.assertEqual(audit(limited, PRELOAD, [])["errors"],
                         ["DOOR_SIDE[0]", "LIFT_HEIGHT[0]", "PAYLOAD", "VOLUME"])
        custom = audit(TRUCK, dict(PRELOAD, mm3=10_000_000_000), [], 2000, 2000)
        self.assertEqual(custom["units"][0]["xyz"], [3350, 225, 0])
        self.assertEqual(custom["units"][0]["mm"], [2500, 2000, 2000])

    def test_mixed_identical_to_fixed_layout_and_per_unit_offsets(self):
        lines = [(9, profile(1_260_000, 600_000_000, 6)), (2, profile(4000, 100_000_000))]
        original = deepcopy((TRUCK, PRELOAD, lines))
        result = audit(TRUCK, PRELOAD, lines)
        self.assertEqual(original, (TRUCK, PRELOAD, lines))
        self.assertTrue(result["ok"])
        self.assertFalse(result["safetyCertified"])
        self.assertNotIn("private-", json.dumps(result, allow_nan=False))
        expected = layout.place(TRUCK, layout.block(TRUCK, PRELOAD), lines)
        for key in ("units", "legs"):
            self.assertEqual(result[key], expected[key])
        self.assertEqual([u["key"] for u in result["units"]], ["PRELOAD", "9.0", "9.1", "2.0"])
        self.assertEqual(result["loadS"], 2 * (8 + 42 + 90) + 8 + 26 + 64)
        self.assertEqual([c["stage"] for c in result["stageChecks"]],
                         ["PRELOAD", "PREFIX", "PREFIX", "DEPARTURE"])
        mx, my = expected["legs"][1]["moment2_g_mm"]
        self.assertEqual(result["stageChecks"][-1]["moment2Gmm"], [mx, my - 400 * 420_000])

    def test_local_only_centering_and_diagnostic_prefix(self):
        # 4 个长 1200 mm 的居中单元，首具中心超出 80%，出发时整列居中。
        vehicle = dict(TRUCK, mm=[5251, 2450, 3000])
        result = audit(vehicle, None, [(i, profile()) for i in range(4)])
        self.assertTrue(result["ok"])
        self.assertEqual([u["xyz"][0] for u in result["units"]], [3900, 2650, 1400, 150])
        first, *_, last = result["stageChecks"]
        self.assertFalse(first["centered"])
        self.assertFalse(first["required"])
        self.assertTrue(last["centered"] and last["required"])
        self.assertEqual(last["moment2Gmm"], [112_000 * 5250, 112_000 * 2450])
        blocked = dict(vehicle, mm=[5249, 2450, 3000], door_mm=[1099, 2600])
        errors = audit(blocked, None, [(i, profile()) for i in range(4)])["errors"]
        self.assertIn("END_GAP[3]", errors)
        self.assertIn("DOOR_SIDE[0]", errors)

    def test_piece_threshold_one_gram_and_no_position_change(self):
        # 前具质心 2000，后具皮重中心 750、件中心 450。纵向下限 550 mm。
        vehicle = dict(TRUCK, mm=[2750, 2450, 3000])

        def check(g):
            return audit(vehicle, None, [(1, profile()), (2, profile(g, 100_000_000))])

        edge, outside = check(460_000), check(460_001)
        self.assertTrue(edge["ok"])
        self.assertEqual(edge["stageChecks"][-1]["moment2Gmm"][0], 1100 * edge["massG"])
        self.assertTrue(outside["legs"][1]["centered"])
        self.assertFalse(outside["ok"])
        self.assertEqual(outside["errors"], ["PIECE_CG_X[DEPARTURE]"])
        self.assertEqual(outside["stageChecks"][-1]["moment2Gmm"][0], 1100 * outside["massG"] - 200)
        self.assertEqual([u["xyz"] for u in edge["units"]], [u["xyz"] for u in outside["units"]])

    def test_piece_pass_does_not_replace_uniform_gate(self):
        vehicle = dict(TRUCK, mm=[5400, 2450, 3000])
        lines = [(0, profile(900_000, 100_000_000)), (1, profile()), (2, profile()), (3, profile())]
        result = audit(vehicle, None, lines)
        self.assertTrue(result["stageChecks"][-1]["centered"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["errors"], ["CG_X[DEPARTURE]"])

    def test_malformed_profile_is_not_silently_skipped(self):
        bad = profile()
        bad["units"][0]["netG"] += 1
        for p in (bad, dict(profile(), units=[]), dict(profile(), kind="FORM"),
                  dict(profile(), packed=[1, 2, 1])):
            with self.assertRaises(ValueError):
                audit(TRUCK, PRELOAD, [(1, p)])
        with self.assertRaises(ValueError):
            audit(TRUCK, PRELOAD, [], width=0)
