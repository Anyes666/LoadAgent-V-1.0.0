"""Synthetic workbooks exercise F11 joins without opening controlled enterprise files."""

from datetime import date, datetime
import json

import pytest
from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from experiments.linyi_continuous import lineage


def _example(tmp_path, issue):
    book = Workbook()
    sheet = book.active
    sheet.title = "Test F11"
    columns = dict(lineage.COLUMNS)
    for i, field in enumerate((*lineage.PAY, *lineage.DEDUCT), 45):
        columns[field] = get_column_letter(i)
    for field, letter in columns.items():
        sheet[f"{letter}1"] = field

    opening = datetime(2026, 4, 1, 12, 34, 56)
    for field, value in {
        "运单号": "sample secret waybill", "开单时间": opening, "目的网点": "sample plant",
        "货物名称": "sample restricted cargo", "件数": 2, "重量": 3.125, "体积": .222,
        "合计运费": 100, "到付": 100, "净运费": 80, "送货费": 20, "结算干线费": 15.34,
    }.items():
        sheet[f"{columns[field]}2"] = value
    outside = {"运单号": "sample outside waybill", "开单时间": opening, "目的网点": "another plant"}
    for field, value in outside.items():
        sheet[f"{columns[field]}3"] = value

    if issue == "opened":
        sheet["E2"] = opening.replace(second=55)
    if issue == "timezone":
        sheet["E2"] = "2026-04-01T12:34:56+08:00"
    if issue == "duplicate":
        sheet["C3"] = sheet["C2"].value
    if issue == "extra":
        sheet["G3"] = sheet["G2"].value
    if issue == "moved_ap":
        sheet["AP1"] = "入库时间"
    if issue == "deduction":
        sheet[f"{columns['送货费']}2"] = 19
    if issue == "subfen":
        sheet["AN2"] = 79.999
    if issue == "amount":
        sheet["AN2"] = 79
    if issue == "weight":
        sheet["L2"] = 3.124
    if issue == "point":
        sheet["G2"] = sheet["G3"].value

    workbook = tmp_path / "F11.xlsx"
    book.save(workbook)
    book.close()
    source_sha = lineage.old.digest(workbook)
    ref = dict(ticket="C0001", row=2, sha256=source_sha)
    bill = dict(id="C0001", pieces=2, weightG=3125, declaredMm3=222000000, stop="L01-P01", lane="L01",
                reason="UNRESOLVED", route="HOLD", hint="OTHER", flags=[], kind="HOLD", signals=[],
                generic=False, hard=False)
    frozen = dict(opened=opening.isoformat(), stop=bill["stop"], lane=bill["lane"], pieces=2, weight_g=3125,
                  declared_mm3=222000000, flags=[], route="HOLD", hint="OTHER", history={"status": "UNKNOWN"})
    key = dict(group="REMAINDER", redFlags=[], hint="OTHER", hard=False, generic=False, ref="UNKNOWN",
               fees=dict(freightFen=10000, netFreightFen=8000, settledLineFen=1534, reportedTicketFen=None),
               oldKind="HOLD", oldReason="UNRESOLVED", oldSignals=[], oldRoute="HOLD", oldHint="OTHER")
    if issue == "classification":
        key["oldKind"] = "FORM"
    spec = dict(sheet="Test F11", valid=2, sha256=source_sha)
    return (workbook, spec, {"C0001": ref}, {"sample plant": "L01-P01"}, {"C0001": bill},
            {"C0001": frozen}, {"C0001": key}, date(2026, 4, 1))


def test_reconcile_f11_for_one_day_and_keep_only_private_row_fields(tmp_path):
    inputs = _example(tmp_path, "")
    index, days, quantities, fees = lineage._workbook(*inputs)
    assert days == {"2026-04-01": 2}
    assert quantities == {"pieces": 2, "weightG": 3125, "declaredMm3": 222000000}
    assert fees["合计运费"] == {"n": 1, "sum_fen": 10000}
    assert fees["净运费"] == {"n": 1, "sum_fen": 8000}
    assert fees["单票毛利"] == {"n": 0, "sum_fen": None}
    assert index == {"C0001": {"source": "F11", "row": 2, "source_sha256": inputs[1]["sha256"],
                               "opened_s": 45296, "name_group": "REMAINDER"}}
    assert "sample" not in json.dumps((index, days, quantities, fees))


@pytest.mark.parametrize(("issue", "error"), [
    ("opened", "开单时间或目的点"), ("timezone", "开单时间缺失"), ("duplicate", "运单身份重复"),
    ("extra", "筛选结果不符"), ("point", "筛选结果不符"), ("moved_ap", "表头缺列"),
    ("deduction", "分项未勾稽"), ("subfen", "精确表示为分"), ("amount", "票侧金额不符"),
    ("weight", "申报数量不符"), ("classification", "货形分类不符"),
])
def test_reject_incorrect_source_reconciliation(tmp_path, issue, error):
    with pytest.raises(ValueError, match=error):
        lineage._workbook(*_example(tmp_path, issue))


def test_digest_and_controlled_folder_reject_changes(tmp_path, monkeypatch):
    controlled = tmp_path / "vault"
    controlled.mkdir()
    path = controlled / "source"
    path.write_text("fixed", encoding="utf-8")
    before = lineage.old.digest(path)
    monkeypatch.setattr(lineage, "ENTERPRISE", controlled)
    assert lineage._pin("source", lineage._controlled(path), before) == path
    path.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="资料版本不符"):
        lineage._pin("source", path, before)
    with pytest.raises(ValueError, match="受控企业数据目录"):
        lineage._controlled(tmp_path / "source")
