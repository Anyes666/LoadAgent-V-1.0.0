import json

import pytest

from experiments.linyi_calibration.frontier import bound


def truck(model="A", *, source="CONTRACT", mm=(10, 10, 10), payload=10, cost=20_000):
    return dict(model=model, source=source, mm=list(mm), payload_g=payload,
                limit_mm3=mm[0] * mm[1] * mm[2], cost_fen=cost, quantity=1)


def order(*, lane="private-lane", stop="private-stop", weight=3, declared=8, pieces=1,
          fees=(350_000, 350_000), units=None):
    return dict(lane=lane, stop=stop, pieces=pieces, weightG=weight, declaredMm3=declared,
                netFreightFen=fees[0], freightFen=fees[1],
                units=[dict(mm=[2, 2, 2], grossG=weight)] if units is None else units)


def cell(report, scenario="handlingUnits", level="network", model=None):
    level_results = report["scenarios"][scenario][level]
    if model is None:
        return level_results["mixedFleet"]
    return level_results["singleVehicleTypes"][model]


def test_groups_and_revenue_are_aggregated_without_group_labels():
    rows = [order(fees=(650_000, 650_000)), order(stop="hidden-stop", fees=(0, 320_000)),
            order(lane="hidden-lane")]
    report = bound(rows, [truck()])
    assert [cell(report, level=key)["minimumVehicles"] for key in ("byStop", "byLane", "network")] == [3, 2, 1]
    by_stop = cell(report, level="byStop")
    assert by_stop["groupCount"] == 3
    assert by_stop["minimumCostFen"] == 60_000
    net = by_stop["revenueModes"]["netFreightFen"]
    assert net["minimumRevenueShortfallWithoutCostFen"] == 300_000
    assert net["minimumRevenueShortfallWithScenarioCostFen"] == 320_000
    assert net["pooledRevenueShortfallWithScenarioCostFen"] == 0
    assert net["withoutCostStatus"] == "INFEASIBLE"
    assert by_stop["revenueModes"]["freightFen"]["withScenarioCostStatus"] == "NOT_RULED_OUT"
    assert "hidden" not in json.dumps(report) and "private" not in json.dumps(report)


def test_mixed_cost_uses_unit_rate_without_assuming_large_vehicle_quote_for_every_trip():
    rows = [order(weight=5) for _ in range(3)]
    report = bound(rows, [truck("Small", payload=2, cost=10), truck("Big", cost=30),
                          truck("Big", source="HIRED", cost=33), truck("Slot", source="SLOT", cost=0)])
    mixed = cell(report)
    assert mixed["minimumVehicles"] == 2
    assert mixed["minimumCostFen"] == 45
    assert mixed["minimumRevenueWithScenarioCostFen"] == 600_045
    assert cell(report, model="Big")["minimumCostFen"] == 60
    assert cell(report, model="Small")["capacityStatus"] == "INFEASIBLE"
    assert set(report["scenarios"]["handlingUnits"]["network"]["singleVehicleTypes"]) == {"Small", "Big"}


def test_axis_exclusion_bounds_are_combined_by_maximum_not_sum():
    a = order(weight=6, units=[dict(mm=[1, 1, 1], grossG=6)])
    b = order(weight=1, units=[dict(mm=[6, 9, 1], grossG=1)])
    compatible = cell(bound([a, b], [truck()]))
    assert compatible["minimumVehiclesByMutualExclusion"] == dict(weightG=1, volumeMm3=0, floorMm2=1)
    assert compatible["minimumVehicles"] == 1
    assert compatible["minimumCostFen"] == 20_000
    heavy = cell(bound([a, a, a], [truck()]))
    assert heavy["minimumVehiclesByCapacity"]["weightG"] == 2
    assert heavy["minimumVehiclesByMutualExclusion"]["weightG"] == 3
    assert heavy["minimumVehicles"] == 3


def test_no_single_vehicle_passes_all_axes_even_if_each_mixed_maximum_is_large_enough():
    rows = [order(weight=6, declared=9, pieces=4, units=[dict(mm=[1, 2, 3], grossG=6)])]
    fleet = [truck("Heavy", mm=(2, 2, 2)), truck("Roomy", payload=5),
             truck("Slot", source="SLOT", payload=100, cost=0)]
    report = bound(rows, fleet)
    for scenario in ("handlingUnits", "declaredOnly"):
        mixed = cell(report, scenario=scenario)
        assert mixed["minimumVehicles"] == 1
        assert mixed["minimumCostFen"] == 20_000
        assert mixed["oversizedOrders"] == 1
        assert mixed["oversizedPieces"] == 4
        assert mixed["maxServiceableOrders"] == mixed["maxServiceablePieces"] == 0
        assert mixed["capacityStatus"] == "INFEASIBLE"
        assert mixed["revenueModes"]["freightFen"]["withoutCostStatus"] == "INFEASIBLE"


def test_declared_only_does_not_charge_for_handling_area_or_container_height():
    rows = [order(units=[dict(mm=[1, 1, 11], grossG=3)])]
    report = bound(rows, [truck()])
    assert cell(report)["capacityStatus"] == "INFEASIBLE"
    assert cell(report, scenario="declaredOnly")["capacityStatus"] == "NOT_RULED_OUT"
    rows = [order(units=[dict(mm=[11, 1, 1], grossG=3)])]
    assert cell(bound(rows, [truck()]))["capacityStatus"] == "NOT_RULED_OUT"  # 45° 时可落入正方形。


def test_integer_rounding_zero_cost_and_empty_inputs():
    maximum = 2**60
    rows = [order(weight=maximum), order(weight=1, fees=(0, 0))]
    fleet = [truck(payload=maximum, cost=0)]
    result = cell(bound(rows, fleet))
    assert result["minimumVehicles"] == 2
    assert result["minimumCostFen"] == 0
    assert result["minimumRevenueWithScenarioCostFen"] == 600_000
    empty = cell(bound([], fleet))
    assert empty["minimumVehicles"] == empty["minimumCostFen"] == empty["groupCount"] == 0
    assert empty["revenueModes"]["freightFen"]["withoutCostStatus"] == "NOT_RULED_OUT"
    with pytest.raises(ValueError, match="rows.weightG"):
        bound([order(weight=True)], fleet)
    with pytest.raises(ValueError, match="fleet"):
        bound(rows, [truck(source="SLOT")])
