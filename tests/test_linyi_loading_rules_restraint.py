import unittest

from experiments.linyi_loading_rules.restraint import screen


class RestraintScreenTests(unittest.TestCase):
    def test_directional_force_and_critical_edge(self):
        result = screen(1000, 1200, 1000, 1000, [1_200_000, 1_200_000, 1_000_000])
        directions = result["directions"]
        self.assertEqual(directions["front"]["inertia_without_friction_n"], 8)
        self.assertEqual(directions["front"]["sliding_residual_n"], {"0.2": 6, "0.4": 4, "0.6": 2})
        for direction in ("rear", "y_positive", "y_negative"):
            with self.subTest(direction=direction):
                self.assertEqual(directions[direction]["inertia_without_friction_n"], 5)
                self.assertEqual(directions[direction]["sliding_residual_n"], {"0.2": 3, "0.4": 1, "0.6": 0})
                self.assertEqual(directions[direction]["tipping"]["status"], "positive_margin")

        self.assertEqual(result["worst_tipping"], {
            "status": "critical",
            "directions": ["front"],
            "signed_margin_scaled": 0,
        })
        self.assertTrue(all(value == "unknown" for value in result["unknowns"].values()))

    def test_rotation_in_vehicle_axes_changes_tipping(self):
        base = screen(1000, 400, 1000, 1000, [1_000_000, 600_000, 1_200_000])
        turned = screen(400, 1000, 1000, 1000, [200_000, 1_000_000, 1_200_000])

        self.assertEqual(base["worst_tipping"]["directions"], ["y_positive"])
        self.assertEqual(base["directions"]["y_positive"]["tipping"]["status"], "exceeded")
        self.assertEqual(base["directions"]["y_negative"]["tipping"]["status"], "critical")
        self.assertEqual(base["directions"]["front"]["tipping"]["status"], "positive_margin")
        self.assertEqual(turned["worst_tipping"]["directions"], ["rear"])
        self.assertEqual(turned["directions"]["front"]["tipping"]["status"], "exceeded")
        self.assertEqual(turned["directions"]["y_positive"]["tipping"]["status"], "positive_margin")

    def test_large_force_rounds_up_with_integer_arithmetic(self):
        grams = 10**18
        exact = screen(1, 1, 1, grams, [grams, grams, grams])
        above = screen(1, 1, 1, grams + 1, [grams + 1] * 3)
        exact_front = exact["directions"]["front"]
        above_front = above["directions"]["front"]
        self.assertEqual(exact_front["inertia_without_friction_n"], 7_848_000_000_000_000)
        self.assertEqual(above_front["inertia_without_friction_n"], 7_848_000_000_000_001)
        self.assertEqual(above_front["sliding_residual_n"]["0.2"], 5_886_000_000_000_001)

    def test_invalid_input_and_inclusive_centroid_bounds(self):
        invalid_inputs = (
            (True, 1, 1, 1, [0, 0, 0]),
            (1, -1, 1, 1, [0, 0, 0]),
            (1, 1, 1.0, 1, [0, 0, 0]),
            (1, 1, 1, 0, [0, 0, 0]),
            (1, 1, 1, 1, [True, 0, 0]),
            (1, 1, 1, 1, [0, 0, -1]),
            (1, 1, 1, 1, [0, 3, 0]),
            (1, 1, 1, 1, [0, 0]),
            (1, 1, 1, 1, (0, 0, 0)),
        )
        for inputs in invalid_inputs:
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                screen(*inputs)

        edge = screen(1, 1, 1, 1, [2, 0, 0])
        self.assertEqual(edge["worst_tipping"]["status"], "critical")
        self.assertEqual(edge["worst_tipping"]["directions"], ["front", "y_negative"])


if __name__ == "__main__":
    unittest.main()
