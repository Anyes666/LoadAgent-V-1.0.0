"""Adapt a verified warehouse fact package into a causal decision snapshot."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any, Mapping, Sequence

from src.loadagent.application.dispatch.decision_snapshot_service import (
    capture_verified_state,
)
from src.loadagent.domain.decision_snapshot import (
    DecisionSnapshotError,
    DecisionSnapshotRecord,
)
from src.loadagent.domain.operational_contracts import canonical_sha256


FACT_PACKAGE_VERSION = "warehouse-simulation-fact-package-v1"


def _aware_time(value: Any, field: str, *, order_id: str | None = None) -> datetime:
    suffix = f":{order_id}" if order_id else ""
    if value is None or str(value).strip() == "":
        raise DecisionSnapshotError(f"{field}_required{suffix}")
    if isinstance(value, datetime):
        result = value
    else:
        try:
            result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise DecisionSnapshotError(f"{field}_invalid{suffix}") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise DecisionSnapshotError(f"{field}_timezone_required{suffix}")
    return result


def verify_simulation_fact_package(value: Mapping[str, Any]) -> dict[str, Any]:
    """Verify the fact-package hash and simulation-only execution boundary."""
    if not isinstance(value, Mapping):
        raise DecisionSnapshotError("simulation_fact_package_mapping_required")
    body = deepcopy(dict(value))
    recorded_hash = str(body.pop("fact_package_sha256", "")).strip().upper()
    if body.get("contract_version") != FACT_PACKAGE_VERSION:
        raise DecisionSnapshotError("simulation_fact_package_version_invalid")
    if recorded_hash != canonical_sha256(body):
        raise DecisionSnapshotError("simulation_fact_package_sha256_mismatch")
    if body.get("execution_scope") != "SIMULATION":
        raise DecisionSnapshotError("simulation_execution_scope_required")
    if body.get("external_writeback_count") != 0:
        raise DecisionSnapshotError("simulation_external_writeback_must_be_zero")
    if not isinstance(body.get("session"), Mapping):
        raise DecisionSnapshotError("simulation_session_facts_required")
    if not isinstance(body.get("simulation"), Mapping):
        raise DecisionSnapshotError("simulation_state_facts_required")
    if not isinstance(body.get("timeline"), list):
        raise DecisionSnapshotError("simulation_timeline_required")
    return {**body, "fact_package_sha256": recorded_hash}


def _active_orders(
    fact_package: Mapping[str, Any],
    *,
    decision_at: datetime,
) -> tuple[dict[str, Any], ...]:
    raw_orders = fact_package["session"].get("orders") or []
    if not isinstance(raw_orders, list) or any(not isinstance(row, Mapping) for row in raw_orders):
        raise DecisionSnapshotError("simulation_orders_invalid")
    reservations = fact_package["simulation"].get("reservations") or {}
    reserved_quantities = reservations.get("order_quantities") or {}
    reserved_cargo_ids = reservations.get("cargo_ids") or ()
    if not isinstance(reserved_quantities, Mapping) or isinstance(reserved_cargo_ids, (str, bytes)):
        raise DecisionSnapshotError("simulation_cargo_reservations_invalid")
    reserved_cargo_ids = {str(cargo_id) for cargo_id in reserved_cargo_ids}
    matched_reserved_cargo_ids: set[str] = set()
    seen_cargo_ids: set[str] = set()
    seen: set[str] = set()
    active = []
    for raw in raw_orders:
        order = deepcopy(dict(raw))
        order_id = str(order.get("order_id") or "").strip()
        if not order_id:
            raise DecisionSnapshotError("simulation_order_id_required")
        if order_id in seen:
            raise DecisionSnapshotError("simulation_order_id_duplicate")
        seen.add(order_id)
        if order.get("dispatched_day") is not None:
            continue
        created_at = _aware_time(
            order.get("order_created_at"),
            "order_created_at",
            order_id=order_id,
        )
        ready_at = _aware_time(
            order.get("cargo_ready_at"),
            "cargo_ready_at",
            order_id=order_id,
        )
        if created_at > decision_at:
            raise DecisionSnapshotError(f"order_created_after_decision:{order_id}")
        if ready_at < created_at:
            raise DecisionSnapshotError(f"cargo_ready_before_order_created:{order_id}")
        if ready_at > decision_at:
            raise DecisionSnapshotError(f"cargo_not_ready_at_decision:{order_id}")
        quantity = order.get("quantity")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise DecisionSnapshotError(
                f"simulation_order_quantity_positive_integer_required:{order_id}"
            )
        reserved_quantity = reserved_quantities.get(order_id, 0)
        if (
            isinstance(reserved_quantity, bool)
            or not isinstance(reserved_quantity, int)
            or reserved_quantity < 0
            or reserved_quantity > quantity
        ):
            raise DecisionSnapshotError("simulation_order_reservation_count_invalid")
        raw_cargo_ids = order.get("cargo_ids")
        if raw_cargo_ids is None:
            all_cargo_ids = [f"{order_id}-{index}" for index in range(1, quantity + 1)]
        else:
            if isinstance(raw_cargo_ids, (str, bytes)) or not isinstance(
                raw_cargo_ids, (list, tuple)
            ):
                raise DecisionSnapshotError("simulation_order_cargo_ids_invalid")
            all_cargo_ids = list(raw_cargo_ids)
            if (
                len(all_cargo_ids) != quantity
                or any(
                    not isinstance(cargo_id, str) or not cargo_id.strip()
                    for cargo_id in all_cargo_ids
                )
                or len(all_cargo_ids) != len(set(all_cargo_ids))
                or seen_cargo_ids.intersection(all_cargo_ids)
            ):
                raise DecisionSnapshotError("simulation_order_cargo_ids_invalid")
        seen_cargo_ids.update(all_cargo_ids)
        explicit_ids = [cargo_id for cargo_id in all_cargo_ids if cargo_id in reserved_cargo_ids]
        matched_reserved_cargo_ids.update(explicit_ids)
        if len(explicit_ids) > reserved_quantity:
            raise DecisionSnapshotError("simulation_order_reservation_count_invalid")
        if explicit_ids:
            remaining_ids = [
                cargo_id for cargo_id in all_cargo_ids if cargo_id not in explicit_ids
            ][reserved_quantity - len(explicit_ids) :]
        else:
            remaining_ids = all_cargo_ids[: quantity - reserved_quantity]
        if not remaining_ids:
            continue
        order["quantity"] = len(remaining_ids)
        order["cargo_ids"] = remaining_ids
        active.append(order)
    if matched_reserved_cargo_ids != reserved_cargo_ids:
        raise DecisionSnapshotError("simulation_reserved_cargo_id_unknown")
    return tuple(sorted(active, key=lambda row: str(row["order_id"])))


def _available_vehicles(
    fact_package: Mapping[str, Any],
    *,
    decision_at: datetime,
    lane_id: str | None,
) -> tuple[dict[str, Any], ...]:
    counts = fact_package["session"].get("vehicles") or {}
    if not isinstance(counts, Mapping):
        raise DecisionSnapshotError("simulation_vehicle_counts_invalid")
    reserved = (fact_package["simulation"].get("reservations") or {}).get("vehicle_counts") or {}
    if not isinstance(reserved, Mapping):
        raise DecisionSnapshotError("simulation_vehicle_reservations_invalid")
    rows = []
    for raw_type_id, raw_count in sorted(counts.items(), key=lambda item: str(item[0])):
        vehicle_type_id = str(raw_type_id).strip()
        if not vehicle_type_id:
            raise DecisionSnapshotError("simulation_vehicle_type_id_required")
        if isinstance(raw_count, bool) or not isinstance(raw_count, int) or raw_count < 0:
            raise DecisionSnapshotError("simulation_vehicle_count_invalid")
        reserved_count = reserved.get(vehicle_type_id, 0)
        if (
            isinstance(reserved_count, bool)
            or not isinstance(reserved_count, int)
            or reserved_count < 0
            or reserved_count > raw_count
        ):
            raise DecisionSnapshotError("simulation_vehicle_reservation_count_invalid")
        for index in range(1, raw_count - reserved_count + 1):
            rows.append(
                {
                    "vehicle_instance_id": (f"{vehicle_type_id}-AVAILABLE-{index:03d}"),
                    "vehicle_type_id": vehicle_type_id,
                    "lane_id": lane_id,
                    "dispatch_eligible": True,
                    "approved_for_rolling_dispatch": True,
                    "available_at": decision_at.isoformat(),
                    "state_change_count": 0,
                }
            )
    return tuple(rows)


def _vehicle_load_states(fact_package: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    values = []
    for task in fact_package["simulation"].get("tasks") or []:
        if not isinstance(task, Mapping):
            raise DecisionSnapshotError("simulation_task_invalid")
        load_states = task.get("load_states") or {}
        if not isinstance(load_states, Mapping):
            raise DecisionSnapshotError("simulation_load_states_invalid")
        values.extend(deepcopy(dict(row)) for row in load_states.values())
    return tuple(sorted(values, key=lambda row: str(row.get("vehicle_id") or "")))


def capture_simulation_decision_snapshot(
    *,
    fact_package: Mapping[str, Any],
    candidate_selection: Mapping[str, Any],
    snapshot_id: str,
    batch_id: str,
    trigger_event_id: str,
    trigger_event_type: str,
    trigger_sequence: int,
    available_vehicles: Sequence[Mapping[str, Any]] | None = None,
) -> DecisionSnapshotRecord:
    """Capture only facts present in the signed simulation package."""
    verified = verify_simulation_fact_package(fact_package)
    decision_at = _aware_time(verified.get("simulated_at"), "simulated_at")
    active_orders = _active_orders(verified, decision_at=decision_at)
    lanes = {
        str(order.get("lane_id") or "").strip()
        for order in active_orders
        if str(order.get("lane_id") or "").strip()
    }
    if len(lanes) > 1:
        raise DecisionSnapshotError("simulation_snapshot_single_lane_required")
    lane_id = next(iter(lanes), None)
    if available_vehicles is None:
        resolved_vehicles = _available_vehicles(
            verified,
            decision_at=decision_at,
            lane_id=lane_id,
        )
    else:
        if isinstance(available_vehicles, (str, bytes)):
            raise DecisionSnapshotError("simulation_available_vehicles_invalid")
        resolved = []
        seen_instances = set()
        for raw in available_vehicles:
            if not isinstance(raw, Mapping):
                raise DecisionSnapshotError("simulation_available_vehicle_invalid")
            row = deepcopy(dict(raw))
            instance_id = str(row.get("vehicle_instance_id") or "").strip()
            vehicle_lane_id = str(row.get("lane_id") or "").strip()
            if not instance_id or instance_id in seen_instances:
                raise DecisionSnapshotError("simulation_vehicle_instance_id_invalid")
            if lane_id is not None and vehicle_lane_id != lane_id:
                raise DecisionSnapshotError("simulation_vehicle_lane_mismatch")
            seen_instances.add(instance_id)
            resolved.append(row)
        resolved_vehicles = tuple(resolved)
    return capture_verified_state(
        snapshot_id=snapshot_id,
        batch_id=batch_id,
        lane_id=lane_id,
        decision_at=decision_at,
        trigger_event_id=trigger_event_id,
        trigger_event_type=trigger_event_type,
        trigger_sequence=trigger_sequence,
        source_state_sha256=verified["fact_package_sha256"],
        source_event_ids=(trigger_event_id,),
        active_orders=active_orders,
        available_vehicles=resolved_vehicles,
        vehicle_load_states=_vehicle_load_states(verified),
        candidate_selection=candidate_selection,
        data_quality_status="READY_FOR_SIMULATION_SHADOW",
        evidence_label=str(verified.get("evidence_label") or ""),
    )


__all__ = [
    "FACT_PACKAGE_VERSION",
    "capture_simulation_decision_snapshot",
    "verify_simulation_fact_package",
]
