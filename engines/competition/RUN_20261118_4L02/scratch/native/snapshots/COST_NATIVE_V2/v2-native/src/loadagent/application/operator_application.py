"""Offline application adapter for the Phase 4 operator console."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from html import escape
import io
import json
from pathlib import Path
import tempfile
from typing import Any

import pandas as pd

from src.loadagent.application.daily_vehicle_pool import audit_daily_vehicle_pool
from src.loadagent.application.daily_vehicle_selection import (
    apply_vehicle_addition_candidate,
    build_daily_vehicle_instances_from_selection,
    build_vehicle_addition_candidates,
)
from src.loadagent.infrastructure.artifact_paths import resolve_artifact
from src.loadagent.application.decision_package import (
    build_decision_package,
    build_input_repair_package,
    build_system_failure_package,
    json_safe,
)
from src.loadagent.integrations.llm.explanation_renderer import attach_explanation
from src.loadagent.domain.packing.fixed_social_vehicle_master import (
    load_fixed_social_vehicle_master,
)
from src.loadagent.domain.packing.input_validation import validate_planner_inputs
from src.loadagent.application.operator_import import normalize_operator_inputs
from src.loadagent.application.operational_decision import (
    build_operational_decision,
    decision_to_html,
    decision_to_json_bytes,
    operation_sequence_to_csv_bytes,
)
from src.loadagent.presentation.operator_view import (
    build_operator_view,
    build_placed_display_rows,
    build_unplaced_display_rows,
    build_visualization_model,
    risk_status_label,
    vehicle_type_label,
)
from src.loadagent.exports.loading_visualization import (
    visualization_html_bytes,
    visualization_json_bytes,
)
from src.loadagent.exports._xlsx_util import xlsx_cell
from src.loadagent.application.planner import run_planning
from src.loadagent.application.simple_cost_optimizer import optimize_available_vehicle_plan
from src.loadagent.application.fleet_capacity_preselection import (
    build_capacity_feasible_fleet_candidates,
)


API_VERSION = "phase4-local-api-v1"
SIMPLE_DAILY_API_VERSION = "simple-daily-vehicle-v1"
REVIEW_STATUSES = {"unreviewed", "approved", "needs_review", "rejected"}
ROOT = Path(__file__).resolve().parents[3]
DEMO_VEHICLE_DISCLAIMER = (
    "本车辆池为演示/受控测试数据。车型参数用于系统功能验证，"
    "不代表真实社会车辆当天状态或正式派车依据。"
)
SIMPLE_PLAN_ERROR_MESSAGES = {
    "no_safe_plan_within_time_budget": "时间预算内未找到通过安全校验的方案。",
    "all_candidates_rejected_by_safety_rules": "所有已检查方案都未通过安全检查。",
    "no_capacity_feasible_fleet": "当前车辆没有形成满足基础容量条件的组合。",
    "planner_execution_failed": "系统计算未完成，未得到可校验的结果。",
    "input_validation_failed": "输入校验未通过，请先修正货物或车辆数据。",
    "invalid_candidate_cargo_trajectory": "Planner 返回的货物轨迹不守恒，结果已禁止执行。",
}


def _not_evaluated_explanation(status: str, audience: str) -> dict:
    return {
        "explanation_version": "phase3-v2",
        "status": "not_evaluated",
        "audience": audience,
        "summary": "当前没有经过验证的可执行坐标，解释层未生成业务结论。",
        "claims": [],
        "bindings": {},
        "evidence": {"decision_status": status},
        "rendered_text": "当前没有经过验证的可执行坐标，请按结构化错误和补救动作处理。",
        "errors": [],
        "validation_errors": [],
        "solver_fallback_applied": None,
        "explanation_fallback_applied": False,
        "expression_source": "local_template",
    }


def attach_package_explanation(
    package: dict,
    *,
    audience: str = "dispatcher",
    provider: Any = None,
) -> dict:
    """只解释嵌套的确定性 Operational Decision，不改写决策包事实。"""
    updated = deepcopy(package)
    operational = deepcopy(updated["operational_decision"])
    if updated.get("status") in {"input_repair_required", "system_failure"}:
        operational["explanation"] = _not_evaluated_explanation(updated["status"], audience)
    else:
        operational = attach_explanation(operational, audience=audience, provider=provider)
    updated["operational_decision"] = operational
    return updated


def _validation_frames(validation: dict | None) -> tuple[pd.DataFrame, pd.DataFrame]:
    cargo_rows: list[dict] = []
    vehicle_rows: list[dict] = []
    for item in (validation or {}).get("files") or []:
        rows = item.get("normalized_preview") or item.get("preview") or []
        if item.get("kind") == "cargo":
            cargo_rows = rows
        elif item.get("kind") in {"vehicles", "daily_vehicle_pool"}:
            vehicle_rows = rows
    return pd.DataFrame(cargo_rows), pd.DataFrame(vehicle_rows)


def _package_response(
    package: dict,
    *,
    api_version: str,
    validation: dict | None,
    audience: str,
    provider: Any,
    extra: dict | None = None,
) -> dict:
    explained = attach_package_explanation(package, audience=audience, provider=provider)
    result = {
        "api_version": api_version,
        "status": explained["status"],
        "validation": validation,
        "decision": explained,
        "view": build_operator_view(explained),
        "errors": list(explained.get("errors") or []),
    }
    result.update(extra or {})
    return result


def _read_csv(raw: bytes, filename: str) -> tuple[pd.DataFrame, str]:
    if not filename.lower().endswith(".csv"):
        raise ValueError("csv_required")
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return pd.read_csv(io.BytesIO(raw), encoding=encoding), encoding
        except UnicodeDecodeError:
            continue
    raise ValueError("csv_encoding_unsupported")


def _field_errors(codes: list[str]) -> list[dict]:
    errors = []
    field_by_code = {
        "cargo_id_missing": ["cargo_id"],
        "cargo_id_duplicate": ["cargo_id"],
        "vehicle_id_missing": ["vehicle_id"],
        "vehicle_id_duplicate": ["vehicle_id"],
    }
    for code in codes:
        prefix, _, detail = code.partition(":")
        fields = [item for item in detail.split(",") if item] or field_by_code.get(prefix, [])
        errors.append({"code": prefix, "fields": fields, "message": code})
    return errors


def _source_identifier_errors(normalization: dict) -> list[str]:
    """源文件货物编号不可由确认动作替代；缺失或空白必须修复输入。"""
    assumptions = normalization.get("assumptions") or []
    return (
        ["cargo_id_missing"]
        if any(isinstance(item, dict) and item.get("field") == "cargo_id" for item in assumptions)
        else []
    )


def _preview(frame: pd.DataFrame, limit: int = 5000) -> list[dict]:
    visible = frame.head(limit)
    return visible.astype(object).where(pd.notna(visible), None).to_dict("records")


def _load_and_normalize(
    cargo_bytes: bytes,
    vehicle_bytes: bytes,
    cargo_name: str,
    vehicle_name: str,
) -> tuple[pd.DataFrame, pd.DataFrame, dict, str, str, pd.DataFrame, pd.DataFrame]:
    original_cargo, cargo_encoding = _read_csv(cargo_bytes, cargo_name)
    original_vehicles, vehicle_encoding = _read_csv(vehicle_bytes, vehicle_name)
    cargo, vehicles, normalization = normalize_operator_inputs(original_cargo, original_vehicles)
    return (
        cargo,
        vehicles,
        normalization,
        cargo_encoding,
        vehicle_encoding,
        original_cargo,
        original_vehicles,
    )


def validate_input_files(
    cargo_bytes: bytes, vehicle_bytes: bytes, cargo_name: str, vehicle_name: str
) -> dict:
    """Validate and preview CSVs without invoking Planner or Solver."""
    try:
        (
            cargo,
            vehicles,
            normalization,
            cargo_encoding,
            vehicle_encoding,
            original_cargo,
            original_vehicles,
        ) = _load_and_normalize(cargo_bytes, vehicle_bytes, cargo_name, vehicle_name)
    except (ValueError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        return {
            "api_version": API_VERSION,
            "status": "blocked",
            "valid": False,
            "errors": [{"code": str(exc), "fields": [], "message": str(exc)}],
            "files": [],
        }
    codes = list(
        dict.fromkeys(
            _source_identifier_errors(normalization) + validate_planner_inputs(cargo, vehicles)
        )
    )
    return {
        "api_version": API_VERSION,
        "status": "ok" if not codes else "blocked",
        "valid": not codes,
        "errors": _field_errors(codes),
        "normalization": normalization,
        "files": [
            {
                "kind": "cargo",
                "filename": Path(cargo_name).name,
                "rows": len(original_cargo),
                "normalized_rows": len(cargo),
                "encoding": cargo_encoding,
                "columns": list(original_cargo.columns),
                "normalized_columns": list(cargo.columns),
                "preview": _preview(original_cargo),
                "normalized_preview": _preview(cargo),
                "preview_truncated": len(original_cargo) > 5000,
            },
            {
                "kind": "vehicles",
                "filename": Path(vehicle_name).name,
                "rows": len(original_vehicles),
                "normalized_rows": len(vehicles),
                "encoding": vehicle_encoding,
                "columns": list(original_vehicles.columns),
                "normalized_columns": list(vehicles.columns),
                "preview": _preview(original_vehicles),
                "normalized_preview": _preview(vehicles),
                "preview_truncated": len(original_vehicles) > 5000,
            },
        ],
    }


def input_template_artifacts() -> dict[str, dict]:
    """Return the repository's canonical UTF-8-SIG CSV templates."""
    paths = {
        "cargo": resolve_artifact("data/templates/cargo_template.csv"),
        "vehicles": resolve_artifact("data/sample/vehicle_template.csv"),
    }
    artifacts = {
        key: {
            "filename": path.name,
            "mime": "text/csv",
            "data": path.read_text(encoding="utf-8-sig").encode("utf-8-sig"),
        }
        for key, path in paths.items()
    }
    cargo_template = pd.read_csv(io.BytesIO(artifacts["cargo"]["data"]))
    required_safety_columns = {
        "category",
        "shape",
        "hazardous_status",
        "packaging_status",
        "load_bearing_status",
        "support_status",
    }
    missing_safety_columns = required_safety_columns - set(cargo_template.columns)
    if missing_safety_columns:
        raise ValueError(
            "cargo_template_missing_safety_columns:" + ",".join(sorted(missing_safety_columns))
        )
    artifacts["cargo"]["data"] = cargo_template.to_csv(index=False).encode("utf-8-sig")
    return artifacts


def daily_vehicle_pool_template_artifact() -> dict:
    """Return the controlled demo daily-pool template without changing frozen assets."""
    path = ROOT / "data" / "demo" / "daily_vehicle_pool_demo.csv"
    return {
        "filename": path.name,
        "mime": "text/csv",
        "data": path.read_text(encoding="utf-8-sig").encode("utf-8-sig"),
    }


def fixed_social_vehicle_master_artifact() -> dict:
    """Load and expose the fixed read-only social vehicle capability library."""
    path = resolve_artifact("data/reference/linyi_all_vehicles.csv")
    result = load_fixed_social_vehicle_master(path)
    return {
        **result,
        "filename": "linyi-all-vehices.csv",
        "mime": "text/csv",
        "absolute_path": str(path.resolve()),
        "data": path.read_bytes() if path.is_file() else b"",
    }


def _demo_vehicle_type_capabilities() -> pd.DataFrame:
    """Load the system fixed capability library used by the console prototype."""
    result = fixed_social_vehicle_master_artifact()
    if result["status"] != "ok":
        raise ValueError(result["errors"][0])
    return result["vehicle_type_df"]


def _daily_vehicle_context(
    cargo_bytes: bytes,
    pool_bytes: bytes,
    cargo_name: str,
    pool_name: str,
    vehicle_type_df: pd.DataFrame | None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict, dict]:
    original_cargo, cargo_encoding = _read_csv(cargo_bytes, cargo_name)
    original_pool, pool_encoding = _read_csv(pool_bytes, pool_name)
    types = (
        vehicle_type_df.copy()
        if isinstance(vehicle_type_df, pd.DataFrame)
        else _demo_vehicle_type_capabilities()
    )
    pool_audit = audit_daily_vehicle_pool(original_pool, types)
    available = pool_audit["valid_vehicle_df"]
    if available.empty:
        return (
            original_cargo,
            available,
            original_pool,
            pool_audit,
            {
                "cargo_encoding": cargo_encoding,
                "pool_encoding": pool_encoding,
                "normalization": {},
                "validation_codes": [],
            },
        )
    cargo, normalized_vehicles, normalization = normalize_operator_inputs(original_cargo, available)
    codes = list(
        dict.fromkeys(
            _source_identifier_errors(normalization)
            + validate_planner_inputs(cargo, normalized_vehicles)
        )
    )
    return (
        cargo,
        normalized_vehicles,
        original_pool,
        pool_audit,
        {
            "cargo_encoding": cargo_encoding,
            "pool_encoding": pool_encoding,
            "normalization": normalization,
            "validation_codes": codes,
        },
    )


def _daily_pool_public_audit(pool_audit: dict) -> dict:
    valid = pool_audit["valid_vehicle_df"]
    distribution = (
        valid["vehicle_type"].astype(str).value_counts().sort_index().to_dict()
        if not valid.empty
        else {}
    )
    return {
        "status": pool_audit["status"],
        "errors": list(pool_audit.get("errors") or []),
        "warnings": list(pool_audit.get("warnings") or []),
        "metrics": dict(pool_audit["metrics"]),
        "candidate_type_distribution": distribution,
        "available_vehicles": _preview(valid),
        "rejected_vehicles": _preview(pool_audit["rejected_vehicle_df"]),
        "disclaimer": DEMO_VEHICLE_DISCLAIMER,
    }


def validate_daily_vehicle_pool_files(
    cargo_bytes: bytes,
    pool_bytes: bytes,
    cargo_name: str,
    pool_name: str,
    *,
    vehicle_type_df: pd.DataFrame | None = None,
) -> dict:
    """Validate cargo plus the controlled daily-pool CSV without invoking Planner."""
    try:
        cargo, vehicles, original_pool, pool_audit, context = _daily_vehicle_context(
            cargo_bytes, pool_bytes, cargo_name, pool_name, vehicle_type_df
        )
    except (ValueError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        return {
            "api_version": SIMPLE_DAILY_API_VERSION,
            "status": "blocked",
            "valid": False,
            "errors": [{"code": str(exc), "fields": [], "message": str(exc)}],
            "vehicle_pool": None,
            "files": [],
        }
    errors = _field_errors(context["validation_codes"])
    errors.extend(_field_errors(pool_audit.get("errors") or []))
    valid = not errors and not vehicles.empty
    return {
        "api_version": SIMPLE_DAILY_API_VERSION,
        "status": "ok" if valid else "blocked",
        "valid": valid,
        "errors": errors,
        "normalization": context["normalization"],
        "vehicle_pool": _daily_pool_public_audit(pool_audit),
        "files": [
            {
                "kind": "cargo",
                "filename": Path(cargo_name).name,
                "rows": len(cargo),
                "encoding": context["cargo_encoding"],
                "preview": _preview(cargo),
            },
            {
                "kind": "daily_vehicle_pool",
                "filename": Path(pool_name).name,
                "rows": len(original_pool),
                "encoding": context["pool_encoding"],
                "preview": _preview(original_pool),
            },
        ],
    }


def _simple_plan_public(result: dict, time_budget_seconds: float | None) -> dict:
    keys = (
        "status",
        "error_code",
        "selected_vehicle_ids",
        "selected_vehicle_count",
        "vehicle_cost_breakdown",
        "total_vehicle_cost",
        "aggregate_volume_utilization",
        "aggregate_weight_utilization",
        "per_vehicle_utilization",
        "hard_fail_count",
        "time_budget_exhausted",
        "result_is_incumbent",
        "unchecked_incumbents_returned",
        "elapsed",
        "candidate_audit",
        "capacity_preselection",
        "geometry_completed",
        "completed_post_check",
        "safe_incumbent_found",
        "completed_candidate_count",
        "completed_unsafe_candidate_count",
        "rejected_candidate_count",
        "blocking_rules",
        "rule_failures",
    )
    public = {key: result.get(key) for key in keys}
    public["time_budget_seconds"] = time_budget_seconds
    public["disclaimer"] = DEMO_VEHICLE_DISCLAIMER
    metrics = result.get("metrics") if isinstance(result.get("metrics"), dict) else {}
    public["optimization_evidence"] = {
        "objective_order": [
            "hard_rule_feasibility",
            "complete_fulfillment",
            "placed_count",
            "demonstration_fixed_cost",
            "vehicle_count",
            "weight_utilization",
            "volume_utilization",
        ],
        "fulfillment_status": metrics.get("fulfillment_status"),
        "fulfillment_proven_optimal": bool(metrics.get("fulfillment_proven_optimal")),
        "fulfillment_placed_upper_bound": metrics.get("fulfillment_placed_upper_bound"),
        "cost_refinement_status": metrics.get("cost_refinement_status"),
        "candidate_cost_optimality_proven": bool(metrics.get("solver_proven_optimal")),
        "fleet_cost_optimality_proven": False,
        "vehicle_drop_attempted": bool(metrics.get("vehicle_drop_attempted")),
        "vehicle_drop_status": metrics.get("vehicle_drop_status"),
        "vehicle_drop_attempts": list(metrics.get("vehicle_drop_attempts") or []),
        "vehicle_drop_vehicle_ids": list(metrics.get("vehicle_drop_vehicle_ids") or []),
        "vehicle_drop_fixed_cost_improvement": metrics.get(
            "vehicle_drop_fixed_cost_improvement", 0.0
        ),
        "cost_basis": "demonstration_fixed_cost",
        "commercial_cost_confirmed": False,
    }
    return public


def _daily_planner_options(planner_options: dict | None) -> dict:
    """建立当天车辆工作流的正式安全配置，不修改调用方输入。"""
    options = deepcopy(planner_options or {})
    algorithm = options.get("algorithm")
    if not isinstance(algorithm, dict):
        algorithm = {}
    block_space = algorithm.get("block_space")
    if not isinstance(block_space, dict):
        block_space = {}
    algorithm["mode"] = "block_space"
    block_space["enforce_r006_during_placement"] = True
    algorithm["block_space"] = block_space
    options["algorithm"] = algorithm
    # 已从第一次求解执行 R006，无需再运行历史条件回退的第二次求解。
    options.pop("enable_r006_conditional_fallback", None)
    return options


def run_daily_vehicle_workflow(
    cargo_bytes: bytes,
    pool_bytes: bytes,
    cargo_name: str,
    pool_name: str,
    *,
    time_budget_seconds: float | None,
    vehicle_type_df: pd.DataFrame | None = None,
    planner_options: dict | None = None,
    audience: str = "dispatcher",
    provider: Any = None,
    diagnoses: dict[str, dict] | None = None,
    assumptions_confirmed: bool = False,
) -> dict:
    """Run the demo daily-pool adapter, real Planner, rules, and existing view model."""
    effective_planner_options = _daily_planner_options(planner_options)
    if time_budget_seconds not in {None, 10, 30, 10.0, 30.0}:
        error = {
            "code": "invalid_time_budget_mode",
            "fields": [],
            "message": "invalid_time_budget_mode",
        }
        package = build_input_repair_package([error], config=effective_planner_options)
        return _package_response(
            package,
            api_version=SIMPLE_DAILY_API_VERSION,
            validation=None,
            audience=audience,
            provider=None,
        )
    validation = validate_daily_vehicle_pool_files(
        cargo_bytes, pool_bytes, cargo_name, pool_name, vehicle_type_df=vehicle_type_df
    )
    if not validation["valid"]:
        error = {
            "code": "input_validation_failed",
            "fields": [],
            "message": SIMPLE_PLAN_ERROR_MESSAGES["input_validation_failed"],
            "details": list(validation.get("errors") or []),
        }
        cargo, vehicles = _validation_frames(validation)
        package = build_input_repair_package(
            [error], cargo_df=cargo, vehicle_df=vehicles, config=effective_planner_options
        )
        return _package_response(
            package,
            api_version=SIMPLE_DAILY_API_VERSION,
            validation=validation,
            audience=audience,
            provider=None,
        )
    if (
        validation.get("normalization", {}).get("requires_confirmation")
        and not assumptions_confirmed
    ):
        error = {
            "code": "input_assumptions_unconfirmed",
            "fields": [],
            "message": "请先确认系统补全的输入假设，再运行 Planner。",
        }
        cargo, vehicles = _validation_frames(validation)
        package = build_input_repair_package(
            [error], cargo_df=cargo, vehicle_df=vehicles, config=effective_planner_options
        )
        return _package_response(
            package,
            api_version=SIMPLE_DAILY_API_VERSION,
            validation=validation,
            audience=audience,
            provider=None,
        )
    try:
        cargo, vehicles, _, _, _ = _daily_vehicle_context(
            cargo_bytes, pool_bytes, cargo_name, pool_name, vehicle_type_df
        )
        optimized = optimize_available_vehicle_plan(
            cargo,
            vehicles,
            time_budget_seconds=(
                None if time_budget_seconds is None else float(time_budget_seconds)
            ),
            planner_options=effective_planner_options,
        )
        simple_plan = _simple_plan_public(optimized, time_budget_seconds)
        package = build_decision_package(
            optimized,
            cargo,
            vehicles,
            config=effective_planner_options,
            diagnoses=diagnoses,
        )
        return _package_response(
            package,
            api_version=SIMPLE_DAILY_API_VERSION,
            validation=validation,
            audience=audience,
            provider=provider,
            extra={"simple_vehicle_plan": simple_plan},
        )
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception as exc:
        cargo, vehicles = _validation_frames(validation)
        package = build_system_failure_package(
            [
                {
                    "code": "daily_vehicle_execution_failed",
                    "message": "演示型当天车辆规划执行失败。",
                    "detail_type": type(exc).__name__,
                }
            ],
            cargo_df=cargo,
            vehicle_df=vehicles,
            config=effective_planner_options,
        )
        return _package_response(
            package,
            api_version=SIMPLE_DAILY_API_VERSION,
            validation=validation,
            audience=audience,
            provider=None,
        )


def run_daily_vehicle_selection_workflow(
    cargo_bytes: bytes,
    cargo_name: str,
    selection_df: pd.DataFrame,
    vehicle_type_df: pd.DataFrame,
    *,
    time_budget_seconds: float | None,
    planner_options: dict | None = None,
    audience: str = "dispatcher",
    provider: Any = None,
    diagnoses: dict[str, dict] | None = None,
    assumptions_confirmed: bool = False,
) -> dict:
    """把当前会话车型配置转换为内存车辆池，并复用既有限时规划旁路。"""
    selection = build_daily_vehicle_instances_from_selection(selection_df, vehicle_type_df)
    public_selection = {
        "status": selection["status"],
        "errors": list(selection["errors"]),
        "warnings": list(selection["warnings"]),
        "metrics": dict(selection["metrics"]),
    }
    if selection["status"] != "ok":
        errors = [{"code": code, "fields": [], "message": code} for code in selection["errors"]]
        package = build_input_repair_package(errors, config=planner_options or {})
        return _package_response(
            package,
            api_version=SIMPLE_DAILY_API_VERSION,
            validation=None,
            audience=audience,
            provider=None,
            extra={"vehicle_selection": public_selection},
        )
    pool_bytes = selection["daily_vehicle_df"].to_csv(index=False).encode("utf-8-sig")
    result = run_daily_vehicle_workflow(
        cargo_bytes,
        pool_bytes,
        cargo_name,
        "session_daily_vehicle_pool.csv",
        time_budget_seconds=time_budget_seconds,
        vehicle_type_df=vehicle_type_df,
        planner_options=planner_options,
        audience=audience,
        provider=provider,
        diagnoses=diagnoses,
        assumptions_confirmed=assumptions_confirmed,
    )
    result["vehicle_selection"] = public_selection
    return result


def preview_daily_vehicle_selection_capacity(
    cargo_bytes: bytes,
    cargo_name: str,
    selection_df: pd.DataFrame,
    vehicle_type_df: pd.DataFrame,
    *,
    max_candidates: int,
) -> dict:
    """Build the in-memory daily fleet and run capacity-only preselection."""
    selection = build_daily_vehicle_instances_from_selection(selection_df, vehicle_type_df)
    if selection["status"] != "ok":
        return {"status": "blocked", "errors": list(selection["errors"]), "fleet_candidates": []}
    pool_bytes = selection["daily_vehicle_df"].to_csv(index=False).encode("utf-8-sig")
    cargo, vehicles, _, _, _ = _daily_vehicle_context(
        cargo_bytes,
        pool_bytes,
        cargo_name,
        "session_daily_vehicle_pool.csv",
        vehicle_type_df,
    )
    return build_capacity_feasible_fleet_candidates(
        cargo,
        vehicles,
        max_candidates=max_candidates,
    )


def validate_daily_vehicle_addition_candidate(
    cargo_bytes: bytes,
    cargo_name: str,
    selection_df: pd.DataFrame,
    vehicle_type_df: pd.DataFrame,
    *,
    lane_length_shortfall_cm: float,
    candidate_id: str,
    time_budget_seconds: float | None,
    assumptions_confirmed: bool,
    max_added_vehicles: int = 3,
    max_candidates: int = 10,
) -> dict:
    """在临时车池中验证一个补车候选，不修改正式会话选择或持久化状态。"""
    generated = build_vehicle_addition_candidates(
        selection_df,
        lane_length_shortfall_cm,
        max_added_vehicles=max_added_vehicles,
        max_candidates=max_candidates,
    )
    candidate = next(
        (
            row
            for row in generated.get("candidates") or []
            if str(row.get("candidate_id")) == str(candidate_id)
        ),
        None,
    )
    if generated.get("status") != "ok" or candidate is None:
        return {
            "status": "blocked",
            "errors": list(generated.get("errors") or ["unknown_addition_candidate"]),
            "candidate_id": str(candidate_id),
            "three_d_verified": False,
            "availability_confirmed": False,
            "requires_operator_confirmation": True,
            "advisory_only": True,
        }
    applied = apply_vehicle_addition_candidate(selection_df, candidate)
    if applied["status"] != "ok":
        return {
            "status": "blocked",
            "errors": list(applied["errors"]),
            "candidate_id": str(candidate_id),
            "three_d_verified": False,
            "availability_confirmed": False,
            "requires_operator_confirmation": True,
            "advisory_only": True,
        }
    augmented_selection = applied["selection_df"]
    built = build_daily_vehicle_instances_from_selection(
        augmented_selection,
        vehicle_type_df,
    )
    if built["status"] != "ok":
        return {
            "status": "blocked",
            "errors": list(built["errors"]),
            "candidate_id": str(candidate_id),
            "three_d_verified": False,
            "availability_confirmed": False,
            "requires_operator_confirmation": True,
            "advisory_only": True,
        }
    pool_bytes = built["daily_vehicle_df"].to_csv(index=False).encode("utf-8-sig")
    cargo, _, _, _, _ = _daily_vehicle_context(
        cargo_bytes,
        pool_bytes,
        cargo_name,
        "addition_candidate_vehicle_pool.csv",
        vehicle_type_df,
    )
    workflow = run_daily_vehicle_selection_workflow(
        cargo_bytes,
        cargo_name,
        augmented_selection,
        vehicle_type_df,
        time_budget_seconds=time_budget_seconds,
        planner_options={},
        audience="dispatcher",
        provider=None,
        assumptions_confirmed=assumptions_confirmed,
    )
    decision = workflow.get("decision") if isinstance(workflow.get("decision"), dict) else {}
    plan = (
        workflow.get("simple_vehicle_plan")
        if isinstance(workflow.get("simple_vehicle_plan"), dict)
        else {}
    )
    placed_rows = decision.get("result_df") if isinstance(decision.get("result_df"), list) else []
    unplaced_rows = (
        decision.get("unplaced_df") if isinstance(decision.get("unplaced_df"), list) else []
    )
    input_ids = cargo["cargo_id"].astype(str).tolist()
    placed_ids = [str(row.get("cargo_id")) for row in placed_rows if isinstance(row, dict)]
    unplaced_ids = [str(row.get("cargo_id")) for row in unplaced_rows if isinstance(row, dict)]
    output_ids = placed_ids + unplaced_ids
    cargo_conservation_passed = (
        len(output_ids) == len(input_ids)
        and len(set(output_ids)) == len(output_ids)
        and set(output_ids) == set(input_ids)
    )
    risk_summary = (
        decision.get("risk_summary") if isinstance(decision.get("risk_summary"), dict) else {}
    )
    hard_fail_count = int(risk_summary.get("hard_fail_count") or 0)
    geometry_completed = plan.get("geometry_completed") is True
    completed_post_check = plan.get("completed_post_check") is True
    three_d_verified = bool(
        placed_rows
        and geometry_completed
        and completed_post_check
        and hard_fail_count == 0
        and cargo_conservation_passed
        and decision.get("executable") is True
    )
    selected_vehicle_ids = list(plan.get("selected_vehicle_ids") or [])
    visualization = (
        decision.get("visualization") if isinstance(decision.get("visualization"), dict) else {}
    )
    vehicle_report_count = len(visualization.get("vehicles") or [])
    optimization = (
        plan.get("optimization_evidence")
        if isinstance(plan.get("optimization_evidence"), dict)
        else {}
    )
    verification_status = "BLOCKED"
    if three_d_verified:
        verification_status = "COMPLETE_SAFE" if not unplaced_rows else "PARTIAL_SAFE"
    signature_material = b"\0".join(
        [
            cargo_bytes,
            pool_bytes,
            str(candidate_id).encode("utf-8"),
            str(time_budget_seconds).encode("ascii"),
        ]
    )
    return {
        "status": "ok" if three_d_verified else "blocked",
        "errors": list(workflow.get("errors") or []),
        "verification_status": verification_status,
        "candidate_id": str(candidate_id),
        "candidate": deepcopy(candidate),
        "three_d_verified": three_d_verified,
        "geometry_completed": geometry_completed,
        "completed_post_check": completed_post_check,
        "cargo_conservation_passed": cargo_conservation_passed,
        "hard_fail_count": hard_fail_count,
        "placed_count": len(placed_rows),
        "unplaced_count": len(unplaced_rows),
        "total_cargo_count": len(input_ids),
        "complete_fulfillment": bool(three_d_verified and not unplaced_rows),
        "selected_vehicle_ids": selected_vehicle_ids,
        "selected_vehicle_count": len(selected_vehicle_ids),
        "vehicle_report_count": vehicle_report_count,
        "per_vehicle_reports_complete": bool(
            selected_vehicle_ids and vehicle_report_count == len(selected_vehicle_ids)
        ),
        "time_budget_seconds": time_budget_seconds,
        "time_budget_exhausted": bool(plan.get("time_budget_exhausted")),
        "fulfillment_proven_optimal": bool(optimization.get("fulfillment_proven_optimal")),
        "fleet_cost_optimality_proven": False,
        "incremental_fixed_cost": candidate["incremental_fixed_cost"],
        "cost_basis": "demonstration_fixed_cost",
        "commercial_cost_confirmed": False,
        "availability_confirmed": False,
        "requires_operator_confirmation": True,
        "advisory_only": True,
        "source_selection_sha256": hashlib.sha256(
            selection_df.sort_values("vehicle_type_id", kind="stable")
            .to_csv(index=False)
            .encode("utf-8-sig")
        ).hexdigest(),
        "verification_token": hashlib.sha256(signature_material).hexdigest(),
    }


def confirm_daily_vehicle_addition_candidate(
    selection_df: pd.DataFrame,
    verification: dict,
    *,
    availability_confirmed: bool,
    operator: str,
) -> dict:
    """仅在3D验证通过且操作员确认真实车源后应用补车组合。"""
    if not availability_confirmed:
        return {
            "status": "blocked",
            "errors": ["vehicle_availability_confirmation_required"],
            "selection_df": selection_df.copy(),
        }
    operator_name = str(operator or "").strip()
    if not operator_name:
        return {
            "status": "blocked",
            "errors": ["operator_required"],
            "selection_df": selection_df.copy(),
        }
    if not isinstance(verification, dict) or verification.get("three_d_verified") is not True:
        return {
            "status": "blocked",
            "errors": ["three_d_verified_addition_required"],
            "selection_df": selection_df.copy(),
        }
    current_selection_sha256 = hashlib.sha256(
        selection_df.sort_values("vehicle_type_id", kind="stable")
        .to_csv(index=False)
        .encode("utf-8-sig")
    ).hexdigest()
    if verification.get("source_selection_sha256") != current_selection_sha256:
        return {
            "status": "blocked",
            "errors": ["stale_addition_verification"],
            "selection_df": selection_df.copy(),
        }
    candidate = verification.get("candidate")
    applied = apply_vehicle_addition_candidate(selection_df, candidate)
    if applied["status"] != "ok":
        return applied
    return {
        **applied,
        "availability_confirmed": True,
        "verification_token": verification.get("verification_token"),
        "confirmation": {
            "candidate_id": verification.get("candidate_id"),
            "operator": operator_name,
            "confirmed_at": datetime.now(timezone.utc).isoformat(),
        },
    }


def build_operator_config(
    mode: str, cargo_count: int, vehicle_count: int, minimum_vehicle_count: int = 1
) -> tuple[dict, str]:
    """Choose an explicit Planner mode; the UI always displays the boundary."""
    if mode not in {"auto", "fast", "compare", "multi"}:
        raise ValueError("invalid_operator_planning_mode")
    effective = mode
    if mode == "auto":
        effective = (
            "compare"
            if minimum_vehicle_count <= 1
            and vehicle_count <= 10
            and cargo_count * max(vehicle_count, 1) <= 3000
            else "fast"
        )
    base = {"algorithm": {"mode": "block_space"}, "vehicle_strategy": "density_balance"}
    if cargo_count >= 500:
        base.update(
            {
                "vehicle_strategy": "greedy_sequential",
                "packing_strategy": "protected_staged",
                "sorting_strategy": "protected_layers_full_middle",
                "protected_top_height_cm": 100.0,
                "expanded_candidate_positions": True,
                "global_replan": True,
                "global_replan_max_attempts": 2,
                "global_replan_order_strategies": ["large_first", "cost_capacity_balance"],
                # Large repeated-cargo batches must use the whole-fleet lane model
                # before falling back to the legacy sequential chain.
                "regular_lane_patterns": {
                    "enabled": True,
                    "time_limit_seconds": 15.0,
                },
            }
        )
    if effective == "fast":
        return (
            {
                **base,
                "vehicle_search": True,
                "greedy_multi_vehicle_chain": True,
            },
            "大批量多车接力：先按货量与车型容量排序，前一辆装不下的货自动交给下一辆，直到装完或车辆用尽；不做耗时的组合穷举。",
        )
    if effective == "compare":
        return {
            **base,
            "multi_vehicle_search": True,
            "vehicle_search": {"beam_width": min(max(vehicle_count, 1), 10), "max_vehicles": 1},
        }, "逐车方案比较：逐一评估车辆，最终只选择一辆；已记录的比较结果可在技术追溯中查看。"
    max_vehicles = min(max(vehicle_count, 1), max(int(minimum_vehicle_count) + 1, 2))
    return {
        **base,
        "multi_vehicle_search": True,
        "vehicle_search": {
            "beam_width": min(max(vehicle_count, 1), 6),
            "max_vehicles": max_vehicles,
        },
    }, f"多车组合计算：根据货量估算最多计算 {max_vehicles} 辆车的组合，耗时可能高于快速多车计算。"


def _stable_decision(decision: dict) -> dict:
    ignored = {
        "elapsed",
        "elapsed_ms",
        "runtime",
        "runtime_ms",
        "runtime_seconds",
        "incremental_runtime_seconds",
        "timeout_incumbent_runtime_seconds",
        "generated_at",
    }

    def clean(value):
        if isinstance(value, dict):
            return {
                key: clean(item)
                for key, item in sorted(value.items())
                if key not in ignored and key != "explanation"
            }
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value

    return clean(decision)


def decision_fingerprint(decision: dict) -> str:
    payload = json.dumps(
        _stable_decision(decision),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def create_review_record(
    decision: dict,
    review_status: str = "unreviewed",
    reviewer_note: str = "",
    reviewed_at: str | None = None,
    reviewer_name: str = "",
) -> dict:
    if review_status not in REVIEW_STATUSES:
        raise ValueError("invalid_review_status")
    return {
        "review_contract_version": "phase4-review-v1",
        "review_status": review_status,
        "reviewer_name": str(reviewer_name).strip(),
        "reviewer_note": str(reviewer_note),
        "reviewed_at": reviewed_at or datetime.now(timezone.utc).isoformat(),
        "trace_id": str(decision.get("trace_id") or ""),
        "decision_fingerprint": decision_fingerprint(decision),
        "decision_status": decision["status"],
    }


def run_operator_workflow(
    cargo_bytes: bytes,
    vehicle_bytes: bytes,
    cargo_name: str,
    vehicle_name: str,
    *,
    config: dict | None = None,
    audience: str = "dispatcher",
    provider: Any = None,
    diagnoses: dict[str, dict] | None = None,
    assumptions_confirmed: bool = False,
) -> dict:
    """Validate, execute the real Planner, and expose one authoritative result."""
    validation = validate_input_files(cargo_bytes, vehicle_bytes, cargo_name, vehicle_name)
    if not validation["valid"]:
        cargo, vehicles = _validation_frames(validation)
        package = build_input_repair_package(
            validation["errors"],
            cargo_df=cargo,
            vehicle_df=vehicles,
            config=config or {},
        )
        return _package_response(
            package,
            api_version=API_VERSION,
            validation=validation,
            audience=audience,
            provider=None,
        )
    if (
        validation.get("normalization", {}).get("requires_confirmation")
        and not assumptions_confirmed
    ):
        error = {
            "code": "input_assumptions_unconfirmed",
            "fields": [],
            "message": "请先确认系统补全的输入假设，再运行 Planner。",
        }
        cargo, vehicles = _validation_frames(validation)
        package = build_input_repair_package(
            [error], cargo_df=cargo, vehicle_df=vehicles, config=config or {}
        )
        return _package_response(
            package,
            api_version=API_VERSION,
            validation=validation,
            audience=audience,
            provider=None,
        )
    cargo = pd.DataFrame()
    vehicles = pd.DataFrame()
    try:
        cargo, vehicles, _, _, _, _, _ = _load_and_normalize(
            cargo_bytes, vehicle_bytes, cargo_name, vehicle_name
        )
        effective_config = config or {"algorithm": {"mode": "block_space"}, "vehicle_search": False}
        with tempfile.TemporaryDirectory(prefix="loadagent_phase4_") as directory:
            cargo_path = Path(directory) / "cargo.csv"
            vehicle_path = Path(directory) / "vehicles.csv"
            cargo.to_csv(cargo_path, index=False, encoding="utf-8-sig")
            vehicles.to_csv(vehicle_path, index=False, encoding="utf-8-sig")
            planning = run_planning(
                str(cargo_path),
                str(vehicle_path),
                config=effective_config,
            )
        package = build_decision_package(
            planning,
            cargo,
            vehicles,
            config=effective_config,
            diagnoses=diagnoses,
        )
        return _package_response(
            package,
            api_version=API_VERSION,
            validation=validation,
            audience=audience,
            provider=provider,
        )
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception as exc:
        package = build_system_failure_package(
            [
                {
                    "code": "application_execution_failed",
                    "message": "本地执行失败，请检查输入和配置。",
                    "detail_type": type(exc).__name__,
                }
            ],
            cargo_df=cargo,
            vehicle_df=vehicles,
            config=config or {},
        )
        return _package_response(
            package,
            api_version=API_VERSION,
            validation=validation,
            audience=audience,
            provider=None,
        )


def _operator_html(decision: dict) -> bytes:
    """Add display-only selected-vehicle context to the canonical HTML export."""
    if decision.get("contract_version") == "commercial-prototype-v1":
        return _commercial_operator_html(decision)
    document = decision_to_html(decision)
    vehicle_ids = [str(item) for item in decision.get("selected_vehicle_ids", [])]
    vehicle_text = "、".join(vehicle_ids) if vehicle_ids else "无"
    section = (
        '<section id="operator-selected-vehicles">'
        "<h2>已选车辆</h2>"
        f"<p>{escape(vehicle_text)}</p>"
        "</section>"
    )
    return document.replace("</body>", f"{section}</body>").encode("utf-8")


def _csv_bytes(rows: list[dict], fields: list[str]) -> bytes:
    import csv

    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        public = {}
        for field in fields:
            value = row.get(field)
            public[field] = (
                json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
                if isinstance(value, (dict, list))
                else value
            )
        writer.writerow(public)
    return buffer.getvalue().encode("utf-8-sig")


def _format_ratio(value: object) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{float(value):.1%}"
    return "未提供（不等于 0）"


def _operator_report_context(decision: dict) -> tuple[dict, dict]:
    view = build_operator_view(decision)
    presentation = view.get("presentation") or {}
    return view, presentation


def _summary_rows(decision: dict, presentation: dict) -> list[tuple[str, str]]:
    risks = presentation.get("risk_counts") or {}
    total = int(presentation.get("placed_count", 0) or 0) + int(
        presentation.get("unplaced_count", 0) or 0
    )
    return [
        ("方案状态", str(presentation.get("status_label") or "未提供")),
        ("是否可直接执行", str(presentation.get("execution_message") or "未提供")),
        ("已装/总件数", f"{presentation.get('placed_count', 0)} / {total}"),
        ("未装件数", str(presentation.get("unplaced_count", 0))),
        ("使用车辆", str(presentation.get("vehicle_count", 0))),
        ("空间利用率", _format_ratio(presentation.get("volume_utilization"))),
        ("重量利用率", _format_ratio(presentation.get("weight_utilization"))),
        ("必须处理", f"{int(risks.get('hard_fail', 0) or 0)} 项"),
        ("需要现场人员确认", f"{int(risks.get('manual_review', 0) or 0)} 项"),
        ("系统尚未完成判断", f"{int(risks.get('not_evaluated', 0) or 0)} 项"),
        (
            "主要限制",
            "；".join(str(item) for item in presentation.get("primary_limitations") or [])
            or "未提供",
        ),
        ("推荐下一步", str(presentation.get("next_action") or "请人工复核。")),
        ("尾车状态", str((presentation.get("tail_vehicle") or {}).get("message") or "未提供")),
    ]


def _friendly_risk_rows(decision: dict, *, include_technical: bool = False) -> list[dict]:
    """Build report rows from recorded rules without exposing audit IDs by default."""
    rows = []
    for row in decision.get("rule_risk_report") or []:
        if not isinstance(row, dict):
            continue
        rule_id = str(row.get("rule_id") or "未提供")
        display = {
            "检查项": str(row.get("rule_name") or row.get("rule_name_zh") or "已记录检查项"),
            "现场结论": risk_status_label(row.get("status")),
            "涉及货物": "、".join(str(value) for value in row.get("cargo_ids") or []) or "无",
            "涉及车辆": "、".join(str(value) for value in row.get("vehicle_ids") or []) or "无",
            "处理建议": str(row.get("recommended_action") or "请查看当前方案的规则记录。"),
        }
        if include_technical:
            display["技术编号"] = rule_id
        rows.append(display)
    return rows


def _vehicle_display_rows(presentation: dict) -> list[dict]:
    tail_id = str((presentation.get("tail_vehicle") or {}).get("vehicle_id") or "")
    rows = []
    for row in presentation.get("vehicle_utilization") or []:
        if not isinstance(row, dict):
            continue
        vehicle_id = str(row.get("vehicle_id") or "未提供")
        rows.append(
            {
                "车辆": vehicle_id,
                "车型": vehicle_type_label(row.get("vehicle_type")),
                "已装件数": int(row.get("placed_count", 0) or 0),
                "空间利用率": _format_ratio(row.get("volume_utilization")),
                "重量利用率": _format_ratio(row.get("weight_utilization")),
                "重量数据说明": str(row.get("weight_utilization_note") or "未提供"),
                "尾车提示": "是"
                if tail_id
                and vehicle_id == tail_id
                and len(presentation.get("selected_vehicle_ids") or []) > 1
                else "否",
            }
        )
    return rows


def _commercial_summary_markdown(decision: dict) -> str:
    view, presentation = _operator_report_context(decision)
    lines = ["# LoadAgent 装车执行摘要", "", "## 先看结论", ""]
    lines.extend(f"- {label}：{value}" for label, value in _summary_rows(decision, presentation))
    lines.extend(["", "## 每辆车", ""])
    vehicle_rows = _vehicle_display_rows(presentation)
    if vehicle_rows:
        for row in vehicle_rows:
            lines.append(
                f"- {row['车辆']}（{row['车型']}）：已装 {row['已装件数']} 件；"
                f"空间利用率 {row['空间利用率']}；重量利用率 {row['重量利用率']}。"
            )
    else:
        lines.append("- 当前方案未记录实际启用车辆。")
    lines.extend(["", "## 未装货物", ""])
    unplaced_rows = build_unplaced_display_rows(view.get("unplaced_rows") or [])
    if unplaced_rows:
        for row in unplaced_rows:
            lines.append(
                f"- {row['货物编号']}：{row['未装主因']}。{row['判断状态']}。"
                f"处理建议：{row['处理建议']}"
            )
    else:
        lines.append("- 无。")
    lines.extend(["", "## 规则与现场确认", ""])
    risk_rows = _friendly_risk_rows(decision)
    active_rows = [
        row
        for row in risk_rows
        if row["现场结论"] not in {risk_status_label("pass"), risk_status_label("not_applicable")}
    ]
    if active_rows:
        for row in active_rows:
            lines.append(f"- {row['检查项']}：{row['现场结论']}。处理建议：{row['处理建议']}")
    else:
        lines.append("- 当前规则记录没有“必须处理、需要现场人员确认或尚未完成判断”的项目。")
    lines.extend(
        [
            "",
            "## 追溯边界",
            "",
            "- 本报告只解释当前 Decision Package；不代表其他车辆、其他坐标或未来方案的可行性。",
            "- 审核记录不等于发车批准；当前方案变化后必须重新查看本报告。",
            f"- 追溯编号：{decision.get('trace_id', '未提供')}",
            f"- 当前方案指纹：{decision_fingerprint(decision)}",
            "",
        ]
    )
    return "\n".join(lines)


def _markdown_body(markdown: str) -> str:
    parts: list[str] = []
    list_items: list[str] = []

    def flush_list() -> None:
        if list_items:
            parts.append("<ul>" + "".join(list_items) + "</ul>")
            list_items.clear()

    for raw_line in markdown.splitlines():
        line = raw_line.strip()
        if not line:
            flush_list()
        elif line.startswith("# "):
            flush_list()
            parts.append(f"<h1>{escape(line[2:])}</h1>")
        elif line.startswith("## "):
            flush_list()
            parts.append(f"<h2>{escape(line[3:])}</h2>")
        elif line.startswith("- "):
            list_items.append(f"<li>{escape(line[2:])}</li>")
        else:
            flush_list()
            parts.append(f"<p>{escape(line)}</p>")
    flush_list()
    return "\n".join(parts)


def _html_table(title: str, rows: list[dict]) -> str:
    if not rows:
        return f"<section><h2>{escape(title)}</h2><p>无。</p></section>"
    fields = list(rows[0])
    head = "".join(f"<th>{escape(str(field))}</th>" for field in fields)
    body = "".join(
        "<tr>"
        + "".join(f"<td>{escape(str(row.get(field, '未提供')))}</td>" for field in fields)
        + "</tr>"
        for row in rows
    )
    return f"<section><h2>{escape(title)}</h2><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></section>"


def _commercial_operator_html(decision: dict) -> bytes:
    view, presentation = _operator_report_context(decision)
    report_sections = "\n".join(
        [
            _markdown_body(_commercial_summary_markdown(decision)),
            _html_table("逐车装载与利用率", _vehicle_display_rows(presentation)),
            _html_table("现场装车清单", build_placed_display_rows(view.get("placed_rows") or [])),
            _html_table(
                "未装货物与处理建议", build_unplaced_display_rows(view.get("unplaced_rows") or [])
            ),
            _html_table("规则与现场确认", _friendly_risk_rows(decision)),
        ]
    )
    document = (
        """<!doctype html>
<html lang='zh-CN'>
<head>
<meta charset='utf-8'>
<title>LoadAgent 装车执行报告</title>
<style>
@page { size: A4; margin: 12mm; }
* { box-sizing: border-box; }
body { color: #172033; font-family: 'Microsoft YaHei', 'Noto Sans CJK SC', Arial, sans-serif; line-height: 1.55; margin: 0 auto; max-width: 1120px; padding: 28px; }
h1 { color: #123b66; border-bottom: 3px solid #2b78c5; font-size: 25px; margin: 0 0 18px; padding-bottom: 10px; }
h2 { color: #123b66; font-size: 18px; margin: 26px 0 10px; }
p, li { font-size: 13px; }
ul { margin: 8px 0 8px 18px; padding: 0; }
table { border-collapse: collapse; font-size: 12px; margin: 10px 0 20px; table-layout: fixed; width: 100%; }
th { background: #e9f2fb; color: #123b66; font-weight: 700; }
th, td { border: 1px solid #bfd0e0; overflow-wrap: anywhere; padding: 7px 8px; text-align: left; vertical-align: top; }
tr:nth-child(even) { background: #f8fbfe; }
section { break-inside: avoid; page-break-inside: avoid; }
footer { border-top: 1px solid #bfd0e0; color: #52606d; font-size: 10px; margin-top: 28px; padding-top: 8px; }
@media print { body { max-width: none; padding: 0; } h2 { break-after: avoid; } table { font-size: 10px; } }
</style>
</head>
<body>
"""
        + report_sections
        + """
<footer>数据来源：当前 Decision Package。此报告不修改坐标、车辆、规则结论或审核状态。</footer>
</body></html>"""
    )
    return document.encode("utf-8")


def _xlsx_cell(value: object) -> object:
    # Injection-safe cell serialisation shared with the loading-guide export
    # path; delegates to exports._xlsx_util.xlsx_cell (neutralises = + - @
    # formula prefixes on text cells).
    return xlsx_cell(value)


def _append_excel_table(sheet, title: str, rows: list[dict]) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    fields = list(rows[0]) if rows else ["内容"]
    sheet.append([title])
    sheet.merge_cells(
        start_row=sheet.max_row, start_column=1, end_row=sheet.max_row, end_column=len(fields)
    )
    title_cell = sheet.cell(sheet.max_row, 1)
    title_cell.font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF", size=13)
    title_cell.fill = PatternFill("solid", fgColor="1F4E78")
    if not rows:
        sheet.append(["无"])
        return
    sheet.append(fields)
    for cell in sheet[sheet.max_row]:
        cell.font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="5B9BD5")
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for row in rows:
        sheet.append([_xlsx_cell(row.get(field)) for field in fields])
        for cell in sheet[sheet.max_row]:
            cell.font = Font(name="Microsoft YaHei", size=10)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for index, field in enumerate(fields, 1):
        longest = max(len(str(field)), *(len(str(_xlsx_cell(row.get(field)))) for row in rows))
        sheet.column_dimensions[get_column_letter(index)].width = min(max(longest + 2, 12), 42)


def _commercial_report_xlsx(decision: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    view, presentation = _operator_report_context(decision)
    workbook = Workbook()
    summary = workbook.active
    summary.title = "方案摘要"
    summary.sheet_view.showGridLines = False
    summary.append(["LoadAgent 装车执行摘要"])
    summary.merge_cells("A1:B1")
    summary["A1"].font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF", size=16)
    summary["A1"].fill = PatternFill("solid", fgColor="1F4E78")
    summary["A1"].alignment = Alignment(horizontal="center")
    summary.append(["项目", "当前方案"])
    for cell in summary[2]:
        cell.font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="5B9BD5")
    for label, value in _summary_rows(decision, presentation):
        summary.append([label, value])
    summary.column_dimensions["A"].width = 24
    summary.column_dimensions["B"].width = 92
    for row in summary.iter_rows(min_row=1):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if cell.row > 2:
                cell.font = Font(name="Microsoft YaHei", size=10)
    summary.freeze_panes = "A3"

    sections = [
        ("逐车装载", "逐车装载与利用率", _vehicle_display_rows(presentation)),
        ("现场装车清单", "现场装车清单", build_placed_display_rows(view.get("placed_rows") or [])),
        (
            "未装货物",
            "未装货物与处理建议",
            build_unplaced_display_rows(view.get("unplaced_rows") or []),
        ),
        ("规则与复核", "规则与现场确认", _friendly_risk_rows(decision)),
        (
            "技术追溯",
            "技术追溯",
            [
                {
                    "追溯编号": decision.get("trace_id") or "未提供",
                    "当前方案指纹": decision_fingerprint(decision),
                    "决策包版本": decision.get("contract_version") or "未提供",
                    "规则技术编号": "、".join(
                        str(row.get("技术编号"))
                        for row in _friendly_risk_rows(decision, include_technical=True)
                    )
                    or "未提供",
                    "事实边界": "只解释当前 Decision Package，不代表未来方案或发车批准。",
                }
            ],
        ),
    ]
    for sheet_name, title, rows in sections:
        sheet = workbook.create_sheet(sheet_name)
        sheet.sheet_view.showGridLines = False
        _append_excel_table(sheet, title, rows)
        sheet.freeze_panes = "A3"
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _commercial_print_guide_markdown() -> str:
    return (
        "# 将 HTML 报告保存为 PDF\n\n"
        "1. 下载“可打印 HTML 报告”，用 Chrome、Edge 或其他常见浏览器打开。\n"
        "2. 使用“打印”，目标选择“另存为 PDF”。\n"
        "3. 保持浏览器默认的 A4 页面设置；报告已包含打印样式。\n\n"
        "当前运行环境未捆绑 Windows PDF 渲染依赖，因此不会伪造 PDF 文件；HTML 与 Excel 是正式导出内容。\n"
    )


def _commercial_exports(decision: dict, review_record: dict | None) -> dict[str, dict]:
    trace_id = str(decision.get("trace_id") or "loadagent")
    view, presentation = _operator_report_context(decision)
    loading_crew_rows = build_placed_display_rows(view.get("placed_rows") or [])
    unplaced_display_rows = build_unplaced_display_rows(view.get("unplaced_rows") or [])
    vehicle_display_rows = _vehicle_display_rows(presentation)
    loading_fields = [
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
        "risk_tags",
    ]
    unplaced_fields = [
        "cargo_id",
        "primary_reason_code",
        "secondary_reason_codes",
        "blocking_rules",
        "attempted_vehicle_ids",
        "recommended_action_code",
        "recommended_action",
    ]
    vehicle_fields = [
        "vehicle_id",
        "vehicle_type",
        "inner_length_cm",
        "inner_width_cm",
        "inner_height_cm",
        "max_weight_kg",
        "fixed_cost",
        "placed_count",
        "selected",
    ]
    risk_fields = [
        "rule_id",
        "rule_name",
        "category",
        "severity",
        "status",
        "hard_rule",
        "vehicle_ids",
        "cargo_ids",
        "evidence",
        "threshold",
        "observed",
        "risk_description",
        "operational_impact",
        "recommended_action_code",
        "recommended_action",
        "auto_recovery_attempted",
        "auto_recovery_result",
        "source",
        "confidence",
        "evaluation_scope",
    ]
    artifacts = {
        "decision_package_json": {
            "filename": f"{trace_id}_decision_package.json",
            "mime": "application/json",
            "data": json.dumps(
                json_safe(decision), ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
            ).encode("utf-8"),
        },
        "loading_csv": {
            "filename": f"{trace_id}_loading_details.csv",
            "mime": "text/csv",
            "data": _csv_bytes(list(decision.get("result_df") or []), loading_fields),
        },
        "loading_crew_csv": {
            "filename": f"{trace_id}_loading_crew_list.csv",
            "mime": "text/csv",
            "data": _csv_bytes(
                loading_crew_rows, list(loading_crew_rows[0]) if loading_crew_rows else ["装车顺序"]
            ),
        },
        "unplaced_csv": {
            "filename": f"{trace_id}_unplaced_cargo.csv",
            "mime": "text/csv",
            "data": _csv_bytes(list(decision.get("unplaced_df") or []), unplaced_fields),
        },
        "unplaced_display_csv": {
            "filename": f"{trace_id}_unplaced_explanation.csv",
            "mime": "text/csv",
            "data": _csv_bytes(
                unplaced_display_rows,
                list(unplaced_display_rows[0]) if unplaced_display_rows else ["货物编号"],
            ),
        },
        "vehicle_summary_csv": {
            "filename": f"{trace_id}_vehicle_summary.csv",
            "mime": "text/csv",
            "data": _csv_bytes(list(decision.get("vehicle_plan") or []), vehicle_fields),
        },
        "vehicle_utilization_csv": {
            "filename": f"{trace_id}_vehicle_utilization.csv",
            "mime": "text/csv",
            "data": _csv_bytes(
                vehicle_display_rows,
                list(vehicle_display_rows[0]) if vehicle_display_rows else ["车辆"],
            ),
        },
        "rule_risk_csv": {
            "filename": f"{trace_id}_rule_risks.csv",
            "mime": "text/csv",
            "data": _csv_bytes(list(decision.get("rule_risk_report") or []), risk_fields),
        },
        "rule_risk_json": {
            "filename": f"{trace_id}_rule_risks.json",
            "mime": "application/json",
            "data": json.dumps(
                decision.get("rule_risk_report") or [],
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
                allow_nan=False,
            ).encode("utf-8"),
        },
        "visualization_html": {
            "filename": f"{trace_id}_visualization.html",
            "mime": "text/html",
            "data": visualization_html_bytes(decision.get("visualization") or {}),
        },
        "visualization_json": {
            "filename": f"{trace_id}_visualization.json",
            "mime": "application/json",
            "data": visualization_json_bytes(decision.get("visualization") or {}),
        },
        "operator_summary_md": {
            "filename": f"{trace_id}_operator_summary.md",
            "mime": "text/markdown",
            "data": _commercial_summary_markdown(decision).encode("utf-8"),
        },
        "operator_report_html": {
            "filename": f"{trace_id}_operator_report.html",
            "mime": "text/html",
            "data": _commercial_operator_html(decision),
        },
        "operator_report_xlsx": {
            "filename": f"{trace_id}_operator_report.xlsx",
            "mime": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "data": _commercial_report_xlsx(decision),
        },
        "print_to_pdf_guide": {
            "filename": f"{trace_id}_print_to_pdf.md",
            "mime": "text/markdown",
            "data": _commercial_print_guide_markdown().encode("utf-8"),
        },
    }
    if review_record is not None:
        artifacts["review"] = {
            "filename": f"{trace_id}_review_record.json",
            "mime": "application/json",
            "data": json.dumps(
                review_record, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
            ).encode("utf-8"),
        }
    generated_at = str(
        (decision.get("audit") or {}).get("generated_at") or datetime.now(timezone.utc).isoformat()
    )
    manifest_rows = []
    for key, artifact in artifacts.items():
        payload = artifact["data"]
        manifest_rows.append(
            {
                "artifact_key": key,
                "filename": artifact["filename"],
                "mime": artifact["mime"],
                "sha256": hashlib.sha256(payload).hexdigest(),
                "bytes": len(payload),
                "generated_at": generated_at,
                "trace_id": trace_id,
            }
        )
    manifest = {
        "contract_version": "commercial-export-manifest-v1",
        "trace_id": trace_id,
        "generated_at": generated_at,
        "files": manifest_rows,
    }
    artifacts["manifest_json"] = {
        "filename": f"{trace_id}_export_manifest.json",
        "mime": "application/json",
        "data": json.dumps(
            manifest, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
        ).encode("utf-8"),
    }
    return artifacts


def export_operator_artifacts(decision: dict, review_record: dict | None = None) -> dict[str, dict]:
    """Build in-memory exports from exactly the displayed Decision Result."""
    if decision.get("contract_version") == "commercial-prototype-v1":
        return _commercial_exports(decision, review_record)
    artifacts = {
        "json": {
            "filename": "decision_result.json",
            "mime": "application/json",
            "data": decision_to_json_bytes(decision),
        },
        "html": {
            "filename": "decision_result.html",
            "mime": "text/html",
            "data": _operator_html(decision),
        },
        "csv": {
            "filename": "operation_sequence.csv",
            "mime": "text/csv",
            "data": operation_sequence_to_csv_bytes(decision),
        },
    }
    if review_record is not None:
        artifacts["review"] = {
            "filename": "review_record.json",
            "mime": "application/json",
            "data": json.dumps(review_record, ensure_ascii=False, sort_keys=True, indent=2).encode(
                "utf-8"
            ),
        }
    return artifacts


def visualization_for_vehicle(decision: dict, vehicle_id: str | None = None) -> dict:
    if decision.get("contract_version") == "commercial-prototype-v1":
        visualization = decision.get("visualization") or {}
        vehicles = visualization.get("vehicles") or []
        active = next(
            (
                row
                for row in vehicles
                if vehicle_id is not None and str(row.get("vehicle_id")) == str(vehicle_id)
            ),
            vehicles[0] if vehicles else None,
        )
        if active is None:
            return {
                "vehicle_id": None,
                "vehicle": None,
                "boxes": [],
                "empty": True,
                "valid": bool(visualization.get("valid")),
                "validation_errors": list(visualization.get("validation_errors") or []),
            }
        return {
            "vehicle_id": str(active.get("vehicle_id")),
            "vehicle": {
                "inner_length_cm": active.get("inner_length_cm"),
                "inner_width_cm": active.get("inner_width_cm"),
                "inner_height_cm": active.get("inner_height_cm"),
            },
            "boxes": deepcopy(active.get("boxes") or []),
            "empty": not active.get("boxes"),
            "valid": bool(visualization.get("valid")),
            "validation_errors": list(visualization.get("validation_errors") or []),
            "coordinate_system": deepcopy(visualization.get("coordinate_system") or {}),
        }
    return build_visualization_model(decision, vehicle_id)


def copy_decision(decision: dict) -> dict:
    """Public helper used by UI/tests to prove review actions are read-only."""
    return deepcopy(decision)
