from contextlib import redirect_stdout
from io import StringIO
import unittest

from experiments.linyi_public_case.__main__ import main, screen


class LinyiPublicCaseTests(unittest.TestCase):
    def test_gross_margin_can_meet_target_while_company_increment_is_negative(self):
        economics = screen()["economics"]
        self.assertEqual(economics["gross_margin_fen"], 350_000)
        self.assertEqual(economics["external_spend_fen"], 210_000)
        self.assertEqual(economics["own_spend_fen"], 240_000)
        self.assertEqual(economics["company_increment_fen"], -30_000)

    def test_purchase_floor_reduces_saving_when_tickets_remain(self):
        floor = screen()["floor"]
        self.assertEqual(floor, {
            "removed_list_fen": 6_000,
            "before_fen": 12_210,
            "after_fen": 12_150,
            "avoided_fen": 60,
            "empty_fen": 0,
        })

    def test_exactly_48_hours_is_on_time_and_penalty_stays_unknown(self):
        exact, late = screen()["timing"]
        self.assertEqual(exact["exit_s"], 48 * 60 * 60)
        self.assertEqual(exact["slack_s"], (0, 3_600))
        self.assertTrue(exact["on_time"])
        self.assertIsNone(exact["penalty_fen"])
        self.assertEqual(late["slack_s"], (-1, 3_599))
        self.assertFalse(late["on_time"])
        self.assertIsNone(late["penalty_fen"])

    def test_upper_ceiling_excludes_only_the_lighter_vehicle(self):
        below, above = screen()["ceilings"]
        self.assertEqual(below["gross_margin_ceiling_fen"], 115_000)
        self.assertTrue(below["excluded_by_ceiling"])
        self.assertEqual(above["gross_margin_ceiling_fen"], 430_000)
        self.assertFalse(above["excluded_by_ceiling"])

    def test_console_explains_the_unknowns(self):
        output = StringIO()
        with redirect_stdout(output):
            main()
        self.assertIn("公司增量 -300.00 元", output.getvalue())
        self.assertIn("毛利上界未排除，装载等条件待核", output.getvalue())
        self.assertIn("有票超时。罚款未知。", output.getvalue())


if __name__ == "__main__":
    unittest.main()
