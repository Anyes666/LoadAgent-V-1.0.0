"""Deterministic event replay and frozen dispatch baselines."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Mapping, Protocol, Sequence

from src.loadagent.domain.evaluation_contract import ConclusionLabel
from src.loadagent.domain.operational_contracts import canonical_sha256


EVENT_REPLAY_VERSION = "loadagent-dispatch-event-replay-v1"


class ReplayContractError(ValueError):
    """Raised when replay input cannot support a fair deterministic run."""


class ReplayEventType(str, Enum):
    ORDER_ARRIVED = "ORDER_ARRIVED"
    CARGO_READY = "CARGO_READY"
    VEHICLE_AVAILABLE = "VEHICLE_AVAILABLE"
    LOAD_EVENT = "LOAD_EVENT"
    TICK = "TICK"
    HISTORICAL_DISPATCH = "HISTORICAL_DISPATCH"


def _aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


def _valid_sha256(value: str) -> bool:
    text = str(value or "")
    return len(text) == 64 and all(char in "0123456789abcdefABCDEF" for char in text)


@dataclass(frozen=True)
class ReplayEvent:
    sequence: int
    event_id: str
    occurred_at: datetime
    event_type: ReplayEventType
    payload: dict[str, Any]
    event_sha256: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.sequence, bool) or self.sequence < 1:
            raise ReplayContractError("event_sequence_positive_integer_required")
        if not str(self.event_id).strip():
            raise ReplayContractError("event_id_required")
        if not _aware(self.occurred_at):
            raise ReplayContractError("event_timezone_required")
        raw_type = (
            self.event_type.value
            if isinstance(self.event_type, ReplayEventType)
            else self.event_type
        )
        try:
            normalized_type = ReplayEventType(str(raw_type).upper())
        except ValueError as exc:
            raise ReplayContractError("event_type_invalid") from exc
        object.__setattr__(self, "event_type", normalized_type)
        object.__setattr__(self, "payload", dict(self.payload))
        expected = canonical_sha256(self.body())
        if self.event_sha256 and str(self.event_sha256).upper() != expected:
            raise ReplayContractError("event_sha256_mismatch")
        object.__setattr__(self, "event_sha256", expected)

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": EVENT_REPLAY_VERSION,
            "sequence": self.sequence,
            "event_id": self.event_id,
            "occurred_at": self.occurred_at.isoformat(),
            "event_type": self.event_type.value,
            "payload": self.payload,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "event_sha256": self.event_sha256}


@dataclass(frozen=True)
class ReplaySnapshot:
    last_sequence: int
    current_time: datetime | None
    active_orders: tuple[dict[str, Any], ...]
    available_vehicles: tuple[dict[str, Any], ...]
    load_events: tuple[dict[str, Any], ...]
    decisions: tuple[dict[str, Any], ...]
    processed_event_ids: tuple[str, ...]
    snapshot_sha256: str = ""

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": EVENT_REPLAY_VERSION,
            "last_sequence": self.last_sequence,
            "current_time": self.current_time.isoformat() if self.current_time else None,
            "active_orders": list(self.active_orders),
            "available_vehicles": list(self.available_vehicles),
            "load_events": list(self.load_events),
            "decisions": list(self.decisions),
            "processed_event_ids": list(self.processed_event_ids),
        }

    def verified(self) -> "ReplaySnapshot":
        if self.current_time is not None and not _aware(self.current_time):
            raise ReplayContractError("snapshot_current_time_timezone_required")
        expected = canonical_sha256(self.body())
        if self.snapshot_sha256 and str(self.snapshot_sha256).upper() != expected:
            raise ReplayContractError("snapshot_sha256_mismatch")
        return ReplaySnapshot(**{**self.__dict__, "snapshot_sha256": expected})


class ReplayPolicy(Protocol):
    policy_id: str
    policy_version: str

    def config(self) -> Mapping[str, Any]: ...

    def decide(
        self,
        state: Mapping[str, Any],
        event: ReplayEvent,
    ) -> Sequence[Mapping[str, Any]]: ...

    def baseline_status(self, events: Sequence[ReplayEvent]) -> str: ...


class ManualHistoricalPolicy:
    policy_id = "MANUAL_HISTORICAL"
    policy_version = "manual-history-v1"

    def config(self) -> Mapping[str, Any]:
        return {"source": "HISTORICAL_DISPATCH_EVENTS"}

    def decide(self, state: Mapping[str, Any], event: ReplayEvent) -> Sequence[Mapping[str, Any]]:
        if event.event_type is not ReplayEventType.HISTORICAL_DISPATCH:
            return ()
        return (
            {
                "action": "DISPATCH_NOW",
                "reason_code": "HISTORICAL_MANUAL_PLAN",
                "order_ids": list(event.payload.get("order_ids") or []),
                "vehicle_ids": list(event.payload.get("vehicle_ids") or []),
            },
        )

    def baseline_status(self, events: Sequence[ReplayEvent]) -> str:
        return (
            "AVAILABLE"
            if any(event.event_type is ReplayEventType.HISTORICAL_DISPATCH for event in events)
            else "BASELINE_MISSING"
        )


class FixedCutoffPolicy:
    policy_id = "FIXED_CUTOFF"
    policy_version = "fixed-cutoff-v1"

    def __init__(
        self,
        cutoffs: Mapping[str, datetime],
        *,
        parameter_evidence_sha256: str,
        frozen: bool,
    ) -> None:
        if not frozen:
            raise ReplayContractError("fixed_cutoff_parameters_must_be_frozen")
        if not _valid_sha256(parameter_evidence_sha256):
            raise ReplayContractError("fixed_cutoff_evidence_sha256_invalid")
        normalized = {}
        for order_id, cutoff in cutoffs.items():
            if not _aware(cutoff):
                raise ReplayContractError("fixed_cutoff_timezone_required")
            normalized[str(order_id)] = cutoff
        self.cutoffs = normalized
        self.parameter_evidence_sha256 = parameter_evidence_sha256.upper()

    def config(self) -> Mapping[str, Any]:
        return {
            "cutoffs": {
                order_id: value.isoformat() for order_id, value in sorted(self.cutoffs.items())
            },
            "parameter_evidence_sha256": self.parameter_evidence_sha256,
            "frozen": True,
        }

    def decide(self, state: Mapping[str, Any], event: ReplayEvent) -> Sequence[Mapping[str, Any]]:
        due = sorted(
            order_id
            for order_id in state["active_orders"]
            if order_id in self.cutoffs and self.cutoffs[order_id] <= event.occurred_at
        )
        if not due:
            return ()
        return (
            {
                "action": "DISPATCH_NOW",
                "reason_code": "FROZEN_FIXED_CUTOFF_REACHED",
                "order_ids": due,
                "vehicle_ids": [],
            },
        )

    def baseline_status(self, events: Sequence[ReplayEvent]) -> str:
        return "AVAILABLE"


class FixedUtilizationPolicy:
    policy_id = "FIXED_UTILIZATION"
    policy_version = "fixed-utilization-v1"

    def __init__(
        self,
        threshold: float,
        *,
        capacity_volume_m3: float,
        capacity_weight_kg: float,
        parameter_evidence_sha256: str,
        frozen: bool,
    ) -> None:
        if not frozen:
            raise ReplayContractError("fixed_utilization_parameters_must_be_frozen")
        if isinstance(threshold, bool) or not 0 < float(threshold) <= 1:
            raise ReplayContractError("fixed_utilization_threshold_invalid")
        if float(capacity_volume_m3) <= 0 or float(capacity_weight_kg) <= 0:
            raise ReplayContractError("fixed_utilization_capacity_invalid")
        if not _valid_sha256(parameter_evidence_sha256):
            raise ReplayContractError("fixed_utilization_evidence_sha256_invalid")
        self.threshold = float(threshold)
        self.capacity_volume_m3 = float(capacity_volume_m3)
        self.capacity_weight_kg = float(capacity_weight_kg)
        self.parameter_evidence_sha256 = parameter_evidence_sha256.upper()

    def config(self) -> Mapping[str, Any]:
        return {
            "threshold": self.threshold,
            "capacity_volume_m3": self.capacity_volume_m3,
            "capacity_weight_kg": self.capacity_weight_kg,
            "parameter_evidence_sha256": self.parameter_evidence_sha256,
            "frozen": True,
        }

    def decide(self, state: Mapping[str, Any], event: ReplayEvent) -> Sequence[Mapping[str, Any]]:
        orders = list(state["active_orders"].values())
        if not orders:
            return ()
        if any(
            isinstance(order.get(field), bool) or not isinstance(order.get(field), (int, float))
            for order in orders
            for field in ("volume_m3", "weight_kg")
        ):
            return ()
        volume = sum(float(order["volume_m3"]) for order in orders)
        weight = sum(float(order["weight_kg"]) for order in orders)
        utilization = max(
            volume / self.capacity_volume_m3,
            weight / self.capacity_weight_kg,
        )
        if utilization < self.threshold:
            return ()
        return (
            {
                "action": "DISPATCH_NOW",
                "reason_code": "FROZEN_UTILIZATION_THRESHOLD_REACHED",
                "order_ids": sorted(state["active_orders"]),
                "vehicle_ids": [],
                "utilization": utilization,
            },
        )

    def baseline_status(self, events: Sequence[ReplayEvent]) -> str:
        return "AVAILABLE"


class RollingDecisionPolicy:
    """Adapter for an existing deterministic rolling decision implementation."""

    policy_id = "ROLLING_DECISION_ADAPTER"
    policy_version = "rolling-adapter-v1"

    def __init__(
        self,
        callback: Callable[[Mapping[str, Any], ReplayEvent], Sequence[Mapping[str, Any]]],
        *,
        algorithm_sha256: str,
        config_sha256: str,
    ) -> None:
        if not _valid_sha256(algorithm_sha256) or not _valid_sha256(config_sha256):
            raise ReplayContractError("rolling_policy_hash_invalid")
        self.callback = callback
        self.algorithm_sha256 = algorithm_sha256.upper()
        self.config_sha256 = config_sha256.upper()

    def config(self) -> Mapping[str, Any]:
        return {
            "algorithm_sha256": self.algorithm_sha256,
            "config_sha256": self.config_sha256,
        }

    def decide(self, state: Mapping[str, Any], event: ReplayEvent) -> Sequence[Mapping[str, Any]]:
        return self.callback(state, event)

    def baseline_status(self, events: Sequence[ReplayEvent]) -> str:
        return "NOT_A_BASELINE"


def _empty_state() -> dict[str, Any]:
    return {
        "active_orders": {},
        "available_vehicles": {},
        "load_events": [],
        "decisions": [],
        "processed_event_ids": [],
        "current_time": None,
    }


def _state_from_snapshot(snapshot: ReplaySnapshot | None) -> tuple[dict[str, Any], int]:
    if snapshot is None:
        return _empty_state(), 0
    verified = snapshot.verified()
    return (
        {
            "active_orders": {str(row["order_id"]): dict(row) for row in verified.active_orders},
            "available_vehicles": {
                str(row["vehicle_id"]): dict(row) for row in verified.available_vehicles
            },
            "load_events": [dict(row) for row in verified.load_events],
            "decisions": [dict(row) for row in verified.decisions],
            "processed_event_ids": list(verified.processed_event_ids),
            "current_time": verified.current_time,
        },
        verified.last_sequence,
    )


def _snapshot(state: Mapping[str, Any], sequence: int) -> ReplaySnapshot:
    value = ReplaySnapshot(
        last_sequence=sequence,
        current_time=state["current_time"],
        active_orders=tuple(
            dict(state["active_orders"][key]) for key in sorted(state["active_orders"])
        ),
        available_vehicles=tuple(
            dict(state["available_vehicles"][key]) for key in sorted(state["available_vehicles"])
        ),
        load_events=tuple(dict(row) for row in state["load_events"]),
        decisions=tuple(dict(row) for row in state["decisions"]),
        processed_event_ids=tuple(state["processed_event_ids"]),
    )
    return value.verified()


def _apply_input_event(state: dict[str, Any], event: ReplayEvent) -> None:
    if event.event_type is ReplayEventType.ORDER_ARRIVED:
        order_id = str(event.payload.get("order_id") or "").strip()
        if not order_id:
            raise ReplayContractError("order_arrival_order_id_required")
        if order_id in state["active_orders"]:
            raise ReplayContractError("active_order_duplicate")
        order = {**event.payload, "order_id": order_id}
        if order.get("order_created_at") is None and order.get("cargo_ready_at") is None:
            order.update(
                {
                    "cargo_ready_at": event.occurred_at.isoformat(),
                    "cargo_ready_event_id": event.event_id,
                    "cargo_ready_source": "LEGACY_ORDER_ARRIVED_PROXY",
                }
            )
        state["active_orders"][order_id] = order
    elif event.event_type is ReplayEventType.CARGO_READY:
        order_id = str(event.payload.get("order_id") or "").strip()
        if not order_id:
            raise ReplayContractError("cargo_ready_order_id_required")
        order = state["active_orders"].get(order_id)
        if order is None:
            raise ReplayContractError("cargo_ready_order_not_active")
        if order.get("cargo_ready_at") is not None:
            raise ReplayContractError("cargo_ready_duplicate")
        quantity = event.payload.get("quantity")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ReplayContractError("cargo_ready_quantity_positive_integer_required")
        order.update(
            {
                "cargo_ready_at": event.occurred_at.isoformat(),
                "cargo_ready_event_id": event.event_id,
                "cargo_ready_quantity": quantity,
            }
        )
    elif event.event_type is ReplayEventType.VEHICLE_AVAILABLE:
        vehicle_id = str(event.payload.get("vehicle_id") or "").strip()
        if not vehicle_id:
            raise ReplayContractError("vehicle_event_vehicle_id_required")
        state["available_vehicles"][vehicle_id] = {**event.payload, "vehicle_id": vehicle_id}
    elif event.event_type is ReplayEventType.LOAD_EVENT:
        state["load_events"].append(dict(event.payload))


def _decision_state(state: Mapping[str, Any]) -> dict[str, Any]:
    value = dict(state)
    value["active_orders"] = {
        order_id: order
        for order_id, order in state["active_orders"].items()
        if order.get("cargo_ready_at") is not None
    }
    return value


def _apply_decision(state: dict[str, Any], event: ReplayEvent, raw: Mapping[str, Any]) -> None:
    action = str(raw.get("action") or "").upper()
    if action not in {"DISPATCH_NOW", "WAIT", "MANUAL_LOAD_REVIEW"}:
        raise ReplayContractError("replay_decision_action_invalid")
    order_ids = sorted(str(value) for value in raw.get("order_ids") or [])
    if action == "DISPATCH_NOW":
        unknown = sorted(set(order_ids) - set(state["active_orders"]))
        if unknown:
            raise ReplayContractError("dispatch_references_inactive_order:" + ",".join(unknown))
        unready = sorted(
            order_id
            for order_id in order_ids
            if state["active_orders"][order_id].get("cargo_ready_at") is None
        )
        if unready:
            raise ReplayContractError("dispatch_references_unready_order:" + ",".join(unready))
        for order_id in order_ids:
            state["active_orders"].pop(order_id)
    decision = {
        **dict(raw),
        "action": action,
        "order_ids": order_ids,
        "trigger_event_id": event.event_id,
        "trigger_sequence": event.sequence,
        "decided_at": event.occurred_at.isoformat(),
    }
    state["decisions"].append(decision)


def run_event_replay(
    events: Sequence[ReplayEvent],
    policy: ReplayPolicy,
    *,
    conclusion_label: str = "NON_ENTERPRISE_FIXTURE",
    resume_snapshot: ReplaySnapshot | None = None,
) -> dict[str, Any]:
    try:
        raw_label = (
            conclusion_label.value
            if isinstance(conclusion_label, ConclusionLabel)
            else conclusion_label
        )
        normalized_label = ConclusionLabel(str(raw_label).upper()).value
    except ValueError as exc:
        raise ReplayContractError("conclusion_label_invalid") from exc
    state, last_sequence = _state_from_snapshot(resume_snapshot)
    expected = last_sequence + 1
    seen = set(state["processed_event_ids"])
    previous_at = state["current_time"]
    snapshots: list[ReplaySnapshot] = []
    for event in events:
        if event.sequence != expected:
            raise ReplayContractError("replay_event_sequence_mismatch")
        if event.event_id in seen:
            raise ReplayContractError("replay_event_id_duplicate")
        if previous_at is not None and event.occurred_at < previous_at:
            raise ReplayContractError("replay_event_time_out_of_order")
        _apply_input_event(state, event)
        state["current_time"] = event.occurred_at
        for decision in policy.decide(_decision_state(state), event):
            _apply_decision(state, event, decision)
        state["processed_event_ids"].append(event.event_id)
        seen.add(event.event_id)
        previous_at = event.occurred_at
        snapshots.append(_snapshot(state, event.sequence))
        expected += 1
    final_snapshot = snapshots[-1] if snapshots else _snapshot(state, last_sequence)
    policy_config = dict(policy.config())
    body = {
        "contract_version": EVENT_REPLAY_VERSION,
        "conclusion_label": normalized_label,
        "policy_id": policy.policy_id,
        "policy_version": policy.policy_version,
        "policy_config_sha256": canonical_sha256(policy_config),
        "input_events_sha256": canonical_sha256([event.to_dict() for event in events]),
        "baseline_status": policy.baseline_status(events),
        "decision_count": len(final_snapshot.decisions),
        "decisions": list(final_snapshot.decisions),
        "remaining_order_ids": [row["order_id"] for row in final_snapshot.active_orders],
        "final_snapshot": final_snapshot.body(),
        "final_snapshot_sha256": final_snapshot.snapshot_sha256,
        "production_release_allowed": False,
    }
    return {**body, "report_sha256": canonical_sha256(body)}


__all__ = [
    "EVENT_REPLAY_VERSION",
    "FixedCutoffPolicy",
    "FixedUtilizationPolicy",
    "ManualHistoricalPolicy",
    "ReplayContractError",
    "ReplayEvent",
    "ReplayEventType",
    "ReplaySnapshot",
    "RollingDecisionPolicy",
    "run_event_replay",
]
