"""Stateless enterprise arrival preview; never compiles a fleet or starts a run."""

from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
import re

from openpyxl import load_workbook

from .warehouse_order_plan import read_orders
from src.loadagent.application.realtime.calendar_plan import LOCAL_TZ, timestamp

ATTRIBUTES = {
    "易碎": "fragile", "紧急": "urgent", "承压状态": "load_bearing_status",
    "允许堆叠": "can_stack", "允许旋转": "can_rotate", "支撑状态": "support_status",
    "朝向约束已知": "orientation_constraints_known",
}
SIM27D_LANES = {"沈阳", "兰州", "哈尔滨", "长春"}


def preview_orders(data, filename, profile, *, dataset_id, batch_id):
    for value in (dataset_id, batch_id):
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", value):
            raise ValueError("数据集ID和批次ID须为1至80位字母、数字、点、下划线或短横线")
    if not filename.lower().endswith(".xlsx"):
        raise ValueError("企业到场预览请上传原始Excel .xlsx文件")
    plan = read_orders(data, filename, profile)
    wb = load_workbook(BytesIO(data), read_only=True, data_only=False)
    try:
        rows = wb["货物到场计划"].iter_rows(values_only=True)
        headers = next(rows)
        original = [dict(zip(headers, row)) for row in rows if any(v is not None for v in row)]
    finally:
        wb.close()
    by_cargo = {str(row["货物ID"]): row for row in original}
    orders, cargo_ids = set(), set()
    missing_freight = 0
    unknown = Counter()
    for event in plan["events"]:
        p = event["payload"]
        cargo_id = p["order_id"]
        row = by_cargo[cargo_id]
        order_id = str(row.get("运单号") or "").strip()
        if not order_id or order_id in orders or cargo_id in cargo_ids:
            raise ValueError("企业订单ID或货物ID为空或重复（跨专线同样检查）")
        orders.add(order_id)
        cargo_ids.add(cargo_id)
        p.update(order_id=order_id, cargo_id=cargo_id, dataset_id=dataset_id,
                 source_kind="ENTERPRISE_HISTORICAL_ARRIVAL_REPLAY")
        event["event_id"] = f"ORDER-{order_id}"
        event["idempotency_key"] = f"{dataset_id}:{order_id}"
        attributes = {}
        for column, key in ATTRIBUTES.items():
            value = row.get(column)
            if value is None:
                p.pop(key, None)
                unknown[column] += 1
            attributes[column] = value
        p["business_attributes"] = attributes
        p.pop("max_delay_days", None)
        revenue = p.pop("freight_currency", None)
        p["historical_freight_yuan"] = revenue
        p["freight_semantics"] = "HISTORICAL_WAYBILL_REVENUE_PROXY"
        missing_freight += revenue is None
        if p.get("dimension_source") not in {"measured", "declared", "synthetic"}:
            raise ValueError("企业到场数据须明确尺寸来源：measured、declared或synthetic")
        if dataset_id == "SIM-27D-BASE":
            at = timestamp(event["at"])
            if event["lane"] not in SIM27D_LANES:
                raise ValueError("SIM-27D-BASE只接受沈阳、兰州、哈尔滨、长春四条明确专线")
            if not datetime(2025, 7, 1, tzinfo=LOCAL_TZ) <= at < datetime(2025, 7, 28, tzinfo=LOCAL_TZ):
                raise ValueError("SIM-27D-BASE到场时间超出2025年7月1日至27日窗口")
            if p["dimension_source"] != "synthetic":
                raise ValueError("SIM-27D-BASE尺寸来源须保留synthetic")
    file_hash = sha256(data).hexdigest()
    metadata = {
        "dataset_id": dataset_id, "batch_id": batch_id, "data_version": dataset_id,
        "source_kind": "ENTERPRISE_HISTORICAL_ARRIVAL_REPLAY",
        "original_filename": filename, "source_sha256": file_hash,
        "preview_id": f"{dataset_id}:{file_hash}",
        "previewed_at": datetime.now(LOCAL_TZ).isoformat(),
        "arrival_basis": "SUPPLIED_ARRIVAL_TIME", "timezone": "UTC+08:00",
        "validation_status": "PASS", "phase": "PREVIEW_ONLY",
    }
    plan["generation"].update(kind="ENTERPRISE_ARRIVAL_PREVIEW_V1", import_metadata=metadata)
    plan["contract_version"] = "loadagent-enterprise-arrival-preview-v1"
    events = plan["events"]
    start = min(timestamp(e["at"]) for e in events)
    end = max(timestamp(e["at"]) for e in events) + timedelta(hours=1)
    return {
        "plan": plan, "start": start.isoformat(), "end": end.isoformat(),
        "computation_allowed": False, "import_metadata": metadata,
        "summary": {"orders": len(events), "physical_cargo_units": sum(e["payload"]["quantity"] for e in events),
                    "physical_vehicles": 0, "lanes": len({e["lane"] for e in events}),
                    "lane_orders": dict(Counter(e["lane"] for e in events)),
                    "missing_freight": missing_freight, "unknown_attributes": dict(unknown),
                    "geometry_sources": dict(Counter(e["payload"]["dimension_source"] for e in events)),
                    "duplicate_orders": 0, "duplicate_cargo_ids": 0},
        "warnings": [
            "企业历史到场数据 · 仅预览。核对完成后另行安排计算。",
            "synthetic为总体积与件数推导的合成几何；业务属性空值显示为未知。",
            f"历史运费缺失{missing_freight}票，保留空值；金额仅作整票收入侧代理，保存在historical_freight_yuan。",
        ],
    }
