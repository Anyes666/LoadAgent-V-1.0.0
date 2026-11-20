"""发运单 → 既有 3D 配载管线的交接服务（阶段 C）。

把动态台「已确认」的发运单集合转换为既有 cargo/vehicle CSV 契约（与
run_daily_vehicle_workflow 的校验入口一致），从而完整复用：
BlockSpace 3D + R001-R014 → 决策包 → 结果区/影子库/四件套导出。

3D 未装件由控制台读取决策包 unplaced_cargo_ids 后经 CargoPool.return_orders 回流。
"""

from __future__ import annotations

import csv
import io


def _f(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def build_handoff_csvs(session, confirmed_ids: list[str], lane: dict) -> dict:
    """确认发运单 → {status, cargo_bytes, vehicle_bytes, ...}。

    - cargo 行：订单按件展开（cargo_id = f"{order_id}-{k}"），米转厘米，契约与产品
      cargo.csv 一致（fragile/can_rotate/can_stack/unload_seq）；
    - vehicle 行：车型 → 线路车型池实例（内尺寸 cm + fixed_cost），每趟发运单的
      vehicle_ids 逐辆实例化；
    - confirmed_ids 中不存在/未确认的 id 忽略；无有效发运单返回 status="empty"。
    """
    dispatches = {d["dispatch_id"]: d for d in session.dispatches}
    selected = [dispatches[i] for i in (confirmed_ids or []) if i in dispatches]
    if not selected:
        return {"status": "empty", "reason": "没有可交接的已确认发运单"}

    by_type = {v["vehicle_type_id"]: v for v in lane.get("vehicle_types", [])}
    buf_cargo = io.StringIO()
    w = csv.writer(buf_cargo)
    w.writerow(
        [
            "cargo_id",
            "order_id",
            "waybill_no",
            "waybill_label",
            "destination",
            "length_cm",
            "width_cm",
            "height_cm",
            "weight_kg",
            "fragile",
            "can_rotate",
            "can_stack",
            "unload_seq",
            "category",
            "shape",
            "hazardous_status",
            "packaging_status",
            "load_bearing_status",
            "support_status",
        ]
    )
    order_ids: list[str] = []
    pieces = 0
    next_piece_index: dict[str, int] = {}
    for d in selected:
        snapshots = d.get("orders_snapshot") or []
        if not snapshots:
            snapshots = [
                session.pool.orders[oid]
                for oid in d.get("order_ids", [])
                if oid in session.pool.orders
            ]
        for snapshot in snapshots:
            oid = str(snapshot.get("order_id") or "")
            if not oid:
                continue
            o = dict(snapshot)
            order_ids.append(oid)
            L = round(_f(o.get("unit_length_m")) * 100, 2)
            W = round(_f(o.get("unit_width_m")) * 100, 2)
            H = round(_f(o.get("unit_height_m")) * 100, 2)
            start = next_piece_index.get(oid, 0) + 1
            quantity = max(0, int(o.get("quantity") or 0))
            waybill_no = str(o.get("waybill_no") or "").strip()
            waybill_suffix = (waybill_no or oid)[-4:]
            for k in range(start, start + quantity):
                waybill_label = f"{waybill_suffix}-{k}" if waybill_suffix else ""
                w.writerow(
                    [
                        f"{oid}-{k}",
                        oid,
                        waybill_no,
                        waybill_label,
                        o.get("destination", ""),
                        L,
                        W,
                        H,
                        _f(o.get("unit_weight_kg")),
                        "yes" if o.get("fragile") else "no",
                        "yes",
                        "yes",
                        1,
                        o.get("category", ""),
                        o.get("shape", ""),
                        o.get("hazardous_status", ""),
                        o.get("packaging_status", ""),
                        o.get("load_bearing_status", ""),
                        o.get("support_status", ""),
                    ]
                )
                pieces += 1
            next_piece_index[oid] = start + quantity - 1

    # 车辆字节走与手动「今日车辆配置」完全相同的生成器，保证持久化侧
    # normalize_operator_inputs 重算的输入哈希与决策包一致（decision_input_hash_mismatch 修复）
    counts: dict[str, int] = {}
    for d in selected:
        for tid in d.get("vehicle_ids", []):
            counts[tid] = counts.get(tid, 0) + 1
    import pandas as pd

    from src.loadagent.application.daily_vehicle_selection import (
        build_daily_vehicle_instances_from_selection,
    )

    selection_df = pd.DataFrame(
        [
            {
                "selected": True,
                "vehicle_type_id": tid,
                "available_count": n,
                "fixed_cost": by_type[tid].get(
                    "fixed_cost", (by_type[tid].get("quote") or {}).get("avg", 0)
                ),
            }
            for tid, n in sorted(counts.items())
            if tid in by_type
        ]
    )
    instances = build_daily_vehicle_instances_from_selection(
        selection_df, build_vehicle_type_frame(lane)
    )
    if instances.get("status") != "ok":
        return {
            "status": "error",
            "reason": ";".join(instances.get("errors") or ["车辆实例生成失败"]),
        }
    vehicle_bytes = instances["daily_vehicle_df"].to_csv(index=False).encode("utf-8-sig")
    vehicle_count = int(len(instances["daily_vehicle_df"]))

    return {
        "status": "ok",
        "cargo_bytes": buf_cargo.getvalue().encode("utf-8-sig"),
        "vehicle_bytes": vehicle_bytes,
        "dispatch_ids": [d["dispatch_id"] for d in selected],
        "order_ids": sorted(set(order_ids)),
        "order_count": len(set(order_ids)),
        "piece_count": pieces,
        "vehicle_count": vehicle_count,
    }


def unplaced_cargo_ids_to_order_ids(unplaced_cargo_ids: list[str]) -> list[str]:
    """cargo_id（`订单号-件号`）→ 去重订单号集合（3D 未装件回流用）。"""
    out: list[str] = []
    seen: set[str] = set()
    for cid in unplaced_cargo_ids or []:
        oid = str(cid).rsplit("-", 1)[0]
        if oid and oid not in seen:
            seen.add(oid)
            out.append(oid)
    return out


def unplaced_cargo_ids_to_order_quantities(
    unplaced_cargo_ids: list[str] | None,
) -> dict[str, int]:
    """Map physical cargo ids to exact unplaced piece counts."""
    quantities: dict[str, int] = {}
    for cargo_id in unplaced_cargo_ids or []:
        value = str(cargo_id or "")
        oid, separator, suffix = value.rpartition("-")
        if not separator or not oid or not suffix.isdigit():
            continue
        quantities[oid] = quantities.get(oid, 0) + 1
    return quantities


def build_vehicle_type_frame(lane: dict):
    """线路车型池 → 车型类型表（daily vehicle 工作流 TYPE_REQUIRED_COLUMNS 契约）。"""
    import pandas as pd

    return pd.DataFrame(
        [
            {
                "vehicle_type_id": v["vehicle_type_id"],
                "vehicle_type": v.get("vehicle_type", v["vehicle_type_id"]),
                "inner_length_cm": v["inner_length_cm"],
                "inner_width_cm": v["inner_width_cm"],
                "inner_height_cm": v["inner_height_cm"],
                "max_weight_kg": v["max_weight_kg"],
            }
            for v in lane.get("vehicle_types", [])
        ]
    )
