"""Deterministic warehouse business-event contract and scheduler."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Iterable, Mapping

from src.loadagent.domain.operational_contracts import canonical_sha256


WAREHOUSE_EVENT_VERSION = "loadagent-warehouse-event-v2"
GENESIS_SHA256 = "0" * 64


class WarehouseEventError(ValueError):
    """Raised when a warehouse event stream is ambiguous or non-deterministic."""


class WarehouseEventType(str, Enum):
    TICK = "TICK"
    ORDER_ARRIVED = "ORDER_ARRIVED"
    CARGO_READY = "CARGO_READY"
    VEHICLE_AVAILABLE = "VEHICLE_AVAILABLE"
    VEHICLE_BAY_ASSIGNED = "VEHICLE_BAY_ASSIGNED"
    VEHICLE_QUEUED = "VEHICLE_QUEUED"
    HISTORICAL_DISPATCH = "HISTORICAL_DISPATCH"
    LOAD_DECISION_CREATED = "LOAD_DECISION_CREATED"
    LOAD_BLOCKED = "LOAD_BLOCKED"
    LOAD_APPROVED = "LOAD_APPROVED"
    CARGO_LOAD_STARTED = "CARGO_LOAD_STARTED"
    CARGO_LOADED = "CARGO_LOADED"
    REVIEW_RECOMMENDED = "REVIEW_RECOMMENDED"
    OPERATOR_ADJUSTED = "OPERATOR_ADJUSTED"
    SEAL_APPROVED = "SEAL_APPROVED"
    DISPATCH_APPROVED = "DISPATCH_APPROVED"
    VEHICLE_BAY_RELEASED = "VEHICLE_BAY_RELEASED"
    VEHICLE_ADVANCED = "VEHICLE_ADVANCED"
    SIMULATED_DISPATCHED = "SIMULATED_DISPATCHED"


EVENT_PRIORITY = {
    WarehouseEventType.TICK: 0,
    WarehouseEventType.ORDER_ARRIVED: 10,
    WarehouseEventType.CARGO_READY: 20,
    WarehouseEventType.VEHICLE_AVAILABLE: 30,
    WarehouseEventType.VEHICLE_BAY_ASSIGNED: 31,
    WarehouseEventType.VEHICLE_QUEUED: 32,
    WarehouseEventType.HISTORICAL_DISPATCH: 40,
    WarehouseEventType.LOAD_DECISION_CREATED: 50,
    WarehouseEventType.LOAD_BLOCKED: 50,
    WarehouseEventType.LOAD_APPROVED: 60,
    WarehouseEventType.CARGO_LOAD_STARTED: 60,
    WarehouseEventType.CARGO_LOADED: 60,
    WarehouseEventType.REVIEW_RECOMMENDED: 70,
    WarehouseEventType.OPERATOR_ADJUSTED: 70,
    WarehouseEventType.SEAL_APPROVED: 70,
    WarehouseEventType.DISPATCH_APPROVED: 80,
    WarehouseEventType.VEHICLE_BAY_RELEASED: 81,
    WarehouseEventType.VEHICLE_ADVANCED: 82,
    WarehouseEventType.SIMULATED_DISPATCHED: 80,
}


def _aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


@dataclass(frozen=True)
class WarehouseEvent:
    event_id: str
    scenario_id: str
    event_type: WarehouseEventType
    entity_type: str
    entity_id: str
    simulated_at: datetime
    recorded_at: datetime
    source_sequence: int
    source: str
    actor_role: str
    planned_or_actual: str
    idempotency_key: str
    causation_id: str | None
    correlation_id: str
    payload: dict[str, Any]
    event_sha256: str = ""

    def __post_init__(self) -> None:
        for field in (
            "event_id",
            "scenario_id",
            "entity_type",
            "entity_id",
            "source",
            "actor_role",
            "idempotency_key",
            "correlation_id",
        ):
            if not str(getattr(self, field)).strip():
                raise WarehouseEventError(f"{field}_required")
        raw_type = (
            self.event_type.value
            if isinstance(self.event_type, WarehouseEventType)
            else self.event_type
        )
        try:
            normalized_type = WarehouseEventType(str(raw_type).upper())
        except ValueError as exc:
            raise WarehouseEventError("event_type_invalid") from exc
        object.__setattr__(self, "event_type", normalized_type)
        if not _aware(self.simulated_at) or not _aware(self.recorded_at):
            raise WarehouseEventError("event_timezone_required")
        if self.simulated_at.second or self.simulated_at.microsecond:
            raise WarehouseEventError("simulated_at_minute_precision_required")
        if isinstance(self.source_sequence, bool) or self.source_sequence < 0:
            raise WarehouseEventError("source_sequence_nonnegative_integer_required")
        planned = str(self.planned_or_actual).upper()
        if planned not in {"PLANNED", "ACTUAL", "NOT_APPLICABLE"}:
            raise WarehouseEventError("planned_or_actual_invalid")
        object.__setattr__(self, "planned_or_actual", planned)
        object.__setattr__(self, "payload", dict(self.payload))
        expected = canonical_sha256(self.body())
        if self.event_sha256 and str(self.event_sha256).upper() != expected:
            raise WarehouseEventError("event_sha256_mismatch")
        object.__setattr__(self, "event_sha256", expected)

    @property
    def priority(self) -> int:
        return EVENT_PRIORITY[self.event_type]

    @property
    def sort_key(self) -> tuple[datetime, int, int, str]:
        return self.simulated_at, self.priority, self.source_sequence, self.event_id

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": WAREHOUSE_EVENT_VERSION,
            "event_id": self.event_id,
            "scenario_id": self.scenario_id,
            "event_type": self.event_type.value,
            "entity_type": self.entity_type,
            "entity_id": self.entity_id,
            "simulated_at": self.simulated_at.isoformat(),
            "recorded_at": self.recorded_at.isoformat(),
            "priority": self.priority,
            "source_sequence": self.source_sequence,
            "source": self.source,
            "actor_role": self.actor_role,
            "planned_or_actual": self.planned_or_actual,
            "idempotency_key": self.idempotency_key,
            "causation_id": self.causation_id,
            "correlation_id": self.correlation_id,
            "payload": self.payload,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "event_sha256": self.event_sha256}


def schedule_warehouse_events(events: Iterable[WarehouseEvent]) -> tuple[dict[str, Any], ...]:
    """Deduplicate, sort and hash-chain warehouse events deterministically."""
    by_id: dict[str, WarehouseEvent] = {}
    for event in events:
        existing = by_id.get(event.event_id)
        if existing is not None and existing.event_sha256 != event.event_sha256:
            raise WarehouseEventError("event_id_payload_conflict")
        by_id[event.event_id] = event
    ordered = sorted(by_id.values(), key=lambda item: item.sort_key)
    previous = GENESIS_SHA256
    scheduled = []
    for sequence, event in enumerate(ordered, 1):
        body = {
            "sequence": sequence,
            "previous_event_sha256": previous,
            "event": event.to_dict(),
        }
        chain_sha256 = canonical_sha256(body)
        scheduled.append({**body, "chain_sha256": chain_sha256})
        previous = chain_sha256
    return tuple(scheduled)


def warehouse_event_stream_sha256(events: Iterable[WarehouseEvent]) -> str:
    return canonical_sha256(schedule_warehouse_events(events))


__all__ = [
    "EVENT_PRIORITY",
    "GENESIS_SHA256",
    "WAREHOUSE_EVENT_VERSION",
    "WarehouseEvent",
    "WarehouseEventError",
    "WarehouseEventType",
    "schedule_warehouse_events",
    "warehouse_event_stream_sha256",
]
