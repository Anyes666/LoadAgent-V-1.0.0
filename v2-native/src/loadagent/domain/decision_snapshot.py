"""Immutable decision-time snapshots, actions, and observed outcomes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from collections.abc import Mapping
from typing import Any, Sequence

from src.loadagent.domain.operational_contracts import (
    MoneyAmount,
    ValueStatus,
    canonical_sha256,
)
from src.loadagent.domain.safe_candidates import verify_candidate_selection


DECISION_SNAPSHOT_VERSION = "loadagent-decision-snapshot-v1"
DECISION_ACTION_VERSION = "loadagent-decision-action-v1"
DECISION_OUTCOME_VERSION = "loadagent-decision-outcome-v1"
DECISION_LEDGER_VERSION = "loadagent-decision-ledger-v1"


class DecisionSnapshotError(ValueError):
    """Raised when a snapshot ledger would become ambiguous or non-causal."""


class DecisionActionType(str, Enum):
    DISPATCH_NOW = "DISPATCH_NOW"
    WAIT = "WAIT"
    MANUAL_LOAD_REVIEW = "MANUAL_LOAD_REVIEW"


_OBSERVATION_TIME_FIELDS = frozenset(
    {
        "observed_at",
        "occurred_at",
        "arrived_at",
        "arrival_at",
        "available_at",
        "available_from",
        "cargo_ready_at",
        "loaded_at",
        "order_created_at",
        "recorded_at",
        "received_at",
    }
)


def _aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


def _parse_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise DecisionSnapshotError("observation_time_invalid") from exc
    if not _aware(parsed):
        raise DecisionSnapshotError("observation_time_timezone_required")
    return parsed


def _freeze_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze_json(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json(item) for item in value)
    return value


def _thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _thaw_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw_json(item) for item in value]
    return value


def audit_future_information(
    value: Any,
    *,
    decision_at: datetime,
    path: str = "state",
) -> dict[str, Any]:
    """Reject observations that were not available at the decision instant."""
    if not _aware(decision_at):
        raise DecisionSnapshotError("decision_time_timezone_required")
    issues: list[dict[str, str]] = []

    def visit(current: Any, current_path: str) -> None:
        if isinstance(current, Mapping):
            for raw_key, item in current.items():
                key = str(raw_key)
                item_path = f"{current_path}.{key}"
                if key in _OBSERVATION_TIME_FIELDS and item is not None:
                    try:
                        timestamp = _parse_time(item)
                    except DecisionSnapshotError as exc:
                        issues.append(
                            {
                                "code": str(exc),
                                "path": item_path,
                                "value": str(item),
                            }
                        )
                    else:
                        if timestamp > decision_at:
                            issues.append(
                                {
                                    "code": "FUTURE_INFORMATION_LEAKAGE",
                                    "path": item_path,
                                    "value": timestamp.isoformat(),
                                }
                            )
                visit(item, item_path)
        elif isinstance(current, (list, tuple)):
            for index, item in enumerate(current):
                visit(item, f"{current_path}[{index}]")

    visit(value, path)
    body = {
        "contract_version": DECISION_SNAPSHOT_VERSION,
        "status": "PASS" if not issues else "BLOCKED_FUTURE_INFORMATION",
        "decision_at": decision_at.isoformat(),
        "issues": issues,
    }
    return {**body, "report_sha256": canonical_sha256(body)}


@dataclass(frozen=True)
class DecisionSnapshotRecord:
    snapshot_id: str
    batch_id: str
    lane_id: str | None
    decision_at: datetime
    trigger_event_id: str
    trigger_event_type: str
    trigger_sequence: int
    source_replay_snapshot_sha256: str
    source_event_ids: tuple[str, ...]
    active_orders: tuple[Mapping[str, Any], ...]
    available_vehicles: tuple[Mapping[str, Any], ...]
    vehicle_load_states: tuple[Mapping[str, Any], ...]
    candidate_selection: Mapping[str, Any]
    data_quality_status: str
    economics_status: str
    evidence_label: str
    snapshot_sha256: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "active_orders", tuple(_freeze_json(row) for row in self.active_orders)
        )
        object.__setattr__(
            self,
            "available_vehicles",
            tuple(_freeze_json(row) for row in self.available_vehicles),
        )
        object.__setattr__(
            self,
            "vehicle_load_states",
            tuple(_freeze_json(row) for row in self.vehicle_load_states),
        )
        object.__setattr__(self, "candidate_selection", _freeze_json(self.candidate_selection))

    def body(self) -> dict[str, Any]:
        return {
            "schema_version": DECISION_SNAPSHOT_VERSION,
            "snapshot_id": self.snapshot_id,
            "batch_id": self.batch_id,
            "lane_id": self.lane_id,
            "decision_at": self.decision_at.isoformat(),
            "trigger": {
                "event_id": self.trigger_event_id,
                "event_type": self.trigger_event_type,
                "sequence": self.trigger_sequence,
            },
            "source_replay_snapshot_sha256": self.source_replay_snapshot_sha256,
            "source_event_ids": list(self.source_event_ids),
            "active_orders": _thaw_json(self.active_orders),
            "available_vehicles": _thaw_json(self.available_vehicles),
            "vehicle_load_states": _thaw_json(self.vehicle_load_states),
            "candidate_selection": _thaw_json(self.candidate_selection),
            "data_quality_status": self.data_quality_status,
            "economics_status": self.economics_status,
            "evidence_label": self.evidence_label,
            "optimization_status": "BLOCKED_DATA_ACCESS",
            "production_release_allowed": False,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "snapshot_sha256": self.snapshot_sha256}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DecisionSnapshotRecord":
        raw = dict(value)
        stored_hash = str(raw.pop("snapshot_sha256", ""))
        if canonical_sha256(raw) != stored_hash:
            raise DecisionSnapshotError("snapshot_hash_mismatch")
        if raw.get("schema_version") != DECISION_SNAPSHOT_VERSION:
            raise DecisionSnapshotError("snapshot_contract_version_invalid")
        if raw.get("production_release_allowed") is not False:
            raise DecisionSnapshotError("snapshot_production_release_must_be_false")
        trigger = raw.get("trigger")
        if not isinstance(trigger, Mapping):
            raise DecisionSnapshotError("snapshot_trigger_invalid")
        try:
            candidate_selection = verify_candidate_selection(raw.get("candidate_selection") or {})
        except ValueError as exc:
            raise DecisionSnapshotError(str(exc)) from exc
        try:
            result = cls(
                snapshot_id=str(raw.get("snapshot_id") or ""),
                batch_id=str(raw.get("batch_id") or ""),
                lane_id=(None if raw.get("lane_id") is None else str(raw.get("lane_id"))),
                decision_at=_parse_time(raw.get("decision_at")),
                trigger_event_id=str(trigger.get("event_id") or ""),
                trigger_event_type=str(trigger.get("event_type") or ""),
                trigger_sequence=int(trigger.get("sequence")),
                source_replay_snapshot_sha256=str(raw.get("source_replay_snapshot_sha256") or ""),
                source_event_ids=tuple(raw.get("source_event_ids") or ()),
                active_orders=tuple(raw.get("active_orders") or ()),
                available_vehicles=tuple(raw.get("available_vehicles") or ()),
                vehicle_load_states=tuple(raw.get("vehicle_load_states") or ()),
                candidate_selection=candidate_selection,
                data_quality_status=str(raw.get("data_quality_status") or ""),
                economics_status=str(raw.get("economics_status") or ""),
                evidence_label=str(raw.get("evidence_label") or ""),
                snapshot_sha256=stored_hash,
            )
        except (TypeError, ValueError) as exc:
            raise DecisionSnapshotError("snapshot_contract_invalid") from exc
        if result.to_dict() != dict(value):
            raise DecisionSnapshotError("snapshot_contract_mismatch")
        return result

    @property
    def safe_candidate_ids(self) -> frozenset[str]:
        rows = self.candidate_selection.get("safe_candidates") or []
        return frozenset(str(row.get("candidate_id")) for row in rows)

    @property
    def manual_candidate_ids(self) -> frozenset[str]:
        rows = self.candidate_selection.get("manual_review_candidates") or []
        return frozenset(str(row.get("candidate_id")) for row in rows)


@dataclass(frozen=True)
class DecisionActionRecord:
    decision_id: str
    snapshot_id: str
    snapshot_sha256: str
    action: DecisionActionType
    selected_candidate_id: str | None
    wait_minutes: int | None
    actor_id: str
    reason_code: str
    decided_at: datetime
    action_sha256: str

    def body(self) -> dict[str, Any]:
        return {
            "schema_version": DECISION_ACTION_VERSION,
            "decision_id": self.decision_id,
            "snapshot_id": self.snapshot_id,
            "snapshot_sha256": self.snapshot_sha256,
            "action": self.action.value,
            "selected_candidate_id": self.selected_candidate_id,
            "wait_minutes": self.wait_minutes,
            "actor_id": self.actor_id,
            "reason_code": self.reason_code,
            "decided_at": self.decided_at.isoformat(),
            "production_release_allowed": False,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "action_sha256": self.action_sha256}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DecisionActionRecord":
        raw = dict(value)
        stored_hash = str(raw.pop("action_sha256", ""))
        if canonical_sha256(raw) != stored_hash:
            raise DecisionSnapshotError("action_hash_mismatch")
        if raw.get("schema_version") != DECISION_ACTION_VERSION:
            raise DecisionSnapshotError("action_contract_version_invalid")
        if raw.get("production_release_allowed") is not False:
            raise DecisionSnapshotError("action_production_release_must_be_false")
        try:
            result = cls(
                decision_id=str(raw.get("decision_id") or ""),
                snapshot_id=str(raw.get("snapshot_id") or ""),
                snapshot_sha256=str(raw.get("snapshot_sha256") or ""),
                action=DecisionActionType(str(raw.get("action") or "").upper()),
                selected_candidate_id=(
                    None
                    if raw.get("selected_candidate_id") is None
                    else str(raw.get("selected_candidate_id"))
                ),
                wait_minutes=raw.get("wait_minutes"),
                actor_id=str(raw.get("actor_id") or ""),
                reason_code=str(raw.get("reason_code") or ""),
                decided_at=_parse_time(raw.get("decided_at")),
                action_sha256=stored_hash,
            )
        except (TypeError, ValueError) as exc:
            raise DecisionSnapshotError("action_contract_invalid") from exc
        if result.to_dict() != dict(value):
            raise DecisionSnapshotError("action_contract_mismatch")
        return result


@dataclass(frozen=True)
class DecisionOutcomeRecord:
    outcome_id: str
    decision_id: str
    action_sha256: str
    actual_result_status: str
    recorded_at: datetime
    actual_departure_at: datetime | None
    actual_vehicle_ids: tuple[str, ...]
    actual_order_ids: tuple[str, ...]
    actual_total_cost: MoneyAmount
    manual_adjustment_count: int
    non_execution_reason: str | None
    outcome_sha256: str

    def body(self) -> dict[str, Any]:
        return {
            "schema_version": DECISION_OUTCOME_VERSION,
            "outcome_id": self.outcome_id,
            "decision_id": self.decision_id,
            "action_sha256": self.action_sha256,
            "actual_result_status": self.actual_result_status,
            "recorded_at": self.recorded_at.isoformat(),
            "actual_departure_at": (
                self.actual_departure_at.isoformat() if self.actual_departure_at else None
            ),
            "actual_vehicle_ids": list(self.actual_vehicle_ids),
            "actual_order_ids": list(self.actual_order_ids),
            "actual_total_cost": {
                "status": self.actual_total_cost.status.value,
                "amount_yuan": self.actual_total_cost.amount_yuan,
                "evidence_sha256": self.actual_total_cost.evidence_sha256,
            },
            "manual_adjustment_count": self.manual_adjustment_count,
            "non_execution_reason": self.non_execution_reason,
            "production_release_allowed": False,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "outcome_sha256": self.outcome_sha256}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DecisionOutcomeRecord":
        raw = dict(value)
        stored_hash = str(raw.pop("outcome_sha256", ""))
        if canonical_sha256(raw) != stored_hash:
            raise DecisionSnapshotError("outcome_hash_mismatch")
        if raw.get("schema_version") != DECISION_OUTCOME_VERSION:
            raise DecisionSnapshotError("outcome_contract_version_invalid")
        if raw.get("production_release_allowed") is not False:
            raise DecisionSnapshotError("outcome_production_release_must_be_false")
        money = raw.get("actual_total_cost")
        if not isinstance(money, Mapping):
            raise DecisionSnapshotError("outcome_actual_total_cost_invalid")
        try:
            result = cls(
                outcome_id=str(raw.get("outcome_id") or ""),
                decision_id=str(raw.get("decision_id") or ""),
                action_sha256=str(raw.get("action_sha256") or ""),
                actual_result_status=str(raw.get("actual_result_status") or ""),
                recorded_at=_parse_time(raw.get("recorded_at")),
                actual_departure_at=(
                    None
                    if raw.get("actual_departure_at") is None
                    else _parse_time(raw.get("actual_departure_at"))
                ),
                actual_vehicle_ids=tuple(raw.get("actual_vehicle_ids") or ()),
                actual_order_ids=tuple(raw.get("actual_order_ids") or ()),
                actual_total_cost=MoneyAmount(
                    ValueStatus(str(money.get("status") or "").upper()),
                    money.get("amount_yuan"),
                    money.get("evidence_sha256"),
                ),
                manual_adjustment_count=int(raw.get("manual_adjustment_count")),
                non_execution_reason=(
                    None
                    if raw.get("non_execution_reason") is None
                    else str(raw.get("non_execution_reason"))
                ),
                outcome_sha256=stored_hash,
            )
        except (TypeError, ValueError) as exc:
            raise DecisionSnapshotError("outcome_contract_invalid") from exc
        if result.to_dict() != dict(value):
            raise DecisionSnapshotError("outcome_contract_mismatch")
        return result


def create_decision_action(
    snapshot: DecisionSnapshotRecord,
    *,
    decision_id: str,
    action: DecisionActionType | str,
    actor_id: str,
    reason_code: str,
    decided_at: datetime,
    selected_candidate_id: str | None = None,
    wait_minutes: int | None = None,
) -> DecisionActionRecord:
    if not str(decision_id).strip():
        raise DecisionSnapshotError("decision_id_required")
    if not str(actor_id).strip():
        raise DecisionSnapshotError("decision_actor_required")
    if not str(reason_code).strip():
        raise DecisionSnapshotError("decision_reason_required")
    if not _aware(decided_at):
        raise DecisionSnapshotError("decision_time_timezone_required")
    if decided_at < snapshot.decision_at:
        raise DecisionSnapshotError("decision_before_snapshot")
    try:
        raw_action = action.value if isinstance(action, DecisionActionType) else action
        normalized_action = DecisionActionType(str(raw_action).upper())
    except ValueError as exc:
        raise DecisionSnapshotError("decision_action_invalid") from exc
    candidate_id = str(selected_candidate_id or "").strip() or None
    if normalized_action is DecisionActionType.DISPATCH_NOW:
        if candidate_id not in snapshot.safe_candidate_ids:
            raise DecisionSnapshotError("dispatch_requires_safe_candidate")
        if wait_minutes is not None:
            raise DecisionSnapshotError("dispatch_wait_minutes_not_allowed")
    elif normalized_action is DecisionActionType.WAIT:
        if candidate_id is not None:
            raise DecisionSnapshotError("wait_candidate_not_allowed")
        if isinstance(wait_minutes, bool) or not isinstance(wait_minutes, int) or wait_minutes <= 0:
            raise DecisionSnapshotError("wait_minutes_positive_integer_required")
    else:
        if candidate_id is not None and candidate_id not in snapshot.manual_candidate_ids:
            raise DecisionSnapshotError("manual_review_candidate_invalid")
        if wait_minutes is not None:
            raise DecisionSnapshotError("manual_review_wait_minutes_not_allowed")
    draft = DecisionActionRecord(
        decision_id=str(decision_id).strip(),
        snapshot_id=snapshot.snapshot_id,
        snapshot_sha256=snapshot.snapshot_sha256,
        action=normalized_action,
        selected_candidate_id=candidate_id,
        wait_minutes=wait_minutes,
        actor_id=str(actor_id).strip(),
        reason_code=str(reason_code).strip(),
        decided_at=decided_at,
        action_sha256="",
    )
    return DecisionActionRecord(
        **{**draft.__dict__, "action_sha256": canonical_sha256(draft.body())}
    )


def create_decision_outcome(
    action: DecisionActionRecord,
    *,
    outcome_id: str,
    actual_result_status: str,
    recorded_at: datetime,
    actual_total_cost: MoneyAmount,
    actual_departure_at: datetime | None = None,
    actual_vehicle_ids: Sequence[str] = (),
    actual_order_ids: Sequence[str] = (),
    manual_adjustment_count: int = 0,
    non_execution_reason: str | None = None,
) -> DecisionOutcomeRecord:
    if not str(outcome_id).strip():
        raise DecisionSnapshotError("outcome_id_required")
    if not _aware(recorded_at):
        raise DecisionSnapshotError("outcome_recorded_time_timezone_required")
    if recorded_at < action.decided_at:
        raise DecisionSnapshotError("outcome_before_decision")
    status = str(actual_result_status or "").upper()
    if status not in {"NOT_EXECUTED_SHADOW", "VERIFIED_EXECUTED", "EXECUTION_FAILED"}:
        raise DecisionSnapshotError("actual_result_status_invalid")
    if (
        isinstance(manual_adjustment_count, bool)
        or not isinstance(manual_adjustment_count, int)
        or manual_adjustment_count < 0
    ):
        raise DecisionSnapshotError("manual_adjustment_count_invalid")
    if not isinstance(actual_total_cost, MoneyAmount):
        raise DecisionSnapshotError("actual_total_cost_money_required")
    departure = actual_departure_at
    if departure is not None:
        if not _aware(departure):
            raise DecisionSnapshotError("actual_departure_timezone_required")
        if departure < action.decided_at or departure > recorded_at:
            raise DecisionSnapshotError("actual_departure_time_invalid")
    vehicles = tuple(sorted(str(value) for value in actual_vehicle_ids))
    orders = tuple(sorted(str(value) for value in actual_order_ids))
    reason = str(non_execution_reason or "").strip() or None
    if status == "VERIFIED_EXECUTED":
        if departure is None or not vehicles or not orders:
            raise DecisionSnapshotError("verified_execution_fields_required")
    elif departure is not None or vehicles or orders:
        raise DecisionSnapshotError("nonexecuted_actual_fields_not_allowed")
    if status == "EXECUTION_FAILED" and reason is None:
        raise DecisionSnapshotError("execution_failure_reason_required")
    draft = DecisionOutcomeRecord(
        outcome_id=str(outcome_id).strip(),
        decision_id=action.decision_id,
        action_sha256=action.action_sha256,
        actual_result_status=status,
        recorded_at=recorded_at,
        actual_departure_at=departure,
        actual_vehicle_ids=vehicles,
        actual_order_ids=orders,
        actual_total_cost=actual_total_cost,
        manual_adjustment_count=manual_adjustment_count,
        non_execution_reason=reason,
        outcome_sha256="",
    )
    return DecisionOutcomeRecord(
        **{**draft.__dict__, "outcome_sha256": canonical_sha256(draft.body())}
    )


@dataclass(frozen=True)
class DecisionSnapshotLedger:
    snapshots: tuple[DecisionSnapshotRecord, ...] = ()
    actions: tuple[DecisionActionRecord, ...] = ()
    outcomes: tuple[DecisionOutcomeRecord, ...] = ()

    def append_snapshot(self, snapshot: DecisionSnapshotRecord) -> "DecisionSnapshotLedger":
        if any(row.snapshot_id == snapshot.snapshot_id for row in self.snapshots):
            raise DecisionSnapshotError("snapshot_id_duplicate")
        if self.snapshots and snapshot.decision_at < self.snapshots[-1].decision_at:
            raise DecisionSnapshotError("snapshot_time_out_of_order")
        return DecisionSnapshotLedger((*self.snapshots, snapshot), self.actions, self.outcomes)

    def append_action(self, action: DecisionActionRecord) -> "DecisionSnapshotLedger":
        snapshots = {row.snapshot_id: row for row in self.snapshots}
        snapshot = snapshots.get(action.snapshot_id)
        if snapshot is None or snapshot.snapshot_sha256 != action.snapshot_sha256:
            raise DecisionSnapshotError("action_snapshot_reference_invalid")
        if any(row.decision_id == action.decision_id for row in self.actions):
            raise DecisionSnapshotError("decision_id_duplicate")
        if any(row.snapshot_id == action.snapshot_id for row in self.actions):
            raise DecisionSnapshotError("snapshot_action_already_recorded")
        return DecisionSnapshotLedger(self.snapshots, (*self.actions, action), self.outcomes)

    def append_outcome(self, outcome: DecisionOutcomeRecord) -> "DecisionSnapshotLedger":
        actions = {row.decision_id: row for row in self.actions}
        action = actions.get(outcome.decision_id)
        if action is None or action.action_sha256 != outcome.action_sha256:
            raise DecisionSnapshotError("outcome_action_reference_invalid")
        if any(row.outcome_id == outcome.outcome_id for row in self.outcomes):
            raise DecisionSnapshotError("outcome_id_duplicate")
        if any(row.decision_id == outcome.decision_id for row in self.outcomes):
            raise DecisionSnapshotError("decision_outcome_already_recorded")
        return DecisionSnapshotLedger(self.snapshots, self.actions, (*self.outcomes, outcome))

    def to_dict(self) -> dict[str, Any]:
        body = {
            "schema_version": DECISION_LEDGER_VERSION,
            "snapshots": [row.to_dict() for row in self.snapshots],
            "actions": [row.to_dict() for row in self.actions],
            "outcomes": [row.to_dict() for row in self.outcomes],
            "production_release_allowed": False,
        }
        return {**body, "ledger_sha256": canonical_sha256(body)}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DecisionSnapshotLedger":
        raw = dict(value)
        stored_hash = str(raw.pop("ledger_sha256", ""))
        if canonical_sha256(raw) != stored_hash:
            raise DecisionSnapshotError("ledger_hash_mismatch")
        if raw.get("schema_version") != DECISION_LEDGER_VERSION:
            raise DecisionSnapshotError("ledger_contract_version_invalid")
        if raw.get("production_release_allowed") is not False:
            raise DecisionSnapshotError("ledger_production_release_must_be_false")
        ledger = cls()
        for item in raw.get("snapshots") or ():
            ledger = ledger.append_snapshot(DecisionSnapshotRecord.from_dict(item))
        for item in raw.get("actions") or ():
            action = DecisionActionRecord.from_dict(item)
            snapshot = next(
                (row for row in ledger.snapshots if row.snapshot_id == action.snapshot_id),
                None,
            )
            if snapshot is None:
                raise DecisionSnapshotError("action_snapshot_reference_invalid")
            recreated = create_decision_action(
                snapshot,
                decision_id=action.decision_id,
                action=action.action,
                selected_candidate_id=action.selected_candidate_id,
                wait_minutes=action.wait_minutes,
                actor_id=action.actor_id,
                reason_code=action.reason_code,
                decided_at=action.decided_at,
            )
            if recreated != action:
                raise DecisionSnapshotError("action_contract_mismatch")
            ledger = ledger.append_action(action)
        for item in raw.get("outcomes") or ():
            outcome = DecisionOutcomeRecord.from_dict(item)
            action = next(
                (row for row in ledger.actions if row.decision_id == outcome.decision_id),
                None,
            )
            if action is None:
                raise DecisionSnapshotError("outcome_action_reference_invalid")
            recreated = create_decision_outcome(
                action,
                outcome_id=outcome.outcome_id,
                actual_result_status=outcome.actual_result_status,
                recorded_at=outcome.recorded_at,
                actual_departure_at=outcome.actual_departure_at,
                actual_vehicle_ids=outcome.actual_vehicle_ids,
                actual_order_ids=outcome.actual_order_ids,
                actual_total_cost=outcome.actual_total_cost,
                manual_adjustment_count=outcome.manual_adjustment_count,
                non_execution_reason=outcome.non_execution_reason,
            )
            if recreated != outcome:
                raise DecisionSnapshotError("outcome_contract_mismatch")
            ledger = ledger.append_outcome(outcome)
        if ledger.to_dict() != dict(value):
            raise DecisionSnapshotError("ledger_contract_mismatch")
        return ledger


__all__ = [
    "DECISION_ACTION_VERSION",
    "DECISION_LEDGER_VERSION",
    "DECISION_OUTCOME_VERSION",
    "DECISION_SNAPSHOT_VERSION",
    "DecisionActionRecord",
    "DecisionActionType",
    "DecisionOutcomeRecord",
    "DecisionSnapshotError",
    "DecisionSnapshotLedger",
    "DecisionSnapshotRecord",
    "audit_future_information",
    "create_decision_action",
    "create_decision_outcome",
]
