"""M2 固定舱位合成案例，坐标按毫米给定。"""
from copy import deepcopy
import json

import pytest

from experiments.linyi_modes.fixed_space import inspect


TRUCK = dict(mm=[3000, 2000, 1700], door_mm=[1800, 1500],
             payload_g=300, limit_mm3=720_000_000)


def unit(key, x, stop=1, y=600, owner="LOCAL", **changes):
    row = dict(key=key, owner=owner, stop=stop, xyz=[x, y, 0], mm=[500, 800, 600],
               grams=100, lift_mm=100, cg2=[500, 800])
    return {**row, **changes}


def test_reverse_route_original_coordinates_exact_capacity_and_final_empty():
    units = [unit("private1", 2000, 3, owner="BASE"), unit("private2", 1450, 2),
             unit("private3", 900)]
    original = deepcopy((TRUCK, units))
    result = inspect(TRUCK, units)
    assert original == (TRUCK, units)
    assert result["ok"] and not result["errors"] and not result["safety_certified"]
    assert "private" not in json.dumps(result, allow_nan=False)
    assert [(leg["stage"], leg["stop"], leg["count"], leg["cg_mm"]) for leg in result["legs"]] == [
        ("PRELOAD", None, 1, [2250, 1000]), ("DEPARTURE", None, 3, [1700, 1000]),
        ("AFTER_STOP", 1, 2, [1975, 1000]), ("AFTER_STOP", 2, 1, [2250, 1000]),
        ("AFTER_STOP", 3, 0, None)]
    for leg in result["legs"]:
        assert leg["mass_g"] == 100 * leg["count"]
        assert leg["volume_mm3"] == 240_000_000 * leg["count"]
    assert result["legs"][-1]["moment2_g_mm"] == [0, 0]
    assert result["legs"][-1]["centered"] is None


def test_same_stop_reverse_allowed_and_no_sorting_to_repair_order():
    base, local = unit("a", 2000, owner="BASE"), unit("b", 1450)
    assert inspect(TRUCK, [base, local])["ok"]
    assert inspect(TRUCK, [base, dict(local, stop=2)])["errors"] == ["STOP_ORDER[1]"]
    wrong = [dict(base, owner="LOCAL"), dict(local, owner="BASE")]
    assert inspect(TRUCK, wrong)["errors"] == ["BASE_ORDER[1]"]


def test_cannot_cross_even_a_low_base_in_either_direction():
    units = [unit("a", 900, 2, owner="BASE"), unit("b", 1450, lift_mm=700)]
    assert inspect(TRUCK, units)["errors"] == ["SWEEP[1,0]"]


def test_preload_checked_even_when_all_units_share_stop_and_departure_balances():
    units = [unit("a", 2350, owner="BASE"), unit("b", 150)]
    assert inspect(TRUCK, units)["errors"] == ["CG_X[PRELOAD]"]


def test_only_intermediate_load_off_center_and_no_individual_same_stop_check():
    units = [unit("a", 2000, 3, owner="BASE", grams=10),
             unit("b", 1450, 2, y=1025), unit("c", 1450, y=175)]
    result = inspect(TRUCK, units)
    assert not result["ok"] and result["errors"] == ["CG_Y[AFTER_STOP,1]"]
    assert result["legs"][2]["moment2_g_mm"] == [385000, 305000]
    units[2]["stop"] = 2
    assert inspect(TRUCK, units)["ok"]
    units[2]["xyz"][1] += 1
    assert "UNIT_GAP[2,1]" in inspect(TRUCK, units)["errors"]


@pytest.mark.parametrize("x,cg,code", [
    (350, [500, 400], None), (2150, [500, 1200], None),
    (350, [499, 800], "CG_X"), (2150, [501, 800], "CG_X"),
    (1100, [500, 399], "CG_Y"), (1100, [500, 1201], "CG_Y"),
])
def test_exact_half_mm_cg_limits(x, cg, code):
    result = inspect(TRUCK, [unit("a", x, cg2=cg)])
    assert result["ok"] == (code is None)
    assert result["errors"] == ([] if code is None else [f"{code}[DEPARTURE]"])


def test_exact_door_and_end_margins_height_and_odd_door_width():
    units = [unit("a", 2350, y=150, lift_mm=900), unit("b", 150, y=1050)]
    assert inspect(TRUCK, units)["ok"]
    for truck in [dict(TRUCK, door_mm=[1799, 1500]), dict(TRUCK, mm=[3000, 2001, 1700])]:
        assert "DOOR_SIDE[0]" in inspect(truck, units)["errors"]
    assert "LIFT_HEIGHT[0]" in inspect(dict(TRUCK, mm=[3000, 2000, 1499]), units)["errors"]


@pytest.mark.parametrize("changes,code", [
    (dict(xyz=[150, 600, 1]), "FLOOR[0]"), (dict(xyz=[149, 600, 0]), "END_GAP[0]"),
    (dict(xyz=[2351, 600, 0]), "END_GAP[0]"), (dict(xyz=[1450, 149, 0]), "DOOR_SIDE[0]"),
    (dict(xyz=[1450, 1051, 0]), "DOOR_SIDE[0]"), (dict(lift_mm=901), "LIFT_HEIGHT[0]"),
])
def test_business_violations_return_codes_without_keys(changes, code):
    result = inspect(TRUCK, [unit("private", 1450, **changes)])
    assert not result["ok"] and code in result["errors"]
    assert "private" not in json.dumps(result)


def test_aggregate_limits_and_longitudinal_gap():
    truck = dict(TRUCK, payload_g=199, limit_mm3=479_999_999)
    units = [unit("a", 2000, owner="BASE"), unit("b", 1451)]
    assert inspect(truck, units)["errors"] == ["UNIT_GAP[1,0]", "PAYLOAD", "VOLUME"]
    assert inspect(TRUCK, [])["errors"] == ["EMPTY"]


@pytest.mark.parametrize("changes", [
    dict(key="a"), dict(owner="OTHER"), dict(stop=True), dict(grams=0),
    dict(mm=[500.0, 800, 600]), dict(lift_mm=-1), dict(xyz=[1000, 600]),
    dict(cg2=[1001, 800]), dict(cg2=[500, -1]),
])
def test_malformed_units_rejected(changes):
    with pytest.raises(ValueError):
        inspect(TRUCK, [unit("a", 2000), dict(unit("b", 1450), **changes)])
