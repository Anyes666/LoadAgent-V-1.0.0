"""Immutable rolling-dispatch advice contracts with stable hashes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import math
import re
from typing import Any, Mapping, Sequence

from src.loadagent.domain.decision_snapshot import DecisionActionType
from src.loadagent.domain.operational_contracts import canonical_sha256


DISPATCH_ADVICE_V1_VERSION = "loadagent-dispatch-advice-v1"
DISPATCH_ADVICE_V2_VERSION = "loadagent-dispatch-advice-v2"
DISPATCH_ADVICE_V3_VERSION = "loadagent-dispatch-advice-v3"
DISPATCH_ALTERNATIVE_V1_VERSION = "loadagent-dispatch-alternative-v1"
DISPATCH_ALTERNATIVE_V2_VERSION = "loadagent-dispatch-alternative-v2"
DISPATCH_ALTERNATIVE_V3_VERSION = "loadagent-dispatch-alternative-v3"
DISPATCH_ADVICE_VERSION = DISPATCH_ADVICE_V3_VERSION
DISPATCH_ALTERNATIVE_VERSION = DISPATCH_ALTERNATIVE_V3_VERSION
ASSURANCE_LABELS = (
    "RESEARCH_PROTOTYPE",
    "NON_ENTERPRISE_FIXTURE",
    "NO_GO_PRODUCTION_AUTOMATION",
    "field_operator_signoff=NOT_RUN",
)

_SHA256_PATTERN = re.compile(r"^[A-Fa-f0-9]{64}$")
_EVIDENCE_LABELS = {
    "NON_ENTERPRISE_FIXTURE",
    "HISTORICAL_REPLAY",
    "SHADOW_TRIAL",
    "FIELD_EXECUTED",
}
_COST_COMPLETENESS = {"COMPLETE", "MISSING_REQUIRED"}


class DispatchAdviceError(ValueError):
    """Raised when advice would be ambiguous, unsafe, or unverifiable."""


class DispatchAdviceStatus(str, Enum):
    ADVICE_READY = "ADVICE_READY"
    STALE_ADVICE = "STALE_ADVICE"
    FORECAST_NOT_READY = "FORECAST_NOT_READY"
    PROFIT_NOT_DETERMINABLE = "PROFIT_NOT_DETERMINABLE"
    SLA_SEMANTICS_MISSING = "SLA_SEMANTICS_MISSING"
    NO_SAFE_DISPATCH_CANDIDATE = "NO_SAFE_DISPATCH_CANDIDATE"
    TIME_BUDGET_EXCEEDED = "TIME_BUDGET_EXCEEDED"
    MANUAL_LOAD_REVIEW = "MANUAL_LOAD_REVIEW"


class FeasibilityScope(str, Enum):
    CURRENT_3D_RULE_VERIFIED = "CURRENT_3D_RULE_VERIFIED"
    CAPACITY_ECONOMIC_FORECAST = "CAPACITY_ECONOMIC_FORECAST"
    MANUAL_REVIEW_ONLY = "MANUAL_REVIEW_ONLY"


def _enum_value(enum_type, value: Any, reason: str):
    try:
        return enum_type(str(value).strip().upper())
    except (TypeError, ValueError) as exc:
        raise DispatchAdviceError(reason) from exc


def _required_text(value: Any, reason: str) -> str:
    result = str(value or "").strip()
    if not result:
        raise DispatchAdviceError(reason)
    return result


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    result = str(value).strip()
    return result or None


def _unique_sorted_ids(values: Sequence[Any], reason: str) -> tuple[str, ...]:
    result = tuple(sorted(_required_text(value, reason) for value in values))
    if len(set(result)) != len(result):
        raise DispatchAdviceError(reason)
    return result


def _sorted_ids(values: Sequence[Any], reason: str) -> tuple[str, ...]:
    return tuple(sorted(_required_text(value, reason) for value in values))


def _optional_number(value: Any, reason: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DispatchAdviceError(reason)
    result = float(value)
    if not math.isfinite(result):
        raise DispatchAdviceError(reason)
    return result


def _non_negative_optional(value: Any, reason: str) -> float | None:
    result = _optional_number(value, reason)
    if result is not None and result < 0:
        raise DispatchAdviceError(reason)
    return result


def _optional_count(value: Any, reason: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DispatchAdviceError(reason)
    return value


def _sha256(value: Any, reason: str, *, optional: bool = False) -> str | None:
    if optional and value is None:
        return None
    result = str(value or "").strip()
    if not _SHA256_PATTERN.fullmatch(result):
        raise DispatchAdviceError(reason)
    return result.upper()


def _aware_time(value: Any, reason: str) -> datetime:
    if isinstance(value, datetime):
        result = value
    else:
        try:
            result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise DispatchAdviceError(reason.replace("timezone", "invalid")) from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise DispatchAdviceError(reason)
    return result


@dataclass(frozen=True)
class MatchedRecoursePoint:
    quantile_label: str
    wait_economics_sha256: str
    now_immediate_economics_sha256: str
    now_recourse_economics_sha256: str
    wait_profit_yuan: float | None
    now_immediate_profit_yuan: float | None
    now_recourse_profit_yuan: float | None

    @property
    def now_total_profit_yuan(self) -> float | None:
        if self.now_immediate_profit_yuan is None or self.now_recourse_profit_yuan is None:
            return None
        return math.fsum((self.now_immediate_profit_yuan, self.now_recourse_profit_yuan))

    @property
    def pairwise_gain_yuan(self) -> float | None:
        now_total = self.now_total_profit_yuan
        if self.wait_profit_yuan is None or now_total is None:
            return None
        return math.fsum((self.wait_profit_yuan, -now_total))

    @classmethod
    def create(
        cls,
        *,
        quantile_label: str,
        wait_economics_sha256: str,
        now_immediate_economics_sha256: str,
        now_recourse_economics_sha256: str,
        wait_profit_yuan: float | None,
        now_immediate_profit_yuan: float | None,
        now_recourse_profit_yuan: float | None,
    ) -> "MatchedRecoursePoint":
        quantile = str(quantile_label or "").strip().upper()
        if quantile not in {"P10", "P50", "P90"}:
            raise DispatchAdviceError("matched_recourse_quantile_invalid")
        return cls(
            quantile_label=quantile,
            wait_economics_sha256=_sha256(
                wait_economics_sha256,
                "wait_economics_sha256_invalid",
            ),
            now_immediate_economics_sha256=_sha256(
                now_immediate_economics_sha256,
                "now_immediate_economics_sha256_invalid",
            ),
            now_recourse_economics_sha256=_sha256(
                now_recourse_economics_sha256,
                "now_recourse_economics_sha256_invalid",
            ),
            wait_profit_yuan=_optional_number(
                wait_profit_yuan,
                "matched_recourse_profit_finite_number_required",
            ),
            now_immediate_profit_yuan=_optional_number(
                now_immediate_profit_yuan,
                "matched_recourse_profit_finite_number_required",
            ),
            now_recourse_profit_yuan=_optional_number(
                now_recourse_profit_yuan,
                "matched_recourse_profit_finite_number_required",
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "quantile_label": self.quantile_label,
            "wait_economics_sha256": self.wait_economics_sha256,
            "now_immediate_economics_sha256": self.now_immediate_economics_sha256,
            "now_recourse_economics_sha256": self.now_recourse_economics_sha256,
            "wait_profit_yuan": self.wait_profit_yuan,
            "now_immediate_profit_yuan": self.now_immediate_profit_yuan,
            "now_recourse_profit_yuan": self.now_recourse_profit_yuan,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "MatchedRecoursePoint":
        raw = dict(value)
        expected = {
            "quantile_label",
            "wait_economics_sha256",
            "now_immediate_economics_sha256",
            "now_recourse_economics_sha256",
            "wait_profit_yuan",
            "now_immediate_profit_yuan",
            "now_recourse_profit_yuan",
        }
        if set(raw) != expected:
            raise DispatchAdviceError("matched_recourse_point_unknown_fields")
        result = cls.create(**raw)
        if result.to_dict() != raw:
            raise DispatchAdviceError("matched_recourse_point_contract_mismatch")
        return result


@dataclass(frozen=True)
class DispatchAlternative:
    contract_version: str
    matched_recourse_status: str | None
    alternative_id: str
    action: DecisionActionType
    wait_minutes: int | None
    candidate_id: str | None
    current_order_ids: tuple[str, ...]
    current_cargo_ids: tuple[str, ...]
    current_cargo_piece_count: int
    vehicle_instance_ids: tuple[str, ...]
    vehicle_type_ids: tuple[str, ...]
    forecast_additional_cargo_count: int | None
    forecast_additional_volume_m3: float | None
    forecast_additional_weight_kg: float | None
    forecast_additional_revenue_yuan: float | None
    contribution_profit_p10_yuan: float | None
    contribution_profit_p50_yuan: float | None
    contribution_profit_p90_yuan: float | None
    incremental_profit_vs_now_p50_yuan: float | None
    sla_breach_probability: float | None
    cost_completeness: str
    feasibility_scope: FeasibilityScope
    reason_codes: tuple[str, ...]
    matched_recourse_points: tuple[MatchedRecoursePoint, ...]
    alternative_sha256: str

    @classmethod
    def create(
        cls,
        *,
        alternative_id: str,
        action: str | DecisionActionType,
        wait_minutes: int | None,
        candidate_id: str | None,
        current_order_ids: Sequence[str],
        current_cargo_ids: Sequence[str],
        current_cargo_piece_count: int,
        vehicle_type_ids: Sequence[str],
        forecast_additional_cargo_count: int | None,
        forecast_additional_volume_m3: float | None,
        forecast_additional_weight_kg: float | None,
        forecast_additional_revenue_yuan: float | None,
        contribution_profit_p10_yuan: float | None,
        contribution_profit_p50_yuan: float | None,
        contribution_profit_p90_yuan: float | None,
        incremental_profit_vs_now_p50_yuan: float | None,
        sla_breach_probability: float | None,
        cost_completeness: str,
        feasibility_scope: str | FeasibilityScope,
        reason_codes: Sequence[str],
        contract_version: str = DISPATCH_ALTERNATIVE_V3_VERSION,
        matched_recourse_status: str | None = None,
        matched_recourse_points: Sequence[MatchedRecoursePoint] = (),
        vehicle_instance_ids: Sequence[str] = (),
        _allow_v1_from_dict: bool = False,
    ) -> "DispatchAlternative":
        resolved_version = str(contract_version or "").strip()
        if resolved_version not in {
            DISPATCH_ALTERNATIVE_V1_VERSION,
            DISPATCH_ALTERNATIVE_V2_VERSION,
            DISPATCH_ALTERNATIVE_V3_VERSION,
        }:
            raise DispatchAdviceError("alternative_contract_version_invalid")
        if resolved_version == DISPATCH_ALTERNATIVE_V1_VERSION and not _allow_v1_from_dict:
            raise DispatchAdviceError("v1_alternative_creation_forbidden")
        if resolved_version == DISPATCH_ALTERNATIVE_V2_VERSION and not _allow_v1_from_dict:
            raise DispatchAdviceError("v2_alternative_creation_forbidden")
        try:
            supplied_points = tuple(matched_recourse_points)
        except TypeError as exc:
            raise DispatchAdviceError("matched_recourse_point_required") from exc
        if any(not isinstance(item, MatchedRecoursePoint) for item in supplied_points):
            raise DispatchAdviceError("matched_recourse_point_required")
        point_order = {"P10": 0, "P50": 1, "P90": 2}
        resolved_points = tuple(
            sorted(supplied_points, key=lambda item: point_order[item.quantile_label])
        )
        resolved_matched_status = (
            None
            if matched_recourse_status is None
            else str(matched_recourse_status).strip().upper()
        )
        resolved_action = _enum_value(
            DecisionActionType,
            action.value if isinstance(action, DecisionActionType) else action,
            "action_invalid",
        )
        resolved_scope = _enum_value(
            FeasibilityScope,
            (
                feasibility_scope.value
                if isinstance(feasibility_scope, FeasibilityScope)
                else feasibility_scope
            ),
            "feasibility_scope_invalid",
        )
        resolved_candidate_id = _optional_text(candidate_id)
        if wait_minutes is not None and (
            isinstance(wait_minutes, bool) or not isinstance(wait_minutes, int) or wait_minutes <= 0
        ):
            raise DispatchAdviceError("wait_minutes_positive_integer_required")
        orders = _unique_sorted_ids(current_order_ids, "current_order_ids_invalid")
        cargo = _unique_sorted_ids(current_cargo_ids, "current_cargo_ids_invalid")
        if (
            isinstance(current_cargo_piece_count, bool)
            or not isinstance(current_cargo_piece_count, int)
            or current_cargo_piece_count < 0
        ):
            raise DispatchAdviceError("cargo_piece_count_non_negative_required")
        if current_cargo_piece_count != len(cargo):
            raise DispatchAdviceError("cargo_piece_count_mismatch")
        vehicles = _sorted_ids(vehicle_type_ids, "vehicle_type_ids_invalid")
        vehicle_instances = _unique_sorted_ids(
            vehicle_instance_ids,
            "vehicle_instance_ids_invalid",
        )
        forecast_count = _optional_count(
            forecast_additional_cargo_count,
            "forecast_cargo_count_non_negative_integer_required",
        )
        forecast_volume = _non_negative_optional(
            forecast_additional_volume_m3,
            "forecast_volume_non_negative_number_required",
        )
        forecast_weight = _non_negative_optional(
            forecast_additional_weight_kg,
            "forecast_weight_non_negative_number_required",
        )
        forecast_revenue = _non_negative_optional(
            forecast_additional_revenue_yuan,
            "forecast_revenue_non_negative_number_required",
        )
        p10 = _optional_number(
            contribution_profit_p10_yuan,
            "profit_quantile_finite_number_required",
        )
        p50 = _optional_number(
            contribution_profit_p50_yuan,
            "profit_quantile_finite_number_required",
        )
        p90 = _optional_number(
            contribution_profit_p90_yuan,
            "profit_quantile_finite_number_required",
        )
        incremental = _optional_number(
            incremental_profit_vs_now_p50_yuan,
            "incremental_profit_finite_number_required",
        )
        probability = _optional_number(
            sla_breach_probability,
            "probability_finite_number_required",
        )
        if probability is not None and not 0.0 <= probability <= 1.0:
            raise DispatchAdviceError("probability_out_of_range")
        completeness = str(cost_completeness or "").strip().upper()
        if completeness not in _COST_COMPLETENESS:
            raise DispatchAdviceError("cost_completeness_invalid")
        profits = (p10, p50, p90)
        if completeness == "COMPLETE":
            if any(value is None for value in profits):
                raise DispatchAdviceError("complete_cost_profit_required")
            if not p10 <= p50 <= p90:
                raise DispatchAdviceError("profit_quantiles_out_of_order")
        elif any(value is not None for value in (*profits, incremental)):
            raise DispatchAdviceError("incomplete_cost_profit_forbidden")

        forecast_values = (
            forecast_count,
            forecast_volume,
            forecast_weight,
            forecast_revenue,
        )
        if resolved_action is DecisionActionType.WAIT:
            if wait_minutes is None:
                raise DispatchAdviceError("wait_minutes_required")
            if resolved_candidate_id is not None:
                raise DispatchAdviceError("wait_candidate_not_allowed")
            if resolved_scope is not FeasibilityScope.CAPACITY_ECONOMIC_FORECAST:
                raise DispatchAdviceError("wait_feasibility_scope_invalid")
            if any(value is None for value in forecast_values):
                raise DispatchAdviceError("wait_forecast_aggregate_required")
        elif resolved_action is DecisionActionType.DISPATCH_NOW:
            if wait_minutes is not None:
                raise DispatchAdviceError("dispatch_wait_not_allowed")
            if resolved_candidate_id is None:
                raise DispatchAdviceError("dispatch_candidate_required")
            if resolved_scope is not FeasibilityScope.CURRENT_3D_RULE_VERIFIED:
                raise DispatchAdviceError("dispatch_feasibility_scope_invalid")
            if any(value is not None for value in forecast_values):
                raise DispatchAdviceError("dispatch_forecast_aggregate_not_allowed")
            if not cargo or not vehicles:
                raise DispatchAdviceError("dispatch_current_allocation_required")
            if resolved_version == DISPATCH_ALTERNATIVE_V3_VERSION and (
                not vehicle_instances or len(vehicle_instances) != len(vehicles)
            ):
                raise DispatchAdviceError("dispatch_vehicle_instances_required")
        else:
            if wait_minutes is not None:
                raise DispatchAdviceError("manual_review_wait_not_allowed")
            if resolved_scope is not FeasibilityScope.MANUAL_REVIEW_ONLY:
                raise DispatchAdviceError("manual_review_feasibility_scope_invalid")
            if any(value is not None for value in forecast_values):
                raise DispatchAdviceError("manual_review_forecast_aggregate_not_allowed")

        if resolved_version != DISPATCH_ALTERNATIVE_V3_VERSION and vehicle_instances:
            raise DispatchAdviceError("legacy_vehicle_instance_ids_forbidden")
        if (
            resolved_version == DISPATCH_ALTERNATIVE_V3_VERSION
            and resolved_action is not DecisionActionType.DISPATCH_NOW
            and vehicle_instances
        ):
            raise DispatchAdviceError("non_dispatch_vehicle_instance_ids_forbidden")

        if resolved_version == DISPATCH_ALTERNATIVE_V1_VERSION:
            if resolved_matched_status is not None:
                raise DispatchAdviceError("v1_matched_recourse_status_forbidden")
            if resolved_points:
                raise DispatchAdviceError("v1_matched_recourse_points_forbidden")
        elif resolved_action is DecisionActionType.WAIT:
            if resolved_matched_status == "READY":
                if not resolved_points:
                    raise DispatchAdviceError("v2_wait_matched_recourse_points_required")
                if tuple(item.quantile_label for item in resolved_points) != (
                    "P10",
                    "P50",
                    "P90",
                ):
                    raise DispatchAdviceError("v2_wait_matched_recourse_quantiles_invalid")
                point_profits_complete = all(
                    value is not None
                    for point in resolved_points
                    for value in (
                        point.wait_profit_yuan,
                        point.now_immediate_profit_yuan,
                        point.now_recourse_profit_yuan,
                    )
                )
                if completeness == "COMPLETE" and not point_profits_complete:
                    raise DispatchAdviceError("v2_wait_matched_recourse_profit_required")
                if completeness == "MISSING_REQUIRED" and point_profits_complete:
                    raise DispatchAdviceError("v2_wait_cost_completeness_mismatch")
                if completeness == "COMPLETE":
                    wait_profits = tuple(item.wait_profit_yuan for item in resolved_points)
                    if wait_profits != profits:
                        raise DispatchAdviceError("wait_profit_points_mismatch")
                    expected_incremental = resolved_points[1].pairwise_gain_yuan
                    if incremental is None or not math.isclose(
                        incremental,
                        expected_incremental,
                        rel_tol=0.0,
                        abs_tol=1e-9,
                    ):
                        raise DispatchAdviceError("incremental_profit_pairwise_mismatch")
            elif resolved_matched_status == "BASELINE_NOT_READY":
                if resolved_points:
                    raise DispatchAdviceError("matched_baseline_points_forbidden")
                if incremental is not None:
                    raise DispatchAdviceError("matched_baseline_incremental_forbidden")
                if completeness != "MISSING_REQUIRED":
                    raise DispatchAdviceError("matched_baseline_complete_cost_forbidden")
                if "MATCHED_NOW_BASELINE_NOT_READY" not in reason_codes:
                    raise DispatchAdviceError("matched_now_baseline_reason_required")
            else:
                raise DispatchAdviceError("v2_wait_matched_recourse_status_invalid")
        else:
            if resolved_matched_status != "NOT_APPLICABLE":
                if resolved_action is DecisionActionType.DISPATCH_NOW:
                    raise DispatchAdviceError("v2_now_matched_recourse_status_invalid")
                raise DispatchAdviceError("v2_non_wait_matched_recourse_status_invalid")
            if resolved_points:
                if resolved_action is DecisionActionType.DISPATCH_NOW:
                    raise DispatchAdviceError("v2_now_matched_recourse_points_forbidden")
                raise DispatchAdviceError("v2_non_wait_matched_recourse_points_forbidden")

        body = {
            "contract_version": resolved_version,
            "alternative_id": _required_text(alternative_id, "alternative_id_required"),
            "action": resolved_action.value,
            "current_order_ids": list(orders),
            "current_cargo_ids": list(cargo),
            "current_cargo_piece_count": current_cargo_piece_count,
            "vehicle_type_ids": list(vehicles),
            "forecast_additional_cargo_count": forecast_count,
            "forecast_additional_volume_m3": forecast_volume,
            "forecast_additional_weight_kg": forecast_weight,
            "forecast_additional_revenue_yuan": forecast_revenue,
            "contribution_profit_p10_yuan": p10,
            "contribution_profit_p50_yuan": p50,
            "contribution_profit_p90_yuan": p90,
            "incremental_profit_vs_now_p50_yuan": incremental,
            "sla_breach_probability": probability,
            "cost_completeness": completeness,
            "feasibility_scope": resolved_scope.value,
            "reason_codes": list(_unique_sorted_ids(reason_codes, "reason_codes_invalid")),
        }
        if resolved_version in {
            DISPATCH_ALTERNATIVE_V2_VERSION,
            DISPATCH_ALTERNATIVE_V3_VERSION,
        }:
            body["matched_recourse_status"] = resolved_matched_status
            body["matched_recourse_points"] = [item.to_dict() for item in resolved_points]
        if resolved_version == DISPATCH_ALTERNATIVE_V3_VERSION:
            body["vehicle_instance_ids"] = list(vehicle_instances)
        if wait_minutes is not None:
            body["wait_minutes"] = wait_minutes
        if resolved_candidate_id is not None:
            body["candidate_id"] = resolved_candidate_id
        return cls(
            contract_version=resolved_version,
            matched_recourse_status=resolved_matched_status,
            alternative_id=body["alternative_id"],
            action=resolved_action,
            wait_minutes=wait_minutes,
            candidate_id=resolved_candidate_id,
            current_order_ids=orders,
            current_cargo_ids=cargo,
            current_cargo_piece_count=current_cargo_piece_count,
            vehicle_instance_ids=vehicle_instances,
            vehicle_type_ids=vehicles,
            forecast_additional_cargo_count=forecast_count,
            forecast_additional_volume_m3=forecast_volume,
            forecast_additional_weight_kg=forecast_weight,
            forecast_additional_revenue_yuan=forecast_revenue,
            contribution_profit_p10_yuan=p10,
            contribution_profit_p50_yuan=p50,
            contribution_profit_p90_yuan=p90,
            incremental_profit_vs_now_p50_yuan=incremental,
            sla_breach_probability=probability,
            cost_completeness=completeness,
            feasibility_scope=resolved_scope,
            reason_codes=tuple(body["reason_codes"]),
            matched_recourse_points=resolved_points,
            alternative_sha256=canonical_sha256(body),
        )

    def body(self) -> dict[str, Any]:
        value = {
            "contract_version": self.contract_version,
            "alternative_id": self.alternative_id,
            "action": self.action.value,
            "current_order_ids": list(self.current_order_ids),
            "current_cargo_ids": list(self.current_cargo_ids),
            "current_cargo_piece_count": self.current_cargo_piece_count,
            "vehicle_type_ids": list(self.vehicle_type_ids),
            "forecast_additional_cargo_count": self.forecast_additional_cargo_count,
            "forecast_additional_volume_m3": self.forecast_additional_volume_m3,
            "forecast_additional_weight_kg": self.forecast_additional_weight_kg,
            "forecast_additional_revenue_yuan": self.forecast_additional_revenue_yuan,
            "contribution_profit_p10_yuan": self.contribution_profit_p10_yuan,
            "contribution_profit_p50_yuan": self.contribution_profit_p50_yuan,
            "contribution_profit_p90_yuan": self.contribution_profit_p90_yuan,
            "incremental_profit_vs_now_p50_yuan": (self.incremental_profit_vs_now_p50_yuan),
            "sla_breach_probability": self.sla_breach_probability,
            "cost_completeness": self.cost_completeness,
            "feasibility_scope": self.feasibility_scope.value,
            "reason_codes": list(self.reason_codes),
        }
        if self.contract_version in {
            DISPATCH_ALTERNATIVE_V2_VERSION,
            DISPATCH_ALTERNATIVE_V3_VERSION,
        }:
            value["matched_recourse_status"] = self.matched_recourse_status
            value["matched_recourse_points"] = [
                item.to_dict() for item in self.matched_recourse_points
            ]
        if self.contract_version == DISPATCH_ALTERNATIVE_V3_VERSION:
            value["vehicle_instance_ids"] = list(self.vehicle_instance_ids)
        if self.wait_minutes is not None:
            value["wait_minutes"] = self.wait_minutes
        if self.candidate_id is not None:
            value["candidate_id"] = self.candidate_id
        return value

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "alternative_sha256": self.alternative_sha256}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DispatchAlternative":
        raw = dict(value)
        stored_hash = str(raw.pop("alternative_sha256", ""))
        if canonical_sha256(raw) != stored_hash:
            raise DispatchAdviceError("alternative_hash_mismatch")
        version = raw.get("contract_version")
        if version not in {
            DISPATCH_ALTERNATIVE_V1_VERSION,
            DISPATCH_ALTERNATIVE_V2_VERSION,
            DISPATCH_ALTERNATIVE_V3_VERSION,
        }:
            raise DispatchAdviceError("alternative_contract_version_invalid")
        result = cls.create(
            contract_version=version,
            _allow_v1_from_dict=True,
            matched_recourse_status=raw.get("matched_recourse_status"),
            alternative_id=raw.get("alternative_id"),
            action=raw.get("action"),
            wait_minutes=raw.get("wait_minutes"),
            candidate_id=raw.get("candidate_id"),
            current_order_ids=raw.get("current_order_ids") or (),
            current_cargo_ids=raw.get("current_cargo_ids") or (),
            current_cargo_piece_count=raw.get("current_cargo_piece_count"),
            vehicle_instance_ids=raw.get("vehicle_instance_ids") or (),
            vehicle_type_ids=raw.get("vehicle_type_ids") or (),
            forecast_additional_cargo_count=raw.get("forecast_additional_cargo_count"),
            forecast_additional_volume_m3=raw.get("forecast_additional_volume_m3"),
            forecast_additional_weight_kg=raw.get("forecast_additional_weight_kg"),
            forecast_additional_revenue_yuan=raw.get("forecast_additional_revenue_yuan"),
            contribution_profit_p10_yuan=raw.get("contribution_profit_p10_yuan"),
            contribution_profit_p50_yuan=raw.get("contribution_profit_p50_yuan"),
            contribution_profit_p90_yuan=raw.get("contribution_profit_p90_yuan"),
            incremental_profit_vs_now_p50_yuan=raw.get("incremental_profit_vs_now_p50_yuan"),
            sla_breach_probability=raw.get("sla_breach_probability"),
            cost_completeness=raw.get("cost_completeness"),
            feasibility_scope=raw.get("feasibility_scope"),
            reason_codes=raw.get("reason_codes") or (),
            matched_recourse_points=tuple(
                MatchedRecoursePoint.from_dict(item)
                for item in raw.get("matched_recourse_points") or ()
            ),
        )
        if result.to_dict() != dict(value):
            raise DispatchAdviceError("alternative_contract_mismatch")
        return result


@dataclass(frozen=True)
class DispatchAdvice:
    contract_version: str
    status: DispatchAdviceStatus
    source_snapshot_sha256: str
    recommended_alternative_id: str | None
    alternatives: tuple[DispatchAlternative, ...]
    forecast_scenario_set_sha256: str | None
    economics_version: str
    business_contract_version: str
    solver_config_sha256: str
    generated_at: datetime
    valid_until: datetime
    evidence_label: str
    assurance_labels: tuple[str, ...]
    production_release_allowed: bool
    advice_sha256: str

    @property
    def recommended(self) -> DispatchAlternative | None:
        if self.recommended_alternative_id is None:
            return None
        return next(
            item
            for item in self.alternatives
            if item.alternative_id == self.recommended_alternative_id
        )

    @classmethod
    def create(
        cls,
        *,
        status: str | DispatchAdviceStatus,
        source_snapshot_sha256: str,
        recommended_alternative_id: str | None,
        alternatives: Sequence[DispatchAlternative],
        forecast_scenario_set_sha256: str | None,
        economics_version: str,
        business_contract_version: str,
        solver_config_sha256: str,
        generated_at: datetime,
        valid_until: datetime,
        evidence_label: str,
        contract_version: str = DISPATCH_ADVICE_V3_VERSION,
        _allow_v1_from_dict: bool = False,
    ) -> "DispatchAdvice":
        resolved_version = str(contract_version or "").strip()
        if resolved_version not in {
            DISPATCH_ADVICE_V1_VERSION,
            DISPATCH_ADVICE_V2_VERSION,
            DISPATCH_ADVICE_V3_VERSION,
        }:
            raise DispatchAdviceError("advice_contract_version_invalid")
        if resolved_version == DISPATCH_ADVICE_V1_VERSION and not _allow_v1_from_dict:
            raise DispatchAdviceError("v1_advice_creation_forbidden")
        if resolved_version == DISPATCH_ADVICE_V2_VERSION and not _allow_v1_from_dict:
            raise DispatchAdviceError("v2_advice_creation_forbidden")
        resolved_status = _enum_value(
            DispatchAdviceStatus,
            status.value if isinstance(status, DispatchAdviceStatus) else status,
            "advice_status_invalid",
        )
        generated = _aware_time(generated_at, "generated_at_timezone_required")
        valid = _aware_time(valid_until, "valid_until_timezone_required")
        if valid <= generated:
            raise DispatchAdviceError("valid_until_after_generated_at_required")
        try:
            supplied_alternatives = tuple(alternatives)
        except TypeError as exc:
            raise DispatchAdviceError("dispatch_alternative_required") from exc
        if any(not isinstance(item, DispatchAlternative) for item in supplied_alternatives):
            raise DispatchAdviceError("dispatch_alternative_required")
        resolved_alternatives = tuple(
            sorted(supplied_alternatives, key=lambda item: item.alternative_id)
        )
        expected_alternative_version = {
            DISPATCH_ADVICE_V1_VERSION: DISPATCH_ALTERNATIVE_V1_VERSION,
            DISPATCH_ADVICE_V2_VERSION: DISPATCH_ALTERNATIVE_V2_VERSION,
            DISPATCH_ADVICE_V3_VERSION: DISPATCH_ALTERNATIVE_V3_VERSION,
        }[resolved_version]
        if any(
            item.contract_version != expected_alternative_version for item in resolved_alternatives
        ):
            raise DispatchAdviceError("advice_alternative_version_mismatch")
        alternative_ids = tuple(item.alternative_id for item in resolved_alternatives)
        if len(set(alternative_ids)) != len(alternative_ids):
            raise DispatchAdviceError("alternative_id_duplicate")
        recommendation = _optional_text(recommended_alternative_id)
        if resolved_status is DispatchAdviceStatus.ADVICE_READY and recommendation is None:
            raise DispatchAdviceError("recommended_alternative_required")
        if recommendation is not None and recommendation not in alternative_ids:
            raise DispatchAdviceError("recommended_alternative_not_found")
        label = str(evidence_label or "").strip().upper()
        if label not in _EVIDENCE_LABELS:
            raise DispatchAdviceError("evidence_label_invalid")
        body = {
            "contract_version": resolved_version,
            "status": resolved_status.value,
            "source_snapshot_sha256": _sha256(
                source_snapshot_sha256,
                "source_snapshot_sha256_invalid",
            ),
            "recommended_alternative_id": recommendation,
            "alternatives": [item.to_dict() for item in resolved_alternatives],
            "forecast_scenario_set_sha256": _sha256(
                forecast_scenario_set_sha256,
                "forecast_scenario_set_sha256_invalid",
                optional=True,
            ),
            "economics_version": _required_text(
                economics_version,
                "economics_version_required",
            ),
            "business_contract_version": _required_text(
                business_contract_version,
                "business_contract_version_required",
            ),
            "solver_config_sha256": _sha256(
                solver_config_sha256,
                "solver_config_sha256_invalid",
            ),
            "generated_at": generated.isoformat(),
            "valid_until": valid.isoformat(),
            "evidence_label": label,
            "assurance_labels": list(ASSURANCE_LABELS),
            "production_release_allowed": False,
        }
        return cls(
            contract_version=resolved_version,
            status=resolved_status,
            source_snapshot_sha256=body["source_snapshot_sha256"],
            recommended_alternative_id=recommendation,
            alternatives=resolved_alternatives,
            forecast_scenario_set_sha256=body["forecast_scenario_set_sha256"],
            economics_version=body["economics_version"],
            business_contract_version=body["business_contract_version"],
            solver_config_sha256=body["solver_config_sha256"],
            generated_at=generated,
            valid_until=valid,
            evidence_label=label,
            assurance_labels=ASSURANCE_LABELS,
            production_release_allowed=False,
            advice_sha256=canonical_sha256(body),
        )

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "status": self.status.value,
            "source_snapshot_sha256": self.source_snapshot_sha256,
            "recommended_alternative_id": self.recommended_alternative_id,
            "alternatives": [item.to_dict() for item in self.alternatives],
            "forecast_scenario_set_sha256": self.forecast_scenario_set_sha256,
            "economics_version": self.economics_version,
            "business_contract_version": self.business_contract_version,
            "solver_config_sha256": self.solver_config_sha256,
            "generated_at": self.generated_at.isoformat(),
            "valid_until": self.valid_until.isoformat(),
            "evidence_label": self.evidence_label,
            "assurance_labels": list(self.assurance_labels),
            "production_release_allowed": self.production_release_allowed,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "advice_sha256": self.advice_sha256}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DispatchAdvice":
        raw = dict(value)
        stored_hash = str(raw.pop("advice_sha256", ""))
        if canonical_sha256(raw) != stored_hash:
            raise DispatchAdviceError("advice_hash_mismatch")
        version = raw.get("contract_version")
        if version not in {
            DISPATCH_ADVICE_V1_VERSION,
            DISPATCH_ADVICE_V2_VERSION,
            DISPATCH_ADVICE_V3_VERSION,
        }:
            raise DispatchAdviceError("advice_contract_version_invalid")
        if raw.get("production_release_allowed") is not False:
            raise DispatchAdviceError("production_release_must_be_false")
        if tuple(raw.get("assurance_labels") or ()) != ASSURANCE_LABELS:
            raise DispatchAdviceError("assurance_labels_invalid")
        result = cls.create(
            contract_version=version,
            _allow_v1_from_dict=True,
            status=raw.get("status"),
            source_snapshot_sha256=raw.get("source_snapshot_sha256"),
            recommended_alternative_id=raw.get("recommended_alternative_id"),
            alternatives=tuple(
                DispatchAlternative.from_dict(item) for item in raw.get("alternatives") or ()
            ),
            forecast_scenario_set_sha256=raw.get("forecast_scenario_set_sha256"),
            economics_version=raw.get("economics_version"),
            business_contract_version=raw.get("business_contract_version"),
            solver_config_sha256=raw.get("solver_config_sha256"),
            generated_at=raw.get("generated_at"),
            valid_until=raw.get("valid_until"),
            evidence_label=raw.get("evidence_label"),
        )
        if result.to_dict() != dict(value):
            raise DispatchAdviceError("advice_contract_mismatch")
        return result


__all__ = [
    "ASSURANCE_LABELS",
    "DISPATCH_ADVICE_VERSION",
    "DISPATCH_ADVICE_V1_VERSION",
    "DISPATCH_ADVICE_V2_VERSION",
    "DISPATCH_ADVICE_V3_VERSION",
    "DISPATCH_ALTERNATIVE_VERSION",
    "DISPATCH_ALTERNATIVE_V1_VERSION",
    "DISPATCH_ALTERNATIVE_V2_VERSION",
    "DISPATCH_ALTERNATIVE_V3_VERSION",
    "DispatchAdvice",
    "DispatchAdviceError",
    "DispatchAdviceStatus",
    "DispatchAlternative",
    "FeasibilityScope",
    "MatchedRecoursePoint",
]
