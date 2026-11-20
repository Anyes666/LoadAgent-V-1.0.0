"""Fail-closed callable seams for matched recourse evaluation."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Callable

from src.loadagent.domain.dispatch_economics import evaluate_contribution_profit
from src.loadagent.domain.operational_contracts import MoneyAmount
from src.loadagent.domain.recourse_contracts import (
    DispatchEconomicsScenario,
    ForecastCargoConstraintSet,
    VehicleAvailabilityScenario,
)


EconomicsEvaluator = Callable[..., DispatchEconomicsScenario]
RecourseScenarioResolver = Callable[
    ..., tuple[ForecastCargoConstraintSet, VehicleAvailabilityScenario]
]


def default_economics_evaluator(
    *,
    snapshot: Any,
    branch: str,
    horizon_minutes: int,
    quantile_label: str | None,
    forecast_scenario: Any,
    forecast_constraints: ForecastCargoConstraintSet | None,
    vehicle_scenario: VehicleAvailabilityScenario | None,
    capacity_result_sha256: str,
    allocation: Any,
) -> DispatchEconomicsScenario:
    """Preserve known allocation facts but decline ranking without all eight parts."""
    evidence = allocation.allocation_sha256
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
        cargo_and_vehicle_waiting_cost=MoneyAmount.missing(),
        delay_and_breach_cost=MoneyAmount.missing(),
        temporary_vehicle_cost=MoneyAmount.missing(),
        loading_and_rehandling_cost=MoneyAmount.missing(),
        attributable_exception_cost=MoneyAmount.known(
            allocation.attributable_order_cost_yuan,
            evidence,
        ),
        terminal_backlog_cost=MoneyAmount.missing(),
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


def default_recourse_scenario_resolver(
    *,
    snapshot: Any,
    forecast_scenario: Any,
) -> tuple[ForecastCargoConstraintSet, VehicleAvailabilityScenario]:
    """Refuse to infer operational constraints from an aggregate forecast."""
    constraints = ForecastCargoConstraintSet.create(
        status="FORECAST_CONSTRAINTS_NOT_READY",
        source_forecast_scenario_sha256=forecast_scenario.forecast_scenario_sha256,
        buckets=(),
        reason_codes=("FORECAST_CARGO_CONSTRAINT_EVIDENCE_MISSING",),
    )
    vehicles = VehicleAvailabilityScenario.create(
        status="VEHICLE_SCENARIO_NOT_READY",
        source_snapshot_sha256=snapshot.snapshot_sha256,
        forecast_scenario_sha256=forecast_scenario.forecast_scenario_sha256,
        action_at=snapshot.decision_at + timedelta(minutes=forecast_scenario.horizon_minutes),
        available_vehicle_instance_ids=(),
        reason_codes=("FUTURE_VEHICLE_AVAILABILITY_EVIDENCE_MISSING",),
    )
    return constraints, vehicles


__all__ = [
    "EconomicsEvaluator",
    "RecourseScenarioResolver",
    "default_economics_evaluator",
    "default_recourse_scenario_resolver",
]
