# -*- coding: utf-8 -*-
"""Worker-facing Streamlit UI for LoadAgent."""

from __future__ import annotations

import io
import json
import re
import sys
import time
from html import escape
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.agent import LoadingAgent
from src.decision_outputs import (
    build_decision_metrics,
    build_data_check_summary,
    build_operation_sequence,
    build_parameter_summary,
    build_plan_logic_explanation,
    build_risk_advice,
    build_rule_confirmation,
    build_unplaced_summary,
    build_site_checklist,
    decision_summary_markdown,
    normalize_decision_parameters,
    operation_sequence_to_csv,
)
from src.import_guards import looks_like_vehicle_table
from src.llm_explainer import LlmExplainer
from src.models import CargoItem, LoadingPlan, Vehicle, VehicleLibrary
from src.rule_confirm import get_rules_registry
from src.universal_importer import UniversalImporter
from src.vehicle_import import parse_vehicle_upload, register_uploaded_vehicles
from src.visualization import LayerVisualizer


st.set_page_config(
    page_title="LoadAgent - 智能配载决策辅助系统",
    page_icon="🚚",
    layout="wide",
)


@st.cache_data(show_spinner=False)
def _load_config() -> Dict[str, Any]:
    config_path = PROJECT_ROOT / "config.json"
    if config_path.exists():
        with open(config_path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _config_thresholds() -> tuple[int, int]:
    """从 config.json 读取尺寸/重量告警阈值，返回 (max_dim_cm, max_weight_kg)。"""
    cfg = _load_config()
    dc = cfg.get("data_checker", {})
    return (
        dc.get("max_dim_warn_cm", 1800),
        dc.get("max_weight_warn_kg", 30000),
    )


def _configured_rule_ids() -> set[str]:
    return set(_load_config().get("rules", {}).get("enabled", []))


def _build_executable_rule_catalog() -> List[tuple]:
    severity_priority = {
        "hard": 50,
        "warning": 40,
        "info": 30,
        "report_only": 20,
        "manual_review": 10,
    }
    catalog = []
    for index, rule in enumerate(get_rules_registry(), start=1):
        severity = str(rule.get("severity", "info"))
        catalog.append(
            (
                str(rule.get("rule_id", f"R{index:03d}")),
                str(rule.get("rule_name", rule.get("rule_id", ""))),
                severity,
                str(rule.get("description", "")),
                severity_priority.get(severity, 0) - index,
            )
        )
    return sorted(catalog, key=lambda item: item[0])


def _default_rule_enabled() -> Dict[str, bool]:
    configured = _configured_rule_ids()
    return {
        rule_id: (rule_id in configured if configured else True)
        for rule_id, *_ in RULE_CATALOG
    }


def rule_type_label(rule_type: str) -> str:
    labels = {
        "hard": "硬约束",
        "warning": "风险提醒",
        "info": "操作建议",
        "report_only": "仅记录",
        "manual_review": "人工复核",
    }
    return labels.get(str(rule_type), str(rule_type))


WORKER_CSS = """
<style>
    .block-container {
        max-width: 1720px;
        padding-top: 7rem;
        padding-left: 5rem;
        padding-right: 5rem;
    }
    html, body, [class*="css"], .stMarkdown, p, li, label {
        font-size: 17px !important;
        color: #2f3440;
    }
    h1 {
        font-size: 32px !important;
        line-height: 1.25 !important;
        letter-spacing: 0 !important;
        margin-bottom: 0.4rem !important;
    }
    h2, h3 {
        letter-spacing: 0 !important;
    }
    .stTabs [data-baseweb="tab-list"] {
        gap: 1.4rem;
        border-bottom: 1px solid #e5e7eb;
    }
    .stTabs [data-baseweb="tab"] {
        padding-left: 0;
        padding-right: 0;
        font-size: 17px;
        font-weight: 650;
    }
    .stTabs [aria-selected="true"] {
        color: #ff4b4b !important;
    }
    .stButton > button, .stDownloadButton > button {
        min-height: 48px;
        border-radius: 8px;
        font-size: 17px !important;
        font-weight: 650;
    }
    .stButton > button[kind="primary"] {
        background: #ff4b4b;
        border-color: #ff4b4b;
    }
    .stTextArea textarea, .stTextInput input, .stNumberInput input,
    .stSelectbox [data-baseweb="select"] {
        background: #f1f3f7 !important;
        border-radius: 8px !important;
        min-height: 48px;
    }
    .worker-note {
        background: #e8f2ff;
        color: #1565c0;
        border-radius: 8px;
        padding: 16px 18px;
        font-size: 17px;
    }
    .ok-line {
        color: #1b7f2a;
        font-weight: 700;
        font-size: 19px;
    }
    .bad-line {
        color: #c62828;
        font-weight: 700;
        font-size: 19px;
    }
    .section-gap {
        margin-top: 1.6rem;
    }
    .plan-step {
        padding: 10px 12px;
        border-bottom: 1px solid #edf0f4;
        font-size: 16px;
    }
    .plan-step strong {
        color: #1f2937;
    }
</style>
"""
st.markdown(WORKER_CSS, unsafe_allow_html=True)


RULE_CATALOG = [
    ("RULE_001", "目的地 LIFO 规则", "装车顺序", "后卸载目的地货物先装，减少倒箱", 10),
    ("RULE_002", "重不压轻规则", "重量轻型", "重货放下层，轻货放上层", 9),
    ("RULE_003", "重心平衡规则", "重心平衡", "左右重量尽量均匀，重心高度尽量低", 8),
    ("RULE_004", "易碎品上层规则", "易碎保护", "易碎品放上层，避免被挤压", 7),
    ("RULE_005", "轴重分配规则", "轴重分配", "重量沿车辆长度方向均匀分布", 6),
    ("RULE_006", "同目的地集中规则", "卸货效率", "同一目的地货物尽量集中", 5),
    ("RULE_007", "液体直立规则", "液体货物", "液体类货物保持直立摆放", 4),
    ("RULE_008", "危险品隔离规则", "安全隔离", "危险品与普通货物保持隔离", 3),
    ("RULE_009", "大件先装规则", "空间利用", "大件优先，小件填补空隙", 2),
    ("RULE_010", "货物固定约束规则", "运输固定", "装载后提示必要绑扎固定", 1),
]
RULE_CATALOG = _build_executable_rule_catalog()


DEMO_STANDARD = [
    CargoItem("C001", "冰箱A", 80, 65, 180, 75, 4, "北京朝阳", 3, "重型货物"),
    CargoItem("C002", "洗衣机", 60, 60, 85, 35, 6, "北京丰台", 2, "重型货物"),
    CargoItem("C003", "电视机", 130, 15, 80, 18, 8, "北京海淀", 1, "易碎品"),
    CargoItem("C004", "办公椅", 65, 65, 120, 15, 8, "北京朝阳", 3, "普通货物"),
]


DEMO_NON_STANDARD = [
    CargoItem("N001", "油桶", 60, 60, 90, 180, 4, "天津", 2, "液体", shape="圆柱体", is_rotatable=False),
    CargoItem("N002", "水泥袋", 70, 45, 25, 50, 10, "天津", 2, "重型货物", shape="软袋"),
    CargoItem("N003", "钢管", 300, 8, 8, 25, 8, "廊坊", 1, "重型货物", shape="长条状"),
    CargoItem("N004", "异形零件", 85, 65, 55, 120, 2, "廊坊", 1, "重型货物", shape="不规则形状", is_rotatable=False),
]


def get_agent() -> LoadingAgent:
    """返回当前会话专属的 LoadingAgent。

    不使用 @st.cache_resource：那会在所有浏览器会话间共享同一个可变实例，
    并发用户会互相污染 rule_engine 开关状态与 plans/current_plan。改为按会话
    存入 st.session_state，既在同一会话的多次 rerun 间复用，又隔离不同会话。
    """
    agent = st.session_state.get("_agent")
    if agent is None:
        agent = LoadingAgent()
        st.session_state["_agent"] = agent
    return agent


def get_explainer() -> LlmExplainer:
    """返回当前会话的解释器；无 Key 时会自动走模板解释。"""
    explainer = st.session_state.get("_llm_explainer")
    if explainer is None:
        explainer = LlmExplainer()
        st.session_state["_llm_explainer"] = explainer
    return explainer


def init_state() -> None:
    defaults = {
        "cargo_items": [],
        "import_result": None,
        "plans": [],
        "allocation": None,
        "multi_result": None,
        "costs": None,
        "cost_comparison": None,
        "distance_km": 300.0,
        "decision_parameters": normalize_decision_parameters(),
        "plan_generation_seconds": 0.0,
        "vehicle_import_result": None,
        "uploaded_vehicle_ids": [],
        "rule_enabled": _default_rule_enabled(),
        "last_error": "",
        "load_notice": "",
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value
    configured_rules = _default_rule_enabled()
    current_rules = dict(st.session_state.get("rule_enabled", {}))
    st.session_state["rule_enabled"] = {
        rule_id: bool(current_rules.get(rule_id, default_enabled))
        for rule_id, default_enabled in configured_rules.items()
    }


def serialize_item(item: Any) -> Dict[str, Any]:
    if isinstance(item, dict):
        return dict(item)
    return {
        "id": item.id,
        "name": item.name,
        "length": item.length,
        "width": item.width,
        "height": item.height,
        "weight": item.weight,
        "quantity": item.quantity,
        "destination": item.destination,
        "destination_seq": item.destination_seq,
        "category": item.category,
        "is_stackable": item.is_stackable,
        "max_stack_weight": item.max_stack_weight,
        "is_rotatable": item.is_rotatable,
        "priority": item.priority,
        "shape": item.shape,
        "remark": item.remark,
    }


def materialize_items(raw_items: Iterable[Any]) -> List[CargoItem]:
    return [item_from_dict(serialize_item(item), i) for i, item in enumerate(raw_items)]


def clean_import_result(import_result: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not import_result:
        return None
    return {
        "success": bool(import_result.get("success")),
        "format_detected": str(import_result.get("format_detected") or "unknown"),
        "confidence": float(import_result.get("confidence") or 0),
        "warnings": [str(warn) for warn in import_result.get("warnings", [])[:20]],
        "stats": dict(import_result.get("stats") or {}),
        "field_mapping": dict(import_result.get("field_mapping") or {}),
    }


def _invalidate_plan_cache() -> None:
    """数据变化后清空下游计算结果，避免显示过期方案。"""
    st.session_state["plans"] = []
    st.session_state["allocation"] = None
    st.session_state["multi_result"] = None
    st.session_state["costs"] = None
    st.session_state["cost_comparison"] = None
    st.session_state["plan_generation_seconds"] = 0.0
    st.session_state["last_error"] = ""


def set_cargo_items(
    items: Iterable[Any],
    import_result: Optional[Dict[str, Any]] = None,
    notice: str = "",
) -> None:
    st.session_state["cargo_items"] = [serialize_item(item) for item in items]
    if import_result is not None:
        st.session_state["import_result"] = clean_import_result(import_result)
    _invalidate_plan_cache()
    st.session_state["load_notice"] = notice


def current_items() -> List[CargoItem]:
    return materialize_items(st.session_state.get("cargo_items", []))


def current_original_dims() -> Dict[str, tuple[float, float, float]]:
    return {
        item.id: (item.length, item.width, item.height)
        for item in current_items()
    }


def cargo_to_rows(items: Iterable[CargoItem]) -> List[Dict[str, Any]]:
    rows = []
    for item in materialize_items(items):
        rows.append({
            "货物编号": item.id,
            "货物名称": item.name,
            "长(cm)": item.length,
            "宽(cm)": item.width,
            "高(cm)": item.height,
            "重量(kg)": item.weight,
            "数量": item.quantity,
            "目的地": item.destination,
            "类别": item.category,
            "形状": item.shape,
        })
    return rows


def vehicle_to_rows(vehicles: Iterable[Vehicle]) -> List[Dict[str, Any]]:
    rows = []
    for vehicle in vehicles:
        rows.append({
            "车辆编号": vehicle.id,
            "车型": vehicle.vehicle_type,
            "长(cm)": vehicle.length,
            "宽(cm)": vehicle.width,
            "高(cm)": vehicle.height,
            "载重(kg)": vehicle.max_weight,
            "容积(m³)": round(vehicle.max_volume / 1_000_000, 2),
        })
    return rows


def set_uploaded_vehicles(vehicles: Iterable[Vehicle], import_result: Dict[str, Any]) -> None:
    vehicle_list = list(vehicles)
    registered_ids = register_uploaded_vehicles(vehicle_list)
    agent = get_agent()
    for vehicle in vehicle_list:
        agent.vehicles[vehicle.id] = vehicle
    st.session_state["uploaded_vehicle_ids"] = registered_ids
    st.session_state["vehicle_import_result"] = import_result
    _invalidate_plan_cache()


def render_table(rows: List[Dict[str, Any]], max_rows: int = 80) -> None:
    if not rows:
        st.caption("暂无数据。")
        return
    visible = rows[:max_rows]
    headers = list(visible[0].keys())
    head_html = "".join(f"<th>{escape(str(header))}</th>" for header in headers)
    body_html = ""
    for row in visible:
        body_html += "<tr>" + "".join(
            f"<td>{escape(str(row.get(header, '')))}</td>" for header in headers
        ) + "</tr>"
    more = ""
    if len(rows) > max_rows:
        more = f"<p style='color:#6b7280;margin-top:8px;'>仅显示前 {max_rows} 行，共 {len(rows)} 行。</p>"
    st.markdown(
        f"""
        <div style="overflow-x:auto;">
        <table style="border-collapse:collapse;width:100%;font-size:15px;">
          <thead><tr style="background:#f3f4f6;">{head_html}</tr></thead>
          <tbody>{body_html}</tbody>
        </table>
        </div>
        {more}
        <style>
        table td, table th {{
            border: 1px solid #e5e7eb;
            padding: 8px 10px;
            text-align: left;
            white-space: nowrap;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def normalize_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"否", "no", "false", "0", "不可", "不能"}:
        return False
    if text in {"是", "yes", "true", "1", "可", "可以"}:
        return True
    return default


def item_from_dict(data: Dict[str, Any], index: int = 0) -> CargoItem:
    cargo_id = str(data.get("id") or data.get("cargo_id") or data.get("货物编号") or f"C{index + 1:03d}")
    name = str(data.get("name") or data.get("cargo_name") or data.get("货物名称") or cargo_id)
    destination = str(data.get("destination") or data.get("目的地") or "默认目的地")
    return CargoItem(
        id=cargo_id,
        name=name,
        length=float(data.get("length") or data.get("length_cm") or data.get("长(cm)") or data.get("长") or 0),
        width=float(data.get("width") or data.get("width_cm") or data.get("宽(cm)") or data.get("宽") or 0),
        height=float(data.get("height") or data.get("height_cm") or data.get("高(cm)") or data.get("高") or 0),
        weight=float(data.get("weight") or data.get("weight_kg") or data.get("重量(kg)") or data.get("重量") or 0),
        quantity=int(float(data.get("quantity") or data.get("数量") or 1)),
        destination=destination,
        destination_seq=int(float(data.get("destination_seq") or data.get("unload_seq") or data.get("卸货顺序") or 0)),
        category=str(data.get("category") or data.get("类别") or "普通货物"),
        is_stackable=normalize_bool(data.get("is_stackable", data.get("can_stack", data.get("可堆叠", True))), True),
        max_stack_weight=float(data.get("max_stack_weight") or 9999),
        is_rotatable=normalize_bool(data.get("is_rotatable", data.get("can_rotate", data.get("可旋转", True))), True),
        priority=int(float(data.get("priority") or data.get("优先级") or 2)),
        shape=str(data.get("shape") or data.get("形状") or "标准长方体"),
        remark=str(data.get("remark") or data.get("备注") or ""),
    )


def reject_vehicle_table_upload(raw: bytes, filename: str) -> None:
    suffix = Path(filename).suffix.lower()
    try:
        if suffix in {".xlsx", ".xls"}:
            columns = pd.read_excel(io.BytesIO(raw), nrows=0).columns
        else:
            try:
                columns = pd.read_csv(io.BytesIO(raw), encoding="utf-8-sig", nrows=0).columns
            except UnicodeDecodeError:
                columns = pd.read_csv(io.BytesIO(raw), encoding="gbk", nrows=0).columns
    except Exception:
        return
    if looks_like_vehicle_table(columns):
        raise ValueError("检测到上传文件是车辆/车型数据表，不是货物清单。请上传 cargo_template 格式的货物表。")


def read_table_upload(raw: bytes, filename: str) -> List[CargoItem]:
    suffix = Path(filename).suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        df = pd.read_excel(io.BytesIO(raw))
    else:
        try:
            df = pd.read_csv(io.BytesIO(raw), encoding="utf-8-sig")
        except UnicodeDecodeError:
            df = pd.read_csv(io.BytesIO(raw), encoding="gbk")
    return [item_from_dict(row.dropna().to_dict(), i) for i, (_, row) in enumerate(df.iterrows())]


def parse_text_fallback(text: str) -> List[CargoItem]:
    items = []
    for i, raw_line in enumerate([line.strip() for line in text.splitlines() if line.strip()]):
        dim = re.search(r"(\d+(?:\.\d+)?)\s*(?:x|X|×|\*)\s*(\d+(?:\.\d+)?)\s*(?:x|X|×|\*)\s*(\d+(?:\.\d+)?)\s*(?:cm|厘米)?", raw_line)
        weight = re.search(r"(\d+(?:\.\d+)?)\s*(?:kg|公斤|千克)", raw_line, re.I)
        qty = re.search(r"(\d+)\s*(?:台|件|箱|个|托|包)", raw_line)
        dest = re.search(r"(?:到|至|目的地[:：]?)\s*([\u4e00-\u9fa5A-Za-z0-9_-]+)", raw_line)
        if not dim or not weight:
            continue
        name = raw_line[:dim.start()].strip(" ，,;；") or f"货物{i + 1}"
        category = "易碎品" if any(k in raw_line for k in ["易碎", "玻璃", "电视", "屏"]) else "普通货物"
        if any(k in raw_line for k in ["重", "钢", "水泥", "砖"]):
            category = "重型货物"
        items.append(CargoItem(
            id=f"T{i + 1:03d}",
            name=name,
            length=float(dim.group(1)),
            width=float(dim.group(2)),
            height=float(dim.group(3)),
            weight=float(weight.group(1)),
            quantity=int(qty.group(1)) if qty else 1,
            destination=dest.group(1) if dest else "默认目的地",
            destination_seq=i + 1,
            category=category,
            shape="标准长方体",
            remark=raw_line,
        ))
    return items


def import_upload(raw: bytes, filename: str) -> tuple[List[CargoItem], Dict[str, Any]]:
    reject_vehicle_table_upload(raw, filename)
    result = UniversalImporter.import_any(raw, filename=filename)
    if result.get("success") and result.get("items"):
        try:
            return [item_from_dict(item, i) for i, item in enumerate(result["items"])], result
        except Exception:
            pass
    items = read_table_upload(raw, filename)
    fallback_result = {
        "success": bool(items),
        "format_detected": Path(filename).suffix.lower().lstrip(".") or "table",
        "confidence": 0.8 if items else 0,
        "warnings": result.get("warnings", []),
        "stats": {"total_types": len(items), "total_pieces": sum(item.quantity for item in items)},
        "field_mapping": {},
    }
    return items, fallback_result


def import_text(text: str) -> tuple[List[CargoItem], Dict[str, Any]]:
    result = UniversalImporter.import_any(text)
    if result.get("success") and result.get("items"):
        try:
            return [item_from_dict(item, i) for i, item in enumerate(result["items"])], result
        except Exception:
            pass
    items = parse_text_fallback(text)
    fallback_result = {
        "success": bool(items),
        "format_detected": "text",
        "confidence": 0.7 if items else 0,
        "warnings": result.get("warnings", []),
        "stats": {"total_types": len(items), "total_pieces": sum(item.quantity for item in items)},
        "field_mapping": {},
    }
    return items, fallback_result


def check_items(items: List[CargoItem]) -> Dict[str, List[str]]:
    errors, warnings = [], []
    seen = set()
    max_dim_warn, max_weight_warn = _config_thresholds()
    for item in items:
        if item.id in seen:
            errors.append(f"货物编号重复：{item.id}")
        seen.add(item.id)
        if min(item.length, item.width, item.height, item.weight) <= 0:
            errors.append(f"{item.name} 的尺寸或重量不是正数")
        if item.quantity <= 0:
            errors.append(f"{item.name} 的数量不是正数")
        if max(item.length, item.width, item.height) > max_dim_warn:
            warnings.append(f"{item.name} 尺寸很大，请确认单位是否为厘米")
        if item.weight > max_weight_warn:
            warnings.append(f"{item.name} 重量很大，请确认单位是否为 kg")
    return {"errors": errors, "warnings": warnings}


def vehicle_options() -> List[Dict[str, Any]]:
    options = [{"key": None, "label": "自动推荐"}]
    for key, vehicle in VehicleLibrary.PRESET_VEHICLES.items():
        display_type = "小型厢式货车" if key == "微面" else vehicle.vehicle_type
        label = (
            f"{vehicle.length / 100:.1f}米车辆 "
            f"({vehicle.length:.0f}×{vehicle.width:.0f}×{vehicle.height:.0f}cm，"
            f"限载{vehicle.max_weight / 1000:.1f}吨，{display_type})"
        )
        options.append({"key": key, "label": label})
    return options


def apply_rule_state(agent: LoadingAgent) -> None:
    enabled_rule_ids = []
    for rule_id, enabled in st.session_state["rule_enabled"].items():
        if str(rule_id).startswith("R"):
            if enabled:
                enabled_rule_ids.append(rule_id)
        else:
            agent.rule_engine.update_rule(rule_id, enabled)
    agent.rule_engine.executable_rule_enabled = enabled_rule_ids


def run_allocation(
    force_vehicle_key: Optional[str],
    distance_km: float,
    allocation_mode: str = "auto",
) -> None:
    start_time = time.perf_counter()
    agent = get_agent()
    apply_rule_state(agent)
    items = current_items()

    # 🆕 简单预排序：大件重货优先（实验性，可能提升0-2%装载率）
    items = sorted(items, key=lambda x: (
        '易碎' in x.category,              # 易碎品放最后
        -(x.length * x.width * x.height),  # 体积大的优先
        -x.weight,                         # 重量大的优先
        x.destination_seq or 999,          # 后卸的先装
    ))

    decision_parameters = normalize_decision_parameters(st.session_state.get("decision_parameters"))
    objective_mode = decision_parameters["objective_mode"]
    if allocation_mode == "mixed":
        allocation = agent.auto_allocate_mixed(items, objective_mode=objective_mode)
    else:
        allocation = agent.auto_allocate(
            items,
            force_vehicle_key=force_vehicle_key if allocation_mode == "specified" else None,
            objective_mode=objective_mode,
        )
    st.session_state["allocation"] = allocation
    if allocation.get("error"):
        st.session_state["last_error"] = str(allocation["error"])
        return
    multi = (
        agent.generate_mixed_multi_plans(allocation)
        if allocation_mode == "mixed"
        else agent.generate_multi_plans(allocation)
    )
    if multi.get("error"):
        st.session_state["last_error"] = str(multi["error"])
        return
    st.session_state["multi_result"] = multi
    multi_plan_id = multi.get("multi_plan_id")
    st.session_state["plans"] = agent.multi_plans.get(multi_plan_id, []) if multi_plan_id else []
    st.session_state["costs"] = agent.calculate_multi_cost(multi_plan_id, distance_km) if multi_plan_id else None
    try:
        st.session_state["cost_comparison"] = agent.compare_costs(items, distance_km)
    except Exception:
        st.session_state["cost_comparison"] = None
    st.session_state["plan_generation_seconds"] = time.perf_counter() - start_time
    st.session_state["last_error"] = ""


def _box_vertices(x: float, y: float, z: float, l: float, w: float, h: float) -> List[tuple]:
    return [
        (x, y, z), (x + l, y, z), (x + l, y + w, z), (x, y + w, z),
        (x, y, z + h), (x + l, y, z + h), (x + l, y + w, z + h), (x, y + w, z + h),
    ]


def add_box(fig: go.Figure, x: float, y: float, z: float, l: float, w: float, h: float,
            color: str, name: str, text: str, showlegend: bool = False,
            legendgroup: str = "", opacity: float = 0.76) -> None:
    vertices = _box_vertices(x, y, z, l, w, h)
    faces = [
        (0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
        (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7),
    ]
    fig.add_trace(go.Mesh3d(
        x=[v[0] for v in vertices],
        y=[v[1] for v in vertices],
        z=[v[2] for v in vertices],
        i=[f[0] for f in faces],
        j=[f[1] for f in faces],
        k=[f[2] for f in faces],
        color=color,
        opacity=opacity,
        name=name,
        legendgroup=legendgroup,
        showlegend=showlegend,
        hovertext=text,
        hoverinfo="text",
        showscale=False,
    ))


def add_box_edges(fig: go.Figure, x: float, y: float, z: float, l: float, w: float, h: float,
                  color: str = "rgba(31,41,55,0.45)", width: int = 2) -> None:
    vertices = _box_vertices(x, y, z, l, w, h)
    edge_ids = [
        (0, 1), (1, 2), (2, 3), (3, 0),
        (4, 5), (5, 6), (6, 7), (7, 4),
        (0, 4), (1, 5), (2, 6), (3, 7),
    ]
    xs, ys, zs = [], [], []
    for a, b in edge_ids:
        xs += [vertices[a][0], vertices[b][0], None]
        ys += [vertices[a][1], vertices[b][1], None]
        zs += [vertices[a][2], vertices[b][2], None]
    fig.add_trace(go.Scatter3d(
        x=xs, y=ys, z=zs,
        mode="lines",
        line=dict(color=color, width=width),
        hoverinfo="skip",
        showlegend=False,
    ))


def add_vehicle_frame(fig: go.Figure, plan: LoadingPlan) -> None:
    v = plan.vehicle
    add_box_edges(fig, 0, 0, 0, v.length, v.width, v.height, color="rgba(17,24,39,0.9)", width=4)
    grid_x, grid_y, grid_z = [], [], []
    x_step = max(100, round(v.length / 8 / 10) * 10)
    y_step = max(40, round(v.width / 4 / 10) * 10)
    x = 0
    while x <= v.length:
        grid_x += [x, x, None]
        grid_y += [0, v.width, None]
        grid_z += [0, 0, None]
        x += x_step
    y = 0
    while y <= v.width:
        grid_x += [0, v.length, None]
        grid_y += [y, y, None]
        grid_z += [0, 0, None]
        y += y_step
    fig.add_trace(go.Scatter3d(
        x=grid_x, y=grid_y, z=grid_z,
        mode="lines",
        line=dict(color="rgba(107,114,128,0.28)", width=1),
        hoverinfo="skip",
        showlegend=False,
    ))
    for layer in LayerVisualizer.compute_layers(v, plan.placed_items).get("layers", [])[1:]:
        z = layer.get("z_min", 0)
        fig.add_trace(go.Mesh3d(
            x=[0, v.length, v.length, 0],
            y=[0, 0, v.width, v.width],
            z=[z, z, z, z],
            i=[0, 0],
            j=[1, 2],
            k=[2, 3],
            color="rgba(148,163,184,0.18)",
            opacity=0.18,
            name=f"{z:.0f}cm 分层面",
            hoverinfo="skip",
            showscale=False,
            showlegend=False,
        ))

    # 添加车头（驾驶室）和车轮，方便工人识别车厢方向
    _add_cab_and_wheels(fig, v)


def _add_cab_and_wheels(fig: go.Figure, v: Vehicle) -> None:
    """在 3D 视图里加上简化的车头和车轮，指示驾驶室方向。"""
    # 驾驶室放在车厢长轴前端（x=0 的左侧）
    cab_len = max(v.length * 0.25, 80)   # 车头长度，至少 80cm
    cab_width = v.width * 0.92
    cab_height = v.height * 0.95
    cab_x = -cab_len
    cab_y = (v.width - cab_width) / 2

    # 车头主体（灰蓝、半透明，不抢货物视觉）
    add_box(
        fig, cab_x, cab_y, 0, cab_len, cab_width, cab_height,
        color="#607D8B", name="驾驶室", text="驾驶室（车头方向）",
        showlegend=True, legendgroup="vehicle", opacity=0.55,
    )
    add_box_edges(fig, cab_x, cab_y, 0, cab_len, cab_width, cab_height,
                  color="rgba(38,50,56,0.8)", width=2)

    # 挡风玻璃
    wind_len = max(cab_len * 0.12, 10)
    wind_width = cab_width * 0.82
    wind_height = cab_height * 0.45
    wind_x = cab_x
    wind_y = (v.width - wind_width) / 2
    wind_z = cab_height * 0.45
    add_box(
        fig, wind_x, wind_y, wind_z, wind_len, wind_width, wind_height,
        color="#90CAF9", name="挡风玻璃", text="挡风玻璃",
        showlegend=False, legendgroup="vehicle", opacity=0.6,
    )

    # 车轮：4 个方块，左右各两个（前/后），用深色表示轮胎
    wheel_thick = 18  # 轮胎厚度 cm
    wheel_diameter = min(v.width, v.height) * 0.22
    wheel_height = wheel_diameter
    wheel_z = -wheel_height  # 车轮在车厢地板下方
    wheel_positions = [
        (cab_x + cab_len * 0.55, -wheel_thick),      # 左前
        (cab_x + cab_len * 0.55, v.width),            # 右前
        (v.length * 0.72, -wheel_thick),              # 左后
        (v.length * 0.72, v.width),                   # 右后
    ]
    for wx, wy in wheel_positions:
        add_box(
            fig, wx, wy, wheel_z, wheel_thick, wheel_thick, wheel_height,
            color="#263238", name="车轮", text="车轮",
            showlegend=False, legendgroup="vehicle", opacity=0.9,
        )


def build_3d_figure(plan: LoadingPlan) -> go.Figure:
    fig = go.Figure()
    palette = ["#2196F3", "#4CAF50", "#FF9800", "#E91E63", "#9C27B0", "#00ACC1"]
    dest_colors: Dict[str, str] = {}
    add_vehicle_frame(fig, plan)
    outlined = len(plan.placed_items) <= 80
    for p in plan.placed_items:
        if p.destination not in dest_colors:
            dest_colors[p.destination] = palette[len(dest_colors) % len(palette)]
        showlegend = not any(
            getattr(trace, "legendgroup", "") == p.destination
            for trace in fig.data
        )
        add_box(
            fig, p.x, p.y, p.z, p.length, p.width, p.height,
            dest_colors[p.destination],
            p.destination,
            (
                f"#{p.sequence_order} {p.cargo_name}<br>"
                f"尺寸：{p.length:.0f}×{p.width:.0f}×{p.height:.0f}cm<br>"
                f"重量：{p.weight:.1f}kg<br>"
                f"目的地：{p.destination}<br>"
                f"坐标：x={p.x:.0f}, y={p.y:.0f}, z={p.z:.0f}"
            ),
            showlegend=showlegend,
            legendgroup=p.destination,
        )
        if outlined:
            add_box_edges(fig, p.x, p.y, p.z, p.length, p.width, p.height)
    v = plan.vehicle
    fig.update_layout(
        height=680,
        margin=dict(l=0, r=0, t=40, b=0),
        scene=dict(
            xaxis_title="车长 cm",
            yaxis_title="车宽 cm",
            zaxis_title="车高 cm",
            xaxis=dict(range=[-(v.length * 0.3), v.length], backgroundcolor="#f8fafc", gridcolor="#e5e7eb"),
            yaxis=dict(range=[-40, v.width + 40], backgroundcolor="#f8fafc", gridcolor="#e5e7eb"),
            zaxis=dict(range=[-(min(v.width, v.height) * 0.25), v.height], backgroundcolor="#ffffff", gridcolor="#e5e7eb"),
            aspectmode="manual",
            aspectratio=dict(x=max(v.length / v.width, 1), y=1, z=max(v.height / v.width, 0.5)),
            camera=dict(eye=dict(x=1.45, y=-1.65, z=1.05), up=dict(x=0, y=0, z=1)),
        ),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        showlegend=True,
    )
    return fig


def build_layer_slices(plan: LoadingPlan, num_layers: int = 4) -> List[Dict[str, Any]]:
    return LayerVisualizer.compute_layer_slices(plan.vehicle, plan.placed_items, num_layers)


def build_layer_figure(plan: LoadingPlan) -> go.Figure:
    layers = build_layer_slices(plan)
    if not layers:
        return go.Figure()

    fig = make_subplots(
        rows=len(layers),
        cols=1,
        subplot_titles=[
            f"{layer['name']}：{layer['z_min']:.0f}-{layer['z_max']:.0f}cm，显示 {len(layer['items'])} 件"
            for layer in layers
        ],
        vertical_spacing=0.08,
    )
    palette = ["#2196F3", "#4CAF50", "#FF9800", "#E91E63", "#9C27B0", "#00ACC1"]
    dest_colors: Dict[str, str] = {}
    v = plan.vehicle

    for row, layer in enumerate(layers, start=1):
        fig.add_shape(
            type="rect",
            x0=0, y0=0, x1=v.length, y1=v.width,
            line=dict(color="#111827", width=2),
            fillcolor="rgba(248,250,252,0.55)",
            row=row, col=1,
        )
        for p in layer["items"]:
            if p.destination not in dest_colors:
                dest_colors[p.destination] = palette[len(dest_colors) % len(palette)]
            color = dest_colors[p.destination]
            x0, x1 = p.x, p.x + p.length
            y0, y1 = p.y, p.y + p.width
            fig.add_trace(go.Scatter(
                x=[x0, x1, x1, x0, x0],
                y=[y0, y0, y1, y1, y0],
                mode="lines",
                fill="toself",
                fillcolor=color,
                line=dict(color="#1f2937", width=1),
                opacity=0.72,
                name=p.destination,
                legendgroup=p.destination,
                showlegend=not any(
                    getattr(trace, "legendgroup", "") == p.destination
                    for trace in fig.data
                ),
                text=f"#{p.sequence_order} {p.cargo_name}",
                hovertext=(
                    f"#{p.sequence_order} {p.cargo_name}<br>"
                    f"层：{layer['name']} ({layer['z_min']:.0f}-{layer['z_max']:.0f}cm)<br>"
                    f"尺寸：{p.length:.0f}×{p.width:.0f}×{p.height:.0f}cm<br>"
                    f"重量：{p.weight:.1f}kg<br>"
                    f"目的地：{p.destination}<br>"
                    f"坐标：x={p.x:.0f}, y={p.y:.0f}, z={p.z:.0f}"
                ),
                hoverinfo="text",
            ), row=row, col=1)
            if p.length >= 45 and p.width >= 25:
                fig.add_annotation(
                    x=(x0 + x1) / 2,
                    y=(y0 + y1) / 2,
                    text=f"#{p.sequence_order}",
                    showarrow=False,
                    font=dict(size=11, color="#111827"),
                    row=row,
                    col=1,
                )
        scale_axis = "y" if row == 1 else f"y{row}"
        fig.update_xaxes(range=[0, v.length], title_text="车长 cm", scaleanchor=scale_axis, scaleratio=1, row=row, col=1)
        fig.update_yaxes(range=[0, v.width], title_text="车宽 cm", row=row, col=1)

    fig.update_layout(
        height=max(420, 300 * len(layers)),
        margin=dict(l=20, r=20, t=50, b=20),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    )
    return fig


def build_layer_table(plan: LoadingPlan) -> pd.DataFrame:
    layer_data = LayerVisualizer.compute_layers(plan.vehicle, plan.placed_items)
    rows = []
    for layer in layer_data.get("layers", []):
        index = int(layer.get("index", 0))
        rows.append({
            "层": f"第{index + 1}层",
            "货物数": layer.get("item_count", 0),
            "重量(kg)": round(layer.get("total_weight", 0), 1),
            "高度范围": f"{layer.get('z_min', 0):.0f}-{layer.get('z_max', 0):.0f}cm",
        })
    return pd.DataFrame(rows)


def vehicle_display_name(plan: LoadingPlan) -> str:
    vehicle = plan.vehicle
    return (
        f"{vehicle.length / 100:.1f}米车辆 "
        f"({vehicle.length:.0f}×{vehicle.width:.0f}×{vehicle.height:.0f}cm，"
        f"限载{vehicle.max_weight / 1000:.1f}吨)"
    )


def risk_message(risk: Any) -> str:
    risk_map = {
        "RISK_OVERWEIGHT": "总重量超过车辆限载，需要减少货物或更换更大车辆。",
        "RISK_NEAR_MAX_WEIGHT": "总重量接近车辆限载，装车前需要复核重量。",
        "RISK_UNPLACED": "存在未装货物，需要换车、加车或拆分运输。",
        "RISK_HIGH_CG": "重心偏高，建议把重货尽量放到底层。",
        "RISK_IMBALANCE": "左右重量不均，建议调整货物左右分布。",
        "RISK_LOW_UTILIZATION": "空间利用率偏低，可考虑更小车辆以降低成本。",
        "RISK_FRAGILE_PRESSED": "易碎品可能被压，需要移到上层或单独保护。",
    }
    code = str(getattr(risk, "code", "") or "")
    detail = str(getattr(risk, "message", "") or "").strip()
    suggestion = str(getattr(risk, "suggestion", "") or "").strip()
    related_items = [
        str(item) for item in (getattr(risk, "related_items", []) or [])
        if str(item).strip()
    ]

    parts = []
    if detail:
        parts.append(detail)
    elif code in risk_map:
        parts.append(risk_map[code])
    else:
        parts.append("发现需要人工复核的装载风险。")

    if suggestion:
        parts.append(f"建议：{suggestion}")
    if related_items:
        parts.append(f"相关货物：{'、'.join(related_items)}")
    return "；".join(parts)


def plan_summary_rows(plan: LoadingPlan) -> List[Dict[str, Any]]:
    return [
        {
            "顺序": p.sequence_order,
            "货物": p.cargo_name,
            "目的地": p.destination,
            "位置": f"x={p.x:.0f}, y={p.y:.0f}, z={p.z:.0f}",
            "尺寸": f"{p.length:.0f}×{p.width:.0f}×{p.height:.0f}cm",
            "重量(kg)": round(p.weight, 1),
        }
        for p in sorted(plan.load_sequence or plan.placed_items, key=lambda item: item.sequence_order)
    ]


def loading_method_rows(plan: LoadingPlan) -> List[Dict[str, Any]]:
    rows = []
    for p in sorted(plan.load_sequence or plan.placed_items, key=lambda item: item.sequence_order):
        layer = "底层" if p.z < plan.vehicle.height / 3 else "中层" if p.z < plan.vehicle.height * 2 / 3 else "上层"
        side = "左侧" if p.y + p.width / 2 < plan.vehicle.width / 2 else "右侧"
        rows.append({
            "步骤": p.sequence_order,
            "操作": f"把 {p.cargo_name} 放到{layer}{side}",
            "定位": f"距车头 {p.x:.0f}cm，距左侧 {p.y:.0f}cm，高度 {p.z:.0f}cm",
            "摆放尺寸": f"{p.length:.0f}×{p.width:.0f}×{p.height:.0f}cm",
            "提醒": loading_step_note(p),
        })
    return rows


def loading_step_note(p: Any) -> str:
    notes = []
    if "重" in str(p.category):
        notes.append("重货放稳，优先贴底")
    if "易碎" in str(p.category):
        notes.append("易碎品勿压，外侧加垫")
    if "液体" in str(p.category):
        notes.append("保持直立，防止倒放")
    return "；".join(notes) or "按坐标贴紧相邻货物，装后绑扎"


def operation_rows_for_workers(rows: List[Dict[str, Any]]) -> pd.DataFrame:
    """Render operation sequence with worker-facing Chinese column names."""
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    rename_map = {
        "step_no": "步骤",
        "vehicle_id": "车辆编号",
        "cargo_id": "货物编号",
        "cargo_name": "货物名称",
        "layer_no": "层号",
        "x": "距车头(cm)",
        "y": "距左侧(cm)",
        "z": "离地高度(cm)",
        "length": "长(cm)",
        "width": "宽(cm)",
        "height": "高(cm)",
        "weight": "重量(kg)",
        "destination": "目的地",
        "category": "类别",
        "operation_note": "操作提示",
    }
    rename_map.setdefault("orientation_note", "摆放方向")
    ordered = [column for column in rename_map if column in df.columns]
    return df[ordered].rename(columns=rename_map)


def deterministic_worker_explanation(plan: LoadingPlan) -> str:
    placed = sorted(plan.load_sequence or plan.placed_items, key=lambda item: item.sequence_order)
    if not placed:
        return "本车暂无已装货物，请检查前一步配载结果。"
    first = placed[0]
    last = placed[-1]
    heavy_count = sum(1 for p in placed if "重" in str(p.category))
    fragile_count = sum(1 for p in placed if "易碎" in str(p.category))
    return (
        f"本车按装车顺序从第 1 件装到第 {len(placed)} 件，先装 {first.cargo_name}，最后装 {last.cargo_name}。"
        f"装车时以车头为 x=0、左侧为 y=0、地板为 z=0，照表中的距离定位。"
        f"本车有 {heavy_count} 件重货、{fragile_count} 件易碎品；重货尽量保持在下层，易碎品上方不要再压重物。"
        "每装完一段货物后做一次绑扎固定，避免运输途中滑移。"
    )


def build_ai_explanations(plan: LoadingPlan, cost_data: Optional[Dict[str, Any]] = None,
                          distance_km: float = 0) -> Dict[str, str]:
    agent = get_agent()
    explainer = get_explainer()
    summary = agent.get_plan_summary(plan)
    return {
        "summary": explainer.explain_summary(summary, plan.vehicle),
        "dispatch": explainer.explain_dispatch(plan),
        "risks": explainer.explain_risks(plan),
        "unplaced": explainer.explain_unplaced(plan),
        "cost": explainer.explain_cost(cost_data or {}, distance_km=distance_km) if cost_data else "",
    }


# ---------------------------------------------------------------------------
# HTML 报告子组件（build_report_html 的内部渲染函数）
# ---------------------------------------------------------------------------

def _html_method_rows(plan: LoadingPlan) -> str:
    """生成装车方法表格 HTML 行。"""
    return "".join(
        f"<tr><td>{row['步骤']}</td><td>{escape(row['操作'])}</td><td>{escape(row['定位'])}</td>"
        f"<td>{escape(row['摆放尺寸'])}</td><td>{escape(row['提醒'])}</td></tr>"
        for row in loading_method_rows(plan)
    )


def _html_operation_steps(plan: LoadingPlan) -> str:
    """生成现场装车作业顺序表格 HTML 行。"""
    operation_rows = build_operation_sequence(plan, original_dims=current_original_dims())
    return "".join(
        f"<tr><td>{row['step_no']}</td><td>{escape(str(row['cargo_id']))}</td>"
        f"<td>{escape(str(row['cargo_name']))}</td><td>{row['layer_no']}</td>"
        f"<td>{row['x']:.0f},{row['y']:.0f},{row['z']:.0f}</td>"
        f"<td>{escape(str(row['orientation_note']))}</td>"
        f"<td>{escape(str(row['destination']))}</td><td>{escape(str(row['operation_note']))}</td></tr>"
        for row in operation_rows
    )


def _html_unplaced_rows(plan: LoadingPlan) -> str:
    """生成未装货物表格 HTML 行。"""
    unplaced_summary = build_unplaced_summary(plan)
    return "".join(
        f"<tr><td>{escape(str(row['cargo_id']))}</td><td>{escape(str(row['cargo_name']))}</td>"
        f"<td>{escape(str(row['reason']))}</td><td>{escape(str(row['advice']))}</td></tr>"
        for row in unplaced_summary["rows"]
    ) or "<tr><td colspan='4'>未装货物 0 件。</td></tr>"


def _html_checklist(plan: LoadingPlan) -> str:
    """生成现场复核清单表格 HTML 行。"""
    return "".join(
        f"<tr><td>{escape(row['stage'])}</td><td>{escape(row['check_item'])}</td>"
        f"<td>{escape(row['standard'])}</td></tr>"
        for row in build_site_checklist(plan)
    )


def _html_load_sequence(plan: LoadingPlan) -> str:
    """生成装车顺序表格 HTML 行。"""
    return "".join(
        f"<tr><td>{p.sequence_order}</td><td>{escape(p.cargo_name)}</td><td>{escape(p.destination)}</td>"
        f"<td>{p.x:.0f},{p.y:.0f},{p.z:.0f}</td><td>{p.length:.0f}×{p.width:.0f}×{p.height:.0f}</td><td>{p.weight:.1f}</td></tr>"
        for p in sorted(plan.load_sequence or plan.placed_items, key=lambda item: item.sequence_order)
    )


def _html_risks(plan: LoadingPlan) -> str:
    """生成风险提示列表 HTML。"""
    return "".join(
        f"<li><strong>{escape(r.code)}</strong>：{escape(risk_message(r))}</li>"
        for r in plan.risks
    ) or "<li>未发现明显风险。</li>"


def _html_unplaced_list(plan: LoadingPlan) -> str:
    """生成未装货物列表 HTML。"""
    return "".join(
        f"<li>{escape(u.name)} ({escape(u.id)})</li>" for u in plan.unplaced_items
    ) or "<li>无未装货物。</li>"


def _html_cost_section(cost_data: Optional[Dict[str, Any]]) -> str:
    """生成费用段落 HTML，无有效数据时返回空字符串。"""
    if cost_data and not cost_data.get("error"):
        total = escape(str(cost_data.get("total", cost_data.get("grand_total", "-"))))
        return f"<p><strong>估算费用：</strong>{total} 元</p>"
    return ""


_REPORT_CSS = """\
body { font-family: "Microsoft YaHei", Arial, sans-serif; margin: 32px; color: #1f2937; }
h1 { color: #111827; }
h2 { border-left: 4px solid #ef4444; padding-left: 10px; margin-top: 28px; }
table { border-collapse: collapse; width: 100%; margin-top: 12px; }
th, td { border: 1px solid #e5e7eb; padding: 8px 10px; text-align: left; }
th { background: #f3f4f6; }
.note { background: #e8f2ff; padding: 12px 14px; border-radius: 8px; color: #1565c0; }
.worker { background: #fff7ed; border: 1px solid #fed7aa; padding: 14px 16px; border-radius: 8px; }
.ai { background: #f8fafc; border: 1px solid #e5e7eb; padding: 14px 16px; border-radius: 8px; white-space: pre-line; }"""


def build_report_html(plan: LoadingPlan, distance_km: float, cost_data: Optional[Dict[str, Any]]) -> str:
    """生成本车 HTML 装车方案报告。"""
    explanations = build_ai_explanations(plan, cost_data, distance_km)
    unplaced_summary = build_unplaced_summary(plan)

    # 视图拆解
    cost_html = _html_cost_section(cost_data)
    worker = escape(deterministic_worker_explanation(plan))
    logic = escape(build_plan_logic_explanation(plan))
    risk_advice = escape(build_risk_advice(plan))

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>LoadAgent 装车方案报告</title>
<style>{_REPORT_CSS}</style>
</head>
<body>
<h1>LoadAgent 装车方案报告</h1>
<p class="note">算法做决策，LLM 只做解释；本报告供装车和复核使用。</p>
<p><strong>车辆：</strong>{escape(vehicle_display_name(plan))}</p>
<p><strong>运输距离：</strong>{distance_km:.1f} 公里</p>
<p><strong>已装：</strong>{len(plan.placed_items)} 件，<strong>未装：</strong>{len(plan.unplaced_items)} 件，<strong>体积利用率：</strong>{plan.volume_utilization:.1f}%</p>
{cost_html}
<h2>给装车工人的操作说明</h2>
<div class="worker">{worker}</div>
<h2>方案逻辑解释（确定性生成）</h2>
<div class="worker">{logic}</div>
<h2>精细化风险建议（确定性生成）</h2>
<div class="worker">{risk_advice}</div>
<h2>未装货物识别与处理建议</h2>
<p>{escape(unplaced_summary['message'])}</p>
<table><thead><tr><th>货物编号</th><th>货物名称</th><th>未装原因</th><th>处理建议</th></tr></thead><tbody>{_html_unplaced_rows(plan)}</tbody></table>
<h2>现场作业复核清单</h2>
<table><thead><tr><th>阶段</th><th>复核项</th><th>验收标准</th></tr></thead><tbody>{_html_checklist(plan)}</tbody></table>
<h2>现场装车作业顺序</h2>
<table><thead><tr><th>步骤</th><th>货物编号</th><th>货物名称</th><th>层号</th><th>位置 x,y,z</th><th>摆放方向</th><th>目的地</th><th>操作提示</th></tr></thead><tbody>{_html_operation_steps(plan)}</tbody></table>
<h2>大模型解释</h2>
<div class="ai"><strong>方案摘要：</strong><br>{escape(explanations['summary'])}<br><br><strong>现场提醒：</strong><br>{escape(explanations['dispatch'])}</div>
<h2>具体装车方法</h2>
<table><thead><tr><th>步骤</th><th>怎么放</th><th>定位</th><th>摆放尺寸</th><th>现场提醒</th></tr></thead><tbody>{_html_method_rows(plan)}</tbody></table>
<h2>装车顺序</h2>
<table><thead><tr><th>顺序</th><th>货物</th><th>目的地</th><th>位置 x,y,z</th><th>尺寸 cm</th><th>重量 kg</th></tr></thead><tbody>{_html_load_sequence(plan)}</tbody></table>
<h2>未装货物</h2><ul>{_html_unplaced_list(plan)}</ul>
<h2>风险提示</h2><ul>{_html_risks(plan)}</ul>
<div class="ai">{escape(explanations['risks'])}</div>
<h2>未装处理建议</h2>
<div class="ai">{escape(explanations['unplaced'])}</div>
{f"<h2>费用解释</h2><div class='ai'>{escape(explanations['cost'])}</div>" if explanations.get('cost') else ""}
</body>
</html>"""


def render_plan_detail(
    plan: LoadingPlan,
    idx: int,
    distance_km: float,
    per_vehicle_cost: Optional[Dict[str, Any]],
) -> None:
    st.markdown(f"**第 {idx + 1} 辆车：{vehicle_display_name(plan)}**")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("已装", len(plan.placed_items))
    m2.metric("未装", len(plan.unplaced_items))
    m3.metric("体积利用率", f"{plan.volume_utilization:.1f}%")
    m4.metric("重量利用率", f"{plan.weight_utilization:.1f}%")

    if plan.unplaced_items:
        st.warning("这辆车仍有未装货物，需要加车、换车或拆分运输。")

    st.markdown("**工人装车方法**")
    st.info(deterministic_worker_explanation(plan))
    method_df = pd.DataFrame(loading_method_rows(plan))
    if not method_df.empty:
        st.dataframe(method_df, use_container_width=True, hide_index=True)
    st.markdown("**现场装车作业顺序**")
    operation_rows = build_operation_sequence(plan, original_dims=current_original_dims())
    st.markdown("**方案逻辑解释（确定性生成）**")
    st.info(build_plan_logic_explanation(plan))
    st.markdown("**精细化风险建议（确定性生成）**")
    st.warning(build_risk_advice(plan))
    unplaced_summary = build_unplaced_summary(plan)
    st.markdown("**未装货物识别与处理建议**")
    st.info(unplaced_summary["message"])
    if unplaced_summary["rows"]:
        st.dataframe(pd.DataFrame(unplaced_summary["rows"]), use_container_width=True, hide_index=True)
    st.markdown("**现场作业复核清单**")
    st.dataframe(pd.DataFrame(build_site_checklist(plan)), use_container_width=True, hide_index=True)
    if operation_rows:
        st.dataframe(operation_rows_for_workers(operation_rows), use_container_width=True, hide_index=True)
        st.download_button(
            "下载本车装车作业顺序 CSV",
            data=operation_sequence_to_csv(operation_rows),
            file_name=f"LoadAgent_operation_sequence_vehicle_{idx + 1}.csv",
            mime="text/csv",
            key=f"download_operation_sequence_{idx}",
        )
    else:
        st.info("本车暂无已装货物，未生成作业顺序。")

    with st.expander("大模型解释（只解释，不参与计算）", expanded=True):
        explainer = get_explainer()
        if explainer.enabled:
            st.caption("DeepSeek 解释已启用；装箱坐标和配车结果仍由确定性算法生成。")
        else:
            st.caption("DeepSeek API 未启用，当前使用系统模板解释；装箱坐标和配车结果不受影响。")
        explanations = build_ai_explanations(plan, per_vehicle_cost, distance_km)
        st.markdown("**方案摘要**")
        st.write(explanations["summary"])
        st.markdown("**现场提醒**")
        st.write(explanations["dispatch"])

    st.markdown("**装车顺序**")
    st.dataframe(pd.DataFrame(plan_summary_rows(plan)), use_container_width=True, hide_index=True)

    if plan.unplaced_items:
        st.markdown("**未装货物**")
        st.dataframe(pd.DataFrame(cargo_to_rows(plan.unplaced_items)), use_container_width=True, hide_index=True)

    if plan.risks:
        st.markdown("**风险提示**")
        for risk in plan.risks:
            st.warning(f"{risk.code}：{risk_message(risk)}")
        with st.expander("风险解释", expanded=False):
            st.write(explanations["risks"])

    if plan.unplaced_items:
        with st.expander("未装货物处理建议", expanded=True):
            st.write(explanations["unplaced"])

    v1, v2 = st.tabs(["3D 视图", "分层视图"])
    with v1:
        st.plotly_chart(
            build_3d_figure(plan),
            use_container_width=True,
            key=f"plan_{idx}_{plan.plan_id}_3d",
        )
    with v2:
        st.plotly_chart(
            build_layer_figure(plan),
            use_container_width=True,
            key=f"plan_{idx}_{plan.plan_id}_layer",
        )
        layer_table = build_layer_table(plan)
        if layer_table.empty:
            st.info("暂无分层数据。")
        else:
            st.caption("统计表按货物中心高度归层；上方图会把跨层货物显示在所有相交层。")
            st.dataframe(layer_table, use_container_width=True, hide_index=True)

    report_html = build_report_html(plan, distance_km, per_vehicle_cost)
    st.download_button(
        "下载本车 HTML 报告",
        data=report_html.encode("utf-8"),
        file_name=f"LoadAgent_装车方案_第{idx + 1}车.html",
        mime="text/html",
        key=f"download_plan_{idx}",
    )


init_state()
agent = get_agent()

st.title("LoadAgent — 智能配载决策辅助系统")
st.caption("智能进口→数据审核→装载规则→配载分析→方案查看｜算法做决策，LLM 做解释")

tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "1. 数据上传", "2. 数据审核", "3. 装载规则", "4. 配载分析", "5. 方案查看",
])

with tab1:
    st.subheader("智能导入数据货物")
    st.caption("支持上传 CSV/Excel，或直接粘贴自然语言、表格、JSON。")
    left, right = st.columns(2)

    with left:
        st.markdown("**方式一：上传文件（CSV / Excel）**")
        uploaded = st.file_uploader("上传货物文件", type=["csv", "xlsx", "xls", "txt", "tsv"])
        if st.button("上传并解析", disabled=uploaded is None, key="upload_parse"):
            try:
                items, import_result = import_upload(uploaded.getvalue(), uploaded.name)
                set_cargo_items(items, import_result, notice=f"已导入 {len(items)} 类货物。")
                st.success(st.session_state["load_notice"])
            except Exception as exc:
                st.session_state["last_error"] = str(exc)
                st.session_state["load_notice"] = ""
                st.error(f"解析失败：{exc}")

    with right:
        st.markdown("**方式二：粘贴文本（自然语言 / 表格 / JSON）**")
        pasted = st.text_area(
            "粘贴货物数据",
            height=145,
            placeholder="例如：冰箱 80x65x180cm 75kg 4台 到北京朝阳\n洗衣机 60x60x85cm 35kg 6台 到北京丰台",
        )
        if st.button("解析粘贴文本", disabled=not pasted.strip(), key="paste_parse"):
            try:
                items, import_result = import_text(pasted)
                set_cargo_items(items, import_result, notice=f"已导入 {len(items)} 类货物。")
                st.success(st.session_state["load_notice"])
            except Exception as exc:
                st.session_state["last_error"] = str(exc)
                st.session_state["load_notice"] = ""
                st.error(f"解析失败：{exc}")

    st.divider()
    st.subheader("车辆 / 车型数据上传")
    st.caption("用于补充车辆库。车辆表请上传到这里，不要上传到货物入口。")
    vehicle_file = st.file_uploader(
        "上传车辆/车型文件",
        type=["csv", "xlsx", "xls"],
        key="vehicle_upload",
    )
    if st.button("上传并注册车辆", disabled=vehicle_file is None, key="vehicle_parse"):
        try:
            vehicles, vehicle_result = parse_vehicle_upload(vehicle_file.getvalue(), vehicle_file.name)
            set_uploaded_vehicles(vehicles, vehicle_result)
            st.success(f"已注册 {len(vehicles)} 辆/类车辆，可在配载分析中使用。")
        except Exception as exc:
            st.session_state["last_error"] = str(exc)
            st.error(f"车辆数据解析失败：{exc}")

    uploaded_ids = st.session_state.get("uploaded_vehicle_ids", [])
    if uploaded_ids:
        uploaded_vehicles = [
            VehicleLibrary.get_vehicle(vehicle_id)
            for vehicle_id in uploaded_ids
            if VehicleLibrary.get_vehicle(vehicle_id) is not None
        ]
        st.markdown("**本次上传车辆**")
        render_table(vehicle_to_rows(uploaded_vehicles))

    st.divider()
    c1, c2 = st.columns([1, 1])
    c1.button(
        "载入演示数据（标准）",
        key="load_demo_standard",
        on_click=set_cargo_items,
        args=(
            DEMO_STANDARD,
            {"success": True, "format_detected": "demo_standard", "confidence": 1.0},
            "已载入标准演示数据。",
        ),
    )
    c2.button(
        "载入演示数据（非标）",
        key="load_demo_non_standard",
        on_click=set_cargo_items,
        args=(
            DEMO_NON_STANDARD,
            {"success": True, "format_detected": "demo_non_standard", "confidence": 1.0},
            "已载入非标演示数据。",
        ),
    )

    st.divider()
    if st.session_state.get("load_notice"):
        st.success(st.session_state["load_notice"])
    st.subheader("当前货物清单")
    if not st.session_state["cargo_items"]:
        st.markdown('<div class="worker-note">尚无货物数据。请上传文件、粘贴文本，或加载演示数据。</div>', unsafe_allow_html=True)
    else:
        try:
            render_table(cargo_to_rows(st.session_state["cargo_items"]))
        except Exception as exc:
            st.error(f"货物清单显示失败：{exc}")

with tab2:
    st.subheader("数据查阅")
    items = current_items()
    if not items:
        st.info("请先在「数据上传」标签页准备货物数据。")
    else:
        report = check_items(items)
        if report["errors"]:
            st.markdown('<div class="bad-line">状态：blocked（发现必须修正的问题）</div>', unsafe_allow_html=True)
            for err in report["errors"][:8]:
                st.error(err)
        else:
            st.markdown('<div class="ok-line">状态：ok（未发现明显问题）</div>', unsafe_allow_html=True)
        if report["warnings"]:
            st.markdown("**需要人工确认：**")
            for warn in report["warnings"][:8]:
                st.warning(warn)

        total_pieces = sum(item.quantity for item in items)
        total_weight = sum(item.weight * item.quantity for item in items)
        total_volume = sum(item.length * item.width * item.height * item.quantity for item in items) / 1_000_000
        m1, m2, m3 = st.columns(3)
        m1.metric("货物种类", len(items))
        m2.metric("总件数", total_pieces)
        m3.metric("总体积", f"{total_volume:.1f} m³")
        st.caption(f"总重量约 {total_weight:.1f} kg。")

        st.divider()
        st.subheader("非标准形状货物估方提示")
        non_standard = [i for i in items if i.shape and i.shape != "标准长方体"]
        if non_standard:
            st.warning(f"发现 {len(non_standard)} 类非标准形状货物，系统将按等效长方体参与装载计算。")
            render_table(cargo_to_rows(non_standard))
        else:
            st.caption("目前无非标准形状货物（圆柱体/软袋/不规则等）。")

with tab3:
    st.subheader("装载规则（14 条可执行后检规则）")
    st.caption("规则来自 config.json 与 src/rule_engine.py；装箱后由确定性程序检查，LLM 不参与判定。")
    for rule_id, name, rule_type, desc, _priority in RULE_CATALOG:
        cols = st.columns([5, 1])
        with cols[0]:
            st.markdown(f"**{name}**　`{rule_type_label(rule_type)}`")
            st.caption(desc)
        with cols[1]:
            st.session_state["rule_enabled"][rule_id] = st.toggle(
                "启用",
                value=st.session_state["rule_enabled"].get(rule_id, True),
                key=f"rule_{rule_id}",
            )
        st.divider()

with tab4:
    st.subheader("配载分析")
    items = current_items()
    if not items:
        st.info("请先在「数据上传」标签页准备货物数据。")
    else:
        left, right = st.columns(2)
        with left:
            distance = st.number_input("运输距离（公里）", min_value=0.0, value=float(st.session_state["distance_km"]), step=10.0)
            st.session_state["distance_km"] = distance
        with right:
            allocation_label = st.selectbox(
                "配车方式",
                ["自动配车（优先装完）", "手动指定车辆", "混合车辆组合"],
            )
            allocation_mode = {
                "自动配车（优先装完）": "auto",
                "手动指定车辆": "specified",
                "混合车辆组合": "mixed",
            }[allocation_label]

        force_key = None
        if allocation_mode == "specified":
            options = vehicle_options()
            specified_options = [o for o in options if o["key"] is not None]
            labels = [o["label"] for o in specified_options]
            selected_label = st.selectbox("手动指定车辆", labels)
            force_key = specified_options[labels.index(selected_label)]["key"]
        elif allocation_mode == "mixed":
            st.caption("系统会组合不同车辆，优先减少未装货物，再兼顾车辆数量和利用率。")
        else:
            st.caption("系统会自动估算车辆类型和车辆数，优先把货装完。")

        st.markdown("**系统参数配置**")
        current_params = normalize_decision_parameters(st.session_state.get("decision_parameters"))
        p1, p2, p3 = st.columns(3)
        with p1:
            objective_label = st.selectbox(
                "决策模式",
                ["均衡模式", "空间利用率优先", "配送时效优先", "货损风险优先"],
                index=["balanced", "space_first", "delivery_first", "damage_first"].index(
                    current_params["objective_mode"]
                ),
            )
        with p2:
            target_volume = st.number_input(
                "目标体积利用率（%）",
                min_value=0.0,
                max_value=100.0,
                value=float(current_params["target_volume_utilization"]),
                step=5.0,
            )
        with p3:
            target_weight = st.number_input(
                "目标重量利用率（%）",
                min_value=0.0,
                max_value=100.0,
                value=float(current_params["target_weight_utilization"]),
                step=5.0,
            )
        p4, p5 = st.columns(2)
        with p4:
            max_seconds = st.number_input(
                "目标生成耗时（秒）",
                min_value=1.0,
                max_value=600.0,
                value=float(current_params["max_generation_seconds"]),
                step=5.0,
            )
        with p5:
            allow_overflow = st.checkbox(
                "允许自动补充车辆承接溢出货物",
                value=bool(current_params["allow_overflow_vehicle"]),
            )
        objective_mode = {
            "均衡模式": "balanced",
            "空间利用率优先": "space_first",
            "配送时效优先": "delivery_first",
            "货损风险优先": "damage_first",
        }[objective_label]
        st.session_state["decision_parameters"] = normalize_decision_parameters({
            "objective_mode": objective_mode,
            "target_volume_utilization": target_volume,
            "target_weight_utilization": target_weight,
            "max_generation_seconds": max_seconds,
            "allow_overflow_vehicle": allow_overflow,
        })
        st.caption(build_parameter_summary(st.session_state["decision_parameters"])["message"])

        if st.button("开始生成装车方案", type="primary", use_container_width=True):
            with st.spinner("算法运行中：车辆推荐、装箱、风险评估、费用估算..."):
                try:
                    run_allocation(force_key, distance, allocation_mode)
                except Exception as exc:
                    import traceback as _tb
                    st.session_state["last_error"] = str(exc)
                    st.error(f"配载分析失败：{exc}")
                    st.code(_tb.format_exc())
            if st.session_state.get("last_error"):
                st.error(st.session_state["last_error"])
            else:
                elapsed = st.session_state.get("plan_generation_seconds", 0.0)
                st.success(f"配载完成：{len(st.session_state['plans'])} 辆车，用时 {elapsed:.2f} 秒。请切换到「方案查看」。")

        alloc = st.session_state.get("allocation")
        if alloc and not alloc.get("error"):
            st.divider()
            c1, c2, c3 = st.columns(3)
            rec = alloc.get("recommended") or alloc.get("recommendation") or {}
            if not isinstance(rec, dict):
                rec = {}
            actual_plan_count = len(st.session_state.get("plans", []))
            estimated_count = alloc.get("vehicle_count") or alloc.get("total_vehicle_count") or 0
            vehicle_count = max(actual_plan_count, estimated_count)
            c1.metric("推荐车辆数", vehicle_count)

            # 优先用实际方案（plans）计算总体利用率；推荐阶段（rec）的 estimate 可能缺失或为 0。
            plans = st.session_state.get("plans", [])
            if plans:
                total_used_volume = sum(p.total_volume for p in plans)
                total_max_volume = sum(p.vehicle.max_volume for p in plans)
                total_used_weight = sum(p.total_weight for p in plans)
                total_max_weight = sum(p.vehicle.max_weight for p in plans)
                overall_volume_rate = (
                    total_used_volume / total_max_volume * 100 if total_max_volume > 0 else 0.0
                )
                overall_weight_rate = (
                    total_used_weight / total_max_weight * 100 if total_max_weight > 0 else 0.0
                )
            else:
                overall_volume_rate = rec.get("volume_rate", rec.get("volume_ratio", 0.0))
                overall_weight_rate = rec.get("weight_rate", 0.0)

            c2.metric("体积装载率", f"{overall_volume_rate:.1f}%")
            c3.metric("重量装载率", f"{overall_weight_rate:.1f}%")
            if alloc.get("recommendation") and isinstance(alloc.get("recommendation"), str):
                st.caption(f"推荐组合：{alloc['recommendation']}")
            pva = alloc.get("per_vehicle_analysis", [])
            if pva:
                st.dataframe(pd.DataFrame(pva), width="stretch", hide_index=True)
            elif alloc.get("combinations"):
                st.dataframe(pd.DataFrame(alloc["combinations"]), width="stretch", hide_index=True)

            plan_rows = []
            for i, plan in enumerate(st.session_state.get("plans", []), start=1):
                plan_rows.append({
                    "车辆": f"第{i}辆",
                    "车辆类型": plan.vehicle.vehicle_type,
                    "已装件数": len(plan.placed_items),
                    "未装件数": len(plan.unplaced_items),
                    "体积利用率": f"{plan.volume_utilization:.1f}%",
                    "重量利用率": f"{plan.weight_utilization:.1f}%",
                    "总重量(kg)": round(plan.total_weight, 1),
                    "总体积(m³)": round(plan.total_volume / 1_000_000, 2),
                })
            if plan_rows:
                st.markdown("**每车装载结果**")
                st.dataframe(pd.DataFrame(plan_rows), width="stretch", hide_index=True)
                unplaced_total = sum(len(plan.unplaced_items) for plan in st.session_state.get("plans", []))
                if unplaced_total:
                    st.warning(f"仍有 {unplaced_total} 件货物未装入当前方案，需要加车、换车或拆分运输。")

with tab5:
    st.subheader("方案查看")
    plans: List[LoadingPlan] = st.session_state.get("plans", [])
    if not plans:
        st.markdown('<div class="worker-note">尚无配载方案，请先在「配载分析」标签页点击「开始配载分析」。</div>', unsafe_allow_html=True)
    else:
        costs = st.session_state.get("costs") or {}
        total_placed = sum(len(plan.placed_items) for plan in plans)
        total_unplaced = sum(len(plan.unplaced_items) for plan in plans)
        total_weight = sum(plan.total_weight for plan in plans)
        total_volume = sum(plan.total_volume for plan in plans) / 1_000_000

        data_summary = build_data_check_summary(
            st.session_state.get("import_result"),
            cargo_count=len(st.session_state.get("cargo_items", [])),
        )
        rule_summary = build_rule_confirmation(
            RULE_CATALOG,
            st.session_state.get("rule_enabled", {}),
        )
        st.markdown(decision_summary_markdown(data_summary, rule_summary))
        parameter_summary = build_parameter_summary(st.session_state.get("decision_parameters"))
        metrics = build_decision_metrics(
            plans,
            st.session_state.get("decision_parameters"),
            generation_seconds=st.session_state.get("plan_generation_seconds", 0.0),
            data_warning_count=data_summary.get("warning_count", 0),
        )
        st.markdown("### 参数配置与指标验收")
        st.info(parameter_summary["message"])
        if metrics["acceptance"]["passed"]:
            st.success(metrics["acceptance"]["message"])
        else:
            st.warning(metrics["acceptance"]["message"])
        st.dataframe(pd.DataFrame(metrics["rows"]), use_container_width=True, hide_index=True)
        if data_summary.get("warnings"):
            with st.expander("数据体检提示明细", expanded=False):
                for warning in data_summary["warnings"]:
                    st.warning(warning)
        if rule_summary.get("disabled_rules"):
            with st.expander("已跳过规则明细", expanded=False):
                st.dataframe(pd.DataFrame(rule_summary["disabled_rules"]), use_container_width=True, hide_index=True)

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("车辆数", len(plans))
        c2.metric("总已装", total_placed)
        c3.metric("总未装", total_unplaced)
        c4.metric("总重量", f"{total_weight:.0f} kg")

        if total_unplaced:
            st.warning(f"当前多车方案仍有 {total_unplaced} 件未装货物，需要加车、换车或拆分运输。")

        overview_rows = []
        for i, plan in enumerate(plans, start=1):
            overview_rows.append({
                "车辆": f"第{i}辆",
                "车辆类型": plan.vehicle.vehicle_type,
                "已装": len(plan.placed_items),
                "未装": len(plan.unplaced_items),
                "体积利用率": f"{plan.volume_utilization:.1f}%",
                "重量利用率": f"{plan.weight_utilization:.1f}%",
                "重量(kg)": round(plan.total_weight, 1),
                "体积(m³)": round(plan.total_volume / 1_000_000, 2),
            })
        st.markdown("**车辆总览**")
        st.dataframe(pd.DataFrame(overview_rows), use_container_width=True, hide_index=True)
        st.caption(f"总装载体积约 {total_volume:.2f} m³。点击下面的车辆标签查看每辆车的装车顺序、风险和图示。")

        st.divider()
        if len(plans) <= 8:
            vehicle_tabs = st.tabs([
                f"第{i + 1}车（{len(plan.placed_items)}装/{len(plan.unplaced_items)}未）"
                for i, plan in enumerate(plans)
            ])
            for idx, (vehicle_tab, plan) in enumerate(zip(vehicle_tabs, plans)):
                with vehicle_tab:
                    per_vehicle_cost = None
                    if isinstance(costs, dict) and costs.get("per_vehicle") and idx < len(costs["per_vehicle"]):
                        per_vehicle_cost = costs["per_vehicle"][idx]
                    render_plan_detail(plan, idx, st.session_state["distance_km"], per_vehicle_cost)
        else:
            labels = [
                f"第 {i + 1} 辆车：已装 {len(plan.placed_items)} 件，未装 {len(plan.unplaced_items)} 件"
                for i, plan in enumerate(plans)
            ]
            selected = st.selectbox("车辆较多，选择一辆查看详情", labels)
            idx = labels.index(selected)
            per_vehicle_cost = None
            if isinstance(costs, dict) and costs.get("per_vehicle") and idx < len(costs["per_vehicle"]):
                per_vehicle_cost = costs["per_vehicle"][idx]
            render_plan_detail(plans[idx], idx, st.session_state["distance_km"], per_vehicle_cost)
