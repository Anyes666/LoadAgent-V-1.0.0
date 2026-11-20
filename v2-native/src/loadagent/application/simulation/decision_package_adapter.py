"""Bind a verified simulation task to the existing Decision Package contract."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import math
from typing import Any, Mapping, Sequence

import pandas as pd

from src.loadagent.application.decision_package import (
    CONTRACT_VERSION,
    build_decision_package,
    stable_records_hash,
)
from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.exports.rule_risk_report import (
    HARD_RULE_IDS,
    RULE_CATALOG,
    build_rule_risk_report,
    summarize_rule_risks,
)

from .planning_adapter import CandidateProposal


SIMULATION_DECISION_PACKAGE_BINDING_VERSION = "loadagent-simulation-decision-package-binding-v1"
_SAFE_CANDIDATE_STATUSES = {
    "SAFE_FOR_CONFIRMATION",
    "SAFE_FOR_OPERATOR_CONFIRMATION",
}
_ASSURANCE = {
    "product_label": "RESEARCH_PROTOTYPE",
    "evidence_label": "NON_ENTERPRISE_FIXTURE",
    "release_decision": "NO_GO_PRODUCTION_AUTOMATION",
    "field_operator_signoff": "NOT_RUN",
    "execution_scope": "SIMULATION",
    "external_writeback_count": 0,
    "release_allowed": False,
}
_PLAN_FACT_FIELDS = (
    "vehicle_id",
    "cargo_id",
    "x",
    "y",
    "z",
    "orientation",
    "dim_x",
    "dim_y",
    "dim_z",
    "load_seq",
    "handling_method",
)
_CANDIDATE_PLAN_FACT_FIELDS = tuple(field for field in _PLAN_FACT_FIELDS if field != "load_seq")
_VISUALIZATION_PLAN_FACT_FIELDS = tuple(
    field for field in _PLAN_FACT_FIELDS if field != "handling_method"
)
_PACKAGE_TOP_LEVEL_FIELDS = frozenset(
    {
        "audit",
        "candidate_audit",
        "config_hash",
        "contract_version",
        "elapsed",
        "errors",
        "executable",
        "input_hash",
        "metrics",
        "operational_decision",
        "plan_type",
        "planner_status",
        "post_check",
        "recovery_actions",
        "result_df",
        "risk_summary",
        "rule_risk_report",
        "simulation_assurance",
        "simulation_binding",
        "status",
        "trace_id",
        "unplaced_df",
        "vehicle_plan",
        "visualization",
        "warnings",
    }
)
_CARGO_APPLICABILITY_RULE_IDS = {"R012", "R013", "R014"}


class DecisionPackageBindingError(ValueError):
    """Raised when a simulation task cannot support an auditable report bundle."""


def _candidate(value: Any) -> CandidateProposal:
    try:
        if isinstance(value, CandidateProposal):
            return CandidateProposal.from_dict(value.to_dict())
        if isinstance(value, Mapping):
            return CandidateProposal.from_dict(value)
    except (TypeError, ValueError) as exc:
        raise DecisionPackageBindingError(str(exc)) from exc
    raise DecisionPackageBindingError("decision_package_candidate_invalid")


def _finite_number(value: Any, reason: str, *, positive: bool = False) -> float:
    if isinstance(value, bool):
        raise DecisionPackageBindingError(reason)
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise DecisionPackageBindingError(reason) from exc
    if not math.isfinite(number) or (positive and number <= 0):
        raise DecisionPackageBindingError(reason)
    return number


def _task_fingerprint_body(task: Mapping[str, Any]) -> dict[str, Any]:
    candidate = _candidate(task.get("candidate"))
    return {
        "contract_version": SIMULATION_DECISION_PACKAGE_BINDING_VERSION,
        "task_id": str(task.get("task_id") or ""),
        "proposal_set_id": str(task.get("proposal_set_id") or ""),
        "candidate_id": candidate.candidate_id,
        "candidate_sha256": candidate.candidate_sha256,
        "planner_result_sha256": candidate.planner_result_sha256,
        "decision_id": str(task.get("decision_id") or "") or None,
        "action_sha256": str(task.get("action_sha256") or "") or None,
        "advice_sha256": str(task.get("advice_sha256") or "") or None,
        "manual_placements": deepcopy(list(task.get("manual_placements") or [])),
        "manual_adjustments": deepcopy(list(task.get("manual_adjustments") or [])),
    }


def task_decision_package_fingerprint(task: Mapping[str, Any]) -> str:
    return canonical_sha256(_task_fingerprint_body(task))


def _package_sha256(package: Mapping[str, Any]) -> str:
    body = deepcopy(dict(package))
    binding = dict(body.get("simulation_binding") or {})
    binding.pop("decision_package_sha256", None)
    body["simulation_binding"] = binding
    return canonical_sha256(body)


def _validate_candidate(candidate: CandidateProposal) -> None:
    if candidate.status not in _SAFE_CANDIDATE_STATUSES:
        raise DecisionPackageBindingError("decision_package_candidate_not_verified")
    if not candidate.planner_result_sha256:
        raise DecisionPackageBindingError("decision_package_planner_hash_required")
    if not candidate.placements:
        raise DecisionPackageBindingError("decision_package_placements_required")
    if candidate.loaded_piece_count != len(
        candidate.placements
    ) or candidate.selected_piece_count != len(candidate.placements):
        raise DecisionPackageBindingError("decision_package_piece_count_mismatch")

    checks = list(candidate.post_check)
    rule_ids = [str(row.get("rule_id") or "") for row in checks]
    if (
        len(checks) != len(RULE_CATALOG)
        or len(set(rule_ids)) != len(rule_ids)
        or set(rule_ids) != set(RULE_CATALOG)
    ):
        raise DecisionPackageBindingError("decision_package_post_check_incomplete")
    if any(
        str(row.get("status") or "").lower() == "fail"
        and str(row.get("rule_id") or "") in HARD_RULE_IDS
        for row in checks
    ):
        raise DecisionPackageBindingError("decision_package_hard_rule_failed")
    if any(str(row.get("status") or "").lower() == "manual_review" for row in checks):
        raise DecisionPackageBindingError("decision_package_manual_review_blocked")

    cargo_ids = []
    for row in candidate.placements:
        placement = row.get("placement")
        if not isinstance(placement, Mapping) or placement.get("resolution") != "EXACT":
            raise DecisionPackageBindingError("decision_package_exact_placements_required")
        cargo_id = str(row.get("cargo_id") or "")
        vehicle_id = str(row.get("vehicle_id") or "")
        if not cargo_id or not vehicle_id:
            raise DecisionPackageBindingError("decision_package_placement_id_required")
        cargo_ids.append(cargo_id)
        for field in ("x_cm", "y_cm", "z_cm"):
            _finite_number(placement.get(field), "decision_package_placement_coordinate_invalid")
        for field in ("dim_x_cm", "dim_y_cm", "dim_z_cm"):
            _finite_number(
                row.get(field), "decision_package_placement_dimension_invalid", positive=True
            )
    if len(set(cargo_ids)) != len(cargo_ids):
        raise DecisionPackageBindingError("decision_package_cargo_id_duplicate")


def _order_by_cargo_id(
    candidate: CandidateProposal,
    orders: Mapping[str, Any],
) -> dict[str, Mapping[str, Any]]:
    normalized_orders = {
        str(order_id): dict(order)
        for order_id, order in orders.items()
        if isinstance(order, Mapping)
    }
    if set(candidate.order_ids) - set(normalized_orders):
        raise DecisionPackageBindingError("decision_package_order_not_found")
    owners: dict[str, Mapping[str, Any]] = {}
    counts = Counter()
    order_ids = sorted(candidate.order_ids, key=lambda value: (-len(value), value))
    explicit_owners: dict[str, list[str]] = {}
    inferred_order_ids = []
    for order_id in order_ids:
        explicit_ids = {str(value) for value in normalized_orders[order_id].get("cargo_ids") or ()}
        if explicit_ids:
            for cargo_id in explicit_ids:
                explicit_owners.setdefault(cargo_id, []).append(order_id)
        else:
            inferred_order_ids.append(order_id)
    for row in candidate.placements:
        cargo_id = str(row.get("cargo_id") or "")
        matches = explicit_owners.get(cargo_id, [])
        if not matches:
            matches = [
                order_id for order_id in inferred_order_ids if cargo_id.startswith(f"{order_id}-")
            ]
        if len(matches) != 1:
            raise DecisionPackageBindingError("decision_package_cargo_owner_invalid")
        order_id = matches[0]
        owners[cargo_id] = normalized_orders[order_id]
        counts[order_id] += 1
    if dict(sorted(counts.items())) != candidate.loaded_quantities_dict:
        raise DecisionPackageBindingError("decision_package_loaded_quantities_mismatch")
    return owners


def _dimension_cm(order: Mapping[str, Any], axis: str) -> float:
    direct = order.get(f"{axis}_cm")
    if direct is not None:
        return _finite_number(direct, "decision_package_order_dimension_invalid", positive=True)
    return 100.0 * _finite_number(
        order.get(f"unit_{axis}_m"),
        "decision_package_order_dimension_invalid",
        positive=True,
    )


def _cargo_frame(
    candidate: CandidateProposal,
    orders: Mapping[str, Any],
) -> pd.DataFrame:
    owners = _order_by_cargo_id(candidate, orders)
    rows = []
    for placement in candidate.placements:
        cargo_id = str(placement["cargo_id"])
        order = owners[cargo_id]
        order_id = next(
            value for value in candidate.order_ids if str(order.get("order_id") or value) == value
        )
        rows.append(
            {
                "cargo_id": cargo_id,
                "order_id": order_id,
                "cargo_name": str(order.get("cargo_name") or "cargo"),
                "destination": str(order.get("destination") or ""),
                "length_cm": _dimension_cm(order, "length"),
                "width_cm": _dimension_cm(order, "width"),
                "height_cm": _dimension_cm(order, "height"),
                "weight_kg": _finite_number(
                    order.get("unit_weight_kg"),
                    "decision_package_order_weight_invalid",
                    positive=True,
                ),
                "category": str(order.get("category") or "normal"),
                "shape": str(order.get("shape") or "box"),
                "fragile": bool(order.get("fragile", False)),
                "can_stack": bool(order.get("can_stack", not order.get("fragile", False))),
                "invertible": bool(order.get("invertible", True)),
                "unload_seq": int(order.get("unload_seq") or 1),
                "priority": order.get("priority", 0),
                "freight_currency": order.get("freight_currency"),
            }
        )
    return pd.DataFrame(rows)


def _result_frame(candidate: CandidateProposal) -> pd.DataFrame:
    return pd.DataFrame(_candidate_plan_rows(candidate))


def _candidate_plan_rows(candidate: CandidateProposal) -> list[dict[str, Any]]:
    rows = []
    for row in candidate.placements:
        placement = row["placement"]
        rows.append(
            {
                "vehicle_id": str(row["vehicle_id"]),
                "cargo_id": str(row["cargo_id"]),
                "x": float(placement["x_cm"]),
                "y": float(placement["y_cm"]),
                "z": float(placement["z_cm"]),
                "orientation": placement.get("orientation", 0),
                "dim_x": float(row["dim_x_cm"]),
                "dim_y": float(row["dim_y_cm"]),
                "dim_z": float(row["dim_z_cm"]),
                "load_seq": int(row.get("load_seq") or 0),
                "handling_method": str(row.get("handling_method") or "FORKLIFT"),
            }
        )
    return rows


def _normalized_package_plan_rows(
    value: Any,
    *,
    fields: Sequence[str] = _PLAN_FACT_FIELDS,
) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise DecisionPackageBindingError("decision_package_plan_facts_invalid")
    rows = []
    for raw in value:
        if not isinstance(raw, Mapping):
            raise DecisionPackageBindingError("decision_package_plan_facts_invalid")
        row = {field: raw.get(field) for field in fields}
        for field in ("x", "y", "z"):
            if field not in row:
                continue
            row[field] = _finite_number(row[field], "decision_package_plan_facts_invalid")
        for field in ("dim_x", "dim_y", "dim_z"):
            if field not in row:
                continue
            row[field] = _finite_number(
                row[field], "decision_package_plan_facts_invalid", positive=True
            )
        for field in ("vehicle_id", "cargo_id", "handling_method"):
            if field in row:
                row[field] = str(row[field] or "")
        if not row.get("vehicle_id") or not row.get("cargo_id"):
            raise DecisionPackageBindingError("decision_package_plan_facts_invalid")
        if "handling_method" in row and not row["handling_method"]:
            raise DecisionPackageBindingError("decision_package_plan_facts_invalid")
        rows.append(row)
    return sorted(
        rows,
        key=lambda row: (row["vehicle_id"], row["cargo_id"]),
    )


def _visualization_plan_rows(package: Mapping[str, Any]) -> list[dict[str, Any]]:
    visualization = package.get("visualization")
    if not isinstance(visualization, Mapping):
        raise DecisionPackageBindingError("decision_package_visualization_invalid")
    boxes = []
    for vehicle in visualization.get("vehicles") or ():
        if not isinstance(vehicle, Mapping):
            raise DecisionPackageBindingError("decision_package_visualization_invalid")
        vehicle_boxes = vehicle.get("boxes")
        if not isinstance(vehicle_boxes, list):
            raise DecisionPackageBindingError("decision_package_visualization_invalid")
        boxes.extend(vehicle_boxes)
    return _normalized_package_plan_rows(
        boxes,
        fields=_VISUALIZATION_PLAN_FACT_FIELDS,
    )


def _package_matches_candidate_facts(
    package: Mapping[str, Any],
    candidate: CandidateProposal,
) -> bool:
    expected_rows = _normalized_package_plan_rows(
        _candidate_plan_rows(candidate),
        fields=_CANDIDATE_PLAN_FACT_FIELDS,
    )
    result_rows = _normalized_package_plan_rows(package.get("result_df"))
    if (
        _normalized_package_plan_rows(
            package.get("result_df"),
            fields=_CANDIDATE_PLAN_FACT_FIELDS,
        )
        != expected_rows
    ):
        return False
    if _visualization_plan_rows(package) != [
        {field: row[field] for field in _VISUALIZATION_PLAN_FACT_FIELDS} for row in result_rows
    ]:
        return False
    return deepcopy(package.get("post_check")) == deepcopy(list(candidate.post_check))


def _rule_report_matches_candidate(
    package: Mapping[str, Any],
    candidate: CandidateProposal,
) -> bool:
    actual = package.get("rule_risk_report")
    if not isinstance(actual, list) or not all(isinstance(row, Mapping) for row in actual):
        return False
    expected = build_rule_risk_report(
        list(candidate.post_check),
        evaluation_scope="final_executable_placements",
    )
    if len(actual) != len(expected):
        return False
    for expected_row, actual_row in zip(expected, actual):
        if (
            expected_row["rule_id"] in _CARGO_APPLICABILITY_RULE_IDS
            and expected_row["status"] in {"pass", "not_evaluated"}
            and actual_row.get("status") == "not_applicable"
        ):
            expected_row["status"] = "not_applicable"
            expected_row["auto_recovery_result"] = "not_applicable"
    if deepcopy(actual) != expected:
        return False
    expected_summary = summarize_rule_risks(expected)
    if deepcopy(package.get("risk_summary")) != {
        **expected_summary,
        "executable": True,
    }:
        return False
    audit = package.get("audit")
    return (
        isinstance(audit, Mapping) and deepcopy(audit.get("final_rule_summary")) == expected_summary
    )


def _trace_matches_candidate(
    package: Mapping[str, Any],
    candidate: CandidateProposal,
    fingerprint_body: Mapping[str, Any],
    *,
    lane: Mapping[str, Any] | None = None,
    orders: Mapping[str, Any] | None = None,
) -> bool:
    expected_config = {"simulation_task_binding": dict(fingerprint_body)}
    expected_config_hash = canonical_sha256(expected_config).lower()
    if str(package.get("config_hash") or "") != expected_config_hash:
        return False
    audit = package.get("audit")
    if not isinstance(audit, Mapping) or deepcopy(audit.get("sanitized_config")) != expected_config:
        return False
    input_hash = str(package.get("input_hash") or "")
    if len(input_hash) != 64 or any(char not in "0123456789abcdef" for char in input_hash):
        return False
    if lane is not None and orders is not None:
        cargo_frame = _cargo_frame(candidate, orders)
        vehicle_frame = _vehicle_frame(candidate, lane)
        source_input_hash = stable_records_hash(
            [
                {
                    "cargo": cargo_frame.astype(object)
                    .where(pd.notna(cargo_frame), None)
                    .to_dict("records"),
                    "vehicles": vehicle_frame.astype(object)
                    .where(pd.notna(vehicle_frame), None)
                    .to_dict("records"),
                }
            ]
        )
        if input_hash != source_input_hash:
            return False
    if (
        package.get("status") != "complete_safe_plan"
        or package.get("plan_type") != "complete_safe_plan"
        or package.get("unplaced_df") != []
    ):
        return False
    result_identity = {
        "status": "complete_safe_plan",
        "plan_type": "complete_safe_plan",
        "placements": deepcopy(package.get("result_df")),
        "unplaced": [],
        "post_check": deepcopy(list(candidate.post_check)),
    }
    expected_trace = (
        "LA-"
        + canonical_sha256(
            {
                "contract_version": CONTRACT_VERSION,
                "input_hash": input_hash,
                "config_hash": expected_config_hash,
                "result": result_identity,
            }
        ).lower()[:24]
    )
    visualization = package.get("visualization")
    return (
        str(package.get("trace_id") or "") == expected_trace
        and isinstance(visualization, Mapping)
        and str(visualization.get("trace_id") or "") == expected_trace
    )


def _vehicle_type_for_instance(
    row: Mapping[str, Any],
    candidate: CandidateProposal,
) -> str:
    instance_ids = tuple(candidate.vehicle_instance_ids)
    type_ids = tuple(candidate.vehicle_type_ids)
    if len(instance_ids) != len(type_ids) or len(set(instance_ids)) != len(instance_ids):
        raise DecisionPackageBindingError("decision_package_vehicle_identity_invalid")
    type_by_instance = dict(zip(instance_ids, type_ids))
    vehicle_id = str(row.get("vehicle_id") or "")
    expected = type_by_instance.get(vehicle_id)
    if expected is None:
        raise DecisionPackageBindingError("decision_package_vehicle_instance_invalid")
    explicit = str(row.get("vehicle_type_id") or "")
    if explicit:
        if explicit != expected:
            raise DecisionPackageBindingError("decision_package_vehicle_type_invalid")
        return explicit
    return expected


def _vehicle_frame(candidate: CandidateProposal, lane: Mapping[str, Any]) -> pd.DataFrame:
    types = {
        str(row.get("vehicle_type_id") or ""): dict(row)
        for row in lane.get("vehicle_types") or ()
        if isinstance(row, Mapping) and str(row.get("vehicle_type_id") or "")
    }
    instances: dict[str, str] = {}
    for placement in candidate.placements:
        vehicle_id = str(placement.get("vehicle_id") or "")
        type_id = _vehicle_type_for_instance(placement, candidate)
        existing = instances.get(vehicle_id)
        if existing is not None and existing != type_id:
            raise DecisionPackageBindingError("decision_package_vehicle_instance_conflict")
        instances[vehicle_id] = type_id
    if Counter(instances.values()) != Counter(candidate.vehicle_type_ids):
        raise DecisionPackageBindingError("decision_package_vehicle_count_mismatch")
    rows = []
    for vehicle_id, type_id in sorted(instances.items()):
        source = types.get(type_id)
        if source is None:
            raise DecisionPackageBindingError("decision_package_vehicle_type_not_found")
        rows.append(
            {
                **source,
                "vehicle_id": vehicle_id,
                "vehicle_type": str(source.get("vehicle_type") or type_id),
                "inner_length_cm": _finite_number(
                    source.get("inner_length_cm"),
                    "decision_package_vehicle_dimension_invalid",
                    positive=True,
                ),
                "inner_width_cm": _finite_number(
                    source.get("inner_width_cm"),
                    "decision_package_vehicle_dimension_invalid",
                    positive=True,
                ),
                "inner_height_cm": _finite_number(
                    source.get("inner_height_cm"),
                    "decision_package_vehicle_dimension_invalid",
                    positive=True,
                ),
                "max_weight_kg": _finite_number(
                    source.get("max_weight_kg"),
                    "decision_package_vehicle_weight_invalid",
                    positive=True,
                ),
            }
        )
    return pd.DataFrame(rows)


def _verify_built_package(package: Mapping[str, Any]) -> None:
    if package.get("contract_version") != CONTRACT_VERSION:
        raise DecisionPackageBindingError("decision_package_contract_invalid")
    if package.get("executable") is not True:
        raise DecisionPackageBindingError("decision_package_not_executable")
    report = package.get("rule_risk_report")
    if (
        not isinstance(report, list)
        or len(report) != len(RULE_CATALOG)
        or {str(row.get("rule_id") or "") for row in report if isinstance(row, Mapping)}
        != set(RULE_CATALOG)
    ):
        raise DecisionPackageBindingError("decision_package_rule_report_invalid")
    if any(str(row.get("status") or "") == "manual_review" for row in report):
        raise DecisionPackageBindingError("decision_package_manual_review_blocked")
    if not (package.get("visualization") or {}).get("valid"):
        raise DecisionPackageBindingError("decision_package_visualization_invalid")
    if not (package.get("audit") or {}).get("cargo_conservation", {}).get("valid"):
        raise DecisionPackageBindingError("decision_package_cargo_conservation_invalid")
    if not str(package.get("trace_id") or "").startswith("LA-"):
        raise DecisionPackageBindingError("decision_package_trace_invalid")


def build_task_decision_package(
    task: Mapping[str, Any],
    *,
    lane: Mapping[str, Any],
    orders: Mapping[str, Any],
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    """Build and bind one complete package without reimplementing package logic."""
    if not isinstance(task, Mapping) or not str(task.get("task_id") or ""):
        raise DecisionPackageBindingError("decision_package_task_invalid")
    candidate = _candidate(task.get("candidate"))
    _validate_candidate(candidate)
    cargo_df = _cargo_frame(candidate, orders)
    result_df = _result_frame(candidate)
    vehicle_df = _vehicle_frame(candidate, lane)
    fingerprint_body = _task_fingerprint_body(task)
    planning_result = {
        "status": "ok",
        "result_df": result_df,
        "unplaced_df": pd.DataFrame(columns=["cargo_id"]),
        "post_check": deepcopy(list(candidate.post_check)),
        "completed_post_check": True,
        "selected_vehicle_ids": sorted(result_df["vehicle_id"].unique()),
        "metrics": {
            "volume_utilization": candidate.volume_utilization,
            "weight_utilization": candidate.weight_utilization,
            "selected_piece_count": candidate.selected_piece_count,
            "loaded_piece_count": candidate.loaded_piece_count,
        },
        "candidate_audit": {
            "selected_candidate_id": candidate.candidate_id,
            "evaluated_candidate_count": 1,
        },
        "elapsed": 0.0,
    }
    try:
        package = build_decision_package(
            planning_result,
            cargo_df,
            vehicle_df,
            config={"simulation_task_binding": fingerprint_body},
        )
    except DecisionPackageBindingError:
        raise
    except Exception as exc:
        raise DecisionPackageBindingError(
            f"decision_package_build_failed:{type(exc).__name__}:{exc}"
        ) from exc
    if generated_at is not None:
        if generated_at.tzinfo is None or generated_at.utcoffset() is None:
            raise DecisionPackageBindingError("decision_package_generated_at_timezone_required")
        package["audit"]["generated_at"] = generated_at.astimezone(timezone.utc).isoformat()
    _verify_built_package(package)
    result = deepcopy(dict(package))
    if candidate.planner_evidence is not None:
        source = candidate.planner_evidence
        # Status of the reviewed loaded subset stays complete_safe_plan. Source
        # solver provenance may be partial and must never be rewritten to ok.
        result["planner_status"] = source["status"]
        result["elapsed"] = source["elapsed"]
        result["metrics"] = deepcopy(source["metrics"])
        from src.loadagent.application.decision_package import _candidate_audit

        result["candidate_audit"] = _candidate_audit(source["candidate_audit"])
    result["simulation_assurance"] = deepcopy(_ASSURANCE)
    result["simulation_binding"] = {
        **fingerprint_body,
        "task_fingerprint": canonical_sha256(fingerprint_body),
        "package_trace_id": str(result["trace_id"]),
    }
    result["simulation_binding"]["decision_package_sha256"] = _package_sha256(result)
    return result


def decision_package_matches_task(
    task: Mapping[str, Any],
    package: Mapping[str, Any] | None,
    *,
    lane: Mapping[str, Any] | None = None,
    orders: Mapping[str, Any] | None = None,
) -> bool:
    try:
        if not isinstance(package, Mapping):
            return False
        if set(package) != _PACKAGE_TOP_LEVEL_FIELDS:
            return False
        candidate = _candidate(task.get("candidate"))
        if candidate.planner_evidence is not None:
            source = candidate.planner_evidence
            from src.loadagent.application.decision_package import _candidate_audit

            if (
                package.get("planner_status") != source["status"]
                or package.get("elapsed") != source["elapsed"]
                or package.get("metrics") != source["metrics"]
                or package.get("candidate_audit") != _candidate_audit(source["candidate_audit"])
            ):
                return False
        binding = package.get("simulation_binding")
        if not isinstance(binding, Mapping):
            return False
        package_sha256 = str(binding.get("decision_package_sha256") or "")
        if package_sha256 != _package_sha256(package):
            return False
        fingerprint_body = _task_fingerprint_body(task)
        expected_task_fingerprint = canonical_sha256(fingerprint_body)
        if str(binding.get("task_fingerprint") or "") != expected_task_fingerprint:
            return False
        expected_binding = {
            **fingerprint_body,
            "task_fingerprint": expected_task_fingerprint,
            "package_trace_id": str(package.get("trace_id") or ""),
            "decision_package_sha256": package_sha256,
        }
        if dict(binding) != expected_binding:
            return False
        if dict(package.get("simulation_assurance") or {}) != _ASSURANCE:
            return False
        stored_hash = task.get("decision_package_sha256")
        if stored_hash is not None and str(stored_hash) != package_sha256:
            return False
        if task.get("decision_package_status") not in {None, "BOUND"}:
            return False
        _verify_built_package(package)
        candidate = _candidate(task.get("candidate"))
        if not _package_matches_candidate_facts(package, candidate):
            return False
        if not _rule_report_matches_candidate(package, candidate):
            return False
        if not _trace_matches_candidate(
            package,
            candidate,
            fingerprint_body,
            lane=lane,
            orders=orders,
        ):
            return False
        return True
    except (DecisionPackageBindingError, TypeError, ValueError):
        return False


__all__ = [
    "DecisionPackageBindingError",
    "SIMULATION_DECISION_PACKAGE_BINDING_VERSION",
    "build_task_decision_package",
    "decision_package_matches_task",
    "task_decision_package_fingerprint",
]
