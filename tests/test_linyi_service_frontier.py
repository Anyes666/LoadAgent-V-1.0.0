"""LY-SVC-1.0 整组数量界限的合成检查。"""

import json

import pytest

from experiments.linyi_service.frontier import quantity_bound


TRUCK = dict(mm=[1300, 1200, 1200], door_mm=[1100, 1100], payload_g=100, limit_mm3=100_000_000)
QUOTES = dict(zero=0, low=120000, mid=730000, high=1350000)


def _bill(key, point, side, *, mass=20, volume=1_000_000, unit=None):
    return dict(id=key, lane=f"lane-{side}", stop=point, side=side, weightG=mass,
                declaredMm3=volume, units=[] if unit is None else [unit])


def _unit(length, width, height, gross):
    return dict(mm=[length, width, height], grossG=gross)


def _keys(**rows):
    return {key: dict(fees=dict(freightFen=gross, netFreightFen=net)) for key, (gross, net) in rows.items()}


def test_admitted_floor_and_all_declared_are_distinct_checks():
    unit = _unit(600, 900, 50, 40)
    bills = [_bill("CASE-1", "CONTROL-POINT", "A", unit=unit),
             _bill("CASE-2", "CONTROL-POINT", "B", unit=unit),
             _bill("HELD-1", "CONTROL-POINT", "B")]
    keys = _keys(**{"CASE-1": (419999, 300000), "CASE-2": (420001, 299999), "HELD-1": (900000, 900000)})
    public, details = quantity_bound(bills, keys, TRUCK, QUOTES)

    assert public["singleVehicleLimits"]["floorMm2"] == 1_000_000
    assert public["admitted"]["bills"] == 2
    assert public["allDeclared"]["bills"] == 3
    assert details[0]["scope"] == "admitted"
    assert details[0]["stop"] == "CONTROL-POINT"
    assert details[0]["demand"] == dict(floorMm2=1_080_000, payloadG=80, volumeMm3=54_000_000)
    assert details[0]["minimumVehiclesByConstraint"] == dict(floorMm2=2, payloadG=1, volumeMm3=1)
    assert details[1]["scope"] == "allDeclared"
    assert details[1]["demand"] == dict(payloadG=60, volumeMm3=3_000_000)
    assert details[1]["minimumVehicles"] == 1
    assert public["allDeclared"]["revenueModes"]["netFreightFen"]["maxUniformQuoteFen"] == 1199999

    gross = public["admitted"]["revenueModes"]["freightFen"]
    assert gross["maxUniformQuoteFen"] == 120000
    assert gross["quotes"]["low"] == dict(groupsFailingFullCoverage=0, billsInFailingGroups=0,
                                         minimumVehicleShortfall=0, minimumRevenueShortfallFen=0,
                                         fundableVehiclesUpperSum=2)
    assert gross["quotes"]["mid"] == dict(groupsFailingFullCoverage=1, billsInFailingGroups=2,
                                         minimumVehicleShortfall=2, minimumRevenueShortfallFen=1220000,
                                         fundableVehiclesUpperSum=0)
    net = public["admitted"]["revenueModes"]["netFreightFen"]
    assert net["maxUniformQuoteFen"] is None
    assert net["quotes"]["zero"]["minimumRevenueShortfallFen"] == 1
    assert net["quotes"]["zero"]["minimumVehicleShortfall"] == 1
    published = json.dumps(public)
    assert all(private not in published for private in ("CASE-1", "CASE-2", "HELD-1", "CONTROL-POINT"))


def test_groups_cannot_transfer_surplus_and_zero_cap_is_distinct_from_none():
    unit = _unit(100, 100, 100, 20)
    bills = [_bill("rich", "point-1", "A", unit=unit), _bill("poor", "point-1", "B", unit=unit),
             _bill("exact", "point-2", "A", unit=unit)]
    keys = _keys(rich=(900000, 600000), poor=(0, 0), exact=(300000, 300000))
    mixed, _ = quantity_bound(bills, keys, TRUCK, QUOTES)
    split, details = quantity_bound(bills, keys, TRUCK, QUOTES, separate=True)

    mixed_gross = mixed["admitted"]["revenueModes"]["freightFen"]
    assert mixed["admitted"]["minimumVehicles"] == 2
    assert mixed_gross["maxUniformQuoteFen"] == 0
    assert mixed_gross["quotes"]["zero"]["groupsFailingFullCoverage"] == 0
    assert mixed_gross["quotes"]["low"]["billsInFailingGroups"] == 1

    split_gross = split["admitted"]["revenueModes"]["freightFen"]
    assert split["admitted"]["minimumVehicles"] == 3
    assert split_gross["maxUniformQuoteFen"] is None
    assert split_gross["quotes"]["zero"] == dict(groupsFailingFullCoverage=1, billsInFailingGroups=1,
                                                minimumVehicleShortfall=1, minimumRevenueShortfallFen=300000,
                                                fundableVehiclesUpperSum=4)
    assert [(row["stop"], row["side"]) for row in details if row["scope"] == "admitted"] == [
        ("point-1", "A"), ("point-1", "B"), ("point-2", "A")]


def test_payload_and_volume_are_independent_ceilings():
    heavy = _unit(100, 100, 50, 51)
    bulky = _unit(500, 200, 500, 20)
    bills = [_bill("h1", "heavy", "A", unit=heavy), _bill("h2", "heavy", "A", unit=heavy),
             _bill("b1", "bulky", "A", unit=bulky), _bill("b2", "bulky", "A", unit=bulky),
             _bill("b3", "bulky", "A", unit=bulky)]
    keys = {bill["id"]: dict(fees=dict(freightFen=1, netFreightFen=1)) for bill in bills}
    public, details = quantity_bound(bills, keys, TRUCK, QUOTES, target=1)

    assert public["admitted"]["minimumVehicles"] == 4
    assert public["allDeclared"]["minimumVehicles"] == 2
    constraints = {row["stop"]: row["minimumVehiclesByConstraint"]
                   for row in details if row["scope"] == "admitted"}
    assert constraints == dict(bulky=dict(floorMm2=1, payloadG=1, volumeMm3=2),
                               heavy=dict(floorMm2=1, payloadG=2, volumeMm3=1))


def test_empty_admission_and_missing_or_duplicate_input_rows():
    held = _bill("held", "point", "A", mass=200, volume=200_000_000)
    keys = _keys(held=(600000, 600000))
    public, details = quantity_bound([held], keys, TRUCK, QUOTES)

    assert public["admitted"]["groups"] == 0
    assert public["admitted"]["revenueModes"]["netFreightFen"]["maxUniformQuoteFen"] is None
    assert public["allDeclared"]["minimumVehicles"] == 2
    assert public["allDeclared"]["revenueModes"]["netFreightFen"]["maxUniformQuoteFen"] == 0
    assert len(details) == 1
    assert details[0]["minimumVehiclesByConstraint"] == dict(payloadG=2, volumeMm3=2)
    with pytest.raises(ValueError, match="freightFen"):
        quantity_bound([held], {}, TRUCK, QUOTES)
    with pytest.raises(ValueError, match="重复"):
        quantity_bound([held, held], keys, TRUCK, QUOTES)
