"""用手构装具校验直立列面积下界。"""

import unittest

from experiments.linyi_viability.layer import floor_area


TRUCK = {"mm": [17500, 2450, 3100], "door_mm": [2400, 3000]}
FOOTPRINT = 600 * 400


def _unit(height=900, lift=100, mass=60_000, carrier="LOOSE", footprint=(600, 400)):
    return {"mm": [*footprint, height], "grossG": mass, "carrier": carrier, "liftMm": lift}


def _profile(*units, prohibited=False, max_top=0):
    return {"recipe": {"topProhibited": prohibited, "maxTopG": max_top}, "units": list(units)}


class LayerTests(unittest.TestCase):
    def test_layer_cap_and_integer_ceiling(self):
        profile = _profile(*[_unit() for _ in range(7)])
        for layers, columns in ((1, 7), (2, 4), (3, 3)):
            with self.subTest(layers=layers):
                self.assertEqual(floor_area(profile, TRUCK, layers, 200_000), columns * FOOTPRINT)

    def test_prohibition_and_assumption_independent_of_recipe_load(self):
        units = [_unit(), _unit()]
        self.assertEqual(floor_area(_profile(*units, prohibited=True), TRUCK, 3, 120_000), 2 * FOOTPRINT)
        self.assertEqual(floor_area(_profile(*units, max_top=200_000), TRUCK, 3, 0), 2 * FOOTPRINT)
        self.assertEqual(floor_area(_profile(*units, max_top=0), TRUCK, 3, 60_000), FOOTPRINT)

    def test_exact_combined_top_mass_and_heavy_bottom(self):
        profile = _profile(_unit(mass=180_000), _unit(), _unit())
        self.assertEqual(floor_area(profile, TRUCK, 3, 120_000), FOOTPRINT)
        self.assertEqual(floor_area(profile, TRUCK, 3, 119_999), 2 * FOOTPRINT)
        self.assertEqual(floor_area(profile, TRUCK, 3, 59_999), 3 * FOOTPRINT)

    def test_each_too_heavy_to_be_an_upper_unit_requires_a_bottom(self):
        profile = _profile(*[_unit(mass=180_000) for _ in range(3)], _unit(), _unit())
        self.assertEqual(floor_area(profile, TRUCK, 3, 120_000), 3 * FOOTPRINT)

    def test_door_and_body_height_boundaries_include_lift_once(self):
        profile = _profile(*[_unit(height=950, lift=150) for _ in range(3)])
        self.assertEqual(floor_area(profile, TRUCK, 3, 120_000), FOOTPRINT)
        for truck in ({**TRUCK, "door_mm": [2400, 2999]}, {**TRUCK, "mm": [17500, 2450, 2999]}):
            with self.subTest(truck=truck):
                self.assertEqual(floor_area(profile, truck, 3, 120_000), 2 * FOOTPRINT)

    def test_maximum_possible_lift_matters_with_mixed_lift_requirements(self):
        low = _unit(height=1400, lift=0)
        self.assertEqual(floor_area(_profile(low, _unit(height=1400, lift=200)), TRUCK, 2, 60_000), FOOTPRINT)
        self.assertEqual(floor_area(_profile(low, _unit(height=1400, lift=201)), TRUCK, 2, 60_000), 2 * FOOTPRINT)

    def test_total_height_can_force_additional_columns(self):
        profile = _profile(_unit(height=2800), _unit(height=2800), _unit(height=150), _unit(height=150))
        self.assertEqual(floor_area(profile, TRUCK, 3, 120_000), 3 * FOOTPRINT)

    def test_exact_grouping_and_non_stackable_carriers(self):
        profile = _profile(
            _unit(), _unit(), _unit(footprint=(400, 600)),
            _unit(carrier="BUNDLE"), _unit(carrier="BUNDLE"),
            _unit(carrier="SKID"), _unit(carrier="SKID"),
            _unit(carrier="FRAME"), _unit(carrier="FRAME"),
        )
        self.assertEqual(floor_area(profile, TRUCK, 3, 200_000), 7 * FOOTPRINT)
        self.assertEqual(floor_area(_profile(_unit()), TRUCK, 3, 200_000), FOOTPRINT)

    def test_empty_and_too_tall_singleton_return_optimistic_area(self):
        self.assertEqual(floor_area(_profile(), TRUCK, 3, 200_000), 0)
        profile = _profile(_unit(height=3000, lift=1), _unit(), _unit())
        self.assertEqual(floor_area(profile, TRUCK, 3, 200_000), 2 * FOOTPRINT)

    def test_independent_minima_stay_optimistic(self):
        truck = {"mm": [17500, 2450, 1000], "door_mm": [2400, 1000]}
        units = [_unit(height=200, lift=800)] * 2 + [_unit(height=600, lift=0)] * 2
        # 每对实际都超高，但独立取小值后的面积下界仍可为两列。
        self.assertEqual(floor_area(_profile(*units), truck, 2, 60_000), 2 * FOOTPRINT)

    def test_rejects_invalid_scenario_parameters(self):
        for layers, allowance in ((0, 0), (4, 0), (True, 0), (2, -1), (2, 0.5)):
            with self.subTest(layers=layers, allowance=allowance), self.assertRaises(ValueError):
                floor_area(_profile(_unit()), TRUCK, layers, allowance)
