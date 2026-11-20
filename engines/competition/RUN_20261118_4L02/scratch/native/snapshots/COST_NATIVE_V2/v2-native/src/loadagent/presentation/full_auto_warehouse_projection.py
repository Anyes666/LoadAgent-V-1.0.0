"""Project full-auto runtime facts into the existing warehouse viewer contract."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any, Mapping

from src.loadagent.application.dispatch.contracts import load_lane_fixture
from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.application.simulation.yard_runtime import LANE_BAYS


_ORDER_COLORS = (
    "#2563eb",
    "#dc2626",
    "#16a34a",
    "#ca8a04",
    "#0891b2",
    "#9333ea",
    "#ea580c",
)


def build_full_auto_warehouse_projection(
    snapshot: Mapping[str, Any],
    *,
    include_dispatch_history: bool = False,
) -> dict[str, Any]:
    lane = load_lane_fixture()
    profiles = {str(row["vehicle_type_id"]): row for row in lane["vehicle_types"]}
    reference = profiles.get("9.6米") or next(iter(profiles.values()))
    orders = {str(row["order_id"]): row for row in snapshot.get("orders") or ()}
    cargo = {str(row["cargo_id"]): row for row in snapshot.get("current_cargo") or ()}
    yard = snapshot.get("yard") or {}
    yard_vehicles = {str(row["vehicle_id"]): row for row in yard.get("vehicles") or ()}

    def lane_name_for(vehicle_id: str, candidate: Mapping[str, Any] | None = None) -> str:
        yard_row = yard_vehicles.get(vehicle_id) or {}
        lane_name = str(yard_row.get("lane_name") or yard_row.get("lane") or "").strip()
        if lane_name:
            return lane_name
        for placement_row in (candidate or {}).get("placements") or ():
            cargo_row = cargo.get(str(placement_row.get("cargo_id") or "")) or {}
            order = orders.get(str(cargo_row.get("order_id") or "")) or {}
            lane_name = str(order.get("lane") or order.get("destination") or "").strip()
            if lane_name:
                return lane_name
        return ""

    vehicles: dict[str, dict[str, Any]] = {}

    for row in snapshot.get("loading_tasks") or ():
        task = row.get("task") or {}
        candidate = task.get("candidate") or {}
        instance_ids = [str(value) for value in candidate.get("vehicle_instance_ids") or ()]
        type_ids = [str(value) for value in candidate.get("vehicle_type_ids") or ()]
        type_by_vehicle = dict(zip(instance_ids, type_ids, strict=True))
        loaded_ids = {str(value) for value in task.get("loaded_cargo_ids") or ()}
        for vehicle_id in instance_ids:
            profile = profiles[type_by_vehicle[vehicle_id]]
            boxes = []
            for placement_row in candidate.get("placements") or ():
                cargo_id = str(placement_row.get("cargo_id") or "")
                placement = placement_row.get("placement") or {}
                if (
                    str(placement_row.get("vehicle_id") or "") != vehicle_id
                    or cargo_id not in loaded_ids
                    or placement.get("resolution") != "EXACT"
                ):
                    continue
                cargo_row = cargo.get(cargo_id) or {}
                order_id = str(cargo_row.get("order_id") or "")
                order = orders.get(order_id) or {}
                boxes.append(
                    {
                        "vehicle_id": vehicle_id,
                        "cargo_id": cargo_id,
                        "order_id": order_id,
                        "waybill_no": str(order.get("waybill_no") or ""),
                        "waybill_label": cargo_id.rsplit("-", 1)[-1],
                        "cargo_name": str(cargo_row.get("cargo_name") or cargo_id),
                        "category": str(order.get("category") or ""),
                        "weight_kg": cargo_row.get("unit_weight_kg"),
                        "unload_seq": None,
                        "load_seq": int(placement_row.get("load_seq") or len(boxes) + 1),
                        "orientation": placement.get("orientation", 0),
                        "x": float(placement["x_cm"]),
                        "y": float(placement["y_cm"]),
                        "z": float(placement["z_cm"]),
                        "dim_x": float(placement_row["dim_x_cm"]),
                        "dim_y": float(placement_row["dim_y_cm"]),
                        "dim_z": float(placement_row["dim_z_cm"]),
                        "risk_codes": [],
                    }
                )
            vehicles[vehicle_id] = {
                "vehicle_id": vehicle_id,
                "vehicle_type": type_by_vehicle[vehicle_id],
                "lane_name": lane_name_for(vehicle_id, candidate),
                "scene_role": (
                    "departed_vehicle" if task.get("status") == "SIMULATED_DISPATCH" else "vehicle"
                ),
                "vehicle_status": str(task.get("status") or ""),
                "inner_length_cm": float(profile["inner_length_cm"]),
                "inner_width_cm": float(profile["inner_width_cm"]),
                "inner_height_cm": float(profile["inner_height_cm"]),
                "max_weight_kg": float(profile["max_weight_kg"]),
                "boxes": sorted(boxes, key=lambda box: (box["load_seq"], box["cargo_id"])),
            }

    # Keep one recently departed vehicle per lane for the departure animation.
    # Older departures remain available in dispatch_summaries and the audit facts,
    # but no longer accumulate as permanent 3D objects in the live warehouse.
    latest_dispatch_indexes_by_lane: dict[str, int] = {}
    dispatch_rows = list(snapshot.get("dispatches") or ())
    for index, dispatch in enumerate(dispatch_rows):
        vehicle_id = str(dispatch.get("vehicle_instance_id") or "").strip()
        lane_name = lane_name_for(vehicle_id, dispatch)
        if lane_name:
            latest_dispatch_indexes_by_lane[lane_name] = index
    live_departure_indexes = set(latest_dispatch_indexes_by_lane.values())

    # Completed tasks are intentionally compacted from the coordinator. Full-auto
    # dispatch facts retain the verified placement rows so the latest departed
    # vehicle can still be rendered without reconstructing coordinates in the browser.
    for index, dispatch in enumerate(dispatch_rows):
        if not include_dispatch_history and index not in live_departure_indexes:
            continue
        vehicle_id = str(dispatch.get("vehicle_instance_id") or "").strip()
        if not vehicle_id or vehicle_id in vehicles:
            continue
        vehicle_type = str(dispatch.get("vehicle_type") or "").strip()
        profile = profiles.get(vehicle_type)
        if profile is None:
            continue
        loaded_ids = {str(value) for value in dispatch.get("loaded_cargo_ids") or ()}
        boxes = []
        for placement_row in dispatch.get("placements") or ():
            cargo_id = str(placement_row.get("cargo_id") or "")
            placement = placement_row.get("placement") or {}
            if cargo_id not in loaded_ids or placement.get("resolution") != "EXACT":
                continue
            cargo_row = cargo.get(cargo_id) or {}
            order_id = str(cargo_row.get("order_id") or "")
            order = orders.get(order_id) or {}
            boxes.append(
                {
                    "vehicle_id": vehicle_id,
                    "cargo_id": cargo_id,
                    "order_id": order_id,
                    "waybill_no": str(order.get("waybill_no") or ""),
                    "waybill_label": cargo_id.rsplit("-", 1)[-1],
                    "cargo_name": str(cargo_row.get("cargo_name") or cargo_id),
                    "category": str(order.get("category") or ""),
                    "weight_kg": cargo_row.get("unit_weight_kg"),
                    "unload_seq": None,
                    "load_seq": int(placement_row.get("load_seq") or len(boxes) + 1),
                    "orientation": placement.get("orientation", 0),
                    "x": float(placement["x_cm"]),
                    "y": float(placement["y_cm"]),
                    "z": float(placement["z_cm"]),
                    "dim_x": float(placement_row["dim_x_cm"]),
                    "dim_y": float(placement_row["dim_y_cm"]),
                    "dim_z": float(placement_row["dim_z_cm"]),
                    "risk_codes": [],
                }
            )
        vehicles[vehicle_id] = {
            "vehicle_id": vehicle_id,
            "vehicle_type": vehicle_type,
            "lane_name": lane_name_for(vehicle_id, dispatch),
            "scene_role": "departed_vehicle",
            "vehicle_status": "SIMULATED_DISPATCH",
            "inner_length_cm": float(profile["inner_length_cm"]),
            "inner_width_cm": float(profile["inner_width_cm"]),
            "inner_height_cm": float(profile["inner_height_cm"]),
            "max_weight_kg": float(profile["max_weight_kg"]),
            "boxes": sorted(boxes, key=lambda box: (box["load_seq"], box["cargo_id"])),
        }

    for vehicle_id, vehicle in sorted(yard_vehicles.items()):
        if vehicle.get("status") == "DISPATCHED" or vehicle_id in vehicles:
            continue
        profile = profiles[str(vehicle["vehicle_type"])]
        vehicles[vehicle_id] = {
            "vehicle_id": vehicle_id,
            "vehicle_type": str(vehicle["vehicle_type"]),
            "lane_name": str(vehicle.get("lane_name") or vehicle.get("lane") or ""),
            "scene_role": "vehicle",
            "vehicle_status": str(vehicle.get("status") or ""),
            "inner_length_cm": float(profile["inner_length_cm"]),
            "inner_width_cm": float(profile["inner_width_cm"]),
            "inner_height_cm": float(profile["inner_height_cm"]),
            "max_weight_kg": float(profile["max_weight_kg"]),
            "boxes": [],
        }

    for bay_id, _lane_id, lane_name in LANE_BAYS:
        vehicles[f"EMPTY-{bay_id}"] = {
            "vehicle_id": f"EMPTY-{bay_id}",
            "vehicle_type": f"{lane_name}固定车位",
            "lane_name": lane_name,
            "scene_role": "empty_bay",
            "vehicle_status": "EMPTY",
            "inner_length_cm": float(reference["inner_length_cm"]),
            "inner_width_cm": float(reference["inner_width_cm"]),
            "inner_height_cm": float(reference["inner_height_cm"]),
            "max_weight_kg": None,
            "boxes": [],
        }

    current_time = snapshot.get("display_virtual_time") or snapshot.get("current_virtual_time")
    parsed_time = datetime.fromisoformat(current_time) if current_time else None
    simulation_start = snapshot.get("simulation_start_time")
    parsed_start = datetime.fromisoformat(simulation_start) if simulation_start else None
    simulation_day = (
        max(1, (parsed_time.date() - parsed_start.date()).days + 1)
        if parsed_time is not None and parsed_start is not None
        else 1
    )

    def day_for(value: str) -> int:
        if parsed_start is None:
            return 1
        parsed = datetime.fromisoformat(value)
        return max(1, (parsed.date() - parsed_start.date()).days + 1)

    cargo_statuses = Counter(str(row.get("status") or "") for row in cargo.values())
    # Both vehicles occupying a bay and vehicles waiting in a lane queue are
    # physically on site.  ``QUEUED`` is the yard runtime's authoritative
    # waiting state; ``WAITING`` is retained as a compatibility alias for
    # older snapshots.
    current_vehicle_count = sum(
        row.get("status") in {"AT_BAY", "QUEUED", "WAITING"} for row in yard_vehicles.values()
    )
    waiting_vehicle_count = sum(
        row.get("status") in {"QUEUED", "WAITING"} for row in yard_vehicles.values()
    )
    arrived_vehicle_count = len(yard_vehicles)
    dispatched_vehicle_count = sum(
        row.get("status") == "DISPATCHED" for row in yard_vehicles.values()
    )
    dashboard_orders = []
    cargo_by_order: dict[str, list] = {}
    for row in cargo.values():
        cargo_by_order.setdefault(row.get("order_id"), []).append(row)
    for index, (order_id, order) in enumerate(sorted(orders.items())):
        order_cargo = cargo_by_order.get(order_id, [])
        pending = sum(row.get("status") != "DISPATCHED" for row in order_cargo)
        dashboard_orders.append(
            {
                "order_id": order_id,
                "waybill_no": str(order.get("waybill_no") or ""),
                "destination": str(order.get("lane") or order.get("destination") or ""),
                "quantity": len(order_cargo),
                "pending_quantity": pending,
                "status": str(order.get("status") or ""),
                "priority": "加急" if order.get("urgent") else "普通",
                "color": _ORDER_COLORS[index % len(_ORDER_COLORS)],
                "unit_length_m": float(order.get("unit_length_m") or 1.0),
                "unit_width_m": float(order.get("unit_width_m") or 1.0),
                "unit_height_m": float(order.get("unit_height_m") or 1.0),
                "shape": "长方体",
            }
        )

    dispatch_summaries = []
    for dispatch in snapshot.get("dispatches") or ():
        vehicle_id = str(dispatch.get("vehicle_instance_id") or "")
        vehicle_type = str(dispatch.get("vehicle_type") or "")
        profile = profiles.get(vehicle_type) or {}
        loaded_ids = {str(value) for value in dispatch.get("loaded_cargo_ids") or ()}
        placed = [
            row
            for row in dispatch.get("placements") or ()
            if str(row.get("cargo_id") or "") in loaded_ids
        ]
        volume = sum(
            float(row.get("dim_x_cm") or 0)
            * float(row.get("dim_y_cm") or 0)
            * float(row.get("dim_z_cm") or 0)
            for row in placed
        )
        capacity = (
            float(profile.get("inner_length_cm") or 0)
            * float(profile.get("inner_width_cm") or 0)
            * float(profile.get("inner_height_cm") or 0)
        )
        dispatch_summaries.append(
            {
                "vehicle_id": vehicle_id,
                "vehicle_type": vehicle_type,
                "lane_name": lane_name_for(vehicle_id, dispatch),
                "loaded_count": len(loaded_ids),
                "placed_count": len(placed),
                "volume_utilization": round(volume / capacity, 6) if capacity else None,
                "loaded_weight_kg": sum(
                    float((cargo.get(cid) or {}).get("unit_weight_kg") or 0) for cid in loaded_ids
                ),
                "status": "SIMULATED_DISPATCH",
            }
        )
    model_vehicles = list(vehicles.values())
    model = {
        "valid": True,
        "trace_id": f"FULL-AUTO-{snapshot.get('state_sha256', '')[:16]}",
        "fact_package_sha256": str(snapshot.get("state_sha256") or ""),
        "drawn_count": sum(len(row["boxes"]) for row in model_vehicles),
        "unplaced_cargo_ids": sorted(
            cargo_id for cargo_id, row in cargo.items() if row.get("status") == "READY"
        ),
        "vehicles": model_vehicles,
    }
    dashboard = {
        "enabled": True,
        "scene_only": True,
        "clock": {
            "day": simulation_day,
            "minute_of_day": (parsed_time.hour * 60 + parsed_time.minute if parsed_time else 0),
            "running": bool(
                snapshot.get(
                    "simulation_running",
                    snapshot.get("status") == "RUNNING",
                )
            ),
            "role": "OWNER",
            "speed_multiplier": int(snapshot.get("simulation_speed") or 1),
            "backend_lag_minutes": float(snapshot.get("backend_lag_minutes") or 0.0),
        },
        "mode": "AUTOMATIC_SIMULATION",
        "routes": [
            {
                "route_id": lane_id,
                "name": f"{lane_name}专线",
                "destinations": [lane_name],
                "status": "ACTIVE",
            }
            for _bay_id, lane_id, lane_name in LANE_BAYS
        ],
        "orders": dashboard_orders,
        "risk_count": len(snapshot.get("issues") or ()),
        "task_count": len(snapshot.get("loading_tasks") or ()),
        "simulated_dispatch_count": len(snapshot.get("dispatches") or ()),
        "dispatch_summaries": dispatch_summaries,
        "timeline": [
            {
                "index": index,
                "day": day_for(row["decision_at"]),
                "minute_of_day": datetime.fromisoformat(row["decision_at"]).hour * 60
                + datetime.fromisoformat(row["decision_at"]).minute,
                "event": str(row.get("recommended_action") or ""),
                "note": str(row.get("reason_code") or ",".join(row.get("reason_codes") or ())),
            }
            for index, row in enumerate(snapshot.get("decisions") or ())
        ],
        "status_text": (
            f"累计到场 {arrived_vehicle_count} 辆 | 在场 {current_vehicle_count} 辆 | "
            f"排队 {waiting_vehicle_count} 辆 | 已发车 {dispatched_vehicle_count} 辆 | "
            f"待装货 {cargo_statuses.get('READY', 0)} 件"
            + (
                f" | 后台滞后 {float(snapshot.get('backend_lag_minutes') or 0.0):.1f} 分钟"
                if float(snapshot.get("backend_lag_minutes") or 0.0) > 0
                else ""
            )
        ),
        "entity_counts": {
            "physical_cargo_count": len(cargo),
            "warehouse_cargo_count": cargo_statuses.get("READY", 0),
            "loaded_cargo_count": cargo_statuses.get("DISPATCHED", 0),
            "arrived_vehicle_count": arrived_vehicle_count,
            "current_vehicle_count": current_vehicle_count,
            "waiting_vehicle_count": waiting_vehicle_count,
            "dispatched_vehicle_count": dispatched_vehicle_count,
            "bay_count": len(LANE_BAYS),
        },
    }
    projection = {"model": model, "dashboard": dashboard}
    return {**projection, "projection_sha256": canonical_sha256(projection)}


__all__ = ["build_full_auto_warehouse_projection"]
