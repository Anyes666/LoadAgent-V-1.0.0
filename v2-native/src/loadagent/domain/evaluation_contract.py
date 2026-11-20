"""Evidence labels and claim gates for replay, shadow, and field reports."""

from __future__ import annotations

from enum import Enum
import math
from typing import Any, Mapping

from src.loadagent.domain.operational_contracts import MoneyAmount, ValueStatus, canonical_sha256


EVALUATION_CONTRACT_VERSION = "loadagent-evaluation-evidence-v1"


class ConclusionLabel(str, Enum):
    FIXTURE_ONLY = "NON_ENTERPRISE_FIXTURE"
    HISTORICAL_REPLAY = "HISTORICAL_REPLAY"
    SHADOW_TRIAL = "SHADOW_TRIAL"
    FIELD_EXECUTED = "FIELD_EXECUTED"


def build_evaluation_gate(
    *,
    conclusion_label: ConclusionLabel | str,
    actual_execution_status: str,
    actual_total_cost: MoneyAmount,
    field_safety_signed: bool,
) -> dict[str, Any]:
    raw_label = (
        conclusion_label.value
        if isinstance(conclusion_label, ConclusionLabel)
        else conclusion_label
    )
    try:
        label = ConclusionLabel(str(raw_label).upper())
    except ValueError as exc:
        raise ValueError("conclusion_label_invalid") from exc
    actual_status = str(actual_execution_status or "").upper()
    field_evidence = (
        label is ConclusionLabel.FIELD_EXECUTED
        and actual_status == "VERIFIED_EXECUTED"
        and actual_total_cost.status is ValueStatus.KNOWN
        and bool(field_safety_signed)
    )
    body = {
        "contract_version": EVALUATION_CONTRACT_VERSION,
        "conclusion_label": label.value,
        "actual_execution_status": actual_status,
        "actual_cost_status": actual_total_cost.status.value,
        "field_safety_signed": bool(field_safety_signed),
        "claim_scope": "VERIFIED_FIELD_EVIDENCE"
        if field_evidence
        else {
            ConclusionLabel.FIXTURE_ONLY: "FIXTURE_ONLY_NO_ENTERPRISE_CLAIM",
            ConclusionLabel.HISTORICAL_REPLAY: "HISTORICAL_REPLAY_ONLY",
            ConclusionLabel.SHADOW_TRIAL: "SHADOW_ONLY_NOT_EXECUTED",
            ConclusionLabel.FIELD_EXECUTED: "FIELD_EVIDENCE_INCOMPLETE",
        }[label],
        "enterprise_savings_claim_allowed": field_evidence,
        "production_release_allowed": False,
    }
    return {**body, "gate_sha256": canonical_sha256(body)}


def validate_claim_text(text: str, gate: Mapping[str, Any]) -> dict[str, Any]:
    forbidden = (
        "企业节省",
        "已节省",
        "提高利润",
        "利润提升",
        "超过人工",
        "生产收益",
    )
    hits = sorted(term for term in forbidden if term in str(text))
    allowed = bool(gate.get("enterprise_savings_claim_allowed")) or not hits
    body = {
        "contract_version": EVALUATION_CONTRACT_VERSION,
        "status": "PASS" if allowed else "BLOCKED_UNSUPPORTED_CLAIM",
        "unsupported_terms": [] if allowed else hits,
    }
    return {**body, "report_sha256": canonical_sha256(body)}


def summarize_runtime_samples(
    samples_seconds: list[float] | tuple[float, ...],
    *,
    conclusion_label: ConclusionLabel | str,
) -> dict[str, Any]:
    values = []
    for value in samples_seconds:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("runtime_sample_numeric_required")
        number = float(value)
        if not math.isfinite(number) or number < 0:
            raise ValueError("runtime_sample_nonnegative_finite_required")
        values.append(number)
    if not values:
        raise ValueError("runtime_samples_required")
    raw_label = (
        conclusion_label.value
        if isinstance(conclusion_label, ConclusionLabel)
        else conclusion_label
    )
    label = ConclusionLabel(str(raw_label).upper())
    ordered = sorted(values)

    def nearest_rank(percentile: float) -> float:
        index = max(0, math.ceil(percentile * len(ordered)) - 1)
        return ordered[index]

    body = {
        "contract_version": EVALUATION_CONTRACT_VERSION,
        "conclusion_label": label.value,
        "sample_count": len(ordered),
        "p50_seconds": nearest_rank(0.50),
        "p95_seconds": nearest_rank(0.95),
        "max_seconds": ordered[-1],
        "enterprise_benefit_claim_allowed": False,
    }
    return {**body, "summary_sha256": canonical_sha256(body)}


__all__ = [
    "ConclusionLabel",
    "EVALUATION_CONTRACT_VERSION",
    "build_evaluation_gate",
    "summarize_runtime_samples",
    "validate_claim_text",
]
