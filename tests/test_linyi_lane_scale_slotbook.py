"""Deterministic ticket and bus receipts for the EXT accounting audit."""

from copy import deepcopy
from unittest import TestCase

from experiments.linyi_lane_scale.slotbook import audit


def ticket(i, bus, point, scan, grams, volume, net, price, load_start, first=True):
    return dict(i=i, order=f"fixture-{i}", day=scan // 86400, lane=point.split("-")[0], point=point,
                channel="STANDARD", first=first, prepared=False, qty=1, grams=grams, cube=volume,
                book=[volume, grams, 1], arrival=scan - 19, unload=scan, scan=scan, ready=172779,
                call=172798, trip=-1, work=1, handover=172799, cutoff=172800, limit=scan + 172800,
                exit=180000, late=180000 > scan + 172800, pool=bus, bus=bus, price=price,
                loadStart=load_start, loadEnd=load_start + 1, paidS=12, roadProxyS=1, etaProxy=180001,
                receipt=None, penalty=None, safetyCertified=False, net=net, gross=net + 1000,
                packing=0, transfer=2000, preWait=2, readyWait=2, postWait=401)


def bus(j, cargo, fixed_short):
    n = len(cargo)
    detail = sum(row["price"] for row in cargo)
    labor = 90 + 2 * n
    minimum = 12000 + labor
    return dict(bus=j, pool=j, poolKey=cargo[0]["point"] + "/STANDARD/N", ids=[row["i"] for row in cargo],
                cut=172800, departure=180000, load=[sum(row["grams"] for row in cargo),
                sum(row["cube"] for row in cargo), n, n, 0], cap=[2000000, 10000000000, 10, 6740, 0],
                net=sum(row["net"] for row in cargo), gross=sum(row["gross"] for row in cargo), qty=n,
                purchase=detail, extra=minimum, labor=labor, vehicleWait=12000, inc=detail - minimum,
                topup=minimum - detail, fullFee=700000, minBase=300000 + minimum - detail,
                minOther=1000000 + minimum - detail, requiredPrior=300000, fixedConditional=fixed_short,
                fixedShortReason="window" if fixed_short else None, classConditional=False,
                classShortReason=None, conditionalPurchase=fixed_short)


def fixture(last_net=75181309):
    # The first row is mass-priced, the second is volume-priced, and both are half a tonne.
    rows = [ticket(0, 0, "L01-P01", 7200, 500000, 1000000000, 9500, 6045, 173215),
            ticket(1, 0, "L01-P01", 7199, 400000, 1600000000, 9500, 6045, 173216, first=False),
            ticket(2, 1, "L02-P01", 150000, 250000, 800000000, last_net, 3023, 173215)]
    return (rows, [bus(0, rows[:2], True), bus(1, rows[2:], False)], [24181, 2],
            [dict(j=i, overlapFen=x) for i, x in enumerate((100, 200, 300))],
            [[row["arrival"], template] for row, template in zip(rows, (0, 3, 2), strict=True)])


class SlotbookTests(TestCase):
    def test_cash_supply_and_service_boundaries(self):
        result = audit(*fixture())
        total = result["totals"]
        self.assertEqual(total["salaryFen"], 75168000)
        self.assertEqual(total["waitingFen"], 1215)
        self.assertEqual(total["transferFen"], 6000)
        self.assertEqual(total["packingFen"], 0)
        self.assertEqual(total["slotFen"], 15113)
        self.assertEqual(total["topupFen"], 9073)
        self.assertEqual(total["slotPaidFen"], 24186)
        self.assertEqual(total["costFen"], 75199401)
        self.assertEqual(total["carrierOutlayFen"], 24186)
        self.assertEqual(total["carrierPriorRequiredFen"], 600000)
        self.assertEqual(total["profitFen"], 908)
        self.assertEqual(total["directProfitFen"], 75168872)
        self.assertEqual(total["grossUpperFen"], 3908)
        self.assertEqual(total["externalOverlapUpperFen"], 500)
        self.assertEqual(total["fixedShort"], 1)
        self.assertEqual(total["fixedTickets"], 2)
        self.assertEqual(total["classShort"], 0)
        self.assertEqual(total["classRedistributionTickets"], 2)
        self.assertEqual(total["coverage"]["fixedSupplyModeledTickets"], 1)
        self.assertEqual(total["coverage"]["classSupplyModeledTickets"], 3)
        self.assertIsNone(total["coverage"]["actualDeliveredTickets"])
        self.assertEqual(total["timing"]["scanOnTime"], 2)
        self.assertEqual(total["timing"]["scanLate"], 1)
        self.assertEqual(total["timing"]["maxLateSeconds"], 1)
        self.assertEqual(total["timing"]["arrivalOnTime"], 1)
        self.assertEqual(total["timing"]["pointProxyWithin48h"], 1)

        line = result["lane"]["L01"]
        self.assertEqual(line, result["stop"]["L01-P01"])
        self.assertEqual(line["revenueFen"], 19000)
        self.assertEqual(line["slotPaidFen"], 12094)
        self.assertEqual(line["otherVariableFen"], 4810)
        self.assertEqual(line["preSalaryContributionFen"], 2096)
        self.assertEqual(line["maxAdditionalPerTicketFen"], 1048)
        self.assertEqual(line["strictAdditionalPerTicketFen"], 1047)
        self.assertIsNone(line["salaryFen"])

    def test_quote_keeps_per_ticket_ties_and_per_bus_floors(self):
        quote = audit(*fixture())["totals"]["quote"]
        self.assertEqual(quote["slotBudgetFen"], 25094)
        # At 13001 the two half-tonne prices both round up to 6501. At 13002
        # they remain 6501. At 13003 they reach 6502. The other bus keeps its floor.
        self.assertEqual(quote["maximumRateFenPerBillableTonne"], 13002)
        self.assertEqual(quote["netAtMaximumFen"], 0)
        self.assertEqual(quote["nextRateFenPerBillableTonne"], 13003)
        self.assertEqual(quote["netAtNextFen"], -2)

        over_budget = audit(*fixture(last_net=75180400))["totals"]["quote"]
        self.assertEqual(over_budget["status"], "NO_NONNEGATIVE_RATE")
        self.assertIsNone(over_budget["maximumRateFenPerBillableTonne"])
        self.assertEqual(over_budget["nextRateFenPerBillableTonne"], 0)
        self.assertEqual(over_budget["netAtNextFen"], -1)

    def test_rejects_repeated_credit_or_changed_receipts(self):
        inputs = fixture()
        rows, buses, *_ = deepcopy(inputs)
        buses[0]["ids"][1] = 0
        with self.assertRaisesRegex(ValueError, "manifest membership"):
            audit(rows, buses, *inputs[2:])

        rows, buses, *_ = deepcopy(inputs)
        rows[1]["order"] = rows[0]["order"]
        with self.assertRaisesRegex(ValueError, "order credit"):
            audit(rows, buses, *inputs[2:])

        rows, buses, *_ = deepcopy(inputs)
        buses[0]["topup"] += buses[0]["extra"]
        with self.assertRaisesRegex(ValueError, "topup"):
            audit(rows, buses, *inputs[2:])

        rows, buses, *_ = deepcopy(inputs)
        rows[0]["packing"] = 300
        with self.assertRaisesRegex(ValueError, "packing"):
            audit(rows, buses, *inputs[2:])
