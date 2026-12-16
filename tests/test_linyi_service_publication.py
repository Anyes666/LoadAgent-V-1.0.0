"""Synthetic, no enterprise records or production services required."""
import csv
from itertools import combinations

import pytest

from experiments.linyi_service import appendices, cross_tables as cross, edition, exports, relaxation


def test_revenue_is_not_freight_margin():
    # Deliberate negative contribution exercises the sign and the one-time charge.
    row = dict(代理口径="净运费代理", 混合车指定经营方="B", 车费档="mid", 车费分="730000",
               本车经营方="A", 目标分="300000", 是否混装="否", 合计代理收入分="470000",
               合并收入减车费分="-260000", 两方合并贡献分="-260123", 支付下限分="", 支付上限分="",
               最高车费分="170000", 经营条件可成立="否", 联合条件通过="否", 实测直接利润达标="",
               登记毛利达标="", 全车扫描准时="是", 通过投影筛查="是")
    truck = dict(总人秒="123", A人时费分="123", 全车扫描准时="是", 通过投影筛查="是")
    records = [dict(净运费分="200000", 货源="A"), dict(净运费分="270000", 货源="A")]
    assert not cross.financial(row, truck, records)
    # The withdrawn export put the post-charge amount in the column labeled income.
    row["合计代理收入分"] = row["合并收入减车费分"]
    with pytest.raises(ValueError, match="合计代理收入分"):
        cross.financial(row, truck, records)


def test_capacity_buyer_price_is_separate_from_its_bid():
    trip = dict(总人秒="1000", 登记立方毫米="12862500000", 外廓立方毫米="25725000000", 占地平方毫米="19780000",
                含具克="10000000", 纵深毫米="8600", 全车扫描准时="是", 通过投影筛查="否")
    cargo = [dict(净运费分="200000")]
    data = dict(代理口径="净运费代理", 车费档="mid", 计价依据="declared", 车费分="730000",
                占比分子="1", 占比分母="10", 代理收入分="200000", 最大支付分="198999",
                经营人所需整车收入分="1030000", 按买方上限支付仍需收入分="831001", 示例支付分="103000",
                买方贡献分="96000", 买方贡献为正="是", 按示例支付仍需收入分="927000",
                卖方真实利润分="", 可用余舱="", 双方均已验证="", 全车扫描准时="是", 通过投影筛查="否")
    cross.purchase(data,trip,cargo)
    with pytest.raises(ValueError):
        cross.purchase(dict(data, 卖方真实利润分="0"),trip,cargo)
    with pytest.raises(ValueError):
        cross.purchase(dict(data, 按买方上限支付仍需收入分="927000"),trip,cargo)


@pytest.mark.parametrize("values",[[4],[7,1,9],[9,9,3,2],[1,10,3,5,5]])
def test_single_axis_ticket_upper_bound_including_exact_fills(values):
    choices = [(n,sum(x)) for n in range(len(values)+1) for x in combinations(values,n)]
    for available in range(sum(values)+2):
        assert relaxation.upper(values,available) == max(n for n,need in choices if need<=available)


def test_borrowing_unshipped_revenue_is_only_an_upper_bound():
    rows=[dict(fees={"x":amount},weight=w) for amount,w in ((0,1),(0,1),(10,6))]
    result=relaxation.group(rows,{"weight":5},"x",{"price":8},2)
    assert result["minimum"]==2 and result["quotes"]["price"]["maxBills"]==2
    # Neither tiny order earns revenue, so this is no construction of two feasible sales.
    assert result["quotes"]["price"]["shortFen"]==10


@pytest.mark.parametrize("value",["\t=SUM(1,2)"," @x","+12","-4","foo\nbar","evil\rrow"])
def test_sensitive_csv_has_no_formulas_or_embedded_lines(value):
    with pytest.raises(ValueError):
        exports.text(value)
    assert exports.text(None)=="" and exports.text(0)=="0" and exports.text(-10)=="-10"


def test_table_is_write_once_and_requires_controlled_root(tmp_path,monkeypatch):
    monkeypatch.setattr(exports,"CONTROL",tmp_path/"allowed")
    with pytest.raises(ValueError):
        exports.table(tmp_path,"x","x y",[[1,2]])
    meta=exports.table(tmp_path/"allowed","x","x y",[[None,0],[False,-1]],expected=2)
    assert list(cross.records(tmp_path/"allowed",meta)) == [{"x":"","y":"0"},{"x":"否","y":"-1"}]
    with pytest.raises(FileExistsError):
        exports.table(tmp_path/"allowed","x","x y",[[1,2]])
    with pytest.raises(ValueError):
        list(cross.records(tmp_path/"allowed",dict(meta,sha256="0"*64)))


def test_article_has_exact_supplement_inventory(tmp_path):
    assert len(appendices.SUPPLEMENTS)==len(set(appendices.LABELS))==9
    with pytest.raises(ValueError):
        appendices.table(tmp_path,1,"a a",[[1,2]])
    with pytest.raises(ValueError):
        appendices.table(tmp_path,1,"a b",[[1]])
    with pytest.raises(ValueError):
        appendices.table(tmp_path,1,"a b",[[1,"=D1"]])
    rec=appendices.table(tmp_path,9,"a b",[[1,-222],[2,None]])
    with (tmp_path/rec["name"]).open(encoding="utf-8-sig") as stream:
        assert list(csv.reader(stream))==[["a","b"],["1","-222"],["2",""]]
    assert edition.SUPPLEMENTS[-1]=="09-price-reference"
