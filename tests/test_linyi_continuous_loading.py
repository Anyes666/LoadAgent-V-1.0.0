"""固定前缀装载的合成边界。无企业数据和仿真引擎。"""
from copy import deepcopy

import pytest

from experiments.linyi_continuous.loading import plan


TRUCK = dict(mm=[3000, 2000, 1600], door_mm=[1800, 1500], payload_g=10_000,
             limit_mm3=8_000_000_000)


def unit(i=1, mass=100, mm=(500, 800, 600)):
    return dict(id=f"template.{i}", mm=list(mm), grossG=mass, liftMm=100,
                carrier="PALLET", first=i, last=i, pieces=1,
                times=dict(POSITION=8, PRESENT=23, LOAD=41))


def bill(key, *units, kind="AUTO"):
    return dict(id=key, kind=kind, units=list(units), pieces=sum(u["pieces"] for u in units))


def test_same_template_retains_identifiers_exact_fit_and_no_mutation():
    u = unit(mm=(500, 825, 1400))
    queue = [bill(str(i), u) for i in range(11)]
    before = deepcopy(queue)
    truck = dict(TRUCK, payload_g=1000, limit_mm3=5_775_000_000)
    result = plan(queue, truck)
    rows = result["placements"]
    assert result["count"] == result["cycles"] == len(rows) == 10
    assert [p["order_id"] for p in rows] == [str(i) for i in range(10)]
    assert {p["template_id"] for p in rows} == {u["id"]}
    assert len({p["unit_id"] for p in rows}) == 10
    assert [(p["x_mm"], p["y_mm"], p["z_mm"]) for p in rows] == [
        (x, y, 0) for x in (2350, 1800, 1250, 700, 150) for y in (150, 1025)]
    assert result["mass_g"] == 1000 and result["volume_mm3"] == 5_775_000_000
    assert result["area_mm2"] == 4_125_000
    assert result["projection"]["centered"] and not result["projection"]["safetyCertified"]
    assert result["load_s"] == 10 * (8 + 23 + 41) + 2 * 3 * (3 + 3 + 2 + 1 + 1)
    assert queue == before


@pytest.mark.parametrize("changes", [
    dict(payload_g=299), dict(limit_mm3=719_999_999), dict(mm=[1349, 2000, 1600]),
])
def test_never_split_or_skip_second_order(changes):
    a, b, c = bill("a", unit()), bill("b", unit(), unit(2)), bill("c", unit())
    truck = dict(TRUCK, **changes)
    assert plan([a, b, c], truck) == plan([a], truck)
    assert plan([a, c], truck)["count"] == 2


@pytest.mark.parametrize("mm", [(2701, 500, 600), (500, 1701, 600), (500, 800, 1401)])
def test_no_turn_and_lift_clearance(mm):
    assert plan([bill("a", unit(mm=mm)), bill("b", unit())], TRUCK) is None
    assert plan([bill("b", unit())], dict(TRUCK, mm=[3000, 2000, 699])) is None


def test_hold_and_empty_block_head():
    assert plan([], TRUCK) is None
    for first in (bill("a"), bill("a", unit(), kind="HOLD"), dict(bill("a", unit()), hard=True)):
        assert plan([first, bill("b", unit())], TRUCK) is None


def test_lateral_projection_boundary_and_longest_prefix_recentered():
    a = bill("a", unit(mass=25))
    exact = plan([a, bill("b", unit(mass=9))], TRUCK)
    assert exact["count"] == 2 and exact["projection"]["dyMm"] == -200
    b = bill("b", unit(mass=8))
    assert plan([a, b], TRUCK) == plan([a], TRUCK)
    assert plan([bill("a", unit(mass=25), unit(2, mass=8))], TRUCK) is None
    # 第三票另起一排，整车横偏复归。不能因第二票单独追加时偏重就永久停下。
    assert plan([a, b, bill("c", unit(mass=25))], TRUCK)["count"] == 3


@pytest.mark.parametrize("heavy", [1, 5])
def test_longitudinal_projection_both_boundaries(heavy):
    def fill(grams):
        return bill("a", *(unit(i, mass=grams if i == heavy else 2, mm=(500, 1000, 600))
                           for i in range(1, 6)))
    assert abs(plan([fill(47)], TRUCK)["projection"]["dxMm"]) == 900
    assert plan([fill(48)], TRUCK) is None


def test_loose_every_box_and_form_one_cycle_distinct_recipes():
    loose = dict(unit(), carrier="LOOSE", first=1, last=3, pieces=3, articleMm=[400]*3,
                 mm=[440, 440, 1240], grid=[1, 1, 3], times=dict(POSITION=8, PRESENT=26, LOAD=112))
    form = dict(unit(), carrier="DRUM", last=4, pieces=4,
                times=dict(POSITION=9, FORM_PRESENT=30, FORM_LOAD=70))
    result = plan([bill("a", loose, kind="NEW"), bill("b", form, kind="FORM")], TRUCK)
    a, b = result["placements"]
    assert a["cycles"] == 3 and b["cycles"] == 1 and result["cycles"] == 4
    assert a["steps"] == [
        dict(first=i, last=i, z_mm=400*i-380, top_mm=400*i+20,
             position_s=8, present_s=26, load_return_s=70)
        for i in (1, 2, 3)]
    assert b["steps"] == [dict(first=1, last=4, z_mm=0, top_mm=600,
                               position_s=9, present_s=30, load_return_s=76)]
    assert result["load_s"] == a["load_s"] + b["load_s"] == 3 * 104 + 115
    loose["grid"][-1] = 2
    with pytest.raises(ValueError):
        plan([bill("a", loose, kind="NEW")], TRUCK)


def test_bad_keys_mass_and_piece_sequence():
    a = bill("a", unit())
    for orders in ([a, a], [bill("b", unit(), unit())], [bill("b", unit(2))],
                   [dict(a, pieces=2)], [bill("a", dict(unit(), netG=90, tareG=11))]):
        with pytest.raises(ValueError):
            plan(orders, TRUCK)
