import json
from copy import deepcopy
from math import hypot

import pytest

from experiments.linyi_calibration import corridor, moments, pack
from experiments.linyi_continuous import loading


TRUCK = dict(mm=[17500, 2450, 3000], door_mm=[2400, 2900],
             limit_mm3=128625000000, payload_g=40000000)


def bill(key, n=1, mass=500000, volume=400000000, stop="private-1"):
    source = dict(id="secret-"+key, lane="private-lane", stop=stop, pieces=n,
                  weightG=mass, declaredMm3=volume, netFreightFen=30000, freightFen=35000,
                  intakeN=1, checkUnsent=False, kind="NEW", reason=None, send=True)
    risk = dict(hold=False, family="COMPACT", evidence=[], reason="TEST")
    return pack.construct(source, risk, TRUCK)


def placements(bills):
    orders = [dict(b, id=f"event-{i}") for i, b in enumerate(bills)]
    layout = loading.plan(orders, TRUCK)
    assert layout["count"] == len(bills)
    return layout["placements"]


def anonymous(result):
    text = json.dumps(result, allow_nan=False)
    assert not any(key in text for key in ("secret-", "private-", "event-"))
    assert result["actualShape"] == result["actualStrength"] == "UNKNOWN"
    assert result["safetyCertified"] is False


def test_missing_recipe_retained_fixture_and_failed_layout_are_separate():
    missing = bill("A", mass=2100001)
    form = bill("B")
    form["kind"] = "FORM"
    form["units"][0]["proof"] = "HYPOTHETICAL_FIXTURE"
    assert moments.summary([missing, form], TRUCK)["maxUnitShiftMm"] is None
    oversized = bill("C", 50, 100000000, 50000000000)
    result = moments.summary([missing, form, oversized], TRUCK)
    assert result["bills"] == 3
    assert result["noRecipeBills"] == result["formBills"] == result["checkedBills"] == 1
    assert result["checkedUnits"] == result["checkedPieces"] == 50
    assert result["layoutRejectedBills"] == 1 and result["projectedBills"] == 0
    assert result["maxSoloShiftMm"] is None
    anonymous(result)


def test_solo_compares_centered_tare_and_partial_row_with_uniform_mass():
    # 4 + 2 件，第二具只铺了第一排，件中心相对底托中心向左偏 200 mm。
    partial = bill("A", 6, 1260000, 600000000)
    rejected = bill("B", 5, 1050000, 500000000)
    assert partial["solo"] and not rejected["solo"]
    result = moments.summary([partial], TRUCK)
    assert result["checkedUnits"] == 2 and result["offsetUnits"] == 1
    assert result["maxUnitShiftMm"] == pytest.approx(200*420000/447000)
    assert result["maxSoloShiftMm"] == pytest.approx(200*420000/1314000)
    assert result["uniformPassBills"] == result["passToFailBills"] == 1
    assert result["piecePassBills"] == result["failToPassBills"] == 0
    both = moments.summary([partial, rejected], TRUCK)
    assert both["projectedBills"] == 2 and both["layoutRejectedBills"] == 0
    assert both["passToFailBills"] == 1
    anonymous(both)


def test_integer_mass_remainder_and_square_variant():
    remainder = bill("A", 4, 400001, 400000000)
    result = moments.summary([remainder], TRUCK)
    assert result["offsetUnits"] == 1
    assert result["maxUnitShiftMm"] == pytest.approx(hypot(300, 200)/427001)
    original = bill("B", 2, 1000000, 200000000)
    square = corridor.proposal(original, True, TRUCK)
    assert moments.summary([original], TRUCK)["offsetUnits"] == 2
    assert moments.summary([square], TRUCK)["offsetUnits"] == 0
    assert moments.verify_trip([square], placements([square]), TRUCK)["maxLegShiftMm"] == 0


def test_remaining_cargo_uses_original_positions_and_groups_same_stop():
    bills = [bill("A", 6, 1260000, 600000000, "private-2"), bill("B"), bill("C")]
    layout = placements(bills)
    original = deepcopy((bills, layout))
    result = moments.verify_trip(bills, layout, TRUCK)
    assert original == (bills, layout)
    assert result["legCount"] == 2 and result["flippedLegs"] == 1
    assert result["allUniformCentered"] and not result["allPieceCentered"]
    first, last = result["legs"]
    assert first["beforeUnits"] == 4 and first["piece"]["centered"]
    assert last["beforeUnits"] == 2 and last["aboardG"] == 1314000
    assert last["piece"]["dxMm"] == 625
    assert last["piece"]["dyMm"] == pytest.approx((-525*420000-200*420000)/1314000)
    assert last["flipped"] and last["shiftMm"] == result["maxLegShiftMm"]
    anonymous(result)


def test_inclusive_threshold_no_rounding():
    bills = [bill("A", mass=263000), bill("B", mass=103000)]
    layout = placements(bills)
    edge = moments.verify_trip(bills, layout, TRUCK)
    assert edge["legs"][0]["piece"]["dyMm"] == -200 and edge["allPieceCentered"]
    bills[0] = bill("A", mass=263001)
    layout[0]["mass_g"] += 1
    outside = moments.verify_trip(bills, layout, TRUCK)
    assert not outside["allPieceCentered"] and not outside["allUniformCentered"]


def test_reject_mismatched_template_solo_and_fixed_placement():
    bills = [bill("A", stop="private-2"), bill("B")]
    layout = placements(bills)
    with pytest.raises(ValueError, match="duplicate template"):
        moments.summary(bills*2, TRUCK)
    with pytest.raises(ValueError, match="solo projection"):
        moments.summary([dict(bills[0], solo=False)], TRUCK)
    with pytest.raises(ValueError, match="stop order"):
        moments.verify_trip(bills[::-1], layout, TRUCK)
    with pytest.raises(ValueError, match="placement count"):
        moments.verify_trip(bills, layout[:1], TRUCK)
    for k, v in (("mass_g", 1), ("template_id", "bad"), ("x_mm", layout[0]["x_mm"]+1)):
        bad = deepcopy(layout)
        bad[0][k] = v
        with pytest.raises(ValueError, match="placement identity|fixed layout"):
            moments.verify_trip(bills, bad, TRUCK)
