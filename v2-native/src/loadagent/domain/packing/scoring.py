"""Deterministic commercial scoring for packing candidates."""

from __future__ import annotations


def _count_status(post_check: list[dict], status: str) -> int:
    return sum(1 for item in post_check if item.get("status") == status)


def _stable_candidate_key(candidate: dict) -> str:
    metrics = candidate.get("metrics") or {}
    result = candidate.get("result") or []
    parts = [
        str(metrics.get("selected_vehicle_id", "") or ""),
        str(candidate.get("solver", "") or ""),
        str(candidate.get("sorting_strategy", "") or ""),
    ]
    parts.extend(
        f"{row.get('vehicle_id', '')}:{row.get('cargo_id', '')}"
        for row in result
        if isinstance(row, dict)
    )
    return "|".join(parts)


def score_candidate(candidate: dict) -> dict:
    """Score a candidate using the project's fixed commercial priorities."""
    post_check = candidate.get("post_check") or []
    metrics = candidate.get("metrics") or {}
    unplaced = candidate.get("unplaced") or []

    fail_count = _count_status(post_check, "fail")
    warn_count = _count_status(post_check, "warn")
    review_count = _count_status(post_check, "manual_review")
    risk_count = warn_count + review_count
    placed_count = len(candidate.get("result") or [])
    unplaced_count = len(unplaced)
    total_count = placed_count + unplaced_count
    completion_ratio = placed_count / total_count if total_count else 1.0
    executable = fail_count == 0 and (total_count == 0 or placed_count > 0)
    complete = executable and unplaced_count == 0 and placed_count == total_count
    stable_tie_breaker = _stable_candidate_key(candidate)

    sort_key = (
        0 if fail_count else 1,
        1 if executable else 0,
        1 if complete else 0,
        # complete 档内比装载率（都全装下时，车越小装载率越高者胜）；
        # 非 complete 档保持完成率优先，业务底线不变。
        float(metrics.get("volume_utilization", 0) or 0) if complete else completion_ratio,
        -unplaced_count,
        float(metrics.get("volume_utilization", 0) or 0),
        float(metrics.get("weight_utilization", 0) or 0),
        -int(metrics.get("vehicle_count", 1) or 1),
        -float(metrics.get("vehicle_cost", 0) or 0),
        -int(metrics.get("unload_inversion_count", 0) or 0),
        -risk_count,
        -float(metrics.get("elapsed_ms", 0) or 0),
        stable_tie_breaker,
    )
    return {
        "sort_key": sort_key,
        "fail_count": fail_count,
        "warn_count": warn_count,
        "review_count": review_count,
        "risk_count": risk_count,
        "placed_count": placed_count,
        "unplaced_count": unplaced_count,
        "completion_ratio": completion_ratio,
        "executable": executable,
        "complete": complete,
        "stable_tie_breaker": stable_tie_breaker,
        "rejected_reason": "hard_rule_fail" if fail_count else "",
    }
