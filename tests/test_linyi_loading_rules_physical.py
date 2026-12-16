import unittest
from math import prod

from experiments.linyi_loading_rules.physical import (
    box_attrs,
    evaluate,
    positions,
    prepare,
    unit,
    walk_in,
)


def mode(**overrides):
    return dict(dict(box="OLD", parallel=False, turn=False, layers=1, topG=0), **overrides)


def truck(**overrides):
    return dict(dict(mm=[4000, 1400, 1500], door_mm=[1200, 1400],
                     payload_g=500_000, limit_mm3=8_000_000_000), **overrides)


def profile(order, sizes, *, kind="LOOSE", gate="LM", tare=0, net=10_000, lift=20,
            top_prohibited=False):
    items = []
    for i, size in enumerate(sizes, start=1):
        article = [dimension - 20 for dimension in size]
        items.append(dict(mm=list(size), articleMm=article, grid=[1, 1, 1], pieces=1,
                          first=i, netG=net, tareG=tare, grossG=net + tare, liftMm=lift,
                          times={"carry": 7, "inspect": 11}))
    shipment = dict(kind=kind, pieces=len(items), weightG=net * len(items), units=items,
                    declaredMm3=sum(prod(item["articleMm"]) for item in items),
                    packed=(sum(prod(size) for size in sizes), (net + tare) * len(items)),
                    recipe=dict(baseMm=20, topProhibited=top_prohibited, orientation="XYZ",
                                crossUnitStack=False, crossOrderStack=False),
                    actualRestraint=None)
    return order, shipment, dict(gate=gate, cohort="STRICT")


def run_layout(lines, selected, vehicle):
    return evaluate(prepare(lines, selected), selected, vehicle)


class FixedLayoutTests(unittest.TestCase):
    def test_single_file_and_parallel_preserve_ticket_and_unit_order(self):
        lines = [profile(9, [(600, 500, 200), (500, 500, 200)]),
                 profile(2, [(700, 500, 200)], gate="L1"),
                 profile(8, [(400, 500, 200)], gate="L1")]
        single, single_columns = run_layout(lines, mode(), truck())
        parallel, parallel_columns = run_layout(lines, mode(parallel=True), truck())

        self.assertEqual((single["code"], single["rows"], single["depth"]), ("OK", 4, 2350))
        self.assertEqual((parallel["code"], parallel["rows"], parallel["depth"]), ("OK", 2, 1350))
        for columns in (single_columns, parallel_columns):
            self.assertEqual([p[:2] for p in positions(columns)], [[9, 0], [9, 1], [2, 0], [8, 0]])
        self.assertEqual([(c["x"], c["y"], c["row"]) for c in parallel_columns],
                         [(2075, 175, 0), (2075, 725, 0), (1325, 175, 1), (1325, 725, 1)])

    def test_later_shorter_unit_is_not_backfilled_into_first_row(self):
        lines = [profile(4, [(500, 400, 200), (501, 800, 200), (400, 400, 200)])]
        result, columns = run_layout(lines, mode(parallel=True), truck())
        self.assertEqual((result["code"], result["depth"]), ("OK", 1501))
        self.assertEqual([c["row"] for c in columns], [0, 1, 2])

    def test_door_width_equality_and_plus_one_millimeter(self):
        for second_width, rows in ((525, 1), (526, 2)):
            with self.subTest(second_width=second_width):
                lines = [profile(4, [(500, 525, 200), (500, second_width, 200)])]
                result, columns = run_layout(lines, mode(parallel=True), truck())
                self.assertEqual((result["code"], result["rows"]), ("OK", rows))
                if rows == 1:
                    self.assertEqual([c["y"] for c in columns], [150, 725])

        for width, expected in ((1100, "OK"), (1101, "DOOR")):
            with self.subTest(width=width):
                result, _ = run_layout([profile(4, [(500, width, 200)], gate="L1")], mode(), truck())
                self.assertEqual(result["code"], expected)

    def test_length_and_lifted_door_height_boundaries(self):
        for size, expected in (((3700, 500, 1380), "OK"), ((3701, 500, 1380), "SPAN"),
                               ((3700, 500, 1381), "DOOR")):
            with self.subTest(size=size):
                result, _ = run_layout([profile(1, [size], gate="L1")], mode(), truck())
                self.assertEqual(result["code"], expected)

    def test_single_column_height_to_short_side_boundary(self):
        for height, expected in ((1200, "OK"), (1201, "RATIO")):
            with self.subTest(height=height):
                lines = [profile(1, [(500, 400, height)], gate="L1")]
                result, _ = run_layout(lines, mode(), truck())
                self.assertEqual(result["code"], expected)

    def test_sweep_uses_independent_longitudinal_and_side_clearances(self):
        first = dict(x=1800, y=400, mm=[400, 200, 200], lift=20)
        for x, y, expected in ((1350, 400, "OK"), (1351, 400, "SWEEP"),
                               (1800, 650, "OK"), (1800, 649, "SWEEP")):
            with self.subTest(x=x, y=y):
                second = dict(x=x, y=y, mm=[400, 200, 200], lift=20)
                self.assertEqual(walk_in([first, second], truck(), None), expected)

    def test_rotation_moves_asymmetric_piece_centroid_and_keeps_height(self):
        _, shipment, _ = profile(1, [(800, 600, 300)])
        shipment.update(pieces=3, weightG=1001)
        item = shipment["units"][0]
        item.update(articleMm=[200, 100, 100], grid=[3, 2, 1], pieces=3,
                    netG=1001, tareG=99, grossG=1100)

        original = unit(shipment, item, False, False, 1, 0)
        turned = unit(shipment, item, False, True, 1, 0)
        self.assertEqual((original["mm"], original["cg"]), ([800, 600, 300], [879600, 559900, 129800]))
        self.assertEqual((turned["mm"], turned["cg"]), ([600, 800, 300], [760100, 879600, 129800]))
        self.assertEqual(turned["g"], original["g"])

    def test_piece_centroid_has_its_own_lateral_limit(self):
        line = profile(1, [(500, 600, 300)], gate="L1")
        item = line[1]["units"][0]
        # A single piece in the first of five partially occupied slots.
        for article_width, expected in ((100, "OK"), (101, "PIECE_Y")):
            with self.subTest(article_width=article_width):
                item.update(articleMm=[480, article_width, 280], grid=[1, 5, 1])
                line[1]["declaredMm3"] = prod(item["articleMm"])
                result, _ = run_layout([line], mode(), truck())
                self.assertEqual(result["code"], expected)
                self.assertEqual(result["cg"], [10_000, 40_000_000, 14_000_000,
                                                40_000_000, (1400 - 4 * article_width) * 10_000])


class LoadingConditionsTests(unittest.TestCase):
    def test_stack_checks_ticket_footprint_and_top_prohibition(self):
        size = (500, 400, 300)
        selected = mode(layers=2, topG=60_000)
        cases = (
            ("same ticket and footprint", [profile(1, [size, size])], 1),
            ("different ticket", [profile(1, [size], gate="L1"), profile(2, [size], gate="L1")], 0),
            ("different footprint", [profile(1, [size, (500, 401, 300)])], 0),
            ("top prohibited", [profile(1, [size, size], top_prohibited=True)], 0),
        )
        for label, lines, stacked in cases:
            with self.subTest(label=label):
                result, columns = run_layout(lines, selected, truck())
                self.assertEqual((result["code"], result["columns"], result["stacked"]),
                                 ("OK", 2 - stacked, stacked))
                self.assertEqual([p[4] for p in positions(columns)], [0, 300 * stacked])

    def test_stack_limits_weight_ratio_and_lift_at_exact_boundaries(self):
        selected = mode(layers=2, topG=60_000)
        cases = (
            ("mass at limit", (500, 400, 300), 60_000, 1400, 1),
            ("mass one gram over", (500, 400, 300), 60_001, 1400, 0),
            ("ratio at limit", (500, 400, 600), 10_000, 1400, 1),
            ("ratio exceeded", (500, 400, 601), 10_000, 1400, 0),
            ("door at limit", (500, 400, 400), 10_000, 820, 1),
            ("door one millimeter short", (500, 400, 400), 10_000, 819, 0),
        )
        for label, size, mass, height, stacked in cases:
            with self.subTest(label=label):
                result, _ = run_layout([profile(1, [size, size], net=mass)], selected,
                                       truck(door_mm=[1200, height]))
                self.assertEqual((result["code"], result["stacked"]), ("OK", stacked))

    def test_three_layers_check_total_supported_mass_and_screen_each_interface(self):
        selected = mode(layers=3, topG=120_000)
        for mass, stacked in ((60_000, 2), (60_001, 1)):
            with self.subTest(mass=mass):
                result, _ = run_layout([profile(2, [(500, 400, 200)] * 3, net=mass)], selected, truck())
                self.assertEqual((result["code"], result["stacked"], result["pressure"][0]), ("OK", stacked, 3))

    def test_payload_cube_and_reported_time(self):
        size = (500, 400, 200)
        lines = [profile(1, [size, size], net=10_000, tare=500)]
        cases = ((21_000, 80_000_000, "OK"), (20_999, 80_000_000, "MASS"),
                 (21_000, 79_999_999, "CUBE"))
        for payload, limit, expected in cases:
            for selected in (mode(), mode(parallel=True, turn=True, layers=2, topG=60_000)):
                with self.subTest(expected=expected, selected=selected):
                    result, _ = run_layout(lines, selected, truck(payload_g=payload, limit_mm3=limit))
                    self.assertEqual((result["code"], result["mass"], result["cube"], result["seconds"]),
                                     (expected, 21_000, 80_000_000, 36))
                    self.assertEqual(result["restraint"], "UNKNOWN")
                    self.assertFalse(result["operational"])

    def test_c36_and_c65_scope_material_mass_and_time(self):
        size = (500, 400, 200)
        loose = profile(2, [size], gate="L1", tare=500)
        bundle = profile(5, [size], kind="BUNDLE", gate="B1", tare=500)
        multi = profile(7, [size, size], kind="BUNDLE", gate="BM", tare=500)
        cases = (("OLD", [False, False, False, False], [300, 500, 1000]),
                 ("C36", [True, False, False, False], [0, 500, 1000]),
                 ("C65", [True, True, False, False], [0, 0, 1000]))
        for variant, flags, material in cases:
            with self.subTest(variant=variant):
                selected = mode(box=variant, parallel=True, layers=2, topG=60_000)
                units = prepare([loose, bundle, multi], selected)
                self.assertEqual([u["bare"] for u in units], flags)
                for line, bare, price in zip((loose, bundle, multi), flags, material):
                    _, shipment, record = line
                    volume, mass = (32_832_000, 10_000) if bare else shipment["packed"]
                    self.assertEqual(box_attrs(shipment, record, variant),
                                     (volume, mass, price, 360 if bare else 0))
                self.assertEqual([u["stack"] for u in units], [not flag for flag in flags])
                result, _ = evaluate(units, selected, truck())
                self.assertEqual((result["code"], result["seconds"]), ("OK", 72))


if __name__ == "__main__":
    unittest.main()
