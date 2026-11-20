"""Build the deterministic V2 synthetic acceptance evidence package."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any

from src.loadagent.domain.loading_state import (
    LoadEventType,
    append_load_event,
    replay_load_events,
)
from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.domain.packing.micro_geometry_oracle import solve_micro_geometry
from src.loadagent.domain.warehouse_events import (
    WarehouseEvent,
    schedule_warehouse_events,
    warehouse_event_stream_sha256,
)

from .synthetic_experiment import run_dimension_sensitivity
from .synthetic_replay import generate_synthetic_replay


ACCEPTANCE_VERSION = "warehouse-simulation-v2-acceptance-v1"
_TZ = timezone(timedelta(hours=8))


def _operator_walkthrough() -> dict[str, Any]:
    events = []
    occurred = datetime(2026, 6, 1, 8, 0, tzinfo=_TZ)
    steps = [
        (LoadEventType.RESERVE, {}),
        (LoadEventType.START_LOADING, {}),
        (
            LoadEventType.LOAD_CARGO,
            {
                "cargo_id": "SYN-CARGO-1",
                "placement": {
                    "resolution": "EXACT",
                    "x_cm": 0.0,
                    "y_cm": 0.0,
                    "z_cm": 0.0,
                    "orientation": 0,
                },
                "handling_method": "FORKLIFT",
            },
        ),
        (LoadEventType.LOCK_CARGO, {"cargo_id": "SYN-CARGO-1"}),
        (
            LoadEventType.REQUEST_REHANDLE,
            {
                "cargo_id": "SYN-CARGO-1",
                "reason": "自动走查：人工调整必须留痕",
            },
        ),
        (LoadEventType.SEAL, {"approved": True, "actor": "synthetic-reviewer"}),
        (
            LoadEventType.DISPATCH,
            {
                "approved": True,
                "actor": "synthetic-dispatcher",
                "execution_scope": "SIMULATION",
            },
        ),
    ]
    for index, (event_type, payload) in enumerate(steps, 1):
        result = append_load_event(
            events,
            event_id=f"WALKTHROUGH-{index}-{event_type.value}",
            vehicle_id="SYN-TRUCK-1",
            event_type=event_type,
            occurred_at=occurred + timedelta(minutes=index - 1),
            expected_version=len(events),
            payload=payload,
        )
        events.append(result.event)
    snapshot = replay_load_events(events, vehicle_id="SYN-TRUCK-1")
    body = {
        "evidence_type": "AUTOMATED_OPERATOR_WORKFLOW_CHECK",
        "status": "PASS",
        "final_state": snapshot.state.value,
        "event_count": len(events),
        "rehandle_request_count": len(snapshot.rehandle_requests),
        "event_chain_head_sha256": snapshot.event_chain_head_sha256,
        "field_operator_signoff": "NOT_RUN",
    }
    return {**body, "evidence_sha256": canonical_sha256(body)}


def _stress_event_stream(count: int = 10_000) -> dict[str, Any]:
    base = datetime(2026, 6, 1, 0, 0, tzinfo=_TZ)
    recorded = datetime(2026, 8, 23, 0, 0, tzinfo=timezone.utc)
    events = [
        WarehouseEvent(
            event_id=f"STRESS-{index:05d}",
            scenario_id="SYNTHETIC-STRESS-V1",
            event_type="TICK",
            entity_type="CLOCK",
            entity_id="CLOCK-1",
            simulated_at=base + timedelta(minutes=index),
            recorded_at=recorded + timedelta(microseconds=index),
            source_sequence=index,
            source="SYNTHETIC",
            actor_role="SYSTEM_SIMULATOR",
            planned_or_actual="NOT_APPLICABLE",
            idempotency_key=f"STRESS-IDEM-{index:05d}",
            causation_id=None,
            correlation_id="SYNTHETIC-STRESS-V1",
            payload={"minute": index},
        )
        for index in range(count)
    ]
    scheduled = schedule_warehouse_events(reversed(events))
    body = {
        "status": "PASS",
        "input_event_count": len(events),
        "scheduled_event_count": len(scheduled),
        "first_event_id": scheduled[0]["event"]["event_id"],
        "last_event_id": scheduled[-1]["event"]["event_id"],
        "event_stream_sha256": warehouse_event_stream_sha256(events),
    }
    return {**body, "evidence_sha256": canonical_sha256(body)}


def build_v2_acceptance_report(
    *,
    seed: int = 20260823,
    orders_per_batch: int = 12,
) -> dict[str, Any]:
    fixture = generate_synthetic_replay(seed=seed, orders_per_batch=orders_per_batch)
    sensitivity = run_dimension_sensitivity(fixture)
    oracle_feasible = solve_micro_geometry(
        [
            {"cargo_id": "A", "length_cm": 60, "width_cm": 100, "height_cm": 100},
            {"cargo_id": "B", "length_cm": 40, "width_cm": 100, "height_cm": 100},
        ],
        {"inner_length_cm": 100, "inner_width_cm": 100, "inner_height_cm": 100},
    )
    oracle_infeasible = solve_micro_geometry(
        [{"cargo_id": "X", "length_cm": 101, "width_cm": 101, "height_cm": 101}],
        {"inner_length_cm": 100, "inner_width_cm": 100, "inner_height_cm": 100},
    )
    claims = [
        {
            "claim": "合成事件流可确定性回放",
            "status": "SUPPORTED_SYNTHETIC",
            "evidence": fixture["manifest"]["events_sha256"],
        },
        {
            "claim": "名称估计尺寸在三种情景下可重复",
            "status": "SUPPORTED_SYNTHETIC",
            "evidence": sensitivity["sensitivity_sha256"],
        },
        {
            "claim": "小规模轴对齐长方体几何可精确判定",
            "status": "SUPPORTED_NARROW_SCOPE",
            "evidence": canonical_sha256([oracle_feasible, oracle_infeasible]),
        },
        {
            "claim": "系统已证明现场安全和企业收益",
            "status": "NOT_SUPPORTED",
            "evidence": "REAL_DATA_AND_FIELD_EXECUTION_NOT_AVAILABLE",
        },
        {
            "claim": "允许生产自动装车或自动发车",
            "status": "NOT_SUPPORTED",
            "evidence": "PRODUCTION_INTEGRATION_AND_SIGNOFF_NOT_RUN",
        },
    ]
    body = {
        "contract_version": ACCEPTANCE_VERSION,
        "generated_from": "DETERMINISTIC_SYNTHETIC_INPUT",
        "product_label": "RESEARCH_PROTOTYPE",
        "evidence_label": "NON_ENTERPRISE_FIXTURE",
        "release_decision": "NO_GO_PRODUCTION_AUTOMATION",
        "pilot_decision": "SYNTHETIC_DEMO_READY_FIELD_PILOT_NOT_READY",
        "fixture_manifest": deepcopy(fixture["manifest"]),
        "dimension_sensitivity": sensitivity,
        "micro_oracle": {
            "feasible_case": oracle_feasible,
            "infeasible_case": oracle_infeasible,
        },
        "stress": _stress_event_stream(),
        "operator_walkthrough": _operator_walkthrough(),
        "claims": claims,
        "field_validation": "NOT_RUN",
        "enterprise_benefit_claim_allowed": False,
        "production_release_allowed": False,
    }
    return {**body, "acceptance_sha256": canonical_sha256(body)}


__all__ = ["ACCEPTANCE_VERSION", "build_v2_acceptance_report"]
