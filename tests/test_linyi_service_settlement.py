"""Synthetic settlement checks. No warehouse records, dispatch or pricing."""
from fractions import Fraction
from itertools import product
from math import ceil

import pytest

from experiments.linyi_service.settlement import (
    assess, book, uniform_rate_interval, volume_payment,
)


def test_target_and_contribution_are_separate():
    exact = book(300000, None, 299999, 0, 0, "A", None)
    assert exact["passes"] and exact["contributionAFen"] == 1
    assert exact["contributionBFen"] is None and exact["pFen"] == 0
    assert exact["actualDirectPass"] is exact["reportedVehiclePass"] is None
    zero = book(None, 300000, 0, 300000, 0, "B", 0)
    assert zero["marginPass"] and not zero["positivePass"] and not zero["passes"]
    buyer = book(100, 299900, 0, 0, 0, "B", 99)
    assert buyer["contributionAFen"] == 1 and buyer["positivePass"]
    assert not buyer["marginPass"] and not buyer["passes"]
    assert not assess(100, 299900, 0, 0, 0, "B")["feasible"]


def test_unknown_charge_and_zero_revenue():
    unknown = assess(300000, 1, 0, 0, None, "A")
    assert unknown["feasible"] is None and unknown["maxCFen"] == 0
    assert unknown["pMinFen"] is unknown["pMaxFen"] is None
    assert unknown["actualDirectPass"] is unknown["reportedVehiclePass"] is None
    free = assess(300000, 1, 0, 0, 0, "A")
    assert free["feasible"] and free["pMinFen"] == free["pMaxFen"] == 0
    assert assess(500000, 0, 0, 0, None, "A")["feasible"] is False
    assert assess(500000, None, 0, 0, 0, "A")["feasible"]
    assert assess(0, 300001, 0, 0, 0, "A")["feasible"]
    unpaid = book(5, 300000, 1, 2, None, "B", 3)
    assert unpaid["contributionAFen"] == 1
    for key in ("contributionBFen", "operatingMarginFen", "combinedContributionFen",
                "marginPass", "positivePass", "passes"):
        assert unpaid[key] is None
    assert book(5, 300000, 1, 2, None, "B", 4)["passes"] is False


def test_closed_intervals_against_independent_integer_enumeration():
    # Revenue <= 4 per party, so no success beyond cost 8 or payment 4.
    parties = [(None, 0)] + list(product(range(5), range(3)))
    for (a, ka), (b, kb), owner, target in product(parties, parties, "AB", (0, 1, 3)):
        if (a if owner == "A" else b) is None:
            continue
        shared = a is not None and b is not None
        costs = []
        for c in range(10):
            valid = []
            for p in range(6 if shared else 1):
                ta = p if owner == "A" else -p
                na = None if a is None else a + ta - ka - (c if owner == "A" else 0)
                nb = None if b is None else b - ta - kb - (c if owner == "B" else 0)
                combined = sum(x for x in (na, nb) if x is not None)
                margin = na + ka if owner == "A" else nb + kb
                positive = all(x > 0 for x in (na, nb) if x is not None)
                passed = margin >= target and positive
                ledger = book(a, b, ka, kb, c, owner, p, target=target)
                assert ledger["internalBalanceFen"] == 0
                assert (ledger["transferAFen"], ledger["transferBFen"]) == (ta, -ta)
                assert (ledger["contributionAFen"], ledger["contributionBFen"]) == (na, nb)
                assert ledger["combinedContributionFen"] == combined
                assert ledger["operatingMarginFen"] == margin
                assert ledger["passes"] == passed
                if passed:
                    valid.append(p)
            bounds = assess(a, b, ka, kb, c, owner, target=target)
            assert bounds["feasible"] is bool(valid)
            if valid:
                costs.append(c)
                assert valid == list(range(bounds["pMinFen"], bounds["pMaxFen"] + 1))
            else:
                assert bounds["pMinFen"] is bounds["pMaxFen"] is None
        unknown = assess(a, b, ka, kb, None, owner, target=target)
        assert unknown["maxCFen"] == (max(costs) if costs else None)
        assert unknown["feasible"] is (None if costs else False)
        assert bounds["maxCFen"] == unknown["maxCFen"]


def test_volume_interval_exhaustive_against_exact_rational_rounding():
    # Every finite upper bound is <= 5 fen, and volume is >= 0.25 m³.
    volumes = (250000000, 333333333, 1000000000, 1000000001, 2000000000, 10**20)
    for v, lower, upper in product(volumes, range(6), range(6)):
        valid = []
        for rate in range(22):
            p = ceil(Fraction(v * rate, 10**9))
            assert volume_payment(v, rate) == p
            if lower <= p <= upper:
                valid.append(rate)
        bounds = uniform_rate_interval([(v, lower, upper)])
        assert bounds["feasible"] is bool(valid)
        if valid:
            assert valid == list(range(bounds["minRateFenM3"], bounds["maxRateFenM3"] + 1))
        else:
            assert bounds["minRateFenM3"] is bounds["maxRateFenM3"] is None


def test_one_rate_for_all_vehicles_rounding_once_per_guest():
    assert volume_payment(2, 1) == 1 < 2 * volume_payment(1, 1)
    assert uniform_rate_interval([]) == dict(feasible=True, minRateFenM3=0, maxRateFenM3=None)
    rows = [(500000000, 2, None), (1000000000, 0, 3)]
    assert uniform_rate_interval(rows[:1]) == dict(feasible=True, minRateFenM3=3, maxRateFenM3=None)
    assert uniform_rate_interval(iter(rows)) == dict(feasible=True, minRateFenM3=3, maxRateFenM3=3)
    assert not uniform_rate_interval(rows + [(1000000000, 4, 5)])["feasible"]
    assert not uniform_rate_interval([(2000000000, 1, 1)])["feasible"]


@pytest.mark.parametrize("args", [
    (None, None, 0, 0, 0, "A"), (1, None, 0, 0, 0, "B"),
    (1, None, 0, 1, 0, "A"), (1, 1, 0, 0, 0, "X"),
    (True, 1, 0, 0, 0, "A"), (1, -1, 0, 0, 0, "B"),
    (1, 1, -1, 0, 0, "A"), (1, 1, 0, None, 0, "B"), (1, 1, 0, 0, 0.0, "A"),
])
def test_invalid_accounts(args):
    with pytest.raises(ValueError):
        assess(*args)
    with pytest.raises(ValueError):
        book(*args, 0)


def test_invalid_payments_and_volumes():
    with pytest.raises(ValueError):
        book(1, None, 0, 0, 0, "A", 1)
    for p in (None, -1, False, 0.5):
        with pytest.raises(ValueError):
            book(1, 1, 0, 0, 0, "B", p)
        with pytest.raises(ValueError):
            volume_payment(1, p)
    for row in ((0, 0, None), (True, 1, 2), (1, None, 0), (1, 0, -1)):
        with pytest.raises(ValueError):
            uniform_rate_interval([row])
