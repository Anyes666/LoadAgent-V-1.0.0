"""Read-only UI status projection for the operator console."""

from __future__ import annotations

from typing import Any, Mapping

from src.loadagent.application.operator_application import decision_fingerprint


CALCULATION_STATUS_LABELS = {
    "COMPLETE_FEASIBLE": "计算完成：可行",
    "PARTIAL_FEASIBLE": "计算完成：部分可行",
    "FORMALLY_INFEASIBLE": "已证明不可行",
    "ALGORITHM_NOT_SOLVED": "算法未求得方案",
    "DEGRADED_CANDIDATE": "计算结果降级：需复核",
    "TIME_BUDGET_EXCEEDED": "时间预算已用尽",
    "INVALID_INPUT": "输入无效",
    "SOLVER_EXECUTION_FAILED": "求解执行失败",
    "UNKNOWN_MAPPING": "计算状态待确认",
    "NOT_AVAILABLE": "暂无运行结果",
}
MANUAL_STATUS_LABELS = {
    "unreviewed": "未审核",
    "needs_review": "待复核",
    "approved": "已通过（本地人工记录）",
    "rejected": "已退回",
    "stale": "审核已失效",
    "NOT_AVAILABLE": "暂无运行结果",
}


def _records(value: Any) -> list[dict]:
    return [dict(item) for item in value or () if isinstance(item, Mapping)]


def _calculation_status(decision: Mapping[str, Any]) -> str:
    status, planner = str(decision.get("status") or ""), str(decision.get("planner_status") or "")
    audit = decision.get("audit") if isinstance(decision.get("audit"), Mapping) else {}
    if bool(
        audit.get("time_budget_exhausted") or decision.get("time_budget_exhausted")
    ) or planner in {"timeout", "time_budget_exceeded"}:
        return "TIME_BUDGET_EXCEEDED"
    if (
        status in {"complete_safe_plan", "partial_safe_plan"}
        and decision.get("executable") is False
    ):
        return "DEGRADED_CANDIDATE"
    if status == "complete_safe_plan":
        return "COMPLETE_FEASIBLE"
    if status == "partial_safe_plan":
        return "PARTIAL_FEASIBLE"
    if status == "input_repair_required":
        return "INVALID_INPUT"
    if status == "system_failure" or planner in {"failed", "unavailable", "execution_failed"}:
        return "SOLVER_EXECUTION_FAILED"
    if status == "planner_degraded":
        return "DEGRADED_CANDIDATE"
    if status == "blocked" or planner in {"blocked", "not_solved"}:
        return "ALGORITHM_NOT_SOLVED"
    return "UNKNOWN_MAPPING"  # Never turn blocked into formal infeasibility.


def _selected_candidate_id(decision: Mapping[str, Any]) -> str:
    audit = (
        decision.get("candidate_audit")
        if isinstance(decision.get("candidate_audit"), Mapping)
        else {}
    )
    selected = audit.get("selected_candidate")
    if isinstance(selected, Mapping) and selected.get("candidate_id") is not None:
        return str(selected["candidate_id"])
    return "NOT_AVAILABLE"


def build_operator_status_view(
    decision: Mapping[str, Any] | None, review: Mapping[str, Any] | None = None
) -> dict:
    if not isinstance(decision, Mapping):
        return {
            "trace_id": "NOT_AVAILABLE",
            "display_run_id": "NOT_AVAILABLE",
            "solution_fingerprint": "",
            "fingerprint_short": "NOT_AVAILABLE",
            "selected_candidate_id": "NOT_AVAILABLE",
            "selected_vehicle_id": "NOT_AVAILABLE",
            "calculation_status": "NOT_AVAILABLE",
            "calculation_label": CALCULATION_STATUS_LABELS["NOT_AVAILABLE"],
            "rule_status": "规则：暂无运行结果",
            "manual_review_status": "NOT_AVAILABLE",
            "manual_review_label": MANUAL_STATUS_LABELS["NOT_AVAILABLE"],
            "hard_failure_count": 0,
            "warning_count": 0,
            "manual_rule_review_count": 0,
            "not_evaluated_count": 0,
            "fallback_applied": False,
            "is_current": False,
            "reviewer_name": "",
        }
    fingerprint, trace_id = (
        decision_fingerprint(dict(decision)),
        str(decision.get("trace_id") or "NOT_AVAILABLE"),
    )
    risks = _records(decision.get("rule_risk_report"))
    hard = sum(item.get("status") == "fail" for item in risks)
    warnings = sum(item.get("status") in {"warn", "warning"} for item in risks)
    manual_rule_review = sum(item.get("status") == "manual_review" for item in risks)
    not_evaluated = sum(item.get("status") == "not_evaluated" for item in risks)
    audit = (
        decision.get("candidate_audit")
        if isinstance(decision.get("candidate_audit"), Mapping)
        else {}
    )
    vehicles = _records(decision.get("vehicle_plan"))
    selected_vehicle = (
        str(vehicles[0].get("vehicle_id"))
        if vehicles and vehicles[0].get("vehicle_id")
        else "NOT_AVAILABLE"
    )
    review_current = (
        isinstance(review, Mapping)
        and review.get("decision_fingerprint") == fingerprint
        and review.get("trace_id") == trace_id
    )
    calc = _calculation_status(decision)
    if isinstance(review, Mapping) and not review_current:
        manual, reviewer = "stale", str(review.get("reviewer_name") or "")
    elif review_current:
        manual, reviewer = (
            str(review.get("review_status") or "unreviewed"),
            str(review.get("reviewer_name") or ""),
        )
    else:
        manual, reviewer = (
            (
                "needs_review"
                if hard
                or warnings
                or manual_rule_review
                or not_evaluated
                or calc != "COMPLETE_FEASIBLE"
                else "unreviewed"
            ),
            "",
        )
    return {
        "trace_id": trace_id,
        "display_run_id": trace_id,
        "solution_fingerprint": fingerprint,
        "fingerprint_short": fingerprint[:12],
        "selected_candidate_id": _selected_candidate_id(decision),
        "selected_vehicle_id": selected_vehicle,
        "calculation_status": calc,
        "calculation_label": CALCULATION_STATUS_LABELS[calc],
        "rule_status": f"规则：{hard}项硬失败 / {warnings}项警告 / {manual_rule_review}项待人工复核 / {not_evaluated}项未评估",
        "manual_review_status": manual,
        "manual_review_label": MANUAL_STATUS_LABELS.get(manual, "审核状态待确认"),
        "hard_failure_count": hard,
        "warning_count": warnings,
        "manual_rule_review_count": manual_rule_review,
        "not_evaluated_count": not_evaluated,
        "fallback_applied": bool(audit.get("fallback_triggered") or audit.get("fallback_selected")),
        "is_current": review_current or review is None,
        "reviewer_name": reviewer,
    }
