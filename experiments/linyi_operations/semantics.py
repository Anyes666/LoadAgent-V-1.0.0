"""Inspect F11 cargo names for review signals without inferring measured cargo properties."""

from collections import Counter
from contextlib import closing
import re
from unicodedata import normalize

import openpyxl

from experiments.linyi_cargo_fit.inputs import check, lines, read, unique
from experiments.linyi_cargo_fit.verify import audit_index
from experiments.linyi_warehouse.batch import ENTERPRISE, FIT, FIT_PIN, ROOT


_GENERIC_FORM = frozenset("袋子 袋 包 包裹 条 管 管子 杆 桶 罐 板 膜 卷".split())
_GENERIC_GOODS = frozenset("货 货物 百货 普货 杂货 杂品 用品 日用品 配件 零件 材料 商品 样品 其他 其它".split())
_PACKAGING = frozenset("纸箱 木箱 铁箱 纸盒 塑料箱 包装箱 空箱 木架 木托 托盘 塑料托盘 纸袋 塑料袋 编织袋 蛇皮袋 铁桶 塑料桶 包装桶 瓶子".split())
_FLATBED_VEHICLE = ("平板车", "平板推车", "平板手推车", "平板运输车")
_OIL_CONTAINER = ("油桶", "油壶", "油罐", "油箱")
_VEHICLE_OR_EQUIPMENT = _FLATBED_VEHICLE + (
    "手推车", "叉车", "三轮车", "电动车", "自行车", "摩托车", "拖拉机", "运输车",
    "发动机", "发电机", "发电机组", "电机", "柴油机", "水泵", "空压机", "机床",
)
_APPLIANCE = ("家电", "冰箱", "冰柜", "洗衣机", "空调", "热水器", "电视机", "微波炉", "洗碗机", "吸尘器")
_CABLE = ("电缆", "电线", "线缆", "线盘", "电缆盘", "电缆卷")
_ENERGY_STORAGE = ("电池", "电瓶", "电芯", "充电宝", "储能电源", "移动电源")
_ENERGY_EQUIPMENT = ("电源", "电源箱", "启动电源", "逆变器", "不间断电源", "UPS", "电动车", "电动三轮车")
_DELIMITER = re.compile(r"[、,;+/|]+")

_DEFINITIONS = {
    "LEGACY_RISK": ("LEGACY_HARD_STOP", "沿用已有货性和范围标记，完整核对原风险项。"),
    "NAME_MISSING": ("HARD_STOP", "缺可核货名，需确认真实品类与包装。"),
    "PANEL_VEHICLE_MISMATCH": ("HARD_STOP", "板片路径含平板车辆名称，需确认实际形态、固定点与相容载具。"),
    "OIL_CONTAINER_CONTENTS": ("HARD_STOP", "油类容器名称，需核空满、内容物、密封及残液。"),
    "ENERGY_STORAGE": ("HARD_STOP", "明确储能名称，需核电源类型、状态、包装及可承接路径。"),
    "GENERIC_FORM_TERM": ("REVIEW_HINT", "仅有宽泛形态字词，需核实搬运单元与包装。"),
    "GENERIC_GOODS_TERM": ("REVIEW_HINT", "仅有宽泛货名，需核实实际品类。"),
    "PACKAGING_OR_PRODUCT": ("REVIEW_HINT", "包装字词可能指售卖货品，需核实来货是否以此包装。"),
    "VEHICLE_OR_POWERED_EQUIPMENT": ("REVIEW_HINT", "车辆或动力设备，需核外廓、重心、固定点及残余能源。"),
    "HOUSEHOLD_APPLIANCE": ("REVIEW_HINT", "家用电器，需核包装、朝向、抗压和设备能源状态。"),
    "CABLE_OR_REEL": ("REVIEW_HINT", "电缆、线缆或线盘，需核是否成卷、卷径、轴向及止滚要求。"),
    "POTENTIAL_ENERGY_EQUIPMENT": ("REVIEW_HINT", "可能带能源的设备，需核是否带电池、电气状态或有其他残余能源。"),
}


def _assess(name, ticket):
    clean = "".join(normalize("NFKC", name).split()).upper() if isinstance(name, str) else ""
    terms = tuple(term for term in _DELIMITER.split(clean) if term)
    generic_form = len(terms) == 1 and terms[0] in _GENERIC_FORM
    generic_goods = len(terms) == 1 and terms[0] in _GENERIC_GOODS
    flatbed = any(term.endswith(_FLATBED_VEHICLE) for term in terms)
    checks = {
        "LEGACY_RISK": bool(ticket["flags"]),
        "NAME_MISSING": not terms,
        "PANEL_VEHICLE_MISMATCH": flatbed and ticket["hint"] == "PANEL",
        "OIL_CONTAINER_CONTENTS": any(term.endswith(_OIL_CONTAINER) for term in terms),
        "ENERGY_STORAGE": any(term.endswith(_ENERGY_STORAGE) for term in terms),
        "GENERIC_FORM_TERM": generic_form,
        "GENERIC_GOODS_TERM": generic_goods,
        "PACKAGING_OR_PRODUCT": any(term in _PACKAGING for term in terms),
        "VEHICLE_OR_POWERED_EQUIPMENT": any(term.endswith(_VEHICLE_OR_EQUIPMENT) for term in terms),
        "HOUSEHOLD_APPLIANCE": any(term.endswith(_APPLIANCE) for term in terms),
        "CABLE_OR_REEL": any(term.endswith(_CABLE) for term in terms),
        "POTENTIAL_ENERGY_EQUIPMENT": any(term.endswith(_ENERGY_EQUIPMENT) for term in terms),
    }
    signals = [code for code, present in checks.items() if present]
    return {"stop": any(_DEFINITIONS[code][0] == "HARD_STOP" for code in signals),
            "generic": generic_form or generic_goods, "signals": signals}


def _read_names(source, refs):
    by_row = unique(refs.values(), "row")
    result = {}
    with closing(openpyxl.load_workbook(source, read_only=True, data_only=True)) as book:
        sheet = book.worksheets[0]
        check(all(ref["sheet"] == sheet.title for ref in by_row.values()), "F11 货名资料工作表与来源索引不符")
        rows = sheet.iter_rows(min_row=1, max_row=max(by_row), min_col=10, max_col=10, values_only=True)
        check(next(rows, None) == ("货物名称",), "F11 货名列表头不符")
        for row, (name,) in enumerate(rows, 2):
            if row in by_row:
                result[by_row[row]["ticket"]] = name
    check(result.keys() == refs.keys(), "F11 货名资料缺少冻结票")
    return result


def _source(pin, tickets):
    fit = read(pin("sem_fit_manifest", FIT / "manifest.json", FIT_PIN, "LY-CARGO-FIT-1.2"))
    hashes = fit["data_hash"]
    index = ROOT.parent / fit["private_output"] / "row_index.jsonl"
    check(index.resolve().is_relative_to(ENTERPRISE.resolve()), "F11 货名来源索引应在受控企业数据目录")
    refs = unique(lines(pin("sem_row_index", index, fit["private_hashes"]["row_index.jsonl"], "F11 冻结来源索引")),
                  "ticket")
    check(refs.keys() == tickets.keys() and 0 < len(refs) == fit["checks"]["reference_rows"] == fit["checks"]["tickets"]
          and all(ref["workbook"] == "F11" and ref["sha256"] == hashes["F11"] and ref["waybill_unique"] is True
                  and type(ref["row"]) is int and ref["row"] >= 2 for ref in refs.values()),
          "F11 货名来源索引与冻结批次不符")
    audit_index(refs)

    inventory = pin("sem_inventory", ROOT / "research/r32_real_data_audit/Data_Inventory.md",
                    hashes["inventory"], "企业数据源清单")
    files = [line.split("|")[2].strip() for line in inventory.read_text(encoding="utf-8-sig").splitlines()
             if line.startswith("| F11 |") and line.split("|")[2].strip().endswith(".xlsx")]
    check(len(files) == 1, "F11 货名来源应对应一个工作簿")
    source = ENTERPRISE / files[0]
    check(source.resolve().is_relative_to(ENTERPRISE.resolve()), "F11 工作簿应在受控企业数据目录")
    return pin("sem_f11", source, hashes["F11"], "企业运单登记货物名称"), refs


def _summarize(tickets, decisions):
    metrics = ("tickets", "withSignals", "legacyRisk", "newHardStop", "hardStopUnion", "generic")
    by_kind = {kind: Counter(dict.fromkeys(metrics, 0)) for kind in ("AUTO", "FORM", "HOLD")}
    counts = Counter({code: 0 for code in _DEFINITIONS})
    for key, ticket in tickets.items():
        decision = decisions[key]
        legacy = bool(ticket["flags"])
        by_kind[ticket["kind"]].update(tickets=1, withSignals=bool(decision["signals"]),
                                       legacyRisk=legacy, newHardStop=decision["stop"],
                                       hardStopUnion=legacy or decision["stop"], generic=decision["generic"])
        counts.update(decision["signals"])
    totals = {metric: sum(counter[metric] for counter in by_kind.values()) for metric in metrics}
    return {**totals, "byKind": {kind: dict(counter) for kind, counter in by_kind.items()},
            "signalCounts": dict(counts), "signalsOverlap": True,
            "signalDefinitions": {code: {"level": level, "evidenceNeeded": requirement}
                                  for code, (level, requirement) in _DEFINITIONS.items()},
            "source": "F11 货物名称与冻结票既有分流／风险标记",
            "actualCargoVerification": None, "physicalRelease": False}


def audit(pin, tickets):
    """Return an anonymous summary and restricted per-ticket review signals.

    A true stop marks a new hard stop. Legacy risk flags must also be enforced by the caller.
    Review hints express open questions and supply no new evidence for release.
    """
    indexed = unique(tickets)
    source, refs = _source(pin, indexed)
    names = _read_names(source, refs)
    decisions = {key: _assess(names[key], ticket) for key, ticket in indexed.items()}
    return _summarize(indexed, decisions), decisions
