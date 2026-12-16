"""Public-only reconciliation checks for the research branch."""
import json
import unittest
from unittest.mock import patch

from experiments.linyi_public_case import reconcile as audit


class PublicAccountsTests(unittest.TestCase):
    def test_totals_and_negative_control(self):
        data = audit.snapshot()
        r = audit.reconcile(data)
        self.assertEqual((r["lane"], r["gap"], r["balance"]), ("L11", 52_048, 13_024_925))
        self.assertEqual(r["before"], 88_192_925)
        self.assertEqual(r["after"], r["balance"])
        self.assertEqual(r["break_floor"], 315)
        self.assertEqual(audit.reconcile(data, 315)["after"], 4715)
        self.assertEqual(audit.reconcile(data, 316)["after"], -36619)

    def test_row_and_total_must_both_reconcile(self):
        for path, field, value in [
            (("lanes", 0), "id", "L02"),
            (("lanes", 0), "beforePayrollFen", 0),
            (("lanes", 2), "strictDailyFirst", -1),
            (("lanes", 10), "marginCapFen", 247953),
            (("accounts",), "salaryFen", 0),
            (("accounts",), "topupFen", 0),
            (("accounts",), "verifiedSupply", True),
            (("accounts",), "actualProfitFen", 0),
            (("accounts",), "fixedDayShort", 151),
            (("detached",), "release", True),
        ]:
            with self.subTest(field=field):
                data = audit.snapshot()
                row = data
                for key in path:
                    row = row[key]
                row[field] = value
                with self.assertRaises(ValueError):
                    audit.reconcile(data)

    def test_invalid_expense(self):
        for value in (-1, True, 0.01, "0"):
            with self.assertRaises(ValueError):
                audit.reconcile(audit.snapshot(), value)

    def test_tampered_input_stops_before_reconciliation(self):
        blob = json.dumps(audit.snapshot()).encode()
        with patch.object(audit, "SOURCE") as source:
            source.read_bytes.return_value = blob
            with self.assertRaisesRegex(ValueError, "快照校验失败"):
                audit.snapshot()


if __name__ == "__main__":
    unittest.main()
