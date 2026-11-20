"""Minimal planning entrypoint for CSV -> solver -> rule post-check."""

from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

import pandas as pd

from src.loadagent.application.algorithm_adapter import AlgorithmAdapter
from src.loadagent.domain.rules.rule_engine import run_all_checks
from src.loadagent.domain.packing.scoring import score_candidate
from src.loadagent.domain.packing.vehicle_assigner import order_vehicles
from src.loadagent.domain.packing.vehicle_beam_search import search_vehicle_combinations
from src.loadagent.domain.packing.input_validation import validate_planner_inputs
from src.loadagent.domain.packing.layout_refinement import BALANCE_BOTH_POLICY, BALANCE_POLICY, POLICY, refine_unreleased_layout
from src.loadagent.domain.packing.loading_sequence import (
    LOAD_SEQUENCE_POLICY,
    assign_physical_load_sequence,
)


PLACEMENT_RESULT_COLUMNS = [
    "vehicle_id",
    "cargo_id",
    "x",
    "y",
    "z",
    "orientation",
    "load_seq",
    "dim_x",
    "dim_y",
    "dim_z",
]

_PLACEMENT_DTYPES = {
    "vehicle_id": "object",
    "cargo_id": "object",
    "x": "float64",
    "y": "float64",
    "z": "float64",
    "orientation": "int64",
    "load_seq": "int64",
    "dim_x": "float64",
    "dim_y": "float64",
    "dim_z": "float64",
}


class _ConfigSchemaError(ValueError):
    """Raised when JSON parses successfully but does not match Planner's contract."""


def _execute_mes_v2_shadow_sidecar(**kwargs):
    """Lazy import keeps the default-off research sidecar out of Planner imports."""

    from src.loadagent.integrations.research.mes_v2_shadow import execute_mes_v2_shadow

    return execute_mes_v2_shadow(**kwargs)


def empty_placement_result() -> pd.DataFrame:
    """Return the canonical zero-row placement table used by Planner failures."""
    return pd.DataFrame(
        {column: pd.Series(dtype=_PLACEMENT_DTYPES[column]) for column in PLACEMENT_RESULT_COLUMNS}
    )


def _empty_unplaced_result() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "cargo_id": pd.Series(dtype="object"),
            "unplaced_reason": pd.Series(dtype="object"),
            "reason_code": pd.Series(dtype="object"),
        }
    )


def _normalize_unplaced_result(
    cargo_df: pd.DataFrame,
    records,
    placed_ids: set[str],
    default_reason: str,
) -> pd.DataFrame:
    normalized = []
    seen = set()
    if isinstance(records, list):
        for item in records:
            if not isinstance(item, dict) or not item.get("cargo_id"):
                continue
            row = dict(item)
            cargo_id = str(row["cargo_id"])
            if cargo_id in placed_ids or cargo_id in seen:
                continue
            row["cargo_id"] = cargo_id
            row.setdefault("unplaced_reason", default_reason)
            row.setdefault("reason_code", "")
            normalized.append(row)
            seen.add(cargo_id)
    if "cargo_id" in cargo_df:
        for cargo_id in cargo_df["cargo_id"].astype(str):
            if cargo_id in placed_ids or cargo_id in seen:
                continue
            normalized.append(
                {
                    "cargo_id": cargo_id,
                    "unplaced_reason": default_reason,
                    "reason_code": "",
                }
            )
            seen.add(cargo_id)
    if not normalized:
        return _empty_unplaced_result()
    result = pd.DataFrame(normalized)
    for column in ("cargo_id", "unplaced_reason", "reason_code"):
        if column not in result:
            result[column] = ""
    return result


def _aggregate_capacity_shortage(cargo_df: pd.DataFrame, vehicle_df: pd.DataFrame) -> bool:
    """Return True only for a provable scalar volume or weight shortage."""
    required_cargo = {"length_cm", "width_cm", "height_cm", "weight_kg"}
    required_vehicle = {"inner_length_cm", "inner_width_cm", "inner_height_cm", "max_weight_kg"}
    if not required_cargo.issubset(cargo_df) or not required_vehicle.issubset(vehicle_df):
        return False
    cargo_volume = (
        pd.to_numeric(cargo_df["length_cm"], errors="coerce")
        * pd.to_numeric(cargo_df["width_cm"], errors="coerce")
        * pd.to_numeric(cargo_df["height_cm"], errors="coerce")
    )
    vehicle_volume = (
        pd.to_numeric(vehicle_df["inner_length_cm"], errors="coerce")
        * pd.to_numeric(vehicle_df["inner_width_cm"], errors="coerce")
        * pd.to_numeric(vehicle_df["inner_height_cm"], errors="coerce")
    )
    cargo_weight = pd.to_numeric(cargo_df["weight_kg"], errors="coerce")
    vehicle_weight = pd.to_numeric(vehicle_df["max_weight_kg"], errors="coerce")
    if any(
        series.isna().any()
        for series in (cargo_volume, vehicle_volume, cargo_weight, vehicle_weight)
    ):
        return False
    return bool(
        cargo_volume.sum() > vehicle_volume.sum() or cargo_weight.sum() > vehicle_weight.sum()
    )


def _normalize_messages(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value]
    return [str(value)]


def _dedupe_messages(values) -> list[str]:
    return list(dict.fromkeys(_normalize_messages(values)))


def _safe_exception_message(exc: Exception) -> str:
    message = " ".join(str(exc).split()) or "no message"
    workspace = str(Path.cwd())
    if workspace:
        message = message.replace(workspace, "<workspace>")
    message = re.sub(r"[A-Za-z]:[\\/][^\s,;]+", "<path>", message)
    message = re.sub(r"(?i)(api[_-]?key|token|password)=([^\s,;]+)", r"\1=<redacted>", message)
    message = re.sub(r"(https?://[^\s?]+)\?[^\s]+", r"\1?<redacted>", message)
    return message[:200]


def _safe_post_check(cargo_df, vehicle_df, result_df, enabled, heavy_threshold=200.0):
    try:
        return run_all_checks(
            cargo_df,
            vehicle_df,
            result_df,
            enabled=enabled,
            heavy_threshold=heavy_threshold,
        ), None
    except Exception as exc:
        return [], exc


def _safe_score(candidate: dict, unplaced_count: int) -> dict:
    try:
        return score_candidate(candidate)
    except Exception as exc:
        return {
            "sort_key": (
                0,
                0,
                0,
                0.0,
                -unplaced_count,
                0.0,
                0.0,
                -1,
                0.0,
                0,
                -999999,
                float("-inf"),
                "",
            ),
            "fail_count": 1,
            "risk_count": 0,
            "score_failure": exc,
        }


def _collect_rule_messages(post_check: list[dict]) -> tuple[list[str], list[str]]:
    errors = []
    warnings = []
    for rule in post_check:
        rule_id = rule.get("rule_id", "unknown")
        if rule.get("status") == "fail":
            errors.append(f"rule_failed:{rule_id}")
        elif rule.get("status") in ("warn", "manual_review"):
            warnings.append(f"rule_warning:{rule_id}")
    return errors, warnings


def _normalize_metrics(value) -> dict | None:
    if value is None:
        return {}
    return dict(value) if isinstance(value, dict) else None


def _build_candidate_audit(
    raw_result: dict | None,
    *,
    solver_name: str,
    failure_stage: str = "",
    exception: Exception | None = None,
) -> dict:
    raw_result = raw_result if isinstance(raw_result, dict) else {}
    audit = {
        "failure_stage": failure_stage,
        "solver_name": solver_name,
        "exception_type": type(exception).__name__ if exception is not None else "",
        "exception_message": _safe_exception_message(exception) if exception is not None else "",
        "fallback_applied": bool(raw_result.get("fallback_applied", False)),
    }
    if raw_result.get("candidate_audit"):
        audit["solver_audit"] = raw_result["candidate_audit"]
    return audit


def _build_blocked_planning_result(
    cargo_df: pd.DataFrame | None,
    *,
    failure_stage: str,
    error_code: str,
    elapsed: float,
    exception: Exception | None = None,
    solver_name: str = "",
    warnings=None,
    audit_extra: dict | None = None,
) -> dict:
    safe_cargo = cargo_df if isinstance(cargo_df, pd.DataFrame) else pd.DataFrame()
    audit = {
        "failure_stage": failure_stage,
        "solver_name": solver_name,
        "exception_type": type(exception).__name__ if exception is not None else "",
        "exception_message": _safe_exception_message(exception) if exception is not None else "",
        "fallback_applied": False,
    }
    audit.update(audit_extra or {})
    return {
        "status": "blocked",
        "errors": [error_code],
        "warnings": _normalize_messages(warnings),
        "result_df": empty_placement_result(),
        "unplaced_df": _normalize_unplaced_result(safe_cargo, [], set(), error_code),
        "post_check": [],
        "metrics": {
            "solver": solver_name,
            "vehicle_count": 0,
            "item_count_placed": 0,
            "item_count_total": len(safe_cargo),
            "volume_utilization": 0.0,
            "weight_utilization": 0.0,
        },
        "candidate_audit": audit,
        "elapsed": round(elapsed, 3),
    }


def _load_config(config=None, config_path: str = "config.json") -> dict:
    if isinstance(config, dict):
        cfg = dict(config)
    else:
        path = Path(config or config_path)
        cfg = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(cfg, dict):
        raise _ConfigSchemaError("config root must be an object")
    if "algorithm" in cfg and not isinstance(cfg["algorithm"], dict):
        raise _ConfigSchemaError("algorithm config must be an object")
    regular_lane = cfg.get("regular_lane_patterns")
    if regular_lane is not None:
        if not isinstance(regular_lane, (bool, dict)):
            raise _ConfigSchemaError("regular_lane_patterns config must be a boolean or object")
        if isinstance(regular_lane, dict):
            enabled = regular_lane.get("enabled", False)
            if not isinstance(enabled, bool):
                raise _ConfigSchemaError("regular_lane_patterns.enabled must be a boolean")
            time_limit = regular_lane.get("time_limit_seconds", 15.0)
            if (
                isinstance(time_limit, bool)
                or not isinstance(time_limit, (int, float))
                or not math.isfinite(float(time_limit))
                or float(time_limit) <= 0
            ):
                raise _ConfigSchemaError(
                    "regular_lane_patterns.time_limit_seconds must be positive"
                )
    if "rules" in cfg:
        if not isinstance(cfg["rules"], dict):
            raise _ConfigSchemaError("rules config must be an object")
        heavy_threshold = cfg["rules"].get("heavy_threshold_kg", 200)
        if isinstance(heavy_threshold, bool):
            raise _ConfigSchemaError("rules.heavy_threshold_kg must be a positive number")
        try:
            heavy_threshold = float(heavy_threshold)
        except (TypeError, ValueError) as exc:
            raise _ConfigSchemaError("rules.heavy_threshold_kg must be a positive number") from exc
        if not math.isfinite(heavy_threshold) or heavy_threshold <= 0:
            raise _ConfigSchemaError("rules.heavy_threshold_kg must be a positive number")
    return cfg


def _solver_config(config: dict) -> dict:
    algo = config.get("algorithm", {})
    mode = algo.get("mode", config.get("algo_mode", "local"))
    mode_cfg = dict(algo.get(mode, {}))
    if "sorting_strategy" in config:
        mode_cfg.setdefault("sorting_strategy", config["sorting_strategy"])
    if "sorting" in mode_cfg:
        mode_cfg.setdefault("sorting_strategy", mode_cfg["sorting"])
    for key in (
        "packing_strategy",
        "protected_top_height_cm",
        "expanded_candidate_positions",
    ):
        if key in config:
            mode_cfg.setdefault(key, config[key])
    if "rules" in config:
        mode_cfg["rules"] = config["rules"]
        mode_cfg["rules_enabled"] = config["rules"].get("enabled")
        heavy_threshold_kg = float(config["rules"].get("heavy_threshold_kg", 200))
        mode_cfg["heavy_threshold"] = heavy_threshold_kg
        mode_cfg["heavy_threshold_kg"] = heavy_threshold_kg
    if "time_budget_seconds" in config:
        mode_cfg.setdefault("time_budget_seconds", config["time_budget_seconds"])
    if mode == "multi_start":
        mode_cfg.update(algo.get("multi_start", {}))
    return mode_cfg


def _build_failure_candidate(
    cargo_df: pd.DataFrame,
    vehicle_row: dict,
    cfg: dict,
    solver_cfg: dict,
    *,
    failure_stage: str,
    error: str,
    exception: Exception | None = None,
    raw_result: dict | None = None,
) -> dict:
    solver_name = cfg.get("algorithm", {}).get("mode", "local")
    audit = _build_candidate_audit(
        raw_result,
        solver_name=solver_name,
        failure_stage=failure_stage,
        exception=exception,
    )

    result_df = empty_placement_result()
    unplaced_df = _normalize_unplaced_result(
        cargo_df,
        (raw_result or {}).get("unplaced", []),
        placed_ids=set(),
        default_reason=error,
    )
    post_check = (raw_result or {}).get("post_check")
    if not isinstance(post_check, list):
        post_check, post_check_error = _safe_post_check(
            cargo_df,
            pd.DataFrame([vehicle_row]),
            result_df,
            solver_cfg.get("rules_enabled"),
            solver_cfg.get("heavy_threshold", 200.0),
        )
        if post_check_error is not None:
            audit["post_check_failure"] = {
                "exception_type": type(post_check_error).__name__,
                "exception_message": _safe_exception_message(post_check_error),
            }
    metrics = _normalize_metrics((raw_result or {}).get("metrics"))
    if metrics is None:
        metrics = {}
        audit["invalid_solver_metrics"] = True
    metrics.update(
        {
            "solver": metrics.get("solver", solver_name),
            "selected_vehicle_id": "",
            "vehicle_count": 0,
            "volume_utilization": 0.0,
            "weight_utilization": 0.0,
            "item_count_placed": 0,
            "item_count_total": len(cargo_df),
        }
    )
    score = _safe_score(
        {
            "result": [],
            "unplaced": unplaced_df.to_dict("records"),
            "metrics": metrics,
            "post_check": post_check,
        },
        len(unplaced_df),
    )
    if score.get("score_failure") is not None:
        scoring_error = score["score_failure"]
        audit["commercial_scoring_failure"] = {
            "exception_type": type(scoring_error).__name__,
            "exception_message": _safe_exception_message(scoring_error),
        }
    raw = dict(raw_result or {})
    raw.update(
        {
            "status": "blocked",
            "errors": [error],
            "warnings": _normalize_messages(raw.get("warnings")),
            "result": [],
            "unplaced": unplaced_df.to_dict("records"),
            "metrics": metrics,
            "post_check": post_check,
            "candidate_audit": audit,
        }
    )
    return {
        "raw": raw,
        "result_df": result_df,
        "unplaced_df": unplaced_df,
        "post_check": post_check,
        "metrics": metrics,
        "score": score["sort_key"],
        "fail_count": score["fail_count"],
        "warn_count": score["risk_count"],
        "blocked": True,
        "errors": [error],
        "warnings": _normalize_messages(raw.get("warnings")),
    }


def _run_vehicle_candidate(
    cargo_df: pd.DataFrame,
    vehicle_row: dict,
    cfg: dict,
    solver_cfg: dict,
    config_path: str,
) -> dict:
    try:
        adapter = AlgorithmAdapter(config_path=config_path)
        adapter.config = cfg
        adapter._solver_cache = None
        result = adapter.solve_with_fallback(cargo_df, vehicle_row, solver_cfg)
    except Exception as exc:
        return _build_failure_candidate(
            cargo_df,
            vehicle_row,
            cfg,
            solver_cfg,
            failure_stage="solver_execution",
            error="solver_execution_failed",
            exception=exc,
        )

    if not isinstance(result, dict):
        return _build_failure_candidate(
            cargo_df,
            vehicle_row,
            cfg,
            solver_cfg,
            failure_stage="solver_result",
            error="invalid_solver_result: expected dict",
        )
    solver_status = result.get("status", "ok")
    if solver_status in ("failed", "unavailable"):
        return _build_failure_candidate(
            cargo_df,
            vehicle_row,
            cfg,
            solver_cfg,
            failure_stage="solver_result",
            error="solver_result_failed",
            raw_result=result,
        )
    if solver_status not in ("ok", "partial", "needs_review", "blocked"):
        return _build_failure_candidate(
            cargo_df,
            vehicle_row,
            cfg,
            solver_cfg,
            failure_stage="solver_result",
            error=f"invalid_solver_result: unsupported status {solver_status}",
            raw_result=result,
        )
    result_records = result.get("result", [])
    if not isinstance(result_records, list):
        return _build_failure_candidate(
            cargo_df,
            vehicle_row,
            cfg,
            solver_cfg,
            failure_stage="solver_result",
            error="invalid_solver_result: result must be a list",
            raw_result=result,
        )
    result_df = pd.DataFrame(result_records) if result_records else empty_placement_result()
    missing_columns = [column for column in PLACEMENT_RESULT_COLUMNS if column not in result_df]
    if not result_df.empty and missing_columns:
        return _build_failure_candidate(
            cargo_df,
            vehicle_row,
            cfg,
            solver_cfg,
            failure_stage="solver_result",
            error="invalid_solver_result: missing placement columns " + ",".join(missing_columns),
            raw_result=result,
        )
    placed_ids = set(result_df["cargo_id"].astype(str)) if not result_df.empty else set()
    unplaced_df = _normalize_unplaced_result(
        cargo_df,
        result.get("unplaced", []),
        placed_ids,
        default_reason="solver_unplaced",
    )
    post_check = result.get("post_check")
    if post_check is None:
        post_check, post_check_error = _safe_post_check(
            cargo_df,
            pd.DataFrame([vehicle_row]),
            result_df,
            solver_cfg.get("rules_enabled"),
            solver_cfg.get("heavy_threshold", 200.0),
        )
        if post_check_error is not None:
            return _build_failure_candidate(
                cargo_df,
                vehicle_row,
                cfg,
                solver_cfg,
                failure_stage="rule_post_check",
                error="rule_post_check_failed",
                exception=post_check_error,
                raw_result=result,
            )
    elif not isinstance(post_check, list) or not all(isinstance(rule, dict) for rule in post_check):
        return _build_failure_candidate(
            cargo_df,
            vehicle_row,
            cfg,
            solver_cfg,
            failure_stage="rule_post_check",
            error="invalid_post_check_result",
            raw_result=result,
        )
    metrics = _normalize_metrics(result.get("metrics"))
    if metrics is None:
        return _build_failure_candidate(
            cargo_df,
            vehicle_row,
            cfg,
            solver_cfg,
            failure_stage="solver_result",
            error="invalid_solver_metrics",
            raw_result=result,
        )
    metrics["selected_vehicle_id"] = vehicle_row.get("vehicle_id") if not result_df.empty else ""
    metrics.setdefault("vehicle_count", 1 if not result_df.empty else 0)
    metrics.setdefault("item_count_placed", len(result_df))
    metrics.setdefault("item_count_total", len(cargo_df))
    score = _safe_score(
        {
            "result": result_df.to_dict("records"),
            "unplaced": unplaced_df.to_dict("records"),
            "metrics": metrics,
            "post_check": post_check,
        },
        len(unplaced_df),
    )
    if score.get("score_failure") is not None:
        return _build_failure_candidate(
            cargo_df,
            vehicle_row,
            cfg,
            solver_cfg,
            failure_stage="commercial_scoring",
            error="commercial_scoring_failed",
            exception=score["score_failure"],
            raw_result=result,
        )
    blocked = solver_status == "blocked" or (result_df.empty and len(cargo_df) > 0)
    errors = _normalize_messages(result.get("errors"))
    warnings = _normalize_messages(result.get("warnings"))
    rule_errors, rule_warnings = _collect_rule_messages(post_check)
    errors.extend(item for item in rule_errors if item not in errors)
    warnings.extend(item for item in rule_warnings if item not in warnings)
    if result_df.empty and len(cargo_df) > 0 and "no_cargo_placed" not in errors:
        errors.append("no_cargo_placed")
    result = dict(result)
    if result.get("time_budget_exhausted"):
        safe_incumbent = bool(result_records) and score["fail_count"] == 0
        result.update(
            {
                "result_is_incumbent": safe_incumbent,
                "completed_post_check": True,
                "safe_incumbent_found": safe_incumbent,
                "unchecked_incumbents_returned": 0,
            }
        )
        metrics["time_budget_exhausted"] = True
        metrics["safe_incumbent_found"] = safe_incumbent
    result["candidate_audit"] = _build_candidate_audit(
        result,
        solver_name=cfg.get("algorithm", {}).get("mode", "local"),
        failure_stage="solver_result" if result_df.empty and len(cargo_df) > 0 else "",
    )
    result["errors"] = errors
    result["warnings"] = warnings
    return {
        "raw": result,
        "result_df": result_df,
        "unplaced_df": unplaced_df,
        "post_check": post_check,
        "metrics": metrics,
        "score": score["sort_key"],
        "fail_count": score["fail_count"],
        "warn_count": score["risk_count"],
        "blocked": blocked,
        "errors": errors,
        "warnings": warnings,
        "solver_status": solver_status,
    }


def _run_regular_lane_patterns_candidate(
    cargo_df: pd.DataFrame,
    vehicle_rows: pd.DataFrame,
    solver_cfg: dict,
    *,
    time_limit_seconds: float,
) -> tuple[dict | None, dict]:
    audit = {
        "attempted": True,
        "selected": False,
        "fallback_applied": False,
        "reason": "",
        "solver_status": "",
    }
    try:
        from src.loadagent.domain.packing.regular_lane_pattern_packing import (
            solve_regular_lane_patterns,
        )

        raw_result = solve_regular_lane_patterns(
            cargo_df,
            vehicle_rows,
            time_limit_seconds=time_limit_seconds,
            heavy_threshold_kg=float(solver_cfg.get("heavy_threshold", 200.0)),
        )
    except Exception as exc:
        audit.update(
            {
                "fallback_applied": True,
                "reason": "regular_lane_patterns_execution_failed",
                "exception_type": type(exc).__name__,
                "exception_message": _safe_exception_message(exc),
            }
        )
        return None, audit

    if not isinstance(raw_result, dict):
        audit.update(
            {
                "fallback_applied": True,
                "reason": "invalid_regular_lane_patterns_result",
            }
        )
        return None, audit
    metrics = _normalize_metrics(raw_result.get("metrics"))
    if metrics is None:
        metrics = {}
    audit["solver_status"] = str(metrics.get("solver_status", metrics.get("cp_sat_status", "")))
    status = raw_result.get("status")
    if status not in ("ok", "partial"):
        audit.update(
            {
                "fallback_applied": True,
                "reason": str(raw_result.get("reason") or status or "not_solved"),
            }
        )
        return None, audit
    records = raw_result.get("result")
    if not isinstance(records, list):
        audit.update(
            {
                "fallback_applied": True,
                "reason": "invalid_regular_lane_patterns_placements",
            }
        )
        return None, audit
    result_df = pd.DataFrame(records) if records else empty_placement_result()
    missing = [column for column in PLACEMENT_RESULT_COLUMNS if column not in result_df]
    if result_df.empty or missing:
        audit.update(
            {
                "fallback_applied": True,
                "reason": "regular_lane_patterns_no_valid_placement",
            }
        )
        return None, audit
    input_ids = set(cargo_df["cargo_id"].astype(str))
    placed_ids = result_df["cargo_id"].astype(str)
    selected_ids = set(result_df["vehicle_id"].astype(str))
    available_ids = set(vehicle_rows["vehicle_id"].astype(str))
    if (
        placed_ids.duplicated().any()
        or not set(placed_ids).issubset(input_ids)
        or not selected_ids.issubset(available_ids)
    ):
        audit.update(
            {
                "fallback_applied": True,
                "reason": "regular_lane_patterns_identity_invalid",
            }
        )
        return None, audit
    unplaced_df = _normalize_unplaced_result(
        cargo_df,
        raw_result.get("unplaced", []),
        set(placed_ids),
        "regular_lane_pattern_capacity_exhausted",
    )
    if len(result_df) + len(unplaced_df) != len(cargo_df):
        audit.update(
            {
                "fallback_applied": True,
                "reason": "regular_lane_patterns_cargo_conservation_failed",
            }
        )
        return None, audit
    selected_vehicle_df = vehicle_rows[
        vehicle_rows["vehicle_id"].astype(str).isin(selected_ids)
    ].copy()
    post_check, post_check_error = _safe_post_check(
        cargo_df,
        selected_vehicle_df,
        result_df,
        solver_cfg.get("rules_enabled"),
        solver_cfg.get("heavy_threshold", 200.0),
    )
    if post_check_error is not None:
        audit.update(
            {
                "fallback_applied": True,
                "reason": "regular_lane_patterns_post_check_failed",
                "exception_type": type(post_check_error).__name__,
                "exception_message": _safe_exception_message(post_check_error),
            }
        )
        return None, audit
    r007_violations = next(
        (len(row.get("violations") or []) for row in post_check if row.get("rule_id") == "R007"),
        0,
    )
    rule_errors, rule_warnings = _collect_rule_messages(post_check)
    if rule_errors or r007_violations:
        audit.update(
            {
                "fallback_applied": True,
                "reason": (
                    "regular_lane_patterns_rule_failed"
                    if rule_errors
                    else "regular_lane_patterns_r007_advisory"
                ),
                "r007_violation_count": r007_violations,
            }
        )
        return None, audit

    total_vehicle_volume = (
        pd.to_numeric(selected_vehicle_df["inner_length_cm"], errors="coerce")
        * pd.to_numeric(selected_vehicle_df["inner_width_cm"], errors="coerce")
        * pd.to_numeric(selected_vehicle_df["inner_height_cm"], errors="coerce")
    ).sum()
    total_vehicle_weight = pd.to_numeric(
        selected_vehicle_df["max_weight_kg"],
        errors="coerce",
    ).sum()
    used_volume = (
        pd.to_numeric(result_df["dim_x"], errors="coerce")
        * pd.to_numeric(result_df["dim_y"], errors="coerce")
        * pd.to_numeric(result_df["dim_z"], errors="coerce")
    ).sum()
    placed_weight = pd.to_numeric(
        cargo_df[cargo_df["cargo_id"].astype(str).isin(set(placed_ids))]["weight_kg"],
        errors="coerce",
    ).sum()
    selected_id_list = sorted(selected_ids)
    metrics.update(
        {
            "solver": "regular_lane_patterns",
            "selected_vehicle_id": ",".join(selected_id_list),
            "selected_vehicle_ids": selected_id_list,
            "vehicle_count": len(selected_id_list),
            "item_count_placed": len(result_df),
            "item_count_total": len(cargo_df),
            "volume_utilization": (
                round(float(used_volume) / float(total_vehicle_volume), 4)
                if total_vehicle_volume
                else 0.0
            ),
            "weight_utilization": (
                round(float(placed_weight) / float(total_vehicle_weight), 4)
                if total_vehicle_weight
                else 0.0
            ),
            "r007_violation_count": r007_violations,
        }
    )
    if "fixed_cost" in selected_vehicle_df:
        costs = pd.to_numeric(
            selected_vehicle_df["fixed_cost"],
            errors="coerce",
        )
        if not costs.isna().any() and (costs >= 0).all():
            metrics["vehicle_cost"] = round(float(costs.sum()), 2)
    score = _safe_score(
        {
            "result": result_df.to_dict("records"),
            "unplaced": unplaced_df.to_dict("records"),
            "metrics": metrics,
            "post_check": post_check,
        },
        len(unplaced_df),
    )
    if score.get("score_failure") is not None:
        audit.update(
            {
                "fallback_applied": True,
                "reason": "regular_lane_patterns_scoring_failed",
            }
        )
        return None, audit
    audit.update(
        {
            "selected": True,
            "placed_count": len(result_df),
            "unplaced_count": len(unplaced_df),
            "selected_vehicle_ids": selected_id_list,
            "r007_violation_count": 0,
        }
    )
    raw = dict(raw_result)
    raw.update(
        {
            "post_check": post_check,
            "metrics": metrics,
            "candidate_audit": audit,
        }
    )
    return {
        "raw": raw,
        "result_df": result_df,
        "unplaced_df": unplaced_df,
        "post_check": post_check,
        "metrics": metrics,
        "score": score["sort_key"],
        "fail_count": score["fail_count"],
        "warn_count": score["risk_count"],
        "blocked": False,
        "errors": [],
        "warnings": rule_warnings,
    }, audit


def _run_multi_vehicle_chain_once(
    cargo_df: pd.DataFrame,
    vehicle_rows: pd.DataFrame,
    cfg: dict,
    solver_cfg: dict,
    config_path: str,
) -> dict:
    remaining = cargo_df.copy()
    result_parts = []
    unplaced_df = pd.DataFrame()
    selected_vehicles = []
    vehicle_audits = []
    chain_errors = []
    chain_warnings = []
    last_unplaced_by_id: dict[str, dict] = {}

    for _, row in vehicle_rows.iterrows():
        if remaining.empty:
            break
        vehicle_row = row.to_dict()
        candidate = _run_vehicle_candidate(
            remaining,
            vehicle_row,
            cfg,
            solver_cfg,
            config_path,
        )
        chain_errors.extend(candidate.get("errors", []))
        chain_warnings.extend(candidate.get("warnings", []))
        result_df = candidate["result_df"]
        for record in candidate.get("unplaced_df", pd.DataFrame()).to_dict("records"):
            cargo_id = str(record.get("cargo_id") or "")
            if cargo_id:
                last_unplaced_by_id[cargo_id] = dict(record)
        if result_df.empty:
            audit = {
                "vehicle_id": vehicle_row.get("vehicle_id"),
                "placed": 0,
                "unplaced": len(remaining),
                "selected": False,
            }
            if candidate.get("raw", {}).get("candidate_audit"):
                audit["failure"] = candidate["raw"]["candidate_audit"]
            vehicle_audits.append(audit)
            continue

        result_parts.append(result_df)
        selected_vehicles.append(vehicle_row)
        placed_ids = set(result_df["cargo_id"].astype(str))
        for cargo_id in placed_ids:
            last_unplaced_by_id.pop(cargo_id, None)
        remaining = remaining[~remaining["cargo_id"].astype(str).isin(placed_ids)].reset_index(
            drop=True
        )
        vehicle_audits.append(
            {
                "vehicle_id": vehicle_row.get("vehicle_id"),
                "placed": len(result_df),
                "unplaced": len(remaining),
                "selected": True,
            }
        )

    combined_result = (
        pd.concat(result_parts, ignore_index=True) if result_parts else empty_placement_result()
    )
    combined_ids = (
        set(combined_result["cargo_id"].astype(str)) if not combined_result.empty else set()
    )
    default_unplaced_reason = (
        "no_vehicle_capacity"
        if _aggregate_capacity_shortage(cargo_df, vehicle_rows)
        else "algorithm_not_solved"
    )
    unplaced_df = _normalize_unplaced_result(
        cargo_df,
        [
            last_unplaced_by_id[cargo_id]
            for cargo_id in cargo_df["cargo_id"].astype(str)
            if cargo_id in last_unplaced_by_id
        ],
        combined_ids,
        default_unplaced_reason,
    )

    selected_vehicle_df = (
        pd.DataFrame(selected_vehicles) if selected_vehicles else vehicle_rows.head(0)
    )
    post_check, post_check_error = _safe_post_check(
        cargo_df,
        selected_vehicle_df if not selected_vehicle_df.empty else vehicle_rows.head(1),
        combined_result,
        solver_cfg.get("rules_enabled"),
        solver_cfg.get("heavy_threshold", 200.0),
    )
    if post_check_error is not None:
        return _build_failure_candidate(
            cargo_df,
            vehicle_rows.head(1).iloc[0].to_dict(),
            cfg,
            solver_cfg,
            failure_stage="rule_post_check",
            error="rule_post_check_failed",
            exception=post_check_error,
        )
    total_vehicle_volume = 0.0
    total_vehicle_weight = 0.0
    for vehicle in selected_vehicles:
        total_vehicle_volume += (
            float(vehicle.get("inner_length_cm", 0))
            * float(vehicle.get("inner_width_cm", 0))
            * float(vehicle.get("inner_height_cm", 0))
        )
        total_vehicle_weight += float(vehicle.get("max_weight_kg", 0))
    used_volume = 0.0
    if not combined_result.empty:
        used_volume = (
            pd.to_numeric(combined_result.get("dim_x", 0), errors="coerce").fillna(0)
            * pd.to_numeric(combined_result.get("dim_y", 0), errors="coerce").fillna(0)
            * pd.to_numeric(combined_result.get("dim_z", 0), errors="coerce").fillna(0)
        ).sum()
    cargo_weight = 0.0
    if not combined_result.empty and "cargo_id" in cargo_df:
        placed_ids = set(combined_result["cargo_id"].astype(str))
        cargo_weight = (
            pd.to_numeric(
                cargo_df[cargo_df["cargo_id"].astype(str).isin(placed_ids)].get("weight_kg", 0),
                errors="coerce",
            )
            .fillna(0)
            .sum()
        )

    selected_costs = []
    for vehicle in selected_vehicles:
        raw_cost = vehicle.get("fixed_cost")
        try:
            cost = float(raw_cost)
        except (TypeError, ValueError):
            selected_costs = []
            break
        if not math.isfinite(cost) or cost < 0:
            selected_costs = []
            break
        selected_costs.append(cost)

    metrics = {
        "solver": cfg.get("algorithm", {}).get("mode", "local"),
        "vehicle_count": len(selected_vehicles),
        "selected_vehicle_id": ",".join(str(v.get("vehicle_id", "")) for v in selected_vehicles),
        "volume_utilization": round(float(used_volume) / total_vehicle_volume, 4)
        if total_vehicle_volume
        else 0.0,
        "weight_utilization": round(float(cargo_weight) / total_vehicle_weight, 4)
        if total_vehicle_weight
        else 0.0,
        "item_count_placed": len(combined_result),
        "item_count_total": len(cargo_df),
        "vehicle_candidate_count": len(vehicle_rows),
    }
    if selected_vehicles and len(selected_costs) == len(selected_vehicles):
        metrics["vehicle_cost"] = round(sum(selected_costs), 2)
    score = _safe_score(
        {
            "result": combined_result.to_dict("records"),
            "unplaced": unplaced_df.to_dict("records"),
            "metrics": metrics,
            "post_check": post_check,
        },
        len(unplaced_df),
    )
    if score.get("score_failure") is not None:
        return _build_failure_candidate(
            cargo_df,
            vehicle_rows.head(1).iloc[0].to_dict(),
            cfg,
            solver_cfg,
            failure_stage="commercial_scoring",
            error="commercial_scoring_failed",
            exception=score["score_failure"],
        )
    rule_errors, rule_warnings = _collect_rule_messages(post_check)
    errors = _dedupe_messages(chain_errors + rule_errors)
    if combined_result.empty and not errors:
        errors = ["no_cargo_placed"]
    return {
        "raw": {"candidate_audit": vehicle_audits},
        "result_df": combined_result,
        "unplaced_df": unplaced_df,
        "post_check": post_check,
        "metrics": metrics,
        "score": score["sort_key"],
        "fail_count": score["fail_count"],
        "warn_count": score["risk_count"],
        "blocked": combined_result.empty and len(cargo_df) > 0,
        "errors": errors,
        "warnings": _dedupe_messages(chain_warnings + rule_warnings),
    }


def _chain_rank(candidate: dict) -> tuple:
    """Rank bounded chain attempts by safety, fulfillment, and fleet size."""
    metrics = candidate.get("metrics") or {}
    result_df = candidate.get("result_df")
    unplaced_df = candidate.get("unplaced_df")
    placed_count = len(result_df) if isinstance(result_df, pd.DataFrame) else 0
    unplaced_count = len(unplaced_df) if isinstance(unplaced_df, pd.DataFrame) else 10**9
    fail_count = int(candidate.get("fail_count", 1) or 0)
    vehicle_count = int(metrics.get("vehicle_count", 10**9) or 0)
    vehicle_cost = float(metrics["vehicle_cost"]) if "vehicle_cost" in metrics else math.inf
    return (
        fail_count,
        0 if unplaced_count == 0 else 1,
        unplaced_count,
        -placed_count,
        vehicle_cost,
        vehicle_count,
        -float(metrics.get("volume_utilization", 0.0) or 0.0),
    )


def _run_multi_vehicle_chain(
    cargo_df: pd.DataFrame,
    vehicle_rows: pd.DataFrame,
    cfg: dict,
    solver_cfg: dict,
    config_path: str,
) -> dict:
    """Run the chain and one bounded whole-fleet order replan for large batches."""
    primary = _run_multi_vehicle_chain_once(
        cargo_df,
        vehicle_rows,
        cfg,
        solver_cfg,
        config_path,
    )
    if (
        len(cargo_df) < 500
        or not cfg.get("greedy_multi_vehicle_chain", False)
        or cfg.get("global_replan") is False
        or vehicle_rows.empty
    ):
        return primary

    try:
        max_attempts = int(cfg.get("global_replan_max_attempts", 1) or 0)
    except (TypeError, ValueError):
        max_attempts = 1
    if max_attempts <= 0:
        return primary

    attempts = [
        {
            "strategy": "primary",
            "vehicle_ids": [str(value) for value in vehicle_rows["vehicle_id"].tolist()],
            "placed_count": len(primary.get("result_df", pd.DataFrame())),
            "selected": True,
        }
    ]
    best = primary
    seen_orders = {tuple(str(value) for value in vehicle_rows["vehicle_id"].tolist())}
    strategies = cfg.get("global_replan_order_strategies", ["large_first"])
    if isinstance(strategies, str):
        strategies = [strategies]
    if not isinstance(strategies, (list, tuple)):
        strategies = ["large_first"]
    for strategy in list(strategies)[:max_attempts]:
        try:
            ordered = order_vehicles(vehicle_rows, str(strategy), cargo_df=cargo_df)
        except (TypeError, ValueError):
            continue
        order = tuple(str(value) for value in ordered["vehicle_id"].tolist())
        if order in seen_orders:
            continue
        seen_orders.add(order)
        trial_cfg = dict(cfg)
        trial_cfg["global_replan"] = False
        trial = _run_multi_vehicle_chain_once(
            cargo_df,
            ordered,
            trial_cfg,
            solver_cfg,
            config_path,
        )
        trial_placed = len(trial.get("result_df", pd.DataFrame()))
        selected = _chain_rank(trial) < _chain_rank(best)
        if selected:
            for attempt in attempts:
                attempt["selected"] = False
        attempts.append(
            {
                "strategy": str(strategy),
                "vehicle_ids": list(order),
                "placed_count": trial_placed,
                "selected": selected,
            }
        )
        if selected:
            best = trial

    best_metrics = dict(best.get("metrics") or {})
    best_metrics.update(
        {
            "global_replan": best is not primary,
            "global_replan_attempt_count": len(attempts) - 1,
        }
    )
    best["metrics"] = best_metrics
    raw = dict(best.get("raw") or {})
    raw_audit = raw.get("candidate_audit")
    if isinstance(raw_audit, dict):
        vehicle_steps = raw_audit.get("vehicle_steps", [])
    elif isinstance(raw_audit, list):
        vehicle_steps = raw_audit
    else:
        vehicle_steps = []
    raw["candidate_audit"] = {
        "search_method": "bounded_global_vehicle_replan",
        "attempts": attempts,
        "vehicle_steps": vehicle_steps,
    }
    best["raw"] = raw
    return best


def run_planning(
    cargo_path: str,
    vehicle_path: str,
    config=None,
    config_path: str = "config.json",
    rules_enabled: list[str] | None = None,
) -> dict:
    """Run the core deterministic planning flow and return structured results."""
    t0 = time.time()
    errors = []
    warnings = []
    try:
        cfg = _load_config(config, config_path=config_path)
    except _ConfigSchemaError as exc:
        return _build_blocked_planning_result(
            None,
            failure_stage="config_load",
            error_code="invalid_config_schema",
            elapsed=time.time() - t0,
            exception=exc,
        )
    except Exception as exc:
        return _build_blocked_planning_result(
            None,
            failure_stage="config_load",
            error_code="config_load_failed",
            elapsed=time.time() - t0,
            exception=exc,
        )

    try:
        cargo_df = pd.read_csv(cargo_path, encoding="utf-8-sig")
        vehicle_df = pd.read_csv(vehicle_path, encoding="utf-8-sig")
    except Exception as exc:
        return _build_blocked_planning_result(
            None,
            failure_stage="data_load",
            error_code="data_load_failed",
            elapsed=time.time() - t0,
            exception=exc,
        )

    if cargo_df.empty or vehicle_df.empty:
        return _build_blocked_planning_result(
            cargo_df,
            failure_stage="data_validation",
            error_code="cargo_or_vehicle_empty",
            elapsed=time.time() - t0,
        )

    validation_errors = validate_planner_inputs(cargo_df, vehicle_df)
    if validation_errors:
        return _build_blocked_planning_result(
            cargo_df,
            failure_stage="data_validation",
            error_code="input_validation_failed",
            elapsed=time.time() - t0,
            audit_extra={"validation_errors": validation_errors},
        )

    algo_cfg = cfg.setdefault("algorithm", {})
    if "mode" not in algo_cfg and cfg.get("algo_mode"):
        algo_cfg["mode"] = cfg["algo_mode"]
    mode = algo_cfg.get("mode", "local")
    vehicle_strategy = cfg.get("vehicle_strategy", "large_first")
    try:
        ordered_vehicles = order_vehicles(vehicle_df, vehicle_strategy, cargo_df=cargo_df)
        solver_cfg = _solver_config(cfg)
    except Exception as exc:
        return _build_blocked_planning_result(
            cargo_df,
            failure_stage="vehicle_ordering",
            error_code="vehicle_ordering_failed",
            elapsed=time.time() - t0,
            exception=exc,
            solver_name=mode,
        )
    if rules_enabled is not None:
        solver_cfg["rules_enabled"] = rules_enabled

    vehicle_search_value = cfg.get("vehicle_search", True)
    if not isinstance(vehicle_search_value, (bool, dict)):
        return _build_blocked_planning_result(
            cargo_df,
            failure_stage="config_load",
            error_code="invalid_vehicle_search_config",
            elapsed=time.time() - t0,
            solver_name=mode,
        )
    if cfg.get("multi_vehicle_search", False) and vehicle_search_value is False:
        return _build_blocked_planning_result(
            cargo_df,
            failure_stage="config_load",
            error_code="vehicle_search_config_conflict",
            elapsed=time.time() - t0,
            solver_name=mode,
        )
    vehicle_search_enabled = vehicle_search_value is not False
    greedy_multi_vehicle_chain = cfg.get("greedy_multi_vehicle_chain", False)
    if not isinstance(greedy_multi_vehicle_chain, bool):
        return _build_blocked_planning_result(
            cargo_df,
            failure_stage="config_load",
            error_code="invalid_greedy_multi_vehicle_chain",
            elapsed=time.time() - t0,
            solver_name=mode,
        )
    if greedy_multi_vehicle_chain and cfg.get("multi_vehicle_search", False):
        return _build_blocked_planning_result(
            cargo_df,
            failure_stage="config_load",
            error_code="vehicle_search_config_conflict",
            elapsed=time.time() - t0,
            solver_name=mode,
        )
    vehicle_search_cfg = vehicle_search_value if isinstance(vehicle_search_value, dict) else {}
    beam_width = vehicle_search_cfg.get("beam_width", 3)
    max_vehicles = vehicle_search_cfg.get("max_vehicles", len(ordered_vehicles))
    if isinstance(beam_width, bool) or not isinstance(beam_width, int) or beam_width < 1:
        return _build_blocked_planning_result(
            cargo_df,
            failure_stage="config_load",
            error_code="invalid_beam_width",
            elapsed=time.time() - t0,
            solver_name=mode,
        )
    if isinstance(max_vehicles, bool) or not isinstance(max_vehicles, int) or max_vehicles < 1:
        return _build_blocked_planning_result(
            cargo_df,
            failure_stage="config_load",
            error_code="invalid_max_vehicles",
            elapsed=time.time() - t0,
            solver_name=mode,
        )
    candidate_rows = ordered_vehicles if vehicle_search_enabled else ordered_vehicles.head(1)
    if candidate_rows.empty:
        return _build_blocked_planning_result(
            cargo_df,
            failure_stage="vehicle_ordering",
            error_code="no_vehicle_candidate",
            elapsed=time.time() - t0,
            solver_name=mode,
        )
    search_status = "ok"
    search_errors = []
    search_warnings = []
    regular_lane_value = cfg.get("regular_lane_patterns", False)
    regular_lane_cfg = regular_lane_value if isinstance(regular_lane_value, dict) else {}
    regular_lane_enabled = regular_lane_value is True or regular_lane_cfg.get("enabled") is True
    regular_lane_audit = None
    regular_lane_candidate = None
    if regular_lane_enabled:
        regular_lane_candidate, regular_lane_audit = _run_regular_lane_patterns_candidate(
            cargo_df,
            candidate_rows,
            solver_cfg,
            time_limit_seconds=float(regular_lane_cfg.get("time_limit_seconds", 15.0)),
        )

    if regular_lane_candidate is not None:
        regular_lane_candidate["metrics"].update(
            {
                "vehicle_search_method": "regular_lane_patterns_whole_fleet",
                "vehicle_candidate_count": len(candidate_rows),
            }
        )
        vehicle_candidates = [regular_lane_candidate]
    elif greedy_multi_vehicle_chain:
        try:
            greedy_candidate = _run_multi_vehicle_chain(
                cargo_df,
                candidate_rows,
                cfg,
                solver_cfg,
                config_path,
            )
        except Exception as exc:
            return _build_blocked_planning_result(
                cargo_df,
                failure_stage="vehicle_search",
                error_code="greedy_multi_vehicle_chain_failed",
                elapsed=time.time() - t0,
                exception=exc,
                solver_name=mode,
            )
        greedy_candidate["metrics"].update(
            {
                "vehicle_search_method": "greedy_multi_vehicle_chain",
                "vehicle_candidate_count": len(candidate_rows),
            }
        )
        chain_audit = greedy_candidate["raw"].get("candidate_audit", [])
        if (
            isinstance(chain_audit, dict)
            and chain_audit.get("search_method") == "bounded_global_vehicle_replan"
        ):
            greedy_candidate["raw"]["candidate_audit"] = {
                "search_method": "greedy_multi_vehicle_chain",
                "vehicle_steps": chain_audit.get("vehicle_steps", []),
                "global_replan_attempts": chain_audit.get("attempts", []),
            }
        else:
            greedy_candidate["raw"]["candidate_audit"] = {
                "search_method": "greedy_multi_vehicle_chain",
                "vehicle_steps": chain_audit,
            }
        vehicle_candidates = [greedy_candidate]
    elif cfg.get("multi_vehicle_search", False):
        try:
            search = search_vehicle_combinations(
                candidate_rows,
                lambda rows: _run_multi_vehicle_chain(cargo_df, rows, cfg, solver_cfg, config_path),
                beam_width=beam_width,
                max_vehicles=max_vehicles,
            )
        except Exception as exc:
            return _build_blocked_planning_result(
                cargo_df,
                failure_stage="vehicle_search",
                error_code="vehicle_search_failed",
                elapsed=time.time() - t0,
                exception=exc,
                solver_name=mode,
            )
        if not isinstance(search, dict):
            return _build_blocked_planning_result(
                cargo_df,
                failure_stage="vehicle_search",
                error_code="invalid_vehicle_search_result",
                elapsed=time.time() - t0,
                solver_name=mode,
            )
        required_search_fields = {
            "status",
            "best",
            "audit",
            "combination_count",
            "errors",
            "warnings",
        }
        if not required_search_fields.issubset(search):
            return _build_blocked_planning_result(
                cargo_df,
                failure_stage="vehicle_search",
                error_code="invalid_vehicle_search_result",
                elapsed=time.time() - t0,
                solver_name=mode,
            )
        if search["best"] is not None and (
            not isinstance(search["best"], dict)
            or not {"metrics", "raw", "score", "result_df", "unplaced_df"}.issubset(search["best"])
        ):
            return _build_blocked_planning_result(
                cargo_df,
                failure_stage="vehicle_search",
                error_code="invalid_vehicle_search_result",
                elapsed=time.time() - t0,
                solver_name=mode,
            )
        search_status = search["status"]
        search_errors = _normalize_messages(search.get("errors"))
        search_warnings = _normalize_messages(search.get("warnings"))
        if search["status"] == "blocked" and search["best"] is None:
            return _build_blocked_planning_result(
                cargo_df,
                failure_stage="vehicle_search",
                error_code="vehicle_search_failed",
                elapsed=time.time() - t0,
                solver_name=mode,
                warnings=search_warnings,
                audit_extra={"vehicle_combination_audit": search.get("audit", [])},
            )
        best = search["best"]
        best["metrics"].update(
            {
                "vehicle_search_method": "beam",
                "beam_width": beam_width,
                "vehicle_candidate_count": len(candidate_rows),
                "vehicle_combination_count": search["combination_count"],
            }
        )
        best["raw"]["candidate_audit"] = {
            "vehicle_steps": best["raw"].get("candidate_audit", []),
            "vehicle_combination_audit": search["audit"],
        }
        vehicle_candidates = [best]
    else:
        vehicle_candidates = []
        for _, row in candidate_rows.iterrows():
            cand = _run_vehicle_candidate(
                cargo_df,
                row.to_dict(),
                cfg,
                solver_cfg,
                config_path,
            )
            vehicle_candidates.append(cand)
            # min_feasible_first 下：找到"全部装下"的车即最优解，提前终止
            score = cand.get("score")
            if isinstance(score, dict) and score.get("complete"):
                break
    if not vehicle_candidates:
        return _build_blocked_planning_result(
            cargo_df,
            failure_stage="vehicle_ordering",
            error_code="no_vehicle_candidate",
            elapsed=time.time() - t0,
            solver_name=mode,
        )
    best = max(vehicle_candidates, key=lambda item: item["score"])
    if regular_lane_audit is not None:
        raw = dict(best.get("raw") or {})
        fallback_audit = raw.get("candidate_audit")
        raw["candidate_audit"] = {
            "regular_lane_patterns": regular_lane_audit,
        }
        if regular_lane_candidate is None:
            raw["candidate_audit"]["fallback_candidate_audit"] = fallback_audit
        best["raw"] = raw
    result = best["raw"]
    result_df = best["result_df"]
    unplaced_df = best["unplaced_df"]
    post_check = best["post_check"]

    sequence_error = None
    sequence_applied = False
    if (
        not result_df.empty
        and search_status != "blocked"
        and not best.get("blocked")
        and best.get("fail_count", 0) == 0
    ):
        try:
            result_df = assign_physical_load_sequence(result_df)
            sequence_applied = True
        except (TypeError, ValueError) as exc:
            sequence_error = exc

    layout_audit = None
    refinement = cfg.get("layout_refinement")
    if isinstance(refinement, dict) and refinement.get("enabled") is True:
        if result.get("time_budget_exhausted") or best["metrics"].get("time_budget_exhausted"):
            layout_audit = {"status": "skipped", "reason": "solver_time_budget_exhausted"}
        elif sequence_applied and not best.get("blocked"):
            refined_df, refined_checks, layout_audit = refine_unreleased_layout(
                cargo_df,
                vehicle_df,
                result_df,
                front_clearance_cm=refinement.get("front_clearance_cm", 0.0),
                heavy_threshold=solver_cfg.get("heavy_threshold", 200.0),
                policy=refinement.get("policy", POLICY),
                original_checks=post_check,
            )
            if refinement.get("policy")==BALANCE_BOTH_POLICY and layout_audit["status"]=="rejected":
                refined_df, refined_checks, layout_audit = refine_unreleased_layout(
                    cargo_df, vehicle_df, result_df, policy=BALANCE_POLICY, original_checks=post_check,
                    front_clearance_cm=refinement.get("front_clearance_cm",0.0),
                    heavy_threshold=solver_cfg.get("heavy_threshold",200.0),
                )
            if layout_audit["status"] == "accepted":
                result_df, post_check = refined_df, refined_checks
        else:
            layout_audit = {"status": "skipped", "reason": "plan_not_validated"}

    fail_count = best["fail_count"]
    warn_count = best["warn_count"]
    candidate_errors = _normalize_messages(best.get("errors"))
    candidate_warnings = _normalize_messages(best.get("warnings"))
    errors = list(candidate_errors)
    if layout_audit and layout_audit.get("policy") in {BALANCE_POLICY,BALANCE_BOTH_POLICY} and layout_audit["status"] == "accepted":
        _, current_rule_warnings = _collect_rule_messages(post_check)
        candidate_warnings = [item for item in candidate_warnings if not item.startswith("rule_warning:")]
        candidate_warnings.extend(current_rule_warnings)
        warn_count = len(current_rule_warnings)
    warnings = list(candidate_warnings)
    if search_status == "blocked":
        status = "blocked"
        errors = search_errors + [item for item in candidate_errors if item not in search_errors]
        warnings = search_warnings + [
            item for item in candidate_warnings if item not in search_warnings
        ]
    elif best.get("blocked") or result_df.empty:
        status = "blocked"
        errors = candidate_errors or ["no_cargo_placed"]
        warnings = candidate_warnings
    elif fail_count:
        status = "blocked"
    elif warn_count:
        status = "needs_review"
    elif len(unplaced_df):
        status = "partial"
    else:
        status = "ok"
    if sequence_error is not None:
        status = "blocked"
        errors.append("physical_loading_sequence_failed")

    status_rank = {"ok": 0, "partial": 1, "needs_review": 2, "blocked": 3}
    solver_status = best.get("solver_status", "ok")
    if status_rank.get(solver_status, 0) > status_rank[status]:
        status = solver_status

    metrics = dict(best["metrics"])
    if layout_audit is not None:
        metrics["layout_refinement"] = layout_audit
    metrics.setdefault("solver", mode)
    metrics.setdefault("vehicle_candidate_count", len(vehicle_candidates))
    metrics["load_sequence_policy"] = (
        LOAD_SEQUENCE_POLICY
        if sequence_applied
        else "failed"
        if sequence_error is not None
        else "not_applicable"
    )
    official_result = {
        "status": status,
        "errors": errors,
        "warnings": warnings,
        "result_df": result_df,
        "unplaced_df": unplaced_df,
        "post_check": post_check,
        "metrics": metrics,
        "candidate_audit": result.get("candidate_audit", []),
        "elapsed": round(time.time() - t0, 3),
    }
    time_budget_exhausted = bool(
        result.get("time_budget_exhausted") or metrics.get("time_budget_exhausted")
    )
    if time_budget_exhausted:
        official_result.update(
            {
                "time_budget_exhausted": True,
                "result_is_incumbent": bool(result.get("result_is_incumbent")),
                "completed_post_check": bool(result.get("completed_post_check")),
                "safe_incumbent_found": bool(result.get("safe_incumbent_found")),
                "unchecked_incumbents_returned": int(
                    result.get("unchecked_incumbents_returned") or 0
                ),
            }
        )
    shadow_config = cfg.get("mes_v2_shadow")
    if isinstance(shadow_config, dict) and shadow_config.get("enabled") is True:
        try:
            _execute_mes_v2_shadow_sidecar(
                cargo_df=cargo_df,
                vehicle_df=vehicle_df,
                official_result=official_result,
                config=cfg,
            )
        except Exception as exc:
            print(
                f"MES_V2_SHADOW_INTERNAL_ERROR:{type(exc).__name__}",
                flush=True,
            )
    return official_result
