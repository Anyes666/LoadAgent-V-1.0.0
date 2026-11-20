"""Strict, evidence-gated calibration for the B004 dispatch threshold."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence


B004_CALIBRATION_VERSION = "loadagent-b004-calibration-v1"
REQUIRED_DEVELOPMENT_BATCHES = 20
_HEX = set("0123456789ABCDEF")
_VALID_OUTCOMES = {
    "COMPLETE_FEASIBLE",
    "TIME_BUDGET_EXCEEDED_WITH_SAFE_RESULT",
}


def _issue(code: str, path: str, detail: str = "") -> dict[str, str]:
    return {"code": code, "path": path, "detail": detail}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and abs(result) != float("inf") else None


def _integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if str(value).strip() == str(result) or isinstance(value, int) else None


def _valid_sha256(value: Any) -> bool:
    text = str(value or "").strip().upper()
    return len(text) == 64 and all(char in _HEX for char in text)


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest().upper()


def _thresholds(values: Sequence[Any]) -> tuple[list[float], list[dict[str, str]]]:
    issues: list[dict[str, str]] = []
    parsed: list[float] = []
    for index, value in enumerate(values):
        number = _number(value)
        if number is None or not 0.0 < number <= 1.0:
            issues.append(_issue("INVALID_THRESHOLD", f"candidate_thresholds[{index}]"))
            continue
        parsed.append(round(number, 6))
    if not parsed:
        issues.append(_issue("MISSING_CANDIDATE_THRESHOLDS", "candidate_thresholds"))
    if len(set(parsed)) != len(parsed):
        issues.append(_issue("DUPLICATE_CANDIDATE_THRESHOLD", "candidate_thresholds"))
    return sorted(set(parsed)), issues


def _audit_record(record: Mapping[str, Any], index: int) -> list[dict[str, str]]:
    path = f"records[{index}]"
    issues: list[dict[str, str]] = []
    for field in ("batch_id", "split", "source_class", "outcome_status", "cost_status"):
        if not str(record.get(field) or "").strip():
            issues.append(_issue("MISSING_VALUE", f"{path}.{field}"))
    if str(record.get("split") or "").upper() != "DEVELOPMENT":
        issues.append(_issue("NON_DEVELOPMENT_RECORD", f"{path}.split"))
    if str(record.get("source_class") or "").upper() != "REAL_HISTORY":
        issues.append(_issue("SOURCE_NOT_REAL_HISTORY", f"{path}.source_class"))
    for field in ("provenance_status", "deidentification_status", "permission_status"):
        if str(record.get(field) or "").upper() != "VERIFIED":
            issues.append(_issue("EVIDENCE_NOT_VERIFIED", f"{path}.{field}"))
    if str(record.get("cost_status") or "").upper() != "VERIFIED_COMPLETE":
        issues.append(_issue("COST_NOT_VERIFIED_COMPLETE", f"{path}.cost_status"))

    threshold = _number(record.get("threshold"))
    if threshold is None or not 0.0 < threshold <= 1.0:
        issues.append(_issue("INVALID_THRESHOLD", f"{path}.threshold"))

    for field in (
        "cargo_sha256",
        "manual_cargo_sha256",
        "vehicle_pool_sha256",
        "manual_vehicle_pool_sha256",
        "constraints_sha256",
        "manual_constraints_sha256",
    ):
        if not _valid_sha256(record.get(field)):
            issues.append(_issue("INVALID_SHA256", f"{path}.{field}"))
    for left, right in (
        ("cargo_sha256", "manual_cargo_sha256"),
        ("vehicle_pool_sha256", "manual_vehicle_pool_sha256"),
        ("constraints_sha256", "manual_constraints_sha256"),
    ):
        if (
            _valid_sha256(record.get(left))
            and _valid_sha256(record.get(right))
            and str(record[left]).upper() != str(record[right]).upper()
        ):
            issues.append(_issue("MATCHED_INPUT_MISMATCH", f"{path}.{left}"))

    for field in (
        "total_orders",
        "algorithm_on_time_orders",
        "manual_on_time_orders",
        "algorithm_unshipped_orders",
        "manual_unshipped_orders",
        "hard_failure_count",
        "manual_adjustment_count",
    ):
        integer = _integer(record.get(field))
        if integer is None or integer < 0:
            issues.append(_issue("INVALID_NON_NEGATIVE_INTEGER", f"{path}.{field}"))
    total_orders = _integer(record.get("total_orders"))
    if total_orders is not None and total_orders <= 0:
        issues.append(_issue("EMPTY_BATCH", f"{path}.total_orders"))
    if total_orders is not None:
        for field in (
            "algorithm_on_time_orders",
            "manual_on_time_orders",
            "algorithm_unshipped_orders",
            "manual_unshipped_orders",
        ):
            integer = _integer(record.get(field))
            if integer is not None and integer > total_orders:
                issues.append(_issue("COUNT_EXCEEDS_TOTAL", f"{path}.{field}"))

    for field in ("algorithm_total_cost_yuan", "manual_total_cost_yuan"):
        number = _number(record.get(field))
        if number is None or number < 0:
            issues.append(_issue("INVALID_NON_NEGATIVE_NUMBER", f"{path}.{field}"))
    if not isinstance(record.get("timeout"), bool):
        issues.append(_issue("INVALID_BOOLEAN", f"{path}.timeout"))
    if str(record.get("actual_execution_status") or "").upper() not in {
        "VERIFIED_SHADOW",
        "VERIFIED_EXECUTED",
    }:
        issues.append(_issue("ACTUAL_EXECUTION_NOT_VERIFIED", f"{path}.actual_execution_status"))
    return issues


def calibrate_b004(
    records: Sequence[Mapping[str, Any]],
    *,
    candidate_thresholds: Sequence[float],
    required_batch_count: int = REQUIRED_DEVELOPMENT_BATCHES,
    max_timeout_rate: float = 0.0,
) -> dict[str, Any]:
    """Recommend a provisional threshold from matched real Development trials.

    The function never approves a threshold for commercial use.  Missing or
    invalid evidence is returned as ``BLOCKED_DATA_ACCESS`` and all execution
    failures/timeouts remain in each candidate denominator.
    """
    thresholds, issues = _thresholds(candidate_thresholds)
    if isinstance(required_batch_count, bool) or int(required_batch_count) != required_batch_count:
        issues.append(_issue("INVALID_REQUIRED_BATCH_COUNT", "required_batch_count"))
    required = int(required_batch_count)
    if required < 1:
        issues.append(_issue("INVALID_REQUIRED_BATCH_COUNT", "required_batch_count"))
    timeout_limit = _number(max_timeout_rate)
    if timeout_limit is None or not 0.0 <= timeout_limit <= 1.0:
        issues.append(_issue("INVALID_TIMEOUT_RATE", "max_timeout_rate"))
        timeout_limit = 0.0

    rows = [dict(record) for record in records]
    for index, row in enumerate(rows):
        issues.extend(_audit_record(row, index))

    batch_ids = sorted(
        {str(row.get("batch_id") or "").strip() for row in rows if row.get("batch_id")}
    )
    if len(batch_ids) != required:
        issues.append(
            _issue(
                "DEVELOPMENT_BATCH_COUNT_MISMATCH",
                "records",
                f"required={required},actual={len(batch_ids)}",
            )
        )

    by_pair: dict[tuple[str, float], list[dict[str, Any]]] = {}
    for row in rows:
        threshold = _number(row.get("threshold"))
        if threshold is None:
            continue
        key = (str(row.get("batch_id") or "").strip(), round(threshold, 6))
        by_pair.setdefault(key, []).append(row)
    for batch_id in batch_ids:
        for threshold in thresholds:
            matches = by_pair.get((batch_id, threshold), [])
            if len(matches) != 1:
                issues.append(
                    _issue(
                        "MISSING_OR_DUPLICATE_THRESHOLD_TRIAL",
                        f"records.{batch_id}.{threshold}",
                        f"actual={len(matches)}",
                    )
                )
    allowed_pairs = {(batch_id, threshold) for batch_id in batch_ids for threshold in thresholds}
    for pair in by_pair:
        if pair not in allowed_pairs:
            issues.append(_issue("UNDECLARED_THRESHOLD_TRIAL", f"records.{pair[0]}.{pair[1]}"))

    for batch_id in batch_ids:
        baseline_facts = {
            (
                str(row.get("manual_cargo_sha256") or "").upper(),
                str(row.get("manual_vehicle_pool_sha256") or "").upper(),
                str(row.get("manual_constraints_sha256") or "").upper(),
                _number(row.get("manual_total_cost_yuan")),
                _integer(row.get("manual_on_time_orders")),
                _integer(row.get("manual_unshipped_orders")),
                _integer(row.get("total_orders")),
            )
            for row in rows
            if str(row.get("batch_id") or "").strip() == batch_id
        }
        if len(baseline_facts) != 1:
            issues.append(_issue("MANUAL_BASELINE_FACTS_DRIFT", f"records.{batch_id}"))

    if issues:
        return {
            "schema_version": B004_CALIBRATION_VERSION,
            "status": "BLOCKED_DATA_ACCESS",
            "recommended_threshold": None,
            "commercial_use_allowed": False,
            "required_development_batch_count": required,
            "actual_development_batch_count": len(batch_ids),
            "candidate_thresholds": thresholds,
            "issues": issues,
        }

    summaries: list[dict[str, Any]] = []
    for threshold in thresholds:
        trials = [row for row in rows if round(float(row["threshold"]), 6) == threshold]
        timeout_count = sum(1 for row in trials if row["timeout"])
        hard_failure_count = sum(int(row["hard_failure_count"]) for row in trials)
        algorithm_cost = sum(float(row["algorithm_total_cost_yuan"]) for row in trials)
        manual_cost = sum(float(row["manual_total_cost_yuan"]) for row in trials)
        algorithm_on_time = sum(int(row["algorithm_on_time_orders"]) for row in trials)
        manual_on_time = sum(int(row["manual_on_time_orders"]) for row in trials)
        algorithm_unshipped = sum(int(row["algorithm_unshipped_orders"]) for row in trials)
        manual_unshipped = sum(int(row["manual_unshipped_orders"]) for row in trials)
        failed_batches = sorted(
            str(row["batch_id"])
            for row in trials
            if str(row["outcome_status"]).upper() not in _VALID_OUTCOMES
        )
        timeout_rate = timeout_count / required
        eligible = bool(
            not failed_batches
            and hard_failure_count == 0
            and timeout_rate <= float(timeout_limit)
            and algorithm_on_time >= manual_on_time
            and algorithm_unshipped <= manual_unshipped
            and algorithm_cost <= manual_cost + 1e-9
        )
        summaries.append(
            {
                "threshold": threshold,
                "batch_count": required,
                "failed_batch_ids": failed_batches,
                "timeout_count": timeout_count,
                "timeout_rate": round(timeout_rate, 6),
                "hard_failure_count": hard_failure_count,
                "algorithm_on_time_orders": algorithm_on_time,
                "manual_on_time_orders": manual_on_time,
                "algorithm_unshipped_orders": algorithm_unshipped,
                "manual_unshipped_orders": manual_unshipped,
                "algorithm_total_cost_yuan": round(algorithm_cost, 2),
                "manual_total_cost_yuan": round(manual_cost, 2),
                "verified_savings_yuan": round(manual_cost - algorithm_cost, 2),
                "manual_adjustment_count": sum(
                    int(row["manual_adjustment_count"]) for row in trials
                ),
                "eligible": eligible,
            }
        )

    eligible = [summary for summary in summaries if summary["eligible"]]
    evidence = {
        "schema_version": B004_CALIBRATION_VERSION,
        "records": rows,
        "candidate_thresholds": thresholds,
        "required_batch_count": required,
        "max_timeout_rate": timeout_limit,
    }
    evidence_sha256 = _canonical_sha256(evidence)
    if not eligible:
        return {
            "schema_version": B004_CALIBRATION_VERSION,
            "status": "NO_GO",
            "recommended_threshold": None,
            "commercial_use_allowed": False,
            "required_development_batch_count": required,
            "actual_development_batch_count": len(batch_ids),
            "candidate_summaries": summaries,
            "calibration_evidence_sha256": evidence_sha256,
            "issues": [],
        }

    winner = max(
        eligible,
        key=lambda item: (
            item["verified_savings_yuan"],
            -item["manual_adjustment_count"],
            -item["timeout_count"],
            item["threshold"],
        ),
    )
    return {
        "schema_version": B004_CALIBRATION_VERSION,
        "status": "CALIBRATED_PROVISIONAL",
        "recommended_threshold": winner["threshold"],
        "commercial_use_allowed": False,
        "approval_required": True,
        "required_development_batch_count": required,
        "actual_development_batch_count": len(batch_ids),
        "candidate_summaries": summaries,
        "calibration_evidence_sha256": evidence_sha256,
        "issues": [],
    }
