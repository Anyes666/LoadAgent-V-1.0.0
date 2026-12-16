"""整车面积、额定载重、名义容积必要条件的合成手算复核。"""
from copy import deepcopy
import json
from math import prod
import unittest

from experiments.linyi_own.concentration import CONTRACT_MM, DAY_S
from experiments.linyi_own.relax import audit


def _profile(name, net, units, **changes):
    units = [dict(mm=mm, grossG=gross) for mm, gross in units]
    return dict(id=name, stop="L01-P01", lane="L01", netFreightFen=net, channel="STANDARD",
                hard=False, solo=True, requiresDeclaration=False, kind="LOOSE",
                pieces=len(units), weightG=1, units=units,
                packed=[sum(prod(u["mm"]) for u in units), sum(u["grossG"] for u in units), 1]) | changes


def _inputs(profiles, stream, scans, *, fee=800_000, payload=1_300_000, volume=2_000_000_000):
    trucks = [dict(code=f"CONTRACT_{length}", source="CONTRACT", mm=[length, 1000, 2000],
                   payload_g=10_000_000, limit_mm3=10_000_000_000, cost_fen=fee)
              for length in CONTRACT_MM]
    trucks[0].update(payload_g=payload, limit_mm3=volume)
    trucks.append(dict(code="HIRED_4200", source="HIRED"))
    events = [[scan + 8, 0, 0, 0, 0, arrival, scan]
              for (arrival, _), scan in zip(stream, scans, strict=True)]
    return profiles, stream, dict(templates=trucks), events


class RelaxTests(unittest.TestCase):
    def test_inclusive_closure_copies_strict_eligibility_and_whole_vehicle_capacity(self):
        units = [([1000, 1000, 500], 400_000), ([1000, 1000, 500], 200_000)]
        profiles = [_profile("one", 300_000, units),
                    _profile("excluded", 9_000_000, units, requiresDeclaration=True),
                    _profile("other", 9_000_000, units, stop="L01-P02", hard=True, channel="ISO")]
        stream = [[0, i] for i in range(3)] + [[DAY_S, 0], [DAY_S, 3], [2*DAY_S, 0]]
        args = _inputs(profiles, stream, [10, 10, 10, DAY_S+10, DAY_S+10, 2*DAY_S+10])
        before = deepcopy(args)
        result = audit(*args)
        self.assertEqual(args, before)
        summary = result["summary"]
        self.assertEqual((summary["stopCount"], summary["tickets"], summary["windowCount"]), (2, 4, 3))
        self.assertEqual(set(summary["byVehicle"]), {str(mm) for mm in CONTRACT_MM})
        small = summary["byVehicle"]["4200"]
        self.assertEqual(small["capacity"], dict(weightG=1_300_000, volumeMm3=2_000_000_000, areaMm2=4_200_000))
        self.assertEqual(small["thresholdFen"], 1_100_000)
        self.assertEqual(small["maxFen"], dict(net=1_200_000, unlimited=1_167_000, floor=1_086_000))
        self.assertEqual(small["passingWindowCount"], dict(net=1, unlimited=1, floor=0))
        self.assertEqual(small["passingStopCount"], dict(net=1, unlimited=1, floor=0))
        self.assertEqual(summary["byVehicle"]["6800"]["maxFen"]["floor"], 1_164_000)
        self.assertEqual(result["private"]["byStop"][1]["windowCount"], 0)
        self.assertNotIn("L01", json.dumps(summary, allow_nan=False))
        self.assertNotIn("excluded", json.dumps(result, allow_nan=False))

        args[3][-1][0] += 1
        args[3][-1][6] += 1
        shifted = audit(*args)["summary"]["byVehicle"]["4200"]
        self.assertEqual(shifted["maxFen"], dict(net=900_000, unlimited=885_000, floor=846_000))
        self.assertEqual(shifted["passingWindowCount"], dict(net=0, unlimited=0, floor=0))

    def test_binds_volume_or_weight_in_each_window_before_comparing_maximum(self):
        profiles = [_profile("dense", 400_000, [([10, 10, 10], 15_000_000)]),
                    _profile("bulky", 400_000, [([1000, 1000, 30_000], 1)]),
                    _profile("negative", -999_999, [([1000, 1000, 1000], 1)])]
        args = _inputs(profiles, [[0, 0], [0, 1], [0, 2]], [2*DAY_S+11, 10, 10], payload=1_000_000)
        small = audit(*args)["summary"]["byVehicle"]["4200"]
        self.assertEqual(small["maxFen"], dict(net=400_000, unlimited=30_000, floor=30_000))

    def test_ceil_once_after_summing_unrounded_contributions_and_include_equality(self):
        profiles = [_profile("first", 250_000, [([1, 1, 1], 17)]),
                    _profile("second", 250_001, [([1, 1, 1], 18)])]
        # 300 元/吨，1 克容量减 35 克票量，整窗上界为 499999.98 分。
        args = _inputs(profiles, [[0, 0], [0, 1]], [10, 10], fee=200_000, payload=1)
        small = audit(*args)["summary"]["byVehicle"]["4200"]
        self.assertEqual(small["maxFen"], dict(net=500_001, unlimited=500_000, floor=500_000))
        self.assertEqual(small["passingWindowCount"], dict(net=1, unlimited=1, floor=1))

    def test_invalid_catalog_capacity_stream_copy_and_packed_quantity(self):
        profiles = [_profile("one", 10, [([1, 1, 1], 1)])]
        args = _inputs(profiles, [[0, 0], [DAY_S, 0], [DAY_S, 1]], [10, DAY_S+10, DAY_S+10])
        for corrupt in (
            lambda p, s, v, e: v["templates"].pop(0),
            lambda p, s, v, e: v["templates"][0].update(limit_mm3=1.5),
            lambda p, s, v, e: v["templates"][0]["mm"].__setitem__(1, 0),
            lambda p, s, v, e: e[0].__setitem__(0, 17),
            lambda p, s, v, e: s[-1].__setitem__(1, 0),
            lambda p, s, v, e: p[0]["packed"].__setitem__(1, 2),
        ):
            malformed = deepcopy(args)
            corrupt(*malformed)
            with self.subTest(corrupt=corrupt), self.assertRaises(ValueError):
                audit(*malformed)
