"""Static whole-ticket capacity and accounting checks with invented values."""

import json

import pytest

from experiments.linyi_operations.ceilings import bounds


def vehicle(length, *, width=1600, door=1400, payload=1_000_000):
    return dict(mm=(length, width, 2000), door_mm=(door, 1800), payload_g=payload,
                limit_mm3=5_000_000_000)


def ticket(key, lengths, *, lane="L1", stop="S1", family="PALLET", kind="AUTO", width=1000):
    units = [
        dict(id=f"private-unit-{key}-{ix}", mm=(length, width, 800), grossG=2000, carrier=family)
        for ix, length in enumerate(lengths, start=1)
    ]
    return dict(id=f"private-order-{key}", lane=lane, stop=stop, kind=kind, pieces=1,
                units=units, weightG=1000, declaredMm3=1_000_000)


def test_registered_and_modeled_finance_respects_each_partition():
    rows = [
        ticket("A", [1000]), ticket("B", [1000], family="BAG"),
        ticket("C", [1000], lane="L2", stop="S2"),
        ticket("H", [], lane="L2", stop="S3", kind="HOLD"),
    ]
    fees = {
        row["id"]: dict(freightFen=freight, netFreightFen=net,
                        settledLineFen=settled, reportedTicketFen=gross)
        for row, (freight, net, settled, gross) in zip(
            rows, [(220_000, 100_000, 11, -7), (180_000, None, 12, 25),
                   (200_000, 100_000, 13, None), (400_000, 10, 14, 19)], strict=True)
    }
    report = bounds(rows, fees, {"9.6米": vehicle(2350)})
    registered = report["registered"]
    assert "by_point_family" not in registered
    assert [registered[k]["minimum_vehicles"] for k in ("network", "by_line", "by_point")] == [1, 2, 3]
    assert registered["network"]["groups"][0]["impossible_whole_tickets"] is None

    modeled = report["with_units"]
    partitions = [modeled[key] for key in ("network", "by_line", "by_point", "by_point_family")]
    assert [part["minimum_vehicles"] for part in partitions] == [2, 2, 2, 3]
    freight = [part["finance"]["freightFen"] for part in partitions]
    assert [item["max_vehicles_at_zero_quote"] for item in freight] == [2, 1, 1, 0]
    assert [item["min_additional_amount_fen"] for item in freight] == [0, 100_000, 100_000, 300_000]
    assert [item["groups_short_at_zero_quote"] for item in freight] == [0, 1, 1, 3]
    points = modeled["by_point"]
    net = points["finance"]["netFreightFen"]
    assert net["min_additional_amount_fen"] is None
    assert net["max_vehicles_at_zero_quote"] is None
    assert net["known_computable_min_additional_amount_fen"] == 200_000
    assert points["groups"][0]["finance"]["netFreightFen"]["total_fen"] is None
    assert points["groups"][0]["reported_ticket_gross"]["total_fen"] == 18
    assert points["groups"][0]["finance"]["settledLineFen"]["total_fen"] == 23
    assert report["basis"]["settledLineFen"].endswith("非收入")
    rendered = json.dumps(report)
    assert "private-order-" not in rendered and "private-unit-" not in rendered


def test_layers_relax_row_length_and_retain_whole_ticket_unit_and_door_limits():
    vehicles = {"short": vehicle(2300), "long": vehicle(2350, door=1450)}
    split_row = ticket("row", [1000, 1000])
    report = bounds([split_row], {}, vehicles)
    short = report["single_row_by_vehicle"]["short"]["network"]["groups"][0]
    long = report["single_row_by_vehicle"]["long"]["network"]["groups"][0]
    two_layer = report["two_layers_by_vehicle"]["short"]["network"]["groups"][0]
    assert (short["capacity_lower_bound"], short["minimum_vehicles"], short["impossible_whole_tickets"]) == (2, None, 1)
    assert short["impossibility_reasons"] == {"row_mm": 1}
    assert (long["minimum_vehicles"], long["capacity_components"]["row_mm"]) == (1, 1)
    assert (two_layer["minimum_vehicles"], two_layer["capacity_components"]["row_mm"]) == (1, 1)
    oversized = [
        ticket("count", [1] * 8), ticket("length", [2100]),
        ticket("door", [300], width=1451),
    ]
    report = bounds(oversized, {}, vehicles)
    two_layer = report["two_layers_by_vehicle"]["long"]["network"]["groups"][0]
    assert report["parameters"]["max_units"] == 7
    assert two_layer["impossible_whole_tickets"] == 3
    assert two_layer["impossibility_reasons"] == {"units": 1, "unit_length": 1, "unit_width_or_door": 1}
    assert two_layer["minimum_vehicles"] is None
    assert two_layer["finance"]["freightFen"]["min_additional_amount_fen"] is None


def test_mixed_fleet_requires_one_vehicle_to_fit_the_whole_ticket():
    heavy_wide = ticket("envelope", [1000], width=1450)
    vehicles = {
        "wide_low_payload": vehicle(2400, door=1500, payload=1000),
        "narrow_high_payload": vehicle(2400, door=1400, payload=5000),
    }
    result = bounds([heavy_wide], {}, vehicles)
    network = result["with_units"]["network"]
    assert network["capacity_lower_bound"] == 1
    assert network["minimum_vehicles"] is None
    assert network["groups"][0]["impossible_whole_tickets"] == 1


def test_empty_groups_and_missing_ticket_amounts_remain_distinct():
    rows = [ticket("missing", [], kind="HOLD")]
    report = bounds(rows, {}, {"only": vehicle(2500)})
    assert report["with_units"]["network"]["minimum_vehicles"] == 0
    assert report["with_units"]["by_line"]["groups"] == []
    withheld = report["registered"]["network"]["groups"][0]["finance"]["freightFen"]
    assert withheld["missing_orders"] == 1 and withheld["total_fen"] is None
    assert withheld["min_additional_amount_fen"] is None
    with pytest.raises(ValueError, match="duplicate ticket"):
        bounds(rows * 2, {}, {"only": vehicle(2500)})
