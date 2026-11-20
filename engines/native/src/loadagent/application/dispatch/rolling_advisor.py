"""Read-only rolling dispatch advice orchestration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import math
from typing import Any, Callable, Mapping, Sequence

from src.loadagent.application.dispatch.capacity_revenue_optimizer import (
    CapacityAllocation,
    CapacityOptimizationResult,
)
from src.loadagent.application.dispatch.contracts import (
    CurrentAllocationValidation,
    RollingDispatchAdvisorError,
)
from src.loadagent.application.dispatch.forecasting import (
    ForecastScenario,
    ForecastScenarioSet,
)
from src.loadagent.application.dispatch.recourse_evaluation import (
    EconomicsEvaluator,
    RecourseScenarioResolver,
    default_economics_evaluator,
    default_recourse_scenario_resolver,
)
from src.loadagent.application.dispatch.recourse_projection import project_recourse_input
from src.loadagent.domain.decision_snapshot import DecisionActionType, DecisionSnapshotRecord
from src.loadagent.domain.dispatch_advice import (
    DISPATCH_ADVICE_V3_VERSION,
    DISPATCH_ALTERNATIVE_V3_VERSION,
    DispatchAdvice,
    DispatchAdviceStatus,
    DispatchAlternative,
    FeasibilityScope,
    MatchedRecoursePoint,
)
from src.loadagent.domain.operational_contracts import MoneyAmount, canonical_sha256
from src.loadagent.domain.recourse_contracts import (
    DispatchEconomicsScenario,
    ForecastCargoConstraintSet,
    VehicleAvailabilityScenario,
)


CURRENT_SELECTION_POLICY = "FULL_COST_SAFE_SHORTLIST_V1"


def _required_text(value: Any, reason: str) -> str:
    result = str(value or "").strip()
    if not result:
        raise RollingDispatchAdvisorError(reason)
    return result


def _unique_sorted_text(values: Sequence[Any], reason: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise RollingDispatchAdvisorError(reason)
    try:
        result = tuple(sorted(_required_text(value, reason) for value in values))
    except TypeError as exc:
        raise RollingDispatchAdvisorError(reason) from exc
    if len(set(result)) != len(result):
        raise RollingDispatchAdvisorError(reason)
    return result


def _non_negative_number(value: Any, reason: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RollingDispatchAdvisorError(reason)
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise RollingDispatchAdvisorError(reason)
    return result


def _probability(value: Any, reason: str) -> float:
    result = _non_negative_number(value, reason)
    if result > 1.0:
        raise RollingDispatchAdvisorError(reason)
    return result


def _positive_integer(value: Any, reason: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise RollingDispatchAdvisorError(reason)
    return value


def _aware_time(value: Any, field: str, *, optional: bool = False) -> datetime | None:
    if optional and value is None:
        return None
    if isinstance(value, datetime):
        result = value
    else:
        try:
            result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise RollingDispatchAdvisorError(f"{field}_invalid") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise RollingDispatchAdvisorError(f"{field}_timezone_required")
    return result


@dataclass(frozen=True)
class _RankableAlternative:
    alternative: DispatchAlternative
    vehicle_count: int
    state_change_count: int
    eligible: bool


class RollingDispatchAdvisor:
    """Compare dispatch-now and aggregate wait recourse without mutating state."""

    def __init__(
        self,
        *,
        forecast_provider: Any,
        capacity_optimizer: Any,
        current_validator: Callable[..., CurrentAllocationValidation],
        economics_version: str,
        business_contract_version: str,
        solver_config: Mapping[str, Any],
        economics_evaluator: EconomicsEvaluator = default_economics_evaluator,
        recourse_scenario_resolver: RecourseScenarioResolver = default_recourse_scenario_resolver,
    ) -> None:
        if not hasattr(forecast_provider, "forecast"):
            raise RollingDispatchAdvisorError("forecast_provider_required")
        if not hasattr(capacity_optimizer, "solve_top_k"):
            raise RollingDispatchAdvisorError("capacity_optimizer_required")
        if not callable(current_validator):
            raise RollingDispatchAdvisorError("current_validator_callable_required")
        if not callable(economics_evaluator):
            raise RollingDispatchAdvisorError("economics_evaluator_callable_required")
        if not callable(recourse_scenario_resolver):
            raise RollingDispatchAdvisorError("recourse_scenario_resolver_callable_required")
        if not isinstance(solver_config, Mapping):
            raise RollingDispatchAdvisorError("solver_config_mapping_required")
        config = dict(solver_config)
        self.minimum_actionable_gain_yuan = _non_negative_number(
            config.get("minimum_actionable_gain_yuan"),
            "minimum_actionable_gain_non_negative_number_required",
        )
        self.sla_breach_probability_limit = _probability(
            config.get("sla_breach_probability_limit"),
            "sla_breach_probability_limit_invalid",
        )
        self.minimum_vehicle_availability_probability = _probability(
            config.get("minimum_vehicle_availability_probability"),
            "minimum_vehicle_availability_probability_invalid",
        )
        self.heartbeat_minutes = _positive_integer(
            config.get("heartbeat_minutes"),
            "heartbeat_minutes_positive_integer_required",
        )
        self.top_k = _positive_integer(
            config.get("top_k"),
            "advisor_top_k_positive_integer_required",
        )
        if self.top_k > 3:
            raise RollingDispatchAdvisorError("advisor_top_k_at_most_three")
        self.time_budget_seconds = _non_negative_number(
            config.get("time_budget_seconds"),
            "advisor_time_budget_positive_number_required",
        )
        if self.time_budget_seconds == 0:
            raise RollingDispatchAdvisorError("advisor_time_budget_positive_number_required")
        self.capacity_profit_upper_bound = config.get("capacity_profit_upper_bound", False)
        if not isinstance(self.capacity_profit_upper_bound, bool):
            raise RollingDispatchAdvisorError("capacity_profit_upper_bound_boolean_required")
        self.candidate_diversity = config.get("candidate_diversity", "QUANTITY")
        if self.candidate_diversity not in ("QUANTITY", "ORDER_VEHICLE"):
            raise RollingDispatchAdvisorError("candidate_diversity_invalid")
        self.forecast_provider = forecast_provider
        self.capacity_optimizer = capacity_optimizer
        self.current_validator = current_validator
        self.economics_evaluator = economics_evaluator
        self.recourse_scenario_resolver = recourse_scenario_resolver
        self.economics_version = _required_text(
            economics_version,
            "economics_version_required",
        )
        self.business_contract_version = _required_text(
            business_contract_version,
            "business_contract_version_required",
        )
        self.solver_config = {
            **config,
            "current_selection_policy": CURRENT_SELECTION_POLICY,
        }
        self.solver_config_sha256 = canonical_sha256(self.solver_config)
        # Coordinator refreshes a preliminary snapshot before calling advise.
        # Keep that one current-allocation evaluation for the immediately
        # following advise call; the key is source-state scoped and the cache
        # never crosses a process or a state change.
        self._prepared_current_cache = None

    @staticmethod
    def _current_input_key(snapshot: DecisionSnapshotRecord) -> tuple[str, str, str, str]:
        """Scope the prepared allocation cache to the actual solver inputs.

        The replay source hash can stay stable across preliminary/final
        snapshots while orders or vehicle availability have changed.  Hashing
        the two input collections prevents a prior no-cargo validation from
        being reused after an arrival event, while still allowing the
        coordinator's preliminary snapshot to be reused by the final snapshot.
        """
        input_hash = canonical_sha256(
            {
                "active_orders": list(snapshot.active_orders),
                "available_vehicles": list(snapshot.available_vehicles),
            }
        )
        return (
            input_hash,
            str(snapshot.lane_id or ""),
            snapshot.decision_at.isoformat(),
            str(snapshot.source_replay_snapshot_sha256),
        )

    def _prepare_current(
        self,
        snapshot: DecisionSnapshotRecord,
    ) -> tuple[
        CapacityOptimizationResult,
        tuple[tuple[CapacityAllocation, CurrentAllocationValidation] | None, bool],
    ]:
        key = self._current_input_key(snapshot)
        cached = self._prepared_current_cache
        if cached is not None and cached[0] == key:
            return cached[1], cached[2]
        current_result = self._solve_capacity(
            orders=tuple(dict(order) for order in snapshot.active_orders),
            vehicles=tuple(dict(vehicle) for vehicle in snapshot.available_vehicles),
            decision_at=snapshot.decision_at,
        )
        prepared = self._validated_current_allocation(
            snapshot=snapshot,
            current_result=current_result,
        )
        self._prepared_current_cache = (key, current_result, prepared)
        return current_result, prepared

    @staticmethod
    def advise_inventory_cost(*, snapshot, request, verify_layout, geometry_time_budget_seconds=None):
        """Opt-in COST-01 objective; existing shadow-profit advice is unchanged."""
        from src.loadagent.application.dispatch.cost_arrangements import build_arrangements

        return build_arrangements(snapshot=snapshot, request=request, verify_layout=verify_layout,
                                  geometry_time_budget_seconds=geometry_time_budget_seconds)

    def advise(
        self,
        snapshot: DecisionSnapshotRecord,
        horizons_minutes: Sequence[int],
    ) -> DispatchAdvice:
        if not isinstance(snapshot, DecisionSnapshotRecord):
            raise RollingDispatchAdvisorError("decision_snapshot_record_required")
        horizons = self._normalize_horizons(horizons_minutes)
        wait_horizons = tuple(value for value in horizons if value > 0)
        decision_at = _aware_time(snapshot.decision_at, "snapshot_decision_at")
        if decision_at is None:
            raise RollingDispatchAdvisorError("snapshot_decision_at_required")
        lane_id = _required_text(snapshot.lane_id, "snapshot_lane_id_required")
        active_orders = tuple(dict(order) for order in snapshot.active_orders)
        available_vehicles = tuple(dict(vehicle) for vehicle in snapshot.available_vehicles)
        current_result, prepared_current = self._prepare_current(snapshot)
        alternatives: list[DispatchAlternative] = []
        rankable: list[_RankableAlternative] = []
        manual_review_seen = False
        current_timeout = current_result.status == "TIME_BUDGET_EXCEEDED"
        profit_missing = False
        safe_current, manual_review_seen = prepared_current
        current_economics: DispatchEconomicsScenario | None = None
        if safe_current is not None:
            current_economics = self._evaluate_economics(
                snapshot=snapshot,
                branch="NOW_IMMEDIATE",
                horizon_minutes=0,
                quantile_label=None,
                forecast_scenario=None,
                forecast_constraints=None,
                vehicle_scenario=None,
                capacity_result_sha256=current_result.result_sha256,
                allocation=safe_current[0],
            )
        current_profit = (
            None
            if current_economics is None or current_economics.profit_result.status != "KNOWN"
            else current_economics.profit_result.total.arithmetic_value()
        )
        current_cost_complete = current_profit is not None
        profit_missing = (safe_current is not None and not current_cost_complete) or (
            safe_current is None and current_result.status == "PROFIT_NOT_DETERMINABLE"
        )
        if safe_current is not None:
            current_alternative = self._current_alternative(
                allocation=safe_current[0],
                validation=safe_current[1],
                cost_complete=current_cost_complete,
                contribution_profit_yuan=current_profit,
                optimizer_reason_codes=current_result.reason_codes,
            )
            alternatives.append(current_alternative)
            rankable.append(
                _RankableAlternative(
                    alternative=current_alternative,
                    vehicle_count=safe_current[0].vehicle_count,
                    state_change_count=safe_current[0].state_change_count,
                    eligible=current_cost_complete,
                )
            )
        all_current_order_ids = tuple(
            sorted(
                str(order.get("order_id"))
                for order in active_orders
                if order.get("order_id") is not None
            )
        )
        all_current_cargo_ids = self._cargo_ids_for_orders(
            active_orders,
            all_current_order_ids,
        )
        sla_semantics_missing = any(
            order.get("must_dispatch_by") is None for order in active_orders
        )
        forecast_set = None
        forecast_not_ready = False
        any_wait_timeout = False
        if wait_horizons and not sla_semantics_missing:
            forecast_set = self.forecast_provider.forecast(
                history=tuple(snapshot.candidate_selection.get("forecast_history") or ()),
                lane_id=lane_id,
                decision_at=decision_at,
                horizons_minutes=wait_horizons,
            )
            if not isinstance(forecast_set, ForecastScenarioSet):
                raise RollingDispatchAdvisorError("forecast_provider_result_contract_invalid")
            forecast_not_ready = forecast_set.status == "FORECAST_NOT_READY"
            if not forecast_not_ready:
                for wait_minutes in wait_horizons:
                    action_at = decision_at + timedelta(minutes=wait_minutes)
                    if self._crosses_hard_deadline(active_orders, action_at):
                        continue
                    matched = tuple(
                        item
                        for item in forecast_set.scenarios
                        if item.horizon_minutes == wait_minutes
                    )
                    resolved_scenarios = tuple(
                        (
                            scenario,
                            *self._resolve_recourse_scenario(
                                snapshot=snapshot,
                                forecast_scenario=scenario,
                            ),
                        )
                        for scenario in matched
                    )
                    if any(
                        constraints.status != "READY" or vehicles.status != "READY"
                        for _, constraints, vehicles in resolved_scenarios
                    ):
                        forecast_not_ready = True
                        continue
                    wait_evaluation = self._wait_alternative(
                        snapshot=snapshot,
                        active_orders=active_orders,
                        forecast_set=forecast_set,
                        resolved_scenarios=resolved_scenarios,
                        wait_minutes=wait_minutes,
                        safe_current=safe_current,
                        current_economics=current_economics,
                    )
                    if wait_evaluation is None:
                        continue
                    alternative, vehicle_count, state_changes, eligible, state = wait_evaluation
                    alternatives.append(alternative)
                    rankable.append(
                        _RankableAlternative(
                            alternative=alternative,
                            vehicle_count=vehicle_count,
                            state_change_count=state_changes,
                            eligible=eligible,
                        )
                    )
                    any_wait_timeout = any_wait_timeout or state == "TIME_BUDGET_EXCEEDED"
        if not wait_horizons:
            forecast_not_ready = False
        if (
            safe_current is None
            and manual_review_seen
            and (forecast_not_ready or not any(item.eligible for item in rankable))
        ):
            alternatives.append(
                DispatchAlternative.create(
                    contract_version=DISPATCH_ALTERNATIVE_V3_VERSION,
                    matched_recourse_status="NOT_APPLICABLE",
                    matched_recourse_points=(),
                    alternative_id="ALT-MANUAL-REVIEW",
                    action=DecisionActionType.MANUAL_LOAD_REVIEW,
                    wait_minutes=None,
                    candidate_id=None,
                    current_order_ids=all_current_order_ids,
                    current_cargo_ids=all_current_cargo_ids,
                    current_cargo_piece_count=len(all_current_cargo_ids),
                    vehicle_instance_ids=(),
                    vehicle_type_ids=(),
                    forecast_additional_cargo_count=None,
                    forecast_additional_volume_m3=None,
                    forecast_additional_weight_kg=None,
                    forecast_additional_revenue_yuan=None,
                    contribution_profit_p10_yuan=None,
                    contribution_profit_p50_yuan=None,
                    contribution_profit_p90_yuan=None,
                    incremental_profit_vs_now_p50_yuan=None,
                    sla_breach_probability=None,
                    cost_completeness="MISSING_REQUIRED",
                    feasibility_scope=FeasibilityScope.MANUAL_REVIEW_ONLY,
                    reason_codes=("CURRENT_CANDIDATE_REQUIRES_MANUAL_REVIEW",),
                )
            )
        recommendation = self._recommend(rankable)
        status = self._status(
            current_timeout=current_timeout,
            wait_timeout=any_wait_timeout,
            profit_missing=profit_missing,
            sla_semantics_missing=sla_semantics_missing and bool(wait_horizons),
            forecast_not_ready=forecast_not_ready,
            safe_current=safe_current is not None,
            manual_review_seen=manual_review_seen,
            recommendation=recommendation,
        )
        if status is DispatchAdviceStatus.MANUAL_LOAD_REVIEW:
            recommendation = None
        if status is DispatchAdviceStatus.PROFIT_NOT_DETERMINABLE:
            recommendation = None
        return DispatchAdvice.create(
            contract_version=DISPATCH_ADVICE_V3_VERSION,
            status=status,
            source_snapshot_sha256=snapshot.snapshot_sha256,
            recommended_alternative_id=(
                None if recommendation is None else recommendation.alternative_id
            ),
            alternatives=alternatives,
            forecast_scenario_set_sha256=(
                None if forecast_set is None else forecast_set.forecast_scenario_set_sha256
            ),
            economics_version=self.economics_version,
            business_contract_version=self.business_contract_version,
            solver_config_sha256=self.solver_config_sha256,
            generated_at=decision_at,
            valid_until=decision_at + timedelta(minutes=self.heartbeat_minutes),
            evidence_label=snapshot.evidence_label,
        )

    def prepare_current_candidate(
        self,
        snapshot: DecisionSnapshotRecord,
    ) -> CurrentAllocationValidation | None:
        """Return the best known-profit safe shortlist candidate before freezing."""
        if not isinstance(snapshot, DecisionSnapshotRecord):
            raise RollingDispatchAdvisorError("decision_snapshot_record_required")
        decision_at = _aware_time(snapshot.decision_at, "snapshot_decision_at")
        if decision_at is None:
            raise RollingDispatchAdvisorError("snapshot_decision_at_required")
        _, (safe_current, _) = self._prepare_current(snapshot)
        return None if safe_current is None else safe_current[1]

    def _validated_current_allocation(
        self,
        *,
        snapshot: DecisionSnapshotRecord,
        current_result: CapacityOptimizationResult,
    ) -> tuple[
        tuple[CapacityAllocation, CurrentAllocationValidation] | None,
        bool,
    ]:
        manual_review_seen = False
        best = None
        best_rank = None
        unknown_cost_fallback = None
        for allocation in current_result.allocations:
            validation = self.current_validator(
                snapshot=snapshot,
                allocation=allocation,
            )
            if not isinstance(validation, CurrentAllocationValidation):
                raise RollingDispatchAdvisorError("current_validator_result_contract_invalid")
            if (
                validation.status == "SAFE"
                and validation.allocation_sha256 != allocation.allocation_sha256
                and validation.validated_allocation is None
            ):
                raise RollingDispatchAdvisorError("current_validation_allocation_mismatch")
            if validation.status == "SAFE":
                validated_allocation = validation.validated_allocation or allocation
                if validation.allocation_sha256 != validated_allocation.allocation_sha256:
                    raise RollingDispatchAdvisorError("current_validation_allocation_mismatch")
                candidate = (validated_allocation, validation)
                if len(current_result.allocations) == 1:
                    return candidate, manual_review_seen
                economics = self._evaluate_economics(
                    snapshot=snapshot,
                    branch="NOW_IMMEDIATE",
                    horizon_minutes=0,
                    quantile_label=None,
                    forecast_scenario=None,
                    forecast_constraints=None,
                    vehicle_scenario=None,
                    capacity_result_sha256=current_result.result_sha256,
                    allocation=validated_allocation,
                )
                if economics.profit_result.status != "KNOWN":
                    if unknown_cost_fallback is None:
                        unknown_cost_fallback = candidate
                    continue
                profit = economics.profit_result.total.arithmetic_value()
                # Opt-in contract: the capacity objective includes all revenue
                # and the final ledger only adds non-negative costs. A safe
                # plan reaching the proven global capacity optimum cannot be
                # improved by additional expensive geometric validations.
                if (
                    self.capacity_profit_upper_bound
                    and current_result.status == "OPTIMAL"
                    and validated_allocation.allocation_sha256 == allocation.allocation_sha256
                    and allocation is current_result.allocations[0]
                    and profit == allocation.contribution_profit_yuan
                ):
                    return candidate, manual_review_seen
                rank = (
                    -profit,
                    validated_allocation.vehicle_count,
                    validated_allocation.state_change_count,
                    validated_allocation.current_order_quantities,
                    validated_allocation.vehicle_instance_ids,
                    validated_allocation.allocation_sha256,
                )
                if best_rank is None or rank < best_rank:
                    best, best_rank = candidate, rank
            if validation.status == "MANUAL_REVIEW":
                manual_review_seen = True
        return best or unknown_cost_fallback, manual_review_seen

    @staticmethod
    def _normalize_horizons(values: Sequence[int]) -> tuple[int, ...]:
        if isinstance(values, (str, bytes)):
            raise RollingDispatchAdvisorError("rolling_horizons_invalid")
        try:
            horizons = tuple(values)
        except TypeError as exc:
            raise RollingDispatchAdvisorError("rolling_horizons_invalid") from exc
        if 0 not in horizons:
            raise RollingDispatchAdvisorError("dispatch_now_horizon_required")
        if (
            not horizons
            or any(
                isinstance(value, bool) or not isinstance(value, int) or value < 0
                for value in horizons
            )
            or len(set(horizons)) != len(horizons)
        ):
            raise RollingDispatchAdvisorError("rolling_horizons_invalid")
        return tuple(sorted(horizons))

    def _solve_capacity(
        self,
        *,
        orders: Sequence[Mapping[str, Any]],
        vehicles: Sequence[Mapping[str, Any]],
        decision_at: datetime,
    ) -> CapacityOptimizationResult:
        result = self.capacity_optimizer.solve_top_k(
            orders=orders,
            vehicles=vehicles,
            decision_at=decision_at,
            top_k=self.top_k,
            time_budget_seconds=self.time_budget_seconds,
            **(
                {"candidate_diversity": self.candidate_diversity}
                if self.candidate_diversity != "QUANTITY"
                else {}
            ),
        )
        if not isinstance(result, CapacityOptimizationResult):
            raise RollingDispatchAdvisorError("capacity_optimizer_result_contract_invalid")
        return result

    def _evaluate_economics(
        self,
        *,
        snapshot: DecisionSnapshotRecord,
        branch: str,
        horizon_minutes: int,
        quantile_label: str | None,
        forecast_scenario: Any,
        forecast_constraints: Any,
        vehicle_scenario: Any,
        capacity_result_sha256: str,
        allocation: CapacityAllocation,
    ) -> DispatchEconomicsScenario:
        result = self.economics_evaluator(
            snapshot=snapshot,
            branch=branch,
            horizon_minutes=horizon_minutes,
            quantile_label=quantile_label,
            forecast_scenario=forecast_scenario,
            forecast_constraints=forecast_constraints,
            vehicle_scenario=vehicle_scenario,
            capacity_result_sha256=capacity_result_sha256,
            allocation=allocation,
        )
        if not isinstance(result, DispatchEconomicsScenario):
            raise RollingDispatchAdvisorError("economics_evaluator_result_contract_invalid")
        expected = {
            "branch": branch,
            "horizon_minutes": horizon_minutes,
            "quantile_label": quantile_label,
            "source_snapshot_sha256": snapshot.snapshot_sha256,
            "forecast_scenario_sha256": (
                None if forecast_scenario is None else forecast_scenario.forecast_scenario_sha256
            ),
            "forecast_cargo_constraints_sha256": (
                None if forecast_constraints is None else forecast_constraints.constraint_set_sha256
            ),
            "vehicle_scenario_sha256": (
                None if vehicle_scenario is None else vehicle_scenario.vehicle_scenario_sha256
            ),
            "capacity_result_sha256": capacity_result_sha256,
            "allocation_sha256": allocation.allocation_sha256,
        }
        for field, value in expected.items():
            if getattr(result, field) != value:
                raise RollingDispatchAdvisorError(f"economics_{field}_mismatch")
        try:
            verified = DispatchEconomicsScenario.from_dict(result.to_dict())
        except ValueError as exc:
            raise RollingDispatchAdvisorError(
                "economics_evaluator_result_contract_invalid"
            ) from exc
        if verified != result:
            raise RollingDispatchAdvisorError("economics_evaluator_result_contract_invalid")
        return result

    def _resolve_recourse_scenario(
        self,
        *,
        snapshot: DecisionSnapshotRecord,
        forecast_scenario: ForecastScenario,
    ) -> tuple[ForecastCargoConstraintSet, VehicleAvailabilityScenario]:
        result = self.recourse_scenario_resolver(
            snapshot=snapshot,
            forecast_scenario=forecast_scenario,
        )
        if not isinstance(result, tuple) or len(result) != 2:
            raise RollingDispatchAdvisorError("recourse_scenario_resolver_result_invalid")
        constraints, vehicles = result
        if not isinstance(constraints, ForecastCargoConstraintSet) or not isinstance(
            vehicles, VehicleAvailabilityScenario
        ):
            raise RollingDispatchAdvisorError("recourse_scenario_resolver_result_invalid")
        if (
            constraints.source_forecast_scenario_sha256
            != forecast_scenario.forecast_scenario_sha256
        ):
            raise RollingDispatchAdvisorError("recourse_constraint_forecast_mismatch")
        if vehicles.source_snapshot_sha256 != snapshot.snapshot_sha256:
            raise RollingDispatchAdvisorError("recourse_vehicle_snapshot_mismatch")
        if vehicles.forecast_scenario_sha256 != forecast_scenario.forecast_scenario_sha256:
            raise RollingDispatchAdvisorError("recourse_vehicle_forecast_mismatch")
        expected_action_at = snapshot.decision_at + timedelta(
            minutes=forecast_scenario.horizon_minutes
        )
        if vehicles.action_at != expected_action_at:
            raise RollingDispatchAdvisorError("recourse_vehicle_action_at_mismatch")
        try:
            verified_constraints = ForecastCargoConstraintSet.from_dict(
                constraints.to_dict(),
                forecast_scenario=forecast_scenario,
            )
            verified_vehicles = VehicleAvailabilityScenario.from_dict(
                vehicles.to_dict(),
                snapshot=snapshot,
            )
        except ValueError as exc:
            raise RollingDispatchAdvisorError("recourse_scenario_resolver_result_invalid") from exc
        if verified_constraints != constraints or verified_vehicles != vehicles:
            raise RollingDispatchAdvisorError("recourse_scenario_resolver_result_invalid")
        return constraints, vehicles

    @staticmethod
    def _current_alternative(
        *,
        allocation: CapacityAllocation,
        validation: CurrentAllocationValidation,
        cost_complete: bool,
        contribution_profit_yuan: float | None,
        optimizer_reason_codes: Sequence[str],
    ) -> DispatchAlternative:
        profit = contribution_profit_yuan if cost_complete else None
        return DispatchAlternative.create(
            contract_version=DISPATCH_ALTERNATIVE_V3_VERSION,
            matched_recourse_status="NOT_APPLICABLE",
            matched_recourse_points=(),
            alternative_id=f"ALT-NOW-{validation.candidate_id}",
            action=DecisionActionType.DISPATCH_NOW,
            wait_minutes=None,
            candidate_id=validation.candidate_id,
            current_order_ids=allocation.current_order_ids,
            current_cargo_ids=validation.current_cargo_ids,
            current_cargo_piece_count=len(validation.current_cargo_ids),
            vehicle_instance_ids=allocation.vehicle_instance_ids,
            vehicle_type_ids=allocation.vehicle_type_ids,
            forecast_additional_cargo_count=None,
            forecast_additional_volume_m3=None,
            forecast_additional_weight_kg=None,
            forecast_additional_revenue_yuan=None,
            contribution_profit_p10_yuan=profit,
            contribution_profit_p50_yuan=profit,
            contribution_profit_p90_yuan=profit,
            incremental_profit_vs_now_p50_yuan=(0.0 if cost_complete else None),
            sla_breach_probability=0.0,
            cost_completeness=("COMPLETE" if cost_complete else "MISSING_REQUIRED"),
            feasibility_scope=FeasibilityScope.CURRENT_3D_RULE_VERIFIED,
            reason_codes=tuple(
                sorted(
                    set(
                        ("CURRENT_CAPACITY_PRESELECT",)
                        + validation.reason_codes
                        + tuple(optimizer_reason_codes)
                    )
                )
            ),
        )

    def _wait_alternative(
        self,
        *,
        snapshot: DecisionSnapshotRecord,
        active_orders: Sequence[Mapping[str, Any]],
        forecast_set: ForecastScenarioSet,
        resolved_scenarios: Sequence[
            tuple[ForecastScenario, ForecastCargoConstraintSet, VehicleAvailabilityScenario]
        ],
        wait_minutes: int,
        safe_current: tuple[CapacityAllocation, CurrentAllocationValidation] | None,
        current_economics: DispatchEconomicsScenario | None,
    ) -> tuple[DispatchAlternative, int, int, bool, str] | None:
        scenarios = tuple(item[0] for item in resolved_scenarios)
        resolved_by_label = {item[0].quantile_label: item for item in resolved_scenarios}
        scenario_by_label = {item.quantile_label: item for item in scenarios}
        if len(scenarios) != 3 or set(scenario_by_label) != {"P10", "P50", "P90"}:
            raise RollingDispatchAdvisorError("wait_forecast_scenarios_incomplete")
        scenarios = tuple(scenario_by_label[label] for label in ("P10", "P50", "P90"))
        wait_profit_by_label: dict[str, float] = {}
        allocation_by_label: dict[str, CapacityAllocation | None] = {}
        points: list[MatchedRecoursePoint] = []
        matched_ready = safe_current is not None and current_economics is not None
        state = "KNOWN"
        for scenario in scenarios:
            _, constraints, vehicle_scenario = resolved_by_label[scenario.quantile_label]
            orders, vehicles, action_at = project_recourse_input(
                snapshot,
                "WAIT_DISPATCH",
                wait_minutes,
                constraints,
                vehicle_scenario,
            )
            result = self._solve_capacity(
                orders=orders,
                vehicles=vehicles,
                decision_at=action_at,
            )
            allocation = None
            if result.status == "TIME_BUDGET_EXCEEDED":
                state = "TIME_BUDGET_EXCEEDED"
            wait_economics = None
            if result.status == "PROFIT_NOT_DETERMINABLE" and not result.allocations:
                state = "PROFIT_NOT_DETERMINABLE"
                allocation_by_label[scenario.quantile_label] = None
            elif result.allocations:
                allocation = result.allocations[0]
                wait_economics = self._evaluate_economics(
                    snapshot=snapshot,
                    branch="WAIT_DISPATCH",
                    horizon_minutes=wait_minutes,
                    quantile_label=scenario.quantile_label,
                    forecast_scenario=scenario,
                    forecast_constraints=constraints,
                    vehicle_scenario=vehicle_scenario,
                    capacity_result_sha256=result.result_sha256,
                    allocation=allocation,
                )
                if wait_economics.profit_result.status == "KNOWN":
                    wait_profit = wait_economics.profit_result.total.arithmetic_value()
                else:
                    state = "PROFIT_NOT_DETERMINABLE"
            else:
                return None
            allocation_by_label[scenario.quantile_label] = allocation
            if wait_economics is not None and wait_economics.profit_result.status == "KNOWN":
                wait_profit_by_label[scenario.quantile_label] = wait_profit

            if matched_ready:
                recourse_orders, recourse_vehicles, recourse_at = project_recourse_input(
                    snapshot,
                    "NOW_RECOURSE",
                    wait_minutes,
                    constraints,
                    vehicle_scenario,
                    immediate_allocation={
                        "source_snapshot_sha256": snapshot.snapshot_sha256,
                        "allocation": safe_current[0],
                        "validation": safe_current[1],
                    },
                )
                recourse_result = self._solve_capacity(
                    orders=recourse_orders,
                    vehicles=recourse_vehicles,
                    decision_at=recourse_at,
                )
                if recourse_result.status == "TIME_BUDGET_EXCEEDED":
                    state = "TIME_BUDGET_EXCEEDED"
                if not recourse_result.allocations:
                    matched_ready = False
                    points.clear()
                    state = "PROFIT_NOT_DETERMINABLE"
                    continue
                recourse_economics = self._evaluate_economics(
                    snapshot=snapshot,
                    branch="NOW_RECOURSE",
                    horizon_minutes=wait_minutes,
                    quantile_label=scenario.quantile_label,
                    forecast_scenario=scenario,
                    forecast_constraints=constraints,
                    vehicle_scenario=vehicle_scenario,
                    capacity_result_sha256=recourse_result.result_sha256,
                    allocation=recourse_result.allocations[0],
                )
                wait_profit_value = (
                    None
                    if wait_economics is None or wait_economics.profit_result.status != "KNOWN"
                    else wait_economics.profit_result.total.arithmetic_value()
                )
                current_profit_value = (
                    None
                    if current_economics.profit_result.status != "KNOWN"
                    else current_economics.profit_result.total.arithmetic_value()
                )
                recourse_profit_value = (
                    None
                    if recourse_economics.profit_result.status != "KNOWN"
                    else recourse_economics.profit_result.total.arithmetic_value()
                )
                if None in (wait_profit_value, current_profit_value, recourse_profit_value):
                    state = "PROFIT_NOT_DETERMINABLE"
                points.append(
                    MatchedRecoursePoint.create(
                        quantile_label=scenario.quantile_label,
                        wait_economics_sha256=wait_economics.economics_scenario_sha256,
                        now_immediate_economics_sha256=current_economics.economics_scenario_sha256,
                        now_recourse_economics_sha256=recourse_economics.economics_scenario_sha256,
                        wait_profit_yuan=wait_profit_value,
                        now_immediate_profit_yuan=current_profit_value,
                        now_recourse_profit_yuan=recourse_profit_value,
                    )
                )
        nominal = next(item for item in scenarios if item.quantile_label == "P50")
        nominal_allocation = allocation_by_label.get("P50")
        matched_status = "READY" if matched_ready and len(points) == 3 else "BASELINE_NOT_READY"
        cost_complete = matched_status == "READY" and all(
            point.pairwise_gain_yuan is not None for point in points
        )
        if cost_complete:
            point_by_label = {point.quantile_label: point for point in points}
            p10 = point_by_label["P10"].wait_profit_yuan
            p50 = point_by_label["P50"].wait_profit_yuan
            p90 = point_by_label["P90"].wait_profit_yuan
            incremental = point_by_label["P50"].pairwise_gain_yuan
        else:
            p10 = p50 = p90 = incremental = None
        sla_probability = (
            0.0
            if nominal.forecast_cargo_count == 0
            else min(
                1.0,
                nominal.deadline_within_window_count / nominal.forecast_cargo_count,
            )
        )
        sla_ok = sla_probability <= self.sla_breach_probability_limit
        vehicle_ok = (
            nominal.vehicle_available_probability >= self.minimum_vehicle_availability_probability
        )
        gain_ok = incremental is not None and incremental >= self.minimum_actionable_gain_yuan
        reason_codes = [
            "WAIT_SCENARIO_EVALUATED",
            "HISTORICAL_QUANTILE_SCENARIOS",
            f"FORECAST_CALIBRATION_{forecast_set.calibration_status}",
        ]
        reason_codes.append("SLA_RISK_WITHIN_LIMIT" if sla_ok else "SLA_RISK_EXCEEDS_LIMIT")
        reason_codes.append(
            "VEHICLE_AVAILABILITY_WITHIN_LIMIT"
            if vehicle_ok
            else "VEHICLE_AVAILABILITY_BELOW_LIMIT"
        )
        if matched_status == "BASELINE_NOT_READY":
            reason_codes.append("MATCHED_NOW_BASELINE_NOT_READY")
        elif not cost_complete:
            reason_codes.append("MATCHED_RECOURSE_PROFIT_NOT_DETERMINABLE")
        reason_codes.append(
            "EXPECTED_GAIN_ACTIONABLE" if gain_ok else "EXPECTED_GAIN_BELOW_THRESHOLD"
        )
        selected_order_ids = (
            () if nominal_allocation is None else nominal_allocation.current_order_ids
        )
        current_cargo_ids = self._cargo_ids_for_orders(
            active_orders,
            selected_order_ids,
        )
        vehicle_type_ids = () if nominal_allocation is None else nominal_allocation.vehicle_type_ids
        alternative = DispatchAlternative.create(
            contract_version=DISPATCH_ALTERNATIVE_V3_VERSION,
            matched_recourse_status=matched_status,
            matched_recourse_points=(points if matched_status == "READY" else ()),
            alternative_id=f"ALT-WAIT-{wait_minutes:04d}",
            action=DecisionActionType.WAIT,
            wait_minutes=wait_minutes,
            candidate_id=None,
            current_order_ids=selected_order_ids,
            current_cargo_ids=current_cargo_ids,
            current_cargo_piece_count=len(current_cargo_ids),
            vehicle_instance_ids=(),
            vehicle_type_ids=vehicle_type_ids,
            forecast_additional_cargo_count=nominal.forecast_cargo_count,
            forecast_additional_volume_m3=nominal.forecast_volume_m3,
            forecast_additional_weight_kg=nominal.forecast_weight_kg,
            forecast_additional_revenue_yuan=nominal.forecast_revenue_yuan,
            contribution_profit_p10_yuan=p10,
            contribution_profit_p50_yuan=p50,
            contribution_profit_p90_yuan=p90,
            incremental_profit_vs_now_p50_yuan=incremental,
            sla_breach_probability=sla_probability,
            cost_completeness=("COMPLETE" if cost_complete else "MISSING_REQUIRED"),
            feasibility_scope=FeasibilityScope.CAPACITY_ECONOMIC_FORECAST,
            reason_codes=reason_codes,
        )
        eligible = cost_complete and sla_ok and vehicle_ok and gain_ok
        return (
            alternative,
            0 if nominal_allocation is None else nominal_allocation.vehicle_count,
            0 if nominal_allocation is None else nominal_allocation.state_change_count,
            eligible,
            state,
        )

    @staticmethod
    def _forecast_bucket(
        scenario: ForecastScenario,
        *,
        lane_id: str,
        active_orders: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any] | None:
        if scenario.forecast_cargo_count == 0:
            return None
        if scenario.forecast_volume_m3 <= 0 or scenario.forecast_weight_kg <= 0:
            raise RollingDispatchAdvisorError(
                "positive_forecast_geometry_required_for_positive_count"
            )
        pooling_group = next(
            (
                str(order.get("pooling_group"))
                for order in active_orders
                if order.get("pooling_group")
            ),
            "GENERAL",
        )
        return {
            "forecast_bucket_key": (f"{scenario.forecast_bucket_key}|{scenario.quantile_label}"),
            "lane_id": lane_id,
            "quantity": scenario.forecast_cargo_count,
            "unit_volume_m3": (scenario.forecast_volume_m3 / scenario.forecast_cargo_count),
            "unit_weight_kg": (scenario.forecast_weight_kg / scenario.forecast_cargo_count),
            "unit_revenue": MoneyAmount.known(
                scenario.forecast_revenue_yuan / scenario.forecast_cargo_count,
                scenario.forecast_scenario_sha256,
            ),
            "unit_attributable_cost": MoneyAmount.missing(),
            "allow_split": True,
            "pooling_group": pooling_group,
            "must_dispatch_by": None,
            "forbidden_vehicle_type_ids": (),
            "incompatible_order_ids": (),
        }

    @staticmethod
    def _crosses_hard_deadline(
        orders: Sequence[Mapping[str, Any]],
        action_at: datetime,
    ) -> bool:
        for order in orders:
            deadline = _aware_time(
                order.get("must_dispatch_by"),
                "order_must_dispatch_by",
                optional=True,
            )
            if deadline is not None and deadline < action_at:
                return True
        return False

    @staticmethod
    def _cargo_ids_for_orders(
        orders: Sequence[Mapping[str, Any]],
        order_ids: Sequence[str],
    ) -> tuple[str, ...]:
        selected = set(order_ids)
        cargo_ids = []
        for order in orders:
            if str(order.get("order_id")) not in selected:
                continue
            raw = order.get("cargo_ids") or ()
            if isinstance(raw, (str, bytes)):
                raise RollingDispatchAdvisorError("order_cargo_ids_invalid")
            cargo_ids.extend(str(value) for value in raw)
        return _unique_sorted_text(cargo_ids, "order_cargo_ids_invalid")

    @staticmethod
    def _recommend(
        alternatives: Sequence[_RankableAlternative],
    ) -> DispatchAlternative | None:
        eligible = tuple(item for item in alternatives if item.eligible)
        safe_now = tuple(
            item for item in eligible if item.alternative.action is DecisionActionType.DISPATCH_NOW
        )
        eligible_wait = tuple(
            item for item in eligible if item.alternative.action is DecisionActionType.WAIT
        )
        if not eligible_wait:
            return None if not safe_now else safe_now[0].alternative

        def key(item: _RankableAlternative):
            alternative = item.alternative
            point_by_label = {
                point.quantile_label: point for point in alternative.matched_recourse_points
            }
            return (
                -float(alternative.incremental_profit_vs_now_p50_yuan),
                -float(point_by_label["P10"].pairwise_gain_yuan),
                int(alternative.wait_minutes),
                item.vehicle_count,
                item.state_change_count,
                alternative.alternative_id,
            )

        return min(eligible_wait, key=key).alternative

    @staticmethod
    def _status(
        *,
        current_timeout: bool,
        wait_timeout: bool,
        profit_missing: bool,
        sla_semantics_missing: bool,
        forecast_not_ready: bool,
        safe_current: bool,
        manual_review_seen: bool,
        recommendation: DispatchAlternative | None,
    ) -> DispatchAdviceStatus:
        if current_timeout or wait_timeout:
            return DispatchAdviceStatus.TIME_BUDGET_EXCEEDED
        if profit_missing:
            return DispatchAdviceStatus.PROFIT_NOT_DETERMINABLE
        if sla_semantics_missing:
            return DispatchAdviceStatus.SLA_SEMANTICS_MISSING
        if forecast_not_ready:
            if not safe_current and manual_review_seen:
                return DispatchAdviceStatus.MANUAL_LOAD_REVIEW
            return DispatchAdviceStatus.FORECAST_NOT_READY
        if recommendation is None:
            if manual_review_seen:
                return DispatchAdviceStatus.MANUAL_LOAD_REVIEW
            return DispatchAdviceStatus.NO_SAFE_DISPATCH_CANDIDATE
        return DispatchAdviceStatus.ADVICE_READY


__all__ = [
    "CurrentAllocationValidation",
    "RollingDispatchAdvisor",
    "RollingDispatchAdvisorError",
]
