"""合成票独立检查，不读取企业样本或调用货物生成器。"""
import json
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.linyi_service import unit_check


CFG = json.loads(Path(unit_check.__file__).with_name("design.json").read_text(encoding="utf-8"))["carrier"]
TRUCK = dict(mm=[5000, 2400, 2500], door_mm=[2200, 2400], payload_g=2_000_000, limit_mm3=20_000_000_000)


def _unit(carrier, first, count, grams, tare, volume, mm, article, grid, lift=85):
    return dict(id=f"u{first}", first=first, last=first + count - 1, pieces=count,
                netG=grams, tareG=tare, grossG=grams + tare, declaredMm3=volume,
                carrier=carrier, mm=mm, articleMm=article, grid=grid, liftMm=lift)


def _bill(*units, kind="NEW"):
    return dict(id="sample", kind=kind, hard=False, units=list(units),
                pieces=sum(u["pieces"] for u in units), weightG=sum(u["netG"] for u in units),
                declaredMm3=sum(u["declaredMm3"] for u in units))


def _totes():
    return _bill(_unit("TOTE", 1, 4, 40_002, 16_000, 32_000_002, [600, 400, 1440],
                       [205] * 3, [1, 1, 4]),
                 _unit("TOTE", 5, 1, 10_000, 4000, 8_000_000, [600, 400, 360],
                       [205] * 3, [1, 1, 1]))


def _skid(count, grams, layers, z=500, nx=2, ny=1):
    return _bill(_unit("SKID", 1, count, grams, 27_000, z**3 * count,
                       [1200, 1000, 180 + layers * z], [z] * 3, [nx, ny, layers], 105))


def test_partial_tote_and_prefix_remainders_are_counted_without_mutation():
    bill = _totes()
    original = deepcopy(bill)
    assert unit_check.check_bill(bill, TRUCK, CFG) == dict(orders=1, units=2, pieces=5, checkedPieces=5)
    assert bill == original
    bill["units"][1]["grid"][2] = 4
    assert unit_check.check_bill(bill, TRUCK, CFG)["checkedPieces"] == 5
    for fields in (("netG", "grossG"), ("declaredMm3",)):
        bill = _totes()
        for field in fields:
            bill["units"][0][field] -= 1
            bill["units"][1][field] += 1
        with pytest.raises(ValueError, match="分件"):
            unit_check.check_bill(bill, TRUCK, CFG)


@pytest.mark.parametrize("change", [
    dict(first=True), dict(last=3), dict(netG=40_003), dict(grossG=56_003),
    dict(tareG=4000, grossG=44_002), dict(liftMm=84), dict(mm=[600, 400, 1439]),
    dict(grid=[2, 1, 2]), dict(grid=[1, 1, 3]), dict(grid=[1, 1, 5]),
    dict(grid=[1, True, 4]), dict(articleMm=[200] * 3), dict(articleMm=[210] * 3),
    dict(articleMm=[201] * 3), dict(articleMm=[205, 205, 200]), dict(carrier="LOOSE"),
])
def test_unit_tampering(change):
    bill = _totes()
    bill["units"][0].update(change)
    with pytest.raises(ValueError):
        unit_check.check_bill(bill, TRUCK, CFG)


def test_loose_long_parcels_exact_limits_and_partial_column():
    article = [650, 325, 325]
    volume = 650 * 325 * 325
    bill = _bill(_unit("LOOSE", 1, 3, 75_000, 1100, 3 * volume, [690, 365, 1015], article, [1, 1, 3]),
                 _unit("LOOSE", 4, 1, 25_000, 1100, volume, [690, 365, 365], article, [1, 1, 1]))
    assert unit_check.check_bill(bill, TRUCK, CFG)["checkedPieces"] == 4
    for change in (dict(mm=[690, 365, 995]), dict(mm=[670, 365, 1015]),
                   dict(tareG=3300, grossG=78_300), dict(grid=[1, 1, 4])):
        bad = deepcopy(bill)
        bad["units"][0].update(change)
        with pytest.raises(ValueError):
            unit_check.check_bill(bad, TRUCK, CFG)
    with pytest.raises(ValueError, match="列净载"):
        unit_check.check_bill(bill, TRUCK, dict(CFG, loose=dict(CFG["loose"], maxColumnG=74_999)))


def test_skid_checks_actual_mass_above_each_piece_in_partial_layer():
    # 两个底件各 120001 g，第三件 120000 g。实际上压恰好达限。
    assert unit_check.check_bill(_skid(3, 360_002, 2), TRUCK, CFG)["checkedPieces"] == 3
    with pytest.raises(ValueError, match="上压"):
        unit_check.check_bill(_skid(3, 360_003, 2), TRUCK, CFG)
    # 每件 61 kg，单个上件通过，叠两件超限。
    with pytest.raises(ValueError, match="上压"):
        unit_check.check_bill(_skid(5, 305_000, 3), TRUCK, CFG)


@pytest.mark.parametrize("bill,reason", [
    (_skid(2, 65_000, 1, nx=3), "网格"),
    (_skid(2, 65_000, 2, nx=1), "网格"),
    (_skid(4, 160_000, 1), "层数"),
    (_skid(3, 99_000, 3, z=650, nx=1), "高度"),
    (_skid(4, 900_001, 1, z=450, ny=2), "净载"),
    (_skid(1, 450_001, 1, z=700, nx=1), "单件"),
    (_skid(1, 25_000, 1), "作业线"),
    (_skid(1, 2000, 1), "密度"),
])
def test_skid_grid_caps_and_admission(bill, reason):
    with pytest.raises(ValueError, match=reason):
        unit_check.check_bill(bill, TRUCK, CFG)


@pytest.mark.parametrize("kind,carrier", [("FORM", "BAG"), ("AUTO", "PALLET")])
def test_old_unit_keeps_legacy_shape_without_claiming_piece_evidence(kind, carrier):
    u = _unit(carrier, 1, 2, 8000, 9000, 10_000_000, [500, 500, 750], [199, 190, 98], None)
    bill = _bill(u, kind=kind)
    assert unit_check.check_bill(bill, TRUCK, CFG) == dict(orders=1, units=1, pieces=2, checkedPieces=0)
    with pytest.raises(ValueError, match="守恒"):
        unit_check.check_bill(dict(bill, weightG=8001), TRUCK, CFG)
    u["mm"] = [100, 100, 100]
    with pytest.raises(ValueError, match="外廓体积"):
        unit_check.check_bill(bill, TRUCK, CFG)


def test_isolation_and_hold_preserve_the_bill_denominator():
    bill = _totes()
    bill["hard"] = True
    with pytest.raises(ValueError):
        unit_check.check_bill(bill, TRUCK, CFG)
    bill["kind"] = "HOLD"
    with pytest.raises(ValueError):
        unit_check.check_bill(bill, TRUCK, CFG)
    bill["units"] = []
    assert unit_check.check_bill(bill, TRUCK, CFG) == dict(orders=1, units=0, pieces=5, checkedPieces=0)


def test_single_vehicle_and_independent_sweep(monkeypatch):
    bill = _totes()
    with pytest.raises(ValueError, match="单车"):
        unit_check.check_bill(bill, dict(TRUCK, payload_g=70_001), CFG)
    monkeypatch.setattr(unit_check.strip, "pack", lambda units, vehicle: dict(
        placements=[["u1", 300, 200, 0], ["u5", 1200, 200, 0]]))
    with pytest.raises(ValueError, match="扫掠"):
        unit_check.check_bill(bill, TRUCK, CFG)
