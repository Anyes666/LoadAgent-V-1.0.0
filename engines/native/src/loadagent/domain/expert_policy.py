"""Versioned, jointly approved expert loading rules."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import Any, Mapping, Sequence

from src.loadagent.domain.operational_contracts import canonical_sha256


EXPERT_POLICY_VERSION = "loadagent-expert-policy-v1"
REQUIRED_APPROVAL_ROLES = frozenset({"MASTER_OPERATOR", "FORKLIFT_OPERATOR", "SAFETY_OFFICER"})


class ExpertPolicyError(ValueError):
    """Raised when rule governance or evaluation input is invalid."""


class RuleStatus(str, Enum):
    DRAFT = "DRAFT"
    REVIEWED = "REVIEWED"
    APPROVED = "APPROVED"
    RETIRED = "RETIRED"


@dataclass(frozen=True)
class PolicyCondition:
    field: str
    operator: str
    value: Any = None


@dataclass(frozen=True)
class RuleApproval:
    role: str
    actor_id: str
    approved_at: datetime
    evidence_sha256: str


@dataclass(frozen=True)
class ExpertRule:
    rule_id: str
    revision: int
    status: RuleStatus
    applicable_categories: tuple[str, ...]
    conditions: tuple[PolicyCondition, ...]
    allowed_orientations: tuple[str, ...] = ()
    bottom_required: bool | None = None
    pressure_limit_kg: float | None = None
    anti_roll_required: bool | None = None
    tie_down_required: bool | None = None
    forklift_directions: tuple[str, ...] = ()
    unload_sequence_policy: str | None = None
    manual_review_level: str = "NONE"
    effective_from: datetime | None = None
    effective_until: datetime | None = None
    approvals: tuple[RuleApproval, ...] = ()

    def controls(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for field in (
            "allowed_orientations",
            "bottom_required",
            "pressure_limit_kg",
            "anti_roll_required",
            "tie_down_required",
            "forklift_directions",
            "unload_sequence_policy",
            "manual_review_level",
        ):
            value = getattr(self, field)
            if value not in (None, (), "", "NONE"):
                values[field] = value
        return values


def _aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


def _valid_sha256(value: str) -> bool:
    text = str(value or "")
    return len(text) == 64 and all(char in "0123456789abcdefABCDEF" for char in text)


def mark_rule_reviewed(rule: ExpertRule) -> ExpertRule:
    if rule.status is not RuleStatus.DRAFT:
        raise ExpertPolicyError("only_draft_rule_can_be_reviewed")
    if not str(rule.rule_id).strip() or rule.revision < 1:
        raise ExpertPolicyError("rule_identity_invalid")
    for value in (rule.effective_from, rule.effective_until):
        if value is not None and not _aware(value):
            raise ExpertPolicyError("rule_effective_time_timezone_required")
    if rule.effective_from and rule.effective_until and rule.effective_from > rule.effective_until:
        raise ExpertPolicyError("rule_effective_window_invalid")
    if rule.pressure_limit_kg is not None and rule.pressure_limit_kg < 0:
        raise ExpertPolicyError("pressure_limit_nonnegative_required")
    return replace(rule, status=RuleStatus.REVIEWED)


def add_rule_approval(rule: ExpertRule, approval: RuleApproval) -> ExpertRule:
    if rule.status is not RuleStatus.REVIEWED:
        raise ExpertPolicyError("approval_requires_reviewed_rule")
    role = str(approval.role).strip().upper()
    actor = str(approval.actor_id).strip()
    if role not in REQUIRED_APPROVAL_ROLES:
        raise ExpertPolicyError("approval_role_invalid")
    if not actor:
        raise ExpertPolicyError("approval_actor_required")
    if not _aware(approval.approved_at):
        raise ExpertPolicyError("approval_timezone_required")
    if not _valid_sha256(approval.evidence_sha256):
        raise ExpertPolicyError("approval_evidence_sha256_invalid")
    existing_roles = {item.role.upper() for item in rule.approvals}
    if role in existing_roles:
        raise ExpertPolicyError("approval_role_duplicate")
    normalized = replace(approval, role=role, actor_id=actor)
    approvals = (*rule.approvals, normalized)
    status = (
        RuleStatus.APPROVED
        if {item.role for item in approvals} == REQUIRED_APPROVAL_ROLES
        else RuleStatus.REVIEWED
    )
    return replace(rule, approvals=approvals, status=status)


def retire_rule(rule: ExpertRule) -> ExpertRule:
    if rule.status is not RuleStatus.APPROVED:
        raise ExpertPolicyError("only_approved_rule_can_be_retired")
    return replace(rule, status=RuleStatus.RETIRED)


def _condition_matches(condition: PolicyCondition, cargo: Mapping[str, Any]) -> bool:
    field = str(condition.field).strip()
    operator = str(condition.operator).strip().upper()
    actual = cargo.get(field)
    if operator == "EQ":
        return actual == condition.value
    if operator == "IN":
        if not isinstance(condition.value, (list, tuple, set, frozenset)):
            raise ExpertPolicyError("in_condition_requires_collection")
        return actual in condition.value
    if operator == "EXISTS":
        return (actual is not None) is bool(condition.value)
    if operator in {"GT", "GTE", "LT", "LTE"}:
        try:
            left = float(actual)
            right = float(condition.value)
        except (TypeError, ValueError):
            return False
        return {
            "GT": left > right,
            "GTE": left >= right,
            "LT": left < right,
            "LTE": left <= right,
        }[operator]
    raise ExpertPolicyError("condition_operator_invalid")


def _active(rule: ExpertRule, at: datetime) -> bool:
    if rule.status is not RuleStatus.APPROVED:
        return False
    if rule.effective_from and at < rule.effective_from:
        return False
    if rule.effective_until and at > rule.effective_until:
        return False
    return True


def execute_expert_rules(
    rules: Sequence[ExpertRule],
    cargo: Mapping[str, Any],
    *,
    at: datetime,
) -> dict[str, Any]:
    if not _aware(at):
        raise ExpertPolicyError("evaluation_timezone_required")
    category = str(cargo.get("category") or "").strip()
    matched: list[ExpertRule] = []
    ignored_unapproved: list[str] = []
    for rule in sorted(rules, key=lambda item: (item.rule_id, item.revision)):
        if rule.status is not RuleStatus.APPROVED:
            ignored_unapproved.append(rule.rule_id)
            continue
        if not _active(rule, at):
            continue
        if rule.applicable_categories and category not in rule.applicable_categories:
            continue
        if all(_condition_matches(condition, cargo) for condition in rule.conditions):
            matched.append(rule)

    control_sources: dict[str, tuple[Any, str]] = {}
    conflicts: list[dict[str, Any]] = []
    requirements: dict[str, Any] = {}
    for rule in matched:
        for field, value in rule.controls().items():
            prior = control_sources.get(field)
            if prior is not None and prior[0] != value:
                conflicts.append(
                    {
                        "field": field,
                        "rule_ids": sorted({prior[1], rule.rule_id}),
                        "values": [prior[0], value],
                    }
                )
                continue
            control_sources[field] = (value, rule.rule_id)
            requirements[field] = value
    body = {
        "contract_version": EXPERT_POLICY_VERSION,
        "status": "MANUAL_LOAD_REVIEW" if conflicts else "PASS",
        "matched_rule_ids": [rule.rule_id for rule in matched],
        "ignored_unapproved_rule_ids": sorted(set(ignored_unapproved)),
        "requirements": requirements,
        "conflicts": conflicts,
        "rule_versions": {rule.rule_id: rule.revision for rule in matched},
    }
    return {**body, "execution_sha256": canonical_sha256(body)}


__all__ = [
    "EXPERT_POLICY_VERSION",
    "ExpertPolicyError",
    "ExpertRule",
    "PolicyCondition",
    "REQUIRED_APPROVAL_ROLES",
    "RuleApproval",
    "RuleStatus",
    "add_rule_approval",
    "execute_expert_rules",
    "mark_rule_reviewed",
    "retire_rule",
]
