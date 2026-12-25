import json
import tempfile
import unittest
from pathlib import Path

from workbench.joint_research.historical import _adapt, make_historical_world


def old_row():
    unit = dict(id="private-hu", l=1.2, w=0.8, h=1.04, kg=80, pieces=3,
                dimension_source="构造示例", category="general", shape="box", fragile=False,
                can_stack=True, max_top_load_kg=150, packaging_kind="wrapped-pallet", unload_seq=3)
    return dict(id="private-ticket", route="兰州", pieces=3, kg=80, open=10, ready=61, revenue=123, hus=[unit])


class HistoricalInputTests(unittest.TestCase):
    def test_pseudonyms_time_units_destination_and_obligations(self):
        world = _adapt([old_row()], "synthetic-fixture")
        self.assertNotIn("private-", json.dumps(world))
        order, hu = world["orders"][0], world["hus"][0]
        self.assertEqual((hu["l"], hu["w"], hu["h"]), (1200, 800, 1040))
        self.assertEqual((hu["ready"], hu["arrival"], hu["known"]), (2, 2, 2))
        self.assertEqual((order["total_hus"], hu["internal_pieces"]), (1, 3))
        self.assertEqual(hu["node"], world["lines"][0]["nodes"][2])
        self.assertEqual(order["split"], "never")
        self.assertIsNone(order["revenue_cents"])
        self.assertEqual(hu["observed"]["l"], hu["l"])
        self.assertEqual(hu["physical_source"], "synthetic")
        self.assertFalse(hu["dimensions_certified"])

    def test_unbalanced_source_and_wrong_schema_do_not_run(self):
        row = old_row()
        row["pieces"] = 5
        with self.assertRaises(ValueError):
            _adapt([row], "synthetic-fixture")
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "other.json"
            p.write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError):
                make_historical_world(p)


if __name__ == "__main__":
    unittest.main()
