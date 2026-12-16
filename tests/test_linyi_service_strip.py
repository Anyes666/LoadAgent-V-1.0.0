"""合成刚性外廓。所有尺寸、质量和位置均为构造值。"""
from copy import deepcopy

import pytest

from experiments.linyi_service.strip import center_block, check_sweep, pack, projected


def truck(**changes):
    return dict(dict(mm=[3000, 2000, 1600], door_mm=[1800, 1500],
                     payload_g=10_000, limit_mm3=8_000_000_000), **changes)


def unit(key="a", dx=500, dy=500, dz=600, **changes):
    return dict(dict(id=key, mm=[dx, dy, dz], grossG=100, liftMm=100), **changes)


def test_first_depth_shorter_flush_longer_forces_new_row_then_width_overflow():
    units = [unit("a", 600), unit("b", 450), unit("c", 650), unit("d", 600, 1151)]
    original = deepcopy(units)
    result = pack(units, truck())
    assert result == dict(placements=[["a", 2250, 150, 0], ["b", 2250, 700, 0],
                                      ["c", 1550, 150, 0], ["d", 900, 150, 0]],
                          grossG=400, outerMm3=924_360_000, depthMm=1950)
    assert check_sweep(units, truck(), result["placements"])
    assert units == original


def test_exact_limits_and_no_seven_unit_cap():
    units = [unit(str(i), 500, 825, 1400) for i in range(10)]
    vehicle = truck(payload_g=1000, limit_mm3=5_775_000_000)
    result = pack(units, vehicle)
    assert result["depthMm"] == 2700
    assert result["placements"][-1] == ["9", 150, 1025, 0]
    assert check_sweep(units, vehicle, result["placements"])
    for change in (dict(payload_g=999), dict(limit_mm3=5_774_999_999),
                   dict(mm=[2999, 2000, 1600]), dict(mm=[3000, 2000, 1499]),
                   dict(door_mm=[1800, 1499]), dict(door_mm=[1798, 1500])):
        reduced = dict(vehicle, **change)
        assert pack(units, reduced) is None
        with pytest.raises(ValueError):
            check_sweep(units, reduced, result["placements"])


def test_no_rotation_no_backfill():
    assert pack([unit(dy=1701)], truck()) is None
    # 第三件不能回填第一排剩余的宽度。
    units = [unit("a", 1200), unit("b", 1400, 1700), unit("c", 1000)]
    assert pack(units, truck()) is None
    assert pack([units[0], units[2], units[1]], truck()) is not None


@pytest.mark.parametrize("units,vehicle", [
    ([], truck()), ([unit(), unit()], truck()), ([unit(" ")], truck()),
    ([unit(grossG=True)], truck()), ([unit(liftMm=0)], truck()),
    ([unit(dx=1.0)], truck()), ([unit(mm=[500, 600])], truck()),
    ([unit(dx=3001), {}], truck()), ([unit()], truck(payload_g=False)),
    ([unit()], truck(door_mm=[1799, 1500])), ([unit()], truck(door_mm=[2002, 1500])),
    ([unit()], truck(limit_mm3=-1)), ([unit()], truck(mm=None)),
])
def test_bad_inputs_raise_even_if_first_unit_would_not_fit(units, vehicle):
    with pytest.raises(ValueError):
        pack(units, vehicle)
    with pytest.raises(ValueError):
        check_sweep(units, vehicle, [])


@pytest.mark.parametrize("positions", [
    [], [["b", 150, 150, 0]], [["a", 150, 150, 1]], [["a", 150, 150, False]],
    [["a", 150.0, 150, 0]], [["a", 149, 150, 0]], [["a", 2351, 150, 0]],
    [["a", 150, 149, 0]], [["a", 150, 1351, 0]],
])
def test_placement_integrity_and_walls(positions):
    with pytest.raises(ValueError):
        check_sweep([unit()], truck(), positions)


def test_disjoint_final_positions_but_path_blocked():
    units = [unit("a"), unit("b")]
    blocked = [["a", 150, 150, 0], ["b", 2000, 150, 0]]
    with pytest.raises(ValueError, match="水平扫掠"):
        check_sweep(units, truck(), blocked)
    with pytest.raises(ValueError):
        center_block(units, truck(), blocked)
    # 原来横向错开，按排居中后会堵路，必须复核平移结果。
    staggered = [["a", 150, 150, 0], ["b", 2000, 700, 0]]
    assert check_sweep(units, truck(), staggered)
    with pytest.raises(ValueError, match="水平扫掠"):
        center_block(units, truck(), staggered)


def test_landing_and_clearance_independent_of_raised_path():
    units = [unit("a"), unit("b", liftMm=650)]
    for x, y in [(1500, 150), (951, 150), (1500, 699)]:
        with pytest.raises(ValueError, match="落位"):
            check_sweep(units, truck(), [["a", 1500, 150, 0], ["b", x, y, 0]])
    assert check_sweep(units, truck(), [["a", 1500, 150, 0], ["b", 950, 150, 0]])


def test_centering_rounds_down_by_row_without_mutation():
    units = [unit("a", 600), unit("b", 450), unit("c", 651, 501)]
    positions = pack(units, truck())["placements"]
    before = deepcopy(positions)
    moved = center_block(units, truck(), positions)
    assert moved == [["a", 1550, 475, 0], ["b", 1550, 1025, 0], ["c", 849, 749, 0]]
    assert positions == before
    assert center_block(units, truck(), moved) == moved


def test_mass_weighted_center_and_assumption():
    units = [unit("a", grossG=300), unit("b")]
    positions = [["a", 1500, 700, 0], ["b", 500, 150, 0]]
    assert projected(units, truck(), positions) == dict(
        xMm=1500, yMm=812.5, dxMm=0, dyMm=-187.5, centered=True,
        assumption="UNIFORM_UNIT_MASS", safetyCertified=False)


@pytest.mark.parametrize("x,y,passes", [
    (350, 550, True), (2150, 950, True), (349, 550, False),
    (2151, 950, False), (350, 549, False), (2150, 951, False),
])
def test_inclusive_center_thresholds(x, y, passes):
    assert projected([unit()], truck(), [["a", x, y, 0]])["centered"] is passes
