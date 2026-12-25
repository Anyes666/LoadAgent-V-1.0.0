import json
import tempfile
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path

from workbench.joint_research.scenarios import LANES, PHYSICAL, QUOTES, cargo_templates, load_world, make_world, validate_world
from workbench.joint_research.scenarios_sources import field_coverage, observed_provenance


class ScenarioContractTests(unittest.TestCase):
    def test_four_and_structure_preserve_external_load_and_occupy_every_dock(self):
        four = make_world(101)
        expanded = make_world(101, scale="structure")
        for world, docks, per_line in ((four, 4, 12), (expanded, 24, 2)):
            self.assertEqual(validate_world(world)["docks"], docks)
            counts = Counter(o["line"] for o in world["orders"])
            self.assertEqual(set(counts.values()), {per_line})
            for line in world["lines"]:
                self.assertEqual(set(line["nodes"]), {o["node"] for o in world["orders"] if o["line"] == line["id"]})
        def external_stream(world):
            return [(h["id"], *(h[k] for k in PHYSICAL), h["arrival"], h["ready"], h["known"]) for h in world["hus"]]
        self.assertEqual(external_stream(four), external_stream(expanded))
        self.assertEqual([o["due"] for o in four["orders"]], [o["due"] for o in expanded["orders"]])
        self.assertEqual(list(LANES), [ln["id"] for ln in four["lines"]])
        self.assertEqual(QUOTES, {ln["id"]: ln["prices"] for ln in four["lines"]})
        self.assertEqual(four, make_world(101))

    def test_target_workload_and_shared_capacity_pressure(self):
        target = make_world(104, family="peak", scale="target")
        tight = make_world(104, family="peak", scale="stress")
        for world in (target, tight):
            report = validate_world(world)
            self.assertEqual((report["docks"], report["orders"]), (24, 288))
            self.assertEqual(set(Counter(o["line"] for o in world["orders"]).values()), {12})
        self.assertEqual(target["hus"], tight["hus"])
        self.assertGreater(target["settings"]["forklifts"], tight["settings"]["forklifts"])
        self.assertLess(tight["settings"]["shift_close"], 1440)

    def test_information_and_split_variants_preserve_hidden_world(self):
        same = [make_world(103, quality=q) for q in ("accurate", "coarse", "biased")]
        for rows in zip(*(world["hus"] for world in same)):
            regime = ("observed", "observation_basis", "dimensions_certified")
            truth = {k: v for k, v in rows[0].items() if k not in regime}
            self.assertTrue(all(truth == {k: v for k, v in h.items() if k not in regime} for h in rows))
            self.assertTrue(all(rows[1]["observed"][k] >= truth[k] for k in ("l", "w", "h")))
        self.assertTrue(any(h["observed"]["l"] != h["l"] for h in same[2]["hus"]))
        forbidden = make_world(103, split_mode="never")
        self.assertEqual(forbidden["hus"], same[0]["hus"])
        default = same[0]
        heavy = [h for h in default["hus"] if h["order_id"] == "O-01-00-05"]
        largest = max(v["kg"] for v in default["vehicles"])
        self.assertGreater(sum(h["kg"] for h in heavy), largest)
        self.assertTrue(all(h["kg"] < largest for h in heavy))
        self.assertEqual({o["split"] for o in forbidden["orders"]}, {"never"})

    def test_template_ownership_and_import_unknowns(self):
        nominal = cargo_templates()
        nominal["templates"][0]["l"] = 1
        self.assertNotEqual(cargo_templates()["templates"][0]["l"], 1)
        sample = Path(__file__).resolve().parents[1] / "reference/joint_research/example_world.json"
        world = load_world(sample)
        self.assertEqual(validate_world(world)["orders"], 5)
        if not world["vehicles"][0].get("axles"):
            self.fail("车型缺少合成载荷分布合同")
        world["orders"][0]["split"] = None
        world["hus"][0].pop("special_class")
        world["hus"][0]["observed"]["l"] = None
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.json"
            path.write_text(json.dumps(world), encoding="utf-8")
            imported = load_world(path)
        self.assertEqual(imported["orders"][0]["split"], "never")
        self.assertEqual(imported["hus"][0]["special_class"], "unknown")
        self.assertIsNone(imported["hus"][0]["observed"]["l"])
        self.assertTrue(validate_world(imported)["unknown_or_review"])

    def test_observation_provenance_and_publication_delay(self):
        sample = Path(__file__).resolve().parents[1] / "reference/joint_research/example_world.json"
        world = load_world(sample)
        self.assertEqual(field_coverage(world)["l"], {"by_source": {"synthetic": 13}, "verified": 0})
        hu = world["hus"][0]
        hu["field_meta"] = {"observed.l": {"source": "reported", "source_ref": "synthetic-interface-fixture",
                                          "version": "fixture-1", "known_at": hu["known"] + 23}}
        t = hu["known"]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "example.json"
            path.write_text(json.dumps(world), encoding="utf-8")
            h = load_world(path)["hus"][0]
        self.assertEqual(h["known"], t + 23)
        self.assertFalse(observed_provenance(h, "l")["verified"])

    def test_reject_duplicate_hu_missing_observation_or_broken_quantity(self):
        world = make_world()
        for fault in ("duplicate", "omitted", "count", "door", "fraction"):
            with self.subTest(fault=fault):
                changed = deepcopy(world)
                if fault == "duplicate":
                    changed["hus"].append(changed["hus"][0])
                elif fault == "omitted":
                    del changed["hus"][0]["observed"]["w"]
                elif fault == "count":
                    changed["orders"][0]["total_hus"] += 1
                elif fault == "door":
                    changed["vehicles"][0]["door_w"] = 9000
                elif fault == "fraction":
                    changed["hus"][0]["qty"] = 0.5
                with self.assertRaises(ValueError):
                    validate_world(changed)


if __name__ == "__main__":
    unittest.main()
