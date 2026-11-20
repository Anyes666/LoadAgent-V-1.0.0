"""Versioned data contracts and fail-closed readiness audits."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, is_dataclass
from datetime import datetime
from enum import Enum
from collections import Counter
from collections.abc import Mapping
import hashlib
import json
import math
from typing import Any, Sequence

try:
    import orjson
except ImportError:  # pragma: no cover - the strict implementation remains valid
    orjson = None


OPERATIONAL_CONTRACT_VERSION = "loadagent-operational-data-v1"


class ValueStatus(str, Enum):
    KNOWN = "KNOWN"
    MISSING = "MISSING"
    NOT_APPLICABLE = "NOT_APPLICABLE"


@dataclass(frozen=True)
class SourceMetadata:
    source_system: str
    source_record_id: str
    observed_at: datetime | None
    revision: int = 1
    confidence: str = "UNKNOWN"


@dataclass(frozen=True)
class MoneyAmount:
    status: ValueStatus
    amount_yuan: float | None = None
    evidence_sha256: str | None = None

    def __post_init__(self) -> None:
        status = ValueStatus(self.status)
        object.__setattr__(self, "status", status)
        if status is ValueStatus.KNOWN:
            if isinstance(self.amount_yuan, bool) or not isinstance(self.amount_yuan, (int, float)):
                raise ValueError("known_money_amount_required")
            if not math.isfinite(float(self.amount_yuan)):
                raise ValueError("known_money_amount_must_be_finite")
        elif self.amount_yuan is not None:
            raise ValueError("unknown_money_amount_must_be_null")

    @classmethod
    def known(cls, amount_yuan: float, evidence_sha256: str | None = None) -> "MoneyAmount":
        return cls(ValueStatus.KNOWN, float(amount_yuan), evidence_sha256)

    @classmethod
    def missing(cls) -> "MoneyAmount":
        return cls(ValueStatus.MISSING)

    @classmethod
    def not_applicable(cls) -> "MoneyAmount":
        return cls(ValueStatus.NOT_APPLICABLE)

    def arithmetic_value(self) -> float:
        if self.status is ValueStatus.KNOWN:
            return float(self.amount_yuan)
        if self.status is ValueStatus.NOT_APPLICABLE:
            return 0.0
        raise ValueError("missing_money_cannot_enter_arithmetic")


@dataclass(frozen=True)
class OrderRecord:
    order_id: str
    destination: str | None
    available_at: datetime | None
    service_level: str | None
    source: SourceMetadata


@dataclass(frozen=True)
class CargoItemRecord:
    cargo_id: str
    order_id: str
    weight_kg: float | None
    length_cm: float | None = None
    width_cm: float | None = None
    height_cm: float | None = None
    footprint_m2: float | None = None
    loading_meters: float | None = None
    geometry_level: str | None = None
    geometry_source: str | None = None
    geometry_confidence: str = "UNKNOWN"
    placement_resolution: str = "UNKNOWN"
    source: SourceMetadata | None = None
    orientation_constraints_known: bool = False
    can_rotate: bool | None = None
    can_stack: bool | None = None
    repeat_spec_id: str | None = None
    category: str | None = None
    shape: str | None = None


@dataclass(frozen=True)
class VehicleRecord:
    vehicle_id: str
    vehicle_type: str
    max_weight_kg: float | None
    inner_length_cm: float | None = None
    inner_width_cm: float | None = None
    inner_height_cm: float | None = None
    source: SourceMetadata | None = None


@dataclass(frozen=True)
class VehicleAvailabilityRecord:
    availability_id: str
    vehicle_id: str
    available_from: datetime | None
    available_until: datetime | None
    lane_id: str | None
    status: str
    source: SourceMetadata | None = None


@dataclass(frozen=True)
class ManualAdjustmentRecord:
    adjustment_id: str
    decision_id: str
    action: str
    reason: str
    actor_id: str
    occurred_at: datetime
    before_candidate_id: str | None = None
    after_candidate_id: str | None = None


@dataclass(frozen=True)
class CostRecord:
    cost_id: str
    batch_id: str
    cost_type: str
    amount: MoneyAmount
    source: SourceMetadata | None = None


@dataclass(frozen=True)
class CandidatePlanRecord:
    candidate_id: str
    input_snapshot_sha256: str
    config_sha256: str
    rule_version: str
    cargo_ids: tuple[str, ...]
    vehicle_ids: tuple[str, ...]
    status: str


@dataclass(frozen=True)
class DecisionOutcomeRecord:
    decision_id: str
    selected_candidate_id: str | None
    status: str
    confirmed_by: str | None
    confirmed_at: datetime | None
    actual_result_status: str = "NOT_RECORDED"


def _json_value(value: Any) -> Any:
    # Most runtime state is already composed of JSON primitives/containers.
    # Keep those on the shortest path while preserving special-value handling.
    if value is None or type(value) in (str, bool, int, float):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        items = [_json_value(item) for item in value]
        return sorted(items, key=str) if isinstance(value, set) else items
    if is_dataclass(value):
        return _json_value(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _json_default(value: Any) -> Any:
    if is_dataclass(value):
        return {field.name: getattr(value, field.name) for field in fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, set):
        return sorted((_json_value(item) for item in value), key=str)
    if isinstance(value, Mapping):
        return _json_value(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=_json_default,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest().upper()


def canonical_sha256_validated_json(value: Any) -> str:
    """Hash domain-validated JSON state without changing canonical bytes.

    This fast path is only for state assembled from contracts that have
    already rejected non-finite numbers. Arbitrary external values must use
    ``canonical_sha256``. Inputs that may serialize differently fall back to
    the strict standard-library implementation.
    """
    if orjson is None:
        return canonical_sha256(value)
    options = (
        orjson.OPT_SORT_KEYS
        | orjson.OPT_PASSTHROUGH_DATACLASS
        | orjson.OPT_PASSTHROUGH_DATETIME
        | orjson.OPT_PASSTHROUGH_SUBCLASS
    )
    try:
        payload = orjson.dumps(value, option=options, default=_json_default)
    except TypeError:
        return canonical_sha256(value)
    if b"e-" in payload or b"e+" in payload:
        return canonical_sha256(value)
    return hashlib.sha256(payload).hexdigest().upper()


def _row(value: Any) -> dict[str, Any]:
    if is_dataclass(value):
        return _json_value(value)
    if isinstance(value, Mapping):
        return _json_value(value)
    raise TypeError("operational_record_mapping_required")


def _issue(code: str, path: str, severity: str = "ERROR", detail: str = "") -> dict[str, str]:
    return {
        "code": code,
        "path": path,
        "severity": severity,
        "detail": detail,
    }


def _aware(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, datetime):
        return value.tzinfo is not None and value.utcoffset() is not None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _id_audit(rows: Sequence[dict[str, Any]], field: str, entity: str) -> list[dict[str, str]]:
    values = [str(row.get(field) or "").strip() for row in rows]
    issues = []
    if any(not value for value in values):
        issues.append(_issue("MISSING_STABLE_ID", f"{entity}.{field}"))
    duplicates = sorted(value for value, count in Counter(values).items() if value and count > 1)
    if duplicates:
        issues.append(
            _issue("DUPLICATE_STABLE_ID", f"{entity}.{field}", detail=",".join(duplicates))
        )
    return issues


def audit_operational_data(
    *,
    orders: Sequence[OrderRecord | Mapping[str, Any]],
    cargo_items: Sequence[CargoItemRecord | Mapping[str, Any]],
    vehicles: Sequence[VehicleRecord | Mapping[str, Any]],
    availability: Sequence[VehicleAvailabilityRecord | Mapping[str, Any]] = (),
    costs: Sequence[CostRecord | Mapping[str, Any]] = (),
    required_cost_types: Sequence[str] = (),
) -> dict[str, Any]:
    order_rows = [_row(value) for value in orders]
    cargo_rows = [_row(value) for value in cargo_items]
    vehicle_rows = [_row(value) for value in vehicles]
    availability_rows = [_row(value) for value in availability]
    cost_rows = [_row(value) for value in costs]
    issues: list[dict[str, str]] = []
    for rows, field, entity in (
        (order_rows, "order_id", "orders"),
        (cargo_rows, "cargo_id", "cargo_items"),
        (vehicle_rows, "vehicle_id", "vehicles"),
        (availability_rows, "availability_id", "availability"),
        (cost_rows, "cost_id", "costs"),
    ):
        issues.extend(_id_audit(rows, field, entity))

    order_ids = {str(row.get("order_id") or "") for row in order_rows}
    vehicle_ids = {str(row.get("vehicle_id") or "") for row in vehicle_rows}
    for index, row in enumerate(cargo_rows):
        if str(row.get("order_id") or "") not in order_ids:
            issues.append(_issue("UNKNOWN_ORDER_REFERENCE", f"cargo_items[{index}].order_id"))
        dims = [row.get(field) for field in ("length_cm", "width_cm", "height_cm")]
        present = [value is not None for value in dims]
        if any(present) and not all(present):
            issues.append(_issue("PARTIAL_GEOMETRY", f"cargo_items[{index}]"))
        for field, value in zip(("length_cm", "width_cm", "height_cm"), dims):
            valid = True
            if value is not None:
                try:
                    valid = (
                        not isinstance(value, bool)
                        and math.isfinite(float(value))
                        and float(value) > 0
                    )
                except (TypeError, ValueError):
                    valid = False
            if value is not None and not valid:
                issues.append(_issue("INVALID_POSITIVE_VALUE", f"cargo_items[{index}].{field}"))
        claimed = str(row.get("geometry_level") or "").upper()
        if claimed in {"G2", "G3"} and not all(present):
            issues.append(
                _issue("GEOMETRY_LEVEL_OVERCLAIMED", f"cargo_items[{index}].geometry_level")
            )

    for index, row in enumerate(availability_rows):
        if str(row.get("vehicle_id") or "") not in vehicle_ids:
            issues.append(_issue("UNKNOWN_VEHICLE_REFERENCE", f"availability[{index}].vehicle_id"))

    for entity, rows, fields in (
        ("orders", order_rows, ("available_at",)),
        ("availability", availability_rows, ("available_from", "available_until")),
    ):
        for index, row in enumerate(rows):
            for field in fields:
                if row.get(field) is not None and not _aware(row[field]):
                    issues.append(_issue("TIMEZONE_REQUIRED", f"{entity}[{index}].{field}"))

    for entity, rows in (
        ("orders", order_rows),
        ("cargo_items", cargo_rows),
        ("vehicles", vehicle_rows),
        ("availability", availability_rows),
        ("costs", cost_rows),
    ):
        for index, row in enumerate(rows):
            source = row.get("source")
            if not isinstance(source, Mapping):
                issues.append(_issue("SOURCE_METADATA_MISSING", f"{entity}[{index}].source"))
                continue
            if not str(source.get("source_system") or "").strip():
                issues.append(
                    _issue("SOURCE_SYSTEM_MISSING", f"{entity}[{index}].source.source_system")
                )
            if not str(source.get("source_record_id") or "").strip():
                issues.append(
                    _issue("SOURCE_RECORD_ID_MISSING", f"{entity}[{index}].source.source_record_id")
                )
            observed_at = source.get("observed_at")
            if observed_at is not None and not _aware(observed_at):
                issues.append(_issue("TIMEZONE_REQUIRED", f"{entity}[{index}].source.observed_at"))

    missing_fields = {
        "orders.destination": (order_rows, "destination"),
        "orders.available_at": (order_rows, "available_at"),
        "orders.service_level": (order_rows, "service_level"),
        "cargo_items.weight_kg": (cargo_rows, "weight_kg"),
        "cargo_items.length_cm": (cargo_rows, "length_cm"),
        "cargo_items.width_cm": (cargo_rows, "width_cm"),
        "cargo_items.height_cm": (cargo_rows, "height_cm"),
        "cargo_items.geometry_source": (cargo_rows, "geometry_source"),
        "vehicles.max_weight_kg": (vehicle_rows, "max_weight_kg"),
        "vehicles.inner_length_cm": (vehicle_rows, "inner_length_cm"),
        "vehicles.inner_width_cm": (vehicle_rows, "inner_width_cm"),
        "vehicles.inner_height_cm": (vehicle_rows, "inner_height_cm"),
    }
    missing_rates = {}
    for name, (rows, field) in missing_fields.items():
        missing_count = sum(
            1 for row in rows if row.get(field) is None or str(row.get(field)).strip() == ""
        )
        missing_rates[name] = round(missing_count / len(rows), 6) if rows else None

    costs_by_type = {str(row.get("cost_type") or "").strip().upper(): row for row in cost_rows}
    missing_cost_types = []
    for raw_type in required_cost_types:
        cost_type = str(raw_type).strip().upper()
        row = costs_by_type.get(cost_type)
        amount = (row or {}).get("amount") or {}
        if not row or str(amount.get("status") or "").upper() == ValueStatus.MISSING.value:
            missing_cost_types.append(cost_type)
    issue_counts: dict[str, int] = {}
    for issue in issues:
        issue_counts[issue["code"]] = issue_counts.get(issue["code"], 0) + 1
    report_body = {
        "contract_version": OPERATIONAL_CONTRACT_VERSION,
        "status": "READY_FOR_SHADOW" if not issues else "BLOCKED_DATA_CONTRACT",
        "optimization_status": "BLOCKED_DATA_ACCESS",
        "counts": {
            "orders": len(order_rows),
            "cargo_items": len(cargo_rows),
            "vehicles": len(vehicle_rows),
            "availability": len(availability_rows),
            "costs": len(cost_rows),
        },
        "issue_counts": issue_counts,
        "issues": issues,
        "missing_rates": missing_rates,
        "economics_status": ("KNOWN" if not missing_cost_types else "PROFIT_NOT_DETERMINABLE"),
        "missing_cost_types": sorted(missing_cost_types),
    }
    return {**report_body, "report_sha256": canonical_sha256(report_body)}


def audit_cargo_conservation(
    input_cargo_ids: Sequence[str],
    *,
    loaded_cargo_ids: Sequence[str],
    unplaced_cargo_ids: Sequence[str],
    cancelled_cargo_ids: Sequence[str],
) -> dict[str, Any]:
    groups = {
        "loaded": [str(value) for value in loaded_cargo_ids],
        "unplaced": [str(value) for value in unplaced_cargo_ids],
        "cancelled": [str(value) for value in cancelled_cargo_ids],
    }
    inputs = [str(value) for value in input_cargo_ids]
    issues: list[dict[str, str]] = []
    if len(inputs) != len(set(inputs)):
        issues.append(_issue("DUPLICATE_INPUT_CARGO", "input_cargo_ids"))
    all_outcomes: list[str] = []
    for name, values in groups.items():
        if len(values) != len(set(values)):
            issues.append(_issue("DUPLICATE_OUTCOME_CARGO", name))
        all_outcomes.extend(values)
    duplicates = sorted({cargo_id for cargo_id in all_outcomes if all_outcomes.count(cargo_id) > 1})
    if duplicates:
        issues.append(_issue("CARGO_IN_MULTIPLE_OUTCOMES", "outcomes", detail=",".join(duplicates)))
    missing = sorted(set(inputs) - set(all_outcomes))
    unknown = sorted(set(all_outcomes) - set(inputs))
    if missing:
        issues.append(_issue("CARGO_OUTCOME_MISSING", "outcomes", detail=",".join(missing)))
    if unknown:
        issues.append(_issue("UNKNOWN_OUTCOME_CARGO", "outcomes", detail=",".join(unknown)))
    result = {
        "contract_version": OPERATIONAL_CONTRACT_VERSION,
        "status": "CONSERVED" if not issues else "CONSERVATION_FAILED",
        "input_count": len(inputs),
        "outcome_count": len(all_outcomes),
        "issues": issues,
    }
    return {**result, "report_sha256": canonical_sha256(result)}


__all__ = [
    "CandidatePlanRecord",
    "CargoItemRecord",
    "CostRecord",
    "DecisionOutcomeRecord",
    "ManualAdjustmentRecord",
    "MoneyAmount",
    "OPERATIONAL_CONTRACT_VERSION",
    "OrderRecord",
    "SourceMetadata",
    "ValueStatus",
    "VehicleAvailabilityRecord",
    "VehicleRecord",
    "audit_cargo_conservation",
    "audit_operational_data",
    "canonical_sha256",
]
