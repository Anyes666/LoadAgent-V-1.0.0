"""Small synthetic checks of withdrawal, capacity and timing bounds."""
from fractions import Fraction
from itertools import combinations
from math import ceil
import unittest

from experiments.linyi_economics.atoms import DUE, TARGET
from experiments.linyi_economics.lots import clock, quote, recalculated, refund
from experiments.linyi_economics.necessary import (
    LOOK, MIN_COST, SCALE, bridge_assets, charges, fee_limit, sweep, terms, upper,
)
from experiments.linyi_economics.refine import low_cost


def _subsets(items):
    for size in range(len(items) + 1):
        yield from combinations(items, size)


def _carrier_fixture():
    # Floor-dominated, mixed marginal costs, and a purchase-dominated single ticket.
    groups = (
        ((1_000, 300), (3_000, 700), (4_000, 1_100)),
        ((2_000, 3_000), (27_000, 5), (1_000, 12_000)),
        ((25_000, 200),),
    )
    rows, buses = [], []
    for bus, tickets in enumerate(groups):
        ids = []
        for price, work in tickets:
            i = len(rows)
            ids.append(i)
            rows.append(dict(i=i, bus=bus, price=price, work=work, scan=10+i, limit=10+i+DUE,
                             packing=0, trip=-1, transfer=2_000,
                             preWait=i+1, readyWait=2*i+3, postWait=4*i+5))
        purchase = sum(price for price, _ in tickets)
        extra = 12_090 + 2 * sum(work for _, work in tickets)
        buses.append(dict(bus=bus, ids=ids, purchase=purchase, extra=extra,
                          topup=max(0, extra-purchase)))
    return rows, buses


def _carrier_paid(tickets):
    if not tickets:
        return 0
    # One vehicle fee, one fixed labor charge and two paid positions per ticket-second.
    return max(sum(row["price"] for row in tickets),
               12_000 + 90 + 2 * sum(row["work"] for row in tickets))


class WithdrawalBoundsTest(unittest.TestCase):
    def test_every_withdrawal_subset_is_bounded_by_the_same_ticket_vector(self):
        rows, buses = _carrier_fixture()
        assets = bridge_assets(rows, buses)
        ticket_costs = [row["transfer"] + row["preWait"] + row["readyWait"] + row["postWait"]
                        for row in rows]
        carrier_caps = [asset - cost for asset, cost in zip(assets, ticket_costs)]
        # The indivisible remainder must survive allocation of the first bus's fixed cost.
        self.assertEqual(sum(carrier_caps[:3]), 16_290)
        self.assertEqual(sum(carrier_caps[3:6]), 57_000)
        self.assertEqual(carrier_caps[6], 25_000)

        old_paid = sum(_carrier_paid([rows[i] for i in bus["ids"]]) for bus in buses)
        for removed in _subsets(range(len(rows))):
            with self.subTest(removed=removed):
                retained_paid = sum(_carrier_paid([rows[i] for i in bus["ids"] if i not in removed])
                                    for bus in buses)
                expected_refund = old_paid - retained_paid
                cash, _ = refund(rows, buses, removed)
                self.assertEqual(cash["refunded"], expected_refund)
                self.assertGreaterEqual(sum(carrier_caps[i] for i in removed), expected_refund)

    def test_single_ticket_quotes_miss_cancellation_and_floor_switch(self):
        rows, buses = _carrier_fixture()
        first, second, _ = buses
        alone_on_first = [recalculated(rows, first, [i])["refunded"] for i in first["ids"]]
        entire_first = recalculated(rows, first, first["ids"])
        self.assertEqual(alone_on_first, [600, 1_400, 2_200])
        self.assertEqual((entire_first["refunded"], entire_first["empty"]), (16_290, 1))
        self.assertLess(sum(alone_on_first), entire_first["refunded"])

        alone_on_second = [recalculated(rows, second, [i])["refunded"] for i in (3, 5)]
        partial_second = recalculated(rows, second, [3, 5])
        self.assertEqual(alone_on_second, [6_000, 13_100])
        self.assertEqual((partial_second["refunded"], partial_second["after"]), (15_100, 27_000))
        self.assertGreater(sum(alone_on_second), partial_second["refunded"])

    def test_bridge_rejects_broken_balance_or_manifest(self):
        rows, buses = _carrier_fixture()
        bad_balance = [dict(buses[0], topup=buses[0]["topup"]-1), *buses[1:]]
        with self.assertRaisesRegex(ValueError, "old carrier balance"):
            bridge_assets(rows, bad_balance)
        with self.assertRaisesRegex(ValueError, "missing refund bound"):
            bridge_assets(rows, buses[:-1])
        bad_rows = [dict(rows[0], bus=1), *rows[1:]]
        with self.assertRaisesRegex(ValueError, "duplicate or scope"):
            bridge_assets(bad_rows, buses)


class EconomicScreeningBoundsTest(unittest.TestCase):
    def test_charge_units_and_positive_residuals(self):
        rates = [(0, 0), (3, 0), (0, 7), (2, 5)]
        price_vectors = charges(dict(mass_yuan_t=[3], cube_yuan_m3=[7], mixed=[(2, 5)]))
        grams, cubic_mm = 123_456, 98_765_432
        fen_charges = [Fraction(100 * mass_price * grams, 1_000_000)
                       + Fraction(100 * cube_price * cubic_mm, 1_000_000_000)
                       for mass_price, cube_price in rates]
        self.assertEqual([Fraction(a*grams + b*cubic_mm, SCALE) for a, b in price_vectors],
                         fen_charges)
        self.assertEqual([Fraction(term, SCALE) for term in terms(40, 80, grams, cubic_mm, price_vectors)],
                         [max(0, amount - cost) for amount in (40, 80, 120) for cost in fen_charges])
        for invalid in (-1, True, 0.5):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "invalid multiplier"):
                charges(dict(mass_yuan_t=[invalid], cube_yuan_m3=[], mixed=[]))

    def test_capacity_bounds_dominate_all_feasible_subsets(self):
        tickets = [(37, 12, 600_000, 320_000_000), (14, 31, 80_000, 700_000_000),
                   (9, 12, 300_000, 150_000_000), (31, 13, 400_000, 70_000_000)]
        prices = charges(dict(mass_yuan_t=[1], cube_yuan_m3=[1], mixed=[(1, 1)]))
        residuals = [sum(column) for column in zip(*(terms(*ticket, prices) for ticket in tickets))]
        subsets = list(_subsets(tickets))
        for grams, cubic_mm in ((1_380_000, 1_240_000_000), (680_000, 1_020_000_000),
                                (400_000, 150_000_000), (0, 0)):
            with self.subTest(capacity=(grams, cubic_mm)):
                bounds = upper(residuals, [a*grams + b*cubic_mm for a, b in prices])
                for subset in subsets:
                    if sum(ticket[2] for ticket in subset) <= grams and sum(ticket[3] for ticket in subset) <= cubic_mm:
                        net = sum(ticket[0] for ticket in subset)
                        cash = sum(ticket[1] for ticket in subset)
                        for bound, objective in zip(bounds, (net, cash, net + cash)):
                            self.assertGreaterEqual(bound, objective, msg=f"subset={subset}")
                if grams == 1_380_000:
                    self.assertEqual(bounds, (91, 68, 159))
                if grams == 680_000:
                    self.assertLess(bounds[0], 91)

    def test_capacity_bound_rounds_down_to_a_whole_fen(self):
        prices = charges(dict(mass_yuan_t=[1], cube_yuan_m3=[], mixed=[]))
        residuals = terms(10, 15, 100_000, 1, prices)
        # The priced capacity is 5.5 fen and the ticket consumes 10 fen of capacity.
        self.assertEqual(upper(residuals, [a*55_000 for a, _ in prices]), (5, 10, 20))

    def test_fee_limit_distinguishes_profit_equality_from_strict_cash_improvement(self):
        fee = 1_050
        at_limit = (TARGET + fee, MIN_COST + fee + 1, TARGET + MIN_COST + 2*fee + 1)
        self.assertEqual(fee_limit(*at_limit), fee)
        for i in range(3):
            with self.subTest(tight_bound=i):
                one_fen_short = list(at_limit)
                one_fen_short[i] -= 1
                self.assertEqual(fee_limit(*one_fen_short), fee - 1)
        self.assertEqual(fee_limit(TARGET, MIN_COST, TARGET + MIN_COST), -1)

    def test_worked_margin_bounds_every_subset_at_the_waiting_floor(self):
        per_ticket = ceil(Fraction((1_800 + 45 + 415) * 200, 3_600))
        fixed = ceil(Fraction(45 * 6_000, 3_600)) + ceil(Fraction(415 * 6_000, 3_600)) + 4*415
        values = [per_ticket, per_ticket + 1, 350, 440]
        cap = low_cost(sum(values), len(values), min(values))
        for subset in _subsets(values):
            if subset:
                self.assertGreaterEqual(cap, sum(subset) - len(subset)*per_ticket - fixed)
        self.assertEqual(cap, sum(values) - len(values)*per_ticket - fixed)

    def test_worked_margin_rejects_negative_ticket_contribution_and_invalid_totals(self):
        # A ticket worth 125 fen adds a 126-fen wait. Dropping it raises the margin by one fen.
        invalid_whole_pool_cap = (900 + 125) - 2*126 - 2_427
        self.assertEqual(low_cost(900, 1, 900), invalid_whole_pool_cap + 1)
        for total, number, minimum in ((1_025, 2, 125), (251, 2, 126), (0, 0, 126)):
            with self.subTest(total=total, number=number, minimum=minimum):
                with self.assertRaisesRegex(ValueError, "subset certificate"):
                    low_cost(total, number, minimum)


class EconomicClockTest(unittest.TestCase):
    def test_each_distinct_scan_has_one_window_and_exact_deadline_is_inclusive(self):
        latest = 48*60*60 - (1_800 + 45 + 415)
        self.assertEqual(LOOK, latest)
        data = [(10 + latest + 1, 5, [19, 23]), (10, 3, [2, 3]),
                (11, 2, [7, 11]), (10 + latest, 4, [13, 17]),
                (10, 1, [5, 1]), (10 + latest + 2, 6, [29, 31])]
        expect = []
        for anchor in sorted({when for when, _, _ in data}):
            included = [values for when, _, values in data if anchor <= when <= anchor + latest]
            expect.append((anchor, len(included), [sum(column) for column in zip(*included)]))
        self.assertEqual(list(sweep(list(data))), expect)
        self.assertEqual(expect[0], (10, 4, [27, 32]))

    def test_lot_clock_accepts_equal_ready_call_and_deadline(self):
        call, service = 100_800, 415
        end = 103_060
        exact = dict(ready=call, call=call, limit=end)
        self.assertEqual(clock([exact], call, service), ("OK", end))
        for field, value, state in (("ready", call + 1, "NOT_READY"),
                                    ("call", call - 1, "ALREADY_STARTED"),
                                    ("limit", end - 1, "LATE")):
            with self.subTest(field=field):
                self.assertEqual(clock([exact, dict(exact, **{field: value})], call, service), (state, end))

    def test_lot_quote_requires_one_fen_of_cash_improvement(self):
        lot = dict(refunded=50, avoided=1_000, ownChange=200, net=TARGET + 999,
                   workAudit=150, handoffLabor=90, service=415)
        equal = quote(lot, 850, 50)
        passing = quote(lot, 849, 50)
        self.assertEqual((equal["save"], equal["marginStar"], equal["minRefund"]), (0, TARGET - 1, 51))
        self.assertEqual((passing["save"], passing["marginStar"], passing["minRefund"]), (1, TARGET, 50))
        self.assertEqual(passing["bothCap"], 849)
