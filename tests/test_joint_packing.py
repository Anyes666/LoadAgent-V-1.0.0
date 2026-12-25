from copy import deepcopy
from time import perf_counter

import pytest

from workbench.joint_research.packing import check_layout, pack


def vehicle(**overrides):
    return dict({"id": "V", "l": 1400, "w": 1600, "h": 1500, "door_w": 1600, "door_h": 1500,
                 "kg": 500}, **overrides)


def hu(hid, node="A", **changes):
    return dict({"id": hid, "order_id": "O-" + hid, "node": node, "l": 1000, "w": 760, "h": 400,
                 "kg": 50, "rotate": False, "top_load_kg": 0, "can_stack": False, "group": "general"}, **changes)


def position(h, x, y, z=0):
    return {**{k: h[k] for k in ("id", "l", "w", "h")}, "x": x, "y": y, "z": z, "rotated": False}


def test_legacy_band_and_shared_corridors_differ_on_an_arrangement_with_parallel_access():
    hs = [hu("early"), hu("late", "B")]
    assert pack(hs, vehicle(), ["A", "B"], "P0")["status"] == "not_found"
    plan = pack(hs, vehicle(), ["A", "B"], "P1")
    assert (plan["status"], plan["construction"]) == ("feasible", "shared_corridors")
    assert check_layout(hs, vehicle(), ["A", "B"], plan["placements"])["ok"]
    assert [x["remaining"] for x in plan["checks"]["stops"]] == [["late"], []]
    assert [x["mass_kg"] for x in plan["checks"]["stops"]] == [50, 0]
    assert plan["checks"]["load_sequence"] == ["late", "early"]


def test_same_stop_source_packer_and_mixed_stop_support():
    v = vehicle(w=800, door_w=800)
    base = hu("base", kg=100, can_stack=True, top_load_kg=70)
    upper = hu("upper")
    as_one_stop = pack([upper, base], v, ["A"])
    assert as_one_stop["status"] == "feasible"
    base["node"] = "B"
    result = pack([upper, base], v, ["A", "B"], "P1")
    assert result["checks"]["load_sequence"] == ["base", "upper"]
    assert result["checks"]["initial"]["max_layers"] == 2
    assert (result["kg"], result["m3"]) == pytest.approx((150, .608))
    forbidden = deepcopy([upper, base])
    forbidden[1]["top_load_kg"] = 49
    assert check_layout(forbidden, v, ["A", "B"], result["placements"])["reason"] == "forbidden_stack_or_bearing"
    assert pack(forbidden, v, ["A", "B"], "P1")["status"] == "not_found"


def test_door_proof_rotation_and_missing_fields():
    v = vehicle(w=1300, door_w=800)
    h = hu("h", l=650, w=1180)
    assert pack([h], v, ["A"])["status"] == "proven_infeasible"
    h["rotate"] = True
    plan = pack([h], v, ["A"])
    assert plan["placements"][0]["rotated"] is True
    changed = {**plan["placements"][0], "rotated": False}
    assert check_layout([h], v, ["A"], [changed])["reason"] == "illegal_orientation_or_dimensions"
    hidden = {**h, "l": None}
    assert pack([hidden], v, ["A"])["status"] == "unknown"
    assert pack([{**h, "hazardous": True}], v, ["A"])["status"] == "unknown"
    assert pack([{**h, "special_class": "cold"}], v, ["A"])["status"] == "unknown"
    assert pack([h], {**v, "door_position": "side"}, ["A"])["status"] == "unknown"
    assert pack([h], {**v, "effective_m3": .10}, ["A"])["reason"] == "volume_limit"
    assert pack([h, h], v, ["A"])["status"] == "unknown"


def test_blocked_door_and_load_above_stop():
    a = hu("Abox", l=250, w=500)
    b = hu("Bbox", "B", l=250, w=500)
    result = check_layout([a, b], vehicle(), ["A", "B"], [position(a, 750, 500), position(b, 250, 500)])
    assert result["phase"] == "A" and result["reason"] == "unload_blocked_without_rehandling"
    a.update(can_stack=True, top_load_kg=80)
    result = check_layout([a, b], vehicle(), ["A", "B"], [position(a, 500, 500), position(b, 500, 500, 400)])
    assert result["phase"] == "A" and result["culprit_ids"] == ["Abox", "Bbox"]


def test_each_road_segment_rechecks_balance_and_axle_reactions():
    v = vehicle(l=1000, w=1000, door_w=1000)
    a, b = hu("early", l=200, w=400, kg=100), hu("late", "B", l=200, w=400, kg=100)
    ps = [position(a, 0, 300), position(b, 800, 300)]
    result = check_layout([a, b], v, ["A", "B"], ps)
    assert result["initial"]["cg_ratio"][0] == .5
    assert result["phase"] == "A" and result["reason"] == "remaining_cg_range"
    assert result["stops"][0]["cg_ratio"][0] == .9
    v.update(cg_x=[0, 1], axles={"x_mm": [300, 700], "tare_kg": [400, 400], "limits_kg": [600, 530]})
    result = check_layout([a, b], v, ["A", "B"], ps)
    assert result["initial"]["axle_load_kg"] == [500, 500]
    assert result["phase"] == "A" and result["reason"] == "axle_reaction_limit"
    assert result["stops"][0]["axle_load_kg"] == [350, 550]


def test_declared_food_odor_conflict_floor_pressure_and_no_heuristic_proof():
    hs = [hu("a", group="food"), hu("b", group="odor")]
    assert pack(hs, vehicle(), ["A"])["reason"] == "incompatible_groups"
    assert pack(hs[:1], vehicle(floor_max_kg_m2=30), ["A"])["status"] == "not_found"
    h = hu("same", l=1400, w=1550, h=350, can_stack=False)
    failed = pack([h, {**h, "id": "other"}], vehicle(), ["A"], "P1")
    assert failed["status"] == "not_found" and failed["placements"] == []
    assert pack([h], vehicle(), ["A"], deadline=perf_counter()-1)["status"] == "timeout"


def test_geometry_rejects_intersection_missing_support_and_wrong_set():
    hs = [hu("base", l=500, w=400, can_stack=True, top_load_kg=100), hu("upper", l=500, w=400)]
    v = vehicle()
    base, top = hs
    assert check_layout(hs, v, ["A"], [position(base, 400, 500)] * 2)["reason"] == "changed_hu_set"
    ps = [position(base, 400, 500), position(top, 400, 500)]
    assert check_layout(hs, v, ["A"], ps)["reason"] == "overlap"
    ps[1].update(x=450, z=400)
    assert check_layout(hs, v, ["A"], ps)["reason"] == "missing_full_footprint_support"
