"""Versioned JSON state codec for restart-safe warehouse simulations."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from src.loadagent.application.dispatch.interactive import InteractiveSession
from src.loadagent.domain.loading_state import LoadEvent, LoadEventType
from src.loadagent.domain.decision_snapshot import DecisionSnapshotLedger
from src.loadagent.domain.operational_contracts import MoneyAmount, canonical_sha256


LEGACY_SIMULATION_STATE_VERSION = "loadagent-warehouse-simulation-state-v1"
PREVIOUS_SIMULATION_STATE_VERSION = "loadagent-warehouse-simulation-state-v2"
SIMULATION_STATE_VERSION = "loadagent-warehouse-simulation-state-v3"

_STATE_FIELDS = frozenset(
    {
        "contract_version",
        "scenario_version",
        "review_volume_ratio",
        "last_event_at",
        "session",
        "proposals",
        "tasks",
        "idempotency",
        "rolling_dispatch_config",
        "dispatch_decision",
        "released_reserved_cargo_ids",
    }
)
_SESSION_FIELDS = frozenset({"lane", "config", "runtime"})
_TASK_FIELDS = frozenset(
    {
        "task_id",
        "proposal_set_id",
        "candidate",
        "status",
        "actor",
        "loaded_cargo_ids",
        "manual_placements",
        "manual_adjustments",
        "manual_loaded_quantities",
        "review",
        "approval",
        "events",
        "decision_package",
        "decision_package_sha256",
        "decision_package_status",
        "decision_package_error",
    }
)
_TASK_DECISION_FIELDS = frozenset({"decision_id", "action_sha256"})
_TASK_ADVICE_FIELDS = frozenset({"advice_sha256"})
_TASK_AUDIT_FIELDS = frozenset({"audit_context"})
_IDEMPOTENCY_FIELDS = frozenset({"key", "command_sha256", "result"})
AUTOMATIC_ECONOMIC_OVERRIDE_ACTOR = "simulation-policy:AUTO_SIMULATION_ECONOMIC_OVERRIDE"
_AUTOMATIC_AUDIT_FIELDS = frozenset(
    {
        "automatic_policy_event",
        "economic_basis",
        "optimization_gate",
        "profit_optimization_claimed",
        "field_operator_signoff",
    }
)
_ORDER_MONEY_FIELDS = (
    "unit_revenue",
    "unit_attributable_cost",
    "cargo_and_vehicle_waiting_cost",
    "delay_and_breach_cost",
    "temporary_vehicle_cost",
    "loading_and_rehandling_cost",
    "terminal_backlog_cost",
)


def normalize_automatic_audit_context(
    value: Mapping[str, Any],
    *,
    optimization_gate: str,
) -> dict[str, Any]:
    if not isinstance(value, Mapping) or set(value) != _AUTOMATIC_AUDIT_FIELDS:
        raise ValueError("simulation_automatic_audit_context_invalid")
    expected = {
        "automatic_policy_event": "AUTO_SIMULATION_ECONOMIC_OVERRIDE",
        "economic_basis": "NON_ENTERPRISE_FIXTURE",
        "optimization_gate": optimization_gate,
        "profit_optimization_claimed": False,
        "field_operator_signoff": "NOT_RUN",
    }
    if dict(value) != expected:
        raise ValueError("simulation_automatic_audit_context_invalid")
    return deepcopy(expected)


def encode_order_money_amounts(value: Mapping[str, Any]) -> dict[str, Any]:
    orders = deepcopy(dict(value))
    for order_id, order in orders.items():
        if not isinstance(order, Mapping):
            raise ValueError(f"simulation_session_order_invalid:{order_id}")
        exported = dict(order)
        for field in _ORDER_MONEY_FIELDS:
            raw = exported.get(field)
            if isinstance(raw, MoneyAmount):
                exported[field] = {
                    "status": raw.status.value,
                    "amount_yuan": raw.amount_yuan,
                    "evidence_sha256": raw.evidence_sha256,
                }
        orders[str(order_id)] = exported
    return orders


def empty_dispatch_decision_state() -> dict[str, Any]:
    return {
        "advices": [],
        "validated_proposals": [],
        "ledger": DecisionSnapshotLedger().to_dict(),
        "current_advice_sha256": None,
    }


def disabled_rolling_dispatch_config() -> dict[str, Any]:
    return {
        "enabled": False,
        "mode": "shadow",
        "heartbeat_minutes": 15,
        "horizons_minutes": [0, 60, 120, 240],
        "writeback_enabled": False,
        "execution_scope": "SIMULATION",
        "optimization_gate": "BLOCKED_DATA_ACCESS",
    }


def export_session_state(session: InteractiveSession) -> dict[str, Any]:
    engine = session.engine
    if engine.policy is not None:
        raise ValueError("simulation_session_policy_not_serializable")
    return {
        "lane": deepcopy(session.lane),
        "config": {
            "strategy": engine.strategy,
            "order_transport_policy": engine.order_transport_policy,
            "include_backhaul": engine.include_backhaul,
            "cost_mode": engine.cost_mode,
            "min_utilization_h": engine.min_utilization_h,
            "dispatch_utilization": engine.dispatch_utilization,
            "density_delta": engine.density_delta,
            "max_delay_days": engine.max_delay_days,
            "deep_check": engine.deep_check,
            "allocator": engine.allocator,
            "ortools_time_limit_s": engine.ortools_time_limit_s,
            "time_budget_seconds": engine.time_budget_seconds,
            "work_dir": str(engine.work_dir) if engine.work_dir else None,
            "density_decode_delta": engine.density_decode_delta,
            "business_contract": deepcopy(engine.business_contract),
            "day_start_hour": session.day_start_hour,
            "day_end_hour": session.day_end_hour,
            "auto_commit": session.auto_commit,
            **({"layout_refinement_enabled": True} if engine.layout_refinement_enabled else {}),
        },
        "runtime": {
            "day": session.day,
            "hour": session.hour,
            "batch_seq": session._batch_seq,
            "dispatch_seq": engine._dispatch_seq,
            "orders": encode_order_money_amounts(session.pool.orders),
            "vehicle_availability": deepcopy(engine.vehicle_availability),
            "decision_log": deepcopy(session.decision_log),
            "dispatches": deepcopy(session.dispatches),
        },
    }


def restore_order_money_amounts(value: Mapping[str, Any]) -> dict[str, Any]:
    orders = deepcopy(dict(value))
    for order_id, order in orders.items():
        if not isinstance(order, Mapping):
            raise ValueError(f"simulation_session_order_invalid:{order_id}")
        restored = dict(order)
        for field in _ORDER_MONEY_FIELDS:
            raw = restored.get(field)
            if raw is None or isinstance(raw, MoneyAmount):
                continue
            if not isinstance(raw, Mapping):
                raise ValueError(f"simulation_session_order_money_invalid:{order_id}:{field}")
            try:
                restored[field] = MoneyAmount(
                    status=raw.get("status"),
                    amount_yuan=raw.get("amount_yuan"),
                    evidence_sha256=raw.get("evidence_sha256"),
                )
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"simulation_session_order_money_invalid:{order_id}:{field}"
                ) from exc
        orders[str(order_id)] = restored
    return orders


def restore_session_state(value: Mapping[str, Any]) -> InteractiveSession:
    lane = deepcopy(dict(value.get("lane") or {}))
    config = dict(value.get("config") or {})
    runtime = dict(value.get("runtime") or {})
    if not lane.get("vehicle_types") or "rate_table" not in lane:
        raise ValueError("simulation_session_lane_invalid")
    session = InteractiveSession(
        lane,
        strategy=str(config.get("strategy") or "S1"),
        order_transport_policy=config.get("order_transport_policy", "LEGACY_SPLIT_RESEARCH_V1"),
        include_backhaul=bool(config.get("include_backhaul", False)),
        cost_mode=str(config.get("cost_mode") or "quote"),
        min_utilization_h=float(config.get("min_utilization_h") or 0.0),
        dispatch_utilization=float(config.get("dispatch_utilization") or 0.0),
        allocator=str(config.get("allocator") or "greedy"),
        deep_check=str(config.get("deep_check") or "capacity_only"),
        work_dir=(Path(config["work_dir"]) if config.get("work_dir") else None),
        day_start_hour=float(
            7.0 if config.get("day_start_hour") is None else config["day_start_hour"]
        ),
        day_end_hour=float(config.get("day_end_hour") or 18.0),
        business_contract=deepcopy(config.get("business_contract")),
        auto_commit=bool(config.get("auto_commit", False)),
        layout_refinement_enabled=config.get("layout_refinement_enabled", False),
    )
    engine = session.engine
    engine.density_delta = config.get("density_delta")
    engine.max_delay_days = int(config.get("max_delay_days") or engine.max_delay_days)
    engine.ortools_time_limit_s = float(
        config.get("ortools_time_limit_s") or engine.ortools_time_limit_s
    )
    engine.time_budget_seconds = float(
        config.get("time_budget_seconds") or engine.time_budget_seconds
    )
    engine.density_decode_delta = config.get("density_decode_delta")
    session.day = int(runtime.get("day") or 1)
    session.hour = float(session.day_start_hour if runtime.get("hour") is None else runtime["hour"])
    session._batch_seq = int(runtime.get("batch_seq") or 0)
    engine._dispatch_seq = int(runtime.get("dispatch_seq") or 0)
    session.pool.orders = restore_order_money_amounts(runtime.get("orders") or {})
    availability = runtime.get("vehicle_availability")
    engine.vehicle_availability = (
        None
        if availability is None
        else {str(key): int(amount) for key, amount in dict(availability).items()}
    )
    engine._refresh_options()
    session.decision_log = deepcopy(list(runtime.get("decision_log") or []))
    session.dispatches = deepcopy(list(runtime.get("dispatches") or []))
    return session


def load_event_from_dict(value: Mapping[str, Any]) -> LoadEvent:
    return LoadEvent(
        event_id=str(value.get("event_id") or ""),
        vehicle_id=str(value.get("vehicle_id") or ""),
        event_type=LoadEventType(str(value.get("event_type") or "").upper()),
        occurred_at=datetime.fromisoformat(str(value.get("occurred_at") or "")),
        expected_version=int(value.get("expected_version") or 0),
        payload=deepcopy(dict(value.get("payload") or {})),
        sequence=int(value.get("sequence") or 0),
        previous_event_sha256=str(value.get("previous_event_sha256") or ""),
        event_sha256=str(value.get("event_sha256") or ""),
    )


def _validate_v2_body(body: Mapping[str, Any]) -> None:
    if set(body) != _STATE_FIELDS:
        raise ValueError("simulation_state_fields_invalid")
    session = body.get("session")
    if not isinstance(session, Mapping) or set(session) != _SESSION_FIELDS:
        raise ValueError("simulation_session_fields_invalid")
    tasks = body.get("tasks")
    if not isinstance(tasks, list):
        raise ValueError("simulation_task_fields_invalid")
    for task in tasks:
        if not isinstance(task, Mapping):
            raise ValueError("simulation_task_fields_invalid")
        fields = set(task)
        allowed_fields = {
            _TASK_FIELDS,
            _TASK_FIELDS | _TASK_DECISION_FIELDS,
            _TASK_FIELDS | _TASK_DECISION_FIELDS | _TASK_ADVICE_FIELDS,
        }
        if fields not in allowed_fields | {
            allowed | _TASK_AUDIT_FIELDS for allowed in allowed_fields
        }:
            raise ValueError("simulation_task_fields_invalid")
        if "audit_context" in task:
            rolling_config = body.get("rolling_dispatch_config") or {}
            normalize_automatic_audit_context(
                task["audit_context"],
                optimization_gate=rolling_config.get("optimization_gate"),
            )
    idempotency = body.get("idempotency")
    if not isinstance(idempotency, list) or any(
        not isinstance(item, Mapping) or set(item) != _IDEMPOTENCY_FIELDS for item in idempotency
    ):
        raise ValueError("simulation_idempotency_fields_invalid")


def verified_state_body(value: Mapping[str, Any]) -> dict[str, Any]:
    body = deepcopy(dict(value))
    state_sha256 = str(body.pop("state_sha256", ""))
    version = body.get("contract_version")
    if version not in {
        LEGACY_SIMULATION_STATE_VERSION,
        PREVIOUS_SIMULATION_STATE_VERSION,
        SIMULATION_STATE_VERSION,
    }:
        raise ValueError("simulation_state_contract_invalid")
    if canonical_sha256(body) != state_sha256:
        raise ValueError("simulation_state_hash_mismatch")
    if version == LEGACY_SIMULATION_STATE_VERSION:
        body["dispatch_decision"] = empty_dispatch_decision_state()
        body["rolling_dispatch_config"] = disabled_rolling_dispatch_config()
    # Backward-compatible migration for v3 states created before reservation release.
    if "released_reserved_cargo_ids" not in body:
        body["released_reserved_cargo_ids"] = []
    if version in {
        LEGACY_SIMULATION_STATE_VERSION,
        PREVIOUS_SIMULATION_STATE_VERSION,
    }:
        body["contract_version"] = SIMULATION_STATE_VERSION
        for task in body.get("tasks") or ():
            task["decision_package"] = None
            task["decision_package_sha256"] = None
            task["decision_package_status"] = "NOT_BOUND"
            task["decision_package_error"] = None
    _validate_v2_body(body)
    return body


def signed_state(body: Mapping[str, Any]) -> dict[str, Any]:
    value = deepcopy(dict(body))
    value["state_sha256"] = canonical_sha256(value)
    return value


__all__ = [
    "LEGACY_SIMULATION_STATE_VERSION",
    "PREVIOUS_SIMULATION_STATE_VERSION",
    "SIMULATION_STATE_VERSION",
    "disabled_rolling_dispatch_config",
    "encode_order_money_amounts",
    "empty_dispatch_decision_state",
    "export_session_state",
    "load_event_from_dict",
    "restore_order_money_amounts",
    "restore_session_state",
    "signed_state",
    "verified_state_body",
]
