"""Reconcile synthetic workbook rows without accessing enterprise files."""

from datetime import datetime
import json

from openpyxl import Workbook
import pytest

from experiments.linyi_calibration import revenue
from experiments.linyi_operations import income


@pytest.fixture
def revenue_inputs(tmp_path, monkeypatch):
    book = Workbook()
    sheet = book.active
    opening = datetime(2025, 1, 1, 9, 15)
    header = ("运单号", "开单时间", "结算状态", *revenue.FIELDS)
    sheet.append(header)
    data = [
        dict(运单号="synthetic-private-a", 开单时间=opening, 结算状态="部分结算",
             合计运费=100.50, 净运费=80.50, 到付=100.50, 送货费=8, 结算外转费=7, 现返=3, 欠返=2,
             结算送货费=5, 前端支出=6, 后端支出=15, 结算干线费=29, 单票毛利=23),
        dict(运单号="synthetic-private-b", 开单时间=opening, 结算状态="未结算",
             合计运费=50, 净运费=30, 现付=10, 到付=40, 结算外转费=20, 结算干线费=40, 代收货款=999),
        dict(运单号="synthetic-private-c", 开单时间=opening, 结算状态="已结算",
             合计运费=25, 净运费=25, 到付=25, 前端支出=0, 结算干线费=26, 单票毛利=-2),
        dict(运单号="synthetic-private-outside", 开单时间=opening, 结算状态="未结算", 合计运费=50),
    ]
    for record in data:
        sheet.append([record.get(field) for field in header])
    workbook = tmp_path / "synthetic-accounting.xlsx"
    book.save(workbook)
    book.close()

    sha = revenue.digest(workbook)
    inventory = tmp_path / revenue.INVENTORY
    inventory.parent.mkdir(parents=True)
    inventory.write_text(json.dumps([dict(source="F11", file=workbook.name, sheet=sheet.title, sha256=sha)]),
                         encoding="utf-8")
    monkeypatch.setattr(income, "ENTERPRISE", tmp_path)
    monkeypatch.setattr(revenue, "ROOT", tmp_path)
    templates = [
        dict(id="alias-a", path="ORDINARY", hard=False, freightFen=10050, netFreightFen=8050),
        dict(id="alias-b", path="BLOCKED", hard=True, freightFen=5000, netFreightFen=3000),
        dict(id="alias-c", path="BLOCKED", hard=False, freightFen=2500, netFreightFen=2500),
    ]
    index = {template["id"]: dict(source="F11", source_sha256=sha, row=row, opened_s=33300)
             for row, template in enumerate(templates, 2)}
    return templates, index, workbook


def test_f11_audit_separates_fee_types_and_preserves_unknowns(revenue_inputs):
    templates, index, _ = revenue_inputs
    public, private = revenue.audit(templates, index)
    assert public["n"] == 3
    assert public["amounts"]["合计运费"]["sum_fen"] == 17550
    assert public["amounts"]["净运费"]["sum_fen"] == 13550
    assert public["amounts"]["代收货款"]["sum_fen"] == 99900
    assert public["amounts"]["接货费"]["sum_fen"] is None
    assert public["amounts"]["单票毛利"] == dict(n=2, nonzero=2, negative=1, sum_fen=2100)
    assert public["by_disposition"]["BLOCKED"]["amounts"]["净运费"]["sum_fen"] == 5500
    assert public["blocked_breakdown"]["HARD_ISOLATION"]["n"] == 1
    assert public["by_settlement_status"]["已结算"]["amounts"]["合计运费"]["sum_fen"] == 2500

    equations = public["identities"]
    assert equations["合计运费＝现付＋到付＋回付＋月结＋货款扣"]["exact"] == 3
    net = equations["净运费＝合计运费－现返－欠返－送货费－结算外转费"]
    assert (net["exact"], net["nonzero_components_exact"]) == (3, 2)
    back = equations["后端支出＝送货费＋结算外转费"]
    assert (back["exact"], back["lhs_missing_with_nonzero_components"]) == (1, 1)
    assert equations["结算送货费＝送货费"]["lhs_less"] == 1
    assert equations["单票毛利＝合计运费－结算干线费"]["exact"] == 0
    assert equations["单票毛利＝合计运费－结算干线费"]["n"] == 2

    assert set(private) == set(index)
    assert set(private["alias-a"]) == set(revenue.FIELDS)
    assert private["alias-a"]["合计运费"] == 10050
    assert private["alias-b"]["单票毛利"] is None
    assert private["alias-c"]["前端支出"] == 0
    assert "synthetic-private" not in json.dumps((public, private))
    assert "alias-a" not in json.dumps(public)


@pytest.mark.parametrize(("issue", "error"), [
    ("duplicate", "来源行重复"), ("opened", "开单时刻"), ("amount", "模板金额"), ("file", "原表哈希"),
])
def test_f11_audit_checks_join_and_source_identity(revenue_inputs, issue, error):
    templates, index, workbook = revenue_inputs
    if issue == "duplicate":
        index["alias-b"]["row"] = index["alias-a"]["row"]
    if issue == "opened":
        index["alias-a"]["opened_s"] += 1
    if issue == "amount":
        templates[0]["netFreightFen"] += 1
    if issue == "file":
        with workbook.open("ab") as stream:
            stream.write(b"changed after hashing")
    with pytest.raises(ValueError, match=error):
        revenue.audit(templates, index)
