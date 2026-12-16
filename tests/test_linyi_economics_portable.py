"""Independent exemption accounting with one-cent margins on each side."""
from unittest import TestCase

from experiments.linyi_economics.verify_delivery import reductions


class PortableExemptionTest(TestCase):
    def setUp(self):
        self.profiles = [
            dict(j=i, kind="LOOSE", oneOnly=1, packing=1, repack=1, extra=2, total=100, net=net)
            for i, net in enumerate((99, 100, 101, 102))
        ]
        self.tickets = [{"prepared": True}] * 4
        self.stream = [(0, i) for i in range(4)]
        variants = []
        # Nominal expense of 100 leaves -1, 0, 1 and 2 fen. Waiving 1 leaves one tie.
        for group in ("loose_one", "loose_many", "loose", "all"):
            used = int(group != "loose_many")
            for rule, expense, at_risk, pack, saving in (
                ("original", 400, 2, 0, 0), ("material", 396, 1, 4, 4),
                ("repack", 392, 0, 4, 8), ("prep", 388, 0, 4, 12),
            ):
                variants.append(dict(
                    group=group, stages=rule, tickets=4*used, grossNet=402*used, reduced=expense*used,
                    remaining=at_risk*used, count30=4*used, companyMaterial=pack*used,
                    localLaborAndPack=saving*used, extraCompany=700-pack*used, extraDirect=900-saving*used,
                ))
        self.variants = variants
        self.book = dict(bridge=dict(delta=dict(cost=700, directOnly=-900)), relief=dict(variants=variants))

    def check(self):
        reductions(self.profiles, self.tickets, self.book, self.stream)

    def test_equal_or_above_is_at_risk(self):
        self.check()

    def test_reversed_comparator_rejected(self):
        self.variants[0]["remaining"] = 3
        with self.assertRaisesRegex(ValueError, "cost exemption loose_one/original"):
            self.check()

    def test_missing_tie_rejected(self):
        self.variants[1]["remaining"] = 0
        with self.assertRaisesRegex(ValueError, "cost exemption loose_one/material"):
            self.check()

    def test_inconsistent_net_rejected(self):
        self.variants[-1]["grossNet"] += 1
        with self.assertRaisesRegex(ValueError, "cost exemption all/prep"):
            self.check()

    def test_substitution_rejected(self):
        self.variants[-1] = self.variants[0]
        with self.assertRaisesRegex(ValueError, "missing or duplicate"):
            self.check()

    def test_nonunique_profile_rejected(self):
        self.profiles.append(self.profiles[0])
        with self.assertRaisesRegex(ValueError, "duplicate cost profile"):
            self.check()
