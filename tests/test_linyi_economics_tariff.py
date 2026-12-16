import json
import unittest
from fractions import Fraction
from itertools import product

from experiments.linyi_economics import tariff


def synthetic():
    profiles = []
    templates = []
    for index in range(197):
        best = index == 0
        width = 1000 if best else 500
        profiles.append(dict(
            stop="synthetic", netFreightFen=200, weightG=2_000_000 if best else 600_000,
            declaredMm3=1, area=1000 * width, units=[dict(mm=[1000, width, 1])],
        ))
        templates.append(dict(stop="synthetic", net=200, eligible=True))

    lengths = (4200, 6800, 9600, 13000, 17500)
    vehicles = dict(templates=[
        dict(source="CONTRACT", mm=[length, 1000, 1000], payload_g=4_000_000,
             limit_mm3=3_200_000_000, cost_fen=length // 10)
        for length in lengths
    ])
    anchors = [dict(
        ref=f"private-{index}", stop=f"private-{index}" if index < 6 else None,
        mm=13000 if index % 2 == 0 else 13750, contract=True if index < 6 else None,
        grams=2_000_000, mm3=3_200_000_000, tickets=3, fee=84,
    ) for index in range(14)]
    ceilings = dict(results=[
        dict(clock=clock, length=length, scope="ALL", side=side, fee=length // 10,
             maxA=length // 10 + 12, maxDirect=length // 10 - 5)
        for clock, length, side in product(("EXT", "LOCAL"), lengths, ("FREE", "ONE", "TRIPLE120"))
    ])
    return profiles, dict(templates=templates), vehicles, anchors, [100, 1], ceilings


class TariffTest(unittest.TestCase):
    def test_output_contract(self):
        result = tariff.analyze(*synthetic())
        self.assertEqual([len(result[name]) for name in ("fleet", "history", "burden")], [5, 6, 30])
        self.assertNotIn("private-", json.dumps(result, allow_nan=False))
        row = result["fleet"][0]
        self.assertEqual(row["equalTariffQ"], [21, 5])
        self.assertEqual(row["equalTariffPureVolumeMm3"], [13_440_000_000, 1])
        self.assertEqual(row["theoreticalMixedQUpper"], [5, 1])
        self.assertEqual(row["singleLayerQUpper"], [206, 25])
        self.assertEqual(row["singleLayerPurchaseUpperFen"], 824)
        self.assertEqual(result["singleLayer"]["byPurchaseFen"]["bestAreaMm2"], 1_000_000)
        self.assertEqual(result["history"][0]["billingQRange"], [[2, 1], [3, 1]])
        self.assertEqual(result["history"][0]["purchaseFenRange"], [199, 301])
        self.assertEqual(result["history"][0]["feesFen"], dict(
            originalHistory=84, sameLengthScenario=1300, simulated17500=1750))
        self.assertIsNone(result["history"][-1]["feesFen"]["sameLengthScenario"])
        self.assertEqual(result["burden"][0]["breakEvenCut"], [5, 17])
        self.assertIsNone(result["burden"][0]["targetCut"])

    def test_footprint_bound_matches_relaxation_and_bounds_enumeration(self):
        terms = [(4, 12), (3, 8)]
        bound = tariff._area_relaxation(terms)
        self.assertEqual(tariff._area_upper(11, bound), 32)
        for capacity in range(1, 30):
            attainable = max(12 * a + 8 * b for a, b in product(range(8), range(10))
                             if 4 * a + 3 * b <= capacity)
            self.assertGreaterEqual(tariff._area_upper(capacity, bound), attainable)

    def test_density_tie_with_different_areas_uses_safe_loose_bound(self):
        bound = tariff._area_relaxation([(4, 8), (3, 6), (2, 1)])
        self.assertEqual(tariff._area_upper(6, bound), 12)
        self.assertEqual(tariff._area_summary(bound)["mode"], "densityOnly")

    def test_quantity_and_rounded_price_can_rank_templates_differently(self):
        quantities = [(1, Fraction(49, 100)), (2, Fraction(51, 100))]
        rounded_prices = [(1, 0), (2, 1)]
        self.assertEqual(tariff._area_relaxation(quantities)[0], 1)
        self.assertEqual(tariff._area_relaxation(rounded_prices)[0], 2)

    def test_rounding_interval_covers_counterexample_to_aggregate_rounding(self):
        # Both tickets bill 1/2 tonne at 1 fen per tonne and round up.
        quantity = max(tariff._components(500_000, 1))
        low, high, low_fen, high_fen = tariff._history_purchase(1_000_000, 2, 2, Fraction(1))
        self.assertLessEqual(low, 2 * quantity)
        self.assertGreaterEqual(high, 2 * quantity)
        self.assertEqual((low_fen, high_fen), (1, 2))
        self.assertEqual(2 * int(quantity + Fraction(1, 2)), high_fen)

    def test_minimum_cut_exact_endpoints(self):
        self.assertEqual(tariff._minimum_cut(2, 4, 2), [0, 1])
        self.assertEqual(tariff._minimum_cut(2, 4, 4), [1, 1])
        self.assertIsNone(tariff._minimum_cut(2, 4, 5))
        self.assertIsNone(tariff._minimum_cut(2, 2, 3))

    def test_rejects_nan_in_math_and_boolean_in_tariff(self):
        args = synthetic()
        args[-1]["results"][0]["maxDirect"] = float("nan")
        with self.assertRaises(ValueError):
            tariff.analyze(*args)
        args = synthetic()
        args[4][0] = True
        with self.assertRaises(ValueError):
            tariff.analyze(*args)

    def test_rejects_duplicate_prior_ceiling(self):
        args = synthetic()
        args[-1]["results"].append(dict(args[-1]["results"][0]))
        with self.assertRaisesRegex(ValueError, "duplicate prior ceiling"):
            tariff.analyze(*args)


if __name__ == "__main__":
    unittest.main()
