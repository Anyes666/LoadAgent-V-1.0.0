"""Hand-computed receipts, independent of the placement and risk producers."""
import json
import unittest
from math import prod
from pathlib import Path

from experiments.linyi_loading_rules import witness


DESIGN = json.loads(Path(witness.__file__).with_name("design.json").read_text(encoding="utf8"))
MODES = {item["code"]: item for item in DESIGN["scenarios"]}
TRUCK = dict(source="CONTRACT", mm=[4200, 2100, 2200], door_mm=[2000, 2100],
             payload_g=2_000_000, limit_mm3=19_404_000_000)


def line(ticket=17, *, units=1, kind="LOOSE", weight=9000, article=(360, 360, 460),
         grid=(1, 1, 1), n=1, tare=1000, prohibited=False):
    size = [x * k + 40 for x, k in zip(article, grid)]
    recipe = dict(orientation="XYZ", crossOrderStack=False, crossUnitStack=False,
                  topProhibited=prohibited, grid=[*grid[:2], 1 if prohibited else 3],
                  mm=list(article), baseMm=40, tareG=tare)
    each, extra = divmod(weight, n * units)
    items = []
    for i in range(units):
        net = n * each + min(n, max(0, extra - i * n))
        items.append(dict(carrier=kind, first=i * n + 1, last=(i + 1) * n, pieces=n,
                          netG=net, grossG=net + tare, tareG=tare, mm=size.copy(),
                          declaredMm3=prod(article) * n, articleMm=list(article),
                          grid=list(grid), liftMm=85, times={"LOAD": 88, "POSITION": 12}))
    p = dict(kind=kind, recipe=recipe, units=items, actualRestraint=None,
             weightG=weight, pieces=units * n, declaredMm3=prod(article) * n * units,
             packed=[prod(size) * units, weight + tare * units, 1])
    gate = {"LOOSE": "L1" if n * units == 1 else "LM",
            "BUNDLE": "B1" if n * units == 1 else "BM", "SKID": "K"}[kind]
    r = dict(kind=kind, cohort="STRICT", gate=gate, units=units, pieces=n * units,
             weightG=weight, declaredMm3=p["declaredMm3"], tareG=tare * units,
             topProhibited=prohibited)
    return ticket, p, r


def report(mass=10_000, **changes):
    ordinary = [mass * 4200, mass * 2100]
    result = dict(code="OK", depth=400, area=160_000, rows=1, units=1, columns=1, stacked=0,
                  turned=0, mass=mass, cube=80_000_000, seconds=100,
                  cg=[mass, *ordinary, *ordinary], pressure=[1, 0, 1, 1, 0, 59, 40, 20],
                  restraint="UNKNOWN", operational=False)
    result.update(changes)
    return result


def position():
    return [17, 0, 1900, 850, 0, 400, 400, 500, 10_000, 0]


class LayoutWitnessTests(unittest.TestCase):
    def test_cell_offsets_after_quarter_turn(self):
        # Grid order gives 1001, 1000, 1000 g and an empty fourth slot.
        data = line(n=3, grid=(2, 2, 1), article=(180, 120, 60), weight=3001, tare=999)
        q = report(4000, depth=280, area=112_000, cube=11_200_000, turned=1,
                   cg=[4000, 16_800_000, 8_400_000, 16_920_120, 8_219_820],
                   pressure=[1, 0, 0, 0, 0, 24, 16, 8])
        pos = [[17, 0, 1960, 850, 0, 280, 400, 100, 4000, 0]]
        self.assertEqual(witness.audit([data], MODES["R"], TRUCK, q, pos), 3)
        q["cg"][3] -= 120
        with self.assertRaisesRegex(ValueError, "mass moments"):
            witness.audit([data], MODES["R"], TRUCK, q, pos)

    def test_one_gram_at_lower_z_changes_critical_to_positive(self):
        data = line(n=2, grid=(1, 1, 2), article=(360, 360, 230), weight=18_001)
        q = report(19_001, pressure=[1, 0, 0, 0, 0, 112, 75, 38])
        pos = position()
        pos[8] = 19_001
        self.assertEqual(witness.audit([data], MODES["P"], TRUCK, q, [pos]), 2)
        q["pressure"][2:4] = [1, 1]
        with self.assertRaisesRegex(ValueError, "interface demand"):
            witness.audit([data], MODES["P"], TRUCK, q, [pos])

    def test_piece_band_can_fail_with_centred_uniform_load(self):
        data = line(grid=(2, 1, 1), article=(500, 400, 460))
        pos = [[17, 0, 1880, 530, 0, 440, 1040, 500, 10_000, 0]]
        with self.assertRaisesRegex(ValueError, "centre of mass"):
            witness.audit([data], MODES["R"], TRUCK, report(), pos)

    def test_original_and_bare_single_cartons(self):
        q = report(9000, depth=360, area=129_600, cube=59_616_000,
                   pressure=[1, 1, 0, 1, 0, 53, 36, 18])
        pos = [[17, 0, 1920, 870, 0, 360, 360, 460, 9000, 0]]
        for kind, code in (("LOOSE", "C36"), ("LOOSE", "C65"), ("BUNDLE", "C65")):
            self.assertEqual(witness.audit([line(kind=kind)], MODES[code], TRUCK, q, pos), 1)
        bundle = [line(kind="BUNDLE")]
        self.assertEqual(witness.audit(bundle, MODES["C36"], TRUCK, report(), [position()]), 1)
        with self.assertRaises(ValueError):
            witness.audit(bundle, MODES["C36"], TRUCK, q, pos)

    def test_parallel_and_single_file_sweeps_and_order(self):
        lines = [line(), line(4)]
        q = report(20_000, units=2, columns=2, seconds=200, area=320_000,
                   cube=160_000_000, pressure=[2, 0, 2, 2, 0, 59, 40, 20])
        pos = [position(), position()]
        pos[0][3], pos[1][3], pos[1][0] = 625, 1075, 4
        self.assertEqual(witness.audit(lines, MODES["P"], TRUCK, q, pos), 2)
        pos[1][3] -= 1
        with self.assertRaisesRegex(ValueError, "swept path"):
            witness.audit(lines, MODES["P"], TRUCK, q, pos)
        pos[0][3] = pos[1][3] = 850
        pos[0][2], pos[1][2], pos[1][9] = 2125, 1675, 1
        q.update(depth=850, rows=2)
        self.assertEqual(witness.audit(lines, MODES["S"], TRUCK, q, pos), 2)
        with self.assertRaisesRegex(ValueError, "premature row"):
            witness.audit(lines, MODES["P"], TRUCK, q, pos)
        pos[1][2] += 1
        with self.assertRaisesRegex(ValueError, "swept path"):
            witness.audit(lines, MODES["S"], TRUCK, q, pos)
        with self.assertRaisesRegex(ValueError, "unit log"):
            witness.audit(lines[::-1], MODES["S"], TRUCK, q, pos)

    def test_three_contacts_and_total_above_bottom(self):
        data = line(units=3, article=(360, 360, 360), weight=177_000)
        pos = [[17, i, 1900, 850, i * 400, 400, 400, 400, 60_000, 0] for i in range(3)]
        q = report(180_000, units=3, stacked=2, cube=192_000_000,
                   pressure=[3, 2, 0, 1, 1, 1060, 707, 354], seconds=300)
        truck = dict(TRUCK, door_mm=[2000, 1285])
        self.assertEqual(witness.audit([data], MODES["T120"], truck, q, pos), 3)
        self.assertEqual(witness.audit([data], MODES["RT"], truck, dict(q, turned=3), pos), 3)
        for mode in ("D60", "D120"):
            with self.assertRaisesRegex(ValueError, "stack contact"):
                witness.audit([data], MODES[mode], truck, q, pos)
        truck["door_mm"][1] -= 1
        with self.assertRaisesRegex(ValueError, "stack contact"):
            witness.audit([data], MODES["T120"], truck, q, pos)
        # First two pieces each gain 1 g, making the upper pair 120001 g.
        over = line(units=3, article=(360, 360, 360), weight=177_002)
        pos[0][8] = pos[1][8] = 60_001
        with self.assertRaisesRegex(ValueError, "stack contact"):
            witness.audit([over], MODES["T120"], TRUCK, q, pos)

    def test_contact_is_same_ticket_same_footprint_and_flush(self):
        data = line(units=2, weight=18_000)
        pos = [position(), position()]
        pos[1][1], pos[1][4] = 1, 500
        q = report(20_000, units=2, stacked=1, cube=160_000_000, seconds=200,
                   pressure=[2, 1, 1, 1, 1, 118, 79, 40])
        self.assertEqual(witness.audit([data], MODES["D60"], TRUCK, q, pos), 2)
        for i in (2, 3, 4, 9):
            pos[1][i] += 1
            with self.assertRaisesRegex(ValueError, "stack contact"):
                witness.audit([data], MODES["D60"], TRUCK, q, pos)
            pos[1][i] -= 1
        for bad in (line(units=2, weight=18_000, prohibited=True),
                    line(units=2, weight=18_000, kind="SKID")):
            with self.assertRaisesRegex(ValueError, "stack contact"):
                witness.audit([bad], MODES["D60"], TRUCK, q, pos)
        pos[1][:2] = [18, 0]
        with self.assertRaisesRegex(ValueError, "stack contact"):
            witness.audit([line(), line(18)], MODES["D60"], TRUCK, q, pos)

    def test_preload_has_no_invented_piece_count_or_demand(self):
        base = dict(key="test", xyz=[2200, 350, 0], mm=[1600, 1400, 1000], grams=90_000)
        q = report(100_000, cube=2_320_000_000,
                   cg=[100_000, 579_000_000, 210_000_000, 579_000_000, 210_000_000])
        pos = position()
        pos[2] = 1750
        self.assertEqual(witness.audit([line()], MODES["S"], TRUCK, q, [pos], base), 1)
        for bad in (dict(base, xyz=[2200, 350, 1]), dict(base, xyz=[2199, 350, 0]),
                    dict(base, xyz=[2400, 600, 0]), dict(base, grams=2_000_000)):
            with self.assertRaises(ValueError):
                witness.audit([line()], MODES["S"], TRUCK, q, [pos], bad)

    def test_boundaries_and_tampered_receipt(self):
        truck = dict(TRUCK, door_mm=[500, 585], payload_g=10_000, limit_mm3=80_000_000)
        self.assertEqual(witness.audit([line()], MODES["S"], truck, report(), [position()]), 1)
        for change in (dict(door_mm=[500, 584]), dict(door_mm=[498, 585]),
                       dict(payload_g=9999), dict(limit_mm3=79_999_999)):
            with self.assertRaises(ValueError):
                witness.audit([line()], MODES["S"], dict(truck, **change), report(), [position()])
        for key, value in report().items():
            with self.subTest(field=key), self.assertRaises(ValueError):
                bad = report()
                bad[key] = value + 1 if type(value) is int else None
                witness.audit([line()], MODES["S"], TRUCK, bad, [position()])
        for i in range(10):
            pos = position()
            pos[i] += 1
            with self.subTest(index=i), self.assertRaises(ValueError):
                witness.audit([line()], MODES["S"], TRUCK, report(), [pos])
        for pos in ([], [position(), position()], [position()[:-1]]):
            with self.assertRaises(ValueError):
                witness.audit([line()], MODES["S"], TRUCK, report(), pos)
        over = line(article=(360, 360, 1161))
        pos = position()
        pos[7] = 1201
        with self.assertRaisesRegex(ValueError, "column ratio"):
            witness.audit([over], MODES["S"], TRUCK, report(), [pos])

    def test_invalid_lineage_and_type_changes(self):
        for key, bad in (("first", 0), ("last", 2), ("netG", 8999), ("grossG", 9999),
                         ("carrier", "FRAME"), ("liftMm", 84), ("liftMm", 85.0), ("grid", [1, 1, 2])):
            data = line()
            data[1]["units"][0][key] = bad
            with self.subTest(field=key), self.assertRaises(ValueError):
                witness.audit([data], MODES["P"], TRUCK, report(), [position()])
        with self.assertRaises(ValueError):
            witness.audit([line(), line()], MODES["P"], TRUCK, report(), [position()] * 2)
        with self.assertRaises(ValueError):
            witness.audit([line()], MODES["P"], TRUCK, report(columns=True), [position()])
        with self.assertRaises(ValueError):
            witness.audit([line()], dict(MODES["P"], turn=True), TRUCK, report(), [position()])
        with self.assertRaises(ValueError):
            witness.audit([line()], dict(MODES["S"], layers=True), TRUCK, report(), [position()])


if __name__ == "__main__":
    unittest.main()
