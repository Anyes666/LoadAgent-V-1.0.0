"""Synthetic boundary checks for the LY-MODE sensitivity certificates."""

from fractions import Fraction
from math import floor

import pytest

from experiments.linyi_modes import bound, failures, inventory, tariff, witness
from experiments.linyi_modes.mirror import mirror
from experiments.linyi_modes.shared import BILL, DELAY, GOAL


def test_inventory_releases_before_new_stock_in_the_same_second():
    tickets = [
        dict(handover=14399, exit=14400, cutoff=14400, book=[9, 3, 1]),
        dict(handover=14400, exit=None, book=None),
    ]
    raw = [[0, 0, 0, 3, 9], [0, 0, 0, 4, 7]]
    upstream = {"zones": {"EXTERNAL": {"limit": [9, 4, 1]}}, "hand": {"limit": [9, 4, 1]}}

    result = inventory.inspect(tickets, [], raw, upstream, end=14410)

    assert result["outside"] == dict(
        limit=[9, 4, 1], peak=[9, 4, 1], when=[14399, 14400, 14399],
        firstOver=None, overSeconds=0, integrals=[79, 43, 11], needs=[0, 0, 0], passes=True,
    )
    assert result["stockAtClose"] == [7, 4, 1]
    assert result["originalSlots"]["windows"] == 2
    assert result["bookedCuts"]["windows"] == 1
    assert result["capacityPass"] is True


def test_inventory_counts_overflow_by_elapsed_seconds_and_checks_its_balance():
    result = inventory.sweep(
        {3: [4, 9, 1], 7: [-1, 0, 0], 8: [-3, -9, -1], 12: [0, 0, 0]},
        [3, 9, 1],
        end=12,
    )
    assert result["firstOver"] == 3
    assert result["overSeconds"] == 4
    assert result["needs"] == [1, 0, 0]
    assert result["integrals"] == [19, 45, 5]
    assert result["passes"] is False
    with pytest.raises(ValueError, match="terminal stock accounting"):
        inventory.sweep({3: [4, 9, 1], 12: [0, 0, 0]}, [3, 9, 1], end=12)


def truck(payload, cube, fee):
    return dict(payload_g=payload, limit_mm3=cube, cost_fen=fee)


def booked(i, start, stop, qty=(2, 2, 1)):
    return dict(i=i, handover=start, limit=stop, book=qty)


def test_window_certificate_allows_a_single_cut_at_touching_endpoints():
    rows = [booked(2, 21, 30), booked(1, 10, 20), booked(0, 0, 10)]
    fleet = [truck(10, 10, 4)]

    result = bound.witness(rows, fleet)

    assert result["witness"] == [[0, 0, 10, 4], [2, 21, 30, 4]]
    assert result["trips"] == 2
    assert result["byWindow"] == [8, 8 + 2 * GOAL]
    assert result["byCapacity"] == [4, 4 + GOAL]
    assert result["minimum"] == result["byWindow"]


def test_window_finds_cheapest_vehicle_fitting_both_axes():
    result = bound.witness(
        [booked(0, 0, 0, qty=(10, 10, 1))],
        [truck(9, 20, 1), truck(20, 9, 2), truck(10, 10, 7)],
    )
    assert result["witness"] == [[0, 0, 0, 7]]
    assert result["minimum"] == [7, 7 + GOAL]


def test_unfit_ticket_is_detected_even_inside_an_existing_witness_window():
    with pytest.raises(ValueError, match="no admissible truck exists"):
        bound.witness(
            [booked(0, 0, 10), booked(1, 10, 20, qty=(10, 10, 1))],
            [truck(9, 20, 1), truck(20, 9, 2)],
        )


def test_relaxing_iso_grouping_uses_each_budget_without_adding_capacity_twice():
    rows = [
        dict(booked(0, 0, 10), status=1, point="P", lane="L", channel="ISO", risk="R1"),
        dict(booked(1, 10, 20), status=1, point="P", lane="L", channel="ISO", risk="R2"),
    ]

    summary, proof = bound.lower_bounds(rows, [truck(10, 10, 4)], fixed=3, optimistic=6)

    assert summary["bothBudgetsRequireOneFen"] is True
    assert proof["stop_service"].keys() == {"P/R1", "P/R2"}
    assert summary["groups"]["stop_service"] == dict(
        groups=2, trips=2, independent=2, fee=8, withGoal=8 + 2 * GOAL,
        unmet=2, unmetGoal=2 + 2 * GOAL, feeVsNetBudget=5, goalVsNetBudget=5 + 2 * GOAL,
    )
    for relaxed in ("stop", "lane", "all"):
        assert summary["groups"][relaxed] == dict(
            groups=1, trips=1, independent=1, fee=4, withGoal=4 + GOAL,
            unmet=0, unmetGoal=GOAL - 2, feeVsNetBudget=1, goalVsNetBudget=1 + GOAL,
        )


@pytest.mark.parametrize("room", [0, 9, 10, 12, 13, 14, 15, 17, 22])
def test_nonlinear_ticket_purchase_floor_matches_direct_cent_scan(room):
    bundles = [
        dict(units=[BILL // 2, BILL // 2], extra_fen=3),
        dict(units=[BILL], extra_fen=6),
    ]
    plain_charges = [
        [sum(floor(Fraction(rate * units, BILL) + Fraction(1, 2)) for units in bundle["units"])
         for bundle in bundles]
        for rate in range(30)
    ]
    protected_payments = [
        sum(max(amount, bundle["extra_fen"]) for amount, bundle in zip(charges, bundles, strict=True))
        for charges in plain_charges
    ]
    ordinary_limit = max(
        (rate for rate, charges in enumerate(plain_charges) if sum(charges) < room), default=None,
    )
    protected_limit = max(
        (rate for rate, payment in enumerate(protected_payments) if payment < room), default=None,
    )

    actual = tariff.break_even(sales=40 + room, cost=40, bundles=bundles, high=ordinary_limit)

    if protected_limit is None:
        assert actual is None
    else:
        assert actual == dict(
            maxRate=protected_limit,
            netAt=room - protected_payments[protected_limit],
            netAbove=room - protected_payments[protected_limit + 1],
        )


@pytest.mark.parametrize("room", [7, 8, 9, 12, 13, 14, 15, 20])
def test_common_vehicle_floor_matches_direct_cent_scan(room):
    buses = [dict(purchase=2, extra=6), dict(purchase=6, extra=5)]
    payments = [sum(max(bus["purchase"], floor_fen) for bus in buses) for floor_fen in range(25)]
    seller_floor = next(floor_fen for floor_fen in range(25) if all(
        max(bus["purchase"], floor_fen) >= bus["extra"] for bus in buses
    ))
    buyer_limit = max((rate for rate, payment in enumerate(payments) if payment < room), default=None)

    actual = tariff.common_floor(buses, room)

    assert actual["sellerMinimum"] == seller_floor
    assert actual["netAtMinimum"] == room - payments[seller_floor]
    assert actual["buyerMaximum"] == buyer_limit
    assert actual["intersects"] is (buyer_limit is not None and buyer_limit >= seller_floor)
    if buyer_limit is not None:
        assert actual["netAtBuyerMaximum"] == room - payments[buyer_limit] > 0
        assert actual["netAboveMaximum"] == room - payments[buyer_limit + 1] <= 0


def test_missed_booking_links_same_second_duplicates_to_the_actual_queue_blocker():
    cut = 100
    raw = [
        [cut, cut + DELAY, 0, 6, 5, 6],
        [cut, cut + DELAY, 0, 5, 4, 6],
        [cut, cut + DELAY, 0, 5, 4, 6],
    ]
    cap = [10, 9, 3, 10, 0]
    model = dict(
        layers={"DEV": raw}, calendars={"paired": [[cut, 0], [cut + 1, 0]]},
        caps=[cap], end=cut + DELAY + 2, delay=DELAY, dock=5,
    )
    result, _ = mirror(model, dict(arm="DEV", calendar="paired"))
    orders = [
        dict(i=i, base=0 if i == 0 else 1, arrival=cut, pool=0, day=0, risk="ordinary", status=event[0])
        for i, event in enumerate(result["events"])
    ]
    buses = [dict(bus=0, cap=cap, load=[6, 5, 1, 6, 0])]

    summary, missed = failures.explain(model, raw, orders, buses, [{"key": "POOL"}], result)

    assert summary == dict(
        missed=2, sameSecondCopies=2, byRisk={"ordinary": 2},
        demandCopyGroups=1, allTicketsInDuplicateGroups=2,
        binding={"weight": 2, "work": 2}, affectedPools=1,
    )
    assert [row["i"] for row in missed] == [1, 2]
    assert [row["copies"] for row in missed] == [2, 2]
    assert all(len(row["eligible"]) == 1 for row in missed)
    assert missed[1]["eligible"][0] == dict(
        bus=0, cut=cut, blocked=1, remaining=[4, 4, 2, 4, 0],
        request=[5, 4, 1, 6, 0], why=["weight", "work"], sameTemplate=True,
    )
    with pytest.raises(ValueError, match="unexplained stop"):
        failures.explain(model, raw, orders, buses, [{"key": "POOL"}], dict(result, blocks=[2, -1]))
    with pytest.raises(ValueError, match="missing eligible bus in FIFO trace"):
        failures.explain(model, raw, orders, [], [{"key": "POOL"}], result)
    rejected = [*orders[:2], dict(orders[2], status=5)]
    with pytest.raises(ValueError, match="only FIFO timeout failures are supported"):
        failures.explain(model, raw, rejected, buses, [{"key": "POOL"}], result)


@pytest.mark.parametrize(("offer_counts", "peak", "day", "sufficient"), [
    ([(10, 2), (20, 2), (86400, 2)], 2, 4, True),
    ([(10, 3), (20, 1)], 3, 4, False),
    ([(10, 2), (20, 2), (86399, 1), (86400, 1)], 2, 5, False),
])
def test_purchase_rights_require_both_per_wave_and_calendar_day_limits(offer_counts, peak, day, sufficient):
    offers = [[cut, 0] for cut, count in offer_counts for _ in range(count)]

    result = witness.contract(offers, [dict(quota=2)], {"slotsPerDay": {"reserve": 4}})

    assert result["waveLimit"] == 2
    assert result["dayLimit"] == 4
    assert result["maxCut"] == peak
    assert result["maxDay"] == day
    assert result["fixedPoolSufficient"] is True
    assert result["volumeRightsSufficient"] is sufficient
    assert result["verifiedSupply"] is None


def test_transferable_rights_can_cover_total_while_pool_quota_is_short():
    result = witness.contract(
        [[100, 0], [100, 0], [100, 0], [200, 0], [200, 1], [86400, 1]],
        [dict(quota=1), dict(quota=1)],
        {"slotsPerDay": {"reserve": 6}},
    )

    assert result["volumeRightsSufficient"] is True
    assert result["fixedPoolSufficient"] is False
    assert result["overPool"] == result["overPoolWindows"] == 1
    assert result["uncalledDays"] == 6


def test_zero_calls_have_zero_peak_and_no_active_day_rights():
    result = witness.contract([], [], {"slotsPerDay": {"reserve": 6}})

    assert result["used"] == result["dayCount"] == result["cutoffCount"] == 0
    assert result["maxCut"] == result["maxDay"] == result["uncalledDays"] == 0
    assert result["fixedPoolSufficient"] is True
    assert result["volumeRightsSufficient"] is True
    assert result["verifiedSupply"] is None
