"""购运计价的纯合成样例。"""

import pytest

from experiments.linyi_calibration.billing import break_even, grid, price


@pytest.mark.parametrize(("mechanism", "book", "rate", "expected"), [
    ("tonne", [1, 499_999, 1], [1, 1], 0),
    ("tonne", [1, 500_000, 1], [1, 1], 1),
    ("tonne", [1, 500_001, 1], [1, 1], 1),
    ("m3", [10**9, 1, 1], [7, 2], 4),
    ("billable", [16 * 10**9, 1, 1], [20, 1], 100),
    ("billable", [10**9, 2 * 10**6, 1], [20, 1], 40),
    ("billable", [16 * 10**9, 5 * 10**6, 1], [1, 2], 3),
    ("tonne", [1, 10**80 * 10**6 + 499_999, 1], [1, 1], 10**80),
    ("tonne", [1, 10**80 * 10**6 + 500_000, 1], [1, 1], 10**80 + 1),
])
def test_price_rounding_and_units(mechanism, book, rate, expected):
    assert price(book, mechanism, rate) == expected


@pytest.mark.parametrize(("book", "mechanism", "rate"), [
    ([1, 0, 1], "tonne", [1, 1]),
    ([1, 1, 2], "tonne", [1, 1]),
    ([True, 1, 1], "tonne", [1, 1]),
    ([1, 1, 1], "tickets", [1, 1]),
    ([1, 1, 1], "m3", [1, 0]),
    ([1, 1, 1], "m3", [-1, 1]),
])
def test_price_rejects_invalid_inputs(book, mechanism, rate):
    with pytest.raises(ValueError):
        price(book, mechanism, rate)


def test_grid_uses_each_available_rate_and_rounds_before_counting():
    books = [[16 * 10**9, 500_000, 1]] * 2
    rates = {
        "single": {"purchase": {"tonne": {"q25": [0, 1], "q50": [1, 1], "q75": None},
                                "tickets": {"q50": [1, 1]}}},
        "all": {"carrier_requirement": {"m3": {"weighted_mean": [5, 2]}}},
        "legacy": {"purchase": {"billable": {"q75": [1, 10]}}},
        "legacy_matched": {"purchase": {"m3": {"q50": None}}},
    }
    assert grid(books, rates) == [
        dict(group="single", position="purchase", mechanism="tonne", level="q25", rate=[0, 1], totalFen=0),
        dict(group="single", position="purchase", mechanism="tonne", level="q50", rate=[1, 1], totalFen=2),
        dict(group="all", position="carrier_requirement", mechanism="m3", level="weighted_mean",
             rate=[5, 2], totalFen=80),
        dict(group="legacy", position="purchase", mechanism="billable", level="q75", rate=[1, 10], totalFen=2),
    ]
    assert all(entry["totalFen"] == 0 for entry in grid([], rates))


def test_budget_boundary_preserves_slack_from_a_rounding_jump():
    books = [[1, 500_000, 1]] * 2
    assert break_even(books, "tonne", 1) == dict(mechanism="tonne", budgetFen=1, reason=None,
                                                maxRateFen=0, totalFen=0, nextTotalFen=2, slackFen=1)
    assert break_even([[1, 1, 1]], "tonne", 0)["maxRateFen"] == 499_999


def test_budget_boundary_keeps_exact_result_above_float_precision():
    budget = 10**80
    assert break_even([[10**9, 1, 1]], "m3", budget) == dict(
        mechanism="m3", budgetFen=budget, reason=None, maxRateFen=budget, totalFen=budget,
        nextTotalFen=budget + 1, slackFen=0,
    )


@pytest.mark.parametrize("mechanism", ["tonne", "m3", "billable"])
def test_budget_boundary_matches_brute_force_and_is_monotone(mechanism):
    books = [[500_000_000, 500_000, 1]] * 3 + [[4 * 10**9, 10**6, 1]]
    costs = [sum(price(book, mechanism, [rate, 1]) for book in books) for rate in range(30)]
    assert costs == sorted(costs)
    previous = 0
    for budget in range(20):
        result = break_even(books, mechanism, budget)
        rate = result["maxRateFen"]
        assert rate >= previous
        assert rate == max(i for i, cost in enumerate(costs) if cost <= budget)
        assert result["totalFen"] == costs[rate]
        assert result["nextTotalFen"] == costs[rate + 1] > budget
        assert result["slackFen"] == budget - costs[rate]
        previous = rate


@pytest.mark.parametrize(("books", "budget", "reason"), [
    ([[1, 1, 1]], -1, "NEGATIVE_BUDGET"), ([], 0, "NO_TICKETS"), ([], 1, "NO_TICKETS"),
])
def test_budget_boundary_reports_impossible_or_unbounded_cases(books, budget, reason):
    assert break_even(books, "m3", budget) == dict(mechanism="m3", budgetFen=budget, reason=reason,
                                                 maxRateFen=None, totalFen=None, nextTotalFen=None, slackFen=None)
