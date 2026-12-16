"""仅用合成车批和本地仿真车型目录。无需企业表。"""
import json
from math import prod

import pytest

from experiments.linyi_continuous import fleet


def _batch(i, **updates):
    return dict(发车批次=f"private-batch-{i}", 任务号=f"private-task-{i}", 车长=13, 车辆来源="合同",
                发车时间="2026-03-31 23:59:59", 车费合计=7000, 现付车费=6000, 现付油卡费=1000,
                到付车费=None, 回付车费="", 总运费=11111, 备注="private-note") | updates


def _data(monkeypatch, rows):
    tables = dict(F08=[dict(发车批次="private-old", 发车时间="2025-07-10 12:00:00", 需求车型="普通货车",
                            运输费合计=81, 现付运输费=81, 现付油卡费="", 到付运输费="", 回付运输费="")],
                  F09=rows, F10=[_batch(100, 发车时间="2026-04-01 00:00:00", 车费合计=99)])
    monkeypatch.setattr(fleet, "_records", lambda spec, fields: tables[spec["source"]])
    return {key: dict(source=key, valid=len(value), sha256="mock") for key, value in tables.items()}


def test_prior_only_fee_and_anchor(monkeypatch):
    inputs = _data(monkeypatch, [_batch(1), _batch(2, 车费合计="", 任务号=None),
                                 _batch(3, 发车时间=None), _batch(4, 车长=13.75),
                                 _batch(5, 车长="", 车辆来源="", 车费合计=1200, 现付车费=200)])
    stats, anchor = fleet._audit(inputs)
    assert anchor == dict(n=1, min_fen=700000, median_fen=700000, max_fen=700000)
    assert stats["F08"]["prior_parts_matched"] == 1
    assert stats["F10"]["prior"] == 0 and stats["F10"]["on_or_after"] == 1
    prior = stats["F09"]
    assert (prior["prior"], prior["missing_departure"], prior["prior_price_missing"]) == (4, 1, 1)
    assert prior["prior_by_length_mm"]["13000"]["rows"] == 2
    assert prior["prior_by_length_mm"]["13750"]["n"] == 1
    assert prior["prior_by_length_mm"]["unknown"]["n"] == 1
    assert "private" not in json.dumps(stats)


@pytest.mark.parametrize("rows, error", [
    ([_batch(1), _batch(1)], "发车批次"),
    ([_batch(1), _batch(2, 任务号="private-task-1", 车长="")], "单批任务"),
    ([_batch(1, 车辆来源="")], "锚点"),
    ([_batch(1, 现付车费=6001)], "分项"),
    ([_batch(1, 车费合计="7000.001")], "整分"),
    ([_batch(1, 车长="13.0001")], "毫米"),
    ([_batch(1, 发车时间="2026-03-31")], "时间"),
])
def test_bad_history_is_rejected(monkeypatch, rows, error):
    with pytest.raises(ValueError, match=error):
        fleet._audit(_data(monkeypatch, rows))


def test_hash_and_curve_guard():
    with pytest.raises(ValueError, match="SHA-256"):
        fleet._verified(fleet.CATALOG, "bad", "车型目录")
    catalog = json.loads(fleet.CATALOG.read_bytes())
    catalog["vehicles"][0]["freight"] = 1  # 4.2 米外推价将为负数
    with pytest.raises(ValueError, match="递增"):
        fleet._curve(catalog)
    with pytest.raises(ValueError, match="口径"):
        fleet._curve(dict(catalog, primary_quote="xz_freight"))


def test_finite_sources_and_buyer_slot(monkeypatch):
    inventory = fleet.ROOT / "tests/fixtures/linyi_public/inventory.json"
    monkeypatch.setattr(fleet, "INVENTORY", inventory)
    monkeypatch.setattr(fleet, "INVENTORY_HASH", "6a6113ab7d06a3af7686854d226f5af178b6a230779ee5f58b596c6f3994698a")
    _data(monkeypatch, [_batch(1, 车费合计=7300, 现付车费=6300)])
    _assert_finite_sources_and_buyer_slot()
    monkeypatch.setattr(fleet, "INVENTORY_HASH", "0" * 64)
    with pytest.raises(ValueError, match="SHA-256"):
        fleet.build()


def test_finite_sources_and_buyer_slot_controlled(monkeypatch):
    import os
    from pathlib import Path
    archive = os.environ.get("LY_RESEARCH_ARCHIVE")
    if archive is not None:
        monkeypatch.setattr(fleet, "INVENTORY", Path(archive).resolve(strict=True) / fleet.INVENTORY.relative_to(fleet.ROOT))
    elif not fleet.INVENTORY.exists():
        pytest.skip("Controlled fleet check requires the frozen inventory.json")
    monkeypatch.setattr(fleet, "_audit", lambda registry: ({}, dict(median_fen=730000)))
    _assert_finite_sources_and_buyer_slot()


def _assert_finite_sources_and_buyer_slot():
    rows, evidence = fleet.build()
    assert (rows, evidence) == fleet.build()
    assert evidence["actual_profit"] is None and evidence["actual_quote"] is None
    assert len(rows) == len({r["code"] for r in rows}) == 15
    assert sum(r["quantity"] for r in rows) == 25
    assert [r["full_mm"][0] for r in rows[::3]] == [4200, 6800, 9600, 13000, 17500]
    assert [r["cost_fen"] for r in rows[::3]] == [566680, 619299, 675964, 730000, 823048]
    assert rows[-3]["limit_mm3"] == 128_625_000_000 and rows[-3]["payload_g"] == 40_000_000
    for contract, hired, slot in zip(rows[::3], rows[1::3], rows[2::3]):
        group = (contract, hired, slot)
        assert [r["source"] for r in group] == ["CONTRACT", "HIRED", "SLOT"]
        assert [r["response_s"] for r in group] == [1800, 7200, 3600]
        assert [r["quantity"] for r in group] == [2, 2, 1]
        assert all(r["turn_s"] == 172800 and r["limit_mm3"] <= prod(r["mm"]) for r in group)
        assert hired["cost_fen"] > contract["cost_fen"] == slot["cost_fen"]
        assert contract["slot_cost_fen"] is hired["slot_cost_fen"] is None
        assert slot["slot_cost_fen"] == (3 * contract["cost_fen"] + 2) // 5
        assert slot["full_mm"] == contract["mm"] == hired["mm"]
        assert slot["mm"][0]*2 == slot["full_mm"][0] and slot["mm"][1:] == contract["mm"][1:]
        assert slot["door_mm"] == contract["door_mm"]
        for key in ("limit_mm3", "payload_g"):
            assert slot[key] * 2 == slot["full_" + key] == contract[key]
