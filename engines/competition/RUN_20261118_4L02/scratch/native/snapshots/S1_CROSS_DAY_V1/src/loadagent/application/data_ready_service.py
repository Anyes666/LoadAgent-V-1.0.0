"""Read-only orchestration for the data-ready decision foundation."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from src.loadagent.application.dispatch.solver_router import route_solver
from src.loadagent.domain.loading_state import LoadEvent, replay_load_events
from src.loadagent.domain.operational_contracts import (
    CostRecord,
    OrderRecord,
    VehicleAvailabilityRecord,
    VehicleRecord,
    audit_operational_data,
    canonical_sha256,
)
from src.loadagent.domain.runtime_guardrails import DataReadyRuntimeConfig
from src.loadagent.domain.safe_candidates import select_safe_top3


DATA_READY_SERVICE_VERSION = "loadagent-data-ready-service-v1"


class DataReadyDecisionService:
    """Compose foundation contracts without invoking or replacing a solver."""

    def __init__(self, config: Mapping[str, Any] | None = None) -> None:
        self.runtime = DataReadyRuntimeConfig.from_mapping(config)

    def evaluate_shadow_batch(
        self,
        *,
        orders: Sequence[OrderRecord | Mapping[str, Any]],
        cargo_items: Sequence[Mapping[str, Any] | Any],
        vehicles: Sequence[VehicleRecord | Mapping[str, Any]],
        availability: Sequence[VehicleAvailabilityRecord | Mapping[str, Any]] = (),
        costs: Sequence[CostRecord | Mapping[str, Any]] = (),
        required_cost_types: Sequence[str] = (),
        load_events: Sequence[LoadEvent] = (),
        candidates: Sequence[Mapping[str, Any]] = (),
        solver_capabilities: Mapping[str, bool] | None = None,
    ) -> dict[str, Any]:
        runtime_status = self.runtime.status()
        if not self.runtime.enabled:
            body = {
                "contract_version": DATA_READY_SERVICE_VERSION,
                "status": "FEATURE_DISABLED",
                "runtime": runtime_status,
                "solver_invoked": False,
                "production_release_allowed": False,
            }
            return {**body, "envelope_sha256": canonical_sha256(body)}

        audit = audit_operational_data(
            orders=orders,
            cargo_items=cargo_items,
            vehicles=vehicles,
            availability=availability,
            costs=costs,
            required_cost_types=required_cost_types,
        )
        load_snapshot = replay_load_events(load_events)
        route = route_solver(cargo_items, capabilities=solver_capabilities)
        selection = None
        if audit["status"] == "READY_FOR_SHADOW":
            selection = select_safe_top3(candidates, load_snapshot=load_snapshot)
        if audit["status"] != "READY_FOR_SHADOW":
            status = "BLOCKED_DATA_CONTRACT"
        elif route["manual_review_required"]:
            status = "MANUAL_LOAD_REVIEW"
        elif selection and selection["status"] == "SAFE_CANDIDATES_AVAILABLE":
            status = "SHADOW_CANDIDATES_AVAILABLE"
        else:
            status = "SHADOW_NO_SAFE_CANDIDATE"
        body = {
            "contract_version": DATA_READY_SERVICE_VERSION,
            "status": status,
            "runtime": runtime_status,
            "data_audit": audit,
            "load_snapshot": load_snapshot.to_dict(),
            "solver_route": route,
            "candidate_selection": selection,
            "solver_invoked": False,
            "writeback_attempted": False,
            "optimization_status": "BLOCKED_DATA_ACCESS",
            "production_release_allowed": False,
        }
        return {**body, "envelope_sha256": canonical_sha256(body)}

    def writeback(self, *, operation: str, target_system: str, actor_id: str) -> None:
        self.runtime.reject_writeback(
            operation=operation,
            target_system=target_system,
            actor_id=actor_id,
        )


__all__ = ["DATA_READY_SERVICE_VERSION", "DataReadyDecisionService"]
