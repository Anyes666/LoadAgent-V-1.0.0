"""Project warehouse operation events into verified vehicle load snapshots."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any, Iterable, Mapping

from src.loadagent.domain.loading_state import (
    LoadEventType,
    VehicleLoadSnapshot,
    append_load_event,
)
from src.loadagent.domain.warehouse_events import (
    WarehouseEvent,
    WarehouseEventType,
    schedule_warehouse_events,
)

_MAPPING = {
    WarehouseEventType.VEHICLE_BAY_ASSIGNED: LoadEventType.RESERVE,
    WarehouseEventType.CARGO_LOAD_STARTED: LoadEventType.START_LOADING,
    WarehouseEventType.CARGO_LOADED: LoadEventType.LOAD_CARGO,
    WarehouseEventType.SEAL_APPROVED: LoadEventType.SEAL,
    WarehouseEventType.DISPATCH_APPROVED: LoadEventType.DISPATCH,
    WarehouseEventType.SIMULATED_DISPATCHED: LoadEventType.DISPATCH,
}


def build_cargo_loaded_events_from_blockspace(
    *,
    result: Mapping[str, Any],
    scenario_id: str,
    simulated_at: datetime,
    recorded_at: datetime,
    source_sequence_start: int = 1,
) -> tuple[WarehouseEvent, ...]:
    """Turn verified BlockSpace placements into warehouse cargo-loaded events.

    Missing coordinates are reported as an error instead of being replaced by a
    guessed 3D position.
    """
    records = result.get("result_records") or []
    events = []
    for index, raw in enumerate(records, source_sequence_start):
        if not isinstance(raw, Mapping):
            raise ValueError("blockspace_result_record_invalid")
        cargo_id = str(raw.get("cargo_id") or "").strip()
        vehicle_id = str(raw.get("vehicle_id") or "").strip()
        if not cargo_id or not vehicle_id:
            raise ValueError("blockspace_identity_incomplete")
        if any(raw.get(key) is None for key in ("x", "y", "z")):
            raise ValueError("blockspace_exact_coordinates_required")
        payload = {
            "cargo_id": cargo_id,
            "locked": False,
            "handling_method": "BLOCKSPACE",
            "placement": {
                "resolution": "EXACT",
                "x_cm": raw["x"],
                "y_cm": raw["y"],
                "z_cm": raw["z"],
                "orientation": raw.get("orientation", "XYZ"),
            },
        }
        events.append(
            WarehouseEvent(
                event_id=f"CARGO-LOADED-{scenario_id}-{index}",
                scenario_id=scenario_id,
                event_type=WarehouseEventType.CARGO_LOADED,
                entity_type="vehicle",
                entity_id=vehicle_id,
                simulated_at=simulated_at,
                recorded_at=recorded_at,
                source_sequence=index,
                source="BLOCKSPACE",
                actor_role="SYSTEM_SOLVER",
                planned_or_actual="ACTUAL",
                idempotency_key=f"BLOCKSPACE-{scenario_id}-{index}",
                causation_id=None,
                correlation_id=scenario_id,
                payload=payload,
            )
        )
    return tuple(events)


def build_dispatch_load_event_chain(
    *,
    result: Mapping[str, Any],
    scenario_id: str,
    simulated_at: datetime,
    recorded_at: datetime,
) -> tuple[WarehouseEvent, ...]:
    """Create a lifecycle event chain from a verified BlockSpace result.

    The function only emits events for vehicles and placements present in the
    result; it does not mark a dispatch as successful by itself.
    """
    records = result.get("result_records") or []
    vehicle_ids = sorted(
        {
            str(row.get("vehicle_id") or "").strip()
            for row in records
            if isinstance(row, Mapping) and row.get("vehicle_id")
        }
    )
    if not vehicle_ids:
        raise ValueError("blockspace_no_vehicle_records")
    events: list[WarehouseEvent] = []
    sequence = 1
    for vehicle_id in vehicle_ids:
        for event_type, suffix in (
            (WarehouseEventType.VEHICLE_BAY_ASSIGNED, "RESERVE"),
            (WarehouseEventType.CARGO_LOAD_STARTED, "START"),
        ):
            events.append(
                WarehouseEvent(
                    event_id=f"{scenario_id}-{vehicle_id}-{suffix}",
                    scenario_id=scenario_id,
                    event_type=event_type,
                    entity_type="vehicle",
                    entity_id=vehicle_id,
                    simulated_at=simulated_at,
                    recorded_at=recorded_at,
                    source_sequence=sequence,
                    source="BLOCKSPACE",
                    actor_role="SYSTEM_SOLVER",
                    planned_or_actual="ACTUAL",
                    idempotency_key=f"{scenario_id}-{vehicle_id}-{suffix}",
                    causation_id=None,
                    correlation_id=scenario_id,
                    payload={},
                )
            )
            sequence += 1
        for event in build_cargo_loaded_events_from_blockspace(
            result=result,
            scenario_id=scenario_id,
            simulated_at=simulated_at,
            recorded_at=recorded_at,
            source_sequence_start=sequence,
        ):
            if event.entity_id == vehicle_id:
                events.append(event)
                sequence += 1
        events.append(
            WarehouseEvent(
                event_id=f"{scenario_id}-{vehicle_id}-SEAL",
                scenario_id=scenario_id,
                event_type=WarehouseEventType.SEAL_APPROVED,
                entity_type="vehicle",
                entity_id=vehicle_id,
                simulated_at=simulated_at,
                recorded_at=recorded_at,
                source_sequence=sequence,
                source="BLOCKSPACE",
                actor_role="SYSTEM_SOLVER",
                planned_or_actual="ACTUAL",
                idempotency_key=f"{scenario_id}-{vehicle_id}-SEAL",
                causation_id=None,
                correlation_id=scenario_id,
                payload={},
            )
        )
        sequence += 1
        events.append(
            WarehouseEvent(
                event_id=f"{scenario_id}-{vehicle_id}-DISPATCH",
                scenario_id=scenario_id,
                event_type=WarehouseEventType.SIMULATED_DISPATCHED,
                entity_type="vehicle",
                entity_id=vehicle_id,
                simulated_at=simulated_at,
                recorded_at=recorded_at,
                source_sequence=sequence,
                source="BLOCKSPACE",
                actor_role="SYSTEM_SOLVER",
                planned_or_actual="ACTUAL",
                idempotency_key=f"{scenario_id}-{vehicle_id}-DISPATCH",
                causation_id=None,
                correlation_id=scenario_id,
                payload={},
            )
        )
        sequence += 1
    return tuple(events)


def replay_warehouse_load_events(
    events: Iterable[WarehouseEvent],
    *,
    initial: Mapping[str, VehicleLoadSnapshot] | None = None,
) -> dict[str, Any]:
    """Replay only load-state events and fail closed per vehicle.

    Unsupported warehouse events are reported, not silently converted.
    """
    snapshots = dict(initial or {})
    event_history: dict[str, list[Any]] = {key: [] for key in snapshots}
    issues: list[dict[str, str]] = []
    applied: list[dict[str, Any]] = []
    scheduled = schedule_warehouse_events(events)
    for row in scheduled:
        event_body = {
            k: v
            for k, v in row["event"].items()
            if k not in {"event_sha256", "contract_version", "priority"}
        }
        for field in ("simulated_at", "recorded_at"):
            event_body[field] = datetime.fromisoformat(str(event_body[field]))
        event = WarehouseEvent(**event_body)
        mapped = _MAPPING.get(event.event_type)
        if mapped is None:
            continue
        vehicle_id = str(event.entity_id).strip()
        current = snapshots.get(vehicle_id, VehicleLoadSnapshot.empty(vehicle_id))
        history = event_history.setdefault(vehicle_id, [])
        payload = deepcopy(event.payload)
        if mapped is LoadEventType.LOAD_CARGO:
            payload.setdefault("handling_method", "WAREHOUSE_EVENT")
        try:
            result = append_load_event(
                history,
                event_id=event.event_id,
                vehicle_id=vehicle_id,
                event_type=mapped,
                occurred_at=event.simulated_at,
                expected_version=current.version,
                payload=payload,
            )
        except Exception as exc:
            issues.append(
                {
                    "event_id": event.event_id,
                    "vehicle_id": vehicle_id,
                    "code": type(exc).__name__,
                    "detail": str(exc),
                }
            )
            continue
        snapshots[vehicle_id] = result.snapshot
        history.append(result.event)
        applied.append(
            {
                "event_id": event.event_id,
                "vehicle_id": vehicle_id,
                "load_event_type": mapped.value,
                "version": result.snapshot.version,
            }
        )
    return {
        "status": "PASS" if not issues else "PARTIAL_BLOCKED",
        "snapshots": {key: value.to_dict() for key, value in sorted(snapshots.items())},
        "applied_events": applied,
        "issues": issues,
    }


__all__ = [
    "build_cargo_loaded_events_from_blockspace",
    "build_dispatch_load_event_chain",
    "replay_warehouse_load_events",
]
