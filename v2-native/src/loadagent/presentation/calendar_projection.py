"""Projection into the existing loading-viewer, never a second packing algorithm."""

from __future__ import annotations

from copy import deepcopy
from src.loadagent.application.realtime.calendar_plan import LANES, timestamp, vehicle_profiles


def calendar_projection(snapshot):
    lane_catalog = snapshot.get("lane_catalog") or LANES
    profiles = vehicle_profiles(snapshot.get("rows", []))
    reference = next(iter(profiles.values()))
    vehicles, orders, summaries = [], [], []
    risks = 0
    dispatch_count = 0
    matching_status = {}
    shadow_advice = deepcopy(snapshot.get("shadow_advice") or {})
    for lane, state in snapshot["sessions"].items():
        if isinstance(state.get("matching_status"), dict):
            matching_status[lane] = deepcopy(state["matching_status"])
        by_order = {str(o["order_id"]): o for o in state["orders"]}
        source_by_unit = {}
        for row in snapshot.get("rows", []):
            if row["kind"] == "ORDER_ARRIVAL" and row["lane"] == lane and row.get("accepted_at"):
                order = row["payload"]
                for cid in order.get("cargo_ids") or [
                    f"{order['order_id']}-{i}" for i in range(1, order["quantity"] + 1)
                ]:
                    source_by_unit[cid] = order
        for order in state["orders"]:
            orders.append(
                {
                    "order_id": f"{lane}/{order['order_id']}",
                    "waybill_no": str(order.get("waybill_no") or ""),
                    "destination": lane,
                    "quantity": int(order["quantity"]),
                    "pending_quantity": int(order["quantity"])
                    if order.get("dispatched_day") is None
                    else 0,
                    "status": "READY" if order.get("dispatched_day") is None else "DISPATCHED",
                    "priority": "紧急" if order.get("urgent") else "普通",
                    "color": ("#2563eb", "#d58b42", "#319c82", "#9b6cc1", "#cf6473", "#689abc")[
                        len(orders) % 6
                    ],
                    **{
                        key: order[key]
                        for key in ("unit_length_m", "unit_width_m", "unit_height_m")
                    },
                }
            )
        for type_id, count in state["vehicles"].items():
            for index in range(int(count)):
                vehicles.append(
                    {
                        **deepcopy(profiles[type_id]),
                        "vehicle_id": f"AVAILABLE/{lane}/{type_id}/{index + 1}",
                        "vehicle_type": type_id,
                        "lane_name": lane,
                        "scene_role": "vehicle",
                        "vehicle_status": "AVAILABLE_TYPE_POOL",
                        "boxes": [],
                    }
                )
        for dispatch in state["dispatches"]:
            dispatch_count += 1
            deep = dispatch.get("deep_check") or {}
            risks += int(deep.get("rule_fail_count", 0)) + int(deep.get("rule_review_count", 0))
            if not dispatch.get("safety_verified"):
                continue
            grouped = {}
            for record in deep.get("result_records") or []:
                grouped.setdefault(str(record["vehicle_id"]), []).append(record)
            for source_id, records in grouped.items():
                type_id = next(
                    (
                        key
                        for key in sorted(profiles, key=len, reverse=True)
                        if source_id.startswith(key)
                    ),
                    None,
                )
                if type_id is None:
                    raise ValueError("后端几何车辆与车型表不匹配，拒绝猜测尺寸")
                vehicle_id = f"{lane}/{dispatch['dispatch_id']}/{source_id}"
                boxes = []
                for record in records:
                    box = deepcopy(record)
                    source_order = source_by_unit.get(record["cargo_id"]) or next(
                        (
                            by_order[oid]
                            for oid in sorted(by_order, key=len, reverse=True)
                            if str(box["cargo_id"]).startswith(oid + "-")
                        ),
                        {},
                    )
                    box.update(
                        {
                            "cargo_id": f"{lane}/{record['cargo_id']}",
                            "vehicle_id": vehicle_id,
                            "order_id": f"{lane}/{source_order.get('order_id', '')}",
                            "cargo_name": source_order.get("cargo_name", box["cargo_id"]),
                            "waybill_no": str(source_order.get("waybill_no") or ""),
                            "weight_kg": source_order.get("unit_weight_kg"),
                            "risk_codes": [],
                            **(
                                {
                                    "cargo_geometry": deepcopy(source_order["cargo_geometry"]),
                                    "shape": source_order["shape"],
                                }
                                if source_order.get("cargo_geometry")
                                else {}
                            ),
                        }
                    )
                    boxes.append(box)
                vehicles.append(
                    {
                        **deepcopy(profiles[type_id]),
                        "vehicle_id": vehicle_id,
                        "vehicle_type": type_id,
                        "lane_name": lane,
                        "scene_role": "vehicle",
                        "vehicle_status": "COMPUTED_PLAN_NOT_PHYSICAL_CONFIRMATION",
                        "boxes": boxes,
                    }
                )
                summaries.append(
                    {
                        "vehicle_id": vehicle_id,
                        "vehicle_type": type_id,
                        "lane_name": lane,
                        "loaded_count": 0,
                        "placed_count": len(boxes),
                        "volume_utilization": dispatch.get("volume_utilization"),
                        "status": "已计算方案（不是实际装车确认）",
                    }
                )
    operations = snapshot.get("operations")
    if operations is not None:
        by_plan = {v["vehicle_id"]: v for v in vehicles if v["boxes"]}
        remapped = []
        for item in operations["vehicles"]:
            source = by_plan.get(item["plan_key"]) if item["plan_key"] else None
            if item["plan_key"] and source is None:
                raise ValueError("作业车辆的安全配载方案缺失，停止展示")
            vehicle = (
                deepcopy(source)
                if source
                else {**deepcopy(profiles[item["vehicle_type_id"]]), "boxes": []}
            )
            vehicle.update(
                vehicle_id=item["vehicle_id"],
                vehicle_type=item["vehicle_type_id"],
                lane_name=item["lane"],
                scene_role="departed_vehicle" if item["state"] == "DISPATCHED" else "vehicle",
                vehicle_status=item["state"],
            )
            for box in vehicle["boxes"]:
                box["vehicle_id"] = item["vehicle_id"]
            remapped.append(vehicle)
        vehicles = remapped
        # Include accepted inputs immediately, even when the separate solver queue is busy.
        received = [
            r for r in snapshot["rows"] if r.get("accepted_at") and r["kind"] == "ORDER_ARRIVAL"
        ]
        orders = [
            {
                "order_id": f"{r['lane']}/{r['payload']['order_id']}",
                "destination": r["lane"],
                "quantity": r["payload"]["quantity"],
                "pending_quantity": r["payload"]["quantity"],
                "status": "READY",
                "priority": "",
                "color": ("#2563eb", "#d58b42", "#319c82", "#9b6cc1", "#cf6473", "#689abc")[i % 6],
                "waybill_no": r["payload"].get("waybill_no", ""),
                **{k: r["payload"][k] for k in ("unit_length_m", "unit_width_m", "unit_height_m")},
                **(
                    {"cargo_geometry": deepcopy(r["payload"]["cargo_geometry"])}
                    if r["payload"].get("cargo_geometry")
                    else {}
                ),
            }
            for i, r in enumerate(received)
        ]
    # Existing viewer requires a vehicle/reference. Empty-bay references contain zero cargo/capacity.
    for name in lane_catalog:
        vehicles.append(
            {
                **deepcopy(reference),
                "vehicle_id": "REF/" + name,
                "vehicle_type": "固定展示参考位",
                "lane_name": name,
                "scene_role": "empty_bay",
                "vehicle_status": "REFERENCE_ONLY",
                "boxes": [],
            }
        )
    time = timestamp(snapshot["server_now"])
    model = {
        "valid": True,
        "trace_id": snapshot["run_id"],
        "vehicles": vehicles,
        "drawn_count": sum(len(v["boxes"]) for v in vehicles),
        "unplaced_cargo_ids": [],
    }
    dashboard = {
        "enabled": True,
        "scene_only": True,
        "mode": "AUTOMATIC_SIMULATION",
        "clock": {
            "day": (time.date() - timestamp(snapshot["created_at"]).date()).days + 1,
            "minute_of_day": time.hour * 60 + time.minute + time.second / 60,
            "running": False,
            "role": "FOLLOWER",
            "speed_multiplier": 1,
        },
        "orders": orders,
        "routes": [
            {"route_id": lid, "name": name, "destinations": [name], "status": "ACTIVE"}
            for name, lid in lane_catalog.items()
        ],
        "risk_count": risks,
        "task_count": dispatch_count,
        "simulated_dispatch_count": dispatch_count,
        "dispatch_summaries": summaries,
        "matching_status": matching_status,
        "shadow_advice": shadow_advice,
        **(
            {"business": deepcopy(snapshot["business_facts"])}
            if snapshot.get("business_facts")
            else {}
        ),
        "status_text": "实时接收 · 真实日期时间 · 车型池/场地位置为示意；箱体坐标来自后端方案，不是现场装车确认",
    }
    # Only received orders enter this snapshot. Solver dispatches are plans, not LOAD/DISPATCH facts.
    live_scene = {
        "contract_version": "loadagent-live-yard-v1",
        "run_id": snapshot["run_id"],
        "observed_at": snapshot["server_now"],
        "orders": [
            {"order_id": o["order_id"], "lane": o["destination"], "quantity": o["quantity"]}
            for o in orders
        ],
        "vehicles": [
            {
                "vehicle_id": v["vehicle_id"],
                "state": "COMPUTED_PLAN" if v["boxes"] else "AVAILABLE_TYPE_POOL",
            }
            for v in vehicles
            if v["scene_role"] != "empty_bay"
        ],
    }
    if operations is not None:
        dashboard["simulated_dispatch_count"] = sum(
            v["state"] == "DISPATCHED" for v in operations["vehicles"]
        )
        dashboard["dispatch_summaries"] = [
            {
                "vehicle_id": v["vehicle_id"],
                "vehicle_type": v["vehicle_type_id"],
                "lane_name": v["lane"],
                "loaded_count": len(v["loaded_cargo_ids"]),
                "status": v["state"],
            }
            for v in operations["vehicles"]
            if v["state"] == "DISPATCHED"
        ]
        live_scene.update(
            contract_version="loadagent-live-yard-v2",
            execution_scope="SIMULATION",
            vehicles=deepcopy(operations["vehicles"]),
            events=deepcopy(operations["events"]),
            matching_status=deepcopy(matching_status),
            shadow_advice=deepcopy(shadow_advice),
        )
    return {
        "model": model,
        "dashboard": dashboard,
        "live_scene": live_scene,
        "operation_revision": operations["revision"] if operations is not None else 0,
    }
