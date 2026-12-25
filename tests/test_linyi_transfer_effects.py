"""五组统计使用人工构造的逐票向量，不运行调度。"""

import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.linyi_transfer.effects import METHODS, analyze


def _stats(waits, trips=2):
    unsent = [i for i, w in enumerate(waits, 1) if w is None]
    return dict(waits=waits, trips=trips, late=0, unknown=0, fallback=0, swaps=0,
                full=not unsent, unsent=unsent, used_boxes=len(waits)-len(unsent), left_boxes=len(unsent))


def _case(gain=10, tickets=5):
    return {"G1": _stats([100] * tickets, 5), "G2": _stats([99] * tickets, 4),
            "E1": _stats([100-gain] * tickets, 4), "E2": _stats([80] * tickets, 2),
            "R": _stats([95] * tickets, 4)}


def _panel(n=2):
    return {f"{i}{s}": _case() for i in range(1, n+1) for s in "AB"}


class TestEffects(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def rows(self, name):
        with (self.folder / f"effects_{name}.csv").open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    def test_file_weighting_delete_both_clocks_and_unequal_ticket_counts(self):
        groups = {"1A": _case(8), "1B": _case(4), "2A": _case(0, 6), "2B": _case(0, 6)}
        groups["2B"]["G1"] = _stats([100] * 5 + [None])
        result = analyze(groups, self.folder)
        self.assertEqual(json.loads((self.folder / "summary.json").read_text(encoding="utf8")), result)
        panel = result["all"]
        self.assertEqual(set(panel["service_by_method"]), set(METHODS))
        self.assertEqual(len(panel["pairs"]), 10)
        self.assertEqual(len(self.rows("combinations")), 20)
        self.assertEqual(len(self.rows("service")), 40)
        self.assertTrue(panel["gates"]["G1_E1"]["passed"])
        self.assertFalse(panel["gates"]["G1_E1"]["coverage_passed"])
        pair = panel["pairs"]["G1_E1"]
        self.assertEqual(pair["both"]["combinations"], ["1A", "1B"])
        self.assertEqual(pair["all"]["metrics"]["ticket_wait_s"]["total"], 60)
        self.assertEqual(pair["all"]["metrics"]["mean_wait_s"]["combination_mean"], 4)
        self.assertEqual(pair["all"]["metrics"]["mean_wait_s"]["file_mean"], 3)
        self.assertEqual(pair["all"]["ticket_weighted_mean_wait_saved_s"], 60/16)
        self.assertEqual(pair["all"]["leave_out_failures"], ["1"])
        self.assertEqual(pair["all"]["leave_out"]["1"]["remaining_tickets"], 6)
        self.assertEqual(pair["B"]["leave_out"]["1"]["mean_wait_saved_s"], None)
        self.assertEqual(pair["all"]["extra_ticket_hours_per_trip_saved"], -60/10800)
        self.assertNotIn("extra_ticket_hours_per_trip_saved", panel["pairs"]["R_E1"]["all"])

    def test_no_offset_in_partial_or_full_service(self):
        groups = _panel()
        groups["1B"]["G1"] = _stats([100, None, 0, 0, 0])
        groups["1B"]["E1"] = _stats([None, 100, 0, 0, 0])
        groups["2A"]["G1"] = _stats([None] * 5, 0)
        groups["2B"]["E1"] = _stats([None] * 5, 0)
        result = analyze(groups, self.folder)["all"]
        service = result["service"]["G1_E1"]
        self.assertEqual(service["combinations"], 4)
        self.assertEqual(service["tickets"], 20)
        self.assertEqual(service["common_complete"], 1)
        self.assertEqual(service["lost_tickets"], 6)
        self.assertEqual(service["restored_tickets"], 6)
        self.assertEqual(service["lost_complete"], ["2B"])
        self.assertEqual(service["restored_complete"], ["2A"])
        self.assertFalse(service["passed"])
        self.assertEqual(result["service_by_method"]["E1"]["left_boxes"], 6)
        self.assertEqual(result["pairs"]["G1_E1"]["all"]["combinations"], ["1A"])
        row = next(r for r in self.rows("service") if (r["control"], r["candidate"], r["combination"])
                   == ("G1", "E1", "1B"))
        self.assertEqual((row["lost"], row["restored"]), ("1", "2"))

    def test_interaction_same_sample_four_and_five_clean_filters(self):
        groups = _panel()
        groups["2A"]["E1"]["trips"] = groups["2A"]["G2"]["trips"] = 5
        groups["2B"]["G2"] = _stats([0, 0, None, 0, 0])
        groups["1B"]["R"] = _stats([0, 0, None, 0, 0])
        groups["1A"]["R"]["unknown"] = 1
        groups["2A"]["E2"]["fallback"] = 1
        result = analyze(groups, self.folder)
        overall = result["all"]["interactions"]["four"]["all"]
        # 交互逐批为 1、1、3。两组换货在同一交集分别省 2、7 趟。
        self.assertEqual(overall["metrics"]["trips"]["total"], 5)
        self.assertEqual(overall["swap_savings"]["G1_G2"]["trips"]["total"], 2)
        self.assertEqual(overall["swap_savings"]["E1_E2"]["trips"]["total"], 7)
        self.assertEqual(overall["metrics"]["trips"]["file_mean"], 2)
        self.assertEqual(overall["metrics"]["trips"]["leave_out_file_mean_range"], [1, 3])
        self.assertEqual(overall["metrics"]["mean_wait_s"]["file_mean"], 9)
        self.assertEqual([int(r["interaction_trips"]) for r in self.rows("interactions")
                          if r["group"] == "four"], [1, 1, 3])
        self.assertTrue(result["all"]["gates"]["four"]["passed"])
        self.assertEqual(result["all"]["interactions"]["five"]["all"]["combinations"], ["1A", "2A"])
        clean = result["clean"]
        self.assertEqual(clean["interactions"]["four"]["all"]["combinations"], ["1A", "1B"])
        self.assertEqual(clean["interactions"]["five"]["all"]["combinations"], [])
        self.assertEqual(clean["service"]["G1_E1"]["combinations"], 4)
        self.assertEqual(clean["service"]["R_E1"]["combinations"], 3)
        self.assertEqual(result["sensitivity"]["four"]["lost_from_complete_intersections"], ["2A"])
        self.assertFalse(clean["gates"]["four"]["passed"])

    def test_interaction_needs_strict_advantage_and_service_even_outside_intersection(self):
        groups = _panel()
        for scores in groups.values():
            for arm in ("E1", "G2", "E2"):
                scores[arm]["trips"] = 4
            scores["G1"]["trips"] = 3
        groups["2A"]["E2"] = _stats([100, None, 0, 0, 0])
        gate = analyze(groups, self.folder)["all"]["gates"]["four"]
        self.assertTrue(gate["checks"]["positive_file_mean_all"])
        self.assertFalse(gate["checks"]["E2_fewer_trips_than_G2"])
        self.assertFalse(gate["checks"]["service_vs_E1"])
        self.assertFalse(gate["passed"])

    def test_coverage_alone_is_not_transfer(self):
        groups = _panel(10)
        for k, scores in groups.items():
            if k[:-1] != "1":
                scores["E1"]["waits"] = [100] * 5
        gates = analyze(groups, self.folder)["all"]["gates"]
        self.assertTrue(gates["G1_E1"]["passed"])
        self.assertTrue(gates["G1_E1"]["coverage_passed"])
        self.assertFalse(gates["G1_E1"]["leave_out_passed"])
        self.assertFalse(gates["G1_E1"]["transfer_conditions_met"])
        self.assertTrue(gates["G1_E2"]["transfer_conditions_met"])
        self.assertTrue(gates["four"]["transfer_conditions_met"])
        self.assertFalse(gates["R_E1"]["passed"])

    def test_clock_trip_increase_cannot_be_offset_by_the_other_clock(self):
        groups = _panel(1)
        groups["1B"]["G1"]["trips"] = 3
        panel = analyze(groups, self.folder)["all"]
        pair = panel["pairs"]["G1_E1"]
        self.assertEqual(pair["all"]["trips_by_method"], {"G1": 8, "E1": 8})
        self.assertTrue(pair["all"]["passed"])
        self.assertFalse(pair["B"]["checks"]["no_extra_trips"])
        self.assertFalse(panel["gates"]["G1_E1"]["passed"])

    def test_joint_gate_rejects_one_source_driving_all_interaction(self):
        groups = _panel(3)
        for k, scores in groups.items():
            if k[:-1] != "1":
                scores["E2"]["trips"] = 3
        panel = analyze(groups, self.folder)["all"]
        gate = panel["gates"]["four"]
        self.assertTrue(gate["checks"]["positive_file_mean_both"])
        self.assertFalse(gate["checks"]["every_leave_one_file_mean_positive"])
        self.assertEqual(panel["interactions"]["four"]["all"]["leave_out_failures"], ["1"])
        self.assertFalse(gate["passed"])

    def test_four_hours_exact_seconds_longest_increases_and_privacy(self):
        groups = _panel(1)
        groups["1A"]["G1"] = _stats([20001, 10001, 30001, 40001, 15000])
        groups["1A"]["E1"] = _stats([5601, 24401, 30001, 40002, 625])
        groups["1B"] = {arm: _stats([123451], 1) for arm in METHODS}
        groups["1B"]["G1"].update(waits=[123456], private_registration="private marker")
        panel = analyze(groups, self.folder)["all"]
        a = panel["pairs"]["G1_E1"]["A"]
        self.assertEqual(a["ticket_changes"], dict(earlier=2, later=2, same=1,
                                                  later_at_least_4h=1, max_postponement_s=14400))
        self.assertEqual(a["metrics"]["mean_wait_s"]["file_mean"], 14374/5)
        self.assertEqual(a["longest_wait_increased"], ["1A"])
        self.assertFalse(panel["gates"]["G1_E1"]["passed"])
        self.assertEqual([int(r["wait_saved_s"]) for r in self.rows("tickets")
                          if (r["control"], r["candidate"]) == ("G1", "E1")],
                         [14400, -14400, 0, -1, 14375, 5])
        for path in self.folder.iterdir():
            text = path.read_text(encoding="utf-8-sig")
            for marker in ("123451", "123456", "private marker"):
                self.assertNotIn(marker, text)

    def test_empty_panel_keeps_headers_and_does_not_pass(self):
        result = analyze({}, self.folder)
        self.assertEqual(self.rows("interactions"), [])
        for mode in ("all", "clean"):
            self.assertFalse(any(g["passed"] for g in result[mode]["gates"].values()))
            self.assertIsNone(result[mode]["pairs"]["G1_E1"]["all"]["metrics"]["trips"]["total"])

    def test_rejects_invalid_ledger_before_writing(self):
        for change in (dict(late=1), dict(unsent=[1]), dict(full=False), dict(waits=[0]),
                       dict(waits=[1, 2, 3, 4, True]), dict(unknown=-1), dict(fallback=False)):
            with self.subTest(change=change):
                groups = _panel(1)
                groups["1B"]["G2"].update(change)
                with self.assertRaises(ValueError):
                    analyze(groups, self.folder)
        for groups in ({"1A": _case()}, {"-1A": _case(), "-1B": _case()},
                       {"1A": _case(), "1B": {}}, _panel(1) | {"01A": _case(), "01B": _case()}):
            with self.assertRaises(ValueError):
                analyze(groups, self.folder)
        self.assertFalse(list(self.folder.iterdir()))
