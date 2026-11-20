"""Multi-start packing solver for commercial-rate experiments.

Deterministic Python code generates and scores every candidate. LLM layers may
only explain the selected result.
"""

from __future__ import annotations

import math
import time
from typing import Callable

import pandas as pd

from src.loadagent.domain.packing.bldf_packing import BLDFSolver
from src.loadagent.domain.packing.block_space_packing import BlockSpaceSolver
from src.loadagent.domain.packing.packing import pack_cargo
from src.loadagent.domain.packing.ports import AlgorithmSolver
from src.loadagent.domain.rules.rule_engine import run_all_checks
from src.loadagent.domain.packing.scoring import score_candidate
from src.loadagent.domain.packing.sorting import sort_cargo


DEFAULT_SOLVERS = ["block_space", "bldf", "shelf"]
DEFAULT_SORTING = [
    "destination_lifo",
    "density_balance",
    "heavy_first",
    "volume_first",
    "fragile_last",
]


class _ShelfSolver(AlgorithmSolver):
    """Adapter for the legacy shelf strategy in packing.py."""

    def solve(self, cargo_df: pd.DataFrame, vehicle_row: dict, config: dict = None) -> dict:
        t0 = time.time()
        config = config or {}
        sorting_strategy = config.get("sorting_strategy", "default")
        try:
            sorted_df = sort_cargo(cargo_df, sorting_strategy, vehicle_row=vehicle_row)
        except ValueError:
            sorted_df = sort_cargo(cargo_df, "default", vehicle_row=vehicle_row)
        result_df, unplaced_df = pack_cargo(sorted_df, vehicle_row, strategy="shelf")
        records = result_df.to_dict("records") if len(result_df) else []
        unplaced = unplaced_df.to_dict("records") if len(unplaced_df) else []
        total_volume = (
            float(vehicle_row.get("inner_length_cm", 1))
            * float(vehicle_row.get("inner_width_cm", 1))
            * float(vehicle_row.get("inner_height_cm", 1))
        )
        used_volume = sum(
            float(row.get("dim_x", 0)) * float(row.get("dim_y", 0)) * float(row.get("dim_z", 0))
            for row in records
        )
        return {
            "status": "ok",
            "result": records,
            "unplaced": unplaced,
            "metrics": {
                "volume_utilization": round(used_volume / total_volume, 4) if total_volume else 0.0,
                "item_count_placed": len(records),
                "item_count_total": len(records) + len(unplaced),
                "elapsed_ms": round((time.time() - t0) * 1000),
                "solver": "shelf",
            },
            "message": "",
        }


def _solver_factory(name: str) -> AlgorithmSolver:
    factories: dict[str, Callable[[], AlgorithmSolver]] = {
        "block_space": BlockSpaceSolver,
        "bldf": BLDFSolver,
        "shelf": _ShelfSolver,
    }
    if name == "local":
        # LocalSolver lives in application.algorithm_adapter; import lazily so
        # the domain layer keeps no module-level dependency on application.
        from src.loadagent.application.algorithm_adapter import LocalSolver

        return LocalSolver()
    if name not in factories:
        raise ValueError(f"unknown candidate solver: {name}")
    return factories[name]()


class MultiStartSolver(AlgorithmSolver):
    """Run several deterministic solver/sorting candidates and select the best."""

    def solve(self, cargo_df: pd.DataFrame, vehicle_row: dict, config: dict = None) -> dict:
        t0 = time.time()
        config = config or {}
        solver_names = list(config.get("candidate_solvers") or DEFAULT_SOLVERS)
        sorting_names = list(config.get("sorting_strategies") or DEFAULT_SORTING)
        rules_enabled = config.get("rules_enabled") or config.get("rules", {}).get("enabled")
        heavy_threshold = config.get(
            "heavy_threshold_kg",
            config.get("heavy_threshold", 200),
        )
        raw_budget = config.get("time_budget_seconds")
        if raw_budget is not None and (
            isinstance(raw_budget, bool)
            or not isinstance(raw_budget, (int, float))
            or not math.isfinite(float(raw_budget))
            or float(raw_budget) <= 0
        ):
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {"solver": "multi_start", "candidate_count": 0},
                "message": "invalid_time_budget",
                "candidate_audit": [],
                "post_check": [],
                "time_budget_exhausted": False,
                "result_is_incumbent": False,
                "completed_post_check": False,
                "safe_incumbent_found": False,
            }
        deadline = None if raw_budget is None else time.monotonic() + float(raw_budget)
        planned_candidate_count = len(solver_names) * len(sorting_names)

        candidates = []
        vehicle_df = pd.DataFrame([vehicle_row])
        time_budget_exhausted = False
        for solver_name in solver_names:
            for sorting_strategy in sorting_names:
                # Complete and validate at least one candidate, then start a
                # new candidate only while the shared cooperative budget remains.
                candidate_budget = None
                if deadline is not None:
                    if candidates:
                        now = time.monotonic()
                        if now >= deadline:
                            time_budget_exhausted = True
                            break
                        candidate_budget = deadline - now
                    else:
                        candidate_budget = float(raw_budget)
                candidate = self._run_candidate(
                    solver_name,
                    sorting_strategy,
                    cargo_df,
                    vehicle_row,
                    vehicle_df,
                    rules_enabled,
                    heavy_threshold=heavy_threshold,
                    time_budget_seconds=candidate_budget,
                )
                candidates.append(candidate)
                if candidate.get("time_budget_exhausted"):
                    time_budget_exhausted = True
                    break
            if time_budget_exhausted:
                break

        if not candidates:
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {"solver": "multi_start", "candidate_count": 0},
                "message": "no candidates configured",
                "candidate_audit": [],
                "post_check": [],
            }

        best = max(candidates, key=lambda item: item["score"]["sort_key"])
        safe_incumbent_found = bool(best.get("result")) and best["score"]["fail_count"] == 0
        metrics = dict(best.get("metrics", {}))
        metrics.update(
            {
                "solver": "multi_start",
                "candidate_count": len(candidates),
                "completed_candidate_count": len(candidates),
                "planned_candidate_count": planned_candidate_count,
                "selected_solver": best["solver"],
                "selected_sorting_strategy": best["sorting_strategy"],
                "elapsed_ms": round((time.time() - t0) * 1000),
                "time_budget_exhausted": time_budget_exhausted,
                "safe_incumbent_found": safe_incumbent_found,
            }
        )
        status = "ok"
        if best["score"]["warn_count"] or best["score"]["review_count"]:
            status = "needs_review"
        if best["unplaced"]:
            status = "partial" if status == "ok" else status
        if best["score"]["fail_count"]:
            status = "blocked"
        warnings = []
        if time_budget_exhausted:
            warnings.append(
                "time_budget_exhausted_incumbent_returned"
                if safe_incumbent_found
                else "time_budget_exhausted_no_safe_incumbent"
            )

        return {
            "status": status,
            "result": best.get("result", []),
            "unplaced": best.get("unplaced", []),
            "metrics": metrics,
            "message": best.get("message", ""),
            "warnings": warnings,
            "post_check": best.get("post_check", []),
            "time_budget_exhausted": time_budget_exhausted,
            "result_is_incumbent": time_budget_exhausted and safe_incumbent_found,
            "completed_post_check": True,
            "safe_incumbent_found": safe_incumbent_found,
            "unchecked_incumbents_returned": 0,
            "candidate_audit": [
                {
                    "solver": item["solver"],
                    "sorting_strategy": item["sorting_strategy"],
                    "metrics": item.get("metrics", {}),
                    "score": item["score"],
                    "rejected_reason": item["score"]["rejected_reason"],
                }
                for item in candidates
            ],
        }

    def _run_candidate(
        self,
        solver_name: str,
        sorting_strategy: str,
        cargo_df: pd.DataFrame,
        vehicle_row: dict,
        vehicle_df: pd.DataFrame,
        rules_enabled: list[str] | None,
        *,
        heavy_threshold: float = 200,
        time_budget_seconds: float | None = None,
    ) -> dict:
        try:
            solver = _solver_factory(solver_name)
            candidate_config = {
                "sorting_strategy": sorting_strategy,
                "heavy_threshold_kg": heavy_threshold,
            }
            if time_budget_seconds is not None:
                candidate_config["time_budget_seconds"] = time_budget_seconds
            raw = solver.solve(cargo_df, vehicle_row, candidate_config)
            result_df = pd.DataFrame(raw.get("result", []))
            post_check = run_all_checks(
                cargo_df,
                vehicle_df,
                result_df,
                enabled=rules_enabled,
                heavy_threshold=heavy_threshold,
            )
            candidate = {
                "solver": solver_name,
                "sorting_strategy": sorting_strategy,
                "result": raw.get("result", []),
                "unplaced": raw.get("unplaced", []),
                "metrics": raw.get("metrics", {}),
                "message": raw.get("message", ""),
                "post_check": post_check,
                "time_budget_exhausted": bool(raw.get("time_budget_exhausted")),
            }
        except Exception as exc:
            candidate = {
                "solver": solver_name,
                "sorting_strategy": sorting_strategy,
                "result": [],
                "unplaced": cargo_df[["cargo_id"]].to_dict("records")
                if "cargo_id" in cargo_df
                else [],
                "metrics": {"volume_utilization": 0, "elapsed_ms": 0},
                "message": str(exc),
                "post_check": [
                    {
                        "rule_id": "SOLVER",
                        "status": "fail",
                        "violations": [{"cargo_id": "", "problem": str(exc)}],
                    }
                ],
            }
        candidate["score"] = score_candidate(candidate)
        return candidate
