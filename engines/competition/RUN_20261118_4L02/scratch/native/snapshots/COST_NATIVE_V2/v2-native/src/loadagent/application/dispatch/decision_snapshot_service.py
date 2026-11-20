"""Build causal decision snapshots from verified replay state."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from src.loadagent.application.dispatch.event_replay import (
    ReplayEventType,
    ReplaySnapshot,
)
from src.loadagent.domain.decision_snapshot import (
    DecisionSnapshotError,
    DecisionSnapshotRecord,
    audit_future_information,
)
from src.loadagent.domain.evaluation_contract import ConclusionLabel
from src.loadagent.domain.loading_state import VehicleLoadSnapshot
from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.domain.safe_candidates import verify_candidate_selection


def _verified_candidate_selection(value: Mapping[str, Any]) -> dict[str, Any]:
    try:
        return verify_candidate_selection(value)
    except ValueError as exc:
        raise DecisionSnapshotError(str(exc)) from exc


def _economics_status(selection: Mapping[str, Any]) -> str:
    views = selection.get("objective_views") or []
    profit = next(
        (
            row
            for row in views
            if isinstance(row, Mapping) and row.get("objective") == "A_MAX_CONTRIBUTION_PROFIT"
        ),
        None,
    )
    status = str((profit or {}).get("status") or "")
    if status == "DETERMINED":
        return "KNOWN"
    if status == "NOT_DETERMINABLE":
        return "PROFIT_NOT_DETERMINABLE"
    return "NO_SAFE_CANDIDATE"


def _ready_replay_orders(
    orders: Sequence[Mapping[str, Any]],
    *,
    decision_at: datetime,
) -> tuple[dict[str, Any], ...]:
    ready = []
    for raw in orders:
        order = dict(raw)
        order_id = str(order.get("order_id") or "").strip()
        cargo_ready_at = order.get("cargo_ready_at")
        if cargo_ready_at is None:
            if order.get("order_created_at") is not None:
                continue
            raise DecisionSnapshotError(f"cargo_ready_at_required:{order_id}")
        try:
            parsed = (
                cargo_ready_at
                if isinstance(cargo_ready_at, datetime)
                else datetime.fromisoformat(str(cargo_ready_at).replace("Z", "+00:00"))
            )
        except (TypeError, ValueError) as exc:
            raise DecisionSnapshotError(f"cargo_ready_at_invalid:{order_id}") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise DecisionSnapshotError(f"cargo_ready_at_timezone_required:{order_id}")
        if parsed > decision_at:
            raise DecisionSnapshotError(f"cargo_not_ready_at_decision:{order_id}")
        ready.append(order)
    return tuple(ready)


def capture_verified_state(
    *,
    snapshot_id: str,
    batch_id: str,
    lane_id: str | None,
    decision_at: datetime,
    trigger_event_id: str,
    trigger_event_type: ReplayEventType | str,
    trigger_sequence: int,
    source_state_sha256: str,
    source_event_ids: Sequence[str],
    active_orders: Sequence[Mapping[str, Any]],
    available_vehicles: Sequence[Mapping[str, Any]],
    vehicle_load_states: Sequence[Mapping[str, Any]],
    candidate_selection: Mapping[str, Any],
    data_quality_status: str = "READY_FOR_SHADOW",
    evidence_label: ConclusionLabel | str = ConclusionLabel.FIXTURE_ONLY,
) -> DecisionSnapshotRecord:
    """Build one immutable snapshot from facts verified by a source adapter."""
    normalized_snapshot_id = str(snapshot_id).strip()
    normalized_batch_id = str(batch_id).strip()
    normalized_trigger_id = str(trigger_event_id).strip()
    if not normalized_snapshot_id:
        raise DecisionSnapshotError("snapshot_id_required")
    if not normalized_batch_id:
        raise DecisionSnapshotError("batch_id_required")
    if not normalized_trigger_id:
        raise DecisionSnapshotError("trigger_event_id_required")
    if (
        not isinstance(decision_at, datetime)
        or decision_at.tzinfo is None
        or decision_at.utcoffset() is None
    ):
        raise DecisionSnapshotError("decision_time_timezone_required")
    if (
        isinstance(trigger_sequence, bool)
        or not isinstance(trigger_sequence, int)
        or trigger_sequence < 1
    ):
        raise DecisionSnapshotError("trigger_sequence_positive_integer_required")
    source_hash = str(source_state_sha256 or "").strip().upper()
    if len(source_hash) != 64 or any(char not in "0123456789ABCDEF" for char in source_hash):
        raise DecisionSnapshotError("source_state_sha256_invalid")
    event_ids = tuple(str(value).strip() for value in source_event_ids)
    if (
        not event_ids
        or any(not value for value in event_ids)
        or len(event_ids) != len(set(event_ids))
        or event_ids[-1] != normalized_trigger_id
    ):
        raise DecisionSnapshotError("source_event_ids_invalid")
    try:
        raw_type = (
            trigger_event_type.value
            if isinstance(trigger_event_type, ReplayEventType)
            else trigger_event_type
        )
        normalized_type = ReplayEventType(str(raw_type).upper()).value
    except ValueError as exc:
        raise DecisionSnapshotError("trigger_event_type_invalid") from exc
    try:
        raw_label = (
            evidence_label.value if isinstance(evidence_label, ConclusionLabel) else evidence_label
        )
        normalized_label = ConclusionLabel(str(raw_label).upper()).value
    except ValueError as exc:
        raise DecisionSnapshotError("evidence_label_invalid") from exc
    quality = str(data_quality_status or "").strip().upper()
    if not quality:
        raise DecisionSnapshotError("data_quality_status_required")
    selection = _verified_candidate_selection(candidate_selection)
    if any(not isinstance(row, Mapping) for row in active_orders):
        raise DecisionSnapshotError("active_orders_mapping_required")
    if any(not isinstance(row, Mapping) for row in available_vehicles):
        raise DecisionSnapshotError("available_vehicles_mapping_required")
    if any(not isinstance(row, Mapping) for row in vehicle_load_states):
        raise DecisionSnapshotError("vehicle_load_states_mapping_required")
    orders = tuple(dict(row) for row in active_orders)
    vehicles = tuple(dict(row) for row in available_vehicles)
    load_states = tuple(dict(row) for row in vehicle_load_states)
    state = {
        "active_orders": list(orders),
        "available_vehicles": list(vehicles),
        "vehicle_load_states": list(load_states),
        "candidate_selection": selection,
    }
    leakage = audit_future_information(state, decision_at=decision_at)
    if leakage["status"] != "PASS":
        first = leakage["issues"][0]
        raise DecisionSnapshotError(f"future_information_leakage:{first['path']}")
    draft = DecisionSnapshotRecord(
        snapshot_id=normalized_snapshot_id,
        batch_id=normalized_batch_id,
        lane_id=str(lane_id).strip() if lane_id is not None else None,
        decision_at=decision_at,
        trigger_event_id=normalized_trigger_id,
        trigger_event_type=normalized_type,
        trigger_sequence=trigger_sequence,
        source_replay_snapshot_sha256=source_hash,
        source_event_ids=event_ids,
        active_orders=orders,
        available_vehicles=vehicles,
        vehicle_load_states=load_states,
        candidate_selection=selection,
        data_quality_status=quality,
        economics_status=_economics_status(selection),
        evidence_label=normalized_label,
        snapshot_sha256="",
    )
    return DecisionSnapshotRecord(
        **{**draft.__dict__, "snapshot_sha256": canonical_sha256(draft.body())}
    )


def capture_decision_snapshot(
    *,
    snapshot_id: str,
    batch_id: str,
    lane_id: str | None,
    decision_at: datetime,
    trigger_event_id: str,
    trigger_event_type: ReplayEventType | str,
    trigger_sequence: int,
    replay_snapshot: ReplaySnapshot,
    candidate_selection: Mapping[str, Any],
    vehicle_load_states: Sequence[VehicleLoadSnapshot] = (),
    data_quality_status: str = "READY_FOR_SHADOW",
    evidence_label: ConclusionLabel | str = ConclusionLabel.FIXTURE_ONLY,
) -> DecisionSnapshotRecord:
    """Capture one immutable state without invoking a solver or mutating replay."""
    verified_replay = replay_snapshot.verified()
    normalized_trigger_id = str(trigger_event_id).strip()
    if verified_replay.current_time is None or verified_replay.current_time != decision_at:
        raise DecisionSnapshotError("decision_time_must_match_replay_snapshot")
    if trigger_sequence != verified_replay.last_sequence:
        raise DecisionSnapshotError("trigger_sequence_must_match_replay_snapshot")
    if not verified_replay.processed_event_ids or (
        verified_replay.processed_event_ids[-1] != normalized_trigger_id
    ):
        raise DecisionSnapshotError("trigger_event_must_match_replay_snapshot")
    load_states = tuple(
        row.to_dict()
        for row in sorted(
            vehicle_load_states,
            key=lambda item: str(item.vehicle_id or ""),
        )
    )
    active_orders = _ready_replay_orders(
        verified_replay.active_orders,
        decision_at=decision_at,
    )
    return capture_verified_state(
        snapshot_id=snapshot_id,
        batch_id=batch_id,
        lane_id=lane_id,
        decision_at=decision_at,
        trigger_event_id=trigger_event_id,
        trigger_event_type=trigger_event_type,
        trigger_sequence=trigger_sequence,
        source_state_sha256=verified_replay.snapshot_sha256,
        source_event_ids=verified_replay.processed_event_ids,
        active_orders=active_orders,
        available_vehicles=verified_replay.available_vehicles,
        vehicle_load_states=load_states,
        candidate_selection=candidate_selection,
        data_quality_status=data_quality_status,
        evidence_label=evidence_label,
    )


__all__ = ["capture_decision_snapshot", "capture_verified_state"]
