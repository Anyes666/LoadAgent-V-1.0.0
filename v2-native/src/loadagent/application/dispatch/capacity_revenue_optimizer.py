"""Deterministic capacity and contribution-profit preselection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
import time
from typing import Any, Mapping, Sequence

from ortools.sat.python import cp_model

from src.loadagent.domain.operational_contracts import (
    MoneyAmount,
    ValueStatus,
    canonical_sha256,
)


# Keep cubic-centimetre precision.  Enterprise LTL plans contain legitimate
# litre-scale parcels; centi-cubic-metre quantization turned those positive
# volumes into zero before CP-SAT validation.
VOLUME_SCALE = 1_000_000
# Preserve milligram precision so valid lightweight parts do not become zero.
WEIGHT_SCALE = 1_000_000
MONEY_SCALE = 100
FEASIBILITY_SCOPE = "CAPACITY_ECONOMIC_PRESELECT"
MAX_SCALED_VALUE = (1 << 63) - 1


class CapacityOptimizationError(ValueError):
    """Raised when capacity optimization input is ambiguous or unsafe."""


def _required_text(value: Any, reason: str) -> str:
    result = str(value or "").strip()
    if not result:
        raise CapacityOptimizationError(reason)
    return result


def _aware_time(value: Any, field: str, *, optional: bool = False) -> datetime | None:
    if optional and value is None:
        return None
    if isinstance(value, datetime):
        result = value
    else:
        try:
            result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise CapacityOptimizationError(f"{field}_invalid") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise CapacityOptimizationError(f"{field}_timezone_required")
    return result


def _positive_integer(value: Any, reason: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise CapacityOptimizationError(reason)
    return value


def _non_negative_integer(value: Any, reason: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise CapacityOptimizationError(reason)
    return value


def _positive_scaled(value: Any, scale: int, reason: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CapacityOptimizationError(reason)
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise CapacityOptimizationError(reason)
    scaled_number = number * scale
    if not math.isfinite(scaled_number) or scaled_number > MAX_SCALED_VALUE:
        raise CapacityOptimizationError(reason)
    scaled = int(round(scaled_number))
    if scaled <= 0:
        raise CapacityOptimizationError(reason)
    return scaled


def _money_body(value: MoneyAmount) -> dict[str, Any]:
    return {
        "status": value.status.value,
        "amount_yuan": value.amount_yuan,
        "evidence_sha256": value.evidence_sha256,
    }


def _money_cents(
    value: Any,
    *,
    field: str,
    missing_fields: list[str],
    revenue: bool = False,
) -> tuple[int, dict[str, Any]]:
    if not isinstance(value, MoneyAmount):
        raise CapacityOptimizationError(f"{field}_money_amount_required")
    body = _money_body(value)
    if value.status is ValueStatus.MISSING:
        missing_fields.append(field)
        return 0, body
    if revenue and value.status is not ValueStatus.KNOWN:
        raise CapacityOptimizationError(f"{field}_known_required")
    amount = value.arithmetic_value()
    if amount < 0:
        raise CapacityOptimizationError(f"{field}_non_negative_required")
    return int(round(amount * MONEY_SCALE)), body


def _unique_text_tuple(value: Any, reason: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)):
        raise CapacityOptimizationError(reason)
    try:
        result = tuple(sorted(_required_text(item, reason) for item in value))
    except TypeError as exc:
        raise CapacityOptimizationError(reason) from exc
    if len(set(result)) != len(result):
        raise CapacityOptimizationError(reason)
    return result


def _normalize_backhaul(
    value: Any,
    *,
    vehicle_id: str,
    missing_fields: list[str],
) -> tuple[int, int, dict[str, Any]]:
    raw = dict(value or {})
    mode = str(raw.get("return_mode") or "NONE").strip()
    if mode == "NONE":
        return 0, 0, {"return_mode": "NONE"}
    if mode != "EXPECTED_BACKHAUL":
        raise CapacityOptimizationError("vehicle_backhaul_mode_unsupported")
    try:
        probability = float(raw.get("probability"))
        revenue_mean = float(raw.get("revenue_mean_yuan"))
        return_cost = float(raw.get("incremental_return_cost_yuan") or 0.0)
    except (TypeError, ValueError) as exc:
        raise CapacityOptimizationError("vehicle_backhaul_number_invalid") from exc
    if not math.isfinite(probability) or not 0 < probability <= 1:
        raise CapacityOptimizationError("vehicle_backhaul_probability_invalid")
    if not math.isfinite(revenue_mean) or revenue_mean <= 0:
        raise CapacityOptimizationError("vehicle_backhaul_revenue_invalid")
    if not math.isfinite(return_cost) or return_cost < 0:
        raise CapacityOptimizationError("vehicle_backhaul_cost_invalid")
    cost_scope = str(raw.get("cost_scope") or "").strip()
    if cost_scope == "ROUND_TRIP":
        if return_cost != 0:
            raise CapacityOptimizationError("vehicle_backhaul_cost_scope_conflict")
    elif cost_scope == "OUTBOUND_ONLY":
        if return_cost <= 0:
            raise CapacityOptimizationError("vehicle_backhaul_return_cost_required")
    else:
        raise CapacityOptimizationError("vehicle_backhaul_cost_scope_invalid")
    evidence_fields = (
        "probability_evidence_sha256",
        "pricing_evidence_sha256",
        "cost_evidence_sha256",
    )
    for field in evidence_fields:
        evidence = str(raw.get(field) or "").strip().upper()
        if not evidence:
            missing_fields.append(f"vehicle:{vehicle_id}:{field}")
            raw[field] = ""
            continue
        if len(evidence) != 64 or any(
            character not in "0123456789ABCDEF" for character in evidence
        ):
            raise CapacityOptimizationError(f"vehicle:{vehicle_id}:{field}_required")
        raw[field] = evidence
    expected_revenue = int(round(probability * revenue_mean * MONEY_SCALE))
    incremental_cost = int(round(return_cost * MONEY_SCALE))
    body = {
        "return_mode": mode,
        "return_lane_id": _required_text(
            raw.get("return_lane_id"),
            "vehicle_backhaul_lane_required",
        ),
        "probability": probability,
        "revenue_mean_yuan": revenue_mean,
        "expected_revenue_yuan": expected_revenue / MONEY_SCALE,
        "cost_scope": cost_scope,
        "incremental_return_cost_yuan": incremental_cost / MONEY_SCALE,
        **{field: raw[field] for field in evidence_fields},
        "evidence_label": str(raw.get("evidence_label") or "").strip(),
    }
    return expected_revenue, incremental_cost, body


@dataclass(frozen=True)
class _Item:
    item_key: str
    item_kind: str
    order_id: str | None
    forecast_bucket_key: str | None
    lane_id: str
    quantity: int
    unit_volume: int
    unit_weight: int
    unit_revenue: int
    unit_attributable_cost: int
    allow_split: bool
    pooling_group: str
    must_dispatch_by: datetime | None
    forbidden_vehicle_type_ids: tuple[str, ...]
    incompatible_order_ids: tuple[str, ...]
    body: Mapping[str, Any]


@dataclass(frozen=True)
class _Vehicle:
    vehicle_instance_id: str
    vehicle_type_id: str
    lane_id: str
    dispatch_eligible: bool
    approved_for_rolling_dispatch: bool
    available_at: datetime
    volume: int
    max_weight: int
    dispatch_cost: int
    backhaul_expected_revenue: int
    incremental_return_cost: int
    state_change_count: int
    body: Mapping[str, Any]


@dataclass(frozen=True)
class CapacityVehicleAssignment:
    vehicle_instance_id: str
    vehicle_type_id: str
    current_order_quantities: tuple[tuple[str, int], ...]
    forecast_bucket_quantities: tuple[tuple[str, int], ...]
    used_volume_m3: float
    used_weight_kg: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "vehicle_instance_id": self.vehicle_instance_id,
            "vehicle_type_id": self.vehicle_type_id,
            "current_order_quantities": [
                {"order_id": order_id, "quantity": quantity}
                for order_id, quantity in self.current_order_quantities
            ],
            "forecast_bucket_quantities": [
                {"forecast_bucket_key": key, "quantity": quantity}
                for key, quantity in self.forecast_bucket_quantities
            ],
            "used_volume_m3": self.used_volume_m3,
            "used_weight_kg": self.used_weight_kg,
        }


@dataclass(frozen=True)
class CapacityAllocation:
    allocation_id: str
    current_order_quantities: tuple[tuple[str, int], ...]
    forecast_bucket_quantities: tuple[tuple[str, int], ...]
    vehicle_assignments: tuple[CapacityVehicleAssignment, ...]
    vehicle_instance_ids: tuple[str, ...]
    vehicle_type_ids: tuple[str, ...]
    total_cargo_piece_count: int
    total_volume_m3: float
    total_weight_kg: float
    revenue_yuan: float
    attributable_order_cost_yuan: float
    vehicle_cost_yuan: float
    contribution_profit_yuan: float
    vehicle_count: int
    state_change_count: int
    feasibility_scope: str
    allocation_sha256: str
    backhaul_expected_revenue_yuan: float = 0.0
    incremental_return_cost_yuan: float = 0.0

    @property
    def current_order_ids(self) -> tuple[str, ...]:
        return tuple(order_id for order_id, _ in self.current_order_quantities)

    @property
    def forecast_bucket_keys(self) -> tuple[str, ...]:
        return tuple(key for key, _ in self.forecast_bucket_quantities)

    def body(self) -> dict[str, Any]:
        return {
            "allocation_id": self.allocation_id,
            "current_order_quantities": [
                {"order_id": order_id, "quantity": quantity}
                for order_id, quantity in self.current_order_quantities
            ],
            "forecast_bucket_quantities": [
                {"forecast_bucket_key": key, "quantity": quantity}
                for key, quantity in self.forecast_bucket_quantities
            ],
            "vehicle_assignments": [
                assignment.to_dict() for assignment in self.vehicle_assignments
            ],
            "vehicle_instance_ids": list(self.vehicle_instance_ids),
            "vehicle_type_ids": list(self.vehicle_type_ids),
            "total_cargo_piece_count": self.total_cargo_piece_count,
            "total_volume_m3": self.total_volume_m3,
            "total_weight_kg": self.total_weight_kg,
            "revenue_yuan": self.revenue_yuan,
            "attributable_order_cost_yuan": self.attributable_order_cost_yuan,
            "vehicle_cost_yuan": self.vehicle_cost_yuan,
            "backhaul_expected_revenue_yuan": self.backhaul_expected_revenue_yuan,
            "incremental_return_cost_yuan": self.incremental_return_cost_yuan,
            "contribution_profit_yuan": self.contribution_profit_yuan,
            "vehicle_count": self.vehicle_count,
            "state_change_count": self.state_change_count,
            "feasibility_scope": self.feasibility_scope,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "allocation_sha256": self.allocation_sha256}


@dataclass(frozen=True)
class CapacityOptimizationResult:
    status: str
    allocations: tuple[CapacityAllocation, ...]
    missing_money_fields: tuple[str, ...]
    reason_codes: tuple[str, ...]
    input_sha256: str
    solver_config_sha256: str
    feasibility_scope: str
    result_sha256: str

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": "loadagent-capacity-revenue-result-v2",
            "status": self.status,
            "allocations": [item.to_dict() for item in self.allocations],
            "missing_money_fields": list(self.missing_money_fields),
            "reason_codes": list(self.reason_codes),
            "input_sha256": self.input_sha256,
            "solver_config_sha256": self.solver_config_sha256,
            "feasibility_scope": self.feasibility_scope,
            "production_release_allowed": False,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "result_sha256": self.result_sha256}


def _result(
    *,
    status: str,
    allocations: Sequence[CapacityAllocation],
    missing_money_fields: Sequence[str],
    reason_codes: Sequence[str],
    input_sha256: str,
    solver_config_sha256: str,
) -> CapacityOptimizationResult:
    resolved_allocations = tuple(allocations)
    missing = tuple(sorted(set(missing_money_fields)))
    reasons = tuple(sorted(set(reason_codes)))
    body = {
        "contract_version": "loadagent-capacity-revenue-result-v2",
        "status": status,
        "allocations": [item.to_dict() for item in resolved_allocations],
        "missing_money_fields": list(missing),
        "reason_codes": list(reasons),
        "input_sha256": input_sha256,
        "solver_config_sha256": solver_config_sha256,
        "feasibility_scope": FEASIBILITY_SCOPE,
        "production_release_allowed": False,
    }
    return CapacityOptimizationResult(
        status=status,
        allocations=resolved_allocations,
        missing_money_fields=missing,
        reason_codes=reasons,
        input_sha256=input_sha256,
        solver_config_sha256=solver_config_sha256,
        feasibility_scope=FEASIBILITY_SCOPE,
        result_sha256=canonical_sha256(body),
    )


class CapacityRevenueOptimizer:
    """Select current cargo or aggregate forecast buckets and real vehicles."""

    def solve_top_k(
        self,
        *,
        orders: Sequence[Mapping[str, Any]],
        vehicles: Sequence[Mapping[str, Any]],
        decision_at: datetime,
        top_k: int = 3,
        time_budget_seconds: float = 2.0,
        candidate_diversity: str = "QUANTITY",
    ) -> CapacityOptimizationResult:
        decision = _aware_time(decision_at, "decision_at")
        if decision is None:
            raise CapacityOptimizationError("decision_at_required")
        if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 3:
            raise CapacityOptimizationError("top_k_between_one_and_three_required")
        if candidate_diversity not in ("QUANTITY", "ORDER_VEHICLE"):
            raise CapacityOptimizationError("candidate_diversity_invalid")
        if (
            isinstance(time_budget_seconds, bool)
            or not isinstance(time_budget_seconds, (int, float))
            or not math.isfinite(float(time_budget_seconds))
            or float(time_budget_seconds) <= 0
        ):
            raise CapacityOptimizationError("time_budget_positive_number_required")
        missing_money_fields: list[str] = []
        normalized_items = self._normalize_items(orders, missing_money_fields)
        normalized_vehicles = self._normalize_vehicles(
            vehicles,
            missing_money_fields,
        )
        lanes = {item.lane_id for item in normalized_items}
        if len(lanes) > 1:
            raise CapacityOptimizationError("single_lane_orders_required")
        self._validate_incompatibilities(normalized_items)
        input_body = {
            "decision_at": decision.isoformat(),
            "orders": [item.body for item in normalized_items],
            "vehicles": [vehicle.body for vehicle in normalized_vehicles],
        }
        input_sha256 = canonical_sha256(input_body)
        solver_config_sha256 = canonical_sha256(
            {
                "solver": "OR_TOOLS_CP_SAT",
                "num_search_workers": 1,
                "random_seed": 0,
                "volume_scale": VOLUME_SCALE,
                "weight_scale": WEIGHT_SCALE,
                "money_scale": MONEY_SCALE,
                "top_k": top_k,
                "time_budget_seconds": float(time_budget_seconds),
                **(
                    {"candidate_diversity": candidate_diversity}
                    if candidate_diversity != "QUANTITY"
                    else {}
                ),
            }
        )
        if missing_money_fields:
            return _result(
                status="PROFIT_NOT_DETERMINABLE",
                allocations=(),
                missing_money_fields=missing_money_fields,
                reason_codes=("REQUIRED_MONEY_MISSING",),
                input_sha256=input_sha256,
                solver_config_sha256=solver_config_sha256,
            )
        if not normalized_items:
            return _result(
                status="OPTIMAL",
                allocations=(),
                missing_money_fields=(),
                reason_codes=("NO_CARGO_AVAILABLE",),
                input_sha256=input_sha256,
                solver_config_sha256=solver_config_sha256,
            )
        lane_id = normalized_items[0].lane_id
        usable_vehicles = tuple(
            vehicle
            for vehicle in normalized_vehicles
            if vehicle.lane_id == lane_id
            and vehicle.dispatch_eligible
            and vehicle.available_at <= decision
        )
        deadline = time.monotonic() + float(time_budget_seconds)
        signatures: list[tuple[tuple[int, ...], tuple[int, ...]]] = []
        allocations: list[CapacityAllocation] = []
        timed_out = False
        first_infeasible = False
        for _ in range(top_k):
            model_data = self._build_model(
                normalized_items,
                usable_vehicles,
                decision_at=decision,
                excluded_signatures=signatures,
                candidate_diversity=candidate_diversity,
            )
            phase = self._solve_lexicographically(model_data, deadline=deadline)
            if phase["status"] == "INFEASIBLE":
                first_infeasible = not allocations
                break
            if phase["status"] == "TIME_BUDGET_EXCEEDED":
                timed_out = True
                if phase["solver"] is None:
                    break
            solver = phase["solver"]
            if solver is None:
                break
            signature = self._solution_signature(model_data, solver)
            allocation = self._extract_allocation(model_data, solver)
            if allocation is None:
                break
            allocations.append(allocation)
            signatures.append(signature)
            if timed_out:
                break
        if first_infeasible:
            status = "INFEASIBLE"
            reasons = ("NO_CAPACITY_FEASIBLE_ALLOCATION",)
        elif timed_out:
            status = "TIME_BUDGET_EXCEEDED"
            reasons = ("INCOMPLETE_TOP_K_COMPARISON",)
        else:
            status = "OPTIMAL"
            reasons = () if allocations else ("NO_POSITIVE_CONTRIBUTION",)
        return _result(
            status=status,
            allocations=allocations,
            missing_money_fields=(),
            reason_codes=reasons,
            input_sha256=input_sha256,
            solver_config_sha256=solver_config_sha256,
        )

    @staticmethod
    def _normalize_items(
        values: Sequence[Mapping[str, Any]],
        missing_money_fields: list[str],
    ) -> tuple[_Item, ...]:
        if isinstance(values, (str, bytes)):
            raise CapacityOptimizationError("orders_sequence_required")
        try:
            rows = tuple(values)
        except TypeError as exc:
            raise CapacityOptimizationError("orders_sequence_required") from exc
        items: list[_Item] = []
        seen_keys: set[str] = set()
        seen_order_ids: set[str] = set()
        for value in rows:
            if not isinstance(value, Mapping):
                raise CapacityOptimizationError("order_mapping_required")
            raw = dict(value)
            raw_order_id = raw.get("order_id")
            raw_bucket_key = raw.get("forecast_bucket_key")
            if (raw_order_id is None) == (raw_bucket_key is None):
                raise CapacityOptimizationError("order_or_forecast_bucket_required")
            if raw_order_id is not None:
                order_id = _required_text(raw_order_id, "order_id_required")
                item_kind = "CURRENT_ORDER"
                item_key = f"ORDER:{order_id}"
                forecast_bucket_key = None
                if order_id in seen_order_ids:
                    raise CapacityOptimizationError("order_id_duplicate")
                seen_order_ids.add(order_id)
            else:
                order_id = None
                item_kind = "FORECAST_BUCKET"
                forecast_bucket_key = _required_text(
                    raw_bucket_key,
                    "forecast_bucket_key_required",
                )
                item_key = f"FORECAST:{forecast_bucket_key}"
            if item_key in seen_keys:
                raise CapacityOptimizationError("capacity_item_id_duplicate")
            seen_keys.add(item_key)
            allow_split = raw.get("allow_split")
            if not isinstance(allow_split, bool):
                raise CapacityOptimizationError("order_allow_split_boolean_required")
            must_dispatch_by = _aware_time(
                raw.get("must_dispatch_by"),
                "order_must_dispatch_by",
                optional=True,
            )
            if item_kind == "FORECAST_BUCKET" and must_dispatch_by is not None:
                raise CapacityOptimizationError("forecast_bucket_deadline_not_allowed")
            field_prefix = (
                f"order:{order_id}" if order_id is not None else f"forecast:{forecast_bucket_key}"
            )
            unit_revenue, revenue_body = _money_cents(
                raw.get("unit_revenue"),
                field=f"{field_prefix}:unit_revenue",
                missing_fields=missing_money_fields,
                revenue=True,
            )
            unit_cost, cost_body = _money_cents(
                raw.get("unit_attributable_cost"),
                field=f"{field_prefix}:unit_attributable_cost",
                missing_fields=missing_money_fields,
            )
            quantity = _positive_integer(
                raw.get("quantity"),
                "order_quantity_positive_integer_required",
            )
            unit_volume = _positive_scaled(
                raw.get("unit_volume_m3"),
                VOLUME_SCALE,
                "order_unit_volume_positive_number_required",
            )
            unit_weight = _positive_scaled(
                raw.get("unit_weight_kg"),
                WEIGHT_SCALE,
                "order_unit_weight_positive_number_required",
            )
            forbidden = _unique_text_tuple(
                raw.get("forbidden_vehicle_type_ids") or (),
                "forbidden_vehicle_type_ids_invalid",
            )
            incompatible = _unique_text_tuple(
                raw.get("incompatible_order_ids") or (),
                "incompatible_order_ids_invalid",
            )
            body = {
                "item_kind": item_kind,
                "item_key": item_key,
                "order_id": order_id,
                "forecast_bucket_key": forecast_bucket_key,
                "lane_id": _required_text(raw.get("lane_id"), "order_lane_id_required"),
                "quantity": quantity,
                "unit_volume_m3": unit_volume / VOLUME_SCALE,
                "unit_weight_kg": unit_weight / WEIGHT_SCALE,
                "unit_revenue": revenue_body,
                "unit_attributable_cost": cost_body,
                "allow_split": allow_split,
                "pooling_group": _required_text(
                    raw.get("pooling_group"),
                    "pooling_group_required",
                ),
                "must_dispatch_by": (
                    None if must_dispatch_by is None else must_dispatch_by.isoformat()
                ),
                "forbidden_vehicle_type_ids": list(forbidden),
                "incompatible_order_ids": list(incompatible),
            }
            items.append(
                _Item(
                    item_key=item_key,
                    item_kind=item_kind,
                    order_id=order_id,
                    forecast_bucket_key=forecast_bucket_key,
                    lane_id=body["lane_id"],
                    quantity=quantity,
                    unit_volume=unit_volume,
                    unit_weight=unit_weight,
                    unit_revenue=unit_revenue,
                    unit_attributable_cost=unit_cost,
                    allow_split=allow_split,
                    pooling_group=body["pooling_group"],
                    must_dispatch_by=must_dispatch_by,
                    forbidden_vehicle_type_ids=forbidden,
                    incompatible_order_ids=incompatible,
                    body=body,
                )
            )
        return tuple(sorted(items, key=lambda item: item.item_key))

    @staticmethod
    def _normalize_vehicles(
        values: Sequence[Mapping[str, Any]],
        missing_money_fields: list[str],
    ) -> tuple[_Vehicle, ...]:
        if isinstance(values, (str, bytes)):
            raise CapacityOptimizationError("vehicles_sequence_required")
        try:
            rows = tuple(values)
        except TypeError as exc:
            raise CapacityOptimizationError("vehicles_sequence_required") from exc
        result: list[_Vehicle] = []
        seen_ids: set[str] = set()
        for value in rows:
            if not isinstance(value, Mapping):
                raise CapacityOptimizationError("vehicle_mapping_required")
            raw = dict(value)
            vehicle_id = _required_text(
                raw.get("vehicle_instance_id"),
                "vehicle_instance_id_required",
            )
            if vehicle_id in seen_ids:
                raise CapacityOptimizationError("vehicle_instance_id_duplicate")
            seen_ids.add(vehicle_id)
            dispatch_eligible = raw.get("dispatch_eligible")
            if not isinstance(dispatch_eligible, bool):
                raise CapacityOptimizationError("vehicle_dispatch_eligible_boolean_required")
            approved = raw.get("approved_for_rolling_dispatch")
            if not isinstance(approved, bool):
                raise CapacityOptimizationError("vehicle_approval_boolean_required")
            if not approved:
                raise CapacityOptimizationError("vehicle_not_approved")
            available_at = _aware_time(
                raw.get("available_at"),
                "vehicle_available_at",
            )
            if available_at is None:
                raise CapacityOptimizationError("vehicle_available_at_required")
            dispatch_cost, cost_body = _money_cents(
                raw.get("dispatch_cost"),
                field=f"vehicle:{vehicle_id}:dispatch_cost",
                missing_fields=missing_money_fields,
            )
            backhaul_revenue, return_cost, backhaul_body = _normalize_backhaul(
                raw.get("backhaul"),
                vehicle_id=vehicle_id,
                missing_fields=missing_money_fields,
            )
            volume = _positive_scaled(
                raw.get("volume_m3"),
                VOLUME_SCALE,
                "vehicle_volume_positive_number_required",
            )
            max_weight = _positive_scaled(
                raw.get("max_weight_kg"),
                WEIGHT_SCALE,
                "vehicle_weight_positive_number_required",
            )
            state_changes = _non_negative_integer(
                raw.get("state_change_count"),
                "vehicle_state_change_count_non_negative_integer_required",
            )
            body = {
                "vehicle_instance_id": vehicle_id,
                "vehicle_type_id": _required_text(
                    raw.get("vehicle_type_id"),
                    "vehicle_type_id_required",
                ),
                "lane_id": _required_text(raw.get("lane_id"), "vehicle_lane_id_required"),
                "dispatch_eligible": dispatch_eligible,
                "approved_for_rolling_dispatch": approved,
                "available_at": available_at.isoformat(),
                "volume_m3": volume / VOLUME_SCALE,
                "max_weight_kg": max_weight / WEIGHT_SCALE,
                "dispatch_cost": cost_body,
                "backhaul": backhaul_body,
                "state_change_count": state_changes,
            }
            result.append(
                _Vehicle(
                    vehicle_instance_id=vehicle_id,
                    vehicle_type_id=body["vehicle_type_id"],
                    lane_id=body["lane_id"],
                    dispatch_eligible=dispatch_eligible,
                    approved_for_rolling_dispatch=approved,
                    available_at=available_at,
                    volume=volume,
                    max_weight=max_weight,
                    dispatch_cost=dispatch_cost,
                    backhaul_expected_revenue=backhaul_revenue,
                    incremental_return_cost=return_cost,
                    state_change_count=state_changes,
                    body=body,
                )
            )
        return tuple(sorted(result, key=lambda item: item.vehicle_instance_id))

    @staticmethod
    def _validate_incompatibilities(items: Sequence[_Item]) -> None:
        known_order_ids = {item.order_id for item in items if item.order_id is not None}
        for item in items:
            for incompatible_id in item.incompatible_order_ids:
                if incompatible_id not in known_order_ids:
                    raise CapacityOptimizationError("incompatible_order_id_unknown")
                if incompatible_id == item.order_id:
                    raise CapacityOptimizationError("order_self_incompatible")

    @staticmethod
    def _build_model(
        items: Sequence[_Item],
        vehicles: Sequence[_Vehicle],
        *,
        decision_at: datetime,
        excluded_signatures: Sequence[tuple[tuple[int, ...], tuple[int, ...]]],
        candidate_diversity: str = "QUANTITY",
    ) -> dict[str, Any]:
        model = cp_model.CpModel()
        item_count = len(items)
        vehicle_count = len(vehicles)
        y = [model.NewBoolVar(f"use_{index}") for index in range(vehicle_count)]
        selected = [model.NewBoolVar(f"selected_{index}") for index in range(item_count)]
        q = {}
        x = {}
        totals = []
        for item_index, item in enumerate(items):
            for vehicle_index in range(vehicle_count):
                q[item_index, vehicle_index] = model.NewIntVar(
                    0,
                    item.quantity,
                    f"quantity_{item_index}_{vehicle_index}",
                )
                x[item_index, vehicle_index] = model.NewBoolVar(
                    f"assigned_{item_index}_{vehicle_index}"
                )
                model.Add(q[item_index, vehicle_index] >= x[item_index, vehicle_index])
                model.Add(
                    q[item_index, vehicle_index] <= item.quantity * x[item_index, vehicle_index]
                )
                model.Add(x[item_index, vehicle_index] <= y[vehicle_index])
            total = sum(
                (q[item_index, vehicle_index] for vehicle_index in range(vehicle_count)),
                0,
            )
            totals.append(total)
            model.Add(total >= selected[item_index])
            model.Add(total <= item.quantity * selected[item_index])
            if item.allow_split:
                model.Add(total <= item.quantity)
            else:
                model.Add(total == item.quantity * selected[item_index])
                model.Add(
                    sum(
                        (x[item_index, vehicle_index] for vehicle_index in range(vehicle_count)),
                        0,
                    )
                    <= 1
                )
            if item.must_dispatch_by is not None and item.must_dispatch_by <= decision_at:
                model.Add(total == item.quantity)
        groups = tuple(sorted({item.pooling_group for item in items}))
        for vehicle_index, vehicle in enumerate(vehicles):
            model.Add(
                sum(
                    (
                        q[item_index, vehicle_index] * item.unit_volume
                        for item_index, item in enumerate(items)
                    ),
                    0,
                )
                <= vehicle.volume * y[vehicle_index]
            )
            model.Add(
                sum(
                    (
                        q[item_index, vehicle_index] * item.unit_weight
                        for item_index, item in enumerate(items)
                    ),
                    0,
                )
                <= vehicle.max_weight * y[vehicle_index]
            )
            group_used = {
                group: model.NewBoolVar(f"group_{vehicle_index}_{group_index}")
                for group_index, group in enumerate(groups)
            }
            model.Add(sum(group_used.values(), 0) <= 1)
            for item_index, item in enumerate(items):
                model.Add(x[item_index, vehicle_index] <= group_used[item.pooling_group])
                if vehicle.vehicle_type_id in item.forbidden_vehicle_type_ids:
                    model.Add(q[item_index, vehicle_index] == 0)
        order_index = {
            item.order_id: index for index, item in enumerate(items) if item.order_id is not None
        }
        incompatible_pairs = set()
        for item_index, item in enumerate(items):
            for incompatible_id in item.incompatible_order_ids:
                other_index = order_index[incompatible_id]
                incompatible_pairs.add(tuple(sorted((item_index, other_index))))
        for left, right in sorted(incompatible_pairs):
            for vehicle_index in range(vehicle_count):
                model.Add(x[left, vehicle_index] + x[right, vehicle_index] <= 1)
        for signature_index, (item_values, vehicle_values) in enumerate(excluded_signatures):
            same = []
            for item_index, expected in enumerate(item_values):
                flag = model.NewBoolVar(f"same_item_{signature_index}_{item_index}")
                signature_value = (
                    selected[item_index]
                    if candidate_diversity == "ORDER_VEHICLE"
                    else totals[item_index]
                )
                model.Add(signature_value == expected).OnlyEnforceIf(flag)
                model.Add(signature_value != expected).OnlyEnforceIf(flag.Not())
                same.append(flag)
            for vehicle_index, expected in enumerate(vehicle_values):
                flag = model.NewBoolVar(f"same_vehicle_{signature_index}_{vehicle_index}")
                model.Add(y[vehicle_index] == expected).OnlyEnforceIf(flag)
                model.Add(y[vehicle_index] != expected).OnlyEnforceIf(flag.Not())
                same.append(flag)
            model.Add(sum(same, 0) <= len(same) - 1)
        profit = sum(
            (
                totals[index] * (item.unit_revenue - item.unit_attributable_cost)
                for index, item in enumerate(items)
            ),
            0,
        ) + sum(
            (
                y[index]
                * (
                    vehicle.backhaul_expected_revenue
                    - vehicle.incremental_return_cost
                    - vehicle.dispatch_cost
                )
                for index, vehicle in enumerate(vehicles)
            ),
            0,
        )
        vehicle_total = sum(y, 0)
        deadline_groups = tuple(
            sorted(
                {
                    item.must_dispatch_by
                    for item in items
                    if item.must_dispatch_by is not None and item.must_dispatch_by > decision_at
                }
            )
        )
        deadline_priority_terms = []
        for group_index, deadline_value in enumerate(deadline_groups):
            members = [
                selected[index]
                for index, item in enumerate(items)
                if item.must_dispatch_by == deadline_value
            ]
            group_selected = model.NewBoolVar(f"deadline_group_{group_index}")
            model.AddMaxEquality(group_selected, members)
            deadline_priority_terms.append((len(deadline_groups) - group_index) * group_selected)
        deadline_priority = sum(deadline_priority_terms, 0)
        state_changes = sum(
            (y[index] * vehicle.state_change_count for index, vehicle in enumerate(vehicles)),
            0,
        )
        stable_rank = (
            sum(
                ((index + 1) * selected[index] for index in range(item_count)),
                0,
            )
            + sum(
                ((index + 1) * y[index] for index in range(vehicle_count)),
                0,
            )
            + sum(
                (
                    ((item_index + 1) * (vehicle_count + 1) + vehicle_index + 1)
                    * x[item_index, vehicle_index]
                    for item_index in range(item_count)
                    for vehicle_index in range(vehicle_count)
                ),
                0,
            )
        )
        return {
            "model": model,
            "items": tuple(items),
            "vehicles": tuple(vehicles),
            "q": q,
            "x": x,
            "y": y,
            "totals": totals,
            "signature_values": (selected if candidate_diversity == "ORDER_VEHICLE" else totals),
            "profit": profit,
            "deadline_priority": deadline_priority,
            "vehicle_total": vehicle_total,
            "state_changes": state_changes,
            "stable_rank": stable_rank,
        }

    @staticmethod
    def _solve_lexicographically(
        data: Mapping[str, Any],
        *,
        deadline: float,
    ) -> dict[str, Any]:
        model = data["model"]
        phases = (
            (data["profit"], True),
            (data["deadline_priority"], True),
            (data["vehicle_total"], False),
            (data["state_changes"], False),
            (data["stable_rank"], False),
        )
        last_solver = None
        for expression, maximize in phases:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"status": "TIME_BUDGET_EXCEEDED", "solver": last_solver}
            if maximize:
                model.Maximize(expression)
            else:
                model.Minimize(expression)
            solver = cp_model.CpSolver()
            solver.parameters.max_time_in_seconds = remaining
            solver.parameters.num_search_workers = 1
            solver.parameters.random_seed = 0
            status = solver.Solve(model)
            if status == cp_model.INFEASIBLE:
                return {"status": "INFEASIBLE", "solver": None}
            if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                return {"status": "TIME_BUDGET_EXCEEDED", "solver": last_solver}
            last_solver = solver
            if status != cp_model.OPTIMAL:
                return {"status": "TIME_BUDGET_EXCEEDED", "solver": solver}
            optimum = int(round(solver.ObjectiveValue()))
            model.Add(expression == optimum)
        return {"status": "OPTIMAL", "solver": last_solver}

    @staticmethod
    def _solution_signature(
        data: Mapping[str, Any],
        solver: cp_model.CpSolver,
    ) -> tuple[tuple[int, ...], tuple[int, ...]]:
        return (
            tuple(solver.Value(value) for value in data["signature_values"]),
            tuple(solver.Value(value) for value in data["y"]),
        )

    @staticmethod
    def _extract_allocation(
        data: Mapping[str, Any],
        solver: cp_model.CpSolver,
    ) -> CapacityAllocation | None:
        items: tuple[_Item, ...] = data["items"]
        vehicles: tuple[_Vehicle, ...] = data["vehicles"]
        q = data["q"]
        current_quantities = []
        forecast_quantities = []
        total_volume = 0
        total_weight = 0
        total_revenue = 0
        total_order_cost = 0
        total_pieces = 0
        for item_index, item in enumerate(items):
            quantity = sum(
                solver.Value(q[item_index, vehicle_index]) for vehicle_index in range(len(vehicles))
            )
            if quantity <= 0:
                continue
            if item.order_id is not None:
                current_quantities.append((item.order_id, quantity))
            else:
                forecast_quantities.append((item.forecast_bucket_key, quantity))
            total_pieces += quantity
            total_volume += quantity * item.unit_volume
            total_weight += quantity * item.unit_weight
            total_revenue += quantity * item.unit_revenue
            total_order_cost += quantity * item.unit_attributable_cost
        if total_pieces == 0:
            return None
        used_indexes = tuple(
            index for index, variable in enumerate(data["y"]) if solver.Value(variable)
        )
        assignments = []
        for vehicle_index in used_indexes:
            current = []
            forecast = []
            used_volume = 0
            used_weight = 0
            for item_index, item in enumerate(items):
                quantity = solver.Value(q[item_index, vehicle_index])
                if quantity <= 0:
                    continue
                if item.order_id is not None:
                    current.append((item.order_id, quantity))
                else:
                    forecast.append((item.forecast_bucket_key, quantity))
                used_volume += quantity * item.unit_volume
                used_weight += quantity * item.unit_weight
            vehicle = vehicles[vehicle_index]
            assignments.append(
                CapacityVehicleAssignment(
                    vehicle_instance_id=vehicle.vehicle_instance_id,
                    vehicle_type_id=vehicle.vehicle_type_id,
                    current_order_quantities=tuple(sorted(current)),
                    forecast_bucket_quantities=tuple(sorted(forecast)),
                    used_volume_m3=round(used_volume / VOLUME_SCALE, 6),
                    used_weight_kg=round(used_weight / WEIGHT_SCALE, 6),
                )
            )
        used_vehicles = tuple(vehicles[index] for index in used_indexes)
        vehicle_cost = sum(vehicle.dispatch_cost for vehicle in used_vehicles)
        backhaul_revenue = sum(vehicle.backhaul_expected_revenue for vehicle in used_vehicles)
        return_cost = sum(vehicle.incremental_return_cost for vehicle in used_vehicles)
        state_changes = sum(vehicle.state_change_count for vehicle in used_vehicles)
        signature = {
            "current_order_quantities": [list(item) for item in sorted(current_quantities)],
            "forecast_bucket_quantities": [list(item) for item in sorted(forecast_quantities)],
            "vehicle_instance_ids": sorted(
                vehicle.vehicle_instance_id for vehicle in used_vehicles
            ),
        }
        allocation_id = f"CAP-{canonical_sha256(signature)[:16]}"
        body = {
            "allocation_id": allocation_id,
            "current_order_quantities": [
                {"order_id": order_id, "quantity": quantity}
                for order_id, quantity in sorted(current_quantities)
            ],
            "forecast_bucket_quantities": [
                {"forecast_bucket_key": key, "quantity": quantity}
                for key, quantity in sorted(forecast_quantities)
            ],
            "vehicle_assignments": [item.to_dict() for item in assignments],
            "vehicle_instance_ids": sorted(
                vehicle.vehicle_instance_id for vehicle in used_vehicles
            ),
            "vehicle_type_ids": sorted(vehicle.vehicle_type_id for vehicle in used_vehicles),
            "total_cargo_piece_count": total_pieces,
            "total_volume_m3": round(total_volume / VOLUME_SCALE, 6),
            "total_weight_kg": round(total_weight / WEIGHT_SCALE, 6),
            "revenue_yuan": round(total_revenue / MONEY_SCALE, 2),
            "attributable_order_cost_yuan": round(
                total_order_cost / MONEY_SCALE,
                2,
            ),
            "vehicle_cost_yuan": round(vehicle_cost / MONEY_SCALE, 2),
            "backhaul_expected_revenue_yuan": round(backhaul_revenue / MONEY_SCALE, 2),
            "incremental_return_cost_yuan": round(return_cost / MONEY_SCALE, 2),
            "contribution_profit_yuan": round(
                (total_revenue + backhaul_revenue - total_order_cost - vehicle_cost - return_cost)
                / MONEY_SCALE,
                2,
            ),
            "vehicle_count": len(used_vehicles),
            "state_change_count": state_changes,
            "feasibility_scope": FEASIBILITY_SCOPE,
        }
        return CapacityAllocation(
            allocation_id=allocation_id,
            current_order_quantities=tuple(sorted(current_quantities)),
            forecast_bucket_quantities=tuple(sorted(forecast_quantities)),
            vehicle_assignments=tuple(assignments),
            vehicle_instance_ids=tuple(body["vehicle_instance_ids"]),
            vehicle_type_ids=tuple(body["vehicle_type_ids"]),
            total_cargo_piece_count=total_pieces,
            total_volume_m3=body["total_volume_m3"],
            total_weight_kg=body["total_weight_kg"],
            revenue_yuan=body["revenue_yuan"],
            attributable_order_cost_yuan=body["attributable_order_cost_yuan"],
            vehicle_cost_yuan=body["vehicle_cost_yuan"],
            contribution_profit_yuan=body["contribution_profit_yuan"],
            vehicle_count=len(used_vehicles),
            state_change_count=state_changes,
            feasibility_scope=FEASIBILITY_SCOPE,
            allocation_sha256=canonical_sha256(body),
            backhaul_expected_revenue_yuan=body["backhaul_expected_revenue_yuan"],
            incremental_return_cost_yuan=body["incremental_return_cost_yuan"],
        )


__all__ = [
    "CapacityAllocation",
    "CapacityOptimizationError",
    "CapacityOptimizationResult",
    "CapacityRevenueOptimizer",
    "CapacityVehicleAssignment",
    "FEASIBILITY_SCOPE",
]
