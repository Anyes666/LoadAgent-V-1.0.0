"""Deterministic scale and timeout-incumbent evidence aggregation."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence


SCALE_METRICS_VERSION = "loadagent-scale-metrics-v1"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if isinstance(value, int) or str(value).strip() == str(number):
        return number
    return None


def _percentile(values: Sequence[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    rank = max(1, math.ceil(len(ordered) * fraction))
    return ordered[rank - 1]


def _issue(code: str, path: str) -> dict[str, str]:
    return {"code": code, "path": path}


def summarize_scale_runs(
    runs: Sequence[Mapping[str, Any]],
    *,
    declared_time_budget_seconds: float | None = None,
) -> dict[str, Any]:
    """Summarize fixed-run evidence without inventing absent measurements."""

    issues: list[dict[str, str]] = []
    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(runs):
        value = dict(raw)
        path = f"runs[{index}]"
        run_id = str(value.get("run_id") or "").strip()
        if not run_id:
            issues.append(_issue("MISSING_RUN_ID", f"{path}.run_id"))
        total = _integer(value.get("total_cargo_count"))
        placed = _integer(value.get("placed_count"))
        destinations = _integer(value.get("destination_count"))
        vehicles = _integer(value.get("vehicle_count"))
        elapsed = _number(value.get("elapsed_seconds"))
        memory = _number(value.get("peak_memory_mb"))
        budget = _number(value.get("time_budget_seconds", declared_time_budget_seconds))
        for name, number in (
            ("total_cargo_count", total),
            ("placed_count", placed),
            ("destination_count", destinations),
            ("vehicle_count", vehicles),
        ):
            if number is None or number < 0:
                issues.append(_issue("INVALID_NON_NEGATIVE_INTEGER", f"{path}.{name}"))
        for name, number in (
            ("elapsed_seconds", elapsed),
            ("peak_memory_mb", memory),
            ("time_budget_seconds", budget),
        ):
            if number is None or number < 0:
                issues.append(_issue("MISSING_OR_INVALID_MEASUREMENT", f"{path}.{name}"))
        if total is not None and total <= 0:
            issues.append(_issue("EMPTY_SCALE_BATCH", f"{path}.total_cargo_count"))
        if total is not None and placed is not None and placed > total:
            issues.append(_issue("PLACED_EXCEEDS_TOTAL", f"{path}.placed_count"))
        timeout = value.get("timeout")
        if not isinstance(timeout, bool):
            issues.append(_issue("TIMEOUT_FLAG_MUST_BE_BOOLEAN", f"{path}.timeout"))
            timeout = False
        safe_incumbent = value.get("safe_incumbent_found")
        if not isinstance(safe_incumbent, bool):
            issues.append(
                _issue("SAFE_INCUMBENT_FLAG_MUST_BE_BOOLEAN", f"{path}.safe_incumbent_found")
            )
            safe_incumbent = False
        hard_failures = _integer(value.get("hard_failure_count"))
        if hard_failures is None or hard_failures < 0:
            issues.append(_issue("INVALID_HARD_FAILURE_COUNT", f"{path}.hard_failure_count"))
            hard_failures = 0
        if timeout and not safe_incumbent:
            issues.append(_issue("TIMEOUT_WITHOUT_SAFE_INCUMBENT", path))
        status = str(value.get("status") or "").strip().upper()
        if not status:
            issues.append(_issue("MISSING_RUN_STATUS", f"{path}.status"))
        normalized.append(
            {
                "run_id": run_id,
                "total_cargo_count": int(total or 0),
                "placed_count": int(placed or 0),
                "destination_count": int(destinations or 0),
                "vehicle_count": int(vehicles or 0),
                "elapsed_seconds": float(elapsed or 0),
                "peak_memory_mb": float(memory or 0),
                "time_budget_seconds": float(budget or 0),
                "timeout": timeout,
                "safe_incumbent_found": safe_incumbent,
                "hard_failure_count": int(hard_failures),
                "status": status,
                "fulfillment_rate": (
                    float(placed) / float(total) if total and placed is not None else 0.0
                ),
            }
        )

    if not normalized:
        issues.append(_issue("EMPTY_SCALE_RUNS", "runs"))
    elapsed_values = [row["elapsed_seconds"] for row in normalized]
    memory_values = [row["peak_memory_mb"] for row in normalized]
    fulfillment_values = [row["fulfillment_rate"] for row in normalized]
    worst_elapsed = max(normalized, key=lambda row: row["elapsed_seconds"], default=None)
    worst_fulfillment = min(
        normalized,
        key=lambda row: row["fulfillment_rate"],
        default=None,
    )
    timeout_count = sum(row["timeout"] for row in normalized)
    safe_incumbent_count = sum(row["safe_incumbent_found"] for row in normalized)
    status = "VERIFIED_SCALE"
    if any(issue["code"] == "TIMEOUT_WITHOUT_SAFE_INCUMBENT" for issue in issues):
        status = "NO_GO_TIMEOUT_INCUMBENT"
    elif issues:
        status = "BLOCKED_DATA_ACCESS"
    return {
        "schema_version": SCALE_METRICS_VERSION,
        "status": status,
        "run_count": len(normalized),
        "timeout_count": timeout_count,
        "timeout_rate": timeout_count / len(normalized) if normalized else None,
        "safe_incumbent_count": safe_incumbent_count,
        "safe_incumbent_rate": (safe_incumbent_count / len(normalized) if normalized else None),
        "elapsed_seconds": {
            "p50": _percentile(elapsed_values, 0.50),
            "p95": _percentile(elapsed_values, 0.95),
            "worst": worst_elapsed["elapsed_seconds"] if worst_elapsed else None,
            "worst_run_id": worst_elapsed["run_id"] if worst_elapsed else None,
        },
        "peak_memory_mb": {
            "p50": _percentile(memory_values, 0.50),
            "p95": _percentile(memory_values, 0.95),
            "worst": max(memory_values) if memory_values else None,
        },
        "fulfillment_rate": {
            "p50": _percentile(fulfillment_values, 0.50),
            "p95": _percentile(fulfillment_values, 0.95),
            "worst": (worst_fulfillment["fulfillment_rate"] if worst_fulfillment else None),
            "worst_run_id": worst_fulfillment["run_id"] if worst_fulfillment else None,
        },
        "worst_hard_failure_count": max(
            (row["hard_failure_count"] for row in normalized),
            default=None,
        ),
        "runs": normalized,
        "issues": issues,
        "commercial_evidence_eligible": False,
    }


def compare_scale_non_regression(
    baseline: Mapping[str, Any],
    candidate: Mapping[str, Any],
) -> dict[str, Any]:
    """Apply explicit non-regression gates to two already summarized runs."""

    issues: list[dict[str, str]] = []
    if baseline.get("status") != "VERIFIED_SCALE":
        issues.append(_issue("BASELINE_NOT_VERIFIED", "baseline.status"))
    if candidate.get("status") != "VERIFIED_SCALE":
        issues.append(_issue("CANDIDATE_NOT_VERIFIED", "candidate.status"))
    baseline_fulfillment = (baseline.get("fulfillment_rate") or {}).get("worst")
    candidate_fulfillment = (candidate.get("fulfillment_rate") or {}).get("worst")
    baseline_p95 = (baseline.get("elapsed_seconds") or {}).get("p95")
    candidate_p95 = (candidate.get("elapsed_seconds") or {}).get("p95")
    if (
        baseline_fulfillment is None
        or candidate_fulfillment is None
        or candidate_fulfillment < baseline_fulfillment
    ):
        issues.append(_issue("FULFILLMENT_REGRESSION", "candidate.fulfillment_rate.worst"))
    if baseline_p95 is None or candidate_p95 is None or candidate_p95 > baseline_p95:
        issues.append(_issue("P95_RUNTIME_REGRESSION", "candidate.elapsed_seconds.p95"))
    return {
        "schema_version": SCALE_METRICS_VERSION,
        "status": "PASS" if not issues else "NO_GO",
        "issues": issues,
        "baseline_status": baseline.get("status"),
        "candidate_status": candidate.get("status"),
    }
