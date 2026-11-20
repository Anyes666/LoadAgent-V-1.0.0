"""Frozen evidence contracts for matched rolling-dispatch recourse."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
import re
from typing import Any, Mapping, Sequence

from src.loadagent.domain.decision_snapshot import DecisionSnapshotRecord
from src.loadagent.domain.dispatch_economics import (
    ECONOMIC_COMPONENTS,
    ContributionProfitResult,
    evaluate_contribution_profit,
)
from src.loadagent.domain.operational_contracts import (
    MoneyAmount,
    ValueStatus,
    canonical_sha256,
)


DISPATCH_ECONOMICS_SCENARIO_VERSION = "loadagent-dispatch-economics-scenario-v1"
VEHICLE_AVAILABILITY_SCENARIO_VERSION = "loadagent-vehicle-availability-scenario-v1"
FORECAST_CARGO_CONSTRAINT_SET_VERSION = "loadagent-forecast-cargo-constraint-set-v1"
PRODUCTION_AUTOMATION_STATUS = "NO_GO_PRODUCTION_AUTOMATION"

_SHA256 = re.compile(r"^[0-9A-Fa-f]{64}$")
_BRANCHES = {"NOW_IMMEDIATE", "NOW_RECOURSE", "WAIT_DISPATCH"}
_QUANTILES = {"P10", "P50", "P90"}


class RecourseContractError(ValueError):
    """Raised when frozen recourse evidence is ambiguous or unverifiable."""


def _text(value: Any, reason: str) -> str:
    result = str(value or "").strip()
    if not result:
        raise RecourseContractError(reason)
    return result


def _hash(value: Any, reason: str, *, optional: bool = False) -> str | None:
    if optional and value is None:
        return None
    result = str(value or "").strip()
    if not _SHA256.fullmatch(result):
        raise RecourseContractError(reason)
    return result.upper()


def _aware(value: Any, reason: str) -> datetime:
    if isinstance(value, datetime):
        result = value
    else:
        try:
            result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise RecourseContractError(reason) from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise RecourseContractError(reason)
    return result


def _positive_integer(value: Any, reason: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise RecourseContractError(reason)
    return value


def _positive_number(value: Any, reason: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RecourseContractError(reason)
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise RecourseContractError(reason)
    return result


def _positive_fixed(value: Any, scale: int, reason: str) -> float:
    number = _positive_number(value, reason)
    scaled = int(round(number * scale))
    if scaled <= 0:
        raise RecourseContractError(reason)
    return scaled / scale


def _forecast_money(value: Any, field: str) -> MoneyAmount:
    if not isinstance(value, MoneyAmount):
        raise RecourseContractError("forecast_bucket_money_amount_required")
    if value.status is ValueStatus.KNOWN:
        evidence = _hash(value.evidence_sha256, f"{field}_evidence_required")
        cents = int(round(value.arithmetic_value() * 100))
        if cents < 0:
            raise RecourseContractError(f"{field}_non_negative_required")
        return MoneyAmount.known(cents / 100, evidence)
    if value.status is ValueStatus.NOT_APPLICABLE:
        _hash(value.evidence_sha256, f"{field}_rule_evidence_required")
    return value


def _sorted_texts(values: Sequence[Any], reason: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise RecourseContractError(reason)
    try:
        result = tuple(sorted(_text(item, reason) for item in values))
    except TypeError as exc:
        raise RecourseContractError(reason) from exc
    if len(result) != len(set(result)):
        raise RecourseContractError(reason)
    return result


def _reject_unknown(raw: Mapping[str, Any], expected: set[str], prefix: str) -> None:
    unknown = sorted(set(raw) - expected)
    if unknown:
        raise RecourseContractError(f"{prefix}_unknown_fields:{','.join(unknown)}")


def _money_body(value: MoneyAmount) -> dict[str, Any]:
    return {
        "status": value.status.value,
        "amount_yuan": value.amount_yuan,
        "evidence_sha256": value.evidence_sha256,
    }


def _money_from_dict(value: Any, field: str) -> MoneyAmount:
    if not isinstance(value, Mapping):
        raise RecourseContractError(f"{field}_money_mapping_required")
    raw = dict(value)
    _reject_unknown(raw, {"status", "amount_yuan", "evidence_sha256"}, f"{field}_money")
    try:
        return MoneyAmount(
            ValueStatus(raw.get("status")),
            raw.get("amount_yuan"),
            raw.get("evidence_sha256"),
        )
    except (TypeError, ValueError) as exc:
        raise RecourseContractError(f"{field}_money_invalid") from exc


def _validate_profit(value: ContributionProfitResult) -> None:
    if not isinstance(value, ContributionProfitResult):
        raise RecourseContractError("profit_result_required")
    if value.result_sha256 != canonical_sha256(value.body()):
        raise RecourseContractError("profit_result_hash_mismatch")
    for name in ECONOMIC_COMPONENTS:
        amount = value.components[name]
        if amount.status is ValueStatus.KNOWN:
            _hash(
                amount.evidence_sha256,
                f"known_money_evidence_required:{name}",
            )
        elif amount.status is ValueStatus.NOT_APPLICABLE:
            _hash(
                amount.evidence_sha256,
                f"not_applicable_rule_evidence_required:{name}",
            )
    missing = tuple(
        name for name in ECONOMIC_COMPONENTS if value.components[name].status is ValueStatus.MISSING
    )
    if missing and (
        value.status != "PROFIT_NOT_DETERMINABLE"
        or value.total.status is not ValueStatus.MISSING
        or value.missing_fields != missing
    ):
        raise RecourseContractError("missing_money_profit_must_fail_closed")


def _profit_from_dict(value: Any) -> ContributionProfitResult:
    if not isinstance(value, Mapping):
        raise RecourseContractError("profit_result_mapping_required")
    raw = dict(value)
    _reject_unknown(
        raw,
        {
            "contract_version",
            "status",
            "components",
            "total",
            "missing_fields",
            "calculation_sha256",
            "result_sha256",
        },
        "profit_result",
    )
    components = raw.get("components")
    if not isinstance(components, Mapping):
        raise RecourseContractError("profit_components_mapping_required")
    _reject_unknown(dict(components), set(ECONOMIC_COMPONENTS), "profit_components")
    parsed = {
        name: _money_from_dict(components.get(name), f"profit:{name}")
        for name in ECONOMIC_COMPONENTS
    }
    result = evaluate_contribution_profit(**parsed)
    if result.to_dict() != raw:
        raise RecourseContractError("profit_result_contract_mismatch")
    _validate_profit(result)
    return result


@dataclass(frozen=True)
class DispatchEconomicsScenario:
    contract_version: str
    branch: str
    horizon_minutes: int
    quantile_label: str | None
    source_snapshot_sha256: str
    forecast_scenario_sha256: str | None
    forecast_cargo_constraints_sha256: str | None
    vehicle_scenario_sha256: str | None
    capacity_result_sha256: str
    allocation_sha256: str
    profit_result: ContributionProfitResult
    economics_scenario_sha256: str

    @classmethod
    def create(
        cls,
        *,
        branch: str,
        horizon_minutes: int,
        quantile_label: str | None,
        source_snapshot_sha256: str,
        forecast_scenario_sha256: str | None,
        forecast_cargo_constraints_sha256: str | None,
        vehicle_scenario_sha256: str | None,
        capacity_result_sha256: str,
        allocation_sha256: str,
        profit_result: ContributionProfitResult,
    ) -> "DispatchEconomicsScenario":
        resolved_branch = str(branch or "").strip().upper()
        if resolved_branch not in _BRANCHES:
            raise RecourseContractError("economics_branch_invalid")
        if isinstance(horizon_minutes, bool) or not isinstance(horizon_minutes, int):
            raise RecourseContractError("economics_horizon_integer_required")
        quantile = None if quantile_label is None else str(quantile_label).strip().upper()
        future_hashes = (
            _hash(forecast_scenario_sha256, "forecast_scenario_sha256_invalid", optional=True),
            _hash(
                forecast_cargo_constraints_sha256,
                "forecast_cargo_constraints_sha256_invalid",
                optional=True,
            ),
            _hash(vehicle_scenario_sha256, "vehicle_scenario_sha256_invalid", optional=True),
        )
        if resolved_branch == "NOW_IMMEDIATE":
            if horizon_minutes != 0 or quantile is not None or any(future_hashes):
                raise RecourseContractError("now_immediate_future_fields_forbidden")
        elif (
            horizon_minutes <= 0
            or quantile not in _QUANTILES
            or any(item is None for item in future_hashes)
        ):
            raise RecourseContractError("recourse_future_fields_required")
        _validate_profit(profit_result)
        result = cls(
            contract_version=DISPATCH_ECONOMICS_SCENARIO_VERSION,
            branch=resolved_branch,
            horizon_minutes=horizon_minutes,
            quantile_label=quantile,
            source_snapshot_sha256=_hash(source_snapshot_sha256, "source_snapshot_sha256_invalid"),
            forecast_scenario_sha256=future_hashes[0],
            forecast_cargo_constraints_sha256=future_hashes[1],
            vehicle_scenario_sha256=future_hashes[2],
            capacity_result_sha256=_hash(capacity_result_sha256, "capacity_result_sha256_invalid"),
            allocation_sha256=_hash(allocation_sha256, "allocation_sha256_required"),
            profit_result=profit_result,
            economics_scenario_sha256="",
        )
        object.__setattr__(result, "economics_scenario_sha256", canonical_sha256(result.body()))
        return result

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "branch": self.branch,
            "horizon_minutes": self.horizon_minutes,
            "quantile_label": self.quantile_label,
            "source_snapshot_sha256": self.source_snapshot_sha256,
            "forecast_scenario_sha256": self.forecast_scenario_sha256,
            "forecast_cargo_constraints_sha256": self.forecast_cargo_constraints_sha256,
            "vehicle_scenario_sha256": self.vehicle_scenario_sha256,
            "capacity_result_sha256": self.capacity_result_sha256,
            "allocation_sha256": self.allocation_sha256,
            "profit_result": self.profit_result.to_dict(),
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "economics_scenario_sha256": self.economics_scenario_sha256}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "DispatchEconomicsScenario":
        if not isinstance(value, Mapping):
            raise RecourseContractError("economics_scenario_mapping_required")
        raw = dict(value)
        expected = {
            "contract_version",
            "branch",
            "horizon_minutes",
            "quantile_label",
            "source_snapshot_sha256",
            "forecast_scenario_sha256",
            "forecast_cargo_constraints_sha256",
            "vehicle_scenario_sha256",
            "capacity_result_sha256",
            "allocation_sha256",
            "profit_result",
            "economics_scenario_sha256",
        }
        _reject_unknown(raw, expected, "economics_scenario")
        stored = str(raw.pop("economics_scenario_sha256", ""))
        if canonical_sha256(raw) != stored:
            raise RecourseContractError("economics_scenario_hash_mismatch")
        if raw.get("contract_version") != DISPATCH_ECONOMICS_SCENARIO_VERSION:
            raise RecourseContractError("economics_contract_version_invalid")
        result = cls.create(
            branch=raw.get("branch"),
            horizon_minutes=raw.get("horizon_minutes"),
            quantile_label=raw.get("quantile_label"),
            source_snapshot_sha256=raw.get("source_snapshot_sha256"),
            forecast_scenario_sha256=raw.get("forecast_scenario_sha256"),
            forecast_cargo_constraints_sha256=raw.get("forecast_cargo_constraints_sha256"),
            vehicle_scenario_sha256=raw.get("vehicle_scenario_sha256"),
            capacity_result_sha256=raw.get("capacity_result_sha256"),
            allocation_sha256=raw.get("allocation_sha256"),
            profit_result=_profit_from_dict(raw.get("profit_result")),
        )
        if result.to_dict() != dict(value):
            raise RecourseContractError("economics_scenario_contract_mismatch")
        return result


@dataclass(frozen=True)
class VehicleAvailabilityScenario:
    contract_version: str
    status: str
    source_snapshot_sha256: str
    forecast_scenario_sha256: str
    action_at: datetime
    available_vehicle_instance_ids: tuple[str, ...]
    reason_codes: tuple[str, ...]
    vehicle_scenario_sha256: str

    @classmethod
    def create(
        cls,
        *,
        forecast_scenario_sha256: str,
        action_at: datetime | str,
        available_vehicle_instance_ids: Sequence[str],
        status: str = "READY",
        reason_codes: Sequence[str] = (),
        snapshot: DecisionSnapshotRecord | None = None,
        source_snapshot_sha256: str | None = None,
    ) -> "VehicleAvailabilityScenario":
        resolved_status = str(status or "").strip().upper()
        if resolved_status not in {"READY", "VEHICLE_SCENARIO_NOT_READY"}:
            raise RecourseContractError("vehicle_scenario_status_invalid")
        ids = _sorted_texts(available_vehicle_instance_ids, "vehicle_instance_ids_invalid")
        reasons = _sorted_texts(reason_codes, "vehicle_scenario_reason_codes_invalid")
        if resolved_status == "READY" and (not ids or reasons):
            raise RecourseContractError("ready_vehicle_scenario_payload_invalid")
        if resolved_status == "VEHICLE_SCENARIO_NOT_READY" and (ids or not reasons):
            raise RecourseContractError("not_ready_vehicle_scenario_payload_invalid")
        action = _aware(action_at, "vehicle_action_at_invalid")
        if resolved_status == "READY" and snapshot is None:
            raise RecourseContractError("ready_vehicle_snapshot_required")
        source_hash = snapshot.snapshot_sha256 if snapshot is not None else source_snapshot_sha256
        source_hash = _hash(source_hash, "source_snapshot_sha256_invalid")
        if snapshot is not None:
            if (
                source_snapshot_sha256 is not None
                and _hash(source_snapshot_sha256, "source_snapshot_sha256_invalid") != source_hash
            ):
                raise RecourseContractError("vehicle_source_snapshot_mismatch")
            rows = {
                str(row.get("vehicle_instance_id") or ""): row
                for row in snapshot.available_vehicles
            }
            for vehicle_id in ids:
                row = rows.get(vehicle_id)
                if row is None:
                    raise RecourseContractError("vehicle_id_not_in_source_snapshot")
                if str(row.get("lane_id") or "").strip() != str(snapshot.lane_id or "").strip():
                    raise RecourseContractError("vehicle_lane_mismatch")
                if row.get("dispatch_eligible") is not True:
                    raise RecourseContractError("vehicle_not_dispatch_eligible")
                if row.get("approved_for_rolling_dispatch") is not True:
                    raise RecourseContractError("vehicle_not_approved")
                available_at = row.get("available_at")
                if available_at is None:
                    raise RecourseContractError("vehicle_available_at_required")
                if _aware(available_at, "vehicle_available_at_invalid") > action:
                    raise RecourseContractError("vehicle_available_at_after_action")
                available_until = row.get("available_until")
                if available_until is None:
                    raise RecourseContractError("vehicle_available_until_required")
                if _aware(available_until, "vehicle_available_until_invalid") < action:
                    raise RecourseContractError("vehicle_available_until_not_covering_action")
        result = cls(
            contract_version=VEHICLE_AVAILABILITY_SCENARIO_VERSION,
            status=resolved_status,
            source_snapshot_sha256=source_hash,
            forecast_scenario_sha256=_hash(
                forecast_scenario_sha256, "forecast_scenario_sha256_invalid"
            ),
            action_at=action,
            available_vehicle_instance_ids=ids,
            reason_codes=reasons,
            vehicle_scenario_sha256="",
        )
        object.__setattr__(result, "vehicle_scenario_sha256", canonical_sha256(result.body()))
        return result

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "status": self.status,
            "source_snapshot_sha256": self.source_snapshot_sha256,
            "forecast_scenario_sha256": self.forecast_scenario_sha256,
            "action_at": self.action_at.isoformat(),
            "available_vehicle_instance_ids": list(self.available_vehicle_instance_ids),
            "reason_codes": list(self.reason_codes),
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "vehicle_scenario_sha256": self.vehicle_scenario_sha256}

    @classmethod
    def from_dict(
        cls,
        value: Mapping[str, Any],
        *,
        snapshot: DecisionSnapshotRecord | None = None,
    ) -> "VehicleAvailabilityScenario":
        if not isinstance(value, Mapping):
            raise RecourseContractError("vehicle_scenario_mapping_required")
        raw = dict(value)
        expected = {
            "contract_version",
            "status",
            "source_snapshot_sha256",
            "forecast_scenario_sha256",
            "action_at",
            "available_vehicle_instance_ids",
            "reason_codes",
            "vehicle_scenario_sha256",
        }
        _reject_unknown(raw, expected, "vehicle_scenario")
        stored = str(raw.pop("vehicle_scenario_sha256", ""))
        if canonical_sha256(raw) != stored:
            raise RecourseContractError("vehicle_scenario_hash_mismatch")
        if raw.get("contract_version") != VEHICLE_AVAILABILITY_SCENARIO_VERSION:
            raise RecourseContractError("vehicle_contract_version_invalid")
        if raw.get("status") == "READY" and snapshot is None:
            raise RecourseContractError("ready_vehicle_snapshot_required")
        result = cls.create(
            status=raw.get("status"),
            source_snapshot_sha256=raw.get("source_snapshot_sha256"),
            forecast_scenario_sha256=raw.get("forecast_scenario_sha256"),
            action_at=raw.get("action_at"),
            available_vehicle_instance_ids=raw.get("available_vehicle_instance_ids") or (),
            reason_codes=raw.get("reason_codes") or (),
            snapshot=snapshot,
        )
        if result.to_dict() != dict(value):
            raise RecourseContractError("vehicle_scenario_contract_mismatch")
        return result


@dataclass(frozen=True)
class ForecastCargoConstraintBucket:
    forecast_bucket_key: str
    service_level: str
    cargo_category: str
    quantity: int
    unit_volume_m3: float
    unit_weight_kg: float
    unit_revenue: MoneyAmount
    unit_attributable_cost: MoneyAmount
    allow_split: bool
    pooling_group: str
    forbidden_vehicle_type_ids: tuple[str, ...]
    incompatible_forecast_bucket_keys: tuple[str, ...]
    constraint_evidence_sha256: str

    @classmethod
    def create(cls, **values: Any) -> "ForecastCargoConstraintBucket":
        if not isinstance(values.get("unit_revenue"), MoneyAmount) or not isinstance(
            values.get("unit_attributable_cost"), MoneyAmount
        ):
            raise RecourseContractError("forecast_bucket_money_amount_required")
        allow_split = values.get("allow_split")
        if not isinstance(allow_split, bool):
            raise RecourseContractError("forecast_bucket_allow_split_boolean_required")
        return cls(
            forecast_bucket_key=_text(
                values.get("forecast_bucket_key"), "forecast_bucket_key_required"
            ),
            service_level=_text(values.get("service_level"), "forecast_service_level_required"),
            cargo_category=_text(values.get("cargo_category"), "forecast_cargo_category_required"),
            quantity=_positive_integer(
                values.get("quantity"), "forecast_quantity_positive_integer_required"
            ),
            unit_volume_m3=_positive_fixed(
                values.get("unit_volume_m3"), 100, "forecast_unit_volume_not_representable"
            ),
            unit_weight_kg=_positive_fixed(
                values.get("unit_weight_kg"), 10, "forecast_unit_weight_not_representable"
            ),
            unit_revenue=_forecast_money(values["unit_revenue"], "forecast_unit_revenue"),
            unit_attributable_cost=_forecast_money(
                values["unit_attributable_cost"], "forecast_unit_attributable_cost"
            ),
            allow_split=allow_split,
            pooling_group=_text(values.get("pooling_group"), "forecast_pooling_group_required"),
            forbidden_vehicle_type_ids=_sorted_texts(
                values.get("forbidden_vehicle_type_ids"),
                "forecast_forbidden_vehicle_types_required",
            ),
            incompatible_forecast_bucket_keys=_sorted_texts(
                values.get("incompatible_forecast_bucket_keys"),
                "forecast_incompatible_bucket_keys_required",
            ),
            constraint_evidence_sha256=_hash(
                values.get("constraint_evidence_sha256"), "constraint_evidence_sha256_required"
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "forecast_bucket_key": self.forecast_bucket_key,
            "service_level": self.service_level,
            "cargo_category": self.cargo_category,
            "quantity": self.quantity,
            "unit_volume_m3": self.unit_volume_m3,
            "unit_weight_kg": self.unit_weight_kg,
            "unit_revenue": _money_body(self.unit_revenue),
            "unit_attributable_cost": _money_body(self.unit_attributable_cost),
            "allow_split": self.allow_split,
            "pooling_group": self.pooling_group,
            "forbidden_vehicle_type_ids": list(self.forbidden_vehicle_type_ids),
            "incompatible_forecast_bucket_keys": list(self.incompatible_forecast_bucket_keys),
            "constraint_evidence_sha256": self.constraint_evidence_sha256,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ForecastCargoConstraintBucket":
        if not isinstance(value, Mapping):
            raise RecourseContractError("forecast_bucket_mapping_required")
        raw = dict(value)
        expected = {
            "forecast_bucket_key",
            "service_level",
            "cargo_category",
            "quantity",
            "unit_volume_m3",
            "unit_weight_kg",
            "unit_revenue",
            "unit_attributable_cost",
            "allow_split",
            "pooling_group",
            "forbidden_vehicle_type_ids",
            "incompatible_forecast_bucket_keys",
            "constraint_evidence_sha256",
        }
        _reject_unknown(raw, expected, "forecast_bucket")
        return cls.create(
            **{
                **raw,
                "unit_revenue": _money_from_dict(raw.get("unit_revenue"), "forecast_unit_revenue"),
                "unit_attributable_cost": _money_from_dict(
                    raw.get("unit_attributable_cost"), "forecast_unit_attributable_cost"
                ),
            }
        )


@dataclass(frozen=True)
class ForecastCargoConstraintSet:
    contract_version: str
    status: str
    source_forecast_scenario_sha256: str
    buckets: tuple[ForecastCargoConstraintBucket, ...]
    reason_codes: tuple[str, ...]
    constraint_set_sha256: str

    @classmethod
    def create(
        cls,
        *,
        status: str,
        buckets: Sequence[ForecastCargoConstraintBucket],
        reason_codes: Sequence[str],
        forecast_scenario: Any = None,
        source_forecast_scenario_sha256: str | None = None,
    ) -> "ForecastCargoConstraintSet":
        resolved_status = str(status or "").strip().upper()
        if resolved_status not in {"READY", "FORECAST_CONSTRAINTS_NOT_READY"}:
            raise RecourseContractError("forecast_constraint_status_invalid")
        try:
            resolved_buckets = tuple(buckets)
        except TypeError as exc:
            raise RecourseContractError("forecast_constraint_buckets_required") from exc
        if any(not isinstance(item, ForecastCargoConstraintBucket) for item in resolved_buckets):
            raise RecourseContractError("forecast_constraint_bucket_required")
        resolved_buckets = tuple(
            sorted(resolved_buckets, key=lambda item: item.forecast_bucket_key)
        )
        keys = tuple(item.forecast_bucket_key for item in resolved_buckets)
        if len(keys) != len(set(keys)):
            raise RecourseContractError("forecast_bucket_key_duplicate")
        reasons = _sorted_texts(reason_codes, "forecast_constraint_reason_codes_invalid")
        if resolved_status == "READY" and reasons:
            raise RecourseContractError("ready_forecast_constraints_payload_invalid")
        if resolved_status == "FORECAST_CONSTRAINTS_NOT_READY" and (
            resolved_buckets or not reasons
        ):
            raise RecourseContractError("not_ready_forecast_constraints_payload_invalid")
        if resolved_status == "READY" and any(
            item.incompatible_forecast_bucket_keys for item in resolved_buckets
        ):
            raise RecourseContractError("FORECAST_INCOMPATIBILITY_UNSUPPORTED_V1")
        scenario_hash = source_forecast_scenario_sha256
        if resolved_status != "READY" and forecast_scenario is not None:
            body_method = getattr(forecast_scenario, "body", None)
            scenario_hash = getattr(forecast_scenario, "forecast_scenario_sha256", None)
            if not callable(body_method) or canonical_sha256(body_method()) != scenario_hash:
                raise RecourseContractError("authoritative_forecast_scenario_invalid")
        if resolved_status == "READY":
            if forecast_scenario is None:
                raise RecourseContractError("ready_forecast_scenario_required")
            body_method = getattr(forecast_scenario, "body", None)
            scenario_hash = getattr(forecast_scenario, "forecast_scenario_sha256", None)
            if not callable(body_method) or canonical_sha256(body_method()) != scenario_hash:
                raise RecourseContractError("authoritative_forecast_scenario_invalid")
            if (
                source_forecast_scenario_sha256 is not None
                and _hash(
                    source_forecast_scenario_sha256,
                    "source_forecast_scenario_sha256_invalid",
                )
                != scenario_hash
            ):
                raise RecourseContractError("forecast_constraint_source_mismatch")
            quantity = sum(item.quantity for item in resolved_buckets)
            volume = math.fsum(item.quantity * item.unit_volume_m3 for item in resolved_buckets)
            weight = math.fsum(item.quantity * item.unit_weight_kg for item in resolved_buckets)
            if quantity != forecast_scenario.forecast_cargo_count:
                raise RecourseContractError("forecast_constraint_quantity_mismatch")
            if not math.isclose(
                volume, forecast_scenario.forecast_volume_m3, rel_tol=1e-9, abs_tol=1e-6
            ):
                raise RecourseContractError("forecast_constraint_volume_mismatch")
            if not math.isclose(
                weight, forecast_scenario.forecast_weight_kg, rel_tol=1e-9, abs_tol=1e-6
            ):
                raise RecourseContractError("forecast_constraint_weight_mismatch")
            if any(
                item.unit_revenue.status is not ValueStatus.KNOWN
                or _hash(item.unit_revenue.evidence_sha256, "forecast_revenue_evidence_required")
                is None
                for item in resolved_buckets
            ):
                raise RecourseContractError("forecast_constraint_revenue_not_known")
            revenue = math.fsum(
                item.quantity * item.unit_revenue.arithmetic_value() for item in resolved_buckets
            )
            if not math.isclose(
                revenue, forecast_scenario.forecast_revenue_yuan, rel_tol=1e-9, abs_tol=1e-6
            ):
                raise RecourseContractError("forecast_constraint_revenue_mismatch")
        result = cls(
            contract_version=FORECAST_CARGO_CONSTRAINT_SET_VERSION,
            status=resolved_status,
            source_forecast_scenario_sha256=_hash(
                scenario_hash, "source_forecast_scenario_sha256_invalid"
            ),
            buckets=resolved_buckets,
            reason_codes=reasons,
            constraint_set_sha256="",
        )
        object.__setattr__(result, "constraint_set_sha256", canonical_sha256(result.body()))
        return result

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "status": self.status,
            "source_forecast_scenario_sha256": self.source_forecast_scenario_sha256,
            "buckets": [item.to_dict() for item in self.buckets],
            "reason_codes": list(self.reason_codes),
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "constraint_set_sha256": self.constraint_set_sha256}

    @classmethod
    def from_dict(
        cls,
        value: Mapping[str, Any],
        *,
        forecast_scenario: Any = None,
    ) -> "ForecastCargoConstraintSet":
        if not isinstance(value, Mapping):
            raise RecourseContractError("forecast_constraint_set_mapping_required")
        raw = dict(value)
        expected = {
            "contract_version",
            "status",
            "source_forecast_scenario_sha256",
            "buckets",
            "reason_codes",
            "constraint_set_sha256",
        }
        _reject_unknown(raw, expected, "forecast_constraint_set")
        stored = str(raw.pop("constraint_set_sha256", ""))
        if canonical_sha256(raw) != stored:
            raise RecourseContractError("forecast_constraint_set_hash_mismatch")
        if raw.get("contract_version") != FORECAST_CARGO_CONSTRAINT_SET_VERSION:
            raise RecourseContractError("forecast_constraint_contract_version_invalid")
        if raw.get("status") == "READY" and forecast_scenario is None:
            raise RecourseContractError("ready_forecast_scenario_required")
        result = cls.create(
            status=raw.get("status"),
            source_forecast_scenario_sha256=raw.get("source_forecast_scenario_sha256"),
            forecast_scenario=forecast_scenario,
            buckets=tuple(
                ForecastCargoConstraintBucket.from_dict(item) for item in raw.get("buckets") or ()
            ),
            reason_codes=raw.get("reason_codes") or (),
        )
        if result.to_dict() != dict(value):
            raise RecourseContractError("forecast_constraint_set_contract_mismatch")
        return result


__all__ = [
    "DISPATCH_ECONOMICS_SCENARIO_VERSION",
    "FORECAST_CARGO_CONSTRAINT_SET_VERSION",
    "PRODUCTION_AUTOMATION_STATUS",
    "VEHICLE_AVAILABILITY_SCENARIO_VERSION",
    "DispatchEconomicsScenario",
    "ForecastCargoConstraintBucket",
    "ForecastCargoConstraintSet",
    "RecourseContractError",
    "VehicleAvailabilityScenario",
]
