from copy import deepcopy

import pytest

from experiments.linyi_calibration import corridor, guard, terminal


def arrival(day, second, base):
    return dict(day=day, arrival_s=day * corridor.DAY + second, base=base)


def test_template_repeats_keep_arrivals_and_reset_each_day():
    bills = [dict(id="A"), dict(id="B")]
    stream = [
        arrival(0, 5, "B"),
        arrival(0, 5, "A"),
        arrival(1, 1, "A"),
        arrival(1, 2, "A"),
        arrival(1, 3, "B"),
        arrival(1, 4, "A"),
        arrival(2, 1, "A"),
        arrival(2, 2, "B"),
        arrival(2, 3, "B"),
    ]
    mapped = list(corridor.unique(stream, bills))
    assert [timestamp for timestamp, _ in mapped] == [row["arrival_s"] for row in stream]
    assert [index for _, index in mapped] == [1, 0, 0, 2, 1, 2, 0, 1, 3]


@pytest.mark.parametrize(
    "stream, message",
    [
        ([arrival(0, 1, "A"), arrival(0, 2, "A")], "exactly one copy"),
        ([arrival(0, 1, "A"), arrival(1, 2, "A"), arrival(1, 1, "A")], "stream order"),
        ([arrival(0, 1, "A"), dict(arrival(1, 1, "A"), day=2)], "stream order"),
    ],
)
def test_template_stream_rejects_duplicate_baseline_or_bad_chronology(stream, message):
    with pytest.raises(ValueError, match=message):
        list(corridor.unique(stream, [dict(id="A")]))


@pytest.mark.parametrize("door_width, impossible", [(1150, False), (1148, True)])
def test_mandatory_area_bound_uses_only_indispensable_bulk_tickets(door_width, impossible):
    truck = dict(mm=[800, 1150, 1000], door_mm=[door_width, 1000],
                 cost_fen=1000, payload_g=10000, limit_mm3=500000000)
    need = truck["cost_fen"] + guard.DESIGN["target_fen"]
    unit = dict(mm=[500, 500, 200], grossG=1000)
    bills = [
        dict(lane="A", bulk=True, netFreightFen=need - 10, units=[unit]),
        dict(lane="A", bulk=True, netFreightFen=10, units=[unit]),
        dict(lane="A", bulk=True, netFreightFen=1, units=[unit]),
        dict(lane="B", bulk=True, netFreightFen=need - 1, units=[unit]),
        dict(lane="B", bulk=False, netFreightFen=need, units=[unit]),
    ]
    result = guard.necessary(bills, truck)
    assert result["requiredRevenueFen"] == need
    assert result["lanes"] == 2
    assert result["belowTotal"] == 1
    assert result["areaLimit"] == (605000 if door_width == 1150 else 603900)
    assert result["mandatorySets"] == [
        dict(below=False, required=2, units=2, area=605000,
             grossG=2000, cube=100000000, impossible=impossible)
    ]
    assert result["excluded"] == 1 + impossible
    assert result["allExcluded"] is impossible


@pytest.fixture
def shipment():
    truck = dict(mm=[4000, 1200, 1200], door_mm=[1200, 1200],
                 payload_g=10000, limit_mm3=1000000000)
    bills = []
    placements = []
    for ticket, stop, contents in [
        ("10", "P03", [(400, 3500, 50)]),
        ("11", "P02", [(300, 2300, 40)]),
        ("12", "P01", [(100, 1400, 20)]),
        ("13", "P01", [(100, 1000, 30), (100, 600, 40)]),
    ]:
        units = []
        for i, (mass, x, work) in enumerate(contents, start=1):
            mm = [200, 400, 300]
            units.append(dict(id=f"unit-{i}", mm=mm, grossG=mass, liftMm=50,
                              first=i, last=i, pieces=1))
            placements.append(dict(order_id=ticket, unit_id=f"{ticket}:{i}", mm=mm.copy(),
                                   x_mm=x, y_mm=400, z_mm=0, mass_g=mass, load_s=work))
        bills.append(dict(id=ticket, stop=stop, lane="A", units=units, pieces=len(units)))
    return bills, dict(placements=placements), truck


def test_whole_tickets_unload_in_reverse_using_original_coordinates(shipment):
    bills, layout, truck = shipment
    original = deepcopy(layout)
    legs = terminal.validate_legs(bills, layout, truck)

    assert [leg["stop"] for leg in legs] == ["P01", "P02", "P03"]
    assert [leg["drop"] for leg in legs] == [[13, 12], [11], [10]]
    assert [leg["beforeUnits"] for leg in legs] == [5, 2, 1]
    assert [leg["aboardG"] for leg in legs] == [1000, 700, 400]
    assert [leg["projection"]["xMm"] for leg in legs] == pytest.approx(
        [2490, (400 * 3600 + 300 * 2400) / 700, 3600]
    )
    assert [leg["projection"]["yMm"] for leg in legs] == [600, 600, 600]
    assert [leg["projection"]["centered"] for leg in legs] == [True, True, False]
    assert layout == original


@pytest.mark.parametrize(
    "tamper, message",
    [
        ("stop order", "stop order"),
        ("placement order", "unit identity"),
        ("duplicate unit", "unit identity"),
        ("partial ticket", "placement count"),
        ("rotate fixed unit", "unit identity"),
    ],
)
def test_validate_legs_rejects_tampered_loading_witness(shipment, tamper, message):
    bills, layout, truck = shipment
    placed = layout["placements"]
    if tamper == "stop order":
        bills.reverse()
    elif tamper == "placement order":
        placed[-2], placed[-1] = placed[-1], placed[-2]
    elif tamper == "duplicate unit":
        placed[-1] = deepcopy(placed[-2])
    elif tamper == "partial ticket":
        placed.pop()
    elif tamper == "rotate fixed unit":
        placed[-1]["mm"] = [400, 200, 300]
    with pytest.raises(ValueError, match=message):
        terminal.validate_legs(bills, layout, truck)


@pytest.fixture
def receipt(shipment):
    bills, layout, truck = shipment
    layout["placements"][0]["x_mm"] = 3000
    legs = terminal.validate_legs(bills, layout, truck)
    assert all(leg["projection"]["centered"] for leg in legs)
    trip = dict(exit=1000, load_plan=layout, legs=legs)
    roads = {
        "P01": dict(seconds=100, pairs=2),
        "P02": dict(seconds=200, pairs=3),
        "P03": dict(seconds=1800, pairs=4),
    }
    policy = dict(labor_fen_per_person_hour=3600, vehicle_wait_fen_per_truck_hour=6000)
    return trip, roads, policy


def test_terminal_receipts_apply_dwell_travel_and_mass_weighted_fees(receipt):
    trip, roads, policy = receipt
    booked = terminal.complete([trip], roads, policy, link=60)
    legs = trip["legs"]

    assert [leg["baseProxy"] for leg in legs] == [1100, 1200, 2800]
    assert [leg["arrivalProxy"] for leg in legs] == [1100, 1665, 2800]
    assert [leg["serviceS"] for leg in legs] == [505, 455, 465]
    assert [leg["complete"] for leg in legs] == [1605, 2120, 3265]
    assert [leg["dropUnits"] for leg in legs] == [3, 1, 1]
    assert [leg["remainingUnits"] for leg in legs] == [2, 1, 0]
    assert booked == {
        13: dict(complete=1605, unloadFen=673, stopFen=561),
        12: dict(complete=1605, unloadFen=337, stopFen=281),
        11: dict(complete=2120, unloadFen=910, stopFen=759),
        10: dict(complete=3265, unloadFen=930, stopFen=775),
    }
    for fee in ("unloadFen", "stopFen"):
        assert sum(row[fee] for row in booked.values()) == sum(leg[fee] for leg in legs)


def test_terminal_receipts_reject_out_of_order_or_duplicate_unloading(receipt):
    trip, roads, policy = receipt
    out_of_order = dict(trip, legs=list(reversed(trip["legs"])))
    with pytest.raises(ValueError, match="unload accessibility"):
        terminal.complete([out_of_order], roads, policy)
    with pytest.raises(ValueError, match="duplicate unloading"):
        terminal.complete([trip, deepcopy(trip)], roads, policy)
