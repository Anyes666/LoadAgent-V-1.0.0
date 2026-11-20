"""Pure matched-recourse projection into capacity optimizer inputs."""

from __future__ import annotations

from datetime import timedelta
import math
from typing import Any, Mapping

from src.loadagent.application.dispatch.capacity_revenue_optimizer import CapacityAllocation
from src.loadagent.application.dispatch.contracts import CurrentAllocationValidation
from src.loadagent.domain.decision_snapshot import DecisionSnapshotRecord
from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.domain.recourse_contracts import (
    ForecastCargoConstraintSet,
    VehicleAvailabilityScenario,
)


class RecourseProjectionError(ValueError):
    """Raised when recourse inputs cannot be matched without assumptions."""


def _current_orders(snapshot: DecisionSnapshotRecord) -> list[dict[str, Any]]:
    result = []
    seen = set()
    seen_cargo_ids = set()
    for value in snapshot.active_orders:
        row = dict(value)
        order_id = str(row.get("order_id") or "").strip()
        quantity = row.get("quantity")
        obligation = str(row.get("recourse_obligation") or "").strip().upper()
        if not order_id or order_id in seen:
            raise RecourseProjectionError("snapshot_order_ids_invalid")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise RecourseProjectionError("snapshot_order_quantity_required")
        if obligation not in {"MUST", "DEFER"}:
            raise RecourseProjectionError("snapshot_recourse_obligation_required")
        cargo_ids = tuple(str(item).strip() for item in row.get("cargo_ids") or ())
        if (
            len(cargo_ids) != quantity
            or any(not item for item in cargo_ids)
            or len(set(cargo_ids)) != len(cargo_ids)
            or any(item in seen_cargo_ids for item in cargo_ids)
        ):
            raise RecourseProjectionError("snapshot_cargo_ids_invalid")
        seen_cargo_ids.update(cargo_ids)
        row["recourse_obligation"] = obligation
        row["cargo_ids"] = cargo_ids
        seen.add(order_id)
        result.append(row)
    return result


def _forecast_orders(
    snapshot: DecisionSnapshotRecord, constraints: ForecastCargoConstraintSet
) -> list[dict[str, Any]]:
    if not snapshot.lane_id:
        raise RecourseProjectionError("snapshot_lane_id_required")
    return [
        {
            "forecast_bucket_key": bucket.forecast_bucket_key,
            "lane_id": snapshot.lane_id,
            "service_level": bucket.service_level,
            "cargo_category": bucket.cargo_category,
            "quantity": bucket.quantity,
            "unit_volume_m3": bucket.unit_volume_m3,
            "unit_weight_kg": bucket.unit_weight_kg,
            "unit_revenue": bucket.unit_revenue,
            "unit_attributable_cost": bucket.unit_attributable_cost,
            "allow_split": bucket.allow_split,
            "pooling_group": bucket.pooling_group,
            "must_dispatch_by": None,
            "forbidden_vehicle_type_ids": bucket.forbidden_vehicle_type_ids,
            "incompatible_order_ids": bucket.incompatible_forecast_bucket_keys,
        }
        for bucket in constraints.buckets
    ]


def _scenario_vehicles(
    snapshot: DecisionSnapshotRecord, scenario: VehicleAvailabilityScenario
) -> list[dict[str, Any]]:
    by_id = {
        str(row.get("vehicle_instance_id") or ""): dict(row) for row in snapshot.available_vehicles
    }
    result = []
    for vehicle_id in scenario.available_vehicle_instance_ids:
        row = by_id.get(vehicle_id)
        if row is None:
            raise RecourseProjectionError("vehicle_id_not_in_snapshot")
        result.append(row)
    return result


def _validated_immediate(
    value: Any, snapshot: DecisionSnapshotRecord
) -> tuple[CapacityAllocation, CurrentAllocationValidation]:
    if not isinstance(value, Mapping):
        raise RecourseProjectionError("immediate_allocation_evidence_required")
    if value.get("source_snapshot_sha256") != snapshot.snapshot_sha256:
        raise RecourseProjectionError("immediate_allocation_snapshot_mismatch")
    allocation = value.get("allocation")
    validation = value.get("validation")
    if not isinstance(allocation, CapacityAllocation):
        raise RecourseProjectionError("immediate_capacity_allocation_required")
    if not isinstance(validation, CurrentAllocationValidation) or validation.status != "SAFE":
        raise RecourseProjectionError("immediate_allocation_validation_required")
    if allocation.allocation_sha256 != canonical_sha256(allocation.body()):
        raise RecourseProjectionError("immediate_allocation_hash_mismatch")
    if validation.allocation_sha256 != allocation.allocation_sha256:
        raise RecourseProjectionError("immediate_allocation_validation_mismatch")
    _validate_allocation_consistency(allocation)
    if allocation.forecast_bucket_quantities:
        raise RecourseProjectionError("immediate_allocation_forecast_cargo_forbidden")
    if not validation.candidate_id or not validation.post_check_sha256:
        raise RecourseProjectionError("immediate_allocation_full_post_check_required")
    return allocation, validation


def _quantity_totals(assignments, field: str) -> tuple[tuple[str, int], ...]:
    totals: dict[str, int] = {}
    for assignment in assignments:
        for key, quantity in getattr(assignment, field):
            if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
                raise RecourseProjectionError("allocation_assignment_quantity_invalid")
            totals[str(key)] = totals.get(str(key), 0) + quantity
    return tuple(sorted(totals.items()))


def _validate_allocation_consistency(allocation: CapacityAllocation) -> None:
    assignments = tuple(allocation.vehicle_assignments)
    assignment_ids = tuple(item.vehicle_instance_id for item in assignments)
    if len(set(assignment_ids)) != len(assignment_ids):
        raise RecourseProjectionError("allocation_assignment_vehicle_ids_duplicate")
    if tuple(sorted(assignment_ids)) != tuple(sorted(allocation.vehicle_instance_ids)):
        raise RecourseProjectionError("allocation_assignment_vehicle_ids_mismatch")
    assignment_types = tuple(sorted({item.vehicle_type_id for item in assignments}))
    if assignment_types != tuple(sorted(allocation.vehicle_type_ids)):
        raise RecourseProjectionError("allocation_assignment_vehicle_types_mismatch")
    if _quantity_totals(assignments, "current_order_quantities") != tuple(
        sorted(allocation.current_order_quantities)
    ):
        raise RecourseProjectionError("allocation_assignment_quantity_mismatch")
    if _quantity_totals(assignments, "forecast_bucket_quantities") != tuple(
        sorted(allocation.forecast_bucket_quantities)
    ):
        raise RecourseProjectionError("allocation_assignment_forecast_quantity_mismatch")
    cargo_count = sum(quantity for _, quantity in allocation.current_order_quantities) + sum(
        quantity for _, quantity in allocation.forecast_bucket_quantities
    )
    if allocation.total_cargo_piece_count != cargo_count:
        raise RecourseProjectionError("allocation_total_cargo_piece_count_mismatch")
    if not math.isclose(
        allocation.total_volume_m3,
        math.fsum(item.used_volume_m3 for item in assignments),
        rel_tol=1e-9,
        abs_tol=1e-6,
    ):
        raise RecourseProjectionError("allocation_total_volume_mismatch")
    if not math.isclose(
        allocation.total_weight_kg,
        math.fsum(item.used_weight_kg for item in assignments),
        rel_tol=1e-9,
        abs_tol=1e-6,
    ):
        raise RecourseProjectionError("allocation_total_weight_mismatch")
    if allocation.vehicle_count != len(assignments):
        raise RecourseProjectionError("allocation_vehicle_count_mismatch")
    expected_profit = (
        allocation.revenue_yuan
        + allocation.backhaul_expected_revenue_yuan
        - allocation.attributable_order_cost_yuan
        - allocation.vehicle_cost_yuan
        - allocation.incremental_return_cost_yuan
    )
    if not math.isclose(
        allocation.contribution_profit_yuan,
        expected_profit,
        rel_tol=1e-9,
        abs_tol=1e-6,
    ):
        raise RecourseProjectionError("allocation_profit_arithmetic_mismatch")


def _subtract_immediate(
    orders: list[dict[str, Any]],
    allocation: CapacityAllocation,
    validation: CurrentAllocationValidation,
) -> list[dict[str, Any]]:
    allocated = dict(allocation.current_order_quantities)
    if len(allocated) != len(allocation.current_order_quantities):
        raise RecourseProjectionError("immediate_order_quantity_duplicate")
    validated_cargo = set(validation.current_cargo_ids)
    if len(validated_cargo) != len(validation.current_cargo_ids):
        raise RecourseProjectionError("validated_cargo_ids_duplicate")
    expected_total = sum(allocated.values())
    if expected_total != len(validated_cargo):
        raise RecourseProjectionError("validated_cargo_quantity_mismatch")
    result = []
    known_orders = {str(row["order_id"]) for row in orders}
    if set(allocated) - known_orders:
        raise RecourseProjectionError("immediate_order_not_in_snapshot")
    all_snapshot_cargo = {str(item) for row in orders for item in row["cargo_ids"]}
    if not validated_cargo <= all_snapshot_cargo:
        raise RecourseProjectionError("validated_cargo_not_in_snapshot")
    for row in orders:
        order_id = str(row["order_id"])
        amount = allocated.get(order_id, 0)
        if (
            isinstance(amount, bool)
            or not isinstance(amount, int)
            or amount < 0
            or amount > row["quantity"]
        ):
            raise RecourseProjectionError("immediate_order_quantity_invalid")
        row_cargo = tuple(str(item) for item in row["cargo_ids"])
        removed = tuple(item for item in row_cargo if item in validated_cargo)
        if len(removed) != amount:
            raise RecourseProjectionError("validated_cargo_order_quantity_mismatch")
        remaining = tuple(item for item in row_cargo if item not in validated_cargo)
        remaining_quantity = row["quantity"] - amount
        if remaining_quantity:
            updated = dict(row)
            updated["quantity"] = remaining_quantity
            updated["cargo_ids"] = remaining
            result.append(updated)
    if sum(row["quantity"] for row in orders) != expected_total + sum(
        row["quantity"] for row in result
    ):
        raise RecourseProjectionError("recourse_cargo_conservation_failed")
    return result


def project_recourse_input(
    snapshot: DecisionSnapshotRecord,
    branch: str,
    horizon_minutes: int,
    forecast_constraints: ForecastCargoConstraintSet,
    vehicle_scenario: VehicleAvailabilityScenario,
    immediate_allocation: Any = None,
) -> tuple[tuple[Mapping[str, Any], ...], tuple[Mapping[str, Any], ...], Any]:
    """Project one frozen WAIT or NOW_RECOURSE branch without runtime state."""
    if not isinstance(snapshot, DecisionSnapshotRecord):
        raise RecourseProjectionError("decision_snapshot_required")
    resolved_branch = str(branch or "").strip().upper()
    if resolved_branch not in {"WAIT_DISPATCH", "NOW_RECOURSE"}:
        raise RecourseProjectionError("recourse_branch_invalid")
    if (
        isinstance(horizon_minutes, bool)
        or not isinstance(horizon_minutes, int)
        or horizon_minutes <= 0
    ):
        raise RecourseProjectionError("recourse_horizon_positive_integer_required")
    if (
        not isinstance(forecast_constraints, ForecastCargoConstraintSet)
        or forecast_constraints.status != "READY"
    ):
        raise RecourseProjectionError("forecast_constraints_not_ready")
    if (
        not isinstance(vehicle_scenario, VehicleAvailabilityScenario)
        or vehicle_scenario.status != "READY"
    ):
        raise RecourseProjectionError("vehicle_scenario_not_ready")
    if vehicle_scenario.source_snapshot_sha256 != snapshot.snapshot_sha256:
        raise RecourseProjectionError("vehicle_scenario_snapshot_mismatch")
    if (
        vehicle_scenario.forecast_scenario_sha256
        != forecast_constraints.source_forecast_scenario_sha256
    ):
        raise RecourseProjectionError("matched_forecast_scenario_required")
    decision_at = snapshot.decision_at + timedelta(minutes=horizon_minutes)
    if vehicle_scenario.action_at != decision_at:
        raise RecourseProjectionError("vehicle_scenario_action_at_mismatch")

    current = _current_orders(snapshot)
    vehicles = _scenario_vehicles(snapshot, vehicle_scenario)
    if resolved_branch == "NOW_RECOURSE":
        allocation, validation = _validated_immediate(immediate_allocation, snapshot)
        current = _subtract_immediate(current, allocation, validation)
        used = set(allocation.vehicle_instance_ids)
        if not used <= {str(row["vehicle_instance_id"]) for row in vehicles}:
            raise RecourseProjectionError("immediate_vehicle_not_in_scenario")
        vehicles = [row for row in vehicles if str(row["vehicle_instance_id"]) not in used]
    elif immediate_allocation is not None:
        raise RecourseProjectionError("wait_immediate_allocation_forbidden")

    orders = current + _forecast_orders(snapshot, forecast_constraints)
    return tuple(orders), tuple(vehicles), decision_at


__all__ = ["RecourseProjectionError", "project_recourse_input"]
