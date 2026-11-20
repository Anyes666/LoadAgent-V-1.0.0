"""Event-driven facade for the full-auto warehouse simulation."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

from src.loadagent.application.dispatch.capacity_revenue_optimizer import (
    CapacityRevenueOptimizer,
    VOLUME_SCALE,
    WEIGHT_SCALE,
)
from src.loadagent.application.dispatch.contracts import load_lane_fixture
from src.loadagent.application.dispatch.forecasting import (
    HistoricalQuantileForecastProvider,
)
from src.loadagent.application.dispatch.interactive import InteractiveSession
from src.loadagent.application.dispatch.rolling_advisor import (
    CURRENT_SELECTION_POLICY,
    RollingDispatchAdvisor,
)
from src.loadagent.domain.dispatch_economics import evaluate_contribution_profit
from src.loadagent.domain.operational_contracts import (
    MoneyAmount,
    ValueStatus,
    canonical_sha256,
    canonical_sha256_validated_json,
)
from src.loadagent.domain.recourse_contracts import DispatchEconomicsScenario
from src.loadagent.domain.warehouse_events import (
    WarehouseEvent,
    WarehouseEventType,
    schedule_warehouse_events,
    warehouse_event_stream_sha256,
)

from .coordinator import SimulationCoordinator
from .decision_snapshot_adapter import capture_simulation_decision_snapshot
from .order_geometry_contract import validate_simulation_order_geometry
from .planning_adapter import (
    SimulationCurrentAllocationValidator,
    SimulationPlanningAdapter,
)
from .state_codec import encode_order_money_amounts, restore_order_money_amounts
from .yard_runtime import LANE_BAYS, SevenLaneYardRuntime


_VEHICLE_PROFILES = {
    row["vehicle_type_id"]: {
        "volume_m3": float(row["volume_m3"]),
        "max_weight_kg": float(row["max_weight_kg"]),
    }
    for row in load_lane_fixture()["vehicle_types"]
}
_LANE_IDS = {lane_name: lane_id for _, lane_id, lane_name in LANE_BAYS}
_EXPLICIT_CURRENT_COST_FIELDS = (
    "cargo_and_vehicle_waiting_cost",
    "delay_and_breach_cost",
    "temporary_vehicle_cost",
    "loading_and_rehandling_cost",
    "terminal_backlog_cost",
)
FULL_AUTO_ALGORITHM_VERSION = "full-auto-v3-profit-shortlist"
FULL_AUTO_RUNTIME_STATE_VERSION = "loadagent-full-auto-runtime-state-v4"
_LEGACY_FULL_AUTO_RUNTIME_STATE_VERSIONS = frozenset(
    {
        "loadagent-full-auto-runtime-state-v3",
    }
)
FULL_AUTO_ORDER_CONTRACT_VERSION = 1
# Synthetic evidence is a simulation precondition, never a production release.
_SIMULATED_SAFETY_CONDITIONS = {
    "support_status": "adequate",
    "packaging_status": "adequate",
    "load_bearing_status": "adequate",
    "hazardous_status": "non_hazardous",
}


def _simulated_order_safety_gate(order: Mapping[str, Any]) -> tuple[str | None, tuple[str, ...]]:
    """Classify only stated operational assumptions; never infer them from a name."""
    missing, failed = [], []
    for field, expected in _SIMULATED_SAFETY_CONDITIONS.items():
        actual = str(order.get(field) or "").strip().lower()
        if field == "hazardous_status" and actual == "hazardous":
            continue  # Requires an explicit special-handling review below.
        if field != "hazardous_status" and actual == "inadequate":
            failed.append(field)
        elif actual != expected:
            missing.append(field)
    if str(order.get("category") or "").strip().lower() in {"hazardous", "\u5371\u9669\u54c1"}:
        if str(order.get("hazardous_status") or "").strip().lower() == "non_hazardous":
            failed.append("hazardous_status")
    if failed:
        return "SAFETY_CONDITION_FAILED", tuple(sorted(set(failed)))
    if str(order.get("hazardous_status") or "").strip().lower() == "hazardous":
        return "SAFETY_SPECIAL_HANDLING_UNVERIFIED", ("hazardous_status",)
    if str(order.get("safety_evidence_label") or "").strip() != "SYNTHETIC_ASSUMPTION":
        missing.append("safety_evidence_label")
    if missing:
        return "SAFETY_EVIDENCE_UNKNOWN", tuple(sorted(set(missing)))
    return None, ()


FULL_AUTO_CAPACITY_TIME_BUDGET_SECONDS = 2.0
FULL_AUTO_3D_TIME_BUDGET_SECONDS = 30.0
_FULL_AUTO_RUNTIME_STATE_FIELDS = frozenset(
    {
        "contract_version",
        "event_stream_sha256",
        "automatic_dispatch",
        "current_candidate_limit",
        "processed_event_count",
        "current_virtual_time",
        "last_processed_event_id",
        "yard",
        "orders",
        "current_cargo",
        "order_cargo_ids",
        "order_event_sha256",
        "vehicle_event_sha256",
        "dispatches",
        "decisions",
        "issues",
        "fatal_error",
        "registered_vehicle_ids",
        "last_cargo_decision_at",
        "coordinators",
        "coordinator_order_facts",
        "business_state_sha256",
        "order_contract",
    }
)
_LEGACY_FULL_AUTO_RUNTIME_STATE_FIELDS = frozenset(
    field for field in _FULL_AUTO_RUNTIME_STATE_FIELDS if field != "order_contract"
)


def _validate_order_contract(
    contract: Mapping[str, Any],
    orders: Mapping[str, Any],
    cargo: Mapping[str, Any],
    order_cargo_ids: Mapping[str, Any],
) -> None:
    if not isinstance(contract, Mapping) or set(contract) != {
        "version",
        "orders",
        "cargo",
        "order_cargo_ids",
    }:
        raise ValueError("full_auto_runtime_order_contract_invalid")
    if contract.get("version") != FULL_AUTO_ORDER_CONTRACT_VERSION:
        raise ValueError("full_auto_runtime_order_contract_version_invalid")
    for name, values, source in (
        ("orders", contract["orders"], orders),
        ("cargo", contract["cargo"], cargo),
        ("order_cargo_ids", contract["order_cargo_ids"], order_cargo_ids),
    ):
        if not isinstance(values, list) or len(values) != len(set(values)):
            raise ValueError(f"full_auto_runtime_order_contract_{name}_invalid")
        if set(map(str, values)) != set(map(str, source)):
            raise ValueError(f"full_auto_runtime_order_contract_{name}_mismatch")


def _aggregate_selected_cost(snapshot, allocation, field: str) -> MoneyAmount:
    selected = dict(allocation.current_order_quantities)
    total = 0.0
    known_seen = False
    evidence = []
    for order in snapshot.active_orders:
        order_id = str(order.get("order_id") or "")
        selected_quantity = int(selected.get(order_id, 0))
        if selected_quantity <= 0:
            continue
        value = order.get(field)
        if not isinstance(value, MoneyAmount) or value.status is ValueStatus.MISSING:
            return MoneyAmount.missing()
        if value.status is ValueStatus.KNOWN:
            order_quantity = int(order.get("quantity") or 0)
            if order_quantity <= 0:
                return MoneyAmount.missing()
            total += value.arithmetic_value() * selected_quantity / order_quantity
            known_seen = True
            if value.evidence_sha256:
                evidence.append(value.evidence_sha256)
    if not known_seen:
        return MoneyAmount(
            ValueStatus.NOT_APPLICABLE,
            None,
            canonical_sha256(
                {
                    "rule": "full-auto-current-cost-not-applicable-v1",
                    "field": field,
                    "selected_order_ids": sorted(selected),
                }
            ),
        )
    return MoneyAmount.known(
        round(total, 2),
        canonical_sha256({"field": field, "evidence": sorted(evidence)}),
    )


def _explicit_current_economics_evaluator(
    *,
    snapshot,
    branch,
    horizon_minutes,
    quantile_label,
    forecast_scenario,
    forecast_constraints,
    vehicle_scenario,
    capacity_result_sha256,
    allocation,
):
    evidence = allocation.allocation_sha256
    costs = {
        field: (
            _aggregate_selected_cost(snapshot, allocation, field)
            if branch == "NOW_IMMEDIATE"
            else MoneyAmount.missing()
        )
        for field in _EXPLICIT_CURRENT_COST_FIELDS
    }
    profit_result = evaluate_contribution_profit(
        revenue=MoneyAmount.known(
            round(
                allocation.revenue_yuan + allocation.backhaul_expected_revenue_yuan,
                2,
            ),
            evidence,
        ),
        vehicle_cost=MoneyAmount.known(
            round(
                allocation.vehicle_cost_yuan + allocation.incremental_return_cost_yuan,
                2,
            ),
            evidence,
        ),
        attributable_exception_cost=MoneyAmount.known(
            allocation.attributable_order_cost_yuan,
            evidence,
        ),
        **costs,
    )
    return DispatchEconomicsScenario.create(
        branch=branch,
        horizon_minutes=horizon_minutes,
        quantile_label=quantile_label,
        source_snapshot_sha256=snapshot.snapshot_sha256,
        forecast_scenario_sha256=(
            None if forecast_scenario is None else forecast_scenario.forecast_scenario_sha256
        ),
        forecast_cargo_constraints_sha256=(
            None if forecast_constraints is None else forecast_constraints.constraint_set_sha256
        ),
        vehicle_scenario_sha256=(
            None if vehicle_scenario is None else vehicle_scenario.vehicle_scenario_sha256
        ),
        capacity_result_sha256=capacity_result_sha256,
        allocation_sha256=allocation.allocation_sha256,
        profit_result=profit_result,
    )


def full_auto_run_config(current_candidate_limit: int = 1) -> dict[str, Any]:
    """Return the effective policy shared by UI, CLI, recovery and diagnostics."""
    if (
        isinstance(current_candidate_limit, bool)
        or not isinstance(current_candidate_limit, int)
        or not 1 <= current_candidate_limit <= 3
    ):
        raise ValueError("current_candidate_limit_between_one_and_three_required")
    return {
        "automatic_dispatch": True,
        "current_candidate_limit": current_candidate_limit,
        "capacity_volume_scale": VOLUME_SCALE,
        "capacity_weight_scale": WEIGHT_SCALE,
        "geometry_time_budget_seconds": FULL_AUTO_3D_TIME_BUDGET_SECONDS,
        "execution_scope": "SIMULATION",
        "external_writeback_count": 0,
        "solver_config": {
            "minimum_actionable_gain_yuan": 0.0,
            "sla_breach_probability_limit": 0.02,
            "minimum_vehicle_availability_probability": 0.8,
            "heartbeat_minutes": 15,
            "top_k": current_candidate_limit,
            "capacity_profit_upper_bound": True,
            "candidate_diversity": "ORDER_VEHICLE",
            "current_selection_policy": CURRENT_SELECTION_POLICY,
            "time_budget_seconds": FULL_AUTO_CAPACITY_TIME_BUDGET_SECONDS,
        },
    }


class FullAutoSimulationRuntime:
    """Advance authoritative business time one normalized event at a time."""

    def __init__(
        self,
        events: Iterable[WarehouseEvent],
        *,
        automatic_dispatch: bool = False,
        current_candidate_limit: int = 1,
    ) -> None:
        self._current_candidate_limit = full_auto_run_config(current_candidate_limit)[
            "current_candidate_limit"
        ]
        by_id = {event.event_id: event for event in events}
        scheduled = schedule_warehouse_events(by_id.values())
        self._events = tuple(by_id[row["event"]["event_id"]] for row in scheduled)
        self._simulation_start_date = self._events[0].simulated_at.date() if self._events else None
        self._yard = SevenLaneYardRuntime()
        self._orders: dict[str, dict[str, Any]] = {}
        self._active_order_ids_by_lane: dict[str, set[str]] = {}
        self._cargo: dict[str, dict[str, Any]] = {}
        self._order_cargo_ids: dict[str, tuple[str, ...]] = {}
        self._order_event_sha256: dict[str, str] = {}
        self._vehicle_event_sha256: dict[str, str] = {}
        self._dispatches: list[dict[str, Any]] = []
        self._decisions: list[dict[str, Any]] = []
        self._issues: list[dict[str, Any]] = []
        self._fatal_error: dict[str, Any] | None = None
        self._automatic_dispatch = bool(automatic_dispatch)
        self._coordinators: dict[str, SimulationCoordinator] = {}
        self._coordinator_order_facts: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
        self._registered_vehicle_ids: set[str] = set()
        self._cursor = 0
        self._current_virtual_time: str | None = None
        self._active_decision_time: datetime | None = None
        self._last_processed_event_id: str | None = None
        self._last_cargo_decision_at: dict[str, datetime] = {}
        self._operation_sources: list[dict[str, Any]] = []
        self._planned_lane_by_entity = {
            str(event.entity_id): str(
                event.payload.get("lane") or event.payload.get("destination") or ""
            ).strip()
            for event in self._events
            if event.event_type.value in {"ORDER_ARRIVED", "VEHICLE_AVAILABLE"}
        }
        # Same-time heavy triggers are coalesced.  Precompute the final trigger
        # per (business timestamp, lane) so each event can check it in O(1)
        # instead of rescanning the remaining event stream.
        self._last_heavy_trigger_positions: dict[tuple[datetime, str], int] = {}
        seen_heavy_keys: set[tuple[datetime, str]] = set()
        for position in range(len(self._events) - 1, -1, -1):
            event = self._events[position]
            if event.event_type not in {
                WarehouseEventType.CARGO_READY,
                WarehouseEventType.VEHICLE_AVAILABLE,
            }:
                continue
            lane_name = str(
                event.payload.get("lane")
                or event.payload.get("destination")
                or self._planned_lane_by_entity.get(str(event.entity_id))
                or ""
            ).strip()
            key = (event.simulated_at, lane_name)
            if key not in seen_heavy_keys:
                self._last_heavy_trigger_positions[key] = position
                seen_heavy_keys.add(key)

    def advance_to_next_event(self) -> dict[str, Any]:
        if self._fatal_error is None:
            try:
                self._process_next_event()
            except Exception as exc:
                self._record_integrity_fatal(exc)
        return self.snapshot()

    def advance_event_boundary(self) -> dict[str, Any]:
        decision_offset = len(self._decisions)
        issue_offset = len(self._issues)
        dispatch_offset = len(self._dispatches)
        if self._fatal_error is None:
            try:
                self._process_next_event()
            except Exception as exc:
                self._record_integrity_fatal(exc)
        body = self._snapshot_body(copy_values=False)
        current_cargo = body["current_cargo"]
        yard = body["yard"]
        return {
            "status": body["status"],
            "current_virtual_time": body["current_virtual_time"],
            "last_processed_event_id": body["last_processed_event_id"],
            "processed_event_count": body["processed_event_count"],
            "state_sha256": canonical_sha256_validated_json(body),
            "decisions": deepcopy(self._decisions[decision_offset:]),
            "issues": deepcopy(self._issues[issue_offset:]),
            "dispatches": deepcopy(self._dispatches[dispatch_offset:]),
            "operation_sources": deepcopy(self._operation_sources),
            "warehouse_summary": {
                "warehouse_cargo": sum(row.get("status") != "DISPATCHED" for row in current_cargo),
                "arrived_vehicles": len(yard["vehicles"]),
                "on_site_vehicles": sum(
                    row.get("status") in {"AT_BAY", "QUEUED", "WAITING"} for row in yard["vehicles"]
                ),
                "dispatched_vehicles": sum(
                    row.get("status") == "DISPATCHED" for row in yard["vehicles"]
                ),
            },
            "current_cargo_preview": deepcopy(
                [row for row in current_cargo if row.get("status") != "DISPATCHED"][:500]
            ),
            "yard": deepcopy(yard),
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
        }

    def next_event_summary(self) -> dict[str, Any] | None:
        """Describe the next boundary without advancing authoritative time."""
        if self._cursor >= len(self._events) or self._fatal_error is not None:
            return None
        event = self._events[self._cursor]
        return {
            "event_number": self._cursor + 1,
            "event_id": event.event_id,
            "event_type": event.event_type.value,
            "simulated_at": event.simulated_at.isoformat(),
        }

    def run_until_end(self) -> dict[str, Any]:
        while self._cursor < len(self._events) and self._fatal_error is None:
            try:
                self._process_next_event()
            except Exception as exc:
                self._record_integrity_fatal(exc)
        return self.snapshot()

    def _record_integrity_fatal(self, exc: Exception) -> None:
        event = self._events[self._cursor]
        error_code = str(exc).strip() or type(exc).__name__
        body = {
            "classification": "INTEGRITY_FATAL",
            "status": "TERMINATED",
            "event_id": event.event_id,
            "event_sha256": event.event_sha256,
            "simulated_at": event.simulated_at.isoformat(),
            "error_type": type(exc).__name__,
            "error_code": error_code,
            "processed_event_count": self._cursor,
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
        }
        evidence_sha256 = canonical_sha256(body)
        self._fatal_error = {
            **body,
            "failure_evidence_sha256": evidence_sha256,
        }
        self._issues.append(
            {
                "issue_id": f"ISSUE-FATAL-{evidence_sha256[:16]}",
                **self._fatal_error,
                "issue_sha256": evidence_sha256,
            }
        )

    def _record_recoverable_issue(
        self,
        *,
        lane_name: str,
        trigger_event: WarehouseEvent,
        reason_code: str,
        next_decision_at: str | None,
        classification: str = "RECOVERABLE_BUSINESS",
    ) -> None:
        body = {
            "classification": classification,
            "status": "OPEN",
            "lane_name": lane_name,
            "trigger_event_id": trigger_event.event_id,
            "trigger_event_sha256": trigger_event.event_sha256,
            "reason_code": reason_code,
            "next_decision_at": next_decision_at,
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
        }
        issue_sha256 = canonical_sha256(body)
        self._issues.append(
            {
                "issue_id": f"ISSUE-{'SAFETY' if classification == 'RECOVERABLE_SAFETY' else 'BUSINESS'}-{issue_sha256[:16]}",
                **body,
                "issue_sha256": issue_sha256,
            }
        )

    def _process_next_event(self) -> None:
        if self._cursor >= len(self._events):
            return
        self._operation_sources = []
        event = self._events[self._cursor]
        previous_time = self._current_virtual_time
        previous_decision_time = self._active_decision_time
        previous_event_id = self._last_processed_event_id
        self._current_virtual_time = event.simulated_at.isoformat()
        self._active_decision_time = event.simulated_at
        self._last_processed_event_id = event.event_id
        try:
            if event.event_type is WarehouseEventType.VEHICLE_AVAILABLE:
                yard_event_offset = len(self._yard.events())
                self._yard.process_event(event)
                self._capture_yard_operation_sources(yard_event_offset)
                self._vehicle_event_sha256[event.entity_id] = event.event_sha256
                if self._automatic_dispatch:
                    lane_name = str(event.payload.get("lane") or "").strip()
                    self._register_bay_vehicle(lane_name, event.entity_id)
                    if self._should_run_heavy_decision(event, lane_name):
                        self._auto_decide_lane(lane_name, event)
            elif event.event_type is WarehouseEventType.ORDER_ARRIVED:
                self._register_order(event)
            elif event.event_type is WarehouseEventType.CARGO_READY:
                self._release_cargo(event)
                if self._automatic_dispatch:
                    order = self._orders[str(event.payload["order_id"])]
                    lane_name = str(order.get("lane") or order.get("destination") or "").strip()
                    self._register_ready_order(lane_name, event)
                    if self._should_run_heavy_decision(event, lane_name):
                        self._auto_decide_lane(lane_name, event)
                        self._last_cargo_decision_at[lane_name] = event.simulated_at
            else:
                raise ValueError(f"full_auto_event_type_not_supported:{event.event_type.value}")
        except Exception:
            self._current_virtual_time = previous_time
            self._active_decision_time = previous_decision_time
            self._last_processed_event_id = previous_event_id
            raise
        self._cursor += 1

    def _event_lane(self, event: WarehouseEvent) -> str:
        return str(
            event.payload.get("lane")
            or event.payload.get("destination")
            or self._planned_lane_by_entity.get(str(event.entity_id))
            or ""
        ).strip()

    def _is_last_heavy_trigger_for_lane(
        self,
        event: WarehouseEvent,
        lane_name: str,
    ) -> bool:
        """Coalesce same-lane, same-time heavy decisions without dropping facts."""
        return (
            self._last_heavy_trigger_positions.get((event.simulated_at, lane_name)) == self._cursor
        )

    def _should_run_heavy_decision(
        self,
        event: WarehouseEvent,
        lane_name: str,
    ) -> bool:
        if not self._is_last_heavy_trigger_for_lane(event, lane_name):
            return False
        if event.event_type is WarehouseEventType.VEHICLE_AVAILABLE:
            return True
        last_decision_at = self._last_cargo_decision_at.get(lane_name)
        if last_decision_at is None:
            return True
        hard_deadline_reached = any(
            datetime.fromisoformat(str(self._orders[order_id]["latest_dispatch_at"]))
            <= event.simulated_at
            for order_id in self._active_order_ids_by_lane.get(lane_name, ())
            if self._orders[order_id].get("latest_dispatch_at")
        )
        return hard_deadline_reached or (
            event.simulated_at - last_decision_at >= timedelta(minutes=15)
        )

    def _decision_time(self) -> datetime:
        if self._active_decision_time is not None:
            return self._active_decision_time
        if self._current_virtual_time is None:
            raise ValueError("full_auto_decision_time_unavailable")
        return datetime.fromisoformat(self._current_virtual_time)

    def _coordinator(self, lane_name: str) -> SimulationCoordinator:
        resolved_lane = str(lane_name or "").strip()
        if resolved_lane not in _LANE_IDS:
            raise ValueError("full_auto_lane_unknown")
        existing = self._coordinators.get(resolved_lane)
        if existing is not None:
            return existing

        lane = deepcopy(load_lane_fixture())
        lane["lane_id"] = _LANE_IDS[resolved_lane]
        lane["destination"] = resolved_lane
        session = InteractiveSession(
            lane,
            strategy="S1",
            dispatch_utilization=0.0,
            min_utilization_h=0.0,
            deep_check="block_space",
            time_budget_seconds=FULL_AUTO_3D_TIME_BUDGET_SECONDS,
            day_start_hour=float(self._decision_time().hour),
            auto_commit=False,
        )

        def vehicle_identities(_session, _reservations):
            capacity = self.build_capacity_input(resolved_lane)
            return tuple(
                (row["vehicle_instance_id"], row["vehicle_type_id"]) for row in capacity["vehicles"]
            )

        planning_adapter = SimulationPlanningAdapter(
            vehicle_identity_provider=vehicle_identities,
        )
        coordinator_holder: dict[str, SimulationCoordinator] = {}

        def snapshot_builder(
            *,
            fact_package,
            proposal_set,
            trigger_event_id,
            trigger_event_type,
            trigger_sequence,
        ):
            snapshot_key = canonical_sha256(
                {
                    "fact_package_sha256": fact_package["fact_package_sha256"],
                    "proposal_selection_sha256": proposal_set.selection_sha256,
                    "trigger_event_id": trigger_event_id,
                    "trigger_event_type": trigger_event_type,
                    "trigger_sequence": trigger_sequence,
                }
            )
            return capture_simulation_decision_snapshot(
                fact_package=fact_package,
                candidate_selection=SimulationCoordinator._candidate_selection(proposal_set),
                snapshot_id=f"SNAP-{snapshot_key[:16]}",
                batch_id=f"BATCH-{snapshot_key[16:32]}",
                trigger_event_id=trigger_event_id,
                trigger_event_type=trigger_event_type,
                trigger_sequence=trigger_sequence,
                available_vehicles=self.build_capacity_input(resolved_lane)["vehicles"],
            )

        advisor = RollingDispatchAdvisor(
            forecast_provider=HistoricalQuantileForecastProvider(min_samples=3),
            capacity_optimizer=CapacityRevenueOptimizer(),
            current_validator=SimulationCurrentAllocationValidator(
                session,
                planning_adapter=planning_adapter,
                reservations_provider=lambda: coordinator_holder["value"].reservations(),
            ),
            economics_version="loadagent-dispatch-economics-v1",
            business_contract_version="full-auto-synthetic-v1",
            solver_config=full_auto_run_config(self._current_candidate_limit)["solver_config"],
            economics_evaluator=_explicit_current_economics_evaluator,
        )
        coordinator = SimulationCoordinator(
            session,
            planning_adapter=planning_adapter,
            rolling_dispatch_config={"enabled": True},
            rolling_dispatch_advisor=advisor,
            decision_snapshot_builder=snapshot_builder,
            dispatch_advice_now_provider=self._decision_time,
            simulation_datetime_provider=self._decision_time,
        )
        coordinator_holder["value"] = coordinator
        self._coordinators[resolved_lane] = coordinator
        return coordinator

    def _sync_event_clock(self, coordinator: SimulationCoordinator) -> None:
        if self._simulation_start_date is None:
            raise ValueError("full_auto_simulation_start_unavailable")
        current = self._decision_time()
        day = (current.date() - self._simulation_start_date).days + 1
        hour = round(
            current.hour
            + current.minute / 60.0
            + current.second / 3600.0
            + current.microsecond / 3_600_000_000.0,
            2,
        )
        result = coordinator.synchronize_event_clock(day, hour)
        if result["status"] not in {"SYNCHRONIZED", "UNCHANGED"}:
            raise RuntimeError("full_auto_event_clock_sync_failed")

    def _register_bay_vehicle(self, lane_name: str, vehicle_id: str) -> None:
        if vehicle_id in self._registered_vehicle_ids:
            return
        vehicle = next(
            (row for row in self._yard.snapshot()["vehicles"] if row["vehicle_id"] == vehicle_id),
            None,
        )
        if vehicle is None or vehicle["status"] != "AT_BAY":
            return
        coordinator = self._coordinator(lane_name)
        self._sync_event_clock(coordinator)
        result = coordinator.register_vehicles(
            vehicle["vehicle_type"],
            1,
            idempotency_key=f"vehicle-arrival:{vehicle_id}",
            actor="full-auto-simulation",
        )
        if result.get("status") != "VEHICLES_REGISTERED":
            raise RuntimeError("full_auto_vehicle_registration_failed")
        self._registered_vehicle_ids.add(vehicle_id)

    def _register_ready_order(self, lane_name: str, event: WarehouseEvent) -> None:
        order_id = str(event.payload["order_id"])
        order = self._orders[order_id]
        if _simulated_order_safety_gate(order)[0] is not None:
            # Keep every piece READY for manual review, outside the planner pool.
            return
        coordinator = self._coordinator(lane_name)
        self._sync_event_clock(coordinator)
        quantity = int(order["quantity"])
        latest_dispatch = datetime.fromisoformat(str(order["latest_dispatch_at"]))
        decision_at = self._decision_time()
        registered = coordinator.register_order_batch(
            [
                {
                    **deepcopy(order),
                    "lane_id": _LANE_IDS[lane_name],
                    "destination": lane_name,
                    "cargo_ids": list(self._order_cargo_ids[order_id]),
                    "freight_currency": float(order["expected_revenue_yuan"]),
                    "unit_revenue": MoneyAmount.known(
                        round(float(order["expected_revenue_yuan"]) / quantity, 2),
                        self._order_event_sha256[order_id],
                    ),
                    "unit_attributable_cost": MoneyAmount.not_applicable(),
                    "allow_split": True,
                    "pooling_group": "GENERAL",
                    "forbidden_vehicle_type_ids": [],
                    "incompatible_order_ids": [],
                    "order_created_at": order["arrived_at"],
                    "cargo_ready_at": event.simulated_at.isoformat(),
                    "must_dispatch_by": order["latest_dispatch_at"],
                    "max_delay_days": max(
                        0,
                        (latest_dispatch.date() - decision_at.date()).days,
                    ),
                    "can_rotate": bool(order.get("can_rotate", True)),
                    "can_stack": bool(order.get("can_stack", True)),
                    "hazardous_status": order["hazardous_status"],
                    "packaging_status": order["packaging_status"],
                    "load_bearing_status": order["load_bearing_status"],
                    "support_status": order["support_status"],
                    "safety_evidence_label": order["safety_evidence_label"],
                }
            ],
            idempotency_key=f"cargo-ready:{event.event_id}",
            actor="full-auto-simulation",
        )
        if registered.get("status") != "ORDERS_REGISTERED":
            raise RuntimeError("full_auto_order_registration_failed")

    def _auto_decide_lane(
        self,
        lane_name: str,
        trigger_event: WarehouseEvent,
    ) -> None:
        coordinator = self._coordinator(lane_name)
        self._sync_event_clock(coordinator)
        dispatched_any = False
        while True:
            capacity = self.build_capacity_input(lane_name)
            safety_reviews = [
                (order_id, *_simulated_order_safety_gate(self._orders[order_id]))
                for order_id in sorted(self._active_order_ids_by_lane.get(lane_name, ()))
                if self._orders[order_id]["status"] in {"CARGO_READY", "PARTIALLY_DISPATCHED"}
                and _simulated_order_safety_gate(self._orders[order_id])[0] is not None
            ]
            if not capacity["orders"] or not capacity["vehicles"]:
                if safety_reviews or not dispatched_any:
                    next_event_at = (
                        self._events[self._cursor + 1].simulated_at.isoformat()
                        if self._cursor + 1 < len(self._events)
                        else None
                    )
                    safety_reason = (
                        next(
                            (
                                reason
                                for _, reason, _ in safety_reviews
                                if reason == "SAFETY_CONDITION_FAILED"
                            ),
                            None,
                        )
                        or next(
                            (
                                reason
                                for _, reason, _ in safety_reviews
                                if reason == "SAFETY_SPECIAL_HANDLING_UNVERIFIED"
                            ),
                            None,
                        )
                        or ("SAFETY_EVIDENCE_UNKNOWN" if safety_reviews else None)
                    )
                    self._decisions.append(
                        {
                            "trigger_event_id": trigger_event.event_id,
                            "trigger_event_type": trigger_event.event_type.value,
                            "decision_at": self._decision_time().isoformat(),
                            "recommended_action": "MANUAL_LOAD_REVIEW" if safety_reason else "WAIT",
                            "reason_code": safety_reason
                            or (
                                "WAITING_FOR_CARGO"
                                if not capacity["orders"]
                                else "WAITING_FOR_VEHICLE"
                            ),
                            **(
                                {
                                    "safety_fields": sorted(
                                        {
                                            field
                                            for _, _, fields in safety_reviews
                                            for field in fields
                                        }
                                    ),
                                    "safety_order_ids": [
                                        order_id for order_id, _, _ in safety_reviews
                                    ],
                                }
                                if safety_reason
                                else {}
                            ),
                            "vehicle_instance_ids": [],
                            "lifecycle_status": "WAITING",
                            "next_decision_at": next_event_at,
                            "execution_scope": "SIMULATION",
                            "external_writeback_count": 0,
                        }
                    )
                    if safety_reason:
                        self._record_recoverable_issue(
                            lane_name=lane_name,
                            trigger_event=trigger_event,
                            reason_code=safety_reason,
                            next_decision_at=next_event_at,
                            classification="RECOVERABLE_SAFETY",
                        )
                coordinator.compact_completed_history()
                return

            ready_before = sum(int(order["quantity"]) for order in capacity["orders"])
            advice = coordinator.refresh_dispatch_advice(
                trigger_event_id=trigger_event.event_id,
                trigger_event_type=trigger_event.event_type.value,
                trigger_sequence=max(1, self._cursor + 1),
                actor="full-auto-simulation",
                persist=False,
            )
            alternative = advice.recommended
            if alternative is None:
                next_decision_at = advice.valid_until.isoformat()
                reason_code = advice.status.value
                self._decisions.append(
                    {
                        "trigger_event_id": trigger_event.event_id,
                        "trigger_event_type": trigger_event.event_type.value,
                        "decision_at": self._decision_time().isoformat(),
                        "recommended_action": "WAIT",
                        "reason_code": reason_code,
                        "vehicle_instance_ids": [],
                        "lifecycle_status": "WAITING",
                        "next_decision_at": next_decision_at,
                        "execution_scope": "SIMULATION",
                        "external_writeback_count": 0,
                    }
                )
                self._record_recoverable_issue(
                    lane_name=lane_name,
                    trigger_event=trigger_event,
                    reason_code=reason_code,
                    next_decision_at=next_decision_at,
                )
                coordinator.compact_completed_history()
                return

            selected = coordinator.select_dispatch_action(
                advice_sha256=advice.advice_sha256,
                alternative_id=alternative.alternative_id,
                actor="full-auto-simulation",
                reason_code="ACCEPT_SYSTEM_RECOMMENDATION",
                idempotency_key=f"select:{advice.advice_sha256}",
            )
            lifecycle_status = selected.get("status")
            completed_task_id = None
            if alternative.action.value == "DISPATCH_NOW":
                if lifecycle_status != "RESERVED":
                    raise RuntimeError("full_auto_dispatch_reservation_failed")
                task_id = str(selected["task_id"])
                completed_task_id = task_id
                task = next(
                    (row for row in coordinator.snapshot()["tasks"] if row["task_id"] == task_id),
                    None,
                )
                if task is None:
                    raise RuntimeError("full_auto_dispatch_task_not_found")
                order_ids = tuple(task["candidate"]["order_ids"])
                validation_orders = {
                    order_id: deepcopy(coordinator.session.pool.orders[order_id])
                    for order_id in order_ids
                    if order_id in coordinator.session.pool.orders
                }
                if len(validation_orders) != len(order_ids):
                    raise RuntimeError("full_auto_dispatch_order_facts_incomplete")
                self._coordinator_order_facts.setdefault(lane_name, {})[task_id] = validation_orders
                self.execute_reserved_dispatch(
                    coordinator,
                    task_id=task_id,
                )
                lifecycle_status = "SIMULATED_DISPATCH"
                last_action_at = datetime.fromisoformat(coordinator.export_state()["last_event_at"])
                self._active_decision_time = last_action_at + timedelta(microseconds=1)
                bay = next(
                    row for row in self._yard.snapshot()["bays"] if row["lane_name"] == lane_name
                )
                if bay["vehicle_id"] is not None:
                    self._register_bay_vehicle(lane_name, bay["vehicle_id"])
            self._decisions.append(
                {
                    "trigger_event_id": trigger_event.event_id,
                    "trigger_event_type": trigger_event.event_type.value,
                    "decision_at": advice.generated_at.isoformat(),
                    "advice_sha256": advice.advice_sha256,
                    "source_snapshot_sha256": advice.source_snapshot_sha256,
                    "forecast_scenario_set_sha256": (advice.forecast_scenario_set_sha256),
                    "solver_config_sha256": advice.solver_config_sha256,
                    "economics_version": advice.economics_version,
                    "business_contract_version": advice.business_contract_version,
                    "recommended_action": alternative.action.value,
                    "reason_codes": list(alternative.reason_codes),
                    "vehicle_instance_ids": list(alternative.vehicle_instance_ids),
                    "lifecycle_status": lifecycle_status,
                    "cost_completeness": alternative.cost_completeness,
                    "contribution_profit_p10_yuan": (alternative.contribution_profit_p10_yuan),
                    "contribution_profit_p50_yuan": (alternative.contribution_profit_p50_yuan),
                    "contribution_profit_p90_yuan": (alternative.contribution_profit_p90_yuan),
                    "economic_evidence_label": advice.evidence_label,
                    "alternative_sha256": alternative.alternative_sha256,
                    "next_decision_at": (
                        None
                        if alternative.action.value == "DISPATCH_NOW"
                        else (
                            advice.generated_at
                            + timedelta(minutes=int(alternative.wait_minutes or 0))
                        ).isoformat()
                    ),
                    "execution_scope": "SIMULATION",
                    "external_writeback_count": 0,
                }
            )
            coordinator.compact_completed_history()
            if completed_task_id is not None:
                lane_order_facts = self._coordinator_order_facts.get(lane_name)
                if lane_order_facts is not None:
                    lane_order_facts.pop(completed_task_id, None)
                    if not lane_order_facts:
                        self._coordinator_order_facts.pop(lane_name, None)
            if alternative.action.value != "DISPATCH_NOW":
                return
            ready_after = sum(
                1
                for cargo in self._cargo.values()
                if cargo["lane_name"] == lane_name and cargo["status"] == "READY"
            )
            if ready_after >= ready_before:
                raise RuntimeError("full_auto_dispatch_progress_invariant_failed")
            dispatched_any = True

    def _register_order(self, event: WarehouseEvent) -> None:
        order_id = str(event.payload.get("order_id") or "").strip()
        if order_id != event.entity_id:
            raise ValueError("full_auto_order_identity_mismatch")
        if order_id in self._orders:
            raise ValueError("full_auto_order_duplicate")
        quantity = event.payload.get("quantity")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValueError("full_auto_order_quantity_invalid")
        validate_simulation_order_geometry(event.payload)
        self._orders[order_id] = {
            **deepcopy(event.payload),
            "order_id": order_id,
            "status": "ARRIVED",
            "arrived_at": event.simulated_at.isoformat(),
        }
        self._order_event_sha256[order_id] = event.event_sha256

    def _release_cargo(self, event: WarehouseEvent) -> None:
        order_id = str(event.payload.get("order_id") or "").strip()
        order = self._orders.get(order_id)
        if order is None:
            raise ValueError("full_auto_cargo_order_not_found")
        quantity = event.payload.get("quantity")
        if quantity != order["quantity"]:
            raise ValueError("full_auto_cargo_quantity_mismatch")
        if order["status"] != "ARRIVED":
            raise ValueError("full_auto_cargo_already_ready")
        unit_revenue = float(order.get("expected_revenue_yuan") or 0.0) / quantity
        cargo_ids = []
        for index in range(1, quantity + 1):
            cargo_id = f"{order_id}-{index}"
            cargo_ids.append(cargo_id)
            self._cargo[cargo_id] = {
                "cargo_id": cargo_id,
                "order_id": order_id,
                "cargo_name": order.get("cargo_name"),
                "lane_name": order.get("lane") or order.get("destination"),
                "unit_length_m": order.get("unit_length_m"),
                "unit_width_m": order.get("unit_width_m"),
                "unit_height_m": order.get("unit_height_m"),
                "unit_volume_m3": order.get("unit_volume_m3"),
                "unit_weight_kg": order.get("unit_weight_kg"),
                "expected_revenue_yuan": unit_revenue,
                "fragile": bool(order.get("fragile")),
                "urgent": bool(order.get("urgent")),
                "latest_dispatch_at": order.get("latest_dispatch_at"),
                "ready_at": event.simulated_at.isoformat(),
                "status": "READY",
            }
        self._order_cargo_ids[order_id] = tuple(cargo_ids)
        order["status"] = "CARGO_READY"
        lane_name = str(order.get("lane") or order.get("destination") or "").strip()
        self._active_order_ids_by_lane.setdefault(lane_name, set()).add(order_id)

    def build_capacity_input(self, lane_name: str) -> dict[str, Any]:
        """Build current, lane-local optimizer input without advancing simulation time."""
        resolved_lane = str(lane_name or "").strip()
        lane_id = _LANE_IDS.get(resolved_lane)
        if lane_id is None:
            raise ValueError("full_auto_lane_unknown")
        if self._current_virtual_time is None:
            raise ValueError("full_auto_decision_time_unavailable")
        decision_at = datetime.fromisoformat(self._current_virtual_time)

        orders = []
        for order_id in sorted(self._active_order_ids_by_lane.get(resolved_lane, ())):
            order = self._orders.get(order_id)
            if order is None or order["status"] not in {"CARGO_READY", "PARTIALLY_DISPATCHED"}:
                continue
            if _simulated_order_safety_gate(order)[0] is not None:
                continue
            cargo_ids = tuple(
                cargo_id
                for cargo_id in self._order_cargo_ids[order_id]
                if self._cargo[cargo_id]["status"] == "READY"
            )
            if not cargo_ids:
                continue
            revenue_evidence = self._order_event_sha256[order_id]
            orders.append(
                {
                    "order_id": order_id,
                    "lane_id": lane_id,
                    "quantity": len(cargo_ids),
                    "cargo_ids": cargo_ids,
                    "unit_volume_m3": float(order["unit_volume_m3"]),
                    "unit_weight_kg": float(order["unit_weight_kg"]),
                    "unit_revenue": MoneyAmount.known(
                        round(float(order["expected_revenue_yuan"]) / int(order["quantity"]), 2),
                        revenue_evidence,
                    ),
                    "unit_attributable_cost": MoneyAmount.not_applicable(),
                    "allow_split": True,
                    "pooling_group": "GENERAL",
                    "must_dispatch_by": order["latest_dispatch_at"],
                    "forbidden_vehicle_type_ids": (),
                    "incompatible_order_ids": (),
                }
            )

        yard = self._yard.snapshot()
        vehicles = []
        for vehicle in yard["vehicles"]:
            if vehicle["lane_name"] != resolved_lane or vehicle["status"] != "AT_BAY":
                continue
            vehicle_type = vehicle["vehicle_type"]
            profile = _VEHICLE_PROFILES.get(vehicle_type)
            if profile is None:
                raise ValueError("full_auto_vehicle_profile_not_found")
            expected_cost = vehicle.get("expected_cost_yuan")
            dispatch_cost = (
                MoneyAmount.missing()
                if expected_cost is None
                else MoneyAmount.known(
                    float(expected_cost),
                    self._vehicle_event_sha256[vehicle["vehicle_id"]],
                )
            )
            vehicles.append(
                {
                    "vehicle_instance_id": vehicle["vehicle_id"],
                    "vehicle_type_id": vehicle_type,
                    "lane_id": lane_id,
                    "dispatch_eligible": True,
                    "approved_for_rolling_dispatch": True,
                    "available_at": vehicle["arrived_at"],
                    "volume_m3": profile["volume_m3"],
                    "max_weight_kg": profile["max_weight_kg"],
                    "dispatch_cost": dispatch_cost,
                    "backhaul": deepcopy(vehicle.get("backhaul")),
                    "state_change_count": 0,
                }
            )
        return {
            "lane_id": lane_id,
            "decision_at": decision_at,
            "orders": tuple(orders),
            "vehicles": tuple(vehicles),
        }

    def apply_simulated_dispatch(
        self,
        dispatch_result: Mapping[str, Any],
        *,
        placements: Iterable[Mapping[str, Any]] | None = None,
        task_metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Apply one verified Coordinator result to cargo and the seven-lane yard."""
        if not isinstance(dispatch_result, Mapping):
            raise ValueError("full_auto_dispatch_result_mapping_required")
        raw = deepcopy(dict(dispatch_result))
        if (
            raw.get("status") != "SIMULATED_DISPATCH"
            or raw.get("execution_scope") != "SIMULATION"
            or raw.get("external_writeback_count") != 0
        ):
            raise ValueError("full_auto_dispatch_assurance_invalid")
        dispatch_id = str(raw.get("dispatch_id") or "").strip()
        if not dispatch_id:
            raise ValueError("full_auto_dispatch_id_required")
        if any(row["dispatch_id"] == dispatch_id for row in self._dispatches):
            raise ValueError("full_auto_dispatch_id_duplicate")
        vehicle_ids = raw.get("vehicle_instance_ids")
        cargo_ids = raw.get("loaded_cargo_ids")
        if isinstance(vehicle_ids, (str, bytes)) or not isinstance(vehicle_ids, list):
            raise ValueError("full_auto_dispatch_vehicle_instances_invalid")
        if len(vehicle_ids) != 1 or not str(vehicle_ids[0]).strip():
            raise ValueError("full_auto_dispatch_single_vehicle_required")
        if isinstance(cargo_ids, (str, bytes)) or not isinstance(cargo_ids, list):
            raise ValueError("full_auto_dispatch_cargo_ids_invalid")
        normalized_cargo_ids = tuple(str(value).strip() for value in cargo_ids)
        if (
            not normalized_cargo_ids
            or any(not value for value in normalized_cargo_ids)
            or len(set(normalized_cargo_ids)) != len(normalized_cargo_ids)
        ):
            raise ValueError("full_auto_dispatch_cargo_ids_invalid")
        if self._current_virtual_time is None:
            raise ValueError("full_auto_decision_time_unavailable")

        vehicle_id = str(vehicle_ids[0]).strip()
        yard_vehicles = {row["vehicle_id"]: row for row in self._yard.snapshot()["vehicles"]}
        vehicle = yard_vehicles.get(vehicle_id)
        if vehicle is None:
            raise ValueError("full_auto_dispatch_vehicle_not_found")
        if vehicle["status"] != "AT_BAY":
            raise ValueError("full_auto_dispatch_vehicle_not_at_bay")
        cargo_rows = []
        for cargo_id in normalized_cargo_ids:
            cargo = self._cargo.get(cargo_id)
            if cargo is None:
                raise ValueError("full_auto_dispatch_cargo_not_found")
            if cargo["status"] != "READY":
                raise ValueError("full_auto_dispatch_cargo_not_ready")
            if cargo["lane_name"] != vehicle["lane_name"]:
                raise ValueError("full_auto_dispatch_lane_mismatch")
            safety_reason, _ = _simulated_order_safety_gate(self._orders[cargo["order_id"]])
            if safety_reason is not None:
                raise ValueError("full_auto_dispatch_safety_review_required:" + safety_reason)
            cargo_rows.append(cargo)

        simulated_at = datetime.fromisoformat(self._current_virtual_time)
        renderable_placements = [
            deepcopy(dict(row))
            for row in (placements or ())
            if str(row.get("cargo_id") or "").strip() in normalized_cargo_ids
        ]
        if placements is not None and {
            str(row.get("cargo_id") or "").strip() for row in renderable_placements
        } != set(normalized_cargo_ids):
            raise ValueError("full_auto_dispatch_placements_incomplete")
        yard_event_offset = len(self._yard.events())
        self._yard.record_simulated_dispatch(
            vehicle_id=vehicle_id,
            simulated_at=simulated_at,
            causation_id=dispatch_id,
        )
        self._capture_yard_operation_sources(yard_event_offset)
        for cargo in cargo_rows:
            cargo["status"] = "DISPATCHED"
            cargo["dispatch_id"] = dispatch_id
            cargo["vehicle_instance_id"] = vehicle_id
            cargo["dispatched_at"] = simulated_at.isoformat()
        affected_order_ids = {cargo["order_id"] for cargo in cargo_rows}
        for order_id in affected_order_ids:
            statuses = {
                self._cargo[cargo_id]["status"] for cargo_id in self._order_cargo_ids[order_id]
            }
            self._orders[order_id]["status"] = (
                "DISPATCHED" if statuses == {"DISPATCHED"} else "PARTIALLY_DISPATCHED"
            )
            if self._orders[order_id]["status"] == "DISPATCHED":
                lane_name = str(
                    self._orders[order_id].get("lane")
                    or self._orders[order_id].get("destination")
                    or ""
                ).strip()
                active = self._active_order_ids_by_lane.get(lane_name)
                if active is not None:
                    active.discard(order_id)
                    if not active:
                        self._active_order_ids_by_lane.pop(lane_name, None)
        fact = {
            "dispatch_id": dispatch_id,
            "vehicle_instance_id": vehicle_id,
            "vehicle_type": vehicle["vehicle_type"],
            "lane_name": vehicle["lane_name"],
            "loaded_cargo_ids": list(normalized_cargo_ids),
            "placements": renderable_placements,
            **(
                {
                    "task_id": str(task_metadata.get("task_id") or ""),
                    "decision_package": deepcopy(task_metadata.get("decision_package")),
                    "decision_package_sha256": str(
                        task_metadata.get("decision_package_sha256") or ""
                    ),
                }
                if task_metadata is not None
                else {}
            ),
            "dispatched_at": simulated_at.isoformat(),
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
        }
        self._dispatches.append({**fact, "dispatch_sha256": canonical_sha256(fact)})
        return {
            "status": "SIMULATED_DISPATCH_RECORDED",
            "dispatch_id": dispatch_id,
            "vehicle_instance_id": vehicle_id,
            "loaded_cargo_count": len(normalized_cargo_ids),
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
        }

    def _capture_yard_operation_sources(self, offset: int) -> None:
        for event in self._yard.events()[offset:]:
            lane_id = str(event.payload["lane_id"])
            bay_id = next(
                bay for bay, resolved_lane_id, _name in LANE_BAYS if resolved_lane_id == lane_id
            )
            self._operation_sources.append(
                {
                    "source_kind": "YARD_EVENT",
                    "event": event.to_dict(),
                    "lane_id": lane_id,
                    "bay_id": bay_id,
                }
            )

    def _capture_load_operation_sources(
        self,
        coordinator: Any,
        task_id: str,
        known_event_ids: set[str],
    ) -> None:
        lane_id = str(coordinator.session.lane["lane_id"])
        lane_name = str(coordinator.session.lane["destination"])
        bay_id = next(bay for bay, _lane_id, name in LANE_BAYS if name == lane_name)
        if hasattr(coordinator, "loading_task_operation_evidence"):
            task = coordinator.loading_task_operation_evidence(task_id)
        elif hasattr(coordinator, "loading_task_evidence"):
            task = coordinator.loading_task_evidence(task_id)
        else:
            task = next(
                row for row in coordinator.export_state()["tasks"] if row["task_id"] == task_id
            )
        post_check = task.get("post_check")
        if post_check is None:
            post_check = (task.get("decision_package") or {}).get("post_check")
        source_event = self._events[min(self._cursor, len(self._events) - 1)]
        placement_by_cargo = {
            str(row["cargo_id"]): deepcopy(row) for row in task["candidate"]["placements"]
        }
        for vehicle_id, raw_events in task["events"].items():
            previous_event_id = None
            locked_seen = False
            for event in raw_events:
                event_id = str(event["event_id"])
                event_type = str(event["event_type"])
                if event_id not in known_event_ids:
                    from_state, to_state = {
                        "START_LOADING": ("RESERVED", "LOADING"),
                        "LOAD_CARGO": (
                            "PARTIALLY_LOCKED" if locked_seen else "LOADING",
                            "PARTIALLY_LOCKED" if locked_seen else "LOADING",
                        ),
                        "LOCK_CARGO": (
                            "PARTIALLY_LOCKED" if locked_seen else "LOADING",
                            "PARTIALLY_LOCKED",
                        ),
                        "SEAL": ("PARTIALLY_LOCKED", "SEALED"),
                        "DISPATCH": ("SEALED", "DISPATCHED"),
                    }.get(event_type, (None, None))
                    if from_state is not None:
                        cargo_id = str(event["payload"].get("cargo_id") or "")
                        self._operation_sources.append(
                            {
                                "source_kind": "LOAD_EVENT",
                                "event": deepcopy(event),
                                "simulated_at": self._current_virtual_time,
                                "scenario_id": source_event.scenario_id,
                                "causation_id": previous_event_id or task_id,
                                "correlation_id": task_id,
                                "lane_id": lane_id,
                                "bay_id": bay_id,
                                "task_id": task_id,
                                "vehicle_instance_id": vehicle_id,
                                "cargo_id": cargo_id or None,
                                "from_state": from_state,
                                "to_state": to_state,
                                "placement": deepcopy(placement_by_cargo.get(cargo_id)),
                                "review": deepcopy(task.get("review")),
                                "decision_package_sha256": task.get("decision_package_sha256"),
                                "post_check": deepcopy(post_check),
                            }
                        )
                    known_event_ids.add(event_id)
                if event_type == "LOCK_CARGO":
                    locked_seen = True
                previous_event_id = event_id

    def execute_reserved_dispatch(
        self,
        coordinator: Any,
        *,
        task_id: str,
    ) -> dict[str, Any]:
        """Complete one already verified loading task and release its yard vehicle."""
        if not hasattr(coordinator, "snapshot"):
            raise ValueError("full_auto_coordinator_required")
        task_key = str(task_id or "").strip()
        tasks = [
            row
            for row in coordinator.snapshot().get("tasks") or ()
            if str(row.get("task_id") or "") == task_key
        ]
        if len(tasks) != 1:
            raise ValueError("full_auto_reserved_task_not_found")
        task = tasks[0]
        candidate = task.get("candidate") or {}
        if task.get("status") != "RESERVED":
            raise ValueError("full_auto_reserved_task_state_invalid")
        if task.get("decision_package_status") != "BOUND":
            raise ValueError("full_auto_decision_package_not_bound")
        if candidate.get("status") not in {
            "SAFE_FOR_CONFIRMATION",
            "SAFE_FOR_OPERATOR_CONFIRMATION",
        }:
            raise ValueError("full_auto_candidate_not_safe")
        if task.get("manual_placements") or task.get("manual_adjustments"):
            raise ValueError("full_auto_manual_adjustment_forbidden")

        vehicle_ids = tuple(candidate.get("vehicle_instance_ids") or ())
        vehicle_type_ids = tuple(candidate.get("vehicle_type_ids") or ())
        placements = tuple(candidate.get("placements") or ())
        placement_vehicle_ids = {str(row.get("vehicle_id") or "") for row in placements}
        cargo_ids = tuple(str(row.get("cargo_id") or "") for row in placements)
        if (
            len(vehicle_ids) != 1
            or len(vehicle_type_ids) != 1
            or placement_vehicle_ids != {vehicle_ids[0]}
            or not cargo_ids
            or any(not value for value in cargo_ids)
            or len(set(cargo_ids)) != len(cargo_ids)
        ):
            raise ValueError("full_auto_task_identity_invalid")
        yard_vehicles = {row["vehicle_id"]: row for row in self._yard.snapshot()["vehicles"]}
        yard_vehicle = yard_vehicles.get(vehicle_ids[0])
        if yard_vehicle is None or yard_vehicle["status"] != "AT_BAY":
            raise ValueError("full_auto_dispatch_vehicle_not_at_bay")
        if yard_vehicle["vehicle_type"] != vehicle_type_ids[0]:
            raise ValueError("full_auto_dispatch_vehicle_type_mismatch")
        for cargo_id in cargo_ids:
            cargo = self._cargo.get(cargo_id)
            if cargo is None or cargo["status"] != "READY":
                raise ValueError("full_auto_dispatch_cargo_not_ready")
            if cargo["lane_name"] != yard_vehicle["lane_name"]:
                raise ValueError("full_auto_dispatch_lane_mismatch")
            safety_reason, _ = _simulated_order_safety_gate(self._orders[cargo["order_id"]])
            if safety_reason is not None:
                raise ValueError("full_auto_dispatch_safety_review_required:" + safety_reason)

        actor = "full-auto-simulation"
        if hasattr(coordinator, "loading_task_operation_evidence"):
            initial_state = coordinator.loading_task_operation_evidence(task_key)
        elif hasattr(coordinator, "loading_task_evidence"):
            initial_state = coordinator.loading_task_evidence(task_key)
        else:
            initial_state = next(
                row for row in coordinator.export_state()["tasks"] if row["task_id"] == task_key
            )
        known_event_ids = {
            str(event["event_id"])
            for events in initial_state["events"].values()
            for event in events
        }
        started = coordinator.start_loading(
            task_key,
            idempotency_key=f"{task_key}:full-auto:start",
            actor=actor,
        )
        if started.get("status") != "LOADING":
            raise RuntimeError("full_auto_start_loading_failed")
        self._capture_load_operation_sources(coordinator, task_key, known_event_ids)
        loaded = coordinator.load_next(
            task_key,
            count=len(cargo_ids),
            idempotency_key=f"{task_key}:full-auto:load-all",
            actor=actor,
        )
        if loaded.get("status") != "PARTIALLY_LOCKED" or loaded.get("loaded_count") != len(
            cargo_ids
        ):
            raise RuntimeError("full_auto_load_all_failed")
        self._capture_load_operation_sources(coordinator, task_key, known_event_ids)
        sealed = coordinator.seal_after_review(
            task_key,
            review={"approved": True, "note": "deterministic_post_check_passed"},
            idempotency_key=f"{task_key}:full-auto:seal",
            actor=actor,
        )
        if sealed.get("status") != "SEALED":
            raise RuntimeError("full_auto_seal_failed")
        self._capture_load_operation_sources(coordinator, task_key, known_event_ids)
        dispatched = coordinator.approve_dispatch(
            task_key,
            approval={"approved": True, "note": "simulation_release_approved"},
            execution_scope="SIMULATION",
            idempotency_key=f"{task_key}:full-auto:dispatch",
            actor=actor,
        )
        self._capture_load_operation_sources(coordinator, task_key, known_event_ids)
        return self.apply_simulated_dispatch(
            dispatched,
            placements=placements,
            task_metadata={
                "task_id": task.get("task_id"),
                "decision_package": task.get("decision_package"),
                "decision_package_sha256": task.get("decision_package_sha256"),
            },
        )

    def _snapshot_body(self, *, copy_values: bool) -> dict[str, Any]:
        copy_value = deepcopy if copy_values else lambda value: value
        return {
            "status": (
                "INTEGRITY_FATAL"
                if self._fatal_error is not None
                else "COMPLETED"
                if self._cursor >= len(self._events)
                else ("READY" if self._cursor == 0 else "RUNNING")
            ),
            "current_virtual_time": self._current_virtual_time,
            "last_processed_event_id": self._last_processed_event_id,
            "processed_event_count": self._cursor,
            "current_candidate_limit": self._current_candidate_limit,
            "remaining_event_count": len(self._events) - self._cursor,
            "yard": self._yard.snapshot(),
            "orders": [copy_value(self._orders[order_id]) for order_id in sorted(self._orders)],
            "current_cargo": [
                copy_value(self._cargo[cargo_id]) for cargo_id in sorted(self._cargo)
            ],
            "dispatches": copy_value(self._dispatches),
            "decisions": copy_value(self._decisions),
            "issues": copy_value(self._issues),
            "loading_tasks": [
                {"lane_name": lane_name, "task": copy_value(task)}
                for lane_name, coordinator in sorted(self._coordinators.items())
                for task in sorted(
                    coordinator.loading_task_snapshots(),
                    key=lambda row: str(row.get("task_id") or ""),
                )
            ],
            "fatal_error": copy_value(self._fatal_error),
            "product_label": "RESEARCH_PROTOTYPE",
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
            "release_status": "NO_GO_PRODUCTION_AUTOMATION",
            "production_release_allowed": False,
        }

    def export_state(self) -> dict[str, Any]:
        body = {
            "contract_version": FULL_AUTO_RUNTIME_STATE_VERSION,
            "event_stream_sha256": warehouse_event_stream_sha256(self._events),
            "automatic_dispatch": self._automatic_dispatch,
            "current_candidate_limit": self._current_candidate_limit,
            "processed_event_count": self._cursor,
            "current_virtual_time": self._current_virtual_time,
            "last_processed_event_id": self._last_processed_event_id,
            "yard": self._yard.export_state(),
            "orders": encode_order_money_amounts(self._orders),
            "current_cargo": deepcopy(self._cargo),
            "order_cargo_ids": {
                key: list(value) for key, value in sorted(self._order_cargo_ids.items())
            },
            "order_event_sha256": dict(self._order_event_sha256),
            "vehicle_event_sha256": dict(self._vehicle_event_sha256),
            "dispatches": deepcopy(self._dispatches),
            "decisions": deepcopy(self._decisions),
            "issues": deepcopy(self._issues),
            "fatal_error": deepcopy(self._fatal_error),
            "registered_vehicle_ids": sorted(self._registered_vehicle_ids),
            "last_cargo_decision_at": {
                lane: value.isoformat()
                for lane, value in sorted(self._last_cargo_decision_at.items())
            },
            "coordinators": {
                lane: coordinator.export_state()
                for lane, coordinator in sorted(self._coordinators.items())
            },
            "coordinator_order_facts": deepcopy(self._coordinator_order_facts),
            "business_state_sha256": self.snapshot()["state_sha256"],
            "order_contract": {
                "version": FULL_AUTO_ORDER_CONTRACT_VERSION,
                "orders": [str(key) for key in self._orders],
                "cargo": [str(key) for key in self._cargo],
                "order_cargo_ids": [str(key) for key in self._order_cargo_ids],
            },
        }
        return {**body, "state_sha256": canonical_sha256_validated_json(body)}

    @classmethod
    def from_state(
        cls,
        events: Iterable[WarehouseEvent],
        state: Mapping[str, Any],
    ) -> "FullAutoSimulationRuntime":
        raw = deepcopy(dict(state))
        state_sha256 = str(raw.pop("state_sha256", "")).upper()
        state_version = raw.get("contract_version")
        if set(raw) not in {
            _FULL_AUTO_RUNTIME_STATE_FIELDS,
            _LEGACY_FULL_AUTO_RUNTIME_STATE_FIELDS,
        }:
            raise ValueError("full_auto_runtime_state_fields_invalid")
        if (
            state_version != FULL_AUTO_RUNTIME_STATE_VERSION
            and state_version not in _LEGACY_FULL_AUTO_RUNTIME_STATE_VERSIONS
        ):
            raise ValueError("full_auto_runtime_state_contract_invalid")
        if not state_sha256 or canonical_sha256(raw) != state_sha256:
            raise ValueError("full_auto_runtime_state_hash_mismatch")
        event_tuple = tuple(events)
        if raw["event_stream_sha256"] != warehouse_event_stream_sha256(event_tuple):
            raise ValueError("full_auto_runtime_event_stream_mismatch")
        runtime = cls(
            event_tuple,
            automatic_dispatch=bool(raw["automatic_dispatch"]),
            current_candidate_limit=raw["current_candidate_limit"],
        )
        cursor = int(raw["processed_event_count"])
        if cursor < 0 or cursor > len(runtime._events):
            raise ValueError("full_auto_runtime_cursor_invalid")
        expected_event_id = None if cursor == 0 else runtime._events[cursor - 1].event_id
        expected_time = (
            None if cursor == 0 else runtime._events[cursor - 1].simulated_at.isoformat()
        )
        if (
            raw["last_processed_event_id"] != expected_event_id
            or raw["current_virtual_time"] != expected_time
        ):
            raise ValueError("full_auto_runtime_cursor_projection_mismatch")
        runtime._cursor = cursor
        runtime._current_virtual_time = raw["current_virtual_time"]
        runtime._active_decision_time = (
            None
            if raw["current_virtual_time"] is None
            else datetime.fromisoformat(raw["current_virtual_time"])
        )
        runtime._last_processed_event_id = raw["last_processed_event_id"]
        runtime._yard = SevenLaneYardRuntime.from_state(raw["yard"])
        restored_orders = restore_order_money_amounts(raw["orders"])
        restored_cargo = deepcopy(dict(raw["current_cargo"]))
        restored_order_cargo_ids = {
            str(key): tuple(value) for key, value in dict(raw["order_cargo_ids"]).items()
        }
        if state_version == FULL_AUTO_RUNTIME_STATE_VERSION:
            _validate_order_contract(
                raw["order_contract"],
                restored_orders,
                restored_cargo,
                restored_order_cargo_ids,
            )
            order_ids = [str(value) for value in raw["order_contract"]["orders"]]
            cargo_ids = [str(value) for value in raw["order_contract"]["cargo"]]
            order_cargo_ids = [str(value) for value in raw["order_contract"]["order_cargo_ids"]]
            restored_orders = {key: restored_orders[key] for key in order_ids}
            restored_cargo = {key: restored_cargo[key] for key in cargo_ids}
            restored_order_cargo_ids = {
                key: restored_order_cargo_ids[key] for key in order_cargo_ids
            }
            for order in restored_orders.values():
                validate_simulation_order_geometry(order)
            for cargo in restored_cargo.values():
                validate_simulation_order_geometry(cargo)
        runtime._orders = restored_orders
        runtime._active_order_ids_by_lane = {}
        for order_id, order in runtime._orders.items():
            if order.get("status") not in {"CARGO_READY", "PARTIALLY_DISPATCHED"}:
                continue
            lane_name = str(order.get("lane") or order.get("destination") or "").strip()
            runtime._active_order_ids_by_lane.setdefault(lane_name, set()).add(str(order_id))
        runtime._cargo = restored_cargo
        runtime._order_cargo_ids = restored_order_cargo_ids
        runtime._order_event_sha256 = deepcopy(dict(raw["order_event_sha256"]))
        runtime._vehicle_event_sha256 = deepcopy(dict(raw["vehicle_event_sha256"]))
        runtime._dispatches = deepcopy(list(raw["dispatches"]))
        runtime._decisions = deepcopy(list(raw["decisions"]))
        runtime._issues = deepcopy(list(raw["issues"]))
        runtime._fatal_error = deepcopy(raw["fatal_error"])
        runtime._registered_vehicle_ids = set(raw["registered_vehicle_ids"])
        runtime._last_cargo_decision_at = {
            str(lane): datetime.fromisoformat(str(value))
            for lane, value in dict(raw["last_cargo_decision_at"]).items()
        }
        runtime._coordinator_order_facts = deepcopy(dict(raw["coordinator_order_facts"]))
        for lane, coordinator_state in dict(raw["coordinators"]).items():
            coordinator = runtime._coordinator(str(lane))
            coordinator._import_state(
                coordinator_state,
                decision_package_validation_orders_by_task=(
                    runtime._coordinator_order_facts.get(str(lane)) or {}
                ),
            )
            current_validator = getattr(
                coordinator.rolling_dispatch_advisor,
                "current_validator",
                None,
            )
            if isinstance(current_validator, SimulationCurrentAllocationValidator):
                current_validator.session = coordinator.session
        if runtime.snapshot()["state_sha256"] != raw["business_state_sha256"]:
            raise ValueError("full_auto_runtime_business_state_hash_mismatch")
        return runtime

    def snapshot(self) -> dict[str, Any]:
        body = self._snapshot_body(copy_values=True)
        return {**body, "state_sha256": canonical_sha256_validated_json(body)}


__all__ = [
    "FULL_AUTO_ALGORITHM_VERSION",
    "FULL_AUTO_RUNTIME_STATE_VERSION",
    "FullAutoSimulationRuntime",
    "full_auto_run_config",
]
