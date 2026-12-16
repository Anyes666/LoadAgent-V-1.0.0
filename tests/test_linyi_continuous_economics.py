"""连续到货的整数分台账与候选报价使用合成票。"""

import pytest

from experiments.linyi_continuous.economics import ledger, policy, quote


def order(key, *, net=400_000, declared=480_000, path="ORDINARY", **fields):
    return dict({
        "id": key, "path": path, "units": [], "netFreightFen": net, "freightFen": declared,
        "arrival_s": 0, "scan_s": 100, "deadline_s": 172_900, "ready_s": None,
        "exit_s": None, "handed_s": None, "trip": None, "wait_s": 0,
        "intake_people_s": 14, "prep_people_s": 0,
    }, **fields)


def trip(key, orders, truck, *, exit_s=172_900, wait_s=0):
    return dict(id=key, orders=orders, truck=truck, plan=dict(load_s=80), wait_s=wait_s,
                call_s=5_000, exit_s=exit_s)


def test_quote_distinguishes_gross_target_from_contribution_and_ignores_realized_timing():
    truck = dict(source="CONTRACT", cost_fen=100_000)
    units = [dict(carrier="TOTE", first=1, last=3), dict(carrier="PALLET")]
    ticket = order("A", units=units, prep_people_s=27)
    view = quote([ticket], truck, {"load_s": 80})
    assert view["gross_fen"] == view["gross_target_fen"] == 300_000
    assert view["gross_target_met"] is True
    assert view["declared_gross_fen"] == 380_000
    assert view["costs_fen"]["packing"] == 5_000
    assert view["contribution_fen"] == 300_000 - (14 + 27 + 80 + 90 + 5_000)
    ticket.update(exit_s=172_901, handed_s=170_000, wait_s=9_999, trip="any")
    assert quote([ticket], truck, {"load_s": 80}) == view
    expensive = order("A", intake_people_s=300_001)
    high_labor = quote([expensive], truck, {"load_s": 80})
    assert high_labor["gross_target_met"] is True
    assert high_labor["contribution_positive"] is False
    assert quote([order("A", net=399_999)], truck, {"load_s": 80})["gross_target_met"] is False


def test_external_slot_charges_the_buyer_and_never_reports_carrier_margin():
    truck = dict(source="SLOT", cost_fen=999_999, slot_cost_fen=10_000)
    ticket = order("S", net=10_001, declared=12_500, path="SPECIAL",
                   units=[dict(carrier="RACK")], trip="slot", exit_s=172_901)
    q = quote([ticket], truck, {"load_s": 80})
    assert q["buyer_freight_balance_fen"] == 1
    assert q["gross_fen"] is q["gross_target_met"] is q["actual_carrier_gross_fen"] is None
    assert q["contribution_positive"] is False
    result = ledger([ticket], [trip("slot", ["S"], truck, exit_s=172_901)])
    assert result["costs_fen"]["transport"] == 0
    assert result["costs_fen"]["external_slot"] == 10_000
    assert result["costs_fen"]["packing"] == 2_000
    assert result["net_freight_proxy_fen"] == 10_001
    assert result["penalty_sensitivity"]["p_coefficient"] == 1


def test_full_ledger_tracks_direct_costs_and_separates_handover_from_dispatch():
    shipped = order("A", units=[dict(carrier="LOOSE")], prep_people_s=10,
                    trip="own", exit_s=172_900, wait_s=19)
    handover = order("B", path="EXTERNAL", handed_s=172_901, intake_people_s=11)
    isolated = order("C", path="BLOCKED", deadline_s=None, intake_people_s=17)
    backlog = order("D", path="ORDINARY", ready_s=1000, prep_people_s=15,
                    units=[dict(carrier="SKID")], intake_people_s=19)
    fallback = order("E", path="SPECIAL", handed_s=172_800)
    truck = dict(source="HIRED", cost_fen=100_000)
    result = ledger([shipped, handover, isolated, backlog, fallback],
                    [trip("own", ["A"], truck, wait_s=90)], as_of_s=200_000)
    assert result["counts"] == {
        "total": 5, "dispatched": 1, "trips": 1, "CARRIER_DISPATCH": 1,
        "HANDOVER": 2, "ISOLATED": 1, "NOT_DISPATCHED": 1,
    }
    assert result["net_freight_proxy_fen"] == 400_000
    assert result["declared_total_proxy_fen"] == 480_000
    assert result["registered_net_freight_fen"] == 2_000_000
    assert result["registered_declared_total_fen"] == 2_400_000
    non_departed = result["not_dispatched_costs_fen"]
    assert non_departed["intake_labor"] == 11 + 17 + 19 + 14
    assert non_departed["preparation_labor"] == 15
    assert non_departed["external_handover"] == 4_000
    assert non_departed["packing"] == 3_500
    assert result["costs_fen"]["freight_wait"] == 2
    assert result["costs_fen"]["vehicle_wait"] == 150
    assert result["listed_cost_fen"] == result["trips"][0]["listed_cost_fen"] + sum(non_departed.values())
    assert result["contribution_fen"] == 400_000 - result["listed_cost_fen"]
    assert result["declared_contribution_fen"] == 480_000 - result["listed_cost_fen"]
    assert result["penalty_sensitivity"] == dict(
        actual_fen=None, p_coefficient=0, u_coefficient=2, unknown_timing_count=1,
        formula="contribution_fen - p_coefficient * P - u_coefficient * U",
    )
    assert all(value is None for value in policy()["actual_fen"].values())


def test_missing_inputs_and_unshipped_backlog_without_evaluation_time_remain_visible():
    shipped = order("A", trip="own", exit_s=172_900, wait_s=None)
    backlog = order("B", intake_people_s=None, prep_people_s=14)
    result = ledger([shipped, backlog], [trip("own", ["A"], dict(source="CONTRACT", cost_fen=0), wait_s=None)])
    assert result["missing_order_counts"] == {"wait_s": 1, "intake_people_s": 1, "packing_before_ready": 1}
    assert result["missing_trip_counts"] == {"wait_s": 1}
    assert result["penalty_sensitivity"]["unknown_timing_count"] == 1


def test_rejects_duplicate_missing_or_conflicting_dispatch_membership():
    truck = dict(source="HIRED", cost_fen=300)
    shipped = order("A", trip="own", exit_s=172_900)
    with pytest.raises(ValueError):
        ledger([shipped], [trip("own", ["A", "A"], truck)])
    with pytest.raises(ValueError):
        ledger([shipped], [])
    with pytest.raises(ValueError):
        ledger([dict(shipped, handed_s=100)], [trip("own", ["A"], truck)])
    with pytest.raises(ValueError):
        ledger([dict(shipped, path="BLOCKED")], [trip("own", ["A"], truck)])
