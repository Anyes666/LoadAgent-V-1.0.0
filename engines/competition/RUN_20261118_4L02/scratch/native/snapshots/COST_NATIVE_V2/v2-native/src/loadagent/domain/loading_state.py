"""Auditable vehicle loading state and locked-placement invariants."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import math
from typing import Any, Mapping, Sequence

from src.loadagent.domain.operational_contracts import canonical_sha256


LOAD_STATE_CONTRACT_VERSION = "loadagent-vehicle-load-state-v1"
GENESIS_SHA256 = "0" * 64


class LoadStateError(ValueError):
    """Raised when an event would create an invalid operational state."""


class VehicleLoadState(str, Enum):
    EMPTY = "EMPTY"
    RESERVED = "RESERVED"
    LOADING = "LOADING"
    PARTIALLY_LOCKED = "PARTIALLY_LOCKED"
    SEALED = "SEALED"
    DISPATCHED = "DISPATCHED"


class LoadEventType(str, Enum):
    RESERVE = "RESERVE"
    START_LOADING = "START_LOADING"
    LOAD_CARGO = "LOAD_CARGO"
    LOCK_CARGO = "LOCK_CARGO"
    REQUEST_REHANDLE = "REQUEST_REHANDLE"
    SEAL = "SEAL"
    DISPATCH = "DISPATCH"


class PlacementResolution(str, Enum):
    EXACT = "EXACT"
    ZONE = "ZONE"


_LONGITUDINAL = {"FRONT", "MIDDLE", "REAR"}
_LATERAL = {"LEFT", "CENTER", "RIGHT"}
_LAYER = {"BOTTOM", "UPPER"}


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LoadStateError(f"{field}_numeric_required")
    number = float(value)
    if not math.isfinite(number):
        raise LoadStateError(f"{field}_finite_required")
    return number


def _aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


@dataclass(frozen=True)
class Placement:
    resolution: PlacementResolution
    x_cm: float | None = None
    y_cm: float | None = None
    z_cm: float | None = None
    orientation: str | int | None = None
    longitudinal_zone: str | None = None
    lateral_zone: str | None = None
    layer_zone: str | None = None

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "Placement":
        try:
            resolution = PlacementResolution(str(value.get("resolution") or "").upper())
        except ValueError as exc:
            raise LoadStateError("placement_resolution_invalid") from exc
        if resolution is PlacementResolution.EXACT:
            x = _finite_number(value.get("x_cm", value.get("x")), "x_cm")
            y = _finite_number(value.get("y_cm", value.get("y")), "y_cm")
            z = _finite_number(value.get("z_cm", value.get("z")), "z_cm")
            if min(x, y, z) < 0:
                raise LoadStateError("exact_coordinates_must_be_nonnegative")
            orientation = value.get("orientation")
            if orientation is None or str(orientation).strip() == "":
                raise LoadStateError("orientation_required")
            return cls(resolution, x, y, z, orientation)
        longitudinal = str(value.get("longitudinal_zone") or "").upper()
        lateral = str(value.get("lateral_zone") or "").upper()
        layer = str(value.get("layer_zone") or "").upper()
        if longitudinal not in _LONGITUDINAL:
            raise LoadStateError("longitudinal_zone_invalid")
        if lateral not in _LATERAL:
            raise LoadStateError("lateral_zone_invalid")
        if layer not in _LAYER:
            raise LoadStateError("layer_zone_invalid")
        return cls(
            resolution,
            longitudinal_zone=longitudinal,
            lateral_zone=lateral,
            layer_zone=layer,
        )

    def to_dict(self) -> dict[str, Any]:
        if self.resolution is PlacementResolution.EXACT:
            return {
                "resolution": self.resolution.value,
                "x_cm": self.x_cm,
                "y_cm": self.y_cm,
                "z_cm": self.z_cm,
                "orientation": self.orientation,
            }
        return {
            "resolution": self.resolution.value,
            "longitudinal_zone": self.longitudinal_zone,
            "lateral_zone": self.lateral_zone,
            "layer_zone": self.layer_zone,
        }


@dataclass(frozen=True)
class LoadedCargo:
    cargo_id: str
    vehicle_id: str
    placement: Placement
    locked: bool
    loaded_at: datetime
    handling_method: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "cargo_id": self.cargo_id,
            "vehicle_id": self.vehicle_id,
            "placement": self.placement.to_dict(),
            "locked": self.locked,
            "loaded_at": self.loaded_at.isoformat(),
            "handling_method": self.handling_method,
        }


@dataclass(frozen=True)
class LoadEvent:
    event_id: str
    vehicle_id: str
    event_type: LoadEventType
    occurred_at: datetime
    expected_version: int
    payload: dict[str, Any]
    sequence: int
    previous_event_sha256: str
    event_sha256: str

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": LOAD_STATE_CONTRACT_VERSION,
            "event_id": self.event_id,
            "vehicle_id": self.vehicle_id,
            "event_type": self.event_type.value,
            "occurred_at": self.occurred_at.isoformat(),
            "expected_version": self.expected_version,
            "payload": self.payload,
            "sequence": self.sequence,
            "previous_event_sha256": self.previous_event_sha256,
        }

    def command_body(self) -> dict[str, Any]:
        body = self.body()
        body.pop("sequence")
        body.pop("previous_event_sha256")
        return body

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "event_sha256": self.event_sha256}


@dataclass(frozen=True)
class VehicleLoadSnapshot:
    vehicle_id: str | None
    state: VehicleLoadState
    version: int
    cargo: tuple[LoadedCargo, ...]
    event_ids: tuple[str, ...]
    event_chain_head_sha256: str
    rehandle_requests: tuple[dict[str, Any], ...] = ()

    @classmethod
    def empty(cls, vehicle_id: str | None = None) -> "VehicleLoadSnapshot":
        return cls(
            vehicle_id=vehicle_id,
            state=VehicleLoadState.EMPTY,
            version=0,
            cargo=(),
            event_ids=(),
            event_chain_head_sha256=GENESIS_SHA256,
        )

    def cargo_by_id(self) -> dict[str, LoadedCargo]:
        return {item.cargo_id: item for item in self.cargo}

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": LOAD_STATE_CONTRACT_VERSION,
            "vehicle_id": self.vehicle_id,
            "state": self.state.value,
            "version": self.version,
            "cargo": [item.to_dict() for item in self.cargo],
            "event_ids": list(self.event_ids),
            "event_chain_head_sha256": self.event_chain_head_sha256,
            "rehandle_requests": list(self.rehandle_requests),
        }


@dataclass(frozen=True)
class EventAppendResult:
    event: LoadEvent
    snapshot: VehicleLoadSnapshot
    idempotent_replay: bool


def _event_hash(event: LoadEvent) -> str:
    return canonical_sha256(event.body())


def _replace_cargo(
    cargo: Sequence[LoadedCargo],
    updated: LoadedCargo,
) -> tuple[LoadedCargo, ...]:
    return tuple(updated if item.cargo_id == updated.cargo_id else item for item in cargo)


def _next_snapshot(
    snapshot: VehicleLoadSnapshot,
    event: LoadEvent,
    *,
    state: VehicleLoadState | None = None,
    cargo: Sequence[LoadedCargo] | None = None,
    rehandle_requests: Sequence[dict[str, Any]] | None = None,
) -> VehicleLoadSnapshot:
    return VehicleLoadSnapshot(
        vehicle_id=event.vehicle_id,
        state=state or snapshot.state,
        version=event.sequence,
        cargo=tuple(snapshot.cargo if cargo is None else cargo),
        event_ids=(*snapshot.event_ids, event.event_id),
        event_chain_head_sha256=event.event_sha256,
        rehandle_requests=tuple(
            snapshot.rehandle_requests if rehandle_requests is None else rehandle_requests
        ),
    )


def _apply_event(snapshot: VehicleLoadSnapshot, event: LoadEvent) -> VehicleLoadSnapshot:
    event_type = event.event_type
    if event_type is LoadEventType.RESERVE:
        if snapshot.state is not VehicleLoadState.EMPTY:
            raise LoadStateError("reserve_requires_empty")
        return _next_snapshot(snapshot, event, state=VehicleLoadState.RESERVED)
    if event_type is LoadEventType.START_LOADING:
        if snapshot.state is not VehicleLoadState.RESERVED:
            raise LoadStateError("start_loading_requires_reserved")
        return _next_snapshot(snapshot, event, state=VehicleLoadState.LOADING)
    if event_type is LoadEventType.LOAD_CARGO:
        if snapshot.state not in {
            VehicleLoadState.LOADING,
            VehicleLoadState.PARTIALLY_LOCKED,
        }:
            raise LoadStateError("load_cargo_requires_loading_state")
        cargo_id = str(event.payload.get("cargo_id") or "").strip()
        if not cargo_id:
            raise LoadStateError("cargo_id_required")
        if cargo_id in snapshot.cargo_by_id():
            raise LoadStateError("cargo_already_loaded")
        raw_placement = event.payload.get("placement")
        if not isinstance(raw_placement, Mapping):
            raise LoadStateError("placement_object_required")
        placement = Placement.from_mapping(raw_placement)
        handling = str(event.payload.get("handling_method") or "").strip()
        if not handling:
            raise LoadStateError("handling_method_required")
        locked = bool(event.payload.get("locked", False))
        loaded = LoadedCargo(
            cargo_id=cargo_id,
            vehicle_id=event.vehicle_id,
            placement=placement,
            locked=locked,
            loaded_at=event.occurred_at,
            handling_method=handling,
        )
        next_state = VehicleLoadState.PARTIALLY_LOCKED if locked else snapshot.state
        return _next_snapshot(snapshot, event, state=next_state, cargo=(*snapshot.cargo, loaded))
    if event_type is LoadEventType.LOCK_CARGO:
        if snapshot.state not in {
            VehicleLoadState.LOADING,
            VehicleLoadState.PARTIALLY_LOCKED,
        }:
            raise LoadStateError("lock_cargo_requires_loading_state")
        cargo_id = str(event.payload.get("cargo_id") or "").strip()
        current = snapshot.cargo_by_id().get(cargo_id)
        if current is None:
            raise LoadStateError("cargo_not_loaded")
        if current.locked:
            raise LoadStateError("cargo_already_locked")
        updated = LoadedCargo(
            cargo_id=current.cargo_id,
            vehicle_id=current.vehicle_id,
            placement=current.placement,
            locked=True,
            loaded_at=current.loaded_at,
            handling_method=current.handling_method,
        )
        return _next_snapshot(
            snapshot,
            event,
            state=VehicleLoadState.PARTIALLY_LOCKED,
            cargo=_replace_cargo(snapshot.cargo, updated),
        )
    if event_type is LoadEventType.REQUEST_REHANDLE:
        if snapshot.state is not VehicleLoadState.PARTIALLY_LOCKED:
            raise LoadStateError("rehandle_requires_partially_locked")
        cargo_id = str(event.payload.get("cargo_id") or "").strip()
        current = snapshot.cargo_by_id().get(cargo_id)
        if current is None or not current.locked:
            raise LoadStateError("rehandle_requires_locked_cargo")
        reason = str(event.payload.get("reason") or "").strip()
        if not reason:
            raise LoadStateError("rehandle_reason_required")
        request = {
            "event_id": event.event_id,
            "cargo_id": cargo_id,
            "reason": reason,
            "status": "REHANDLE_REVIEW_REQUIRED",
            "occurred_at": event.occurred_at.isoformat(),
        }
        return _next_snapshot(
            snapshot,
            event,
            rehandle_requests=(*snapshot.rehandle_requests, request),
        )
    if event_type is LoadEventType.SEAL:
        if snapshot.state not in {
            VehicleLoadState.LOADING,
            VehicleLoadState.PARTIALLY_LOCKED,
        }:
            raise LoadStateError("seal_requires_loading_state")
        if not snapshot.cargo:
            raise LoadStateError("cannot_seal_empty_vehicle")
        return _next_snapshot(snapshot, event, state=VehicleLoadState.SEALED)
    if event_type is LoadEventType.DISPATCH:
        if snapshot.state is not VehicleLoadState.SEALED:
            raise LoadStateError("dispatch_requires_sealed")
        return _next_snapshot(snapshot, event, state=VehicleLoadState.DISPATCHED)
    raise LoadStateError("unsupported_load_event")


def replay_load_events(
    events: Sequence[LoadEvent],
    *,
    vehicle_id: str | None = None,
) -> VehicleLoadSnapshot:
    snapshot = VehicleLoadSnapshot.empty(vehicle_id)
    previous_at: datetime | None = None
    for index, event in enumerate(events, 1):
        if event.sequence != index:
            raise LoadStateError("event_sequence_mismatch")
        if snapshot.vehicle_id and event.vehicle_id != snapshot.vehicle_id:
            raise LoadStateError("event_vehicle_mismatch")
        if event.previous_event_sha256 != snapshot.event_chain_head_sha256:
            raise LoadStateError("event_chain_previous_hash_mismatch")
        if event.event_sha256 != _event_hash(event):
            raise LoadStateError("event_hash_mismatch")
        if event.expected_version != snapshot.version:
            raise LoadStateError("event_expected_version_mismatch")
        if not _aware(event.occurred_at):
            raise LoadStateError("event_timezone_required")
        if previous_at is not None and event.occurred_at < previous_at:
            raise LoadStateError("event_time_out_of_order")
        snapshot = _apply_event(snapshot, event)
        previous_at = event.occurred_at
    return snapshot


def append_load_event(
    existing_events: Sequence[LoadEvent],
    *,
    event_id: str,
    vehicle_id: str,
    event_type: LoadEventType | str,
    occurred_at: datetime,
    expected_version: int,
    payload: Mapping[str, Any] | None = None,
    verified_snapshot: VehicleLoadSnapshot | None = None,
) -> EventAppendResult:
    normalized_id = str(event_id).strip()
    normalized_vehicle = str(vehicle_id).strip()
    if not normalized_id:
        raise LoadStateError("event_id_required")
    if not normalized_vehicle:
        raise LoadStateError("vehicle_id_required")
    if not _aware(occurred_at):
        raise LoadStateError("event_timezone_required")
    try:
        raw_event_type = event_type.value if isinstance(event_type, LoadEventType) else event_type
        normalized_type = LoadEventType(str(raw_event_type).upper())
    except ValueError as exc:
        raise LoadStateError("event_type_invalid") from exc
    normalized_payload = dict(payload or {})
    command = {
        "contract_version": LOAD_STATE_CONTRACT_VERSION,
        "event_id": normalized_id,
        "vehicle_id": normalized_vehicle,
        "event_type": normalized_type.value,
        "occurred_at": occurred_at.isoformat(),
        "expected_version": expected_version,
        "payload": normalized_payload,
    }
    existing_by_id = {event.event_id: event for event in existing_events}
    duplicate = existing_by_id.get(normalized_id)
    if duplicate is not None:
        if canonical_sha256(command) != canonical_sha256(duplicate.command_body()):
            raise LoadStateError("event_id_payload_conflict")
        return EventAppendResult(
            duplicate,
            replay_load_events(existing_events, vehicle_id=normalized_vehicle),
            True,
        )
    if verified_snapshot is None:
        snapshot = replay_load_events(existing_events, vehicle_id=normalized_vehicle)
    else:
        if not isinstance(verified_snapshot, VehicleLoadSnapshot):
            raise LoadStateError("verified_snapshot_invalid")
        snapshot = verified_snapshot
        if (
            snapshot.version != len(existing_events)
            or len(snapshot.event_ids) != len(existing_events)
            or snapshot.vehicle_id not in {None, normalized_vehicle}
        ):
            raise LoadStateError("verified_snapshot_event_chain_mismatch")
        if existing_events:
            latest = existing_events[-1]
            if (
                latest.sequence != len(existing_events)
                or latest.expected_version != len(existing_events) - 1
                or latest.event_id != snapshot.event_ids[-1]
                or latest.event_sha256 != snapshot.event_chain_head_sha256
                or latest.event_sha256 != _event_hash(latest)
            ):
                raise LoadStateError("verified_snapshot_event_chain_mismatch")
        elif (
            snapshot.event_ids
            or snapshot.event_chain_head_sha256 != GENESIS_SHA256
            or snapshot.state is not VehicleLoadState.EMPTY
            or snapshot.cargo
        ):
            raise LoadStateError("verified_snapshot_event_chain_mismatch")
    if expected_version != snapshot.version:
        raise LoadStateError("optimistic_version_conflict")
    if existing_events and occurred_at < existing_events[-1].occurred_at:
        raise LoadStateError("event_time_out_of_order")
    draft = LoadEvent(
        event_id=normalized_id,
        vehicle_id=normalized_vehicle,
        event_type=normalized_type,
        occurred_at=occurred_at,
        expected_version=expected_version,
        payload=normalized_payload,
        sequence=snapshot.version + 1,
        previous_event_sha256=snapshot.event_chain_head_sha256,
        event_sha256="",
    )
    event = LoadEvent(**{**draft.__dict__, "event_sha256": _event_hash(draft)})
    next_snapshot = _apply_event(snapshot, event)
    return EventAppendResult(event, next_snapshot, False)


def _candidate_placement(row: Mapping[str, Any]) -> Placement:
    raw = row.get("placement")
    if isinstance(raw, Mapping):
        return Placement.from_mapping(raw)
    resolution = str(row.get("placement_resolution") or "").upper()
    value = dict(row)
    value["resolution"] = resolution
    return Placement.from_mapping(value)


def _same_placement(expected: Placement, actual: Placement) -> bool:
    if expected.resolution is not actual.resolution:
        return False
    if expected.resolution is PlacementResolution.EXACT:
        return (
            math.isclose(float(expected.x_cm), float(actual.x_cm), abs_tol=1e-6)
            and math.isclose(float(expected.y_cm), float(actual.y_cm), abs_tol=1e-6)
            and math.isclose(float(expected.z_cm), float(actual.z_cm), abs_tol=1e-6)
            and str(expected.orientation) == str(actual.orientation)
        )
    return (
        expected.longitudinal_zone == actual.longitudinal_zone
        and expected.lateral_zone == actual.lateral_zone
        and expected.layer_zone == actual.layer_zone
    )


def validate_locked_candidate(
    snapshot: VehicleLoadSnapshot,
    candidate_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    rows: dict[str, Mapping[str, Any]] = {}
    duplicate_ids: set[str] = set()
    for row in candidate_rows:
        cargo_id = str(row.get("cargo_id") or "").strip()
        if cargo_id in rows:
            duplicate_ids.add(cargo_id)
        rows[cargo_id] = row
    issues: list[dict[str, str]] = []
    for cargo_id in sorted(duplicate_ids):
        issues.append({"code": "DUPLICATE_CANDIDATE_CARGO", "cargo_id": cargo_id})
    locked = [item for item in snapshot.cargo if item.locked]
    for item in locked:
        row = rows.get(item.cargo_id)
        if row is None:
            issues.append({"code": "LOCKED_CARGO_MISSING", "cargo_id": item.cargo_id})
            continue
        if str(row.get("vehicle_id") or "") != item.vehicle_id:
            issues.append({"code": "LOCKED_CARGO_VEHICLE_CHANGED", "cargo_id": item.cargo_id})
            continue
        try:
            placement = _candidate_placement(row)
        except LoadStateError:
            issues.append({"code": "LOCKED_CARGO_PLACEMENT_MISSING", "cargo_id": item.cargo_id})
            continue
        if not _same_placement(item.placement, placement):
            issues.append({"code": "LOCKED_CARGO_MOVED", "cargo_id": item.cargo_id})
    body = {
        "contract_version": LOAD_STATE_CONTRACT_VERSION,
        "status": "PASS" if not issues else "BLOCKED",
        "locked_cargo_count": len(locked),
        "issues": issues,
    }
    return {**body, "report_sha256": canonical_sha256(body)}


__all__ = [
    "EventAppendResult",
    "GENESIS_SHA256",
    "LOAD_STATE_CONTRACT_VERSION",
    "LoadEvent",
    "LoadEventType",
    "LoadStateError",
    "LoadedCargo",
    "Placement",
    "PlacementResolution",
    "VehicleLoadSnapshot",
    "VehicleLoadState",
    "append_load_event",
    "replay_load_events",
    "validate_locked_candidate",
]
