"""只用小型构造回执测试分账边界。"""
import unittest

from experiments.linyi_loading_rules import ownership as o


class OwnershipTest(unittest.TestCase):
    def test_strict_gain_and_inclusive_threshold(self):
        for gain in (0, -1):
            result = o._limit(gain, 5, 20)
            self.assertFalse(result["positive"])
            self.assertIsNone(result["strictTotalFen"])
            self.assertIsNone(result["jointPerTripFen"])
        self.assertEqual(o._limit(10, 5, 10)["perTripFen"], 1)
        self.assertEqual(o._limit(11, 5, 10)["perTripFen"], 2)
        self.assertEqual(o._limit(11, 5, 0)["jointPerTripFen"], 0)
        self.assertIsNone(o._limit(11, 5, -1)["jointPerTripFen"])
        with self.assertRaises(ValueError):
            o._limit(5, 0, 10)

    def test_rounding_before_ticket_count(self):
        self.assertEqual(o._wait(18), 1)
        self.assertEqual(o._wait(19), 2)
        self.assertEqual(o._work(3, 1800)["baseWait"], 3 * 126)
        self.assertEqual(o._work(3, 1800)["dockLabor"], 830)

    def test_visit_exactly_at_target_and_missing_authority(self):
        a = dict(net=352563, fee=50000, margin=302553, tickets=1, mm3=100, grams=10)
        truck = dict(response_s=1800, cost_fen=50000)
        event = dict(cause="BASE_ONLY", day=1, at=100800, service=2260, A=302563,
                     B=302553, Bdirect=300000, slack=0, maxPriorWaitS=0)
        t = dict(day=0, ids=[], localDirect=0, load=0, ref="H09", baseNet=352563,
                 baseTickets=1, originalFee=50000, originalMargin=302553, baseRawV=100,
                 baseRawG=10, call=100800, exit=103060, fee=50000, residual=10,
                 baseLimitProxy=172800, A=302563, B=302553, ownB=300000, extra=2553,
                 actualAuthority=None, onTime=True, passes=True, baseWait=126,
                 vehicleWait=75, dockLabor=830, unloadLabor=830, stopWait=692)
        row = o._visit(t, event, a, truck, 100800)
        self.assertEqual(row["maxPriorWaitS"], 0)
        self.assertEqual(row["baseProxySlackS"], 69740)
        self.assertEqual(row["oneHourPriorFen"], 299800)
        for changed in (dict(actualAuthority=True), dict(ownB=299999), dict(exit=103061)):
            with self.assertRaises(ValueError):
                o._visit(dict(t, **changed), event, a, truck, 100800)

    def test_frozen_reservation_and_same_income(self):
        prior = dict(baseTickets=2, baseNetFen=80, revenueFen=100,
                     profitFen=12, directProfitFen=20, noTopupProfitFen=15)
        ledger = dict(prior, own=1, profitFen=14, directProfitFen=21, noTopupProfitFen=18)
        event = dict(cause="ATTACHED", ticket=9, extraTrip=5, freed=6,
                     frozen=4, returnTopup=0, frozenNonrefundable=-2, direct=1)
        pair = dict(gain=2, directLaborGain=1, noTopupGain=3, actualApproved=False,
                    fixed=dict(noRebatch=4, perSecond=1, nonRefundable=-2, rebatchAndQueues=-2))
        results = o._compare(ledger, prior, [event, dict(cause="NOT_READY")], pair)
        self.assertEqual(results["minimumRefundFen"], 3)
        self.assertEqual(results["frozenDirectNoRefundFen"], -5)
        self.assertEqual(results["otherEffectsFen"], -2)
        for key in ("baseTickets", "revenueFen", "baseNetFen"):
            with self.assertRaises(ValueError):
                o._compare(dict(ledger, **{key: 99}), prior, [event], pair)
        with self.assertRaises(ValueError):
            o._compare(ledger, prior, [dict(event, freed=5)], pair)

    def test_aggregate_improvement_can_hide_one_nonpositive_visit(self):
        rows = [dict(headroomFen=50, frozenRefundFen=f, frozenDirectFen=f - 1,
                     frozenNoRefundFen=f - 4, frozenDirectNoRefundFen=f - 5)
                for f in (1, 5)]
        case = {k: sum(r[k] for r in rows) for k in rows[0] if k != "headroomFen"}
        case.update(gainFen=7, directGainFen=5, noTopupGainFen=8)
        limits = o._limits(case, rows)
        self.assertEqual(limits["frozen"]["perTripFen"], 2)
        self.assertEqual(limits["frozen"]["everyVisitFen"], 0)
        self.assertIsNone(limits["frozenDirect"]["everyVisitFen"])
        self.assertIsNone(limits["frozenNoRefund"]["everyVisitFen"])

    def test_carrier_prior_and_operating_cost_stay_outside(self):
        local = dict.fromkeys(o.LOCAL, 0)
        local.update(price=50, net=120, paidS=5)
        base = dict.fromkeys(o.TRUCK, 0)
        base.update(baseNet=0, dockLabor=0, baseTickets=0)
        costs = {k: 0 for k in (*o.LOCAL, *o.TRUCK)}
        costs.update(salary=20, topup=6, price=50)
        f = dict(local=local, base=base, costs=costs, cost=76, revenue=120,
                 profit=44, directLabor=5, directOnly=59, priorRequired=300000,
                 actualProfit=None)
        supply = dict(tickets=1, purchase=50, topup=6, extra=56, requiredPrior=300000,
                      fixedShort=1, classShort=0, verifiedSupply=None)
        case = dict(finance=f, supply=supply, external=1, own=0, trips=0, n=1,
                    allService=1, baseTickets=0, evidence="SIMULATION_ONLY")
        result = o._ledger(case)
        self.assertEqual(result["profitFen"], 44)
        self.assertEqual(result["noTopupProfitFen"], 50)
        self.assertEqual(result["carrierPriorRequiredFen"], 300000)
        with self.assertRaises(ValueError):
            o._ledger(dict(case, finance=dict(f, cost=76 + 56)))
        with self.assertRaises(ValueError):
            o._ledger(dict(case, supply=dict(supply, topup=True)))

    def test_historical_contract_residual_and_zero_price_shortfall(self):
        a = dict(ref="H01", tickets=1, grams=5000, mm3=5000, net=300000, pieces=1,
                 margin=90, fee=299900, issues=[], mm=13000, saleable_verified=None)
        truck = dict(mm=[17500, 2450, 3000], door_mm=[2400, 2900], limit_mm3=100000,
                     payload_g=10000, cost_fen=299990, response_s=1800)
        receipt = dict(batch="H01", tickets=1, ticketsFee=299900, balance=90, net=300000,
                       adjustment=10, mass=5000, cube=5000, pieces=1, issues=[], mm=13000,
                       direct={"A": 10, "B": 0, "B*": -2553},
                       caps=dict(keepResidual=dict(breakEven=299990, target=-10),
                                 inclusive=dict(breakEven=300000, target=0)),
                       room=dict(cubeShortfallMm3=0, massShortfallG=0,
                                 capacityAndTargetNotExcluded=False))
        result = o._contract(a, receipt, truck)
        self.assertEqual(result["BFen"], 0)
        self.assertEqual(result["serviceCapsFen"]["keepResidual"]["target"], -10)
        self.assertIsNone(result["actualQuoteFen"])
        for changed in (dict(margin=150), dict(saleable_verified=True), dict(grams=0)):
            with self.assertRaises(ValueError):
                o._contract(dict(a, **changed), receipt, truck)


if __name__ == "__main__":
    unittest.main()
