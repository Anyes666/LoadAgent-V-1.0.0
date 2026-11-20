"""Strict, JSON-only context for grounded explanations."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from typing import Any

import pandas as pd


REQUIRED_DECISION_FIELDS = {
    "contract_version": str,
    "status": str,
    "errors": list,
    "warnings": list,
    "selected_vehicle_ids": list,
    "selected_vehicles": list,
    "placements": list,
    "unplaced": list,
    "diagnoses": list,
    "metrics": dict,
    "commercial_score_summary": dict,
    "post_check": list,
    "hard_fail_count": int,
    "recommendation_summary": dict,
    "operation_sequence": list,
    "candidate_audit": dict,
    "fallback_applied": bool,
    "elapsed": (int, float),
    "cargo_count": int,
    "placed_count": int,
    "unplaced_count": int,
}
_VALID_STATUS = {"ok", "needs_review", "partial", "blocked"}
_PLACEMENT_FIELDS = {
    "cargo_id",
    "vehicle_id",
    "x",
    "y",
    "z",
    "orientation",
    "load_seq",
    "dim_x",
    "dim_y",
    "dim_z",
}
_OPERATION_FIELDS = {
    "step_no",
    "cargo_id",
    "vehicle_id",
    "x",
    "y",
    "z",
    "orientation",
    "load_seq",
    "unload_seq",
    "dim_x",
    "dim_y",
    "dim_z",
}
_COMMERCIAL_FIELDS = {
    "executable",
    "complete",
    "completion_ratio",
    "placed_count",
    "unplaced_count",
    "risk_count",
    "volume_utilization",
    "weight_utilization",
    "vehicle_count",
    "vehicle_cost",
}
_RECOMMENDATION_FIELDS = {
    "recommendation_code",
    "message",
    "suggested_action",
    "affected_cargo_ids",
}


class ExplanationContextValidationError(ValueError):
    """Raised only when the source Operational Decision is not trustworthy."""

    def __init__(self, errors: list[dict]):
        self.errors = errors
        super().__init__("invalid phase2.5-v1 decision context")


def _error(code: str, field: str, detail: str = "") -> dict:
    result = {"code": code, "field": field}
    if detail:
        result["detail"] = detail
    return result


def _contains_dataframe(value: Any) -> bool:
    if isinstance(value, pd.DataFrame):
        return True
    if isinstance(value, dict):
        return any(_contains_dataframe(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_dataframe(item) for item in value)
    return False


def _json_copy(value: Any) -> Any:
    if _contains_dataframe(value):
        raise ExplanationContextValidationError([_error("dataframe_not_allowed", "decision")])
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ExplanationContextValidationError(
            [_error("decision_not_json_serializable", "decision", type(exc).__name__)]
        ) from exc


def _finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _candidate_audit_summary(audit: dict) -> list[dict]:
    rows = audit.get("vehicle_combination_audit")
    if not isinstance(rows, list):
        rows = audit.get("vehicle_steps")
    if not isinstance(rows, list):
        return []
    summary = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        vehicle_ids = row.get("evaluated_vehicle_ids") or row.get("vehicle_ids") or []
        if isinstance(vehicle_ids, str):
            vehicle_ids = [vehicle_ids]
        if not vehicle_ids and row.get("vehicle_id"):
            vehicle_ids = [row["vehicle_id"]]
        summary.append(
            {
                "vehicle_ids": [str(item) for item in vehicle_ids],
                "placed": int(row.get("placed", row.get("placed_count", 0)) or 0),
                "unplaced": int(row.get("unplaced", row.get("unplaced_count", 0)) or 0),
                "selected": bool(row.get("selected", False)),
                "decision": str(row.get("decision", "") or ""),
                "rejected_reason": str(row.get("rejected_reason", "") or ""),
            }
        )
    return sorted(summary, key=lambda row: tuple(row["vehicle_ids"]))


def _validate_decision(source: dict) -> list[dict]:
    errors: list[dict] = []
    for field, expected in REQUIRED_DECISION_FIELDS.items():
        if field not in source:
            errors.append(_error("missing_required_decision_field", field))
        elif not isinstance(source[field], expected) or (
            expected is int and isinstance(source[field], bool)
        ):
            errors.append(
                _error("invalid_decision_field_type", field, type(source[field]).__name__)
            )
    if errors:
        return errors
    if source["contract_version"] != "phase2.5-v1":
        errors.append(
            _error(
                "unsupported_decision_contract", "contract_version", str(source["contract_version"])
            )
        )
    if source["status"] not in _VALID_STATUS:
        errors.append(_error("invalid_decision_status", "status", source["status"]))
    for field in ("hard_fail_count", "cargo_count", "placed_count", "unplaced_count"):
        if source[field] < 0:
            errors.append(_error("negative_decision_count", field))
    if not _finite(source["elapsed"]):
        errors.append(_error("non_finite_decision_value", "elapsed"))
    if source["placed_count"] != len(source["placements"]):
        errors.append(_error("placed_count_mismatch", "placed_count"))
    if source["unplaced_count"] != len(source["unplaced"]):
        errors.append(_error("unplaced_count_mismatch", "unplaced_count"))
    if not _COMMERCIAL_FIELDS.issubset(source["commercial_score_summary"]):
        errors.append(_error("missing_required_commercial_field", "commercial_score_summary"))
    else:
        for field in ("completion_ratio", "volume_utilization", "weight_utilization"):
            if not _finite(source["commercial_score_summary"][field]):
                errors.append(
                    _error("non_finite_decision_value", f"commercial_score_summary.{field}")
                )
        for field in ("placed_count", "unplaced_count", "risk_count", "vehicle_count"):
            if not isinstance(source["commercial_score_summary"][field], int) or isinstance(
                source["commercial_score_summary"][field], bool
            ):
                errors.append(
                    _error("invalid_decision_field_type", f"commercial_score_summary.{field}")
                )
        cost = source["commercial_score_summary"]["vehicle_cost"]
        if cost is not None and not _finite(cost):
            errors.append(
                _error("non_finite_decision_value", "commercial_score_summary.vehicle_cost")
            )
    for index, row in enumerate(source["selected_vehicles"]):
        if not isinstance(row, dict) or not row.get("vehicle_id"):
            errors.append(_error("missing_entity_id", f"selected_vehicles.{index}"))
    if any(not isinstance(item, str) or not item for item in source["selected_vehicle_ids"]):
        errors.append(_error("invalid_decision_field_type", "selected_vehicle_ids"))
    for index, row in enumerate(source["placements"]):
        path = f"placements.{index}"
        if not isinstance(row, dict):
            errors.append(_error("invalid_nested_item_type", path))
            continue
        for field in _PLACEMENT_FIELDS:
            if field not in row:
                errors.append(_error("missing_required_nested_field", f"{path}.{field}"))
        for field in ("x", "y", "z", "dim_x", "dim_y", "dim_z"):
            if field in row and not _finite(row[field]):
                errors.append(_error("non_finite_decision_value", f"{path}.{field}"))
        if row.get("cargo_id") in (None, "") or row.get("vehicle_id") in (None, ""):
            errors.append(_error("missing_entity_id", path))
    for index, row in enumerate(source["unplaced"]):
        path = f"unplaced.{index}"
        if not isinstance(row, dict) or not row.get("cargo_id"):
            errors.append(_error("missing_entity_id", path))
    for index, row in enumerate(source["diagnoses"]):
        path = f"diagnoses.{index}"
        if (
            not isinstance(row, dict)
            or not row.get("cargo_id")
            or not row.get("primary_reason")
            or not isinstance(row.get("recommendation"), dict)
        ):
            errors.append(_error("invalid_diagnosis_structure", path))
        elif not _RECOMMENDATION_FIELDS.issubset(row["recommendation"]):
            errors.append(_error("missing_required_nested_field", f"{path}.recommendation"))
    for index, row in enumerate(source["operation_sequence"]):
        path = f"operation_sequence.{index}"
        if not isinstance(row, dict):
            errors.append(_error("invalid_nested_item_type", path))
            continue
        for field in _OPERATION_FIELDS:
            if field not in row:
                errors.append(_error("missing_required_nested_field", f"{path}.{field}"))
        for field in ("x", "y", "z", "dim_x", "dim_y", "dim_z"):
            if field in row and not _finite(row[field]):
                errors.append(_error("non_finite_decision_value", f"{path}.{field}"))
        if row.get("cargo_id") in (None, "") or row.get("vehicle_id") in (None, ""):
            errors.append(_error("missing_entity_id", path))
    return errors


@dataclass(frozen=True)
class ExplanationContext:
    """Immutable facts from one fully valid `phase2.5-v1` decision."""

    data: dict

    @classmethod
    def from_decision(cls, decision: dict) -> "ExplanationContext":
        if not isinstance(decision, dict):
            raise ExplanationContextValidationError([_error("invalid_decision_type", "decision")])
        source = _json_copy(decision)
        errors = _validate_decision(source)
        if errors:
            raise ExplanationContextValidationError(errors)
        context = {
            field: source[field] for field in REQUIRED_DECISION_FIELDS if field != "candidate_audit"
        }
        context["solver_fallback_applied"] = context.pop("fallback_applied")
        context["candidate_audit_summary"] = _candidate_audit_summary(source["candidate_audit"])
        context["cargo_ids"] = sorted(
            {
                str(row["cargo_id"])
                for field in ("placements", "unplaced", "diagnoses", "operation_sequence")
                for row in context[field]
            }
        )
        candidate_vehicle_ids = {
            vehicle_id
            for row in context["candidate_audit_summary"]
            for vehicle_id in row["vehicle_ids"]
        }
        diagnosis_vehicle_ids = {
            str((row.get("evidence") or {}).get("closest_vehicle_id"))
            for row in context["diagnoses"]
            if (row.get("evidence") or {}).get("closest_vehicle_id")
        }
        context["vehicle_ids"] = sorted(
            set(str(item) for item in context["selected_vehicle_ids"])
            | {
                str(row.get("vehicle_id"))
                for row in context["selected_vehicles"]
                if row.get("vehicle_id")
            }
            | candidate_vehicle_ids
            | diagnosis_vehicle_ids
        )
        return cls(context)

    def resolve(self, reference: str) -> Any:
        if not reference.startswith("context."):
            raise KeyError(reference)
        value: Any = self.data
        for part in reference.split(".")[1:]:
            if isinstance(value, list):
                value = value[int(part)]
            elif isinstance(value, dict) and part in value:
                value = value[part]
            else:
                raise KeyError(reference)
        return _json_copy(value)

    def to_dict(self) -> dict:
        return _json_copy(self.data)
