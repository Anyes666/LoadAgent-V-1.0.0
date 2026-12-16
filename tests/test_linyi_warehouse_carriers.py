"""Synthetic FORM scenarios, no archived or enterprise data required."""
from copy import deepcopy
from math import prod

import pytest

from experiments.linyi_warehouse.carriers import CONFIG, PROFILES, assess


def vehicle(length):
    return dict(mm=[length, 2450, 3000], door_mm=[2400, 2900],
                payload_g=18_000_000, limit_mm3=length * 2450 * 3000)


FLEET = {length: vehicle(length) for length in (6800, 9600, 13750, 17500)}


def sample(hint="BAG", n=1, grams=20_000, volume=100_000_000):
    return dict(hint=hint, route="FORM", pieces=n, weight_g=grams * n, declared_mm3=volume * n,
                actual={"article_mm": None}, ticket="SYNTHETIC", basis="unresolved")


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("hint", ["BAG", "DRUM", "LONG", "PANEL", "COIL", "ODD"])
def test_whole_ticket_accounting_and_unknowns(hint, profile):
    t = sample(hint, 5)
    t["weight_g"] += 3
    t["declared_mm3"] += 2
    original = deepcopy(t)
    c, units = assess(t, FLEET, profile)
    assert t == original and "ticket" not in c
    assert c["ticket_one_vehicle"] and not c["release"] and not c["measured"]
    assert c["actual_suitability"] is None and c["planned_vehicle"] is None
    assert c["built"] and c["unit_count"] == len(units)
    assert c["unbuilt_weight_g"] == c["unbuilt_mm3"] == c["unbuilt_pieces"] == 0
    assert sum(u["net_g"] for u in units) == c["net_g"] == t["weight_g"]
    assert sum(u["declared_mm3"] for u in units) == t["declared_mm3"]
    assert sum(u["gross_g"] for u in units) == c["gross_g"] == c["tare_g"] + t["weight_g"]
    assert sum(prod(u["mm"]) for u in units) == c["gross_mm3"]
    assert [i for u in units for i in range(u["first"], u["last"] + 1)] == list(range(1, 6))
    spec = CONFIG["carriers"][hint]
    for u in units:
        assert "ticket" not in u and not u["execution_permission"]
        assert u["process"]["restraint"] and u["process"]["unknown"]
        assert u["gross_g"] == u["net_g"] + u["tare_g"] <= spec["max_gross_g"]
        assert u["declared_mm3"] <= u["pieces"] * c["piece_capacity_mm3"] <= u["outer_mm3"]
        assert u["service_pack_s"] == spec["seconds"]["setup"] + u["pieces"] * spec["seconds"]["per_piece"]
        assert min(u["service_transfer_s"], u["service_load_s"]) > 0
        for piece in range(u["pieces"]):
            for axis, cell in enumerate(divmod(piece, u["grid_cols"])):
                start = u["grid_origin_mm"][axis] + cell * u["grid_pitch_mm"][axis]
                assert spec["edge_mm"] <= start <= u["mm"][axis] - spec["edge_mm"] - u["article_mm"][axis]


@pytest.mark.parametrize("hint,axes", [("DRUM", (0, 1)), ("COIL", (0, 2))])
def test_round_article_reserves_whole_diameter_and_rounds_up(hint, axes):
    t = sample(hint, volume=100_000_003)
    c, _ = assess(t, FLEET)
    mm = c["article_mm"]
    assert mm[axes[0]] == mm[axes[1]]
    assert prod(mm) * 3_141_592 // 4_000_000 >= t["declared_mm3"]
    assert c["piece_capacity_mm3"] < prod(mm)


@pytest.mark.parametrize("change,status,issue", [
    ({"route": "CONDITIONAL"}, "NOT_APPLICABLE", "OUTSIDE_FORM"),
    ({"hint": "PLAIN"}, "NOT_APPLICABLE", "UNKNOWN_HINT"),
    ({"pieces": 0}, "UNBUILDABLE", "INVALID_QUANTITIES"),
    ({"declared_mm3": None}, "UNBUILDABLE", "INVALID_QUANTITIES"),
    ({"weight_g": 80_001}, "LIMIT_EXCEEDED", "PIECE_MASS"),
    ({"declared_mm3": 50_000_000_000}, "LIMIT_EXCEEDED", "DECK_LENGTH"),
])
def test_no_partial_assignment_or_false_vehicle_pass(change, status, issue):
    t = {**sample(), **change}
    c, units = assess(t, FLEET)
    assert not units and not c["built"] and not c["geometry_pass"]
    assert c["status"] == status and issue in c["issues"]
    assert c["vehicle_reasons"] is None and c["vehicle_margins"] is None
    assert (c["unbuilt_pieces"], c["unbuilt_mm3"], c["unbuilt_weight_g"]) == (
        t["pieces"], t["declared_mm3"], t["weight_g"])


def test_prefix_mass_and_carrier_weight_boundary():
    cfg = deepcopy(CONFIG)
    spec = cfg["carriers"]["BAG"]
    spec["max_gross_g"] = spec["tare_g"] + 40_000
    t = sample(n=3, volume=10_000_000)
    t["weight_g"] += 1
    t["declared_mm3"] += 2
    c, units = assess(t, FLEET, config=cfg)
    assert c["geometry_pass"] and [u["pieces"] for u in units] == [1, 2]
    assert [u["net_g"] for u in units] == [20_001, 40_000]
    assert [u["declared_mm3"] for u in units] == [10_000_001, 20_000_001]
    assert "UNIT_MASS" in assess(sample(grams=40_001), FLEET, config=cfg)[0]["issues"]


def test_row_length_with_clearances_and_one_vehicle_only():
    t = sample("LONG", 2, volume=3200 * 180 * 180)
    cfg = deepcopy(CONFIG)
    cfg["carriers"]["LONG"]["max_pieces"] = 1
    c, units = assess(t, FLEET, config=cfg)
    assert len(units) == 2 and c["status"] == "GEOMETRY_PASS"
    assert c["row_length_mm"] == 12_550
    assert [m for m, reasons in c["vehicle_reasons"].items() if not reasons] == [13750, 17500]
    assert c["vehicle_margins"][9600]["row_length_mm"] == -2950
    for length, passes in [(12_549, False), (12_550, True)]:
        b, _ = assess(t, {"only": vehicle(length)}, config=cfg)
        assert b["geometry_pass"] is passes and b["unbuilt_pieces"] == 0
        assert b["vehicle_reasons"]["only"] == ([] if passes else ["ROW_LENGTH"])


def test_seven_unit_limit_is_separate_from_vehicle_size():
    for n in (7, 8):
        c, units = assess(sample("ODD", n), FLEET)
        assert len(units) == n and c["vehicle_reasons"][17500] == []
        assert c["geometry_pass"] is (n == 7)
        assert c["issues"] == ([] if n == 7 else ["SLOTS"])


def test_door_payload_and_outer_volume_are_independent():
    t = sample("DRUM", grams=500_000)
    c, units = assess(t, FLEET)
    limits = vehicle(9600)
    _, w, h = units[0]["mm"]
    limits.update(door_mm=[w, h], payload_g=c["gross_g"], limit_mm3=c["gross_mm3"])
    assert assess(t, {"boundary": limits})[0]["geometry_pass"]
    limits.update(door_mm=[w - 1, h - 1], payload_g=c["gross_g"] - 1, limit_mm3=c["gross_mm3"] - 1)
    b, _ = assess(t, {"too_small": limits})
    assert not b["geometry_pass"] and set(b["vehicle_reasons"]["too_small"]) == {"PAYLOAD", "VOLUME", "DOOR"}
    assert all(b["vehicle_margins"]["too_small"][k] == -1
               for k in ("door_width_mm", "door_height_mm", "payload_g", "volume_mm3"))
