"""Deterministic metrics and final-summary projection for simulation runs."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime
from typing import Any, Iterable, Mapping

from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.domain.warehouse_events import WarehouseEvent, WarehouseEventType

from .yard_runtime import LANE_BAYS


REPORT_CONTRACT_VERSION = "loadagent-simulation-report-v1"

_AUTOMATION_SCENARIOS = (
    ("conservative", 0.5, 30.0),
    ("nominal", 1.0, 40.0),
    ("optimistic", 1.5, 50.0),
)


def _date(value: str) -> str:
    return datetime.fromisoformat(value).date().isoformat()


def _profit_summary(decisions: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    dispatch_decisions = [
        row for row in decisions if row.get("recommended_action") == "DISPATCH_NOW"
    ]
    determinate = [
        row
        for row in dispatch_decisions
        if row.get("cost_completeness") == "COMPLETE"
        and all(
            row.get(field) is not None
            for field in (
                "contribution_profit_p10_yuan",
                "contribution_profit_p50_yuan",
                "contribution_profit_p90_yuan",
            )
        )
    ]
    indeterminate_count = len(dispatch_decisions) - len(determinate)
    labels = sorted(
        {
            str(row.get("economic_evidence_label") or "").strip()
            for row in determinate
            if str(row.get("economic_evidence_label") or "").strip()
        }
    )
    evidence_label = (
        labels[0]
        if len(labels) == 1
        else "MIXED_NON_ENTERPRISE_EVIDENCE"
        if labels
        else "NOT_AVAILABLE"
    )
    if indeterminate_count:
        status = "PROFIT_NOT_DETERMINABLE"
        p10 = p50 = p90 = None
    elif determinate:
        status = "DETERMINATE"
        p10 = round(sum(float(row["contribution_profit_p10_yuan"]) for row in determinate), 2)
        p50 = round(sum(float(row["contribution_profit_p50_yuan"]) for row in determinate), 2)
        p90 = round(sum(float(row["contribution_profit_p90_yuan"]) for row in determinate), 2)
    else:
        status = "NOT_EVALUATED"
        p10 = p50 = p90 = None
    return {
        "status": status,
        "currency": "CNY",
        "p10_yuan": p10,
        "p50_yuan": p50,
        "p90_yuan": p90,
        "included_decision_count": len(determinate),
        "indeterminate_dispatch_decision_count": indeterminate_count,
        "evidence_label": evidence_label,
    }


def build_simulation_report(
    *,
    snapshot: Mapping[str, Any],
    events: Iterable[WarehouseEvent],
    simulation_run_id: str,
) -> dict[str, Any]:
    """Build one hash-addressed report from authoritative runtime facts."""
    source_events = tuple(events)
    orders = tuple(snapshot.get("orders") or ())
    cargo = tuple(snapshot.get("current_cargo") or ())
    dispatches = tuple(snapshot.get("dispatches") or ())
    decisions = tuple(snapshot.get("decisions") or ())
    issues = tuple(snapshot.get("issues") or ())
    yard = snapshot.get("yard") or {}
    vehicles = tuple(yard.get("vehicles") or ())

    order_by_id = {str(row["order_id"]): row for row in orders}
    cargo_by_id = {str(row["cargo_id"]): row for row in cargo}
    event_by_id = {event.event_id: event for event in source_events}

    def event_lane(event: WarehouseEvent) -> str:
        lane = str(event.payload.get("lane") or "").strip()
        if lane:
            return lane
        order_id = str(event.payload.get("order_id") or event.entity_id).strip()
        order = order_by_id.get(order_id) or {}
        return str(order.get("lane") or order.get("destination") or "").strip()

    def decision_lane(decision: Mapping[str, Any]) -> str:
        event = event_by_id.get(str(decision.get("trigger_event_id") or ""))
        return event_lane(event) if event is not None else ""

    dispatch_lane: dict[str, str] = {}
    for dispatch in dispatches:
        cargo_ids = tuple(dispatch.get("loaded_cargo_ids") or ())
        lanes = {
            str(cargo_by_id[cargo_id].get("lane_name") or "").strip()
            for cargo_id in cargo_ids
            if cargo_id in cargo_by_id
        }
        dispatch_lane[str(dispatch.get("dispatch_id") or "")] = (
            next(iter(lanes)) if len(lanes) == 1 else ""
        )

    order_events = tuple(
        event for event in source_events if event.event_type is WarehouseEventType.ORDER_ARRIVED
    )
    vehicle_events = tuple(
        event for event in source_events if event.event_type is WarehouseEventType.VEHICLE_AVAILABLE
    )
    planned_cargo_count = sum(int(event.payload.get("quantity") or 0) for event in order_events)
    dispatched_cargo_ids = [
        str(cargo_id)
        for dispatch in dispatches
        for cargo_id in tuple(dispatch.get("loaded_cargo_ids") or ())
    ]
    dispatch_ids = [str(row.get("dispatch_id") or "") for row in dispatches]
    conservation_ok = all(
        (
            int(snapshot.get("processed_event_count") or 0) == len(source_events),
            len(order_events) == len(orders),
            planned_cargo_count == len(cargo),
            len(dispatched_cargo_ids) == len(set(dispatched_cargo_ids)),
            set(dispatched_cargo_ids).issubset(cargo_by_id),
            len(vehicle_events) == len(vehicles),
            len(dispatch_ids) == len(set(dispatch_ids)),
            int(snapshot.get("external_writeback_count") or 0) == 0,
        )
    )
    conservation = {
        "status": "PASS" if conservation_ok else "FAIL",
        "processed_event_count": int(snapshot.get("processed_event_count") or 0),
        "source_event_count": len(source_events),
        "arrived_order_count": len(order_events),
        "runtime_order_count": len(orders),
        "planned_physical_cargo_count": planned_cargo_count,
        "runtime_physical_cargo_count": len(cargo),
        "dispatched_physical_cargo_count": len(dispatched_cargo_ids),
        "unique_dispatched_physical_cargo_count": len(set(dispatched_cargo_ids)),
        "arrived_vehicle_count": len(vehicle_events),
        "runtime_vehicle_count": len(vehicles),
        "dispatch_count": len(dispatches),
        "unique_dispatch_count": len(set(dispatch_ids)),
        "external_writeback_count": int(snapshot.get("external_writeback_count") or 0),
    }

    dates = sorted({event.simulated_at.date().isoformat() for event in source_events})
    daily_metrics = []
    for day in dates:
        day_decisions = [row for row in decisions if _date(str(row["decision_at"])) == day]
        day_dispatches = [row for row in dispatches if _date(str(row["dispatched_at"])) == day]
        day_profit = _profit_summary(day_decisions)
        daily_metrics.append(
            {
                "date": day,
                "arrived_order_count": sum(
                    event.simulated_at.date().isoformat() == day for event in order_events
                ),
                "arrived_vehicle_count": sum(
                    event.simulated_at.date().isoformat() == day for event in vehicle_events
                ),
                "decision_count": len(day_decisions),
                "dispatch_now_count": sum(
                    row.get("recommended_action") == "DISPATCH_NOW" for row in day_decisions
                ),
                "wait_count": sum(row.get("recommended_action") == "WAIT" for row in day_decisions),
                "dispatch_count": len(day_dispatches),
                "dispatched_physical_cargo_count": sum(
                    len(tuple(row.get("loaded_cargo_ids") or ())) for row in day_dispatches
                ),
                "contribution_profit_p50_yuan": day_profit["p50_yuan"],
                "issue_count": sum(
                    _date(str(row.get("next_decision_at") or row.get("simulated_at"))) == day
                    for row in issues
                    if row.get("next_decision_at") or row.get("simulated_at")
                ),
            }
        )

    lane_metrics = []
    for bay_id, lane_id, lane_name in LANE_BAYS:
        lane_decisions = [row for row in decisions if decision_lane(row) == lane_name]
        lane_dispatches = [
            row
            for row in dispatches
            if dispatch_lane.get(str(row.get("dispatch_id") or "")) == lane_name
        ]
        lane_profit = _profit_summary(lane_decisions)
        lane_metrics.append(
            {
                "bay_id": bay_id,
                "lane_id": lane_id,
                "lane_name": lane_name,
                "arrived_order_count": sum(
                    event_lane(event) == lane_name for event in order_events
                ),
                "arrived_vehicle_count": sum(
                    event_lane(event) == lane_name for event in vehicle_events
                ),
                "decision_count": len(lane_decisions),
                "dispatch_now_count": sum(
                    row.get("recommended_action") == "DISPATCH_NOW" for row in lane_decisions
                ),
                "wait_count": sum(
                    row.get("recommended_action") == "WAIT" for row in lane_decisions
                ),
                "dispatch_count": len(lane_dispatches),
                "dispatched_physical_cargo_count": sum(
                    len(tuple(row.get("loaded_cargo_ids") or ())) for row in lane_dispatches
                ),
                "contribution_profit_p50_yuan": lane_profit["p50_yuan"],
            }
        )

    automation_scenarios = []
    for name, avoided_hours, hourly_cost in _AUTOMATION_SCENARIOS:
        automation_scenarios.append(
            {
                "scenario": name,
                "avoided_labor_hours_per_dispatch": avoided_hours,
                "labor_cost_yuan_per_hour": hourly_cost,
                "dispatch_count": len(dispatches),
                "potential_gross_savings_yuan": round(
                    len(dispatches) * avoided_hours * hourly_cost, 2
                ),
            }
        )

    decision_distribution = Counter(
        str(row.get("recommended_action") or "UNKNOWN") for row in decisions
    )
    issue_distribution = Counter(str(row.get("classification") or "UNKNOWN") for row in issues)
    body = {
        "contract_version": REPORT_CONTRACT_VERSION,
        "simulation_run_id": str(simulation_run_id).strip(),
        "run_status": snapshot.get("status"),
        "daily_metrics": daily_metrics,
        "lane_metrics": lane_metrics,
        "decision_distribution": dict(sorted(decision_distribution.items())),
        "operating_contribution_profit": _profit_summary(decisions),
        "mechanical_automation_potential_savings": {
            "status": "BLOCKED_DATA_ACCESS",
            "evidence_label": "PROVISIONAL_ASSUMPTION",
            "scope": "POTENTIAL_GROSS_LABOR_COST_AVOIDANCE_ONLY",
            "included_in_operating_contribution_profit": False,
            "scenarios": automation_scenarios,
        },
        "conservation": conservation,
        "vehicle_type_usage": dict(
            sorted(Counter(str(row.get("vehicle_type") or "UNKNOWN") for row in vehicles).items())
        ),
        "cargo_status_distribution": dict(
            sorted(Counter(str(row.get("status") or "UNKNOWN") for row in cargo).items())
        ),
        "issue_ledger": {
            "total_count": len(issues),
            "by_classification": dict(sorted(issue_distribution.items())),
            "items": deepcopy(list(issues)),
        },
        "product_label": "RESEARCH_PROTOTYPE",
        "execution_scope": "SIMULATION",
        "external_writeback_count": 0,
        "release_status": "NO_GO_PRODUCTION_AUTOMATION",
        "production_release_allowed": False,
    }
    outcome_body = {key: value for key, value in body.items() if key != "simulation_run_id"}
    body_with_outcome = {
        **body,
        "outcome_sha256": canonical_sha256(outcome_body),
    }
    return {
        **body_with_outcome,
        "report_sha256": canonical_sha256(body_with_outcome),
    }


__all__ = ["REPORT_CONTRACT_VERSION", "build_simulation_report"]
