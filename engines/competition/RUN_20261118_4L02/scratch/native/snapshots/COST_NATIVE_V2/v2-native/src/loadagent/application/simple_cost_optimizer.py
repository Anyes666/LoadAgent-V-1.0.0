"""演示型固定车辆成本与限时安全方案比较。"""

from __future__ import annotations

from copy import deepcopy
from itertools import combinations
import json
import math
from pathlib import Path
import pickle
import subprocess
import sys
import tempfile
import time
from typing import Callable

import pandas as pd

from src.loadagent.application.decision_package import validate_cargo_trajectory
from src.loadagent.application.fleet_capacity_preselection import (
    build_capacity_feasible_fleet_candidates,
)
from src.loadagent.domain.rules.rule_confirm import get_rule_name
from src.loadagent.domain.rules.rule_engine import run_all_checks


ROOT = Path(__file__).resolve().parents[3]
_R006_FALLBACK_FLAG = "enable_r006_conditional_fallback"
_WORKER_AUDIT_COUNT_FIELDS = (
    "r006_unload_block_event_count",
    "r006_unload_block_cargo_count",
    "r006_unload_block_vehicle_count",
    "r006_relay_success_event_count",
    "r006_relay_success_cargo_count",
)


def _empty_placement() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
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
    )


def _candidate_sets(vehicles: pd.DataFrame, max_vehicles: int, limit: int) -> list[tuple[str, ...]]:
    ranked = vehicles.copy()
    ranked["vehicle_id"] = ranked["vehicle_id"].astype(str)
    ranked["_cost"] = pd.to_numeric(ranked["fixed_cost"], errors="coerce")
    ranked["_volume"] = (
        pd.to_numeric(ranked["inner_length_cm"], errors="coerce")
        * pd.to_numeric(ranked["inner_width_cm"], errors="coerce")
        * pd.to_numeric(ranked["inner_height_cm"], errors="coerce")
    )
    ranked["_weight"] = pd.to_numeric(ranked["max_weight_kg"], errors="coerce")
    shortlist_ids: list[str] = []
    for frame in (
        ranked.sort_values(["_cost", "vehicle_id"], kind="stable").head(10),
        ranked.sort_values(["_volume", "vehicle_id"], ascending=[False, True], kind="stable").head(
            4
        ),
        ranked.sort_values(["_weight", "vehicle_id"], ascending=[False, True], kind="stable").head(
            4
        ),
    ):
        shortlist_ids.extend(frame["vehicle_id"].tolist())
    ids = sorted(set(shortlist_ids))
    cost_by_id = ranked.set_index("vehicle_id")["_cost"].to_dict()
    candidates = [
        candidate
        for count in range(1, min(max_vehicles, len(ids)) + 1)
        for candidate in combinations(ids, count)
    ]
    candidates.sort(
        key=lambda candidate: (
            sum(float(cost_by_id[vehicle_id]) for vehicle_id in candidate),
            len(candidate),
            candidate,
        )
    )
    return candidates[:limit]


def _hard_fail_count(post_check: list[dict]) -> int:
    return sum(1 for row in post_check if row.get("status") == "fail")


def _warning_count(post_check: list[dict]) -> int:
    return sum(1 for row in post_check if row.get("status") in {"warn", "manual_review"})


def _r006_fallback_enabled(options: dict | None) -> bool:
    return isinstance(options, dict) and options.get(_R006_FALLBACK_FLAG) is True


def _build_r006_fallback_config(config: dict) -> dict:
    fallback = deepcopy(config)
    block_space = fallback.setdefault("algorithm", {}).setdefault("block_space", {})
    block_space["enforce_r006_during_placement"] = True
    return fallback


def _r006_fallback_eligibility(
    planning,
    cargo_df: pd.DataFrame,
    config: dict,
    *,
    feature_enabled: bool,
    planner_failure: str,
    primary_timed_out: bool,
    attempted: bool,
    remaining_budget_seconds: float | None,
) -> dict:
    hard_fail_rules: list[str] = []

    def outcome(code: str) -> dict:
        return {
            "eligible": code == "eligible",
            "outcome_code": code,
            "primary_hard_fail_rules": hard_fail_rules,
        }

    if feature_enabled is not True:
        return outcome("feature_disabled")
    if primary_timed_out:
        return outcome("primary_timeout")

    planning_input_invalid = isinstance(planning, dict) and (
        planning.get("error_code") == "input_validation_failed"
        or (
            isinstance(planning.get("errors"), (list, tuple, set))
            and "input_validation_failed" in planning["errors"]
        )
    )
    if planner_failure == "input_validation_failed" or planning_input_invalid:
        return outcome("primary_input_invalid")
    if planner_failure:
        return outcome("primary_solver_failure")

    checked = (
        isinstance(planning, dict)
        and isinstance(planning.get("result_df"), pd.DataFrame)
        and isinstance(planning.get("unplaced_df"), pd.DataFrame)
        and isinstance(planning.get("post_check"), list)
    )
    if not checked:
        return outcome("primary_not_postchecked")

    post_check = planning["post_check"]
    for row in post_check:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("rule_id"), str)
            or not row["rule_id"].strip()
            or not isinstance(row.get("status"), str)
        ):
            return outcome("primary_not_postchecked")
    hard_fail_rules = sorted({row["rule_id"] for row in post_check if row["status"] == "fail"})

    result_df = planning["result_df"]
    unplaced_df = planning["unplaced_df"]
    if len(result_df) != len(cargo_df) or len(unplaced_df) != 0:
        return outcome("primary_not_complete")

    id_groups: list[list[str]] = []
    for frame in (cargo_df, result_df, unplaced_df):
        if "cargo_id" not in frame:
            return outcome("invalid_cargo_trajectory")
        ids: list[str] = []
        for value in frame["cargo_id"]:
            if value is None or pd.isna(value):
                return outcome("invalid_cargo_trajectory")
            cargo_id = str(value)
            if not cargo_id.strip():
                return outcome("invalid_cargo_trajectory")
            ids.append(cargo_id)
        if len(ids) != len(set(ids)):
            return outcome("invalid_cargo_trajectory")
        id_groups.append(ids)
    input_ids, placed_ids, unplaced_ids = map(set, id_groups)
    if input_ids != placed_ids | unplaced_ids or placed_ids & unplaced_ids:
        return outcome("invalid_cargo_trajectory")

    if set(hard_fail_rules) != {"R006"}:
        return outcome("primary_not_only_r006_hard_fail")

    algorithm = config.get("algorithm") if isinstance(config, dict) else None
    block_space = algorithm.get("block_space") if isinstance(algorithm, dict) else None
    if isinstance(block_space, dict) and block_space.get("enforce_r006_during_placement") is True:
        return outcome("r006_filter_already_enabled")

    if "unload_seq" not in cargo_df:
        return outcome("invalid_unload_sequence")
    unload_sequence = pd.to_numeric(cargo_df["unload_seq"], errors="coerce")
    if unload_sequence.isna().any() or not all(
        math.isfinite(float(value)) for value in unload_sequence
    ):
        return outcome("invalid_unload_sequence")
    if len(set(unload_sequence.tolist())) < 2:
        return outcome("insufficient_unload_groups")
    if attempted:
        return outcome("already_attempted")
    if remaining_budget_seconds is not None and (
        not math.isfinite(float(remaining_budget_seconds)) or float(remaining_budget_seconds) <= 0
    ):
        return outcome("deadline_exhausted")
    return outcome("eligible")


def _rule_name_zh(rule_id: str) -> str:
    if rule_id == "R006":
        return "卸货顺序冲突"
    return get_rule_name(rule_id)


def _violation_cargo_ids(value) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item)]
    return [item.strip() for item in str(value or "").split("&") if item.strip()]


def _hard_rule_failures(post_check: list[dict]) -> list[dict]:
    failures = []
    for check in post_check:
        if not isinstance(check, dict) or check.get("status") != "fail":
            continue
        rule_id = str(check.get("rule_id", "unknown"))
        violations = check.get("violations") or [{}]
        for violation in violations:
            violation = violation if isinstance(violation, dict) else {}
            failures.append(
                {
                    "rule_id": rule_id,
                    "rule_name_zh": _rule_name_zh(rule_id),
                    "vehicle_id": str(violation.get("vehicle_id", "") or ""),
                    "cargo_ids": _violation_cargo_ids(
                        violation.get("cargo_ids", violation.get("cargo_id"))
                    ),
                    "reason_zh": str(
                        violation.get(
                            "reason_zh", violation.get("problem", "该候选未通过安全规则。")
                        )
                    ),
                    "recommendation_zh": str(
                        violation.get(
                            "recommendation_zh", violation.get("suggestion", "请人工复核该规则。")
                        )
                    ),
                }
            )
    return failures


def _audit_evidence(audit: list[dict], safe_incumbent_found: bool) -> dict:
    completed = [row for row in audit if row.get("checked")]
    completed_unsafe = [row for row in completed if not row.get("safe")]
    rejected = [row for row in audit if not row.get("safe")]
    failures = []
    seen = set()
    for row in completed_unsafe:
        for failure in row.get("hard_failures") or []:
            key = json.dumps(failure, ensure_ascii=False, sort_keys=True, allow_nan=False)
            if key not in seen:
                seen.add(key)
                failures.append(failure)
    return {
        "geometry_completed": bool(completed),
        "completed_post_check": bool(completed),
        "safe_incumbent_found": bool(safe_incumbent_found),
        "completed_candidate_count": len(completed),
        "completed_unsafe_candidate_count": len(completed_unsafe),
        "rejected_candidate_count": len(rejected),
        "blocking_rules": sorted({failure["rule_id"] for failure in failures}),
        "rule_failures": failures,
    }


def _no_safe_error_code(audit: list[dict], exhausted: bool) -> str:
    if exhausted:
        return "no_safe_plan_within_time_budget"
    if any(row.get("rejected_reason") == "cargo_trajectory_invalid" for row in audit):
        return "invalid_candidate_cargo_trajectory"
    if any(row.get("checked") and not row.get("safe") for row in audit):
        return "all_candidates_rejected_by_safety_rules"
    if audit and all(not row.get("checked") for row in audit):
        return "planner_execution_failed"
    return "no_safe_plan_within_time_budget"


def _selected_ids(result_df: pd.DataFrame) -> list[str]:
    if result_df.empty or "vehicle_id" not in result_df:
        return []
    return sorted(set(result_df["vehicle_id"].dropna().astype(str)))


def _utilization(
    cargo_df: pd.DataFrame,
    vehicles: pd.DataFrame,
    result_df: pd.DataFrame,
    selected_ids: list[str],
) -> tuple[float, float, list[dict]]:
    selected = vehicles[vehicles["vehicle_id"].astype(str).isin(selected_ids)].copy()
    selected["vehicle_id"] = selected["vehicle_id"].astype(str)
    cargo = cargo_df.copy()
    cargo["cargo_id"] = cargo["cargo_id"].astype(str)
    placed = result_df.copy()
    if not placed.empty:
        placed["cargo_id"] = placed["cargo_id"].astype(str)
        placed["vehicle_id"] = placed["vehicle_id"].astype(str)
    total_vehicle_volume = (
        pd.to_numeric(selected.get("inner_length_cm"), errors="coerce").fillna(0)
        * pd.to_numeric(selected.get("inner_width_cm"), errors="coerce").fillna(0)
        * pd.to_numeric(selected.get("inner_height_cm"), errors="coerce").fillna(0)
    ).sum()
    total_vehicle_weight = (
        pd.to_numeric(selected.get("max_weight_kg"), errors="coerce").fillna(0).sum()
    )
    placed_volume = (
        (
            pd.to_numeric(placed.get("dim_x"), errors="coerce").fillna(0)
            * pd.to_numeric(placed.get("dim_y"), errors="coerce").fillna(0)
            * pd.to_numeric(placed.get("dim_z"), errors="coerce").fillna(0)
        ).sum()
        if not placed.empty
        else 0.0
    )
    placed_ids = set(placed["cargo_id"]) if not placed.empty else set()
    placed_weight = (
        pd.to_numeric(cargo[cargo["cargo_id"].isin(placed_ids)].get("weight_kg"), errors="coerce")
        .fillna(0)
        .sum()
        if placed_ids
        else 0.0
    )
    aggregate_volume = float(placed_volume / total_vehicle_volume) if total_vehicle_volume else 0.0
    aggregate_weight = float(placed_weight / total_vehicle_weight) if total_vehicle_weight else 0.0

    per_vehicle = []
    cargo_weights = cargo.set_index("cargo_id")["weight_kg"].to_dict()
    for _, vehicle in selected.sort_values("vehicle_id", kind="stable").iterrows():
        vehicle_id = str(vehicle["vehicle_id"])
        rows = placed[placed["vehicle_id"] == vehicle_id]
        used_volume = (
            (
                pd.to_numeric(rows.get("dim_x"), errors="coerce").fillna(0)
                * pd.to_numeric(rows.get("dim_y"), errors="coerce").fillna(0)
                * pd.to_numeric(rows.get("dim_z"), errors="coerce").fillna(0)
            ).sum()
            if not rows.empty
            else 0.0
        )
        used_weight = sum(
            float(cargo_weights.get(cargo_id, 0) or 0) for cargo_id in rows.get("cargo_id", [])
        )
        capacity_volume = float(
            vehicle["inner_length_cm"] * vehicle["inner_width_cm"] * vehicle["inner_height_cm"]
        )
        capacity_weight = float(vehicle["max_weight_kg"])
        per_vehicle.append(
            {
                "vehicle_id": vehicle_id,
                "volume_utilization": float(used_volume / capacity_volume)
                if capacity_volume
                else 0.0,
                "weight_utilization": float(used_weight / capacity_weight)
                if capacity_weight
                else 0.0,
                "placed_count": len(rows),
            }
        )
    return aggregate_volume, aggregate_weight, per_vehicle


def _cost_breakdown(vehicles: pd.DataFrame, selected_ids: list[str]) -> tuple[list[dict], float]:
    selected = vehicles[vehicles["vehicle_id"].astype(str).isin(selected_ids)].copy()
    selected["vehicle_id"] = selected["vehicle_id"].astype(str)
    rows = []
    for _, vehicle in selected.sort_values("vehicle_id", kind="stable").iterrows():
        rows.append(
            {
                "vehicle_id": str(vehicle["vehicle_id"]),
                "vehicle_type_id": str(vehicle.get("vehicle_type_id", "")),
                "fixed_cost": float(vehicle["fixed_cost"]),
            }
        )
    return rows, float(sum(row["fixed_cost"] for row in rows))


def _evaluate_candidate(
    planning,
    cargo_df: pd.DataFrame,
    vehicle_by_id: pd.DataFrame,
    candidate_ids: tuple[str, ...],
    *,
    runtime: float,
    planner_failure: str,
    audit_index: int,
) -> tuple[dict, dict | None]:
    checked = (
        isinstance(planning, dict)
        and isinstance(planning.get("post_check"), list)
        and all(
            isinstance(row, dict)
            and isinstance(row.get("rule_id"), str)
            and bool(row["rule_id"].strip())
            and isinstance(row.get("status"), str)
            for row in planning["post_check"]
        )
        and isinstance(planning.get("result_df"), pd.DataFrame)
        and isinstance(planning.get("unplaced_df"), pd.DataFrame)
    )
    row = {
        "evaluated_vehicle_ids": list(candidate_ids),
        "selected_vehicle_ids": [],
        "placed_count": 0,
        "unplaced_count": len(cargo_df),
        "safe": False,
        "complete": False,
        "checked": checked,
        "selected": False,
        "vehicle_cost": None,
        "volume_utilization": None,
        "weight_utilization": None,
        "warning_count": 0,
        "runtime_seconds": runtime,
        "rejected_reason": planner_failure or ("unchecked_planner_result" if not checked else ""),
        "hard_failures": [],
        "cargo_trajectory_valid": False,
        "cargo_trajectory_errors": [],
    }
    if not checked:
        return row, None

    result_df = planning["result_df"].copy()
    unplaced_df = planning["unplaced_df"].copy()
    trajectory = validate_cargo_trajectory(cargo_df, result_df, unplaced_df)
    row["cargo_trajectory_valid"] = bool(trajectory["valid"])
    row["cargo_trajectory_errors"] = list(trajectory["errors"])
    if not trajectory["valid"]:
        row["rejected_reason"] = "cargo_trajectory_invalid"
        return row, None
    post_check = planning["post_check"]
    selected_ids = _selected_ids(result_df)
    hard_fail_count = _hard_fail_count(post_check)
    warnings = _warning_count(post_check)
    hard_failures = _hard_rule_failures(post_check)
    placed_count = len(result_df)
    unplaced_count = len(unplaced_df)
    safe = hard_fail_count == 0 and placed_count > 0
    complete = safe and unplaced_count == 0 and placed_count == len(cargo_df)
    breakdown, total_cost = _cost_breakdown(vehicle_by_id, selected_ids)
    volume_util, weight_util, per_vehicle = _utilization(
        cargo_df, vehicle_by_id, result_df, selected_ids
    )
    row.update(
        {
            "selected_vehicle_ids": selected_ids,
            "placed_count": placed_count,
            "unplaced_count": unplaced_count,
            "safe": safe,
            "complete": complete,
            "vehicle_cost": total_cost,
            "volume_utilization": volume_util,
            "weight_utilization": weight_util,
            "warning_count": warnings,
            "hard_failures": hard_failures,
            "rejected_reason": "hard_rule_fail"
            if hard_fail_count
            else ("no_cargo_placed" if not safe else ""),
        }
    )
    if not safe:
        return row, None

    score = (
        0,
        0,
        0 if complete else 1,
        -placed_count,
        unplaced_count,
        total_cost,
        len(selected_ids),
        -weight_util,
        -volume_util,
        warnings,
        runtime,
        tuple(selected_ids),
    )
    return row, {
        "score": score,
        "planning": planning,
        "selected_ids": selected_ids,
        "breakdown": breakdown,
        "total_cost": total_cost,
        "volume_util": volume_util,
        "weight_util": weight_util,
        "per_vehicle": per_vehicle,
        "hard_fail_count": hard_fail_count,
        "complete": complete,
        "audit_index": audit_index,
        "runtime": runtime,
    }


def _blocked_result(
    error_code: str,
    audit: list[dict],
    elapsed: float,
    exhausted: bool,
    capacity_preselection: dict | None = None,
    unplaced_df: pd.DataFrame | None = None,
) -> dict:
    evidence = _audit_evidence(audit, safe_incumbent_found=False)
    return {
        "status": "blocked",
        "error_code": error_code,
        "errors": [error_code],
        "warnings": [],
        "selected_vehicle_ids": [],
        "selected_vehicle_count": 0,
        "vehicle_cost_breakdown": [],
        "total_vehicle_cost": 0.0,
        "aggregate_volume_utilization": 0.0,
        "aggregate_weight_utilization": 0.0,
        "per_vehicle_utilization": [],
        "hard_fail_count": len(evidence["blocking_rules"]),
        "result_df": _empty_placement(),
        "unplaced_df": unplaced_df.copy()
        if isinstance(unplaced_df, pd.DataFrame)
        else pd.DataFrame(),
        "post_check": [],
        "metrics": {},
        "candidate_audit": audit,
        "elapsed": elapsed,
        "time_budget_exhausted": exhausted,
        "result_is_incumbent": False,
        "unchecked_incumbents_returned": 0,
        "capacity_preselection": capacity_preselection,
        **evidence,
    }


def _validated_worker_audit(audit) -> tuple[dict | None, bool, str]:
    if not isinstance(audit, dict):
        return None, False, "worker_audit_invalid"
    evidence_valid = audit.get("audit_evidence_valid")
    required_shape_valid = (
        audit.get("audit_source") == "blockspace_worker_sidecar"
        and audit.get("capture_requested") is True
        and audit.get("capture_completed") is True
        and isinstance(evidence_valid, bool)
        and isinstance(audit.get("audit_error_code"), str)
        and isinstance(audit.get("solver_calls"), list)
        and all(field in audit for field in _WORKER_AUDIT_COUNT_FIELDS)
    )
    if not required_shape_valid:
        return None, False, "worker_audit_invalid"
    error_code = audit["audit_error_code"]
    counts = [audit[field] for field in _WORKER_AUDIT_COUNT_FIELDS]
    if evidence_valid:
        solver_calls = audit["solver_calls"]
        solver_calls_valid = bool(solver_calls) and all(
            isinstance(call, dict)
            and isinstance(call.get("solve_index"), int)
            and not isinstance(call["solve_index"], bool)
            and call["solve_index"] > 0
            and isinstance(call.get("vehicle_id"), str)
            and bool(call["vehicle_id"].strip())
            and all(
                isinstance(call.get(field), list)
                for field in (
                    "input_cargo_ids",
                    "placed_cargo_ids",
                    "unplaced_cargo_ids",
                    "r006_blocked_cargo_ids",
                    "unplaced_reasons",
                )
            )
            and isinstance(call.get("solver_status"), str)
            for call in solver_calls
        )
        counts_valid = all(
            isinstance(count, int) and not isinstance(count, bool) and count >= 0
            for count in counts
        )
        if error_code or not counts_valid or not solver_calls_valid:
            return None, False, "worker_audit_invalid"
        return audit, True, ""
    if not error_code or any(count is not None for count in counts):
        return None, False, "worker_audit_invalid"
    return audit, False, error_code


def _run_default_planner_with_timeout(
    cargo_path: Path,
    vehicle_path: Path,
    config: dict,
    *,
    timeout_seconds: float | None,
    work_directory: Path,
    capture_r006_relay_audit: bool = False,
    worker_audit_sink: dict | None = None,
) -> tuple[dict | None, str, bool]:
    """Run the real Planner in a killable worker process."""

    def write_audit_status(audit, valid: bool, error_code: str) -> None:
        if worker_audit_sink is not None:
            worker_audit_sink.update(
                {
                    "worker_audit": audit,
                    "worker_audit_valid": valid,
                    "worker_audit_error_code": error_code,
                }
            )

    config_path = work_directory / "planner_config.json"
    output_path = work_directory / "planner_result.pkl"
    checkpoint_path = work_directory / "planner_safe_checkpoint.pkl"
    config_path.write_text(
        json.dumps(config, ensure_ascii=False, sort_keys=True, allow_nan=False),
        encoding="utf-8",
    )
    if output_path.exists():
        output_path.unlink()
    if checkpoint_path.exists():
        checkpoint_path.unlink()
    command = [
        sys.executable,
        "-m",
        "src.simple_cost_planner_worker",
        "--cargo",
        str(cargo_path),
        "--vehicles",
        str(vehicle_path),
        "--config",
        str(config_path),
        "--output",
        str(output_path),
    ]
    if capture_r006_relay_audit:
        command.append("--capture-r006-relay-audit")
    process = subprocess.Popen(
        command,
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        if timeout_seconds is None:
            _, stderr = process.communicate()
        else:
            _, stderr = process.communicate(timeout=max(timeout_seconds, 0.001))
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        if capture_r006_relay_audit:
            write_audit_status(None, False, "worker_audit_unavailable")
        if checkpoint_path.is_file():
            try:
                with checkpoint_path.open("rb") as stream:
                    checkpoint = pickle.load(stream)
                if (
                    isinstance(checkpoint, dict)
                    and checkpoint.get("ok") is True
                    and checkpoint.get("safe_checkpoint") is True
                    and isinstance(checkpoint.get("result"), dict)
                ):
                    result = dict(checkpoint["result"])
                    result.update(
                        {
                            "time_budget_exhausted": True,
                            "result_is_incumbent": True,
                            "completed_post_check": True,
                            "safe_incumbent_found": True,
                            "unchecked_incumbents_returned": 0,
                        }
                    )
                    return result, "planner_call_timeout_safe_checkpoint", True
            except (OSError, pickle.UnpicklingError, EOFError):
                pass
        return None, "planner_call_timeout", True
    if process.returncode != 0 or not output_path.is_file():
        if capture_r006_relay_audit:
            write_audit_status(None, False, "worker_audit_unavailable")
        detail = stderr.decode("utf-8", errors="replace").strip()[:200]
        return None, f"planner_worker_failed:{detail}" if detail else "planner_worker_failed", False
    try:
        with output_path.open("rb") as stream:
            payload = pickle.load(stream)
    except (pickle.UnpicklingError, EOFError):
        if capture_r006_relay_audit:
            write_audit_status(None, False, "worker_audit_unavailable")
        return None, "planner_worker_failed:invalid_payload", False
    if not isinstance(payload, dict) or not payload.get("ok"):
        if capture_r006_relay_audit:
            write_audit_status(None, False, "worker_audit_unavailable")
        error_type = (
            payload.get("error_type", "unknown") if isinstance(payload, dict) else "invalid_payload"
        )
        return None, f"planner_worker_failed:{error_type}", False
    if capture_r006_relay_audit:
        if "worker_audit" not in payload:
            write_audit_status(None, False, "worker_audit_missing")
        else:
            write_audit_status(*_validated_worker_audit(payload["worker_audit"]))
    return payload.get("result"), "", False


_TIMEOUT_INCUMBENT_MIN_CARGO = 250
_TIMEOUT_INCUMBENT_MIN_BUDGET_SECONDS = 3.0
# A prefix that fits in one truck is not a useful multi-vehicle incumbent.
# Keep the probe bounded, but make it large enough to cross several vehicle
# capacities on the large batches for which this fallback is enabled.
_TIMEOUT_INCUMBENT_PREFIX_MAX = 300
_TIMEOUT_INCUMBENT_PREFIX_FRACTION = 0.25
_TIMEOUT_INCUMBENT_SHORT_BUDGET_SECONDS = 10.0
_TIMEOUT_INCUMBENT_SHORT_PREFIX_MAX = 600
_TIMEOUT_INCUMBENT_SHORT_PREFIX_FRACTION = 0.40


def _timeout_incumbent_reserve_seconds(time_budget_seconds: float) -> float:
    """Keep a bounded slice of a finite budget for a checked partial plan."""
    if time_budget_seconds < _TIMEOUT_INCUMBENT_MIN_BUDGET_SECONDS:
        return 0.0
    if time_budget_seconds <= _TIMEOUT_INCUMBENT_SHORT_BUDGET_SECONDS:
        return min(5.0, max(2.0, float(time_budget_seconds) * 0.5))
    return min(2.0, max(1.0, float(time_budget_seconds) * 0.25))


def _timeout_incumbent_prefix_limits(time_budget_seconds: float) -> tuple[float, int]:
    if time_budget_seconds <= _TIMEOUT_INCUMBENT_SHORT_BUDGET_SECONDS:
        return (
            _TIMEOUT_INCUMBENT_SHORT_PREFIX_FRACTION,
            _TIMEOUT_INCUMBENT_SHORT_PREFIX_MAX,
        )
    return _TIMEOUT_INCUMBENT_PREFIX_FRACTION, _TIMEOUT_INCUMBENT_PREFIX_MAX


def _run_timeout_prefix_incumbent(
    cargo_df: pd.DataFrame,
    vehicle_by_id: pd.DataFrame,
    candidate_ids: tuple[str, ...],
    options: dict,
    *,
    reserve_seconds: float,
    prefix_fraction: float = _TIMEOUT_INCUMBENT_PREFIX_FRACTION,
    prefix_max: int = _TIMEOUT_INCUMBENT_PREFIX_MAX,
    work_directory: Path,
) -> tuple[dict | None, str, bool]:
    """Build a checked partial plan for large batches before the main search.

    The prefix is an explicit incumbent scope.  Every remaining input cargo row
    is copied into ``unplaced_df`` so the caller can still enforce piece
    conservation and report a partial result accurately.
    """
    if reserve_seconds <= 0 or not candidate_ids:
        return None, "timeout_incumbent_not_attempted", False
    full_ids = cargo_df.get("cargo_id")
    if full_ids is None:
        return None, "timeout_incumbent_missing_cargo_id", False
    full_ids = full_ids.astype(str)
    if full_ids.empty or full_ids.duplicated().any():
        return None, "timeout_incumbent_invalid_cargo_identity", False

    prefix_count = min(
        int(prefix_max),
        max(8, int(math.ceil(len(cargo_df) * float(prefix_fraction)))),
    )
    prefix = cargo_df.loc[~full_ids.duplicated()].head(prefix_count).copy()
    if prefix.empty:
        return None, "timeout_incumbent_empty_prefix", False
    candidate_set = set(str(value) for value in candidate_ids)
    candidate_vehicles = vehicle_by_id[
        vehicle_by_id["vehicle_id"].astype(str).isin(candidate_set)
    ].copy()
    if candidate_vehicles.empty:
        return None, "timeout_incumbent_missing_vehicle", False

    prefix_cargo_path = work_directory / "timeout_incumbent_cargo.csv"
    prefix_vehicle_path = work_directory / "timeout_incumbent_vehicles.csv"
    prefix.to_csv(prefix_cargo_path, index=False, encoding="utf-8-sig")
    candidate_vehicles.to_csv(prefix_vehicle_path, index=False, encoding="utf-8-sig")
    config = {
        "algorithm": {"mode": "block_space"},
        "vehicle_strategy": "greedy_sequential",
        "vehicle_search": True,
        "greedy_multi_vehicle_chain": len(candidate_ids) > 1,
    }
    config.update(deepcopy(options))
    started = time.monotonic()
    planning, failure, timed_out = _run_default_planner_with_timeout(
        prefix_cargo_path,
        prefix_vehicle_path,
        config,
        timeout_seconds=reserve_seconds,
        work_directory=work_directory,
    )
    runtime = max(time.monotonic() - started, 0.0)
    if not isinstance(planning, dict):
        return None, failure or "timeout_incumbent_planner_failed", timed_out
    prefix_result = planning.get("result_df")
    prefix_unplaced = planning.get("unplaced_df")
    if (
        not isinstance(prefix_result, pd.DataFrame)
        or not isinstance(prefix_unplaced, pd.DataFrame)
        or prefix_result.empty
        or "cargo_id" not in prefix_result.columns
    ):
        return None, "timeout_incumbent_no_checked_placement", timed_out

    placed_ids = prefix_result["cargo_id"].astype(str)
    if placed_ids.duplicated().any() or not set(placed_ids).issubset(set(full_ids)):
        return None, "timeout_incumbent_invalid_placement_identity", timed_out
    prefix_unplaced = prefix_unplaced.copy()
    if "cargo_id" not in prefix_unplaced.columns:
        prefix_unplaced["cargo_id"] = pd.Series(dtype=str)
    prefix_unplaced["cargo_id"] = prefix_unplaced["cargo_id"].astype(str)
    prefix_unplaced = prefix_unplaced[
        ~prefix_unplaced["cargo_id"].duplicated() & prefix_unplaced["cargo_id"].isin(set(full_ids))
    ].copy()
    known_unplaced = set(prefix_unplaced["cargo_id"])
    remaining = cargo_df[~full_ids.isin(set(placed_ids) | known_unplaced)].copy()
    if not remaining.empty:
        remaining["unplaced_reason"] = "timeout_incumbent_not_attempted"
    unplaced = pd.concat([prefix_unplaced, remaining], ignore_index=True, sort=False)
    unplaced = unplaced.drop_duplicates(subset=["cargo_id"], keep="first")

    rules = config.get("rules") if isinstance(config.get("rules"), dict) else {}
    post_check = run_all_checks(
        cargo_df,
        candidate_vehicles,
        prefix_result,
        enabled=rules.get("enabled"),
        heavy_threshold=float(rules.get("heavy_threshold_kg", 200.0)),
    )
    hard_fail_count = _hard_fail_count(post_check)
    warning_count = _warning_count(post_check)
    if hard_fail_count:
        return None, "timeout_incumbent_hard_rule_fail", timed_out
    metrics = dict(planning.get("metrics") or {})
    metrics.update(
        {
            "timeout_incumbent": True,
            "timeout_incumbent_prefix_count": int(len(prefix)),
            "timeout_incumbent_total_count": int(len(cargo_df)),
            "timeout_incumbent_runtime_seconds": float(runtime),
        }
    )
    combined = {
        "status": "needs_review" if warning_count else "partial",
        "errors": [],
        "warnings": list(planning.get("warnings") or []),
        "result_df": prefix_result.reset_index(drop=True),
        "unplaced_df": unplaced.reset_index(drop=True),
        "post_check": post_check,
        "metrics": metrics,
        "candidate_audit": {
            "search_method": "timeout_prefix_incumbent",
            "prefix_count": int(len(prefix)),
            "total_count": int(len(cargo_df)),
            "candidate_vehicle_ids": list(candidate_ids),
        },
        "elapsed": runtime,
        "time_budget_exhausted": bool(planning.get("time_budget_exhausted")),
        "completed_post_check": True,
        "safe_incumbent_found": True,
        "unchecked_incumbents_returned": 0,
    }
    return combined, "", timed_out


def optimize_available_vehicle_plan(
    cargo_df: pd.DataFrame,
    available_vehicle_df: pd.DataFrame,
    *,
    time_budget_seconds: float | None,
    planner_options: dict | None = None,
    planner_runner: Callable | None = None,
    monotonic: Callable[[], float] | None = None,
    max_planner_calls: int = 30,
    max_vehicles: int | None = None,
) -> dict:
    """在统一时间预算内比较已完成真实后检的车辆方案。"""
    unlimited = time_budget_seconds is None
    if not unlimited and (
        not math.isfinite(float(time_budget_seconds)) or float(time_budget_seconds) <= 0
    ):
        return _blocked_result("invalid_time_budget", [], 0.0, False, unplaced_df=cargo_df)
    if available_vehicle_df.empty:
        return _blocked_result("no_available_valid_vehicle", [], 0.0, False, unplaced_df=cargo_df)
    options = deepcopy(planner_options or {})
    r006_fallback_enabled = _r006_fallback_enabled(options)
    options.pop(_R006_FALLBACK_FLAG, None)
    use_default_worker = planner_runner is None
    legacy_prefix_reuse_requested = options.pop("reuse_safe_vehicle_prefix", False) is True
    clock = monotonic or time.monotonic
    started = clock()
    deadline = None if unlimited else started + float(time_budget_seconds)
    last_now = started
    candidate_limit = max(int(max_planner_calls), 1)
    full_fleet_ids = tuple(sorted(available_vehicle_df["vehicle_id"].astype(str)))
    capacity_preselection = None
    if max_vehicles is None:
        capacity_preselection = build_capacity_feasible_fleet_candidates(
            cargo_df,
            available_vehicle_df,
            max_candidates=candidate_limit,
        )
        partial_fallback_errors = {
            "available_fleet_capacity_insufficient",
            "available_fleet_lane_length_insufficient",
            "cargo_item_has_no_compatible_vehicle",
            "no_capacity_feasible_fleet_candidate",
        }
        preselection_errors = set(capacity_preselection.get("errors") or [])
        if capacity_preselection["status"] != "ok" and not (
            preselection_errors and preselection_errors <= partial_fallback_errors
        ):
            return _blocked_result(
                "no_capacity_feasible_fleet",
                [],
                0.0,
                False,
                capacity_preselection,
                cargo_df,
            )
        if (
            capacity_preselection["status"] != "ok"
            and "cargo_item_has_no_compatible_vehicle" in preselection_errors
        ):
            incompatible_ids = {
                str(cargo_id)
                for cargo_id in (
                    (capacity_preselection.get("candidate_generation_audit") or {}).get(
                        "incompatible_cargo_ids"
                    )
                    or []
                )
            }
            input_ids = {
                str(cargo_id)
                for cargo_id in cargo_df.get("cargo_id", pd.Series(dtype=object)).tolist()
            }
            if input_ids and input_ids <= incompatible_ids:
                return _blocked_result(
                    "no_capacity_feasible_fleet",
                    [],
                    0.0,
                    False,
                    capacity_preselection,
                    cargo_df,
                )
        if capacity_preselection["status"] == "ok":
            candidates = [
                tuple(candidate["vehicle_ids"])
                for candidate in capacity_preselection["fleet_candidates"]
            ]
        else:
            all_available = full_fleet_ids
            candidates = [all_available]
            candidates.extend(
                candidate
                for candidate in _candidate_sets(
                    available_vehicle_df,
                    max(len(available_vehicle_df), 1),
                    candidate_limit,
                )
                if candidate != all_available
            )
            candidates = candidates[:candidate_limit]
    else:
        candidates = _candidate_sets(
            available_vehicle_df, max(int(max_vehicles), 1), candidate_limit
        )
    if len(cargo_df) >= 500 and len(candidates) > 1:
        candidates = sorted(
            candidates,
            key=lambda vehicle_ids: (-len(vehicle_ids), tuple(vehicle_ids)),
        )
        if isinstance(capacity_preselection, dict):
            generation_audit = capacity_preselection.setdefault("candidate_generation_audit", {})
            generation_audit["planner_candidate_order"] = "large_batch_full_fleet_first"
    vehicle_by_id = available_vehicle_df.copy()
    vehicle_by_id["vehicle_id"] = vehicle_by_id["vehicle_id"].astype(str)
    audit: list[dict] = []
    safe_candidates: list[dict] = []
    exhausted = False

    with tempfile.TemporaryDirectory(prefix="loadagent_simple_vehicle_") as directory:
        cargo_path = Path(directory) / "cargo.csv"
        vehicle_path = Path(directory) / "vehicles.csv"
        cargo_df.to_csv(cargo_path, index=False, encoding="utf-8-sig")

        # Large batches reserve a small, killable worker window for a checked
        # partial incumbent.  This keeps timeout responses actionable without
        # changing the candidate ranking for ordinary-sized batches.
        if (
            use_default_worker
            and not unlimited
            and not r006_fallback_enabled
            and len(cargo_df) >= _TIMEOUT_INCUMBENT_MIN_CARGO
        ):
            reserve_seconds = _timeout_incumbent_reserve_seconds(float(time_budget_seconds))
            if reserve_seconds > 0 and candidates:
                prefix_fraction, prefix_max = _timeout_incumbent_prefix_limits(
                    float(time_budget_seconds)
                )
                seed_started = clock()
                seed_planning, seed_failure, seed_timed_out = _run_timeout_prefix_incumbent(
                    cargo_df,
                    vehicle_by_id,
                    tuple(candidates[0]),
                    options,
                    reserve_seconds=reserve_seconds,
                    prefix_fraction=prefix_fraction,
                    prefix_max=prefix_max,
                    work_directory=Path(directory),
                )
                seed_runtime = max(clock() - seed_started, 0.0)
                seed_row, seed_candidate = _evaluate_candidate(
                    seed_planning,
                    cargo_df,
                    vehicle_by_id,
                    tuple(candidates[0]),
                    runtime=seed_runtime,
                    planner_failure=seed_failure,
                    audit_index=len(audit),
                )
                seed_row.update(
                    {
                        "candidate_kind": "timeout_prefix_incumbent",
                        "timeout_incumbent_reserve_seconds": reserve_seconds,
                        "timeout_incumbent_prefix_fraction": prefix_fraction,
                        "timeout_incumbent_prefix_max": prefix_max,
                        "timeout_incumbent_timed_out": bool(seed_timed_out),
                    }
                )
                audit.append(seed_row)
                if seed_candidate is not None:
                    safe_candidates.append(seed_candidate)

        for candidate_index, candidate_ids in enumerate(candidates, start=1):
            candidate_input_cost = float(
                vehicle_by_id[vehicle_by_id["vehicle_id"].isin(candidate_ids)]["fixed_cost"].sum()
            )
            last_now = clock()
            if deadline is not None and last_now >= deadline:
                exhausted = True
                break
            candidate_vehicles = vehicle_by_id[
                vehicle_by_id["vehicle_id"].isin(candidate_ids)
            ].copy()
            candidate_vehicles.to_csv(vehicle_path, index=False, encoding="utf-8-sig")
            config = {
                "algorithm": {"mode": "block_space"},
                "vehicle_strategy": "greedy_sequential",
                "vehicle_search": True,
                "greedy_multi_vehicle_chain": len(candidate_ids) > 1,
            }
            if len(cargo_df) >= 500:
                config["packing_strategy"] = "protected_staged"
                config["sorting_strategy"] = "protected_layers_full_middle"
                config["protected_top_height_cm"] = 100.0
                config["expanded_candidate_positions"] = True
                config["global_replan"] = True
                config["global_replan_max_attempts"] = 2
                config["global_replan_order_strategies"] = [
                    "large_first",
                    "cost_capacity_balance",
                ]
                if len(candidate_ids) == len(full_fleet_ids) and set(candidate_ids) == set(
                    full_fleet_ids
                ):
                    config["regular_lane_patterns"] = {
                        "enabled": True,
                        "time_limit_seconds": 15.0,
                    }
            config.update(options)
            call_started = clock()
            planner_failure = ""
            call_timed_out = False
            if use_default_worker:
                planning, planner_failure, call_timed_out = _run_default_planner_with_timeout(
                    cargo_path,
                    vehicle_path,
                    config,
                    timeout_seconds=(
                        None if deadline is None else max(deadline - call_started, 0.001)
                    ),
                    work_directory=Path(directory),
                )
            else:
                planning = planner_runner(
                    str(cargo_path),
                    str(vehicle_path),
                    config=config,
                )
            last_now = clock()
            runtime = max(last_now - call_started, 0.0)
            row, safe_candidate = _evaluate_candidate(
                planning,
                cargo_df,
                vehicle_by_id,
                candidate_ids,
                runtime=runtime,
                planner_failure=planner_failure,
                audit_index=len(audit),
            )
            if use_default_worker or legacy_prefix_reuse_requested:
                row.update(
                    {
                        "global_replan": True,
                        "safe_prefix_reused": False,
                        "legacy_prefix_reuse_requested": legacy_prefix_reuse_requested,
                    }
                )
            checked = row["checked"]
            eligibility = None
            fallback_started = None
            remaining = None
            if r006_fallback_enabled:
                fallback_started = clock()
                last_now = fallback_started
                remaining = None if deadline is None else deadline - fallback_started
                eligibility = _r006_fallback_eligibility(
                    planning,
                    cargo_df,
                    config,
                    feature_enabled=True,
                    planner_failure=planner_failure,
                    primary_timed_out=call_timed_out,
                    attempted=False,
                    remaining_budget_seconds=remaining,
                )
                primary_candidate_id = f"candidate-{candidate_index}-primary"
                fallback_candidate_id = f"candidate-{candidate_index}-r006-fallback"
                row.update(
                    {
                        "candidate_kind": "primary",
                        "primary_candidate_id": primary_candidate_id,
                        "r006_fallback_eligible": eligibility["eligible"],
                        "r006_fallback_triggered": False,
                        "r006_fallback_attempt_count": 0,
                        "r006_fallback_success": False,
                        "r006_fallback_selected": False,
                        "r006_fallback_outcome_code": eligibility["outcome_code"],
                        "primary_hard_fail_rules": eligibility["primary_hard_fail_rules"],
                        "fallback_hard_fail_rules": [],
                        "remaining_budget_ms_at_fallback_start": (
                            None if remaining is None else remaining * 1000.0
                        ),
                        "fallback_worker_audit": None,
                        "fallback_worker_audit_valid": False,
                        "fallback_worker_audit_error_code": "",
                        "fallback_candidate_id": fallback_candidate_id,
                    }
                )
            if safe_candidate is not None:
                safe_candidates.append(safe_candidate)
            audit.append(row)

            fallback_row = None
            fallback_timed_out = False
            if eligibility is not None and eligibility["eligible"]:
                row["r006_fallback_triggered"] = True
                row["r006_fallback_attempt_count"] = 1
                fallback_config = _build_r006_fallback_config(config)
                fallback_failure = ""
                worker_audit = {
                    "worker_audit": None,
                    "worker_audit_valid": False,
                    "worker_audit_error_code": "worker_audit_unavailable",
                }
                if use_default_worker:
                    fallback_planning, fallback_failure, fallback_timed_out = (
                        _run_default_planner_with_timeout(
                            cargo_path,
                            vehicle_path,
                            fallback_config,
                            timeout_seconds=remaining,
                            work_directory=Path(directory),
                            capture_r006_relay_audit=True,
                            worker_audit_sink=worker_audit,
                        )
                    )
                else:
                    fallback_planning = planner_runner(
                        str(cargo_path),
                        str(vehicle_path),
                        config=fallback_config,
                    )
                last_now = clock()
                fallback_runtime = max(last_now - fallback_started, 0.0)
                fallback_row, fallback_safe_candidate = _evaluate_candidate(
                    fallback_planning,
                    cargo_df,
                    vehicle_by_id,
                    candidate_ids,
                    runtime=fallback_runtime,
                    planner_failure=fallback_failure,
                    audit_index=len(audit),
                )
                fallback_row.update(
                    {
                        "candidate_kind": "r006_conditional_fallback",
                        "primary_candidate_id": primary_candidate_id,
                        "fallback_candidate_id": fallback_candidate_id,
                    }
                )
                row.update(
                    {
                        "r006_fallback_success": fallback_row["safe"],
                        "fallback_hard_fail_rules": sorted(
                            {failure["rule_id"] for failure in fallback_row["hard_failures"]}
                        ),
                        "fallback_worker_audit": worker_audit["worker_audit"],
                        "fallback_worker_audit_valid": worker_audit["worker_audit_valid"],
                        "fallback_worker_audit_error_code": worker_audit["worker_audit_error_code"],
                    }
                )
                audit.append(fallback_row)
                if fallback_safe_candidate is not None:
                    safe_candidates.append(fallback_safe_candidate)

            if unlimited and (
                (checked and row["complete"] and row["safe"])
                or (
                    fallback_row is not None
                    and fallback_row["checked"]
                    and fallback_row["complete"]
                    and fallback_row["safe"]
                )
            ):
                break
            if call_timed_out or fallback_timed_out:
                exhausted = True
                break
            if deadline is not None and last_now >= deadline:
                exhausted = True
                break

    elapsed = max(last_now - started, 0.0)
    if not safe_candidates:
        error_code = _no_safe_error_code(audit, exhausted)
        if (
            not exhausted
            and capacity_preselection
            and capacity_preselection.get("status") != "ok"
            and not any(row.get("hard_failures") for row in audit)
        ):
            error_code = "no_capacity_feasible_fleet"
        return _blocked_result(
            error_code,
            audit,
            elapsed,
            exhausted,
            capacity_preselection,
            cargo_df,
        )
    best = min(safe_candidates, key=lambda candidate: candidate["score"])
    audit[best["audit_index"]]["selected"] = True
    selected_audit_row = audit[best["audit_index"]]
    if selected_audit_row.get("candidate_kind") == "r006_conditional_fallback":
        primary_candidate_id = selected_audit_row["primary_candidate_id"]
        for candidate_row in audit:
            if (
                candidate_row.get("candidate_kind") == "primary"
                and candidate_row.get("primary_candidate_id") == primary_candidate_id
            ):
                candidate_row["r006_fallback_selected"] = True
                break
    planning = best["planning"]
    status = "ok" if best["complete"] else "partial"
    metrics = dict(planning.get("metrics") or {})
    metrics.update(
        {
            "selected_vehicle_id": ",".join(best["selected_ids"]),
            "vehicle_count": len(best["selected_ids"]),
            "vehicle_cost": best["total_cost"],
            "total_vehicle_cost": best["total_cost"],
            "volume_utilization": best["volume_util"],
            "weight_utilization": best["weight_util"],
            "time_budget_exhausted": exhausted,
        }
    )
    if use_default_worker or "global_replan" in selected_audit_row:
        metrics.update(
            {
                "global_replan": bool(selected_audit_row.get("global_replan")),
                "safe_prefix_reused": False,
            }
        )
    if capacity_preselection and capacity_preselection.get("status") != "ok":
        metrics["capacity_preselection_partial_fallback"] = True
    warnings = list(planning.get("warnings") or [])
    if exhausted:
        warnings.append("time_budget_exhausted_incumbent_returned")
    evidence = _audit_evidence(audit, safe_incumbent_found=True)
    return {
        "status": status,
        "error_code": None,
        "errors": [],
        "warnings": warnings,
        "selected_vehicle_ids": best["selected_ids"],
        "selected_vehicle_count": len(best["selected_ids"]),
        "vehicle_cost_breakdown": best["breakdown"],
        "total_vehicle_cost": best["total_cost"],
        "aggregate_volume_utilization": best["volume_util"],
        "aggregate_weight_utilization": best["weight_util"],
        "per_vehicle_utilization": best["per_vehicle"],
        "hard_fail_count": best["hard_fail_count"],
        "result_df": planning["result_df"],
        "unplaced_df": planning["unplaced_df"],
        "post_check": planning["post_check"],
        "metrics": metrics,
        "candidate_audit": audit,
        "elapsed": elapsed,
        "time_budget_exhausted": exhausted,
        "result_is_incumbent": exhausted,
        "unchecked_incumbents_returned": 0,
        "capacity_preselection": capacity_preselection,
        **evidence,
    }
