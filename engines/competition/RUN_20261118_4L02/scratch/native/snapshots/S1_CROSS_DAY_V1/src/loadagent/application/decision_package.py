"""LoadAgent 商业原型统一决策包。

该模块只校验、收敛和包装既有 Planner/Solver/RuleEngine 结果，不生成新坐标。
"""

from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import math
import re
from typing import Any

import pandas as pd

from src.loadagent.application.operational_decision import build_operational_decision
from src.loadagent.domain.packing.loading_sequence import assign_physical_load_sequence
from src.loadagent.domain.rules.rule_engine import run_all_checks
from src.loadagent.exports.rule_risk_report import (
    HARD_RULE_IDS,
    RULE_CATALOG,
    build_rule_risk_report,
    summarize_rule_risks,
)


CONTRACT_VERSION = "commercial-prototype-v1"
PLACEMENT_COLUMNS = [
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
RECOVERY_ACTION_CODES = {
    "ADD_SAME_VEHICLE",
    "UPGRADE_VEHICLE",
    "ADD_LARGER_VEHICLE",
    "SPLIT_BATCH",
    "ADJUST_UNLOAD_BATCH",
    "CORRECT_CARGO_DATA",
    "MANUAL_REVIEW",
    "RETRY_PLANNER",
}
_SECRET_KEY_PARTS = ("api_key", "token", "password", "secret")
_SAFETY_NO_PLAN_CODES = {
    "all_candidates_rejected_by_safety_rules",
    "no_capacity_feasible_fleet",
    "no_available_valid_vehicle",
    "no_available_vehicle",
    "no_cargo_placed",
}
_SYSTEM_FAILURE_CODES = {
    "planner_execution_failed",
    "planner_call_timeout",
    "planner_worker_failed",
    "no_safe_plan_within_time_budget",
    "application_execution_failed",
    "daily_vehicle_execution_failed",
    "invalid_candidate_cargo_trajectory",
    "physical_loading_sequence_failed",
}

_UNPLACED_ACTIONS = {
    "vehicle_dimension_impossible": (
        "ADD_LARGER_VEHICLE",
        "换用内尺寸能够容纳该货物的更大车辆；无法换车时拆批。",
    ),
    "vehicle_weight_limit": (
        "UPGRADE_VEHICLE",
        "换用额定载重更高的车辆，或拆分当前批次。",
    ),
    "vehicle_capacity_exhausted": (
        "ADD_SAME_VEHICLE",
        "增加同类可用车辆承接未装货物。",
    ),
    "no_vehicle_capacity": (
        "ADD_SAME_VEHICLE",
        "增加可用车辆或拆分为后续车次。",
    ),
    "floor_only_constraint": (
        "SPLIT_BATCH",
        "为必须落地的货物保留底层空间，必要时拆批。",
    ),
    "protected_top_constraint": (
        "SPLIT_BATCH",
        "保持禁压约束并拆批，禁止自动修改货物承压属性。",
    ),
    "composite_support_missing": (
        "MANUAL_REVIEW",
        "人工复核支撑条件；不能确认安全时拆批。",
    ),
    "ordering_fit_loss": (
        "MANUAL_REVIEW",
        "复核装载顺序和连续空间，不能假定简单重排必然可行。",
    ),
    "protected_top_reservation": (
        "RETRY_PLANNER",
        "Retry after protected cargo placement; this rejection is not proof of physical infeasibility.",
    ),
    "no_single_space_fit": (
        "RETRY_PLANNER",
        "当前候选搜索未找到可行位置；先重试/重排，独立物理可行性校验失败后再建议加车或拆分批次。",
    ),
    "regular_lane_pattern_search_not_proven": (
        "RETRY_PLANNER",
        "当前时限内已返回安全可行方案，但尚未证明最优；增加求解预算或复核运力后重试。",
    ),
    "regular_lane_pattern_lane_length_shortfall": (
        "ADD_LARGER_VEHICLE",
        "安全层型的最小总车道长度超过当前车队可用长度；增加经3D复核可行的车辆或拆分批次。",
    ),
    "regular_lane_pattern_capacity_and_search_gap": (
        "ADD_LARGER_VEHICLE",
        "当前车队存在已证明的安全层型长度缺口，同时限时搜索尚未证明最优；先补充经核实的运力，再重新执行3D求解。",
    ),
    "candidate_exhausted_collision": (
        "RETRY_PLANNER",
        "重新规划冲突货物；仍失败时转人工复核。",
    ),
    "candidate_exhausted_support": (
        "MANUAL_REVIEW",
        "复核支撑条件并调整批次，不修改原始货物属性。",
    ),
    "hard_rule_recovery": (
        "SPLIT_BATCH",
        "该货物已从不安全坐标中移出，请由后续安全车次承接。",
    ),
    "geometry_validation_recovery": (
        "RETRY_PLANNER",
        "该货物坐标未通过尺寸、边界或重叠校验，已从可执行方案移出；请重新规划。",
    ),
    "input_validation_failed": (
        "CORRECT_CARGO_DATA",
        "修正输入字段或标识后重新规划。",
    ),
    "cargo_trajectory_invalid": (
        "RETRY_PLANNER",
        "输出货物轨迹不守恒，禁止执行并重新运行 Planner。",
    ),
    "planner_failure": (
        "RETRY_PLANNER",
        "Planner 未生成可信结果，请重试；重复失败时人工复核。",
    ),
    "unknown": (
        "MANUAL_REVIEW",
        "当前原因不能确定分类，必须人工复核。",
    ),
}


_JSON_SAFE_MAX_DEPTH = 100
_CIRCULAR_REFERENCE_MARKER = "<circular-reference>"


def json_safe(value: Any, *, _depth: int = 0, _seen: set[int] | None = None) -> Any:
    """递归转换为严格 JSON 值；非有限数转换为 None。

    深度超过 :data:`_JSON_SAFE_MAX_DEPTH` 时降级为字符串（避免 RecursionError），
    容器自引用时输出 :data:`_CIRCULAR_REFERENCE_MARKER`（保证可序列化）。
    """
    if _depth > _JSON_SAFE_MAX_DEPTH:
        return str(value)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, pd.DataFrame):
        return _records(value)
    if isinstance(value, dict):
        seen = _seen if _seen is not None else set()
        marker = id(value)
        if marker in seen:
            return _CIRCULAR_REFERENCE_MARKER
        seen.add(marker)
        try:
            return {
                str(key): json_safe(item, _depth=_depth + 1, _seen=seen)
                for key, item in value.items()
            }
        finally:
            seen.discard(marker)
    if isinstance(value, (list, tuple, set)):
        seen = _seen if _seen is not None else set()
        marker = id(value)
        if marker in seen:
            return _CIRCULAR_REFERENCE_MARKER
        seen.add(marker)
        try:
            items = [json_safe(item, _depth=_depth + 1, _seen=seen) for item in value]
        finally:
            seen.discard(marker)
        return sorted(items, key=str) if isinstance(value, set) else items
    item_method = getattr(value, "item", None)
    if callable(item_method):
        try:
            return json_safe(item_method(), _depth=_depth + 1, _seen=_seen)
        except (TypeError, ValueError):
            pass
    return str(value)


def sanitize_config(value: Any) -> Any:
    """递归移除配置中的密钥、令牌和密码值。"""
    if isinstance(value, dict):
        sanitized = {}
        for key, item in value.items():
            key_text = str(key)
            lowered = key_text.lower()
            sanitized[key_text] = (
                "<redacted>"
                if any(part in lowered for part in _SECRET_KEY_PARTS)
                else sanitize_config(item)
            )
        return sanitized
    if isinstance(value, (list, tuple)):
        return [sanitize_config(item) for item in value]
    return json_safe(value)


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        json_safe(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def stable_records_hash(records: list[dict]) -> str:
    return hashlib.sha256(_canonical_bytes(records)).hexdigest()


def _records(value: Any) -> list[dict]:
    if isinstance(value, pd.DataFrame):
        frame = value.astype(object).where(pd.notna(value), None)
        return json_safe(frame.to_dict("records"))
    if isinstance(value, list):
        return json_safe([dict(item) for item in value if isinstance(item, dict)])
    return []


def _frame(value: Any, *, placement: bool = False) -> pd.DataFrame:
    if isinstance(value, pd.DataFrame):
        frame = value.copy()
    elif isinstance(value, list):
        frame = pd.DataFrame([item for item in value if isinstance(item, dict)])
    else:
        frame = pd.DataFrame()
    if placement:
        for column in PLACEMENT_COLUMNS:
            if column not in frame.columns:
                frame[column] = pd.Series(dtype="object")
        return frame[PLACEMENT_COLUMNS + [c for c in frame.columns if c not in PLACEMENT_COLUMNS]]
    return frame


def _normalized_id(value: Any) -> str:
    if value is None:
        return ""
    try:
        if bool(pd.isna(value)):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _duplicates(values: list[str]) -> list[str]:
    seen: set[str] = set()
    duplicate: set[str] = set()
    for value in values:
        if value in seen:
            duplicate.add(value)
        seen.add(value)
    return sorted(duplicate)


def validate_cargo_trajectory(
    cargo_df: pd.DataFrame,
    result_df: pd.DataFrame | list[dict],
    unplaced_df: pd.DataFrame | list[dict],
) -> dict:
    """验证输入、已装和未装 cargo_id 的无重、无漏、无未知分区。"""
    errors: list[dict] = []
    if not isinstance(cargo_df, pd.DataFrame) or "cargo_id" not in cargo_df.columns:
        return {
            "valid": False,
            "input_valid": False,
            "errors": [{"code": "missing_input_cargo_id_column", "cargo_ids": []}],
            "input_cargo_ids": [],
            "placed_cargo_ids": [],
            "unplaced_cargo_ids": [],
        }

    input_ids = [_normalized_id(value) for value in cargo_df["cargo_id"].tolist()]
    result = _frame(result_df, placement=True)
    unplaced = _frame(unplaced_df)
    placed_ids = (
        [_normalized_id(value) for value in result["cargo_id"].tolist()]
        if "cargo_id" in result.columns
        else []
    )
    unplaced_ids = (
        [_normalized_id(value) for value in unplaced["cargo_id"].tolist()]
        if "cargo_id" in unplaced.columns
        else []
    )

    blank_input = [index for index, value in enumerate(input_ids) if not value]
    duplicate_input = [value for value in _duplicates(input_ids) if value]
    if blank_input:
        errors.append({"code": "blank_input_cargo_id", "row_indices": blank_input})
    if duplicate_input:
        errors.append({"code": "duplicate_input_cargo_id", "cargo_ids": duplicate_input})

    blank_placed = [index for index, value in enumerate(placed_ids) if not value]
    blank_unplaced = [index for index, value in enumerate(unplaced_ids) if not value]
    if blank_placed:
        errors.append({"code": "blank_placed_cargo_id", "row_indices": blank_placed})
    if blank_unplaced:
        errors.append({"code": "blank_unplaced_cargo_id", "row_indices": blank_unplaced})
    duplicate_placed = [value for value in _duplicates(placed_ids) if value]
    duplicate_unplaced = [value for value in _duplicates(unplaced_ids) if value]
    if duplicate_placed:
        errors.append({"code": "duplicate_placed_cargo_id", "cargo_ids": duplicate_placed})
    if duplicate_unplaced:
        errors.append({"code": "duplicate_unplaced_cargo_id", "cargo_ids": duplicate_unplaced})

    input_set = {value for value in input_ids if value}
    placed_set = {value for value in placed_ids if value}
    unplaced_set = {value for value in unplaced_ids if value}
    intersection = sorted(placed_set & unplaced_set)
    unknown_placed = sorted(placed_set - input_set)
    unknown_unplaced = sorted(unplaced_set - input_set)
    missing = sorted(input_set - placed_set - unplaced_set)
    if intersection:
        errors.append({"code": "placed_unplaced_intersection", "cargo_ids": intersection})
    if unknown_placed:
        errors.append({"code": "unknown_placed_cargo_id", "cargo_ids": unknown_placed})
    if unknown_unplaced:
        errors.append({"code": "unknown_unplaced_cargo_id", "cargo_ids": unknown_unplaced})
    if missing:
        errors.append({"code": "missing_output_cargo_id", "cargo_ids": missing})

    input_error_codes = {
        "missing_input_cargo_id_column",
        "blank_input_cargo_id",
        "duplicate_input_cargo_id",
    }
    return {
        "valid": not errors,
        "input_valid": not any(item["code"] in input_error_codes for item in errors),
        "errors": errors,
        "input_cargo_ids": input_ids,
        "placed_cargo_ids": placed_ids,
        "unplaced_cargo_ids": unplaced_ids,
    }


def _hard_failures(post_check: list[dict]) -> list[dict]:
    return [
        item
        for item in post_check
        if item.get("rule_id") in HARD_RULE_IDS and item.get("status") == "fail"
    ]


def _run_complete_rules(
    cargo_df: pd.DataFrame,
    vehicle_df: pd.DataFrame,
    result_df: pd.DataFrame,
) -> list[dict]:
    return run_all_checks(
        cargo_df,
        vehicle_df,
        _frame(result_df, placement=True),
        enabled=list(RULE_CATALOG),
    )


def _authoritative_safe_post_check(planning: dict) -> list[dict] | None:
    """Reuse a complete Planner post-check only when it already proves safety.

    The Planner runs the same RuleEngine against the final coordinates. Re-running
    that complete check here is redundant and can exceed the user-facing time limit.
    Partial, malformed, or failing checks deliberately use the recovery path below.
    """
    post_check = planning.get("post_check")
    if not isinstance(post_check, list) or not post_check:
        return None
    rule_ids = [str(item.get("rule_id") or "") for item in post_check if isinstance(item, dict)]
    if (
        len(rule_ids) != len(post_check)
        or len(rule_ids) != len(set(rule_ids))
        or set(rule_ids) != set(RULE_CATALOG)
        or any(not isinstance(item.get("status"), str) for item in post_check)
        or _hard_failures(post_check)
    ):
        return None
    return post_check


def _priority_value(value: Any) -> float:
    if isinstance(value, str):
        mapped = {"高": 3.0, "high": 3.0, "中": 2.0, "medium": 2.0, "低": 1.0, "low": 1.0}
        if value.strip().lower() in mapped:
            return mapped[value.strip().lower()]
    try:
        number = float(value)
        return number if math.isfinite(number) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _retained_business_values(
    cargo_df: pd.DataFrame, cargo_ids: set[str]
) -> tuple[float, float, float]:
    cargo = cargo_df[cargo_df["cargo_id"].astype(str).isin(cargo_ids)]
    priority_column = next(
        (name for name in ("priority", "business_priority") if name in cargo.columns), None
    )
    priority = (
        sum(_priority_value(value) for value in cargo[priority_column]) if priority_column else 0.0
    )
    weight = (
        pd.to_numeric(cargo.get("weight_kg", pd.Series(dtype=float)), errors="coerce")
        .fillna(0)
        .sum()
    )
    length = pd.to_numeric(cargo.get("length_cm", pd.Series(dtype=float)), errors="coerce").fillna(
        0
    )
    width = pd.to_numeric(cargo.get("width_cm", pd.Series(dtype=float)), errors="coerce").fillna(0)
    height = pd.to_numeric(cargo.get("height_cm", pd.Series(dtype=float)), errors="coerce").fillna(
        0
    )
    volume = (length * width * height).sum()
    return float(priority), float(weight), float(volume)


def _failure_vehicle_ids(failures: list[dict]) -> set[str]:
    return {
        _normalized_id(violation.get("vehicle_id"))
        for failure in failures
        for violation in (failure.get("violations") or [])
        if isinstance(violation, dict) and _normalized_id(violation.get("vehicle_id"))
    }


def _candidate_removals(
    current: pd.DataFrame, failures: list[dict], cargo_df: pd.DataFrame
) -> tuple[list[str], bool]:
    current_ids = {_normalized_id(value) for value in current["cargo_id"].tolist()}
    candidates: set[str] = set()
    vehicle_level_failures: set[str] = set()
    for failure in failures:
        for violation in failure.get("violations") or []:
            if not isinstance(violation, dict):
                continue
            values = violation.get("cargo_ids", violation.get("cargo_id", []))
            if not isinstance(values, list):
                values = re.split(r"\s*[&＆]\s*", str(values or ""))
            explicit_ids = {_normalized_id(value) for value in values} & current_ids
            candidates.update(explicit_ids)
            if len(explicit_ids) < 2:
                vehicle_id = _normalized_id(violation.get("vehicle_id"))
                if vehicle_id:
                    vehicle_level_failures.add(vehicle_id)
    candidates &= current_ids
    if vehicle_level_failures:
        candidates.update(
            _normalized_id(row["cargo_id"])
            for _, row in current.iterrows()
            if _normalized_id(row.get("vehicle_id")) in vehicle_level_failures
        )
    if not candidates:
        candidates = set(current_ids)

    cargo_by_id = {
        _normalized_id(row["cargo_id"]): row
        for _, row in cargo_df.iterrows()
        if _normalized_id(row.get("cargo_id"))
    }
    ordered = sorted(
        candidates,
        key=lambda cargo_id: (
            _priority_value(
                cargo_by_id.get(cargo_id, {}).get(
                    "priority", cargo_by_id.get(cargo_id, {}).get("business_priority", 0)
                )
            ),
            -float(cargo_by_id.get(cargo_id, {}).get("weight_kg", 0) or 0),
            cargo_id,
        ),
    )
    limit = 64
    return ordered[:limit], len(ordered) <= limit


def _visualization_geometry_errors(
    cargo_df: pd.DataFrame,
    vehicle_df: pd.DataFrame,
    result_df: pd.DataFrame,
) -> list[dict]:
    from src.loadagent.exports.loading_visualization import validate_visualization_data

    validation = validate_visualization_data(
        result_df,
        pd.DataFrame(columns=["cargo_id"]),
        cargo_df,
        vehicle_df,
    )
    return list(validation["errors"])


def _geometry_as_failures(errors: list[dict]) -> list[dict]:
    return [
        {
            "rule_id": f"GEOMETRY_{str(item.get('code', 'invalid')).upper()}",
            "status": "fail",
            "violations": [item],
        }
        for item in errors
    ]


def _blocking_codes_for_removed_cargo(
    cargo_id: str,
    current: pd.DataFrame,
    failures: list[dict],
) -> list[str]:
    row = current[current["cargo_id"].astype(str) == cargo_id]
    vehicle_id = _normalized_id(row.iloc[0].get("vehicle_id")) if not row.empty else ""
    matched: set[str] = set()
    for failure in failures:
        rule_id = str(failure.get("rule_id") or "")
        for violation in failure.get("violations") or []:
            if not isinstance(violation, dict):
                continue
            values = violation.get("cargo_ids", violation.get("cargo_id", []))
            if isinstance(values, list):
                violation_cargo_ids = {_normalized_id(value) for value in values}
            else:
                violation_cargo_ids = {
                    _normalized_id(value) for value in re.split(r"[,&\s]+", str(values or ""))
                }
            violation_vehicle_id = _normalized_id(violation.get("vehicle_id"))
            if cargo_id in violation_cargo_ids or (
                not violation_cargo_ids and vehicle_id and violation_vehicle_id == vehicle_id
            ):
                matched.add(rule_id)
                break

    geometry_codes = sorted(code for code in matched if code.startswith("GEOMETRY_"))
    hard_codes = sorted(code for code in matched if code in HARD_RULE_IDS)
    if geometry_codes and hard_codes == ["R002"]:
        return geometry_codes
    if hard_codes:
        return hard_codes
    if geometry_codes:
        return geometry_codes
    fallback_hard = sorted(
        str(item.get("rule_id")) for item in failures if str(item.get("rule_id")) in HARD_RULE_IDS
    )
    if fallback_hard:
        return fallback_hard
    return sorted(str(item.get("rule_id")) for item in failures if str(item.get("rule_id") or ""))


def finalize_safe_placements(
    cargo_df: pd.DataFrame,
    vehicle_df: pd.DataFrame,
    result_df: pd.DataFrame | list[dict],
) -> dict:
    """只通过删除既有坐标形成 best-known 安全部分方案，不修改任何坐标或属性。"""
    current = _frame(result_df, placement=True).reset_index(drop=True)
    removed: list[dict] = []
    steps: list[dict] = []
    search_exhaustive = True
    initial_post_check = _run_complete_rules(cargo_df, vehicle_df, current)
    post_check = initial_post_check
    initial_geometry_errors = _visualization_geometry_errors(cargo_df, vehicle_df, current)
    geometry_errors = initial_geometry_errors

    while not current.empty and (_hard_failures(post_check) or geometry_errors):
        failures = _hard_failures(post_check) + _geometry_as_failures(geometry_errors)
        candidate_ids, exhaustive_step = _candidate_removals(current, failures, cargo_df)
        search_exhaustive = search_exhaustive and exhaustive_step
        evaluated = []
        for cargo_id in candidate_ids:
            child = current[current["cargo_id"].astype(str) != cargo_id].reset_index(drop=True)
            child_post_check = _run_complete_rules(cargo_df, vehicle_df, child)
            child_failures = _hard_failures(child_post_check)
            child_geometry_errors = _visualization_geometry_errors(cargo_df, vehicle_df, child)
            retained_ids = set(child["cargo_id"].astype(str))
            priority, weight, volume = _retained_business_values(cargo_df, retained_ids)
            score = (
                len(child_failures) + len(child_geometry_errors),
                -len(child),
                -priority,
                -weight,
                -volume,
                cargo_id,
            )
            evaluated.append((score, cargo_id, child, child_post_check, child_geometry_errors))
        if not evaluated:
            break
        score, removed_id, selected, selected_post_check, selected_geometry_errors = min(
            evaluated, key=lambda item: item[0]
        )
        blocking_rules = _blocking_codes_for_removed_cargo(
            removed_id,
            current,
            failures,
        )
        removed.append({"cargo_id": removed_id, "blocking_rules": blocking_rules})
        steps.append(
            {
                "step": len(steps) + 1,
                "removed_cargo_id": removed_id,
                "blocking_rules_before": blocking_rules,
                "candidate_count": len(evaluated),
                "selected_score": list(score),
                "remaining_count": len(selected),
            }
        )
        current = selected
        post_check = selected_post_check
        geometry_errors = selected_geometry_errors

    safe = not current.empty and not _hard_failures(post_check) and not geometry_errors
    if not safe:
        remaining_ids = set(current["cargo_id"].astype(str)) if not current.empty else set()
        removed_ids = {item["cargo_id"] for item in removed}
        for cargo_id in sorted(remaining_ids - removed_ids):
            removed.append({"cargo_id": cargo_id, "blocking_rules": sorted(HARD_RULE_IDS)})
        current = current.head(0).copy()
    return {
        "safe": safe,
        "result_df": current,
        "post_check": post_check,
        "initial_post_check": initial_post_check,
        "removed": removed,
        "audit": {
            "method": "bounded_deterministic_single_removal",
            "coordinates_modified": False,
            "search_exhaustive": search_exhaustive,
            "initial_count": len(_frame(result_df, placement=True)),
            "final_count": len(current),
            "steps": steps,
            "initial_geometry_errors": initial_geometry_errors,
            "final_geometry_errors": geometry_errors,
        },
    }


def _normalize_messages(values: Any) -> list[dict]:
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        values = [values]
    normalized = []
    for item in values:
        if isinstance(item, dict):
            safe = json_safe(item)
            if "code" not in safe:
                safe["code"] = "unspecified"
            normalized.append(safe)
        else:
            normalized.append({"code": str(item), "message": str(item)})
    return normalized


def _available_vehicle_ids(vehicle_df: pd.DataFrame) -> list[str]:
    if not isinstance(vehicle_df, pd.DataFrame) or "vehicle_id" not in vehicle_df.columns:
        return []
    return sorted(
        {_normalized_id(value) for value in vehicle_df["vehicle_id"] if _normalized_id(value)}
    )


def _action_for_reason(reason: str) -> tuple[str, str]:
    return _UNPLACED_ACTIONS.get(reason, _UNPLACED_ACTIONS["unknown"])


def _enrich_unplaced(
    rows: list[dict],
    *,
    attempted_vehicle_ids: list[str],
    removed_by_safety: dict[str, list[str]] | None = None,
    default_reason: str = "unknown",
) -> list[dict]:
    removed_by_safety = removed_by_safety or {}
    enriched = []
    for row in rows:
        item = dict(row)
        cargo_id = _normalized_id(item.get("cargo_id"))
        reason = str(
            item.get("primary_reason_code")
            or item.get("reason_code")
            or item.get("unplaced_reason")
            or ("hard_rule_recovery" if cargo_id in removed_by_safety else default_reason)
        )
        action_code, action = _action_for_reason(reason)
        secondary = item.get("secondary_reason_codes", item.get("secondary_reasons", []))
        if not isinstance(secondary, list):
            secondary = [secondary] if secondary else []
        blocking = item.get("blocking_rules", removed_by_safety.get(cargo_id, []))
        if not isinstance(blocking, list):
            blocking = [blocking] if blocking else []
        attempted = item.get("attempted_vehicle_ids", attempted_vehicle_ids)
        if not isinstance(attempted, list):
            attempted = [attempted] if attempted else []
        item.update(
            {
                "cargo_id": cargo_id,
                "primary_reason_code": reason,
                "secondary_reason_codes": sorted({str(value) for value in secondary if str(value)}),
                "blocking_rules": sorted({str(value) for value in blocking if str(value)}),
                "attempted_vehicle_ids": sorted({str(value) for value in attempted if str(value)}),
                "recommended_action_code": action_code,
                "recommended_action": action,
                "reason_source": (
                    "post_check"
                    if cargo_id in removed_by_safety
                    else str(item.get("reason_source") or "unknown")
                ),
                "reason_confidence": (
                    "confirmed"
                    if cargo_id in removed_by_safety
                    else str(item.get("reason_confidence") or "unknown")
                ),
            }
        )
        enriched.append(json_safe(item))
    return sorted(enriched, key=lambda item: str(item.get("cargo_id", "")))


def _all_input_unplaced(
    cargo_df: pd.DataFrame | None,
    *,
    reason: str,
    attempted_vehicle_ids: list[str],
) -> list[dict]:
    if not isinstance(cargo_df, pd.DataFrame) or "cargo_id" not in cargo_df.columns:
        return []
    seen: set[str] = set()
    rows = []
    for value in cargo_df["cargo_id"]:
        cargo_id = _normalized_id(value)
        if not cargo_id or cargo_id in seen:
            continue
        seen.add(cargo_id)
        rows.append({"cargo_id": cargo_id, "reason_code": reason})
    return _enrich_unplaced(
        rows,
        attempted_vehicle_ids=attempted_vehicle_ids,
        default_reason=reason,
    )


def _recovery_actions(
    status: str,
    unplaced: list[dict],
    errors: list[dict],
) -> list[dict]:
    actions: list[dict] = []
    grouped: dict[str, dict] = {}
    for row in unplaced:
        code = str(row.get("recommended_action_code") or "MANUAL_REVIEW")
        if code not in RECOVERY_ACTION_CODES:
            code = "MANUAL_REVIEW"
        entry = grouped.setdefault(
            code,
            {
                "action_code": code,
                "recommended_action": str(row.get("recommended_action") or "人工复核未装货物。"),
                "affected_cargo_ids": [],
                "priority": "high" if status != "complete_safe_plan" else "normal",
            },
        )
        cargo_id = _normalized_id(row.get("cargo_id"))
        if cargo_id:
            entry["affected_cargo_ids"].append(cargo_id)
    actions.extend(grouped.values())
    if status == "input_repair_required" and not actions:
        actions.append(
            {
                "action_code": "CORRECT_CARGO_DATA",
                "recommended_action": "按错误字段修正输入数据后重新规划。",
                "affected_cargo_ids": [],
                "priority": "high",
            }
        )
    if status == "system_failure" and not any(
        item["action_code"] == "RETRY_PLANNER" for item in actions
    ):
        actions.insert(
            0,
            {
                "action_code": "RETRY_PLANNER",
                "recommended_action": "保留输入并重试 Planner；重复失败时转人工复核。",
                "affected_cargo_ids": [],
                "priority": "high",
            },
        )
    if not actions:
        actions.append(
            {
                "action_code": "MANUAL_REVIEW",
                "recommended_action": "发车前按装载清单、规则结果和现场条件完成最终复核。",
                "affected_cargo_ids": [],
                "priority": "normal",
            }
        )
    for item in actions:
        item["affected_cargo_ids"] = sorted(set(item["affected_cargo_ids"]))
        item["source_error_codes"] = sorted(
            {str(error.get("code", "")) for error in errors if error.get("code")}
        )
    return sorted(actions, key=lambda item: (item["priority"] != "high", item["action_code"]))


def _candidate_audit(raw: Any, safe_subset: dict | None = None) -> dict:
    safe_raw = json_safe(raw or [])
    rows = (
        safe_raw
        if isinstance(safe_raw, list)
        else safe_raw.get("vehicle_steps", [])
        if isinstance(safe_raw, dict)
        else []
    )
    selected = [row for row in rows if isinstance(row, dict) and row.get("selected")]
    safe = [row for row in rows if isinstance(row, dict) and row.get("safe")]

    def any_flag(value: Any, key: str) -> bool:
        if isinstance(value, dict):
            return bool(value.get(key)) or any(any_flag(item, key) for item in value.values())
        if isinstance(value, list):
            return any(any_flag(item, key) for item in value)
        return False

    return {
        "raw": safe_raw,
        "candidate_count": len(rows),
        "safe_candidate_count": len(safe),
        "selected_candidate": selected[0] if selected else None,
        "selection_reason": "existing_commercial_score_then_final_safety_gate",
        "unselected_reason_summary": sorted(
            {
                str(row.get("rejected_reason"))
                for row in rows
                if isinstance(row, dict) and row.get("rejected_reason")
            }
        ),
        "fallback_triggered": any_flag(safe_raw, "r006_fallback_triggered")
        or any_flag(safe_raw, "fallback_applied"),
        "fallback_succeeded": any_flag(safe_raw, "r006_fallback_success"),
        "fallback_selected": any_flag(safe_raw, "r006_fallback_selected"),
        "safe_subset": json_safe(safe_subset or {}),
    }


def _vehicle_plan(vehicle_df: pd.DataFrame, placements: list[dict]) -> list[dict]:
    used_ids = {str(row.get("vehicle_id")) for row in placements if row.get("vehicle_id")}
    rows = []
    for row in _records(vehicle_df):
        vehicle_id = _normalized_id(row.get("vehicle_id"))
        if vehicle_id not in used_ids:
            continue
        placements_for_vehicle = [
            item for item in placements if str(item.get("vehicle_id")) == vehicle_id
        ]
        public = dict(row)
        public.update(
            {
                "vehicle_id": vehicle_id,
                "placed_count": len(placements_for_vehicle),
                "selected": True,
            }
        )
        rows.append(public)
    return sorted(rows, key=lambda item: item["vehicle_id"])


def _audit_hashes(
    cargo_df: pd.DataFrame | None, vehicle_df: pd.DataFrame | None, config: dict | None
) -> tuple[str, str, dict]:
    cargo_records = _records(cargo_df) if isinstance(cargo_df, pd.DataFrame) else []
    vehicle_records = _records(vehicle_df) if isinstance(vehicle_df, pd.DataFrame) else []
    input_hash = stable_records_hash([{"cargo": cargo_records, "vehicles": vehicle_records}])
    sanitized = sanitize_config(config or {})
    config_hash = hashlib.sha256(_canonical_bytes(sanitized)).hexdigest()
    return input_hash, config_hash, sanitized


def _trace_id(input_hash: str, config_hash: str, result: Any) -> str:
    digest = hashlib.sha256(
        _canonical_bytes(
            {
                "contract_version": CONTRACT_VERSION,
                "input_hash": input_hash,
                "config_hash": config_hash,
                "result": result,
            }
        )
    ).hexdigest()
    return f"LA-{digest[:24]}"


def _failure_package(
    status: str,
    errors: Any,
    *,
    cargo_df: pd.DataFrame | None,
    vehicle_df: pd.DataFrame | None,
    config: dict | None,
    elapsed: float,
    reason: str,
) -> dict:
    cargo = (
        cargo_df.copy()
        if isinstance(cargo_df, pd.DataFrame)
        else pd.DataFrame(columns=["cargo_id"])
    )
    vehicles = (
        vehicle_df.copy()
        if isinstance(vehicle_df, pd.DataFrame)
        else pd.DataFrame(columns=["vehicle_id"])
    )
    attempted = _available_vehicle_ids(vehicles)
    unplaced = _all_input_unplaced(cargo, reason=reason, attempted_vehicle_ids=attempted)
    cargo_conservation = validate_cargo_trajectory(
        cargo,
        _frame([], placement=True),
        pd.DataFrame(unplaced),
    )
    normalized_errors = _normalize_messages(errors)
    risk_report = build_rule_risk_report(
        [], cargo_records=_records(cargo), evaluation_scope="not_executed"
    )
    risk_summary = summarize_rule_risks(risk_report)
    planning = {
        "status": status,
        "errors": [item["code"] for item in normalized_errors],
        "warnings": [],
        "result_df": _frame([], placement=True),
        "unplaced_df": pd.DataFrame(unplaced),
        "post_check": [],
        "metrics": {},
        "candidate_audit": {},
        "elapsed": elapsed,
    }
    operational = build_operational_decision(planning, cargo, vehicles)
    input_hash, config_hash, sanitized = _audit_hashes(cargo, vehicles, config)
    trace = _trace_id(
        input_hash,
        config_hash,
        {"status": status, "errors": normalized_errors, "unplaced": unplaced},
    )
    recovery = _recovery_actions(status, unplaced, normalized_errors)
    package = {
        "contract_version": CONTRACT_VERSION,
        "trace_id": trace,
        "status": status,
        "plan_type": "none",
        "executable": False,
        "planner_status": "not_executed" if status == "input_repair_required" else "failed",
        "operational_decision": operational,
        "result_df": [],
        "unplaced_df": unplaced,
        "vehicle_plan": [],
        "post_check": [],
        "rule_risk_report": risk_report,
        "risk_summary": {**risk_summary, "executable": False},
        "recovery_actions": recovery,
        "metrics": {},
        "candidate_audit": _candidate_audit([]),
        "visualization": {
            "contract_version": "loading-visualization-v1",
            "valid": False,
            "status": "not_applicable",
            "validation_errors": [{"code": "no_executable_placement"}],
            "drawn_count": 0,
            "vehicles": [],
        },
        "input_hash": input_hash,
        "config_hash": config_hash,
        "errors": normalized_errors,
        "warnings": [],
        "elapsed": float(elapsed or 0),
        "audit": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "sanitized_config": sanitized,
            "cargo_conservation": cargo_conservation,
        },
    }
    return json_safe(package)


def build_input_repair_package(
    errors: Any,
    *,
    cargo_df: pd.DataFrame | None = None,
    vehicle_df: pd.DataFrame | None = None,
    config: dict | None = None,
    elapsed: float = 0.0,
) -> dict:
    return _failure_package(
        "input_repair_required",
        errors,
        cargo_df=cargo_df,
        vehicle_df=vehicle_df,
        config=config,
        elapsed=elapsed,
        reason="input_validation_failed",
    )


def build_system_failure_package(
    errors: Any,
    *,
    cargo_df: pd.DataFrame | None = None,
    vehicle_df: pd.DataFrame | None = None,
    config: dict | None = None,
    elapsed: float = 0.0,
) -> dict:
    return _failure_package(
        "system_failure",
        errors,
        cargo_df=cargo_df,
        vehicle_df=vehicle_df,
        config=config,
        elapsed=elapsed,
        reason="planner_failure",
    )


def _error_codes(planning: dict) -> set[str]:
    values = list(planning.get("errors") or [])
    if planning.get("error_code"):
        values.append(planning["error_code"])
    codes = set()
    for item in values:
        code = item.get("code") if isinstance(item, dict) else item
        text = str(code or "")
        if text.startswith("planner_worker_failed"):
            text = "planner_worker_failed"
        codes.add(text)
    return codes


def _rejected_post_check(planning: dict) -> list[dict]:
    existing = planning.get("post_check")
    if isinstance(existing, list) and existing:
        return [item for item in existing if isinstance(item, dict)]
    grouped: dict[str, list[dict]] = {}
    for failure in planning.get("rule_failures") or []:
        if not isinstance(failure, dict):
            continue
        rule_id = str(failure.get("rule_id", "")).strip()
        if rule_id not in RULE_CATALOG:
            continue
        grouped.setdefault(rule_id, []).append(
            {
                "vehicle_id": failure.get("vehicle_id"),
                "cargo_ids": list(failure.get("cargo_ids") or []),
                "problem": failure.get("reason_zh"),
                "suggestion": failure.get("recommendation_zh"),
            }
        )
    return [
        {
            "rule_id": rule_id,
            "status": "fail",
            "violations": grouped[rule_id],
            "source": "RuleEngine",
        }
        for rule_id in sorted(grouped)
    ]


def build_decision_package(
    planning_result: dict,
    cargo_df: pd.DataFrame,
    vehicle_df: pd.DataFrame,
    *,
    config: dict | None = None,
    diagnoses: dict[str, dict] | None = None,
) -> dict:
    """从真实 Planner/Optimizer 结果构建统一、可序列化的商业原型合同。"""
    planning = dict(planning_result or {})
    raw_result = _frame(planning.get("result_df"), placement=True)
    raw_unplaced = _frame(planning.get("unplaced_df"))
    trajectory = validate_cargo_trajectory(cargo_df, raw_result, raw_unplaced)
    if not trajectory["input_valid"]:
        return build_input_repair_package(
            trajectory["errors"],
            cargo_df=cargo_df,
            vehicle_df=vehicle_df,
            config=config,
            elapsed=float(planning.get("elapsed", 0) or 0),
        )

    error_codes = _error_codes(planning)
    explicit_failure_without_output = (
        raw_result.empty and raw_unplaced.empty and bool(error_codes & _SYSTEM_FAILURE_CODES)
    )
    if explicit_failure_without_output:
        return build_system_failure_package(
            planning.get("errors") or list(error_codes),
            cargo_df=cargo_df,
            vehicle_df=vehicle_df,
            config=config,
            elapsed=float(planning.get("elapsed", 0) or 0),
        )
    if not trajectory["valid"]:
        return build_system_failure_package(
            [{"code": "cargo_trajectory_invalid", "evidence": trajectory["errors"]}],
            cargo_df=cargo_df,
            vehicle_df=vehicle_df,
            config=config,
            elapsed=float(planning.get("elapsed", 0) or 0),
        )

    attempted_vehicle_ids = sorted(
        {
            _normalized_id(value)
            for value in raw_result.get("vehicle_id", pd.Series(dtype=object)).tolist()
            if _normalized_id(value)
        }
    )
    if not attempted_vehicle_ids and planning.get("selected_vehicle_ids"):
        attempted_vehicle_ids = sorted(
            {
                _normalized_id(value)
                for value in planning["selected_vehicle_ids"]
                if _normalized_id(value)
            }
        )

    safe_subset = None
    recovery_evidence: dict[str, dict] = {}
    if not raw_result.empty:
        authoritative_post_check = _authoritative_safe_post_check(planning)
        geometry_errors = _visualization_geometry_errors(cargo_df, vehicle_df, raw_result)
        if authoritative_post_check is not None and not geometry_errors:
            safe_subset = {
                "safe": True,
                "result_df": raw_result,
                "post_check": authoritative_post_check,
                "initial_post_check": authoritative_post_check,
                "removed": [],
                "audit": {
                    "method": "planner_post_check_reuse",
                    "coordinates_modified": False,
                    "search_exhaustive": True,
                    "initial_count": len(raw_result),
                    "final_count": len(raw_result),
                    "steps": [],
                    "initial_geometry_errors": [],
                    "final_geometry_errors": [],
                },
            }
        else:
            safe_subset = finalize_safe_placements(cargo_df, vehicle_df, raw_result)
        final_result = safe_subset["result_df"]
        final_post_check = safe_subset["post_check"]
    else:
        final_result = raw_result
        final_post_check = _rejected_post_check(planning)

    if not final_result.empty:
        try:
            final_result = assign_physical_load_sequence(final_result)
        except (TypeError, ValueError):
            return build_system_failure_package(
                ["physical_loading_sequence_failed"],
                cargo_df=cargo_df,
                vehicle_df=vehicle_df,
                config=config,
                elapsed=float(planning.get("elapsed", 0) or 0),
            )
        if safe_subset is not None:
            safe_subset["result_df"] = final_result

    removed_rows: list[dict] = []
    removed_by_safety: dict[str, list[str]] = {}
    if safe_subset:
        removed_by_safety = {
            item["cargo_id"]: list(item.get("blocking_rules") or [])
            for item in safe_subset["removed"]
        }
        removed_rows = [
            {
                "cargo_id": cargo_id,
                "reason_code": (
                    "geometry_validation_recovery"
                    if any(str(code).startswith("GEOMETRY_") for code in blocking_rules)
                    else "hard_rule_recovery"
                ),
            }
            for cargo_id, blocking_rules in removed_by_safety.items()
        ]
        initial_fail_ids = {
            item["rule_id"] for item in _hard_failures(safe_subset["initial_post_check"])
        }
        if initial_fail_ids:
            recovery_evidence = {
                rule_id: {
                    "attempted": True,
                    "result": "succeeded" if safe_subset["safe"] else "failed",
                }
                for rule_id in initial_fail_ids
            }

    remaining_unplaced = []
    for row in _records(raw_unplaced):
        cargo_id = _normalized_id(row.get("cargo_id"))
        if cargo_id in set(final_result["cargo_id"].astype(str)):
            continue
        public = dict(row)
        supplied_diagnosis = (diagnoses or {}).get(cargo_id) or {}
        if supplied_diagnosis.get("primary_reason"):
            public["reason_code"] = supplied_diagnosis["primary_reason"]
        if supplied_diagnosis.get("secondary_reasons"):
            public["secondary_reason_codes"] = list(supplied_diagnosis["secondary_reasons"])
        remaining_unplaced.append(public)
    unplaced = _enrich_unplaced(
        remaining_unplaced + removed_rows,
        attempted_vehicle_ids=attempted_vehicle_ids,
        removed_by_safety=removed_by_safety,
        default_reason="unknown",
    )
    final_trajectory = validate_cargo_trajectory(cargo_df, final_result, pd.DataFrame(unplaced))
    if not final_trajectory["valid"]:
        return build_system_failure_package(
            [{"code": "cargo_trajectory_invalid", "evidence": final_trajectory["errors"]}],
            cargo_df=cargo_df,
            vehicle_df=vehicle_df,
            config=config,
            elapsed=float(planning.get("elapsed", 0) or 0),
        )

    hard_fail_count = len(_hard_failures(final_post_check))
    safe_placements = not final_result.empty and hard_fail_count == 0
    if safe_placements:
        plan_type = "complete_safe_plan" if not unplaced else "partial_safe_plan"
        degraded = bool(
            planning.get("time_budget_exhausted")
            or planning.get("result_is_incumbent")
            or str(planning.get("status", "")) in {"blocked", "failed"}
            or bool(safe_subset and safe_subset.get("removed"))
        )
        status = "planner_degraded" if degraded else plan_type
        risk_scope = "final_executable_placements"
        risk_source = final_post_check
    else:
        plan_type = "no_safe_placement"
        completed_safety_evidence = bool(
            planning.get("completed_post_check") is True
            and planning.get("blocking_rules")
            and _rejected_post_check(planning)
        )
        if (
            error_codes & _SYSTEM_FAILURE_CODES
            and not (error_codes & _SAFETY_NO_PLAN_CODES)
            and not completed_safety_evidence
        ):
            return build_system_failure_package(
                planning.get("errors") or list(error_codes),
                cargo_df=cargo_df,
                vehicle_df=vehicle_df,
                config=config,
                elapsed=float(planning.get("elapsed", 0) or 0),
            )
        status = "no_safe_placement"
        risk_scope = "rejected_candidate"
        risk_source = _rejected_post_check(planning) or final_post_check
        if final_result.empty and (completed_safety_evidence or len(unplaced) != len(cargo_df)):
            unplaced = _all_input_unplaced(
                cargo_df,
                reason="hard_rule_recovery",
                attempted_vehicle_ids=attempted_vehicle_ids or _available_vehicle_ids(vehicle_df),
            )

    cargo_records = _records(cargo_df)
    risk_report = build_rule_risk_report(
        risk_source,
        recovery_evidence=recovery_evidence,
        cargo_records=cargo_records,
        evaluation_scope=risk_scope,
    )
    risk_summary = summarize_rule_risks(risk_report)
    executable = bool(safe_placements and risk_summary["executable"])
    if safe_placements and not executable:
        status = "planner_degraded"
    normalized_errors = _normalize_messages(planning.get("errors") or [])
    normalized_warnings = _normalize_messages(planning.get("warnings") or [])
    placements = _records(final_result)
    if executable:
        public_placements = placements
        public_unplaced = unplaced
        public_vehicle_plan = _vehicle_plan(vehicle_df, public_placements)
    else:
        public_placements = []
        existing_public_trajectory = validate_cargo_trajectory(
            cargo_df,
            pd.DataFrame(),
            pd.DataFrame(unplaced),
        )
        public_unplaced = (
            unplaced
            if existing_public_trajectory["valid"]
            else _all_input_unplaced(
                cargo_df,
                reason="rule_evaluation_incomplete",
                attempted_vehicle_ids=(attempted_vehicle_ids or _available_vehicle_ids(vehicle_df)),
            )
        )
        public_vehicle_plan = []
    public_trajectory = validate_cargo_trajectory(
        cargo_df,
        pd.DataFrame(public_placements),
        pd.DataFrame(public_unplaced),
    )
    if not public_trajectory["valid"]:
        return build_system_failure_package(
            [{"code": "public_cargo_trajectory_invalid", "evidence": public_trajectory["errors"]}],
            cargo_df=cargo_df,
            vehicle_df=vehicle_df,
            config=config,
            elapsed=float(planning.get("elapsed", 0) or 0),
        )
    legacy_status = "blocked"
    if safe_placements:
        if plan_type == "partial_safe_plan":
            legacy_status = "partial"
        elif str(planning.get("status", "")) == "needs_review":
            legacy_status = "needs_review"
        else:
            legacy_status = "ok"
    final_planning = dict(planning)
    final_planning.update(
        {
            "status": legacy_status,
            "result_df": final_result,
            "unplaced_df": pd.DataFrame(unplaced),
            "post_check": final_post_check,
            "errors": [item["code"] for item in normalized_errors],
            "warnings": [item["code"] for item in normalized_warnings],
        }
    )
    operational = build_operational_decision(
        final_planning,
        cargo_df,
        vehicle_df,
        diagnoses=diagnoses,
    )
    placements = _records(final_result)
    audit = _candidate_audit(
        planning.get("candidate_audit"),
        safe_subset=safe_subset["audit"] if safe_subset else None,
    )
    input_hash, config_hash, sanitized = _audit_hashes(cargo_df, vehicle_df, config)
    result_identity = {
        "status": status,
        "plan_type": plan_type,
        "placements": placements,
        "unplaced": unplaced,
        "post_check": final_post_check,
    }
    trace = _trace_id(input_hash, config_hash, result_identity)
    recovery = _recovery_actions(status, public_unplaced, normalized_errors)
    package = {
        "contract_version": CONTRACT_VERSION,
        "trace_id": trace,
        "status": status,
        "plan_type": plan_type,
        "executable": executable,
        "planner_status": str(planning.get("status") or "unknown"),
        "operational_decision": operational,
        "result_df": public_placements,
        "unplaced_df": public_unplaced,
        "vehicle_plan": public_vehicle_plan,
        "post_check": json_safe(final_post_check if executable else risk_source),
        "rule_risk_report": risk_report,
        "risk_summary": {**risk_summary, "executable": executable},
        "recovery_actions": recovery,
        "metrics": json_safe(planning.get("metrics") or {}),
        "candidate_audit": audit,
        "visualization": {},
        "input_hash": input_hash,
        "config_hash": config_hash,
        "errors": normalized_errors,
        "warnings": normalized_warnings,
        "elapsed": float(planning.get("elapsed", 0) or 0),
        "audit": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "sanitized_config": sanitized,
            "cargo_conservation": public_trajectory,
            "candidate_cargo_conservation": final_trajectory,
            "final_rule_summary": risk_summary,
            "score_policy_provenance": "existing_commercial_score_then_final_safety_gate",
            "fallback_triggered": audit["fallback_triggered"],
            "fallback_succeeded": audit["fallback_succeeded"],
            "fallback_selected": audit["fallback_selected"],
        },
    }
    from src.loadagent.exports.loading_visualization import build_visualization_package

    visualization = build_visualization_package(package, cargo_df, vehicle_df)
    package["visualization"] = visualization
    if executable and not visualization.get("valid"):
        failure = build_system_failure_package(
            [
                {
                    "code": "visualization_validation_failed",
                    "evidence": visualization.get("validation_errors", []),
                }
            ],
            cargo_df=cargo_df,
            vehicle_df=vehicle_df,
            config=config,
            elapsed=float(planning.get("elapsed", 0) or 0),
        )
        failure["visualization"] = visualization
        failure["audit"]["visualization_validation"] = {
            "valid": False,
            "errors": visualization.get("validation_errors", []),
        }
        return json_safe(failure)
    package["audit"]["visualization_validation"] = {
        "valid": bool(visualization.get("valid")),
        "errors": visualization.get("validation_errors", []),
    }
    return json_safe(package)
