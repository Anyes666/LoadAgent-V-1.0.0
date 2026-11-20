"""Benchmark helpers for comparing deterministic packing strategies."""

from __future__ import annotations

import time

import pandas as pd

from src.algorithm_adapter import AlgorithmAdapter
from src.multistart_solver import _ShelfSolver
from src.rule_engine import run_all_checks


BENCHMARK_COLUMNS = [
    "case",
    "solver",
    "volume_utilization",
    "weight_utilization",
    "unplaced",
    "hard_fail",
    "warning_count",
    "vehicle_count",
    "runtime_ms",
    "status",
    "feasible",
    "vehicle_cost",
    "business_score",
]

VEHICLE_COST_PROXY = {
    "4.2m": 1.0,
    "6.8m": 1.5,
    "9.6m": 2.0,
}


def _status_count(post_check: list[dict], status: str) -> int:
    return sum(1 for item in post_check if item.get("status") == status)


def is_feasible(status: str, hard_fail: int, unplaced: int) -> bool:
    """Return whether a benchmark result is complete and directly executable."""
    return status == "ok" and hard_fail == 0 and unplaced == 0


def _vehicle_model_cost(value: object) -> float:
    normalized = str(value or "").strip().lower().replace(" ", "")
    for model, cost in VEHICLE_COST_PROXY.items():
        if model in normalized:
            return cost
    return 1.0


def calculate_vehicle_cost(
    selected_vehicle_ids: list[str],
    vehicle_df: pd.DataFrame | None = None,
    vehicle_count: int | None = None,
) -> float:
    """Calculate a deterministic proxy cost for selected benchmark vehicles."""
    selected = list(dict.fromkeys(str(item) for item in selected_vehicle_ids if str(item)))
    total = 0.0
    for vehicle_id in selected:
        cost_source = vehicle_id
        if vehicle_df is not None and not vehicle_df.empty and "vehicle_id" in vehicle_df:
            matched = vehicle_df[vehicle_df["vehicle_id"].astype(str) == vehicle_id]
            if not matched.empty:
                row = matched.iloc[0]
                cost_source = row.get("vehicle_type") or vehicle_id
                if _vehicle_model_cost(cost_source) == 1.0:
                    cost_source = vehicle_id
        total += _vehicle_model_cost(cost_source)
    if not selected and vehicle_count:
        total = float(vehicle_count)
    return round(total, 4)


def calculate_business_score(
    *,
    feasible: bool,
    unplaced: int,
    hard_fail: int,
    volume_utilization: float,
    weight_utilization: float,
    vehicle_cost: float,
    runtime_ms: int,
    status: str | None = None,
) -> float:
    """Score report quality without changing the solver's own candidate score."""
    score = (
        (1000.0 if feasible else 0.0)
        - (2000.0 if status in {"blocked", "failed", "unavailable"} else 0.0)
        - 100.0 * unplaced
        - 500.0 * hard_fail
        + 100.0 * volume_utilization
        + 50.0 * weight_utilization
        - 10.0 * vehicle_cost
        - 0.0001 * runtime_ms
    )
    return round(score, 4)


def build_benchmark_row(
    case: str,
    solver: str,
    planning_result: dict,
    runtime_ms: int,
    status: str | None = None,
    cargo_df: pd.DataFrame | None = None,
    vehicle_df: pd.DataFrame | None = None,
) -> dict:
    """Normalize one planning result into the fixed benchmark schema."""
    metrics = planning_result.get("metrics") or {}
    post_check = planning_result.get("post_check") or []
    unplaced = planning_result.get("unplaced_df")
    if unplaced is None:
        unplaced = planning_result.get("unplaced") or []

    weight_utilization = metrics.get("weight_utilization")
    result_df = planning_result.get("result_df")
    if result_df is None:
        result_df = pd.DataFrame(planning_result.get("result") or [])
    if weight_utilization is None and cargo_df is not None and vehicle_df is not None:
        if not result_df.empty and "cargo_id" in result_df:
            placed_ids = set(result_df["cargo_id"].astype(str))
            used_weight = pd.to_numeric(
                cargo_df[cargo_df["cargo_id"].astype(str).isin(placed_ids)]["weight_kg"],
                errors="coerce",
            ).fillna(0).sum()
            vehicle_ids = set(result_df.get("vehicle_id", pd.Series(dtype=str)).astype(str))
            max_weight = pd.to_numeric(
                vehicle_df[vehicle_df["vehicle_id"].astype(str).isin(vehicle_ids)]["max_weight_kg"],
                errors="coerce",
            ).fillna(0).sum()
            weight_utilization = float(used_weight / max_weight) if max_weight else 0.0

    selected_vehicle_ids = []
    if not result_df.empty and "vehicle_id" in result_df:
        selected_vehicle_ids = result_df["vehicle_id"].dropna().astype(str).tolist()
    if not selected_vehicle_ids:
        selected = str(metrics.get("selected_vehicle_id", "") or "")
        selected_vehicle_ids = [item.strip() for item in selected.split(",") if item.strip()]

    row = {
        "case": case,
        "solver": solver,
        "volume_utilization": float(metrics.get("volume_utilization", 0) or 0),
        "weight_utilization": float(weight_utilization or 0),
        "unplaced": len(unplaced),
        "hard_fail": _status_count(post_check, "fail"),
        "warning_count": _status_count(post_check, "warn")
        + _status_count(post_check, "manual_review"),
        "vehicle_count": int(metrics.get("vehicle_count", 0) or 0),
        "runtime_ms": int(max(0, runtime_ms)),
        "status": status or planning_result.get("status", "failed"),
    }
    row["feasible"] = is_feasible(row["status"], row["hard_fail"], row["unplaced"])
    row["vehicle_cost"] = calculate_vehicle_cost(
        selected_vehicle_ids,
        vehicle_df,
        vehicle_count=row["vehicle_count"],
    )
    row["business_score"] = calculate_business_score(
        feasible=row["feasible"],
        unplaced=row["unplaced"],
        hard_fail=row["hard_fail"],
        volume_utilization=row["volume_utilization"],
        weight_utilization=row["weight_utilization"],
        vehicle_cost=row["vehicle_cost"],
        runtime_ms=row["runtime_ms"],
        status=row["status"],
    )
    return {column: row[column] for column in BENCHMARK_COLUMNS}


def run_benchmark(
    cargo_df: pd.DataFrame,
    vehicle_df: pd.DataFrame,
    modes: list[str] | None = None,
    sorting_strategies: list[str] | None = None,
    rules_enabled: list[str] | None = None,
) -> pd.DataFrame:
    """Run configured solver modes on the first vehicle and return metrics."""
    modes = modes or ["shelf", "bldf", "block_space", "multi_start"]
    sorting_strategies = sorting_strategies or ["destination_lifo"]
    if vehicle_df.empty:
        return pd.DataFrame()

    vehicle_row = vehicle_df.iloc[0].to_dict()
    rows = []
    for mode in modes:
        for sorting_strategy in sorting_strategies:
            t0 = time.time()
            solver_cfg = {
                "sorting_strategy": sorting_strategy,
                "rules_enabled": rules_enabled,
            }
            if mode == "multi_start":
                solver_cfg["sorting_strategies"] = sorting_strategies
            if mode == "shelf":
                result = _ShelfSolver().solve(cargo_df, vehicle_row, solver_cfg)
            else:
                adapter = AlgorithmAdapter()
                adapter.config.setdefault("algorithm", {})["mode"] = mode
                adapter._solver_cache = None
                result = adapter.solve_with_fallback(cargo_df, vehicle_row, solver_cfg)
            result_df = pd.DataFrame(result.get("result", []))
            post_check = result.get("post_check")
            if post_check is None:
                post_check = run_all_checks(cargo_df, pd.DataFrame([vehicle_row]), result_df, enabled=rules_enabled)
            metrics = result.get("metrics", {})
            rows.append(
                {
                    "mode": mode,
                    "sorting_strategy": sorting_strategy,
                    "volume_utilization": metrics.get("volume_utilization", 0),
                    "weight_utilization": metrics.get("weight_utilization", 0),
                    "placed": len(result.get("result", [])),
                    "unplaced": len(result.get("unplaced", [])),
                    "fail_count": _status_count(post_check, "fail"),
                    "warn_count": _status_count(post_check, "warn"),
                    "elapsed_ms": metrics.get("elapsed_ms", round((time.time() - t0) * 1000)),
                }
            )
    return pd.DataFrame(rows)
