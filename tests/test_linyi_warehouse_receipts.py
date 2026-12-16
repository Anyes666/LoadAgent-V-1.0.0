"""Synthetic examples only. No local batch or enterprise source is needed."""
from copy import deepcopy

import pytest
from experiments.linyi_warehouse.receipts import H, absent, audit_work, key, rows, sec


@pytest.mark.parametrize("text", ["重复,重复\n3,3\n", "甲,乙\n1\n", "甲,乙\n", "甲\n1,2\n"])
def test_reject_bad_table_shape(tmp_path, text):
    path = tmp_path / "test.csv"
    path.write_text(text, encoding="utf-8-sig")
    with pytest.raises(ValueError):
        rows(path)


def test_preserve_unknown_and_literal_zero(tmp_path):
    path = tmp_path / "test.csv"
    path.write_text('件,实付,参考\n1,,"0"\n', encoding="utf-8-sig")
    row, = rows(path)
    absent(row, "实付")
    with pytest.raises(ValueError):
        absent(row, "参考")
    with pytest.raises(ValueError):
        key([row, row], "件")
    with pytest.raises(ValueError):
        key([row], "实付")


def test_dates_cross_boundary():
    assert sec("2026-04-01T00:00:00") == 0
    assert sec("04-04 00:00:00") == H
    assert sec("2026-04-03T23:59:59") == H-1


def sample():
    settings = {"params": {"pools": {"REVIEW": 2}}, "scenarios": [{"id": "demo", "review": 1}]}
    locks = [{"主体": "X", "实例": "REVIEW.1", "持有起点秒": H-2, "释放秒": H+1, "占用秒": 3},
             {"主体": "Y", "实例": "REVIEW.1", "持有起点秒": H+1, "释放秒": H+4, "占用秒": 3}]
    tasks = [{"主体": x["主体"], "入队秒": x["持有起点秒"], "开始秒": x["持有起点秒"]+1,
              "完成秒": x["释放秒"], "等待秒": 1, "服务秒": 2, "同时占用的资源": x["实例"], "直接人工秒": 2}
             for x in locks]
    assets = [{"资源类型": "REVIEW", "容量": 1, "作业次数": 2, "活动秒": 4, "持有秒": 6, "前72小时活动秒": 1,
               "前72小时持有秒": 2, "前72小时供给秒": H}]
    return {"资源持有": locks, "逐项作业": tasks, "资源用量": assets}, settings


def test_half_open_end_and_labor():
    tables, settings = sample()
    assert audit_work(tables, "demo", settings) == 4


@pytest.mark.parametrize("table,patch", [
    ("资源持有", {"释放秒": H+2, "占用秒": 4}),
    ("资源持有", {"主体": "Y"}),
    ("资源持有", {"实例": "REVIEW.2"}),
    ("逐项作业", {"同时占用的资源": "REVIEW.1 | REVIEW.1"}),
    ("逐项作业", {"直接人工秒": 3}),
    ("逐项作业", {"等待秒": 2}),
    ("资源用量", {"前72小时活动秒": 2}),
    ("资源用量", {"持有秒": 4}),
])
def test_reject_export_mismatch(table, patch):
    original, cfg = sample()
    changed = deepcopy(original)
    changed[table][0].update(patch)
    with pytest.raises(ValueError):
        audit_work(changed, "demo", cfg)
