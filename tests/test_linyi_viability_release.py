"""合成班次。独立重算留班票的付款，穷举候选范围和实际撤票范围。"""
from itertools import product
import unittest

from experiments.linyi_viability.release import exact, upper


def _payment(rows):
    if not rows:
        return 0
    price = sum(p for p, _, _ in rows)
    cost = 12_000 + 90 + sum(h for _, h, _ in rows)
    return price + max(0, cost - price)


class ReleaseTests(unittest.TestCase):
    def test_remainder_needs_topup_and_full_refund_is_not_additive(self):
        bus = (14_000, 12_690, 2)
        a, b = (6000, 200), (8000, 400)
        self.assertEqual(exact(bus, []), 0)
        self.assertEqual(exact(bus, [a]), 1510)
        self.assertEqual(exact(bus, [b]), 1710)
        self.assertEqual(exact(bus, [a, b]), 14_000)
        self.assertEqual(upper(bus, [(*a, -10)]), 1500)
        self.assertEqual(upper(bus, [(*a, -10), (*b, -100)]), 13_890)

    def test_zero_purchase_can_reduce_cost_floor(self):
        self.assertEqual(exact((0, 12_690, 2), [(0, 200)]), 200)
        self.assertEqual(exact((12_590, 12_690, 2), [(0, 200)]), 100)
        self.assertEqual(exact((0, 12_290, 1), [(0, 200)]), 12_290)
        self.assertEqual(upper((0, 12_290, 1), [(0, 200, -12_291)]), 0)

    def test_quarter_price_combination_beats_both_endpoints(self):
        # 原班补差 1 分。金额两支的上界为 301、100，1/4 加权后为 0.25 分。
        terms = [(500, 100, -200), (100, 500, -400)]
        self.assertEqual(upper((12_889, 12_890, 3), terms), 0)

    def test_all_subsets_of_synthetic_manifests(self):
        # 同值票也有独立序号。覆盖原班有补差、恰好够付和有盈余三种情况。
        cases = [(0, 200, -300), (300, 400, 90), (6100, 100, -1500),
                 (12_290, 200, -20_000), (14_000, 100, 1)]
        for n in range(1, 5):
            for rows in product(cases, repeat=n):
                bus = (sum(p for p, _, _ in rows), 12_090 + sum(h for _, h, _ in rows), n)
                values = {}
                for mask in range(1 << n):
                    dropped = [r for i, r in enumerate(rows) if mask & (1 << i)]
                    kept = [r for i, r in enumerate(rows) if not mask & (1 << i)]
                    saved = _payment(rows) - _payment(kept)
                    self.assertEqual(exact(bus, [(p, h) for p, h, _ in dropped]), saved)
                    values[mask] = saved + sum(a for _, _, a in dropped)
                    # 所有子集的位掩码都不大于当前候选掩码，已有独立复算值。
                    best = max(v for subset, v in values.items() if subset & mask == subset)
                    bound = upper(bus, dropped)
                    self.assertIs(type(bound), int)
                    self.assertGreaterEqual(bound, best, (rows, mask))
                    if len(dropped) <= 1:
                        self.assertEqual(bound, best)

    def test_reject_inconsistent_ledger_or_units(self):
        for bus, rows in [
            ((0, 12_090, 0), []),
            ((0, 12_089, 1), []),
            ((1.5, 12_290, 1), []),
            ((1, 12_290, 1), [(1, 100), (0, 100)]),
            ((1, 12_290, 1), [(0, 200)]),
            ((1, 12_290, 1), [(1, 198)]),
            ((1, 12_290, 2), [(2, 100)]),
            ((1, 12_290, 2), [(1, 202)]),
            ((1, 12_290, 2), [(-1, 100)]),
            ((1, 12_290, 2), [(0, -2)]),
            ((1, 12_290, 2), [(True, 100)]),
        ]:
            with self.subTest(bus=bus, rows=rows):
                with self.assertRaises(ValueError):
                    exact(bus, rows)
                with self.assertRaises(ValueError):
                    upper(bus, [(*r, 0) for r in rows])
        with self.assertRaises(ValueError):
            upper((1, 12_290, 1), [(1, 200, 0.5)])
