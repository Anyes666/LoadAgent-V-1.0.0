"""Hard-rule admission and explainable A/B/C candidate views."""

from __future__ import annotations

from enum import Enum
from typing import Any, Mapping, Sequence

from src.loadagent.domain.loading_state import VehicleLoadSnapshot, validate_locked_candidate
from src.loadagent.domain.operational_contracts import (
    MoneyAmount,
    ValueStatus,
    canonical_sha256,
)


SAFE_CANDIDATE_VERSION = "loadagent-safe-candidates-v1"
DEFAULT_HARD_RULE_IDS = frozenset({"R001", "R002", "R003", "R004", "R005", "R006", "R012", "R013"})
ECONOMIC_FIELDS = (
    "revenue",
    "vehicle_cost",
    "waiting_cost",
    "breach_cost",
    "temporary_vehicle_cost",
    "handling_cost",
    "rehandle_cost",
    "damage_risk_cost",
    "inspection_cost",
)


class CandidateStatus(str, Enum):
    REJECTED_HARD_RULE = "REJECTED_HARD_RULE"
    MANUAL_LOAD_REVIEW = "MANUAL_LOAD_REVIEW"
    SAFE_FOR_CONFIRMATION = "SAFE_FOR_CONFIRMATION"


def verify_candidate_selection(value: Mapping[str, Any]) -> dict[str, Any]:
    selection = dict(value)
    recorded_hash = str(selection.pop("selection_sha256", "")).upper()
    if selection.get("contract_version") != SAFE_CANDIDATE_VERSION:
        raise ValueError("candidate_selection_version_invalid")
    if recorded_hash != canonical_sha256(selection):
        raise ValueError("candidate_selection_sha256_invalid")
    groups = {
        "safe": selection.get("safe_candidates") or [],
        "manual": selection.get("manual_review_candidates") or [],
        "rejected": selection.get("rejected_candidates") or [],
    }
    expected_group_status = {
        "safe": CandidateStatus.SAFE_FOR_CONFIRMATION.value,
        "manual": CandidateStatus.MANUAL_LOAD_REVIEW.value,
        "rejected": CandidateStatus.REJECTED_HARD_RULE.value,
    }
    ids_by_group: dict[str, set[str]] = {}
    all_ids: list[str] = []
    for name, rows in groups.items():
        if not isinstance(rows, list) or any(not isinstance(row, Mapping) for row in rows):
            raise ValueError("candidate_selection_rows_invalid")
        ids = [str(row.get("candidate_id") or "").strip() for row in rows]
        if any(not candidate_id for candidate_id in ids) or len(ids) != len(set(ids)):
            raise ValueError("candidate_selection_ids_invalid")
        if any(str(row.get("status") or "") != expected_group_status[name] for row in rows):
            raise ValueError("candidate_selection_group_status_invalid")
        ids_by_group[name] = set(ids)
        all_ids.extend(ids)
    if len(all_ids) != len(set(all_ids)):
        raise ValueError("candidate_selection_groups_overlap")
    expected_status = "SAFE_CANDIDATES_AVAILABLE" if ids_by_group["safe"] else "NO_SAFE_CANDIDATE"
    if selection.get("status") != expected_status:
        raise ValueError("candidate_selection_status_invalid")
    views = selection.get("objective_views") or []
    if not isinstance(views, list) or any(not isinstance(view, Mapping) for view in views):
        raise ValueError("candidate_selection_rows_invalid")
    if [view.get("objective") for view in views] != [
        "A_MAX_CONTRIBUTION_PROFIT",
        "B_MIN_MOVEMENT",
        "C_MIN_DEADLINE_RISK",
    ]:
        raise ValueError("candidate_selection_objective_views_invalid")
    objective_ids: list[str] = []
    for view in views:
        candidate_id = view.get("candidate_id")
        if view.get("status") == "DETERMINED":
            candidate_id = str(candidate_id or "").strip()
            if not candidate_id or candidate_id not in ids_by_group["safe"]:
                raise ValueError("candidate_selection_objective_reference_invalid")
            if candidate_id not in objective_ids:
                objective_ids.append(candidate_id)
        elif candidate_id is not None:
            raise ValueError("candidate_selection_objective_reference_invalid")
    if views != _objective_views(groups["safe"]):
        raise ValueError("candidate_selection_objective_views_invalid")
    top_ids = [str(item) for item in selection.get("top_candidate_ids") or []]
    if (
        len(top_ids) != len(set(top_ids))
        or not set(top_ids) <= ids_by_group["safe"]
        or top_ids != objective_ids[:3]
    ):
        raise ValueError("top_candidates_not_safe")
    return {**selection, "selection_sha256": recorded_hash}


def _money(value: Any) -> MoneyAmount:
    if isinstance(value, MoneyAmount):
        return value
    if isinstance(value, Mapping):
        try:
            status = ValueStatus(str(value.get("status") or "MISSING").upper())
        except ValueError:
            return MoneyAmount.missing()
        return MoneyAmount(status, value.get("amount_yuan"), value.get("evidence_sha256"))
    return MoneyAmount.missing()


def contribution_profit(economics: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = dict(economics or {})
    values = {field: _money(raw.get(field)) for field in ECONOMIC_FIELDS}
    missing = sorted(
        field for field, value in values.items() if value.status is ValueStatus.MISSING
    )
    if missing:
        return {
            "status": "NOT_DETERMINABLE",
            "amount_yuan": None,
            "missing_fields": missing,
        }
    amount = values["revenue"].arithmetic_value() - sum(
        values[field].arithmetic_value() for field in ECONOMIC_FIELDS if field != "revenue"
    )
    return {
        "status": "KNOWN",
        "amount_yuan": round(amount, 2),
        "missing_fields": [],
    }


def _rules(candidate: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    for field in ("rule_results", "post_check", "rule_risk_report"):
        value = candidate.get(field)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, Mapping)]
    return []


def _candidate_signature(candidate: Mapping[str, Any]) -> str:
    placements = candidate.get("result") or candidate.get("placements")
    if isinstance(placements, list):
        normalized = sorted(
            [dict(row) for row in placements if isinstance(row, Mapping)],
            key=lambda row: (str(row.get("vehicle_id") or ""), str(row.get("cargo_id") or "")),
        )
        return canonical_sha256(
            {
                "placements": normalized,
                "vehicle_ids": sorted(str(value) for value in candidate.get("vehicle_ids") or []),
            }
        )
    explicit = str(candidate.get("plan_signature") or "").strip()
    return explicit or canonical_sha256({"candidate_id": candidate.get("candidate_id")})


def _number(candidate: Mapping[str, Any], field: str) -> float | None:
    metrics = candidate.get("metrics") or {}
    value = metrics.get(field) if isinstance(metrics, Mapping) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def evaluate_candidate(
    candidate: Mapping[str, Any],
    *,
    load_snapshot: VehicleLoadSnapshot | None = None,
    hard_rule_ids: Sequence[str] = tuple(DEFAULT_HARD_RULE_IDS),
) -> dict[str, Any]:
    candidate_id = str(candidate.get("candidate_id") or "").strip()
    if not candidate_id:
        raise ValueError("candidate_id_required")
    hard_ids = {str(value).upper() for value in hard_rule_ids}
    hard_failures = []
    manual_reasons = []
    for result in _rules(candidate):
        status = str(result.get("status") or "").strip().lower()
        rule_id = str(result.get("rule_id") or "").strip().upper()
        hard = bool(result.get("hard_rule")) or rule_id in hard_ids
        if status in {"fail", "block", "blocked"} and hard:
            hard_failures.append(rule_id or "UNNAMED_HARD_RULE")
        elif status in {"fail", "block", "blocked"}:
            manual_reasons.append(rule_id or "NON_HARD_RULE_FAILURE")
        elif status in {"manual_review", "unknown"}:
            manual_reasons.append(rule_id or status.upper())
    expert = candidate.get("expert_policy_result") or {}
    if isinstance(expert, Mapping) and expert.get("status") == "MANUAL_LOAD_REVIEW":
        manual_reasons.append("EXPERT_RULE_CONFLICT")
    lock_report = None
    if load_snapshot is not None:
        placements = candidate.get("result") or candidate.get("placements") or []
        lock_report = validate_locked_candidate(
            load_snapshot,
            [row for row in placements if isinstance(row, Mapping)],
        )
        if lock_report["status"] != "PASS":
            hard_failures.extend(issue["code"] for issue in lock_report["issues"])
    if hard_failures:
        status = CandidateStatus.REJECTED_HARD_RULE
    elif manual_reasons or bool(candidate.get("manual_review_required")):
        status = CandidateStatus.MANUAL_LOAD_REVIEW
    else:
        status = CandidateStatus.SAFE_FOR_CONFIRMATION
    return {
        "candidate_id": candidate_id,
        "status": status.value,
        "hard_failure_reasons": sorted(set(hard_failures)),
        "manual_review_reasons": sorted(set(manual_reasons)),
        "profit": contribution_profit(candidate.get("economics")),
        "movement_count": _number(candidate, "movement_count"),
        "deadline_risk_score": _number(candidate, "deadline_risk_score"),
        "volume_utilization": _number(candidate, "volume_utilization"),
        "signature": _candidate_signature(candidate),
        "lock_report": lock_report,
    }


def _view(
    objective: str,
    candidates: Sequence[dict[str, Any]],
    *,
    field: str,
    reverse: bool,
) -> dict[str, Any]:
    if not candidates:
        return {
            "objective": objective,
            "status": "NO_SAFE_CANDIDATE",
            "candidate_id": None,
            "missing_candidate_ids": [],
        }
    missing = [item["candidate_id"] for item in candidates if item.get(field) is None]
    if missing:
        return {
            "objective": objective,
            "status": "NOT_DETERMINABLE",
            "candidate_id": None,
            "missing_candidate_ids": sorted(missing),
        }
    ranked = sorted(
        candidates,
        key=lambda item: (
            -float(item[field]) if reverse else float(item[field]),
            item["candidate_id"],
        ),
    )
    return {
        "objective": objective,
        "status": "DETERMINED",
        "candidate_id": ranked[0]["candidate_id"],
        "value": ranked[0][field],
        "missing_candidate_ids": [],
    }


def _objective_views(safe: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not safe:
        profit_view = {
            "objective": "A_MAX_CONTRIBUTION_PROFIT",
            "status": "NO_SAFE_CANDIDATE",
            "candidate_id": None,
            "missing_candidate_ids": [],
        }
    else:
        profit_missing = [
            item["candidate_id"] for item in safe if item["profit"]["status"] != "KNOWN"
        ]
        if profit_missing:
            profit_view = {
                "objective": "A_MAX_CONTRIBUTION_PROFIT",
                "status": "NOT_DETERMINABLE",
                "candidate_id": None,
                "missing_candidate_ids": sorted(profit_missing),
            }
        else:
            ranked_profit = sorted(
                safe,
                key=lambda item: (
                    -float(item["profit"]["amount_yuan"]),
                    item["candidate_id"],
                ),
            )
            profit_view = {
                "objective": "A_MAX_CONTRIBUTION_PROFIT",
                "status": "DETERMINED",
                "candidate_id": ranked_profit[0]["candidate_id"],
                "value_yuan": ranked_profit[0]["profit"]["amount_yuan"],
                "missing_candidate_ids": [],
            }
    return [
        profit_view,
        _view("B_MIN_MOVEMENT", safe, field="movement_count", reverse=False),
        _view(
            "C_MIN_DEADLINE_RISK",
            safe,
            field="deadline_risk_score",
            reverse=False,
        ),
    ]


def select_safe_top3(
    candidates: Sequence[Mapping[str, Any]],
    *,
    load_snapshot: VehicleLoadSnapshot | None = None,
    hard_rule_ids: Sequence[str] = tuple(DEFAULT_HARD_RULE_IDS),
) -> dict[str, Any]:
    evaluated = [
        evaluate_candidate(
            candidate,
            load_snapshot=load_snapshot,
            hard_rule_ids=hard_rule_ids,
        )
        for candidate in candidates
    ]
    evaluated.sort(key=lambda item: item["candidate_id"])
    unique: list[dict[str, Any]] = []
    duplicate_ids: list[str] = []
    seen_signatures: set[str] = set()
    for item in evaluated:
        if item["signature"] in seen_signatures:
            duplicate_ids.append(item["candidate_id"])
            continue
        seen_signatures.add(item["signature"])
        unique.append(item)
    safe = [
        item for item in unique if item["status"] == CandidateStatus.SAFE_FOR_CONFIRMATION.value
    ]
    manual = [item for item in unique if item["status"] == CandidateStatus.MANUAL_LOAD_REVIEW.value]
    rejected = [
        item for item in unique if item["status"] == CandidateStatus.REJECTED_HARD_RULE.value
    ]
    views = _objective_views(safe)
    selected_ids: list[str] = []
    for view in views:
        candidate_id = view.get("candidate_id")
        if candidate_id and candidate_id not in selected_ids:
            selected_ids.append(candidate_id)
    selected_ids = selected_ids[:3]
    body = {
        "contract_version": SAFE_CANDIDATE_VERSION,
        "status": "SAFE_CANDIDATES_AVAILABLE" if safe else "NO_SAFE_CANDIDATE",
        "objective_views": views,
        "top_candidate_ids": selected_ids,
        "safe_candidates": safe,
        "manual_review_candidates": manual,
        "rejected_candidates": rejected,
        "duplicate_candidate_ids": sorted(duplicate_ids),
    }
    return {**body, "selection_sha256": canonical_sha256(body)}


__all__ = [
    "CandidateStatus",
    "DEFAULT_HARD_RULE_IDS",
    "ECONOMIC_FIELDS",
    "SAFE_CANDIDATE_VERSION",
    "contribution_profit",
    "evaluate_candidate",
    "select_safe_top3",
    "verify_candidate_selection",
]
