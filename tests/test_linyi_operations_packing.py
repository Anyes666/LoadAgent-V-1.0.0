"""Synthetic loads only. No archived tickets, scheduler or external services."""
from copy import deepcopy

import pytest

from experiments.linyi_operations import packing
from experiments.linyi_operations.packing import layout


TRUCK = dict(mm=[9600, 2450, 3000], door_mm=[2400, 2900],
             payload_g=18_000_000, limit_mm3=70_560_000_000)


def unit(key, family="PALLET", *, h=1000, grams=500_000):
    return dict(id=key, carrier=family, mm=[1200, 1000, h], grossG=grams)


def test_combined_sequence_and_resource_limits(monkeypatch):
    bag = dict(unit("B.1", "BAG"), mm=[1400, 1200, 1000])
    rows = [unit("A.1"), unit("A.2"), bag, unit("C.1"), unit("C.2"), unit("C.3")]
    before = deepcopy(rows)
    trace = []
    clear = packing._clear

    def observe(body, parked):
        trace.append((body.role, body.x, body.z, len(parked)))
        return clear(body, parked)

    monkeypatch.setattr(packing, "_clear", observe)
    exact = dict(TRUCK, payload_g=3_190_000, limit_mm3=8_144_000_000)
    assert layout(rows, exact, mix=True, tier=True) == dict(
        positions=[["A.1", 8250, 725, 0], ["A.2", 8250, 725, 1350],
                   ["B.1", 6700, 625, 0], ["C.1", 5350, 725, 0],
                   ["C.2", 5350, 725, 1350], ["C.3", 4100, 725, 0]],
        grossG=3_190_000, outerMm3=8_144_000_000, lengthMm=5000,
        decks=[2, 5], dividers=[3, 4])
    assert rows == before
    expected = [("floor", 8250, 0, 0), ("deck", 8250, 1250, 1), ("upper", 8250, 1350, 2),
                ("divider", 8150, 0, 3), ("floor", 6700, 0, 4), ("divider", 6600, 0, 5),
                ("floor", 5350, 0, 6), ("deck", 5350, 1250, 7), ("upper", 5350, 1350, 8),
                ("floor", 4100, 0, 9)]
    assert trace == expected + expected[::-1]
    # 配层规则强制执行。整车超限时，不能自行拆层或更换顺序绕过。
    for field in ("payload_g", "limit_mm3"):
        short = dict(exact, **{field: exact[field] - 1})
        assert layout(rows, short, mix=True, tier=True) is None
        assert layout(rows, short, mix=True)["decks"] == []


def test_ends_gaps_center_and_unit_count():
    rows = [unit(f"A.{i}") for i in range(1, 9)]
    assert layout([], TRUCK) is None
    assert layout(rows, TRUCK, tier=True) is None
    assert layout(rows[:7], TRUCK, tier=True)["decks"] == [2, 4, 6]
    exact = dict(TRUCK, mm=(9000, 2449, 3000))
    out = layout(rows[:7], exact)
    assert out["positions"] == [[u["id"], 7650 - i * 1250, 724.5, 0]
                                for i, u in enumerate(rows[:7])]
    assert out["lengthMm"] == 8400
    assert layout(rows[:7], dict(TRUCK, mm=[8999, 2450, 3000])) is None


@pytest.mark.parametrize("family", ["BAG", "DRUM", "LONG", "PANEL", "COIL", "ODD"])
def test_family_rules(family):
    rows = [unit("S.1", family), unit("S.2", family)]
    assert layout(rows, TRUCK, mix=True, tier=True)["decks"] == []
    mixed = [unit("A.1"), *rows]
    assert layout(mixed, TRUCK) is None
    if family == "BAG":
        assert layout(mixed, TRUCK, mix=True)["dividers"] == [2]
        assert layout([*mixed, unit("X.1", "DRUM")], TRUCK, mix=True) is None
    else:
        assert layout(mixed, TRUCK, mix=True) is None


def test_divider_has_its_own_lift_and_width_checks():
    rows = [unit("A.1"), unit("B.1", "BAG")]
    exact = dict(TRUCK, mm=[2850, 1400, 1685], door_mm=[1400, 1685])
    assert layout(rows, exact, mix=True)["positions"][-1][1] == 150
    for correction in (dict(door_mm=[1399, 1685]), dict(door_mm=[1400, 1684]),
                       dict(mm=[2849, 1400, 1685]), dict(mm=[2850, 1399, 1685])):
        assert layout(rows, dict(exact, **correction), mix=True) is None


@pytest.mark.parametrize("family, lift", [("PALLET", 105), ("BAG", 85)])
def test_lift_at_door_and_inside(family, lift):
    u = unit("A.1", family, h=2900 - lift)
    assert layout([u], TRUCK)
    assert layout([u], dict(TRUCK, mm=[9600, 2450, 2899])) is None
    assert layout([u], dict(TRUCK, door_mm=[999, 2900])) is None
    u["mm"][2] += 1
    assert layout([u], TRUCK) is None


def test_pairing_is_immediate_and_only_with_a_free_floor_pallet():
    bottom = unit("A.1", h=1100, grams=750_000)
    upper = unit("A.2", h=1445, grams=750_000)
    assert layout([bottom, upper], TRUCK, tier=True)["decks"] == [2]
    short = dict(TRUCK, mm=[9600, 2450, 2899])
    assert layout([bottom, upper], short, tier=True)["decks"] == []
    for row in ([unit("A.1", h=1101), upper], [bottom, unit("A.2", h=1446)],
                [dict(bottom, grossG=750_001), upper], [bottom, dict(upper, grossG=750_001)],
                [dict(bottom, mm=[1200, 999, 1100]), upper], [bottom, dict(upper, mm=[1201, 1000, 1445])],
                [bottom, unit("AA.2")], [bottom, unit("B.1"), upper]):
        assert layout(row, TRUCK, tier=True)["decks"] == []
    failed_first = [unit("A.1", h=1101), unit("A.2"), unit("A.3")]
    assert layout(failed_first, TRUCK, tier=True)["decks"] == [3]


def test_static_fit_does_not_imply_path_or_support():
    lower = packing._Body("floor", 8250, 0, (1200, 1000, 1000), 105, 500_000)
    deck = packing._Body("deck", 8250, 1250, (1200, 1000, 100), 85, 60_000)
    top = lower._replace(role="upper", z=1350)
    near = lower._replace(x=7000)
    assert packing._replay([lower, deck, top, near], TRUCK)
    assert not packing._replay([near, lower], TRUCK)  # 终点不交，平移段穿过门侧单元。
    assert not packing._replay([lower, top], TRUCK)
    assert not packing._replay([lower, deck, top._replace(z=1351)], TRUCK)
    assert not packing._replay([lower, deck, top._replace(x=8249)], TRUCK)
    low = near._replace(mm=(1200, 1000, 105))
    assert packing._clear(lower, [low])  # 水平段只接触。
    assert not packing._clear(lower, [low._replace(x=7100)])  # 落放段相交。


@pytest.mark.parametrize("patch", [
    {"id": value} for value in ("", ".1", "A.0", "A.01", "A.１", "A.1.1", "A.1\n", "A .1", None)
] + [
    dict(mm=[1200, True, 1000]), dict(mm=[1200, 1000]), dict(mm=[1200, 0, 1]),
    dict(mm=[1200, 1000, -1]), dict(mm=[1200, 1000, 2**31]), dict(grossG=0),
    dict(grossG=500000.0), dict(grossG=True), dict(carrier=[]), dict(carrier="UNKNOWN"),
])
def test_invalid_unit_is_a_data_error(patch):
    with pytest.raises(ValueError, match="units"):
        layout([dict(unit("A.1"), **patch)], TRUCK)


def test_bad_inputs_are_never_silently_coerced():
    rows = [unit("A.1")]
    for truck in (None, {}, dict(TRUCK, door_mm=[2400]), dict(TRUCK, payload_g=False),
                  dict(TRUCK, limit_mm3=2**63), dict(TRUCK, mm=[1, 1, 1.0])):
        with pytest.raises(ValueError, match="truck"):
            layout(rows, truck)
    for bad in (None, [None], [{}], rows * 2):
        with pytest.raises(ValueError, match="units"):
            layout(bad, TRUCK)
    for options in (dict(mix=1), dict(tier="false")):
        with pytest.raises(ValueError, match="mix"):
            layout(rows, TRUCK, **options)
