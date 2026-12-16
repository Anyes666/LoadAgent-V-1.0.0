"""使用合成账目核验双边整数价格区间。"""

import json
from fractions import Fraction
from math import floor

import pytest

from experiments.linyi_modes.quotes import evaluate


TONNE = 16 * 10**9


def bundle(units, base_margin=0, extra=0):
    return dict(units=units, base_margin_fen=base_margin, extra_fen=extra)


def test_negative_baseline_and_incremental_gain_bind_different_bundles():
    bundles = [bundle([TONNE], -4, 1), bundle([2 * TONNE], 20, 17), bundle([TONNE], 9, 1)]
    result = evaluate(60, 23, bundles, goal_fen=4)

    assert result["buyer_transfer_budget_fen"] == 36
    assert result["buyer_budget_slack_fen"] == 0
    assert result["buyer_max_rate_fen"] == result["seller_min_rate_fen"] == 9
    assert result["has_intersection"] is True
    assert result["intersection"] == {"min_rate_fen": 9, "max_rate_fen": 9}
    assert result["reason"] is None
    assert result["seller_tight_bundle_indices"] == [0, 1]
    checks = result["boundary_checks"]
    assert checks["buyer_at_max"] == dict(rate_fen=9, transfer_fen=36, balance_fen=1, passes=True)
    assert checks["buyer_above_max"] == dict(rate_fen=10, transfer_fen=40, balance_fen=-3, passes=False)
    seller_min = checks["seller_at_min"]
    assert seller_min["passes"] is True
    assert seller_min["min_goal_slack_fen"] == 0
    assert seller_min["min_incremental_gain_fen"] == 1
    assert [row["required_transfer_fen"] for row in seller_min["bundles"]] == [9, 17, 1]
    seller_below = checks["seller_below_min"]
    assert seller_below["passes"] is False
    assert [(row["incremental_gain_fen"], row["goal_slack_fen"]) for row in seller_below["bundles"]] == [
        (7, -1), (-1, 15), (7, 12),
    ]
    assert json.loads(json.dumps(result)) == result


def test_ticket_rounding_can_jump_over_budget_and_leave_a_disjoint_interval():
    result = evaluate(20, 18, [bundle([TONNE // 2, TONNE // 2], extra=1)])

    assert result["buyer_max_rate_fen"] == 0
    assert result["seller_min_rate_fen"] == result["buyer_budget_slack_fen"] == 1
    assert result["seller_tight_bundle_indices"] == [0]
    assert result["has_intersection"] is False
    assert result["intersection"] is None
    assert result["reason"] == "DISJOINT_PRICE_BOUNDS"
    checks = result["boundary_checks"]
    assert checks["buyer_at_max"]["transfer_fen"] == 0
    assert checks["buyer_above_max"]["transfer_fen"] == 2
    assert checks["seller_at_min"]["bundles"][0]["transfer_fen"] == 2
    assert checks["seller_below_min"]["bundles"][0]["transfer_fen"] == 0


def test_zero_transfer_can_leave_a_range_of_valid_prices():
    result = evaluate(8, 7, [bundle([1], base_margin=1)], goal_fen=1)

    assert result["intersection"] == {"min_rate_fen": 0, "max_rate_fen": TONNE // 2 - 1}
    checks = result["boundary_checks"]
    assert checks["seller_below_min"] is None
    assert checks["seller_at_min"]["min_incremental_gain_fen"] == 0
    assert checks["seller_at_min"]["min_goal_slack_fen"] == 0
    assert checks["buyer_at_max"]["balance_fen"] == 1
    assert checks["buyer_above_max"]["balance_fen"] == 0


@pytest.mark.parametrize("budget_before_transfer", [0, -1])
def test_insufficient_buyer_budget_keeps_the_seller_bound(budget_before_transfer):
    result = evaluate(5 + budget_before_transfer, 5, [bundle([TONNE], base_margin=-2, extra=1)])

    assert result["buyer_max_rate_fen"] is None
    assert result["buyer_budget_slack_fen"] is None
    assert result["seller_min_rate_fen"] == 3
    assert result["has_intersection"] is False
    assert result["intersection"] is None
    assert result["reason"] == "INSUFFICIENT_BUYER_BUDGET"
    checks = result["boundary_checks"]
    assert checks["buyer_at_max"] is checks["buyer_above_max"] is None
    assert checks["buyer_at_zero"] == dict(rate_fen=0, transfer_fen=0, balance_fen=budget_before_transfer, passes=False)
    assert checks["seller_at_min"]["passes"] is True
    assert checks["seller_below_min"]["passes"] is False


def test_no_used_bundles_leaves_both_price_bounds_undefined():
    result = evaluate(5, 4, [])

    assert result["buyer_max_rate_fen"] is result["seller_min_rate_fen"] is None
    assert result["intersection"] is None
    assert result["has_intersection"] is False
    assert result["reason"] == "NO_BUNDLES"
    assert result["seller_tight_bundle_indices"] == []
    assert all(value is None for value in result["boundary_checks"].values())


def test_large_amounts_and_sparse_rounding_steps_are_exact():
    huge = 10**80
    result = evaluate(huge + 1, 0, [bundle([1], base_margin=-huge)])
    expected_min = huge * TONNE - TONNE // 2
    expected_max = huge * TONNE + TONNE // 2 - 1

    assert result["intersection"] == {"min_rate_fen": expected_min, "max_rate_fen": expected_max}
    checks = result["boundary_checks"]
    assert checks["buyer_above_max"]["transfer_fen"] == huge + 1
    assert checks["seller_below_min"]["bundles"][0]["margin_fen"] == -1


@pytest.mark.parametrize("goal_fen", [-1, 0, 4])
def test_bounds_match_a_direct_price_scan_on_tiny_examples(goal_fen):
    bundles = [bundle([TONNE // 4, TONNE // 2], -1, 1), bundle([2 * TONNE], 3, 2)]
    transfers = [
        [sum(floor(Fraction(rate * units, TONNE) + Fraction(1, 2)) for units in entry["units"])
         for entry in bundles]
        for rate in range(20)
    ]
    seller_rates = [rate for rate, amounts in enumerate(transfers) if all(
        paid >= entry["extra_fen"] and entry["base_margin_fen"] + paid - entry["extra_fen"] >= goal_fen
        for paid, entry in zip(amounts, bundles)
    )]
    for budget_fen in range(25):
        buyer_rates = [rate for rate, amounts in enumerate(transfers) if sum(amounts) <= budget_fen]
        acceptable = sorted(set(buyer_rates).intersection(seller_rates))
        result = evaluate(101 + budget_fen, 100, bundles, goal_fen=goal_fen)

        assert result["buyer_max_rate_fen"] == max(buyer_rates)
        assert result["seller_min_rate_fen"] == min(seller_rates)
        assert result["has_intersection"] is bool(acceptable)
        if acceptable:
            assert result["intersection"] == {"min_rate_fen": acceptable[0], "max_rate_fen": acceptable[-1]}
        else:
            assert result["intersection"] is None


@pytest.mark.parametrize(("sales", "cost", "bundles", "goal", "field"), [
    (True, 0, [], 0, "sales_fen"),
    (0, 0.0, [], 0, "buyer_cost_fen"),
    (0, 0, [], False, "goal_fen"),
    (0, 0, {}, 0, "bundles"),
    (0, 0, [None], 0, r"bundles\[0\]"),
    (0, 0, [bundle([])], 0, r"bundles\[0\]\.units"),
    (0, 0, [bundle([True])], 0, r"bundles\[0\]\.units"),
    (0, 0, [bundle([0])], 0, r"bundles\[0\]\.units"),
    (0, 0, [bundle([1], base_margin=0.5)], 0, "base_margin_fen"),
    (0, 0, [bundle([1], extra=-1)], 0, "extra_fen"),
])
def test_invalid_input_identifies_the_offending_field(sales, cost, bundles, goal, field):
    with pytest.raises(ValueError, match=field):
        evaluate(sales, cost, bundles, goal)
