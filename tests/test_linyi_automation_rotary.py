"""Positive and negative tests for moving upstream tooling."""
from copy import deepcopy
from dataclasses import replace
import json
from math import pi, sqrt
from pathlib import Path

import pytest

from experiments.linyi_automation.building import templates
from experiments.linyi_automation.line_review import Span, Tracks
from experiments.linyi_automation.rotary_review import (
    Box, Obstacles, _pair_paths, _parts, fixed_tools, label_contact,
    mounted_tools, obb_intersects, rotary_clearance,
)


@pytest.fixture
def scene():
    return json.loads((Path(__file__).resolve().parents[1] /
                       "experiments/linyi_automation/scene.json").read_text(encoding="utf-8"))


def test_oriented_boxes_can_have_overlapping_aabbs_and_remain_clear():
    a = Box("diagonal", 0, 0, 0, 10, 1, 2, pi / 4)
    b = Box("parallel", -.9, .9, 0, 10, 1, 2, pi / 4)
    assert a.bounds[0][0] < b.bounds[0][1] and b.bounds[0][0] < a.bounds[0][1]
    assert a.bounds[1][0] < b.bounds[1][1] and b.bounds[1][0] < a.bounds[1][1]
    assert not obb_intersects(a, b)
    assert obb_intersects(a, replace(b, x=-.2, y=.2))


def test_exact_face_contact_is_allowed():
    a = Box("a", 0, 0, 0, 2, 4, 3)
    assert not obb_intersects(a, Box("b", 0, 4, 0, 2, 4, 3))
    assert obb_intersects(a, Box("b", 0, 3.999, 0, 2, 4, 3))
    assert not obb_intersects(a, Box("b", 0, 0, 3, 2, 4, 3))


def test_oriented_box_rotation_preserves_the_axis_and_height():
    local = Box("arm", 0, 1000, 22, 10, 20, 40)
    placed = local.placed((100, 200, 300), pi / 2)
    assert placed.x == pytest.approx(-900)
    assert placed.y == pytest.approx(200)
    assert placed.z == 322
    assert placed.angle == pytest.approx(pi / 2)


def rotary_fixture():
    scene = dict(geom=dict(wrap=[0, 0], conveyor=460), lots=[dict(envelope=[1000, 1200, 500])])
    ledger = dict(legs=[["FILM", 0, 52, 0, 0, 602, 6000, 0, 602, "FILM_UP", "S001.1"]])
    models = dict(rotArm=[Box("arm", 0, 1000, 0, 10, 10, 10)], filmRoll=[])
    return scene, ledger, models


def test_full_rotation_radial_separation_needs_no_sampled_frames():
    scene, ledger, models = rotary_fixture()
    result = rotary_clearance(scene, ledger, Tracks(ledger["legs"]),
                              [Box("column", 3000, 0, 2750, 10, 10, 10)], models)
    assert result["unresolved_rotary_pairs"] == 0
    assert result["rotary_sampled_frames"] == 0
    assert result["full_angle_separation_proofs"] == 2


def test_rotary_fallback_detects_collision_at_a_required_sample():
    scene, ledger, models = rotary_fixture()
    with pytest.raises(ValueError, match="swept collision"):
        rotary_clearance(scene, ledger, Tracks(ledger["legs"]),
                         [Box("column", 0, 1000, 2750, 10, 10, 10)], models)


def label_fixture(scene):
    lot = dict(id="S001.1", pieces=1, full=False, article=[400, 400, 300], envelope=[1000, 1200, 450])
    cfg = deepcopy(scene)
    cfg["lots"] = [lot]
    x, y = cfg["geom"]["wrap"]
    base = cfg["geom"]["conveyor"]
    home, index, face = (x, y - 1180, 740), (x - 200, y - 1180, base + 300), (x - 200, y - 600, base + 300)
    rows = [
        ["S001.1", 0, 60, x, y, base, x, y, base, "WRAP", "FILM"],
        ["FILM", 0, 26, 0, 0, base + 142, 3000, 0, base + 400, "FILM_UP", "S001.1"],
        ["FILM", 26, 52, 3000, 0, base + 400, 6000, 0, base + 142, "FILM_DOWN", "S001.1"],
    ]
    for a, b, p, q, action in [(52, 53, home, index, "LABEL_INDEX"),
                                (53, 55, index, face, "LABEL_APPROACH"),
                                (55, 57, face, face, "PRINT_PRESS"),
                                (57, 59, face, index, "LABEL_RETRACT"),
                                (59, 60, index, home, "LABEL_HOME")]:
        rows.append(["LABEL", a, b, *p, *q, action, "S001.1"])
    ledger = dict(legs=rows, ops=[["S001.1", "FILM", 0, 60]], cut=61)
    models = {k: _parts(v, k) for k, v in templates(cfg, False).items()}
    return cfg, ledger, models


def test_print_head_contacts_actual_nominal_front_face_without_penetration(scene):
    cfg, ledger, models = label_fixture(scene)
    result = label_contact(cfg, ledger, Tracks(ledger["legs"]), models)
    assert result["label_cycles"] == 1
    assert result["minimum_nominal_label_contact_mm2"] == 13500


def test_print_face_gap_is_detected(scene):
    cfg, ledger, models = label_fixture(scene)
    models["press"] = [replace(p, y=p.y - 2) for p in models["press"]]
    with pytest.raises(ValueError, match="fails to contact"):
        label_contact(cfg, ledger, Tracks(ledger["legs"]), models)


def test_label_mechanism_waits_for_rotation_to_stop(scene):
    cfg, ledger, models = label_fixture(scene)
    ledger["legs"][3][1] = 51
    with pytest.raises(ValueError, match="before wrapper stopped"):
        label_contact(cfg, ledger, Tracks(ledger["legs"]), models)


def test_printer_drive_has_no_gap_at_either_end(scene):
    cfg, ledger, models = label_fixture(scene)
    result = mounted_tools(cfg, ledger, Tracks(ledger["legs"]), models, Obstacles([]))
    assert result["print_drive_join_gap_mm"] == 0
    models["pressGuide"][0] = replace(models["pressGuide"][0], d=184)
    with pytest.raises(ValueError, match="meet its rail"):
        mounted_tools(cfg, ledger, Tracks(ledger["legs"]), models, Obstacles([]))


def test_old_solid_printer_cabinet_is_detected():
    rows = [["LABEL", 0, 1, 16200, 19620, 740, 16000, 19620, 750, "LABEL_INDEX", "S001.1"]]
    models = dict(press=[Box("old press housing", 0, -28, -62, 173, 54, 124)])
    old = Box("old cabinet", 16200, 19363, 0, 1210, 410, 1030)
    with pytest.raises(ValueError, match="tool strikes fixed structure"):
        fixed_tools(Tracks(rows), [old], models, 2)
    shifted = Box("shifted cabinet", 16200, 19120, 0, 1210, 280, 520)
    assert fixed_tools(Tracks(rows), [shifted], models, 2) == 0


def test_side_fork_uses_real_pallet_void(scene):
    models = templates(scene, False)
    finger = next(p for p in _parts(models["splL"], "finger") if p.y == 280 and p.h == 48)
    woods = _parts(models["pallet"], "wood")
    path = [Span("XL", 0, 2, (-840, 0, -14), (-555, 0, -14))]
    pallet = [Span("pallet", 0, 2, (0, 0, 0), (0, 0, 0))]
    for wood in woods:
        _pair_paths(path, finger, pallet, wood, 0, 2, "slot")
    wrong_slot = replace(finger, y=0)
    with pytest.raises(ValueError, match="slot"):
        for wood in woods:
            _pair_paths(path, wrong_slot, pallet, wood, 0, 2, "slot")


def test_suction_cup_contact_and_one_millimetre_penetration(scene):
    cups = [p for p in _parts(templates(scene, False)["vacuum"], "head") if p.z == 0]
    carton = Box("carton", 0, 0, 0, 400, 400, 300)
    box_path = [Span("carton", 0, 1, (0, 0, 0), (0, 0, 0))]
    good = [Span("GRIP", 0, 1, (0, 0, 300), (0, 0, 300))]
    bad = [Span("GRIP", 0, 1, (0, 0, 299), (0, 0, 299))]
    for cup in cups:
        _pair_paths(good, cup, box_path, carton, 0, 1, "cup")
    with pytest.raises(ValueError, match="cup"):
        _pair_paths(bad, cups[0], box_path, carton, 0, 1, "cup")
