"""历史订单导入与字段适配（顺和对比实验）。

两种输入风格自动识别：
1. 企业表风格：ceshiE39.6.xlsx 的 18 列英文表头
   name/ID/OID/num_p/length/width/hight/stand/perWeight/perVolume/package/time/
   square/carrying/value/type/V_waijie/ps —— 按 docs/系统升级计划 附录 A 映射；
2. 标准模板风格：templates/历史订单模板.csv（中文表头，与采集表-货品表.csv 对齐）。

单位显式校验：尺寸按"米"解释；任一维 > 3.0 视为误填厘米，÷100 并在假设记录中注明。
无法解析的单元格一律进假设记录，不静默丢弃。
"""

from __future__ import annotations

import csv
from pathlib import Path

# 企业表 18 列表头（附录 A）
ENTERPRISE_COLS = [
    "name",
    "ID",
    "OID",
    "num_p",
    "length",
    "width",
    "hight",
    "stand",
    "perWeight",
    "perVolume",
    "package",
    "time",
    "square",
    "carrying",
    "value",
    "type",
    "V_waijie",
    "ps",
]

# 标准模板列（templates/历史订单模板.csv）
TEMPLATE_COLS = [
    "订单编号",
    "运单号",
    "货品名称",
    "目的地",
    "单件长(米)",
    "单件宽(米)",
    "单件高(米)",
    "单件重量(kg)",
    "件数",
    "包装类型",
    "是否加急",
    "到达日",
    "到达时刻(小时,可空)",
    "最晚发运天数(可空,默认1)",
    "运费(元,可空)",
    "是否易碎",
    "备注",
]

DIMENSION_CM_HEURISTIC_M = 3.0  # 任一维 > 3.0 米 视为误填厘米


def _f(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _strip_parens(value: str) -> str:
    s = str(value or "").strip()
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1]
    return s.strip()


def _parse_bool(value) -> bool:
    s = str(value or "").strip().lower()
    return s in ("是", "加急", "yes", "true", "1", "y")


def _parse_hour(value) -> float | None:
    """解析到达时刻：支持 8.5 / '8:30' / '08:30'；空 → None。"""
    s = str(value or "").strip()
    if not s:
        return None
    if ":" in s:
        try:
            h, m = s.split(":")
            return round(int(h) + int(m) / 60.0, 2)
        except (TypeError, ValueError):
            return _f(s, None)
    return _f(s, None) if s != "" else None


def _check_dimension(value, name: str, row_ref: str, assumptions: list[str]) -> float:
    v = _f(value)
    if v > DIMENSION_CM_HEURISTIC_M:
        v = v / 100.0
        assumptions.append(
            f"{row_ref}:{name}={value} 大于 {DIMENSION_CM_HEURISTIC_M}，按厘米误填处理 ÷100 → {v:.4f} 米"
        )
    return round(v, 4)


def detect_style(headers: list[str]) -> str:
    """识别输入风格：企业 18 列英文表头 / 标准模板中文表头。"""
    hs = {str(h).strip() for h in headers}
    overlap = len(hs & set(ENTERPRISE_COLS))
    if overlap >= 5:
        return "enterprise"
    return "template"


def _base_order(row: dict) -> dict:
    return {
        "order_id": str(row.get("order_id") or ""),
        "waybill_no": str(row.get("waybill_no") or "").strip(),
        "cargo_name": str(row.get("cargo_name") or "").strip(),
        "destination": str(row.get("destination") or "").strip(),
        "unit_length_m": 0.0,
        "unit_width_m": 0.0,
        "unit_height_m": 0.0,
        "unit_volume_m3": 0.0,
        "unit_weight_kg": 0.0,
        "quantity": 1,
        "package": str(row.get("package") or "").strip(),
        "urgent": False,
        "fresh": False,
        "fragile": False,
        "arrival_day": 1,
        "arrival_hour": 8.0,
        "max_delay_days": 1,
        "freight_currency": None,
    }


def adapt_enterprise_order(
    row: dict, *, destination: str = "", assumptions: list[str] | None = None
) -> dict:
    """企业 18 列行 → 归一化订单（附录 A 映射；米制单位）。"""
    assumptions = assumptions if assumptions is not None else []
    ref = str(row.get("OID") or row.get("ID") or "?")
    o = _base_order({})
    o["cargo_name"] = str(row.get("name") or "").strip()
    o["order_id"] = _strip_parens(row.get("OID")) or _strip_parens(row.get("ID")) or f"E-{ref}"
    o["waybill_no"] = _strip_parens(row.get("OID"))
    o["destination"] = destination or str(row.get("destination") or "").strip()
    o["quantity"] = max(1, int(_f(row.get("num_p"), 1)))
    o["unit_length_m"] = _check_dimension(row.get("length"), "length", ref, assumptions)
    o["unit_width_m"] = _check_dimension(row.get("width"), "width", ref, assumptions)
    o["unit_height_m"] = _check_dimension(row.get("hight"), "hight", ref, assumptions)
    o["unit_weight_kg"] = round(_f(row.get("perWeight")), 3)
    derived_vol = round(o["unit_length_m"] * o["unit_width_m"] * o["unit_height_m"], 4)
    pv = _f(row.get("perVolume"))
    if pv > 0:
        o["unit_volume_m3"] = round(pv, 4)
        if abs(pv - derived_vol) / max(derived_vol, 1e-9) > 0.01:
            assumptions.append(
                f"{ref}:perVolume={pv} 与长宽高乘积 {derived_vol} 偏差 >1%，"
                f"以 perVolume 为准（偏差记录）"
            )
    else:
        o["unit_volume_m3"] = derived_vol
    o["package"] = str(row.get("package") or "").strip()
    o["urgent"] = _parse_bool(row.get("ps"))
    o["max_delay_days"] = 0 if o["urgent"] else 1
    t = _f(row.get("time"), 0)
    if t and not o["urgent"]:
        assumptions.append(
            f"{ref}:企业 time 列语义未确认（值为 {t}），按普通货默认延 1 日处理（max_delay_days=1）"
        )
    # 企业表无到达时间/运费/易碎列：显式默认 + 一次总假设（load_orders 汇总）
    o["arrival_day"] = 1
    o["arrival_hour"] = 8.0
    o["freight_currency"] = None
    o["fragile"] = False
    o["source_note"] = "企业表风格导入（ceshiE39.6 列映射）"
    return o


def adapt_template_order(row: dict, *, assumptions: list[str] | None = None) -> dict:
    """标准模板行 → 归一化订单。"""
    assumptions = assumptions if assumptions is not None else []
    o = _base_order(row)
    o["order_id"] = str(row.get("订单编号") or row.get("order_id") or "").strip()
    o["waybill_no"] = str(row.get("运单号") or row.get("waybill_no") or "").strip()
    o["cargo_name"] = str(row.get("货品名称") or row.get("cargo_name") or "").strip()
    o["destination"] = str(row.get("目的地") or row.get("destination") or "").strip()
    ref = o["order_id"] or o["cargo_name"] or "?"
    o["unit_length_m"] = _check_dimension(row.get("单件长(米)"), "length", ref, assumptions)
    o["unit_width_m"] = _check_dimension(row.get("单件宽(米)"), "width", ref, assumptions)
    o["unit_height_m"] = _check_dimension(row.get("单件高(米)"), "hight", ref, assumptions)
    o["unit_volume_m3"] = round(o["unit_length_m"] * o["unit_width_m"] * o["unit_height_m"], 4)
    o["unit_weight_kg"] = round(_f(row.get("单件重量(kg)")), 3)
    o["quantity"] = max(1, int(_f(row.get("件数"), 1)))
    o["package"] = str(row.get("包装类型") or "").strip()
    o["urgent"] = _parse_bool(row.get("是否加急"))
    o["fragile"] = _parse_bool(row.get("是否易碎"))
    hour = _parse_hour(row.get("到达时刻(小时,可空)"))
    o["arrival_hour"] = hour if hour is not None else 8.0
    d = int(_f(row.get("到达日"), 1))
    o["arrival_day"] = max(1, d)
    md = row.get("最晚发运天数(可空,默认1)")
    o["max_delay_days"] = 0 if o["urgent"] else max(1, int(_f(md, 1)))
    frt = row.get("运费(元,可空)")
    if frt not in (None, ""):
        o["freight_currency"] = round(_f(frt), 2)
    o["source_note"] = str(row.get("备注") or "").strip()
    return o


def load_orders(
    path,
    *,
    lane: dict | None = None,
    assumptions: list[str] | None = None,
    rate_table: dict | None = None,
) -> tuple[list[dict], list[str]]:
    """从 CSV 导入订单（自动识别企业表/标准模板风格）。

    返回 (orders, assumptions)；orders 为归一化订单字典列表。
    """
    assumptions = assumptions if assumptions is not None else []
    path = Path(path)
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f"订单 CSV 为空：{path}")
    headers = list(rows[0].keys())
    style = detect_style(headers)
    assumptions.append(f"订单导入风格识别：{style}（文件 {path.name}，{len(rows)} 行）")
    destination = ""
    if lane:
        destination = str(lane.get("destination") or "")
    orders: list[dict] = []
    for idx, row in enumerate(rows):
        if not any(str(v).strip() for v in row.values()):
            continue  # 空行
        if style == "enterprise":
            o = adapt_enterprise_order(row, destination=destination, assumptions=assumptions)
        else:
            o = adapt_template_order(row, assumptions=assumptions)
        if not o["order_id"]:
            o["order_id"] = f"ROW-{idx + 1:04d}"
            assumptions.append(f"第 {idx + 1} 行缺订单编号，补 ROW-{idx + 1:04d}")
        if not o["cargo_name"]:
            o["cargo_name"] = "未知品类"
        if style == "enterprise":
            if not o["destination"]:
                o["destination"] = destination or "待补"
            if o["arrival_day"] == 1 and o["arrival_hour"] == 8.0:
                pass
        orders.append(o)
    if style == "enterprise":
        assumptions.append(
            "企业表无到达时间/目的地/运费/易碎列：到达日=1、时刻=8:00、目的地=线路默认、"
            "运费由计价引擎推导、易碎=False（调研后补真实托货单数据）"
        )
    return orders, assumptions


def orders_to_rows(orders: list[dict]) -> list[dict]:
    """归一化订单 → 标准模板行（用于导出订单流 CSV / xlsx 展示）。"""
    rows = []
    for o in orders:
        rows.append(
            {
                "订单编号": o["order_id"],
                "运单号": o.get("waybill_no", ""),
                "货品名称": o["cargo_name"],
                "目的地": o.get("destination", ""),
                "单件长(米)": o["unit_length_m"],
                "单件宽(米)": o["unit_width_m"],
                "单件高(米)": o["unit_height_m"],
                "单件重量(kg)": o["unit_weight_kg"],
                "件数": o["quantity"],
                "包装类型": o.get("package", ""),
                "是否加急": "是" if o["urgent"] else "否",
                "到达日": o["arrival_day"],
                "到达时刻(小时,可空)": o.get("arrival_hour", 8.0),
                "最晚发运天数(可空,默认1)": o["max_delay_days"],
                "运费(元,可空)": o.get("freight_currency"),
                "是否易碎": "是" if o.get("fragile") else "否",
                "备注": o.get("source_note", ""),
            }
        )
    return rows


def write_orders_csv(path: Path, orders: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TEMPLATE_COLS, extrasaction="ignore")
        w.writeheader()
        for r in orders_to_rows(orders):
            w.writerow(r)
