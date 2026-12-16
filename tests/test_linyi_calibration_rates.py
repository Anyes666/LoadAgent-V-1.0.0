"""合成车批。无需企业台账，不生成实验产物。"""
from fractions import Fraction
import json

import pytest

from experiments.linyi_calibration import rates


def _row(i, fee=400, **overrides):
    return dict(发车批次=f"private-batch-{i}", 发车时间="2026-03-31 23:59:59", 发车部门="private-a",
                到达部门="private-b", 车辆线路="private-route", 车辆来源="合同", 车长=13, 任务号=f"private-task-{i}",
                总单数=5, 装车件数=9, 装车重量=2000, 装车体积=4, 车费合计=fee,
                现付车费=fee, 现付油卡费=None, 到付车费=None, 回付车费=None, 单车毛利=-100,
                总运费=850, 运费=800, 前端支出=30, 后端支出=30, 接货费支出=10, 平均吨价=400, 平均方价=200) | overrides


def _audit(monkeypatch, f09, f10=(), f08=()):
    tables = dict(F08=f08, F09=f09, F10=f10)
    monkeypatch.setattr(rates.fleet, "_records", lambda spec, fields: tables[spec["source"]])
    registry = {key: dict(valid=len(rows), source=key, sha256="mock") for key, rows in tables.items()}
    return rates._aggregate(registry, {"private-b": "L01-P01", "private-c": "L02-P01"})


def test_original_precision_and_frozen_interpolation():
    for n, quartiles in [(14, ([13, 4], [13, 2], [39, 4])), (27, ([13, 2], [13, 1], [39, 2]))]:
        result = rates._rate(list(reversed(range(n))), [1] * n)
        assert tuple(result[k] for k in ("q25", "q50", "q75")) == quartiles
    assert rates._rate([1, 2, 3], [3, 3, 3])["q25"] == [1, 2]
    assert rates._rate([1, 2], [3, 3])["q50"] is None


def test_window_excludes_unobserved_before_task_grouping(monkeypatch):
    old = dict(发车批次="private-old", 发车时间="2025-07-01 12:00:00", 网点="private-x", 到站="private-c",
               车辆线路="private-line", 装车重量=2000, 装车体积=4, 总单数=2, 装车件数=3, 运输费合计=50,
               现付运输费=10, 现付油卡费="", 到付运输费=40, 回付运输费=None, 单车毛利=None, 实际运费=90)
    first = [_row(1), _row(2), _row(3, 任务号=None), _row(4, 到达部门="private-missing")]
    second = [_row(5, None, 任务号="private-task-1"), _row(6, 发车时间=None, 任务号="private-task-2"),
              _row(7, 发车时间="2026-04-01 00:00:00", 任务号="private-task-2", 装车重量=0)]
    out = _audit(monkeypatch, first, second, [old])
    assert "private" not in json.dumps(out)
    assert out["sources"]["F10"]["undated"] == out["sources"]["F10"]["on_or_after"] == 1
    assert out["tasks"] == dict(tasks=3, single_batches=2, multi_batches=2, multi_tasks=1, missing_task=1)
    groups = out["rates"]
    assert (groups["all"]["n"], groups["all"]["unpriced"], groups["multi"]["n"]) == (4, 1, 1)
    assert groups["single_matched"]["n"] == groups["legacy_matched"]["n"] == 1
    assert groups["legacy"]["source_unknown"] == 1
    assert groups["all"]["directions"]["batches_by_lane"] == {"L01": 3}
    assert out["coverage"]["common_pairs"] == 0


def test_unit_fields_are_income_side_and_not_purchase(monkeypatch):
    data = [_row(i) for i in range(3)]
    out = _audit(monkeypatch, data)
    for field in ("平均吨价", "平均方价"):
        tests = out["checks"]["unit_prices"][field]
        assert tests["运费"] == dict(n=3, equal=3)
        assert tests["fee_fen"] == dict(n=3, equal=0)
    assert out["checks"]["freight_identity"] == dict(n=3, equal=3)
    assert out["checks"]["freight_margin"]["residual_fen"]["q50"] == 50000
    sample = out["rates"]["single"]
    assert sample["purchase"]["tonne"]["q50"] == [20000, 1]
    assert sample["purchase"]["m3"]["q50"] == [10000, 1]
    assert sample["purchase"]["tickets"]["q50"] == [8000, 1]
    changed = [dict(row, 运费=100, 总运费=100, 平均方价=25, 平均吨价=50, 单车毛利=0) for row in data]
    revised = _audit(monkeypatch, changed)["rates"]["single"]
    assert revised["purchase"] == sample["purchase"]
    assert revised["carrier_requirement"] == sample["carrier_requirement"]


def test_cost_and_requirement_are_separate_on_weight_volume_and_tie(monkeypatch):
    data = [_row(1, 100, 装车重量=2000, 装车体积=2), _row(2, 300, 装车重量=1000, 装车体积=16),
            _row(3, 125, 装车重量=1250, 装车体积=4)]
    group = _audit(monkeypatch, data)["rates"]["single"]
    assert group["weight_dominant"] == group["volume_dominant"] == 1
    assert group["purchase"]["billable"]["q50"] == [6000, 1]
    assert group["carrier_requirement"]["billable"]["q50"] == [155000, 1]
    assert group["purchase"]["billable"]["weighted_mean"] == [70000, 11]
    assert group["carrier_requirement"]["billable"]["weighted_mean"] == [1270000, 11]
    # 前两条若为同批两票，分开取大为 7 吨，同批取大为 5.625 吨。
    assert 2 + 5 > max(3, rates.TONNES_PER_M3 * 18) == Fraction(45, 8)


@pytest.mark.parametrize("invalid", [
    [_row(1), _row(1)], [_row(1, 装车体积=0)], [_row(1, 总单数=0.1)], [_row(1, 现付车费=None)],
    [_row(1, fee=40.001)], [_row(1, 单车毛利=-20.001)], [_row(1, 发车时间="2026-03-31")],
])
def test_invalid_data_rejected(monkeypatch, invalid):
    with pytest.raises(ValueError):
        _audit(monkeypatch, invalid)
