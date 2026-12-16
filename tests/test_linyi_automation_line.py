"""Counterexamples for the independent upstream mechanics audit."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from experiments.linyi_automation.line_review import (
    Span, Tracks, collision, drive_checks, grasp_checks, prove_relation,
    stock_checks, _interval_covered,
)


@pytest.fixture
def scene():
    path = Path(__file__).resolve().parents[1] / "experiments/linyi_automation/scene.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_detects_collision_strictly_between_endpoint_samples():
    moving = Span("a", 0, 10, (0, 0, 0), (100000, 0, 0))
    fixed = Span("b", 0, 10, (37125, 0, 0), (37125, 0, 0))
    time = collision(moving, (10, 10, 10), fixed, (10, 10, 10))
    assert time is not None
    assert 0 < time < 10
    assert abs(moving.at(time)[0] - fixed.at(time)[0]) < 10


def test_surface_contact_is_allowed_and_one_millimetre_penetration_is_not():
    low = Span("bottom", 0, 3, (0, 0, 0), (10, 0, 0))
    contact = Span("top", 0, 3, (0, 0, 10), (10, 0, 10))
    overlap = Span("top", 0, 3, (0, 0, 9), (10, 0, 9))
    assert collision(low, (10, 10, 10), contact, (10, 10, 10)) is None
    assert collision(low, (10, 10, 10), overlap, (10, 10, 10)) is not None


def test_nonoverlapping_times_have_no_collision():
    a = Span("a", 0, 1, (0, 0, 0), (10, 0, 0))
    b = Span("b", 1, 2, (10, 0, 0), (0, 0, 0))
    assert collision(a, (100, 100, 100), b, (100, 100, 100)) is None


def test_same_speed_and_gap_remain_clear():
    a = Span("a", 0, 9, (0, 0, 0), (10000, 0, 0))
    b = Span("b", 0, 9, (1001, 0, 0), (11001, 0, 0))
    assert collision(a, (1000, 1000, 100), b, (1000, 1000, 100)) is None


def test_regression_return_lift_strikes_overhanging_low_detail_roller():
    tray = Span("tray", 0, 7, (5500, 20800, 460), (5500, 20800, 3100))
    old = Span("old roller", 0, 7, (4908, 20800, 3013), (4908, 20800, 3013))
    cropped = Span("cropped roller", 0, 7, (4856.5, 20800, 3013), (4856.5, 20800, 3013))
    assert collision(tray, (1000, 1200, 150), old, (210, 1250, 87)) is not None
    assert collision(tray, (1000, 1200, 150), cropped, (107, 1250, 87)) is None


def test_detects_trajectory_teleport_while_idle():
    data = [
        ["GRIP", 0, 2, 1, 2, 3, 2, 2, 3, "PICK", "a"],
        ["GRIP", 9, 12, 900, 2, 3, 901, 2, 3, "RESET", "a"],
    ]
    with pytest.raises(ValueError, match="teleport"):
        Tracks(data).continuous("GRIP")


def test_detects_double_booked_actuator():
    data = [
        ["L100.200", 0, 5, 100, 200, 460, 100, 200, 502, "CHAIN_UP", "a"],
        ["L100.200", 3, 8, 100, 200, 502, 100, 200, 460, "CHAIN_DOWN", "b"],
    ]
    with pytest.raises(ValueError, match="overlapping trajectory"):
        Tracks(data).continuous("L100.200")


def test_lift_requires_independent_motion(scene):
    one = ["S001.1", 0, 2, 20000, 22250, 502, 20000, 22250, 300, "PAD_LOWER", "PAD"]
    drive = ["PAD", *one[1:10], one[0]]
    ledger = dict(legs=[one], drives=[drive])
    with pytest.raises(ValueError, match="missing independent support"):
        drive_checks(scene, ledger, Tracks(ledger["legs"]))
    ledger["legs"].append(["PAD", *one[1:10], one[0]])
    assert drive_checks(scene, ledger, Tracks(ledger["legs"]))["lifted_moves"] == 1
    ledger["legs"][1][8] += 10
    with pytest.raises(ValueError, match="lost support"):
        drive_checks(scene, ledger, Tracks(ledger["legs"]))


def test_motor_log_cannot_substitute_for_physical_route(scene):
    r = ["S001.1", 0, 2, 12500, 20800, 460, 16200, 20800, 460, "ROLLER", "X20800.460"]
    ledger = dict(legs=[r], drives=[])
    with pytest.raises(ValueError, match="drive ledger"):
        drive_checks(scene, ledger, Tracks(ledger["legs"]))


def test_lift_and_load_cannot_move_together_away_from_the_actual_mount(scene):
    one = ["S001.1", 0, 2, 23000, 22250, 502, 23000, 22250, 300, "PAD_LOWER", "PAD"]
    lift = ["PAD", *one[1:10], one[0]]
    ledger = dict(legs=[one, lift], drives=[lift])
    with pytest.raises(ValueError, match="fixed mount"):
        drive_checks(scene, ledger, Tracks(ledger["legs"]))


def test_motion_must_run_over_built_equipment(scene):
    r = ["S001.1", 0, 2, 12500, 20800, 888, 16200, 20800, 888, "ROLLER", "X20800.888"]
    ledger = dict(legs=[r], drives=[["X20800.888", *r[1:10], r[0]]])
    with pytest.raises(ValueError, match="lacks equipment"):
        drive_checks(scene, ledger, Tracks(ledger["legs"]))


def test_self_reference_is_not_a_support_provider():
    r = ["box", 0, 1, 1, 2, 3, 4, 2, 3, "LIFT", "box"]
    with pytest.raises(ValueError, match="invalid support relation"):
        prove_relation(Tracks([r]), "box", "box", 0, 1, (0, 0, 0))


def test_machine_sections_may_have_small_joints_but_not_missing_beds():
    assert _interval_covered(0, 1000, [(0, 480), (500, 1000)])
    assert not _interval_covered(0, 1000, [(0, 400), (600, 1000)])


def vacuum_fixture(scene):
    scene = deepcopy(scene)
    g = scene["geom"]
    lot = dict(id="S001.1", full=False, pieces=1, article=[400, 400, 300],
               envelope=[1000, 1200, 450])
    scene["lots"] = [lot]
    a = (g["feed"][0] - 200, g["feed"][1] - 400, 610)
    b = (g["pack"][0] - 200, g["pack"][1] - 400, 610)
    xyz = [(0, 2, a, (a[0], a[1], 2180), "LIFT_CASE"),
           (2, 5, (a[0], a[1], 2180), (b[0], b[1], 2180), "CARRY_CASE"),
           (5, 7, (b[0], b[1], 2180), b, "SET_CASE")]
    rows = []
    for start, stop, p, q, action in xyz:
        rows.append(["S001.1#0", start, stop, *p, *q, action, "S001.1#0"])
        rows.append(["GRIP", start, stop, p[0], p[1], p[2] + 300,
                     q[0], q[1], q[2] + 300, action, "S001.1#0"])
    rows.extend([
        ["GRIP", 7, 9, b[0], b[1], b[2] + 300, b[0], b[1], 2640, "OPEN", "S001.1#0"],
        ["GRIP", 9, 11, b[0], b[1], 2640, *g["feed"], 2640, "HOME", "S001.1"],
    ])
    ledger = dict(legs=rows,
                  ops=[["S001.1", "ASSEMBLE", 0, 11], ["S001.1", "RECYCLE", 11, 30]],
                  couplings=[["S001.1#0", "GRIP", 0, 7, "S001.1/tray", "S001.1", "VACUUM"]])
    return scene, ledger


def test_vacuum_contact_covers_all_moving_phases(scene):
    cfg, ledger = vacuum_fixture(scene)
    assert grasp_checks(cfg, ledger, Tracks(ledger["legs"]))["vacuum_cases"] == 1
    broken = deepcopy(ledger)
    carry = next(r for r in broken["legs"] if r[0] == "GRIP" and r[9] == "CARRY_CASE")
    carry[8] += 20
    with pytest.raises(ValueError, match="lost support"):
        grasp_checks(cfg, broken, Tracks(broken["legs"]))


def test_empty_tray_cannot_leave_before_packing_finishes(scene):
    cfg, ledger = vacuum_fixture(scene)
    ledger["ops"][1][2] = 8
    with pytest.raises(ValueError, match="early tray disposal"):
        grasp_checks(cfg, ledger, Tracks(ledger["legs"]))


def test_box_must_lift_vertically_before_crossing_the_stack(scene):
    cfg, ledger = vacuum_fixture(scene)
    for r in ledger["legs"]:
        if r[9] == "LIFT_CASE":
            r[6] += 50
        elif r[9] == "CARRY_CASE":
            r[3] += 50
    with pytest.raises(ValueError, match="lift/carry axes"):
        grasp_checks(cfg, ledger, Tracks(ledger["legs"]))


def test_inventory_cannot_issue_without_decreasing_stock(scene):
    ledger = dict(stock=[
        [0, scene["sec"]["emptyLot"], "OPEN", "", scene["geom"]["sparePallets"]],
        [30, scene["sec"]["emptyLot"], "ISSUE", "S001.1", scene["geom"]["sparePallets"]],
    ], ops=[])
    with pytest.raises(ValueError, match="illegal empty pallet issue"):
        stock_checks(scene, ledger, Tracks([]))
