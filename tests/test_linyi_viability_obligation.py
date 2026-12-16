"""H3 的合成登记，独立于企业原表、受控数据和回放。"""
from copy import deepcopy
import json
import unittest

from experiments.linyi_viability.obligation import account


def fixture():
    anchors = [dict(ref=f"H{i:02}", contract=i in (1, 2, 3, 4, 5, 9, 10),
                    stop=None if i == 10 else "secret-direction", mm=13000,
                    grams=1000, mm3=1_000_000_000, tickets=3, pieces=7,
                    net=1_200_000, gross=2_000_000, margin=450_000, fee=700_000,
                    issues=["cube"] if i == 1 else []) for i in range(1, 15)]
    fleet = [dict(source="CONTRACT", mm=[length, 2450, 3000], door_mm=[2400, 2900],
                  payload_g=1000 * i, limit_mm3=length * 2450 * 3000, cost_fen=i * 160_000,
                  response_s=1800) for i, length in enumerate([4200, 6800, 9600, 13000, 17500], 1)]
    return anchors, dict(templates=fleet + [dict(source="SLOT"), dict(source="HIRED")])


class ObligationTests(unittest.TestCase):
    def test_scopes_no_duplicate_orders_and_no_private_keys(self):
        a, v = fixture()
        before = deepcopy((a, v))
        result = account(a, v)
        self.assertEqual(before, (a, v))
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        s = result["summary"]
        self.assertNotIn("secret-direction", json.dumps(s))
        for original, row in zip(a, result["detail"], strict=True):
            self.assertNotIn(row["ref"], json.dumps(s))
            self.assertEqual({k: row[k] for k in original}, original)
        self.assertEqual(sum(len(row["models"]) for row in result["detail"]), 30)
        self.assertFalse(result["detail"][9]["inScope"])
        self.assertEqual(s["registered"]["batches"], 14)
        self.assertEqual(s["eligible"]["batches"], 6)
        self.assertEqual(s["optional"]["declined"], s["mandatory"]["uncovered"])
        self.assertEqual(s["optional"]["uncovered"]["batches"], 0)
        self.assertEqual(s["mandatory"]["uncovered"], dict(batches=5, tickets=15, pieces=35,
                         grams=5000, mm3=5_000_000_000, registeredNetFen=6_000_000))
        self.assertEqual(s["mandatory"]["plannedTrucks"], 1)
        self.assertIsNone(s["actualDispatches"])
        self.assertEqual(s["newLocalOrders"], 0)

    def test_price_ceiling_and_fee_rounding(self):
        a, v = fixture()
        q = account(a, v)["detail"][0]
        self.assertEqual(q["residualFen"], 50_000)
        fixed = q["models"]["17500"]
        self.assertEqual(fixed["extraFen"], dict(freightWait=378, vehicleWait=75,
                                                 labor=1660, stopWait=692))
        self.assertEqual(fixed["marginsFen"], {"A": 400_000, "B": 350_000, "B*": 347_195})
        self.assertEqual(fixed["breakEvenPriceFen"]["B*"], 1_147_195)
        self.assertEqual(fixed["targetPriceFen"]["B*"], 847_195)
        for delta in (-1, 0, 1):
            v["templates"][4]["cost_fen"] = 847_195 + delta
            fixed = account(a, v)["detail"][0]["models"]["17500"]
            self.assertEqual(fixed["targetDeltaFen"]["B*"], -delta)
            self.assertEqual(fixed["targetNotExcluded"], delta <= 0)

    def test_unaffordable_service_is_not_offset(self):
        a, v = fixture()
        a[0].update(net=310_000, margin=-440_000)
        result = account(a, v)
        row = result["detail"][0]
        self.assertEqual(row["serviceCaps"]["keepResidual"], dict(breakEven=260_000, target=-40_000))
        self.assertEqual(row["serviceCaps"]["inclusive"], dict(breakEven=310_000, target=10_000))
        self.assertIsNone(result["detail"][8]["serviceCaps"])
        self.assertEqual(sum(r["serviceCaps"] is not None for r in result["detail"]), 5)
        caps = result["summary"]["serviceCaps"]
        self.assertEqual(caps["keepResidual"]["target"]["shortfallAtZeroFen"], 40_000)
        self.assertIsNone(caps["keepResidual"]["target"]["totalUpperFen"])
        self.assertEqual(caps["inclusive"]["target"]["totalUpperFen"], 3_610_000)
        self.assertIsNone(result["summary"]["actualServicePriceFen"])

    def test_no_mix_of_feasible_capacity_and_cheap_price(self):
        a, v = fixture()
        a[0].update(grams=4001, net=1_100_000, margin=350_000)
        s = account(a, v)["summary"]
        self.assertEqual(s["byLength"]["13000"]["massShortfallG"], 1)
        self.assertEqual(s["byLength"]["17500"]["targetShortfallFen"], 52_805)
        self.assertEqual(s["anyLength"]["targetNotExcluded"], 6)
        self.assertEqual(s["anyLength"]["capacityNotExcluded"], 6)
        self.assertEqual(s["anyLength"]["capacityAndTargetNotExcluded"], 5)

    def test_uniform_block_rounding_and_door(self):
        a, v = fixture()
        a[0]["mm3"] = 17_200 * 2200 * 2600
        a[1]["mm3"] = a[0]["mm3"] + 1
        s = account(a, v)["summary"]
        self.assertEqual(s["sections"]["basic"]["cubeShortfallMm3"], 1)
        self.assertEqual(s["sections"]["basic"]["capacityNotExcluded"], 5)
        self.assertEqual(s["sections"]["room"]["capacityNotExcluded"], 6)
        v["templates"][4].update(door_mm=[2399, 2900], limit_mm3=2200 * 2600 * 1000 + 1)
        s = account(a, v)["summary"]
        self.assertEqual(s["sections"]["room"]["capacityNotExcluded"], 0)
        self.assertEqual(s["sections"]["basic"]["limitMm3"], 2200 * 2600 * 1000)

    def test_invalid_inputs_fail_closed(self):
        for changes in (dict(net=0), dict(margin=500_001), dict(fee=700000.0),
                        dict(ref="H02"), dict(contract=1), dict(tickets=False)):
            a, v = fixture()
            a[0].update(changes)
            with self.assertRaises(ValueError):
                account(a, v)
        a, v = fixture()
        with self.assertRaises(ValueError):
            account(a, v, admitted="H10")
        v["templates"].append(v["templates"][0])
        with self.assertRaises(ValueError):
            account(a, v)
