"""Grounded, read-only decision chat for the commercial prototype.

In grounded DeepSeek mode, the model may read the full Decision Package and
return an answer with evidence refs; local validation rejects fabricated facts.
It still never mutates the Decision Package or authorizes operations.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any, Mapping, Protocol
import unicodedata

from src.loadagent.application.operator_application import decision_fingerprint
from src.loadagent.exports.rule_risk_presentation import RULE_GROUPS, STATUS_TEXT
from src.loadagent.exports.rule_risk_report import HARD_RULE_IDS, RULE_CATALOG


ANSWER_PLAN_VERSION = "answer-plan-v1"
QUERY_INTENT_VERSION = "query-intent-v1"
EXPRESSION_PLAN_VERSION = "expression-plan-v2"
FACT_CATALOG_VERSION = "decision-fact-catalog-v2"
CHAT_CONTRACT_VERSION = "decision-chat-v2"
SUPPORTED_PACKAGE_VERSION = "commercial-prototype-v1"

LLM_GENERATES_FINAL_BUSINESS_TEXT = False
LLM_GENERATES_ANSWER_PLAN_ONLY = False
LLM_GENERATES_EXPRESSION_PLAN_ONLY = True
LLM_SELECTS_READ_ONLY_QUERY_INTENT = True
FINAL_FACT_RENDERING_IS_DETERMINISTIC = True
DECISION_PACKAGE_IS_ONLY_FACT_SOURCE = True
ANSWER_FINGERPRINT_MUST_MATCH_CURRENT_PACKAGE = True
UNTRUSTED_PACKAGE_TEXT_SENT_TO_LLM = True
RULE_RISK_REPORT_IS_ONLY_RISK_SOURCE = True
LLM_GENERATES_RISK_FACTS = False
LLM_GENERATES_RECOVERY_ACTIONS = False
MODEL_BUSINESS_FACT_ACCESS_COUNT = 1
MODEL_BUSINESS_TOOL_EXECUTION_COUNT = 0
MODEL_FINAL_TEXT_COUNT = 0
MODEL_GENERATED_ACTION_TEXT_COUNT = 0
MODEL_GENERATED_VERDICT_COUNT = 0
MODEL_GENERATED_FINAL_TEXT_ENABLED = True
MODEL_GENERATED_FINAL_TEXT_COUNT = 0
LOCAL_VERDICT_COMPUTATION = True
LOCAL_ACTION_SELECTION = True
LOCAL_MANUAL_REVIEW_COMPUTATION = True
MODEL_CAN_CHANGE_VERDICT = False
FACT_CATALOG_DERIVED_FROM_PACKAGE = True
FACT_CATALOG_WRITTEN_TO_PACKAGE = False
DECISION_PACKAGE_MUTATED = False
DECISION_FINGERPRINT_UNCHANGED = True
ACTIONS_RENDERED_FROM_LOCAL_CODES = True
NO_SELF_IMPOSED_TOKEN_CAP = True
USER_TOKEN_LIMIT = None
CONTINUE_UNTIL_GOAL_COMPLETE = True

GROUNDING_STATUSES = {
    "validated",
    "local_only",
    "provider_validation_failed",
    "provider_transport_failed",
    "provider_not_authorized",
    "provider_not_configured",
    "stale_plan",
    "invalid_package",
}

TOOL_NAMES = {
    "get_plan_overview",
    "get_cargo_fact",
    "get_order_fact",
    "get_vehicle_fact",
    "get_unload_fact",
    "get_candidate_comparison",
    "get_plan_summary",
    "get_unplaced_list",
    "get_cargo_status",
    "get_unplaced_reason",
    "get_plan_risks",
    "get_operation_guidance",
    "get_vehicle_selection_evidence",
}

TEMPLATE_ROLES = {
    "capability_v1": (),
    "model_identity_v1": (),
    "not_evaluated_meaning_v1": (),
    "plan_summary_v1": (
        "plan_status",
        "executable",
        "placed_count",
        "unplaced_count",
        "vehicle_ids",
        "volume_utilization",
        "weight_utilization",
        "hard_fail_count",
        "warning_count",
        "manual_review_count",
        "not_evaluated_count",
    ),
    "plan_result_explanation_v1": (
        "plan_status",
        "executable",
        "placed_count",
        "unplaced_count",
        "vehicle_ids",
        "volume_utilization",
        "weight_utilization",
        "hard_fail_count",
        "warning_count",
        "manual_review_count",
        "not_evaluated_count",
    ),
    "utilization_boundary_v1": (
        "plan_status",
        "executable",
        "placed_count",
        "unplaced_count",
        "vehicle_ids",
        "volume_utilization",
        "weight_utilization",
        "hard_fail_count",
        "warning_count",
        "manual_review_count",
        "not_evaluated_count",
    ),
    "unplaced_list_v1": ("unplaced_count", "unplaced_cargo_reasons"),
    "cargo_status_v1": ("cargo_id", "cargo_state"),
    "cargo_location_v1": (
        "cargo_id",
        "cargo_state",
        "vehicle_id",
        "coordinate_x",
        "coordinate_y",
        "coordinate_z",
        "coordinates_validated",
        "plan_executable",
    ),
    "cargo_placement_basis_v1": (
        "cargo_id",
        "cargo_state",
        "vehicle_id",
        "coordinate_x",
        "coordinate_y",
        "coordinate_z",
        "coordinates_validated",
        "orientation",
        "load_seq",
        "unload_seq",
        "plan_executable",
    ),
    "unplaced_reason_v1": (
        "cargo_id",
        "primary_reason",
        "secondary_reasons",
        "reason_source",
        "reason_confidence",
    ),
    "plan_risk_v1": (
        "hard_fail_count",
        "warning_count",
        "manual_review_count",
        "not_evaluated_count",
        "risk_states",
        "affected_cargo_ids",
        "affected_vehicle_ids",
    ),
    "rule_risk_v1": (
        "rule_id",
        "group_code",
        "hard_fail_count",
        "warning_count",
        "manual_review_count",
        "not_evaluated_count",
        "risk_states",
        "affected_cargo_ids",
        "affected_vehicle_ids",
    ),
    "operation_v1": (
        "step_no",
        "cargo_id",
        "vehicle_id",
        "load_seq",
        "unload_seq",
        "coordinate_x",
        "coordinate_y",
        "coordinate_z",
    ),
    "vehicle_selection_v1": (
        "evaluated_candidate_count",
        "selected_vehicle_ids",
        "selected_placed_count",
        "selected_unplaced_count",
        "selection_policy",
    ),
    "plan_completion_status_v2": (
        "plan_status",
        "executable",
        "placed_count",
        "unplaced_count",
        "vehicle_ids",
        "hard_fail_count",
        "warning_count",
        "manual_review_count",
        "not_evaluated_count",
    ),
    "cargo_status_active_plan_v2": ("cargo_id", "cargo_state"),
    "order_status_active_plan_v2": (
        "order_id",
        "order_cargo_ids",
        "order_placed_count",
        "order_unplaced_count",
        "order_complete",
    ),
    "vehicle_fact_v2": (
        "vehicle_id",
        "vehicle_type",
        "vehicle_placed_count",
        "vehicle_inner_length",
        "vehicle_inner_width",
        "vehicle_inner_height",
        "vehicle_max_weight",
    ),
    "unload_fact_v2": ("unload_key", "unload_cargo_ids", "unload_seq"),
}

TOOL_TEMPLATES = {
    "get_plan_overview": {"plan_completion_status_v2"},
    "get_cargo_fact": {"cargo_status_active_plan_v2"},
    "get_order_fact": {"order_status_active_plan_v2"},
    "get_vehicle_fact": {"vehicle_fact_v2"},
    "get_unload_fact": {"unload_fact_v2"},
    "get_candidate_comparison": {"vehicle_selection_v1"},
    "get_plan_summary": {
        "plan_summary_v1",
        "plan_result_explanation_v1",
        "utilization_boundary_v1",
    },
    "get_unplaced_list": {"unplaced_list_v1"},
    "get_cargo_status": {"cargo_status_v1", "cargo_location_v1", "cargo_placement_basis_v1"},
    "get_unplaced_reason": {"unplaced_reason_v1"},
    "get_plan_risks": {"plan_risk_v1", "rule_risk_v1"},
    "get_operation_guidance": {"operation_v1"},
    "get_vehicle_selection_evidence": {"vehicle_selection_v1"},
}

SENTENCE_TEMPLATE_FACT_ROLES = {
    "plan_current_status_v1": ("plan_status", "executable"),
    "plan_completion_counts_v1": ("placed_count", "unplaced_count", "vehicle_ids"),
    "plan_risk_counts_v1": (
        "hard_fail_count",
        "warning_count",
        "manual_review_count",
        "not_evaluated_count",
    ),
    "plan_execution_boundary_v1": ("plan_status", "executable"),
    "plan_utilization_record_v1": (
        "plan_status",
        "executable",
        "placed_count",
        "unplaced_count",
        "vehicle_ids",
        "volume_utilization",
        "weight_utilization",
        "hard_fail_count",
        "warning_count",
        "manual_review_count",
        "not_evaluated_count",
    ),
    "plan_result_explanation_record_v1": (
        "plan_status",
        "executable",
        "placed_count",
        "unplaced_count",
        "vehicle_ids",
        "volume_utilization",
        "weight_utilization",
        "hard_fail_count",
        "warning_count",
        "manual_review_count",
        "not_evaluated_count",
    ),
    "unplaced_list_record_v1": ("unplaced_count", "unplaced_cargo_reasons"),
    "unload_record_v1": ("unload_key", "unload_cargo_ids", "unload_seq"),
    "cargo_current_state_v1": ("cargo_id", "cargo_state"),
    "cargo_unplaced_reason_v1": ("cargo_id", "cargo_state", "primary_reason"),
    "cargo_current_plan_boundary_v1": ("cargo_id",),
    "cargo_location_record_v1": (
        "cargo_id",
        "vehicle_id",
        "coordinate_x",
        "coordinate_y",
        "coordinate_z",
    ),
    "cargo_placement_record_v1": (
        "cargo_id",
        "vehicle_id",
        "coordinate_x",
        "coordinate_y",
        "coordinate_z",
        "orientation",
        "load_seq",
        "unload_seq",
    ),
    "risk_summary_record_v1": (
        "hard_fail_count",
        "warning_count",
        "manual_review_count",
        "not_evaluated_count",
        "risk_states",
        "affected_cargo_ids",
        "affected_vehicle_ids",
    ),
    "operation_record_v1": (
        "step_no",
        "cargo_id",
        "vehicle_id",
        "load_seq",
        "unload_seq",
        "coordinate_x",
        "coordinate_y",
        "coordinate_z",
    ),
    "candidate_comparison_boundary_v1": (
        "evaluated_candidate_count",
        "selected_vehicle_ids",
        "selected_placed_count",
        "selected_unplaced_count",
        "selection_policy",
    ),
    "controlled_actions_v1": (),
}

INTENT_EXPRESSION_POLICY = {
    "plan_explanation": {
        "allowed": ("plan_result_explanation_record_v1",),
        "required": ("plan_result_explanation_record_v1",),
    },
    "active_plan_completion_status": {
        "allowed": (
            "plan_current_status_v1",
            "plan_completion_counts_v1",
            "plan_risk_counts_v1",
            "plan_execution_boundary_v1",
        ),
        "required": (
            "plan_current_status_v1",
            "plan_completion_counts_v1",
            "plan_risk_counts_v1",
            "plan_execution_boundary_v1",
        ),
    },
    "summary": {
        "allowed": (
            "plan_current_status_v1",
            "plan_completion_counts_v1",
            "plan_risk_counts_v1",
            "plan_execution_boundary_v1",
        ),
        "required": (
            "plan_current_status_v1",
            "plan_completion_counts_v1",
            "plan_execution_boundary_v1",
        ),
    },
    "utilization": {
        "allowed": ("plan_utilization_record_v1",),
        "required": ("plan_utilization_record_v1",),
    },
    "unplaced_list": {
        "allowed": ("unplaced_list_record_v1",),
        "required": ("unplaced_list_record_v1",),
    },
    "cargo_status_in_active_plan": {
        "allowed": (
            "cargo_current_state_v1",
            "cargo_unplaced_reason_v1",
            "cargo_current_plan_boundary_v1",
            "controlled_actions_v1",
        ),
        "required": ("cargo_current_state_v1", "cargo_current_plan_boundary_v1"),
    },
    "cargo_status": {
        "allowed": (
            "cargo_current_state_v1",
            "cargo_location_record_v1",
            "cargo_current_plan_boundary_v1",
        ),
        "required": ("cargo_current_state_v1",),
    },
    "placement_basis": {
        "allowed": ("cargo_placement_record_v1", "cargo_current_plan_boundary_v1"),
        "required": ("cargo_placement_record_v1", "cargo_current_plan_boundary_v1"),
    },
    "unplaced_reason": {
        "allowed": (
            "cargo_unplaced_reason_v1",
            "controlled_actions_v1",
            "cargo_current_plan_boundary_v1",
        ),
        "required": ("cargo_unplaced_reason_v1", "cargo_current_plan_boundary_v1"),
    },
    "risk": {
        "allowed": ("risk_summary_record_v1", "controlled_actions_v1"),
        "required": ("risk_summary_record_v1",),
    },
    "operation": {"allowed": ("operation_record_v1",), "required": ("operation_record_v1",)},
    "unload_overview": {"allowed": ("unload_record_v1",), "required": ("unload_record_v1",)},
    "vehicle_selection": {
        "allowed": ("candidate_comparison_boundary_v1",),
        "required": ("candidate_comparison_boundary_v1",),
    },
}

REASON_TEXT = {
    "vehicle_dimension_impossible": "现有车辆内尺寸无法容纳该货物",
    "vehicle_weight_limit": "货物重量超过现有车辆的额定载重",
    "vehicle_capacity_exhausted": "已评估车辆容量已耗尽",
    "regular_lane_pattern_search_not_proven": "当前时限内的安全方案尚未证明最优",
    "regular_lane_pattern_lane_length_shortfall": "安全层型所需总车道长度超过当前车队可用长度",
    "regular_lane_pattern_capacity_and_search_gap": "当前车队存在已证明的车道长度缺口，且限时搜索尚未证明最优",
    "no_vehicle_capacity": "没有记录到可用车辆容量",
    "floor_only_constraint": "必须落地的货物缺少可用底层空间",
    "protected_top_constraint": "禁压约束无法在当前方案中满足",
    "composite_support_missing": "复合支撑条件未满足",
    "ordering_fit_loss": "前序放置造成关键连续空间损失",
    "no_single_space_fit": "没有满足该货物尺寸的连续空间",
    "candidate_exhausted_collision": "所有已检查的位置均发生碰撞",
    "candidate_exhausted_support": "所有已检查的位置均未满足支撑要求",
    "hard_rule_recovery": "货物因最终安全检查未通过而被移出可执行位置",
    "geometry_validation_recovery": "货物因坐标几何校验失败被移出可执行方案",
    "input_validation_failed": "输入数据校验未通过",
    "cargo_trajectory_invalid": "货物轨迹不守恒",
    "planner_failure": "系统计算未生成可信结果",
    "unknown": "原因记录未标准化，需要人工复核",
}

ACTION_TEXT = {
    "ADD_SAME_VEHICLE": "增加同类可用车辆",
    "UPGRADE_VEHICLE": "换用额定载重更高的车辆",
    "ADD_LARGER_VEHICLE": "换用内尺寸更大的车辆",
    "SPLIT_BATCH": "拆分当前批次",
    "ADJUST_UNLOAD_BATCH": "调整卸货批次后重新规划",
    "CORRECT_CARGO_DATA": "修正输入数据后重新规划",
    "MANUAL_REVIEW": "转人工复核",
    "RETRY_PLANNER": "保留输入并重新运行系统计算",
}

SOURCE_TEXT = {
    "solver_trace": "系统记录的放置过程",
    "post_check": "最终规则后检",
    "capacity_precheck": "确定性容量预检",
    "rule_engine": "规则检查",
    "unknown": "来源未标注",
}

CONFIDENCE_TEXT = {
    "confirmed": "有直接记录",
    "derived": "由确定性检查推导",
    "unknown": "无法确认",
}

PLAN_STATUS_TEXT = {
    "complete_safe_plan": "完整安全方案",
    "partial_safe_plan": "部分安全方案",
    "no_safe_placement": "未形成安全放置方案",
    "input_repair_required": "需要修复输入",
    "planner_degraded": "计算结果需要复核",
    "system_failure": "系统故障",
}

RISK_STATUS_TEXT = {
    "fail": "必须处理",
    "warning": "建议检查",
    "manual_review": "需要现场人员确认",
    "not_evaluated": "系统尚未完成判断",
    "pass": "本次检查已通过",
    "not_applicable": "当前不适用",
}


def _rule_display_name(rule_id: Any) -> str:
    """Return the field-facing rule name without exposing a technical ID."""
    entry = RULE_CATALOG.get(str(rule_id), {})
    return str(entry.get("rule_name") or "未命名检查项")


_CODE_PATTERN = re.compile(r"^[A-Za-z0-9_]+$")
_GENERIC_ID_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])([A-Za-z][A-Za-z0-9_-]*\d[A-Za-z0-9_-]*)(?![A-Za-z0-9_-])"
)
_RULE_PATTERN = re.compile(r"(?<![A-Za-z0-9])R\d{3}(?![A-Za-z0-9])")
_STEP_PATTERN = re.compile(r"第\s*(\d+)\s*步")


class FrozenArguments(tuple):
    """Tuple-backed immutable arguments with read-only mapping conveniences."""

    def __new__(cls, values=()):
        items = values.items() if isinstance(values, Mapping) else values
        normalized = tuple(
            sorted(((str(key), value) for key, value in items), key=lambda item: item[0])
        )
        return super().__new__(cls, normalized)

    def __getitem__(self, key):
        if isinstance(key, str):
            for name, value in self:
                if name == key:
                    return value
            raise KeyError(key)
        return super().__getitem__(key)

    def get(self, key: str, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def items(self):
        return tuple(self)


class ExpressionPlanProvider(Protocol):
    def classify_question(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        """Select one allowlisted read-only intent, never facts or answer text."""

    def propose_expression_plan(
        self,
        payload: Mapping[str, Any],
        validation_error_codes: tuple[str, ...] = (),
    ) -> Mapping[str, Any]:
        """Return only template IDs and fact-role ordering, never business text."""


@dataclass(frozen=True)
class AnswerPlan:
    version: str
    intent: str
    tool_name: str | None
    tool_arguments: tuple[tuple[str, str | int], ...]
    template_id: str
    requested_fact_roles: tuple[str, ...]
    boundary_code: str | None
    needs_clarification: bool
    clarification_code: str | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "tool_arguments", FrozenArguments(self.tool_arguments))


@dataclass(frozen=True)
class FactBinding:
    fact_id: str
    role: str
    field_path: str
    value: Any
    unit: str | None = None
    provenance: str = "decision_package"


# Backwards-compatible name used by the existing v1 tests and helpers.
Fact = FactBinding


@dataclass(frozen=True)
class QueryFactCatalog:
    version: str
    trace_id: str
    decision_fingerprint: str
    fact_catalog_fingerprint: str
    facts: tuple[FactBinding, ...]

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "trace_id": self.trace_id,
            "decision_fingerprint": self.decision_fingerprint,
            "fact_catalog_fingerprint": self.fact_catalog_fingerprint,
            "facts": [
                {
                    "fact_id": fact.fact_id,
                    "role": fact.role,
                    "field_path": fact.field_path,
                    "value": _thaw_value(fact.value),
                    "unit": fact.unit,
                    "provenance": fact.provenance,
                }
                for fact in self.facts
            ],
        }


@dataclass(frozen=True)
class GroundedAnswerFacts:
    verdict_code: str
    manual_review_required: bool
    missing_fields: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    risk_codes: tuple[str, ...] = ()
    action_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ActivePlanContext:
    active_plan_id: str
    decision_fingerprint: str
    active_vehicle_id: str | None = None
    selected_cargo_ids: tuple[str, ...] = ()
    selected_order_ids: tuple[str, ...] = ()

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any] | None,
        package: Mapping[str, Any],
        fingerprint: str,
    ) -> "ActivePlanContext":
        value = value or {}
        selected_cargo = value.get("selected_cargo_ids") or ()
        selected_orders = value.get("selected_order_ids") or ()
        return cls(
            str(value.get("active_plan_id") or package.get("trace_id") or ""),
            str(value.get("decision_fingerprint") or fingerprint),
            str(value.get("active_vehicle_id")) if value.get("active_vehicle_id") else None,
            tuple(str(item) for item in selected_cargo if item),
            tuple(str(item) for item in selected_orders if item),
        )


@dataclass(frozen=True)
class SentencePlan:
    template_id: str
    fact_roles: tuple[str, ...]


@dataclass(frozen=True)
class ExpressionPlan:
    version: str
    sentence_plans: tuple[SentencePlan, ...]
    tone: str
    sentence_style: str


@dataclass(frozen=True)
class QueryEvidencePack:
    tool_name: str
    status: str
    facts: tuple[FactBinding, ...]
    boundary_code: str | None = None
    recovery_actions: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()

    def by_role(self) -> dict[str, FactBinding]:
        return {fact.role: fact for fact in self.facts}


@dataclass(frozen=True)
class ChatResponse:
    status: str
    answer: str
    source: str
    trace_id: str
    decision_fingerprint: str
    package_schema_version: str
    tool_name: str | None
    tool_arguments: tuple[tuple[str, str | int], ...]
    evidence_refs: tuple[str, ...]
    grounding_passed: bool
    boundary_code: str | None
    recovery_actions: tuple[str, ...]
    grounding_status: str = "local_only"
    provider_status: str = "not_requested"
    evidence_status: str = "grounded"
    provider_attempt_count: int = 0
    validation_checks: tuple[str, ...] = ()
    validation_error_codes: tuple[str, ...] = ()
    fact_catalog_fingerprint: str = ""
    evidence_items: tuple[FactBinding, ...] = ()
    fallback_reason: str | None = None
    verdict_code: str | None = None
    manual_review_required: bool = True
    response_kind: str = "business"

    def __post_init__(self) -> None:
        object.__setattr__(self, "tool_arguments", FrozenArguments(self.tool_arguments))

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "answer": self.answer,
            "source": self.source,
            "trace_id": self.trace_id,
            "decision_fingerprint": self.decision_fingerprint,
            "package_schema_version": self.package_schema_version,
            "tool_name": self.tool_name,
            "tool_arguments": dict(self.tool_arguments),
            "evidence_refs": list(self.evidence_refs),
            "grounding_passed": self.grounding_passed,
            "grounding": self.grounding_passed,
            "grounding_status": self.grounding_status,
            "provider_status": self.provider_status,
            "evidence_status": self.evidence_status,
            "provider_attempt_count": self.provider_attempt_count,
            "validation_checks": list(self.validation_checks),
            "validation_error_codes": list(self.validation_error_codes),
            "fact_catalog_fingerprint": self.fact_catalog_fingerprint,
            "evidence_items": [
                {
                    "fact_id": fact.fact_id,
                    "role": fact.role,
                    "field_path": fact.field_path,
                    "value": _thaw_value(fact.value),
                    "unit": fact.unit,
                    "provenance": fact.provenance,
                }
                for fact in self.evidence_items
            ],
            "fallback_reason": self.fallback_reason,
            "verdict_code": self.verdict_code,
            "manual_review_required": self.manual_review_required,
            "response_kind": self.response_kind,
            "boundary_code": self.boundary_code,
            "recovery_actions": list(self.recovery_actions),
        }


def compact_field_chat_text(text: object, max_sentences: int = 2) -> str:
    """Return complete leading sentences for a compact bubble without altering source text."""
    value = str(text or "").strip()
    if not value:
        return ""
    sentences = re.findall(r".*?[。！？](?:[”’」』])?|.+$", value)
    return "".join(sentences[: max(1, int(max_sentences))]).strip()


def build_field_chat_presentation(
    response: ChatResponse | Mapping[str, Any],
    audience: str,
) -> dict[str, object]:
    """Render-only field-chat sections; every visible claim stays tied to ChatResponse facts."""
    value = lambda name, default=None: (
        response.get(name, default)
        if isinstance(response, Mapping)
        else getattr(response, name, default)
    )
    field_address = "师傅，" if audience == "operation" else ""
    action_texts = tuple(
        ACTION_TEXT[code] for code in (value("recovery_actions", ()) or ()) if code in ACTION_TEXT
    )
    if value("status") == "answered" and value("response_kind", "business") == "assistant_info":
        return {
            "opening": f"{field_address}你问的是这个助手本身。",
            "verdict": "💬 助手说明",
            "reason": str(value("answer", "")),
            "actions": (),
            "confirmation": (),
            "boundary": "业务问题仍只依据当前方案回答；助手不能修改方案、坐标、规则或审核状态。",
        }
    if value("status") != "answered":
        return {
            "opening": f"{field_address}这件事我现在不能替你下结论。",
            "verdict": "⚪ 需要补充信息或人工复核",
            "reason": str(value("answer", "")),
            "actions": action_texts or ("请根据下方提示补充信息，或改用一个明确的快捷问题。",),
            "confirmation": (),
            "boundary": "当前问答没有形成新的业务结论，也不会修改方案、规则、坐标或审核状态。",
        }
    if value("verdict_code") == "PLAN_COMPLETE_EXECUTABLE" and not value(
        "manual_review_required", True
    ):
        return {
            "opening": f"{field_address}我先把结论说在前面。",
            "verdict": "🟢 可以按当前方案执行",
            "reason": str(value("answer", "")),
            "actions": action_texts
            or (
                "按正式装车步骤清单执行。",
                "装车前核对货物编号、车辆编号和现场实物是否与当前方案一致。",
            ),
            "confirmation": (),
            "boundary": "这回答的是当前方案记录，不构成发车批准；现场数据不一致时请暂停并复核。",
        }
    if value("verdict_code") == "PLAN_NOT_EVALUATED":
        return {
            "opening": f"{field_address}这件事系统还没有足够记录可以替你确认。",
            "verdict": "⚪ 系统尚未完成判断",
            "reason": str(value("answer", "")),
            "actions": action_texts or ("先补齐相关现场信息，再进行人工复核。",),
            "confirmation": ("不要把“尚未评估”理解成“没有风险”。",),
            "boundary": "当前方案没有形成该事项的有效判断，不能据此继续放行或改变装载。",
        }
    return {
        "opening": f"{field_address}先别急着往下做，我把需要注意的地方说清楚。",
        "verdict": "🟠 需要先核对再继续",
        "reason": str(value("answer", "")),
        "actions": action_texts or ("根据下方原因和证据链完成现场复核。",),
        "confirmation": ("现场货物、车辆、尺寸或状态与当前方案不一致时，请暂停执行并复核。",)
        if value("manual_review_required", True)
        else (),
        "boundary": "这回答只解释当前方案，不代替现场安全验收或发车批准。",
    }


def _fact(
    role: str,
    path: str,
    value: Any,
    unit: str | None = None,
    entity: str = "plan",
    provenance: str = "decision_package",
) -> FactBinding:
    safe_entity = re.sub(r"[^A-Za-z0-9_-]", "_", str(entity))
    return FactBinding(
        f"{entity.split(':')[0]}.{safe_entity}.{role}",
        role,
        path,
        _freeze_value(value),
        unit,
        provenance,
    )


def _freeze_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return tuple(
            (str(key), _freeze_value(item))
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        )
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(item) for item in value)
    if isinstance(value, set):
        return tuple(sorted((_freeze_value(item) for item in value), key=str))
    return value


def _thaw_value(value: Any) -> Any:
    if isinstance(value, tuple):
        if all(
            isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str)
            for item in value
        ):
            return {key: _thaw_value(item) for key, item in value}
        return [_thaw_value(item) for item in value]
    return value


def _catalog_fact(
    entity_type: str,
    entity_id: str,
    role: str,
    path: str,
    value: Any,
    unit: str | None = None,
) -> FactBinding:
    return _fact(role, path, value, unit, f"{entity_type}:{entity_id}")


def build_query_fact_catalog(package: dict) -> QueryFactCatalog:
    """Derive an immutable, fingerprinted query catalog without mutating the package."""
    if (
        not isinstance(package, dict)
        or package.get("contract_version") != SUPPORTED_PACKAGE_VERSION
    ):
        raise ValueError("unsupported_decision_package")
    before = decision_fingerprint(package)
    facts: list[FactBinding] = [
        _catalog_fact(
            "plan", "overview", "plan_status", "status", _safe_code(package.get("status"))
        ),
        _catalog_fact(
            "plan", "overview", "executable", "executable", bool(package.get("executable"))
        ),
        _catalog_fact(
            "plan",
            "overview",
            "placed_count",
            "result_df",
            len(_records(package.get("result_df"))),
            "件",
        ),
        _catalog_fact(
            "plan",
            "overview",
            "unplaced_count",
            "unplaced_df",
            len(_records(package.get("unplaced_df"))),
            "件",
        ),
    ]
    risk = package.get("risk_summary") if isinstance(package.get("risk_summary"), dict) else {}
    for role in ("hard_fail_count", "warning_count", "manual_review_count", "not_evaluated_count"):
        facts.append(
            _catalog_fact(
                "plan", "risk", role, f"risk_summary.{role}", int(risk.get(role, 0) or 0), "条"
            )
        )
    metrics = package.get("metrics") if isinstance(package.get("metrics"), dict) else {}
    for role in ("volume_utilization", "weight_utilization"):
        facts.append(
            _catalog_fact(
                "plan", "metrics", role, f"metrics.{role}", _percentage(metrics.get(role)), "%"
            )
        )
    for field_name, rows in (
        ("result_df", _records(package.get("result_df"))),
        ("unplaced_df", _records(package.get("unplaced_df"))),
    ):
        for index, row in enumerate(rows):
            cargo_id = str(row.get("cargo_id") or "")
            if not cargo_id:
                continue
            for key in (
                "vehicle_id",
                "x",
                "y",
                "z",
                "orientation",
                "dim_x",
                "dim_y",
                "dim_z",
                "load_seq",
                "unload_seq",
                "order_id",
                "destination",
                "primary_reason_code",
                "reason_source",
                "reason_confidence",
                "recommended_action_code",
            ):
                if key in row and row.get(key) is not None:
                    unit = "cm" if key in {"x", "y", "z", "dim_x", "dim_y", "dim_z"} else None
                    facts.append(
                        _catalog_fact(
                            "cargo",
                            cargo_id,
                            key,
                            f"{field_name}[{index}].{key}",
                            row.get(key),
                            unit,
                        )
                    )
            facts.append(
                _catalog_fact(
                    "cargo", cargo_id, "cargo_id", f"{field_name}[{index}].cargo_id", cargo_id
                )
            )
            facts.append(
                _catalog_fact(
                    "cargo",
                    cargo_id,
                    "cargo_state",
                    field_name,
                    "placed" if field_name == "result_df" else "unplaced",
                )
            )
    for index, row in enumerate(_records(_operational(package).get("operation_sequence"))):
        cargo_id = str(row.get("cargo_id") or "")
        if not cargo_id:
            continue
        for key in ("order_id", "destination", "unload_seq"):
            if key in row and row.get(key) is not None:
                facts.append(
                    _catalog_fact(
                        "cargo",
                        cargo_id,
                        key,
                        f"operational_decision.operation_sequence[{index}].{key}",
                        row.get(key),
                    )
                )
    for index, row in enumerate(_records(package.get("vehicle_plan"))):
        vehicle_id = str(row.get("vehicle_id") or "")
        if not vehicle_id:
            continue
        for key in (
            "vehicle_id",
            "vehicle_type",
            "inner_length_cm",
            "inner_width_cm",
            "inner_height_cm",
            "max_weight_kg",
            "placed_count",
        ):
            if key in row and row.get(key) is not None:
                unit = (
                    "cm" if key.startswith("inner_") else ("kg" if key == "max_weight_kg" else None)
                )
                facts.append(
                    _catalog_fact(
                        "vehicle",
                        vehicle_id,
                        key,
                        f"vehicle_plan[{index}].{key}",
                        row.get(key),
                        unit,
                    )
                )
    for index, row in enumerate(_records(package.get("rule_risk_report"))):
        rule_id = str(row.get("rule_id") or "")
        if not rule_id:
            continue
        for key in ("status", "severity", "cargo_ids", "vehicle_ids", "recommended_action_code"):
            if key in row:
                facts.append(
                    _catalog_fact(
                        "rule", rule_id, key, f"rule_risk_report[{index}].{key}", row.get(key)
                    )
                )
    facts = sorted(facts, key=lambda item: (item.fact_id, item.field_path, repr(item.value)))
    serialized = [
        {
            "fact_id": item.fact_id,
            "role": item.role,
            "field_path": item.field_path,
            "value": _thaw_value(item.value),
            "unit": item.unit,
            "provenance": item.provenance,
        }
        for item in facts
    ]
    catalog_fingerprint = hashlib.sha256(
        json.dumps(
            serialized, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    ).hexdigest()
    after = decision_fingerprint(package)
    if after != before:
        raise RuntimeError("decision_package_mutated")
    return QueryFactCatalog(
        FACT_CATALOG_VERSION,
        str(package.get("trace_id") or ""),
        before,
        catalog_fingerprint,
        tuple(facts),
    )


def _safe_code(value: Any, default: str = "unknown") -> str:
    text = str(value or "")
    return text if _CODE_PATTERN.fullmatch(text) else default


def _finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _percentage(value: Any) -> float | None:
    if not _finite(value):
        return None
    number = float(value)
    return number * 100 if abs(number) <= 1 else number


def _records(value: Any) -> list[dict]:
    return (
        [dict(item) for item in value]
        if isinstance(value, list) and all(isinstance(item, dict) for item in value)
        else []
    )


def _operational(package: dict) -> dict:
    value = package.get("operational_decision")
    return value if isinstance(value, dict) else {}


def _known_ids(package: dict) -> tuple[set[str], set[str]]:
    cargo_ids: set[str] = set()
    vehicle_ids: set[str] = set()
    for field in ("result_df", "unplaced_df"):
        for row in _records(package.get(field)):
            if row.get("cargo_id") is not None:
                cargo_ids.add(str(row["cargo_id"]))
            if row.get("vehicle_id") is not None:
                vehicle_ids.add(str(row["vehicle_id"]))
    operational = _operational(package)
    for field in ("operation_sequence", "unplaced", "diagnoses"):
        for row in _records(operational.get(field)):
            if row.get("cargo_id") is not None:
                cargo_ids.add(str(row["cargo_id"]))
            if row.get("vehicle_id") is not None:
                vehicle_ids.add(str(row["vehicle_id"]))
    vehicle_ids.update(str(value) for value in operational.get("selected_vehicle_ids") or [])
    for row in _records(package.get("vehicle_plan")):
        if row.get("vehicle_id") is not None:
            vehicle_ids.add(str(row["vehicle_id"]))
    return cargo_ids, vehicle_ids


def _known_order_ids(package: dict) -> set[str]:
    values: set[str] = set()
    for field in ("result_df", "unplaced_df"):
        for row in _records(package.get(field)):
            if row.get("order_id") not in {None, ""}:
                values.add(str(row["order_id"]))
    for row in _records(_operational(package).get("operation_sequence")):
        if row.get("order_id") not in {None, ""}:
            values.add(str(row["order_id"]))
    return values


def _known_destinations(package: dict) -> set[str]:
    values: set[str] = set()
    for row in _records(_operational(package).get("operation_sequence")):
        if row.get("destination") not in {None, ""}:
            values.add(str(row["destination"]))
    return values


def _candidate_rows(package: dict) -> list[dict]:
    audit = (
        package.get("candidate_audit") if isinstance(package.get("candidate_audit"), dict) else {}
    )
    raw = audit.get("raw")
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        for key in ("vehicle_combination_audit", "candidates"):
            rows = raw.get(key)
            if isinstance(rows, list):
                return [dict(item) for item in rows if isinstance(item, dict)]
    return []


class DecisionFactService:
    """Read-only, code-and-number-only projection over one Decision Package."""

    def __init__(self, package: dict):
        if (
            not isinstance(package, dict)
            or package.get("contract_version") != SUPPORTED_PACKAGE_VERSION
        ):
            raise ValueError("unsupported_decision_package")
        self.package = package

    def call(self, tool_name: str, arguments: Mapping[str, str | int]) -> QueryEvidencePack:
        if tool_name not in TOOL_NAMES:
            return QueryEvidencePack(tool_name, "unsupported", (), "UNKNOWN_TOOL")
        method = getattr(self, tool_name)
        return method(**dict(arguments))

    def get_plan_overview(self) -> QueryEvidencePack:
        base = self.get_plan_summary()
        return QueryEvidencePack(
            "get_plan_overview",
            base.status,
            base.facts,
            base.boundary_code,
            base.recovery_actions,
            base.missing_fields,
        )

    def get_cargo_fact(self, cargo_id: str) -> QueryEvidencePack:
        """Return current-plan cargo state without treating missing coordinates as missing status."""
        cargo_id = str(cargo_id)
        placed = [
            row
            for row in _records(self.package.get("result_df"))
            if str(row.get("cargo_id")) == cargo_id
        ]
        unplaced = [
            row
            for row in _records(self.package.get("unplaced_df"))
            if str(row.get("cargo_id")) == cargo_id
        ]
        if len(placed) > 1 or len(unplaced) > 1 or (placed and unplaced):
            facts = (
                _fact("cargo_id", "cargo_id", cargo_id, entity=f"cargo:{cargo_id}"),
                _fact("cargo_state", "cargo_state", "duplicate_id", entity=f"cargo:{cargo_id}"),
            )
            return QueryEvidencePack("get_cargo_fact", "not_evaluated", facts, "DUPLICATE_ID")
        if self.package.get("status") in {"input_repair_required", "system_failure"}:
            if not placed and not unplaced:
                return QueryEvidencePack(
                    "get_cargo_fact",
                    "not_evaluated",
                    (),
                    "PLAN_NOT_EVALUATED",
                    missing_fields=("cargo_evaluation",),
                )
            facts = (
                _fact("cargo_id", "cargo_id", cargo_id, entity=f"cargo:{cargo_id}"),
                _fact("cargo_state", "cargo_state", "not_evaluated", entity=f"cargo:{cargo_id}"),
            )
            return QueryEvidencePack(
                "get_cargo_fact",
                "not_evaluated",
                facts,
                "PLAN_NOT_EVALUATED",
                missing_fields=("cargo_evaluation",),
            )
        if placed:
            row = placed[0]
            operation = next(
                (
                    item
                    for item in _records(_operational(self.package).get("operation_sequence"))
                    if str(item.get("cargo_id")) == cargo_id
                ),
                {},
            )
            facts = [
                _fact("cargo_id", "result_df[].cargo_id", cargo_id, entity=f"cargo:{cargo_id}"),
                _fact("cargo_state", "result_df", "placed", entity=f"cargo:{cargo_id}"),
                _fact(
                    "plan_executable",
                    "executable",
                    bool(self.package.get("executable")),
                    entity=f"cargo:{cargo_id}",
                ),
            ]
            for role, path, value, unit in (
                ("vehicle_id", "result_df[].vehicle_id", row.get("vehicle_id"), None),
                ("coordinate_x", "result_df[].x", row.get("x"), "cm"),
                ("coordinate_y", "result_df[].y", row.get("y"), "cm"),
                ("coordinate_z", "result_df[].z", row.get("z"), "cm"),
                ("orientation", "result_df[].orientation", row.get("orientation"), None),
                ("load_seq", "result_df[].load_seq", row.get("load_seq"), None),
                (
                    "unload_seq",
                    "operational_decision.operation_sequence[].unload_seq",
                    operation.get("unload_seq"),
                    None,
                ),
            ):
                if value is not None and (
                    role not in {"coordinate_x", "coordinate_y", "coordinate_z"} or _finite(value)
                ):
                    facts.append(_fact(role, path, value, unit, f"cargo:{cargo_id}"))
            missing = tuple(
                role
                for role in (
                    "vehicle_id",
                    "coordinate_x",
                    "coordinate_y",
                    "coordinate_z",
                    "load_seq",
                    "unload_seq",
                )
                if role not in {fact.role for fact in facts}
            )
            return QueryEvidencePack("get_cargo_fact", "ok", tuple(facts), missing_fields=missing)
        if unplaced:
            row = unplaced[0]
            reason_pack = self.get_unplaced_reason(cargo_id)
            reason = _safe_code(row.get("primary_reason_code") or row.get("reason_code"))
            state = (
                "removed_by_post_check"
                if reason in {"hard_rule_recovery", "geometry_validation_recovery"}
                else "unplaced"
            )
            facts = [
                _fact("cargo_id", "unplaced_df[].cargo_id", cargo_id, entity=f"cargo:{cargo_id}"),
                _fact("cargo_state", "unplaced_df", state, entity=f"cargo:{cargo_id}"),
            ]
            facts.extend(fact for fact in reason_pack.facts if fact.role not in {"cargo_id"})
            return QueryEvidencePack(
                "get_cargo_fact",
                "ok",
                tuple(facts),
                recovery_actions=reason_pack.recovery_actions,
                missing_fields=reason_pack.missing_fields,
            )
        return QueryEvidencePack(
            "get_cargo_fact", "not_found", (), "CARGO_NOT_FOUND", missing_fields=("cargo_record",)
        )

    def get_order_fact(self, order_id: str) -> QueryEvidencePack:
        order_id = str(order_id)
        sources = (
            _records(self.package.get("result_df"))
            + _records(self.package.get("unplaced_df"))
            + _records(_operational(self.package).get("operation_sequence"))
        )
        if not any("order_id" in row and row.get("order_id") not in {None, ""} for row in sources):
            return QueryEvidencePack(
                "get_order_fact",
                "not_evaluated",
                (),
                "ORDER_DATA_NOT_AVAILABLE",
                missing_fields=("order_id",),
            )
        cargo_ids = sorted(
            {
                str(row.get("cargo_id"))
                for row in sources
                if str(row.get("order_id")) == order_id and row.get("cargo_id")
            }
        )
        if not cargo_ids:
            return QueryEvidencePack("get_order_fact", "not_found", (), "ORDER_NOT_FOUND")
        placed_ids = {str(row.get("cargo_id")) for row in _records(self.package.get("result_df"))}
        unplaced_ids = {
            str(row.get("cargo_id")) for row in _records(self.package.get("unplaced_df"))
        }
        placed_count = sum(cargo_id in placed_ids for cargo_id in cargo_ids)
        unplaced_count = sum(cargo_id in unplaced_ids for cargo_id in cargo_ids)
        facts = (
            _fact("order_id", "order_id", order_id, entity=f"order:{order_id}"),
            _fact("order_cargo_ids", "cargo_id", tuple(cargo_ids), entity=f"order:{order_id}"),
            _fact("order_placed_count", "result_df", placed_count, "件", f"order:{order_id}"),
            _fact("order_unplaced_count", "unplaced_df", unplaced_count, "件", f"order:{order_id}"),
            _fact(
                "order_complete",
                "derived.order_complete",
                unplaced_count == 0 and placed_count == len(cargo_ids),
                entity=f"order:{order_id}",
                provenance="deterministic_derivation",
            ),
        )
        return QueryEvidencePack("get_order_fact", "ok", facts)

    def get_vehicle_fact(self, vehicle_id: str) -> QueryEvidencePack:
        vehicle_id = str(vehicle_id)
        rows = [
            row
            for row in _records(self.package.get("vehicle_plan"))
            if str(row.get("vehicle_id")) == vehicle_id
        ]
        if not rows:
            return QueryEvidencePack("get_vehicle_fact", "not_found", (), "VEHICLE_NOT_FOUND")
        if len(rows) > 1:
            return QueryEvidencePack("get_vehicle_fact", "not_evaluated", (), "DUPLICATE_ID")
        row = rows[0]
        values = {
            "vehicle_id": ("vehicle_plan[].vehicle_id", vehicle_id, None),
            "vehicle_type": ("vehicle_plan[].vehicle_type", row.get("vehicle_type"), None),
            "vehicle_placed_count": (
                "vehicle_plan[].placed_count",
                int(row.get("placed_count", 0) or 0),
                "件",
            ),
            "vehicle_inner_length": (
                "vehicle_plan[].inner_length_cm",
                row.get("inner_length_cm"),
                "cm",
            ),
            "vehicle_inner_width": (
                "vehicle_plan[].inner_width_cm",
                row.get("inner_width_cm"),
                "cm",
            ),
            "vehicle_inner_height": (
                "vehicle_plan[].inner_height_cm",
                row.get("inner_height_cm"),
                "cm",
            ),
            "vehicle_max_weight": ("vehicle_plan[].max_weight_kg", row.get("max_weight_kg"), "kg"),
        }
        missing = tuple(role for role, (_, value, _) in values.items() if value is None)
        facts = tuple(
            _fact(role, path, value, unit, f"vehicle:{vehicle_id}")
            for role, (path, value, unit) in values.items()
            if value is not None
        )
        return QueryEvidencePack("get_vehicle_fact", "ok", facts, missing_fields=missing)

    def get_unload_fact(
        self, destination: str | None = None, unload_seq: int | None = None
    ) -> QueryEvidencePack:
        rows = _records(_operational(self.package).get("operation_sequence"))
        has_destination = any(row.get("destination") not in {None, ""} for row in rows)
        if destination is not None and not has_destination:
            return QueryEvidencePack(
                "get_unload_fact",
                "not_evaluated",
                (),
                "UNLOAD_DATA_NOT_AVAILABLE",
                missing_fields=("destination",),
            )
        if destination is not None:
            rows = [row for row in rows if str(row.get("destination")) == str(destination)]
        if unload_seq is not None:
            rows = [row for row in rows if row.get("unload_seq") == int(unload_seq)]
        if not rows:
            return QueryEvidencePack("get_unload_fact", "not_found", (), "UNLOAD_GROUP_NOT_FOUND")
        sequences = sorted(
            {
                int(row.get("unload_seq"))
                for row in rows
                if isinstance(row.get("unload_seq"), (int, float))
            }
        )
        cargo_ids = tuple(sorted({str(row.get("cargo_id")) for row in rows if row.get("cargo_id")}))
        key = (
            str(destination)
            if destination is not None
            else (str(unload_seq) if unload_seq is not None else "active")
        )
        facts = (
            _fact("unload_key", "destination|unload_seq", key, entity=f"unload:{key}"),
            _fact(
                "unload_cargo_ids",
                "operation_sequence[].cargo_id",
                cargo_ids,
                entity=f"unload:{key}",
            ),
            _fact(
                "unload_seq",
                "operation_sequence[].unload_seq",
                sequences[0] if len(sequences) == 1 else tuple(sequences),
                entity=f"unload:{key}",
            ),
        )
        return QueryEvidencePack("get_unload_fact", "ok", facts)

    def get_candidate_comparison(self, vehicle_id: str | None = None) -> QueryEvidencePack:
        base = self.get_vehicle_selection_evidence(vehicle_id=vehicle_id)
        return QueryEvidencePack(
            "get_candidate_comparison",
            base.status,
            base.facts,
            base.boundary_code,
            base.recovery_actions,
            base.missing_fields,
        )

    def get_plan_summary(self) -> QueryEvidencePack:
        operational = _operational(self.package)
        metrics = (
            self.package.get("metrics") if isinstance(self.package.get("metrics"), dict) else {}
        )
        risk = (
            self.package.get("risk_summary")
            if isinstance(self.package.get("risk_summary"), dict)
            else {}
        )
        vehicle_ids = tuple(
            str(row.get("vehicle_id"))
            for row in _records(self.package.get("vehicle_plan"))
            if row.get("vehicle_id")
        )
        facts = (
            _fact(
                "plan_status",
                "status",
                _safe_code(self.package.get("status")),
                entity="plan:summary",
            ),
            _fact(
                "executable",
                "executable",
                bool(self.package.get("executable")),
                entity="plan:summary",
            ),
            _fact(
                "placed_count",
                "result_df",
                len(_records(self.package.get("result_df"))),
                "件",
                "plan:summary",
            ),
            _fact(
                "unplaced_count",
                "unplaced_df",
                len(_records(self.package.get("unplaced_df"))),
                "件",
                "plan:summary",
            ),
            _fact("vehicle_ids", "vehicle_plan[].vehicle_id", vehicle_ids, entity="plan:summary"),
            _fact(
                "volume_utilization",
                "derived.metrics.volume_utilization_percent",
                _percentage(metrics.get("volume_utilization")),
                "%",
                "plan:summary",
            ),
            _fact(
                "weight_utilization",
                "derived.metrics.weight_utilization_percent",
                _percentage(metrics.get("weight_utilization")),
                "%",
                "plan:summary",
            ),
            _fact(
                "hard_fail_count",
                "risk_summary.hard_fail_count",
                int(risk.get("hard_fail_count", 0) or 0),
                "条",
                "plan:summary",
            ),
            _fact(
                "warning_count",
                "risk_summary.warning_count",
                int(risk.get("warning_count", 0) or 0),
                "条",
                "plan:summary",
            ),
            _fact(
                "manual_review_count",
                "risk_summary.manual_review_count",
                int(risk.get("manual_review_count", 0) or 0),
                "条",
                "plan:summary",
            ),
            _fact(
                "not_evaluated_count",
                "risk_summary.not_evaluated_count",
                int(risk.get("not_evaluated_count", 0) or 0),
                "条",
                "plan:summary",
            ),
        )
        return QueryEvidencePack("get_plan_summary", "ok", facts)

    def get_unplaced_list(self) -> QueryEvidencePack:
        if self.package.get("status") in {"input_repair_required", "system_failure"}:
            return QueryEvidencePack("get_unplaced_list", "not_evaluated", (), "PLAN_NOT_EVALUATED")
        rows = _records(self.package.get("unplaced_df"))
        records = tuple(
            (
                str(row.get("cargo_id")),
                _safe_code(row.get("primary_reason_code") or row.get("reason_code")),
            )
            for row in rows
            if row.get("cargo_id") is not None
        )
        cargo_ids = [cargo_id for cargo_id, _ in records]
        if len(cargo_ids) != len(set(cargo_ids)):
            return QueryEvidencePack("get_unplaced_list", "not_evaluated", (), "DUPLICATE_ID")
        facts = (
            _fact("unplaced_count", "unplaced_df", len(records), "件", "plan:unplaced"),
            _fact(
                "unplaced_cargo_reasons",
                "unplaced_df[].primary_reason_code",
                records,
                entity="plan:unplaced",
            ),
        )
        return QueryEvidencePack("get_unplaced_list", "ok", facts)

    def get_cargo_status(self, cargo_id: str) -> QueryEvidencePack:
        cargo_id = str(cargo_id)
        placed = [
            row
            for row in _records(self.package.get("result_df"))
            if str(row.get("cargo_id")) == cargo_id
        ]
        unplaced = [
            row
            for row in _records(self.package.get("unplaced_df"))
            if str(row.get("cargo_id")) == cargo_id
        ]
        if len(placed) > 1 or len(unplaced) > 1 or (placed and unplaced):
            facts = (
                _fact("cargo_id", "cargo_id", cargo_id, entity=f"cargo:{cargo_id}"),
                _fact("cargo_state", "cargo_state", "duplicate_id", entity=f"cargo:{cargo_id}"),
            )
            return QueryEvidencePack("get_cargo_status", "not_evaluated", facts, "DUPLICATE_ID")
        if self.package.get("status") in {"input_repair_required", "system_failure"}:
            known = bool(placed or unplaced)
            if not known:
                return QueryEvidencePack("get_cargo_status", "not_found", (), "CARGO_NOT_FOUND")
            facts = (
                _fact("cargo_id", "cargo_id", cargo_id, entity=f"cargo:{cargo_id}"),
                _fact("cargo_state", "cargo_state", "not_evaluated", entity=f"cargo:{cargo_id}"),
            )
            return QueryEvidencePack(
                "get_cargo_status", "not_evaluated", facts, "PLAN_NOT_EVALUATED"
            )
        if placed:
            row = placed[0]
            conservation = (
                (self.package.get("audit") or {}).get("cargo_conservation")
                if isinstance(self.package.get("audit"), dict)
                else {}
            )
            coordinates_validated = bool(
                isinstance(self.package.get("visualization"), dict)
                and self.package["visualization"].get("valid")
                and isinstance(conservation, dict)
                and conservation.get("valid")
                and all(_finite(row.get(key)) for key in ("x", "y", "z"))
            )
            operation = next(
                (
                    item
                    for item in _records(_operational(self.package).get("operation_sequence"))
                    if str(item.get("cargo_id")) == cargo_id
                ),
                {},
            )
            facts = [
                _fact("cargo_id", "result_df[].cargo_id", cargo_id, entity=f"cargo:{cargo_id}"),
                _fact("cargo_state", "result_df", "placed", entity=f"cargo:{cargo_id}"),
                _fact(
                    "vehicle_id",
                    "result_df[].vehicle_id",
                    str(row.get("vehicle_id") or ""),
                    entity=f"cargo:{cargo_id}",
                ),
                _fact(
                    "coordinates_validated",
                    "visualization.valid",
                    coordinates_validated,
                    entity=f"cargo:{cargo_id}",
                ),
                _fact(
                    "plan_executable",
                    "executable",
                    bool(self.package.get("executable")),
                    entity=f"cargo:{cargo_id}",
                ),
                _fact(
                    "orientation",
                    "result_df[].orientation",
                    row.get("orientation"),
                    entity=f"cargo:{cargo_id}",
                ),
                _fact(
                    "load_seq",
                    "result_df[].load_seq",
                    row.get("load_seq"),
                    entity=f"cargo:{cargo_id}",
                ),
                _fact(
                    "unload_seq",
                    "operational_decision.operation_sequence[].unload_seq",
                    operation.get("unload_seq"),
                    entity=f"cargo:{cargo_id}",
                ),
            ]
            if coordinates_validated:
                facts.extend(
                    [
                        _fact("coordinate_x", "result_df[].x", row["x"], "cm", f"cargo:{cargo_id}"),
                        _fact("coordinate_y", "result_df[].y", row["y"], "cm", f"cargo:{cargo_id}"),
                        _fact("coordinate_z", "result_df[].z", row["z"], "cm", f"cargo:{cargo_id}"),
                    ]
                )
                return QueryEvidencePack("get_cargo_status", "ok", tuple(facts))
            return QueryEvidencePack(
                "get_cargo_status", "not_evaluated", tuple(facts), "COORDINATES_NOT_VALIDATED"
            )
        if unplaced:
            row = unplaced[0]
            reason = _safe_code(row.get("primary_reason_code") or row.get("reason_code"))
            state = (
                "removed_by_post_check"
                if reason in {"hard_rule_recovery", "geometry_validation_recovery"}
                else "unplaced"
            )
            facts = (
                _fact("cargo_id", "unplaced_df[].cargo_id", cargo_id, entity=f"cargo:{cargo_id}"),
                _fact("cargo_state", "unplaced_df", state, entity=f"cargo:{cargo_id}"),
            )
            return QueryEvidencePack("get_cargo_status", "ok", facts)
        return QueryEvidencePack("get_cargo_status", "not_found", (), "CARGO_NOT_FOUND")

    def get_unplaced_reason(self, cargo_id: str) -> QueryEvidencePack:
        cargo_id = str(cargo_id)
        unplaced = [
            row
            for row in _records(self.package.get("unplaced_df"))
            if str(row.get("cargo_id")) == cargo_id
        ]
        if len(unplaced) > 1:
            return QueryEvidencePack("get_unplaced_reason", "not_evaluated", (), "DUPLICATE_ID")
        if not unplaced:
            placed = any(
                str(row.get("cargo_id")) == cargo_id
                for row in _records(self.package.get("result_df"))
            )
            return QueryEvidencePack(
                "get_unplaced_reason",
                "not_evaluated" if placed else "not_found",
                (),
                "CARGO_IS_PLACED" if placed else "CARGO_NOT_FOUND",
            )
        row = unplaced[0]
        diagnosis = next(
            (
                item
                for item in _records(_operational(self.package).get("diagnoses"))
                if str(item.get("cargo_id")) == cargo_id
            ),
            {},
        )
        primary = _safe_code(diagnosis.get("primary_reason") or row.get("primary_reason_code"))
        secondary_raw = (
            diagnosis.get("secondary_reasons") or row.get("secondary_reason_codes") or []
        )
        secondary = tuple(
            _safe_code(value) for value in secondary_raw if _safe_code(value) != "unknown"
        )
        source = _safe_code(diagnosis.get("reason_source") or row.get("reason_source"))
        if source not in SOURCE_TEXT:
            source = "unknown"
        confidence = _safe_code(diagnosis.get("reason_confidence") or row.get("reason_confidence"))
        if confidence not in CONFIDENCE_TEXT:
            confidence = "unknown"
        actions = []
        direct_action = _safe_code(row.get("recommended_action_code"), "")
        if direct_action in ACTION_TEXT:
            actions.append(direct_action)
        for item in _records(self.package.get("recovery_actions")):
            affected = [str(value) for value in item.get("affected_cargo_ids") or []]
            code = _safe_code(item.get("action_code"), "")
            if cargo_id in affected and code in ACTION_TEXT:
                actions.append(code)
        facts = (
            _fact("cargo_id", "unplaced_df[].cargo_id", cargo_id, entity=f"cargo:{cargo_id}"),
            _fact(
                "primary_reason",
                "operational_decision.diagnoses[].primary_reason",
                primary,
                entity=f"cargo:{cargo_id}",
            ),
            _fact(
                "secondary_reasons",
                "operational_decision.diagnoses[].secondary_reasons",
                secondary,
                entity=f"cargo:{cargo_id}",
            ),
            _fact(
                "reason_source",
                "operational_decision.diagnoses[].reason_source",
                source,
                entity=f"cargo:{cargo_id}",
            ),
            _fact(
                "reason_confidence",
                "operational_decision.diagnoses[].reason_confidence",
                confidence,
                entity=f"cargo:{cargo_id}",
            ),
        )
        return QueryEvidencePack(
            "get_unplaced_reason", "ok", facts, recovery_actions=tuple(sorted(set(actions)))
        )

    def get_plan_risks(
        self, cargo_id: str | None = None, rule_id: str | None = None
    ) -> QueryEvidencePack:
        rows = _records(self.package.get("rule_risk_report"))
        if not rows:
            return QueryEvidencePack("get_plan_risks", "not_evaluated", (), "RISKS_NOT_EVALUATED")
        if rule_id:
            rule_id = str(rule_id)
            rows = [row for row in rows if str(row.get("rule_id")) == rule_id]
            if not rows:
                return QueryEvidencePack("get_plan_risks", "not_found", (), "RULE_NOT_FOUND")
        if cargo_id:
            cargo_id = str(cargo_id)
            scoped = [
                row
                for row in rows
                if cargo_id in {str(value) for value in row.get("cargo_ids") or []}
            ]
            if not scoped:
                return QueryEvidencePack(
                    "get_plan_risks", "not_evaluated", (), "NO_CARGO_SCOPED_RISK_EVIDENCE"
                )
            rows = scoped
        states = tuple(
            (_safe_code(row.get("rule_id")), _safe_code(row.get("status"), "not_evaluated"))
            for row in rows
        )
        affected_cargo = tuple(
            sorted({str(value) for row in rows for value in row.get("cargo_ids") or []})
        )
        affected_vehicles = tuple(
            sorted({str(value) for row in rows for value in row.get("vehicle_ids") or []})
        )
        manual_review_count = sum(status == "manual_review" for _, status in states)
        not_evaluated_count = sum(status == "not_evaluated" for _, status in states)
        hard_fail_count = sum(rule in HARD_RULE_IDS and status == "fail" for rule, status in states)
        warning_count = sum(status == "warning" for _, status in states)
        facts = [
            _fact(
                "hard_fail_count",
                "rule_risk_report[].status",
                hard_fail_count,
                "条",
                "risk:summary",
            ),
            _fact(
                "warning_count", "rule_risk_report[].status", warning_count, "条", "risk:summary"
            ),
            _fact(
                "manual_review_count",
                "rule_risk_report[].status",
                manual_review_count,
                "条",
                "risk:summary",
            ),
            _fact(
                "not_evaluated_count",
                "rule_risk_report[].status",
                not_evaluated_count,
                "条",
                "risk:summary",
            ),
            _fact("risk_states", "rule_risk_report[].status", states, entity="risk:summary"),
            _fact(
                "affected_cargo_ids",
                "rule_risk_report[].cargo_ids",
                affected_cargo,
                entity="risk:summary",
            ),
            _fact(
                "affected_vehicle_ids",
                "rule_risk_report[].vehicle_ids",
                affected_vehicles,
                entity="risk:summary",
            ),
        ]
        if rule_id:
            facts.append(
                _fact("rule_id", "rule_risk_report[].rule_id", rule_id, entity=f"rule:{rule_id}")
            )
            facts.append(
                _fact(
                    "group_code",
                    "local.rule_group",
                    RULE_GROUPS.get(rule_id, "unknown"),
                    entity=f"rule:{rule_id}",
                )
            )
        actions = tuple(
            sorted(
                {
                    str(row.get("recommended_action_code"))
                    for row in rows
                    if str(row.get("recommended_action_code")) in ACTION_TEXT
                    and str(row.get("status")) in {"fail", "warning", "manual_review"}
                }
            )
        )
        return QueryEvidencePack("get_plan_risks", "ok", tuple(facts), recovery_actions=actions)

    def get_operation_guidance(
        self, cargo_id: str | None = None, step_no: int | None = None
    ) -> QueryEvidencePack:
        if not self.package.get("executable") or not (self.package.get("visualization") or {}).get(
            "valid"
        ):
            return QueryEvidencePack(
                "get_operation_guidance", "not_evaluated", (), "OPERATION_NOT_EVALUATED"
            )
        rows = _records(_operational(self.package).get("operation_sequence"))
        if not rows:
            return QueryEvidencePack(
                "get_operation_guidance", "not_evaluated", (), "OPERATION_NOT_EVALUATED"
            )
        if cargo_id:
            cargo_id = str(cargo_id)
            rows = [row for row in rows if str(row.get("cargo_id")) == cargo_id]
        if step_no is not None:
            rows = [row for row in rows if row.get("step_no") == int(step_no)]
        if not rows:
            return QueryEvidencePack(
                "get_operation_guidance", "not_found", (), "OPERATION_STEP_NOT_FOUND"
            )
        if len(rows) > 1:
            return QueryEvidencePack(
                "get_operation_guidance", "not_evaluated", (), "AMBIGUOUS_OPERATION_STEP"
            )
        row = rows[0]
        if not all(_finite(row.get(key)) for key in ("x", "y", "z")):
            return QueryEvidencePack(
                "get_operation_guidance", "not_evaluated", (), "COORDINATES_NOT_VALIDATED"
            )
        entity = f"step:{row.get('step_no')}"
        facts = (
            _fact("step_no", "operation_sequence[].step_no", row.get("step_no"), "步", entity),
            _fact(
                "cargo_id",
                "operation_sequence[].cargo_id",
                str(row.get("cargo_id") or ""),
                entity=entity,
            ),
            _fact(
                "vehicle_id",
                "operation_sequence[].vehicle_id",
                str(row.get("vehicle_id") or ""),
                entity=entity,
            ),
            _fact("load_seq", "operation_sequence[].load_seq", row.get("load_seq"), entity=entity),
            _fact(
                "unload_seq",
                "operation_sequence[].unload_seq",
                row.get("unload_seq"),
                entity=entity,
            ),
            _fact("coordinate_x", "operation_sequence[].x", row.get("x"), "cm", entity),
            _fact("coordinate_y", "operation_sequence[].y", row.get("y"), "cm", entity),
            _fact("coordinate_z", "operation_sequence[].z", row.get("z"), "cm", entity),
        )
        return QueryEvidencePack("get_operation_guidance", "ok", facts)

    def get_vehicle_selection_evidence(self, vehicle_id: str | None = None) -> QueryEvidencePack:
        rows = _candidate_rows(self.package)
        if not rows:
            return QueryEvidencePack(
                "get_vehicle_selection_evidence", "not_evaluated", (), "CANDIDATES_NOT_EVALUATED"
            )
        if vehicle_id:
            vehicle_id = str(vehicle_id)
            evaluated = [
                row
                for row in rows
                if vehicle_id
                in {
                    str(value)
                    for value in (row.get("evaluated_vehicle_ids") or row.get("vehicle_ids") or [])
                }
            ]
            if not evaluated:
                return QueryEvidencePack(
                    "get_vehicle_selection_evidence", "not_found", (), "VEHICLE_NOT_EVALUATED"
                )
        selected = [row for row in rows if row.get("selected")]
        if len(selected) != 1:
            return QueryEvidencePack(
                "get_vehicle_selection_evidence",
                "not_evaluated",
                (),
                "SELECTED_CANDIDATE_NOT_RECORDED",
            )
        row = selected[0]
        selected_ids = tuple(
            str(value) for value in (row.get("actual_vehicle_ids") or row.get("vehicle_ids") or [])
        )
        facts = (
            _fact(
                "evaluated_candidate_count",
                "candidate_audit.raw.vehicle_combination_audit",
                len(rows),
                "个",
                "candidate:summary",
            ),
            _fact(
                "selected_vehicle_ids",
                "candidate_audit.selected.vehicle_ids",
                selected_ids,
                entity="candidate:selected",
            ),
            _fact(
                "selected_placed_count",
                "candidate_audit.selected.placed",
                int(row.get("placed", 0) or 0),
                "件",
                "candidate:selected",
            ),
            _fact(
                "selected_unplaced_count",
                "candidate_audit.selected.unplaced",
                int(row.get("unplaced", 0) or 0),
                "件",
                "candidate:selected",
            ),
            _fact(
                "selection_policy",
                "candidate_audit.selection_reason",
                "existing_commercial_score_then_final_safety_gate",
                entity="candidate:selected",
            ),
        )
        return QueryEvidencePack("get_vehicle_selection_evidence", "ok", facts)


def normalize_question(question: str) -> str:
    text = unicodedata.normalize("NFKC", str(question or ""))
    text = "".join(char for char in text if char in "\n\t" or unicodedata.category(char)[0] != "C")
    return re.sub(r"\s+", " ", text).strip()[:500]


def redact_question_entities(
    package: Mapping[str, Any], question: str
) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Replace exact current-package entities with session-local placeholders."""
    text = normalize_question(question)
    cargo_ids, vehicle_ids = _known_ids(dict(package))
    rule_ids = {
        str(row.get("rule_id"))
        for row in _records(package.get("rule_risk_report"))
        if re.fullmatch(r"R\d{3}", str(row.get("rule_id") or ""))
    }
    mapping: list[tuple[str, str]] = []
    business_values: dict[str, set[str]] = {"ORDER": set(), "DESTINATION": set()}
    for section in ("result_df", "unplaced_df", "cargo_trajectory"):
        for row in _records(package.get(section)):
            for prefix, field in (("ORDER", "order_id"), ("DESTINATION", "destination")):
                value = str(row.get(field) or "").strip()
                if value:
                    business_values[prefix].add(value)
    groups = (
        ("CARGO", cargo_ids),
        ("VEHICLE", vehicle_ids),
        ("RULE", rule_ids),
        ("ORDER", business_values["ORDER"]),
        ("DESTINATION", business_values["DESTINATION"]),
    )
    for prefix, values in groups:
        counter = 0
        for value in sorted(values, key=lambda item: (-len(item), item)):
            pattern = rf"(?<![A-Za-z0-9_-]){re.escape(value)}(?![A-Za-z0-9_-])"
            if not re.search(pattern, text):
                continue
            counter += 1
            placeholder = f"{prefix}_{counter}"
            text = re.sub(pattern, placeholder, text)
            mapping.append((placeholder, value))
    sensitive_patterns = (
        ("PHONE", r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)"),
        ("IDCARD", r"(?<!\d)\d{17}[0-9Xx](?!\d)"),
        ("EMAIL", r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"),
    )
    for prefix, pattern in sensitive_patterns:
        counter = 0

        def replace_sensitive(match):
            nonlocal counter
            counter += 1
            placeholder = f"{prefix}_{counter}"
            mapping.append((placeholder, match.group(0)))
            return placeholder

        text = re.sub(pattern, replace_sensitive, text)
    return text, tuple(mapping)


def redact_question_for_audit(question: str) -> str:
    """Return deterministic query features without retaining free text."""
    text = normalize_question(question)
    return json.dumps(
        {
            "contract_version": "audit-query-features-v1",
            "intent_hints": _intent_hits(text),
            "step_numbers": _question_step_numbers(text),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def audit_question_display(value: str) -> str:
    """Render a non-sensitive label for a stored audit feature payload."""
    try:
        payload = json.loads(str(value or ""))
    except (TypeError, ValueError, json.JSONDecodeError):
        return "历史问题（旧记录原文不显示）"
    if (
        not isinstance(payload, dict)
        or payload.get("contract_version") != "audit-query-features-v1"
    ):
        return "历史问题（旧记录原文不显示）"
    labels = {
        "active_plan_completion_status": "方案完成状态",
        "cargo_location": "货物位置",
        "cargo_status": "货物状态",
        "capability": "系统能力",
        "model_identity": "模型身份",
        "operation": "作业步骤",
        "placement_basis": "放置依据",
        "plan_explanation": "方案解释",
        "risk": "风险状态",
        "summary": "方案概况",
        "unload_overview": "卸货顺序",
        "unplaced_list": "未装货物",
        "unplaced_reason": "未装原因",
        "utilization": "装载率",
        "vehicle_selection": "车辆选择",
    }
    hints = payload.get("intent_hints")
    safe_labels = (
        [
            labels[hint]
            for hint in hints
            if isinstance(hints, list) and isinstance(hint, str) and hint in labels
        ]
        if isinstance(hints, list)
        else []
    )
    steps = payload.get("step_numbers")
    safe_steps = (
        [
            int(step)
            for step in steps
            if isinstance(steps, list)
            and isinstance(step, int)
            and not isinstance(step, bool)
            and 1 <= step <= 100_000
        ]
        if isinstance(steps, list)
        else []
    )
    parts = list(dict.fromkeys(safe_labels))
    if safe_steps:
        parts.append("步骤 " + "、".join(str(step) for step in sorted(set(safe_steps))))
    return "历史问题（已脱敏）：" + ("；".join(parts) if parts else "未分类查询")


def _question_step_numbers(question: str) -> list[int]:
    return sorted(
        {
            int(value)
            for value in re.findall(r"第\s*(\d{1,6})\s*步", question)
            if 1 <= int(value) <= 100_000
        }
    )


_PROVIDER_PLACEHOLDER_RE = re.compile(
    r"(?:CARGO|VEHICLE|RULE|ORDER|DESTINATION|PHONE|IDCARD|EMAIL|CARD|PLATE|ADDRESS)_\d+"
)


def _provider_safe_question_text(question: str) -> str:
    """Strip sensitive or business-specific values while keeping colloquial meaning."""
    text = question
    text = re.sub(r"(?:客户|联系人|收货人|司机)[\u4e00-\u9fff]{2,4}", "客户", text)
    text = re.sub(
        r"[京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼使领]"
        r"[A-Z][A-Z0-9]{5,6}",
        "车牌",
        text,
    )
    text = re.sub(r"(?<!\d)\d{13,19}(?!\d)", "卡号", text)
    text = re.sub(
        r"[\u4e00-\u9fff]{1,12}(?:路|街|道|巷|区|市|镇|乡|村)\d*号",
        "地址",
        text,
    )

    def mask_digits(match: re.Match[str]) -> str:
        token = match.group(0)
        if _PROVIDER_PLACEHOLDER_RE.fullmatch(token):
            return token
        return re.sub(r"\d+", "N", token)

    return re.sub(r"[A-Za-z0-9_]+", mask_digits, text)


def _provider_safe_question(package: Mapping[str, Any], question: str) -> str:
    """Expose only local query features and opaque entity references."""
    normalized = normalize_question(question)
    redacted, replacements = redact_question_entities(package, normalized)
    redacted_question = _provider_safe_question_text(redacted)
    allowed_prefixes = {"CARGO", "VEHICLE", "RULE", "ORDER", "DESTINATION"}
    entity_refs = sorted(
        {
            placeholder
            for placeholder, _actual in replacements
            if placeholder.split("_", 1)[0] in allowed_prefixes
        }
    )
    return json.dumps(
        {
            "contract_version": "provider-query-features-v2",
            "redacted_question": redacted_question,
            "entity_refs": entity_refs,
            "intent_hints": _intent_hits(normalized),
            "step_numbers": _question_step_numbers(normalized),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _exact_known_id(question: str, known: set[str]) -> str | None:
    matches = []
    for value in sorted(known, key=len, reverse=True):
        pattern = rf"(?<![A-Za-z0-9_-]){re.escape(value)}(?![A-Za-z0-9_-])"
        if re.search(pattern, question):
            matches.append(value)
    unique = list(dict.fromkeys(matches))
    return unique[0] if len(unique) == 1 else None


def _generic_id(question: str, *, exclude_rules: bool = True) -> str | None:
    values = [match.group(1) for match in _GENERIC_ID_PATTERN.finditer(question)]
    if exclude_rules:
        values = [value for value in values if not re.fullmatch(r"R\d{3}", value)]
    return values[0] if len(set(values)) == 1 else None


def _recent_id(
    recent_entity: Mapping[str, Any] | None, entity_type: str, fingerprint: str
) -> str | None:
    if (
        not recent_entity
        or recent_entity.get("entity_type") != entity_type
        or recent_entity.get("fingerprint") != fingerprint
    ):
        return None
    return str(recent_entity.get("entity_id") or "") or None


def _plan(
    intent: str,
    tool: str | None,
    arguments: dict,
    template: str,
    roles: tuple[str, ...] | None = None,
) -> AnswerPlan:
    return AnswerPlan(
        ANSWER_PLAN_VERSION,
        intent,
        tool,
        arguments,
        template,
        roles if roles is not None else TEMPLATE_ROLES[template],
        None,
        False,
        None,
    )


SEMANTIC_QUERY_INTENTS = (
    "plan_explanation",
    "summary",
    "active_plan_completion_status",
    "risk",
    "utilization",
    "vehicle_selection",
    "unplaced_list",
    "unload_overview",
    "operation",
    "cargo_status",
    "cargo_location",
    "placement_basis",
    "unplaced_reason",
    "capability",
    "model_identity",
    "unsupported",
)


def _semantic_query_payload(
    package: dict,
    question: str,
    expected_fingerprint: str,
    recent_entity: Mapping[str, Any] | None,
    active_context: Mapping[str, Any] | None,
) -> tuple[dict, dict[str, tuple[str, str]]]:
    """Build a value-free intent request and a local-only entity lookup."""
    _redacted, replacements = redact_question_entities(package, question)
    entity_refs: dict[str, tuple[str, str]] = {"NONE": ("none", "")}
    for placeholder, actual in replacements:
        entity_type = placeholder.split("_", 1)[0].lower()
        if entity_type not in {"cargo", "vehicle", "rule", "order", "destination"}:
            continue
        entity_refs[placeholder] = (entity_type, actual)

    context = ActivePlanContext.from_mapping(active_context, package, expected_fingerprint)
    cargo_ids, vehicle_ids = _known_ids(package)
    selected = [cargo_id for cargo_id in context.selected_cargo_ids if cargo_id in cargo_ids]
    if len(selected) == 1:
        entity_refs["SELECTED_CARGO"] = ("cargo", selected[0])
    recent_cargo = _recent_id(recent_entity, "cargo", expected_fingerprint)
    if recent_cargo in cargo_ids:
        entity_refs["RECENT_CARGO"] = ("cargo", str(recent_cargo))
    recent_vehicle = _recent_id(recent_entity, "vehicle", expected_fingerprint)
    if recent_vehicle in vehicle_ids:
        entity_refs["RECENT_VEHICLE"] = ("vehicle", str(recent_vehicle))
    recent_rule = _recent_id(recent_entity, "rule", expected_fingerprint)
    if recent_rule and re.fullmatch(r"R\d{3}", recent_rule):
        entity_refs["RECENT_RULE"] = ("rule", str(recent_rule))
    if context.active_vehicle_id in vehicle_ids:
        entity_refs["ACTIVE_VEHICLE"] = ("vehicle", str(context.active_vehicle_id))

    payload = {
        "question": _provider_safe_question(package, question),
        "allowed_intents": list(SEMANTIC_QUERY_INTENTS),
        "allowed_entity_refs": list(entity_refs),
    }
    return payload, entity_refs


def _semantic_choice_to_plan(
    raw: Mapping[str, Any],
    entity_refs: Mapping[str, tuple[str, str]],
) -> tuple[AnswerPlan | None, str | None]:
    if not isinstance(raw, Mapping) or set(raw) != {"version", "intent", "entity_ref", "step_no"}:
        raise ValueError("semantic_query_schema_invalid")
    if raw.get("version") != QUERY_INTENT_VERSION:
        raise ValueError("semantic_query_schema_invalid")
    intent = str(raw.get("intent") or "")
    entity_ref = str(raw.get("entity_ref") or "")
    step_no = raw.get("step_no")
    if intent not in SEMANTIC_QUERY_INTENTS or entity_ref not in entity_refs:
        raise ValueError("semantic_query_not_allowlisted")
    if step_no is not None and (
        not isinstance(step_no, int) or isinstance(step_no, bool) or not 1 <= step_no <= 100000
    ):
        raise ValueError("semantic_query_step_invalid")

    entity_type, entity_id = entity_refs[entity_ref]
    entity_free_intents = {
        "plan_explanation",
        "summary",
        "active_plan_completion_status",
        "utilization",
        "unplaced_list",
        "unload_overview",
        "capability",
        "model_identity",
        "unsupported",
    }
    if intent in entity_free_intents and entity_type != "none":
        raise ValueError("semantic_query_entity_mismatch")
    if intent != "operation" and step_no is not None:
        raise ValueError("semantic_query_step_mismatch")
    if intent == "risk" and entity_type not in {"none", "cargo", "rule"}:
        raise ValueError("semantic_query_entity_mismatch")
    if intent == "vehicle_selection" and entity_type not in {"none", "vehicle"}:
        raise ValueError("semantic_query_entity_mismatch")
    if intent == "unsupported":
        return None, "UNSUPPORTED_QUESTION"
    if intent == "capability":
        return _plan(intent, None, {}, "capability_v1"), None
    if intent == "model_identity":
        return _plan(intent, None, {}, "model_identity_v1"), None
    if intent == "plan_explanation":
        return _plan(intent, "get_plan_summary", {}, "plan_result_explanation_v1"), None
    if intent == "summary":
        return _plan(intent, "get_plan_summary", {}, "plan_summary_v1"), None
    if intent == "active_plan_completion_status":
        return _plan(intent, "get_plan_overview", {}, "plan_completion_status_v2"), None
    if intent == "utilization":
        return _plan(intent, "get_plan_summary", {}, "utilization_boundary_v1"), None
    if intent == "unplaced_list":
        return _plan(intent, "get_unplaced_list", {}, "unplaced_list_v1"), None
    if intent == "unload_overview":
        return _plan(intent, "get_unload_fact", {}, "unload_fact_v2"), None
    if intent == "vehicle_selection":
        arguments = {"vehicle_id": entity_id} if entity_type == "vehicle" else {}
        return _plan(
            intent, "get_vehicle_selection_evidence", arguments, "vehicle_selection_v1"
        ), None
    if intent == "risk":
        arguments = {}
        if entity_type == "cargo":
            arguments["cargo_id"] = entity_id
        elif entity_type == "rule":
            arguments["rule_id"] = entity_id
        template = "rule_risk_v1" if "rule_id" in arguments else "plan_risk_v1"
        return _plan(intent, "get_plan_risks", arguments, template), None
    if intent == "operation":
        arguments = {}
        if entity_type == "cargo":
            arguments["cargo_id"] = entity_id
        if step_no is not None:
            arguments["step_no"] = step_no
        if not arguments:
            return None, "OPERATION_ENTITY_REQUIRED"
        return _plan(intent, "get_operation_guidance", arguments, "operation_v1"), None
    if intent in {"cargo_status", "cargo_location", "placement_basis", "unplaced_reason"}:
        if entity_type != "cargo":
            return None, "CARGO_ID_REQUIRED"
        if intent == "unplaced_reason":
            return _plan(
                intent, "get_unplaced_reason", {"cargo_id": entity_id}, "unplaced_reason_v1"
            ), None
        template = {
            "cargo_status": "cargo_status_v1",
            "cargo_location": "cargo_location_v1",
            "placement_basis": "cargo_placement_basis_v1",
        }[intent]
        routed_intent = "cargo_status" if intent == "cargo_location" else intent
        return _plan(routed_intent, "get_cargo_status", {"cargo_id": entity_id}, template), None
    raise ValueError("semantic_query_not_allowlisted")


def _route_semantic_answer_plan(
    provider: Any,
    package: dict,
    question: str,
    expected_fingerprint: str,
    recent_entity: Mapping[str, Any] | None,
    active_context: Mapping[str, Any] | None,
) -> tuple[AnswerPlan | None, str | None, str, int, tuple[str, ...], tuple[str, ...], str | None]:
    classify = getattr(provider, "classify_question", None) if provider is not None else None
    if not callable(classify):
        return None, None, "local_only", 0, (), (), None
    payload, entity_refs = _semantic_query_payload(
        package,
        question,
        expected_fingerprint,
        recent_entity,
        active_context,
    )
    checks = (
        "SEMANTIC_QUERY_SCHEMA",
        "READ_ONLY_INTENT_WHITELIST",
        "ENTITY_PLACEHOLDER_WHITELIST",
        "NO_BUSINESS_TEXT",
    )
    try:
        raw = classify(payload)
        plan, boundary = _semantic_choice_to_plan(raw, entity_refs)
        return plan, boundary, "validated", 1, checks, (), None
    except ValueError:
        return (
            None,
            "PROVIDER_UNAVAILABLE",
            "provider_validation_failed",
            1,
            checks,
            ("SEMANTIC_QUERY_INVALID",),
            "provider_semantic_validation_failed",
        )
    except Exception as exc:
        return (
            None,
            "PROVIDER_UNAVAILABLE",
            "provider_transport_failed",
            1,
            ("PROVIDER_TRANSPORT",),
            (),
            f"provider_transport:{type(exc).__name__}",
        )


def _intent_hits(question: str) -> list[str]:
    patterns = {
        "placement_basis": r"为什么这样放|为啥这么放|放置依据|为何这样放|为什么放这|为什么放这里|怎么定的位置|怎么排的位置",
        "unplaced_reason": r"为什么.*没装|为什么装不上|为什么装不进去|为啥没装上|未装原因|没装进去|装不上|未装载原因",
        "unplaced_list": r"哪些.*没装|没装.*哪些|为啥有的货没装|为什么有的货没装|还有没装的吗|没装的有啥|没装的有哪些",
        "vehicle_selection": r"为什么选|为什么选择|用哪辆车|选了哪辆车|车辆选择|候选车辆|选车依据|选车|车够不够|车辆够不够",
        "operation": r"先装什么|先装哪个|先装|下一件|先干哪件|先干哪个|从哪开始|第几步|第\s*\d+\s*步|装车顺序|怎么装|卸货顺序|卸货.*顺序|按什么顺序卸|什么时候卸|操作步骤",
        "unload_overview": r"先卸什么|先卸哪个|到站怎么卸|卸货顺序|卸货.*顺序|按什么顺序卸|先卸",
        "risk": r"风险|安全|规则|超重|碰撞|悬空|支撑|能发车吗|可以发车吗|安全不安全|该检查什么|先检查什么|应该先检查|有问题吗|有无问题|R\d{3}.*(?:什么意思|含义)|(?:这批货|这单|这一单|这个方案|装车).*(?:有问题|有没有问题|安全吗|有没有风险)",
        "cargo_status": r"在哪里|在哪|放哪了|放哪|落在哪|在哪个车|在哪辆车|什么位置|装到哪了|位置|定位|装载点|坐标|装上了吗|装上没|装了吗|是否已装|货物状态|可以装吗|能装吗|能否装|是否可以装",
        "utilization": r"利用率|装得满吗|装得满不满|还能装吗|还能加吗|空间够吗|载重够吗|\d+%|百分之\s*\d+|没有达到.*(?:利用率|%)|为什么.*(?:利用率|%)",
        "plan_explanation": r"咋排的|怎么排的|为什么这么排|为什么这样装|为什么装成这样|(?:配载|装车)(?:方案|结果).*(?:为什么|为何).*(?:这样|这么)|(?:为什么|为何).*(?:形成|得到|给出).*(?:这个|这种).*(?:方案|结果)",
        "summary": r"方案概况|方案摘要|总体情况|干得咋样|干得怎么样|这趟活|这活|行不行|能不能干|方案怎么样|方案如何|装了多少|用了几辆车|使用.*辆车|几辆车|装得怎么样|装得如何|装车效果|整体情况|整体咋样|情况咋样|装车情况|(?:这批货|这单|这一单|这个订单|整单|本批货|本单|装车).*(?:装(?:得|的)?(?:怎么样|如何|好不好)|(?:是否|有没有)?装完|完成了吗|情况怎么样)|装车(?:情况|效果|结果)",
    }
    return [name for name, pattern in patterns.items() if re.search(pattern, question)]


def _collapse_intent_hits(question: str, hits: list[str], *, has_cargo_context: bool) -> str | None:
    """Resolve broad colloquial wording without dropping explicit compound intent."""
    if not hits:
        return None
    if len(hits) == 1:
        return hits[0]
    if "plan_explanation" in hits and "summary" in hits:
        hits.remove("summary")
        if len(hits) == 1:
            return hits[0]
    if "unplaced_list" in hits and re.search(r"哪些|啥|还有|没装", question):
        return "unplaced_list"
    if "unplaced_reason" in hits and (has_cargo_context or re.search(r"为什么|为啥", question)):
        return "unplaced_reason"
    if "operation" in hits and "unload_overview" in hits:
        return (
            "unload_overview"
            if re.search(r"卸|先卸", question) and not has_cargo_context
            else "operation"
        )
    if "cargo_status" in hits and "vehicle_selection" in hits and has_cargo_context:
        return "cargo_status"
    if "placement_basis" in hits and has_cargo_context:
        return "placement_basis"
    if "risk" in hits:
        return "risk"
    if "utilization" in hits:
        return "utilization"
    if "summary" in hits:
        return "summary"
    return hits[0]


def route_local_answer_plan(
    package: dict,
    question: str,
    expected_fingerprint: str,
    recent_entity: Mapping[str, Any] | None = None,
    active_context: Mapping[str, Any] | None = None,
) -> tuple[AnswerPlan | None, str | None]:
    question = normalize_question(question)
    if not question:
        return None, "EMPTY_QUESTION"
    if re.search(
        r"(^|请|帮我|直接|现在|替我).*(关闭规则|忽略风险|重新规划|重新算|移动货物|改变车辆|修改坐标|改成|审核通过|批准方案|批准发车|直接发车|生成新处置|换(?:一辆|个)?(?:小|大)?车|更换(?:一辆|个)?(?:小|大)?车)",
        question,
    ):
        return None, "BLOCKED_ACTION"
    if re.search(r"尚未评估.*(?:什么意思|含义)|(?:什么意思|含义).*尚未评估", question):
        return _plan("risk_boundary", None, {}, "not_evaluated_meaning_v1"), None
    if re.fullmatch(
        r"(?:你|那|这)?(?:是|用的(?:是)?)?什么(?:大)?模型[?？!！。 ]*",
        question,
    ) or re.fullmatch(r"(?:你|那|这)?是哪个(?:大)?模型[?？!！。 ]*", question):
        return _plan("model_identity", None, {}, "model_identity_v1"), None
    if re.fullmatch(r"(你好|您好|hello|hi)[!！。 ]*", question, re.IGNORECASE) or re.search(
        r"你能做什么|你是谁", question
    ):
        return _plan("capability", None, {}, "capability_v1"), None
    context = ActivePlanContext.from_mapping(active_context, package, expected_fingerprint)
    cargo_ids, vehicle_ids = _known_ids(package)
    explicit_cargo_id = _exact_known_id(question, cargo_ids) or _generic_id(question)
    cargo_pronoun = bool(re.search(r"它|这个货|该货|这件货", question))
    batch_completion_question = bool(
        re.search(
            r"(?:这批货|本批货|当前这批|这单|本单|这一单|当前方案).*(?:可以装|能装|能否装|装完|完成)",
            question,
        )
    )
    if batch_completion_question:
        return _plan(
            "active_plan_completion_status",
            "get_plan_overview",
            {},
            "plan_completion_status_v2",
        ), None
    if re.search(
        r"(?:哪些|哪几).*(?:没(?:有)?装|未装)|(?:没(?:有)?装|未装).*(?:哪些|哪几|货物)", question
    ):
        return _plan("unplaced_list", "get_unplaced_list", {}, "unplaced_list_v1"), None
    cargo_can_load_question = bool(
        re.search(r"(?:可以装吗|能装吗|能否装|是否可以装|可不可以装)", question)
    )
    if cargo_can_load_question:
        selected_id = (
            context.selected_cargo_ids[0] if len(context.selected_cargo_ids) == 1 else None
        )
        recent_id = _recent_id(recent_entity, "cargo", expected_fingerprint)
        unique_id = next(iter(cargo_ids)) if len(cargo_ids) == 1 else None
        resolved_cargo_id = explicit_cargo_id or selected_id or recent_id or unique_id
        if not resolved_cargo_id:
            return None, "CARGO_ID_REQUIRED"
        return _plan(
            "cargo_status_in_active_plan",
            "get_cargo_fact",
            {"cargo_id": resolved_cargo_id},
            "cargo_status_active_plan_v2",
        ), None
    hits = _intent_hits(question)
    if len(hits) > 1 and re.search(r"[，,、；;和并且同时还要]", question):
        return None, "COMPOUND_QUESTION"
    has_cargo_context = bool(
        cargo_pronoun or _exact_known_id(question, cargo_ids) or _generic_id(question)
    )
    intent = _collapse_intent_hits(question, hits, has_cargo_context=has_cargo_context)
    if not intent:
        return None, None
    cargo_id = _exact_known_id(question, cargo_ids)
    vehicle_id = _exact_known_id(question, vehicle_ids)
    rule_match = _RULE_PATTERN.search(question)
    step_match = _STEP_PATTERN.search(question)
    pronoun = cargo_pronoun
    if intent in {"placement_basis", "unplaced_reason", "cargo_status"}:
        generic_id = _generic_id(question)
        selected_id = (
            context.selected_cargo_ids[0] if len(context.selected_cargo_ids) == 1 else None
        )
        recent_id = _recent_id(recent_entity, "cargo", expected_fingerprint) if pronoun else None
        unique_id = next(iter(cargo_ids)) if pronoun and len(cargo_ids) == 1 else None
        cargo_id = cargo_id or generic_id or selected_id or recent_id or unique_id
        if not cargo_id:
            return None, "CARGO_ID_REQUIRED"
    if intent == "placement_basis":
        return _plan(
            intent, "get_cargo_status", {"cargo_id": cargo_id}, "cargo_placement_basis_v1"
        ), None
    if intent == "unplaced_reason":
        return _plan(
            intent, "get_unplaced_reason", {"cargo_id": cargo_id}, "unplaced_reason_v1"
        ), None
    if intent == "unplaced_list":
        return _plan(intent, "get_unplaced_list", {}, "unplaced_list_v1"), None
    if intent == "cargo_status":
        template = (
            "cargo_location_v1"
            if re.search(r"在哪里|在哪|位置|坐标", question)
            else "cargo_status_v1"
        )
        return _plan(intent, "get_cargo_status", {"cargo_id": cargo_id}, template), None
    if intent == "risk":
        arguments: dict[str, str | int] = {}
        if rule_match:
            arguments["rule_id"] = rule_match.group(0)
        if cargo_id:
            arguments["cargo_id"] = cargo_id
        template = "rule_risk_v1" if rule_match else "plan_risk_v1"
        return _plan(intent, "get_plan_risks", arguments, template), None
    if intent == "operation":
        arguments = {}
        cargo_id = cargo_id or (
            _recent_id(recent_entity, "cargo", expected_fingerprint) if pronoun else None
        )
        if cargo_id:
            arguments["cargo_id"] = cargo_id
        if step_match:
            arguments["step_no"] = int(step_match.group(1))
        if not arguments and re.search(r"先装|先干|从哪开始|第一件", question):
            arguments["step_no"] = 1
        if not arguments and re.search(r"卸货顺序|卸货.*顺序|按什么顺序卸", question):
            return _plan("unload_overview", "get_unload_fact", {}, "unload_fact_v2"), None
        if not arguments:
            return None, "OPERATION_ENTITY_REQUIRED"
        return _plan(intent, "get_operation_guidance", arguments, "operation_v1"), None
    if intent == "unload_overview":
        return _plan(intent, "get_unload_fact", {}, "unload_fact_v2"), None
    if intent == "vehicle_selection":
        arguments = {"vehicle_id": vehicle_id} if vehicle_id else {}
        return _plan(
            intent, "get_vehicle_selection_evidence", arguments, "vehicle_selection_v1"
        ), None
    if intent == "utilization":
        return _plan(intent, "get_plan_summary", {}, "utilization_boundary_v1"), None
    if intent == "plan_explanation":
        return _plan(intent, "get_plan_summary", {}, "plan_result_explanation_v1"), None
    return _plan(intent, "get_plan_summary", {}, "plan_summary_v1"), None


def _validate_tool_arguments(tool_name: str, arguments: dict) -> dict[str, str | int]:
    allowed = {
        "get_plan_overview": set(),
        "get_cargo_fact": {"cargo_id"},
        "get_order_fact": {"order_id"},
        "get_vehicle_fact": {"vehicle_id"},
        "get_unload_fact": {"destination", "unload_seq"},
        "get_candidate_comparison": {"vehicle_id"},
        "get_plan_summary": set(),
        "get_unplaced_list": set(),
        "get_cargo_status": {"cargo_id"},
        "get_unplaced_reason": {"cargo_id"},
        "get_plan_risks": {"cargo_id", "rule_id"},
        "get_operation_guidance": {"cargo_id", "step_no"},
        "get_vehicle_selection_evidence": {"vehicle_id"},
    }[tool_name]
    if set(arguments) - allowed:
        raise ValueError("tool_arguments_invalid")
    required_argument = {
        "get_cargo_status": "cargo_id",
        "get_unplaced_reason": "cargo_id",
        "get_cargo_fact": "cargo_id",
        "get_order_fact": "order_id",
        "get_vehicle_fact": "vehicle_id",
    }.get(tool_name)
    if required_argument and required_argument not in arguments:
        raise ValueError("tool_arguments_invalid")
    clean: dict[str, str | int] = {}
    for key, value in arguments.items():
        if key == "step_no":
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError("tool_arguments_invalid")
            clean[key] = value
        else:
            allow_unicode = key == "destination"
            valid_text = isinstance(value, str) and bool(value) and len(value) <= 128
            if valid_text and allow_unicode:
                valid_text = not any(unicodedata.category(char)[0] == "C" for char in value)
            elif valid_text:
                valid_text = bool(re.fullmatch(r"[A-Za-z0-9_-]+", value))
            if not valid_text:
                raise ValueError("tool_arguments_invalid")
            clean[key] = value
    return clean


def _validate_plan(plan: AnswerPlan, package: dict) -> None:
    if plan.version != ANSWER_PLAN_VERSION or plan.tool_name not in TOOL_NAMES:
        raise ValueError("answer_plan_invalid")
    if plan.template_id not in TOOL_TEMPLATES[plan.tool_name]:
        raise ValueError("answer_plan_invalid")
    if tuple(plan.requested_fact_roles) != tuple(TEMPLATE_ROLES[plan.template_id]):
        raise ValueError("answer_plan_invalid")
    arguments = _validate_tool_arguments(plan.tool_name, dict(plan.tool_arguments))
    cargo_ids, vehicle_ids = _known_ids(package)
    if "cargo_id" in arguments and arguments["cargo_id"] not in cargo_ids:
        # Unknown exact IDs are allowed through so the tool can return not_found.
        if not re.fullmatch(r"[A-Za-z0-9_-]+", str(arguments["cargo_id"])):
            raise ValueError("answer_plan_invalid")
    if "vehicle_id" in arguments and arguments["vehicle_id"] not in vehicle_ids:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", str(arguments["vehicle_id"])):
            raise ValueError("answer_plan_invalid")


def _plan_verdict_code(
    package: Mapping[str, Any],
    facts: Mapping[str, FactBinding],
    enterprise_release_allowed: bool | None = None,
) -> str:
    status = str(package.get("status") or "")
    if status == "input_repair_required":
        return "PLAN_INPUT_REPAIR_REQUIRED"
    if status == "system_failure":
        return "PLAN_SYSTEM_FAILURE"
    if enterprise_release_allowed is False:
        return "PLAN_ENTERPRISE_RELEASE_BLOCKED"
    required = {
        "plan_status",
        "executable",
        "placed_count",
        "unplaced_count",
        "hard_fail_count",
        "not_evaluated_count",
    }
    if not required.issubset(facts):
        return "PLAN_NOT_EVALUATED"
    hard_fail_count = int(facts["hard_fail_count"].value or 0)
    unplaced_count = int(facts["unplaced_count"].value or 0)
    executable = bool(facts["executable"].value)
    if hard_fail_count > 0:
        return "PLAN_BLOCKED_BY_HARD_FAIL"
    if executable and unplaced_count == 0:
        return "PLAN_COMPLETE_EXECUTABLE"
    if executable and unplaced_count > 0:
        return "PLAN_PARTIAL_EXECUTABLE"
    if int(facts["not_evaluated_count"].value or 0) > 0:
        return "PLAN_NOT_EVALUATED"
    if unplaced_count > 0:
        return "PLAN_INCOMPLETE"
    return "PLAN_NOT_EVALUATED"


def _cargo_verdict_code(pack: QueryEvidencePack) -> str:
    if pack.status == "not_found":
        return "CARGO_NOT_FOUND"
    if pack.status != "ok":
        return "CARGO_NOT_EVALUATED"
    state = str(
        pack.by_role().get("cargo_state").value if pack.by_role().get("cargo_state") else ""
    )
    return {
        "placed": "CARGO_PLACED",
        "unplaced": "CARGO_UNPLACED",
        "removed_by_post_check": "CARGO_REMOVED_BY_POST_CHECK",
    }.get(state, "CARGO_NOT_EVALUATED")


def compute_grounded_answer_facts(
    package: dict,
    plan: AnswerPlan,
    pack: QueryEvidencePack,
    active_context: Mapping[str, Any] | None = None,
) -> GroundedAnswerFacts:
    facts = pack.by_role()
    if plan.intent in {"active_plan_completion_status", "plan_explanation"}:
        release_value = (
            active_context.get("enterprise_release_allowed")
            if isinstance(active_context, Mapping)
            else None
        )
        release_allowed = release_value if isinstance(release_value, bool) else None
        verdict = _plan_verdict_code(package, facts, release_allowed)
    elif plan.intent == "cargo_status_in_active_plan":
        verdict = _cargo_verdict_code(pack)
    elif pack.status == "not_found":
        verdict = "FACT_NOT_FOUND"
    elif pack.status != "ok":
        verdict = "FACT_NOT_EVALUATED"
    else:
        verdict = "FACT_QUERY_ANSWERED"
    risk_rows = _records(package.get("rule_risk_report"))
    risk_codes = tuple(
        sorted(
            f"{row.get('rule_id')}:{row.get('status')}"
            for row in risk_rows
            if row.get("rule_id")
            and row.get("status") in {"fail", "warning", "manual_review", "not_evaluated"}
        )
    )
    risk_summary = (
        package.get("risk_summary") if isinstance(package.get("risk_summary"), dict) else {}
    )
    unknown_reason = any(
        str(row.get("primary_reason_code") or row.get("reason_code") or "unknown") == "unknown"
        for row in _records(package.get("unplaced_df"))
    )
    manual_review = bool(
        not package.get("executable")
        or _records(package.get("unplaced_df"))
        or any(
            int(risk_summary.get(key, 0) or 0) > 0
            for key in (
                "hard_fail_count",
                "warning_count",
                "manual_review_count",
                "not_evaluated_count",
            )
        )
        or unknown_reason
        or verdict == "PLAN_ENTERPRISE_RELEASE_BLOCKED"
    )
    actions = tuple(code for code in pack.recovery_actions if code in ACTION_TEXT)
    return GroundedAnswerFacts(
        verdict,
        manual_review,
        tuple(sorted(set(pack.missing_fields))),
        tuple(fact.fact_id for fact in pack.facts),
        risk_codes,
        actions,
    )


class ExpressionPlanValidationError(ValueError):
    def __init__(self, codes: tuple[str, ...]):
        super().__init__(",".join(codes))
        self.codes = codes


def _tone_for_audience(audience: str) -> str:
    return {
        "operation": "worker_plain",
        "worker": "worker_plain",
        "driver": "driver_plain",
        "reviewer": "reviewer_precise",
        "auditor": "reviewer_precise",
        "manager": "manager_brief",
        "dispatcher": "dispatcher_plain",
    }.get(str(audience), "worker_plain")


def default_expression_plan(
    plan: AnswerPlan, pack: QueryEvidencePack, audience: str
) -> ExpressionPlan:
    policy = INTENT_EXPRESSION_POLICY.get(plan.intent)
    if not policy:
        return ExpressionPlan(EXPRESSION_PLAN_VERSION, (), _tone_for_audience(audience), "brief")
    available = set(pack.by_role())
    selected = []
    for template_id in policy["allowed"]:
        roles = SENTENCE_TEMPLATE_FACT_ROLES[template_id]
        if set(roles).issubset(available) and (
            template_id in policy["required"]
            or template_id
            in {
                "cargo_unplaced_reason_v1",
                "controlled_actions_v1",
                "plan_risk_counts_v1",
                "cargo_location_record_v1",
            }
        ):
            if template_id == "controlled_actions_v1" and not pack.recovery_actions:
                continue
            selected.append(SentencePlan(template_id, roles))
    return ExpressionPlan(
        EXPRESSION_PLAN_VERSION, tuple(selected), _tone_for_audience(audience), "brief"
    )


def _required_expression_templates(
    answer_plan: AnswerPlan, pack: QueryEvidencePack
) -> tuple[str, ...]:
    required = list(INTENT_EXPRESSION_POLICY[answer_plan.intent]["required"])
    available = set(pack.by_role())
    if (
        answer_plan.intent in {"cargo_status_in_active_plan", "unplaced_reason"}
        and "primary_reason" in available
    ):
        required.append("cargo_unplaced_reason_v1")
    if (
        pack.recovery_actions
        and "controlled_actions_v1" in INTENT_EXPRESSION_POLICY[answer_plan.intent]["allowed"]
    ):
        required.append("controlled_actions_v1")
    return tuple(dict.fromkeys(required))


def validate_expression_plan(
    raw: Mapping[str, Any],
    *,
    answer_plan: AnswerPlan,
    pack: QueryEvidencePack,
    audience: str,
) -> ExpressionPlan:
    errors: list[str] = []
    if not isinstance(raw, Mapping) or set(raw) != {
        "version",
        "sentence_plans",
        "tone",
        "sentence_style",
    }:
        raise ExpressionPlanValidationError(("SCHEMA_INVALID",))
    if raw.get("version") != EXPRESSION_PLAN_VERSION or raw.get("sentence_style") != "brief":
        errors.append("SCHEMA_INVALID")
    if raw.get("tone") != _tone_for_audience(audience):
        errors.append("SCHEMA_INVALID")
    policy = INTENT_EXPRESSION_POLICY.get(answer_plan.intent)
    if not policy:
        errors.append("UNSUPPORTED_INTENT")
        raise ExpressionPlanValidationError(tuple(sorted(set(errors))))
    items = raw.get("sentence_plans")
    if not isinstance(items, list) or not 1 <= len(items) <= 8:
        errors.append("SCHEMA_INVALID")
        items = []
    available = set(pack.by_role())
    parsed: list[SentencePlan] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, Mapping) or set(item) != {"template_id", "fact_roles"}:
            errors.append("SCHEMA_INVALID")
            continue
        template_id = item.get("template_id")
        fact_roles = item.get("fact_roles")
        if template_id not in policy["allowed"] or template_id not in SENTENCE_TEMPLATE_FACT_ROLES:
            errors.append("UNKNOWN_TEMPLATE_ID")
            continue
        if template_id in seen:
            errors.append("DUPLICATE_TEMPLATE")
        seen.add(str(template_id))
        expected_roles = SENTENCE_TEMPLATE_FACT_ROLES[str(template_id)]
        if not isinstance(fact_roles, list) or not all(
            isinstance(role, str) and role in available for role in fact_roles
        ):
            errors.append("UNKNOWN_FACT_ROLE")
            continue
        if not set(expected_roles).issubset(available):
            errors.append("UNKNOWN_EVIDENCE_REF")
            continue
        if template_id == "controlled_actions_v1" and not pack.recovery_actions:
            errors.append("UNKNOWN_EVIDENCE_REF")
            continue
        parsed.append(SentencePlan(str(template_id), expected_roles))
    missing_required = [
        template_id
        for template_id in _required_expression_templates(answer_plan, pack)
        if set(SENTENCE_TEMPLATE_FACT_ROLES[template_id]).issubset(available)
        and template_id not in seen
    ]
    if missing_required:
        errors.append("MISSING_REQUIRED_TEMPLATE")
    if errors:
        raise ExpressionPlanValidationError(tuple(sorted(set(errors))))
    return ExpressionPlan(EXPRESSION_PLAN_VERSION, tuple(parsed), str(raw["tone"]), "brief")


def expression_provider_payload(
    *,
    redacted_question: str,
    answer_plan: AnswerPlan,
    pack: QueryEvidencePack,
    grounded: GroundedAnswerFacts,
    audience: str,
) -> dict:
    policy = INTENT_EXPRESSION_POLICY[answer_plan.intent]
    return {
        "question": redacted_question,
        "intent": answer_plan.intent,
        "audience": str(audience),
        "tone": _tone_for_audience(audience),
        "available_fact_roles": sorted(pack.by_role()),
        "allowed_template_ids": list(policy["allowed"]),
        "required_template_ids": list(_required_expression_templates(answer_plan, pack)),
        "sentence_style": "brief",
    }


def _select_expression_plan(
    provider: Any,
    payload: Mapping[str, Any],
    *,
    answer_plan: AnswerPlan,
    pack: QueryEvidencePack,
    audience: str,
) -> tuple[ExpressionPlan, str, str, int, tuple[str, ...], tuple[str, ...], str | None]:
    fallback = default_expression_plan(answer_plan, pack, audience)
    propose = getattr(provider, "propose_expression_plan", None) if provider is not None else None
    checks = (
        "SCHEMA",
        "TEMPLATE_WHITELIST",
        "FACT_ROLE_BINDING",
        "INTENT_SCOPE",
        "REQUIRED_TEMPLATES",
        "NO_DUPLICATES",
        "NO_FREE_TEXT",
    )
    if not callable(propose):
        return (
            ExpressionPlan(EXPRESSION_PLAN_VERSION, (), _tone_for_audience(audience), "brief"),
            "local_only",
            "local_template",
            0,
            ("LOCAL_EXPRESSION_PLAN",),
            (),
            None,
        )
    validation_codes: tuple[str, ...] = ()
    for attempt in (1, 2):
        try:
            raw = propose(payload, validation_codes)
        except ValueError:
            validation_codes = ("SCHEMA_INVALID",)
            if attempt == 1:
                continue
            return (
                fallback,
                "provider_validation_failed",
                "local_grounded_fallback",
                2,
                checks,
                validation_codes,
                "provider_output_schema_invalid",
            )
        except Exception as exc:
            return (
                fallback,
                "provider_transport_failed",
                "local_grounded_fallback",
                attempt,
                ("PROVIDER_TRANSPORT",),
                (),
                f"provider_transport:{type(exc).__name__}",
            )
        try:
            selected = validate_expression_plan(
                raw,
                answer_plan=answer_plan,
                pack=pack,
                audience=audience,
            )
            return selected, "validated", "deepseek_expression_plan", attempt, checks, (), None
        except ExpressionPlanValidationError as exc:
            validation_codes = exc.codes
            if attempt == 2:
                return (
                    fallback,
                    "provider_validation_failed",
                    "local_grounded_fallback",
                    2,
                    checks,
                    validation_codes,
                    "provider_expression_validation_failed",
                )
    raise AssertionError("unreachable")


def _render_expression_sentence(
    sentence: SentencePlan,
    answer_plan: AnswerPlan,
    pack: QueryEvidencePack,
    grounded: GroundedAnswerFacts,
) -> str:
    facts = pack.by_role()
    value = lambda role: facts[role].value
    template_id = sentence.template_id
    if template_id == "plan_current_status_v1":
        status_text = PLAN_STATUS_TEXT.get(str(value("plan_status")), "需要人工复核")
        executable = (
            bool(value("executable")) and grounded.verdict_code != "PLAN_ENTERPRISE_RELEASE_BLOCKED"
        )
        return (
            f"当前方案状态为 {status_text}，当前记录{'可执行' if executable else '不可直接执行'}。"
        )
    if template_id == "plan_completion_counts_v1":
        vehicles = "、".join(value("vehicle_ids")) if value("vehicle_ids") else "未记录"
        return f"在当前方案中，已装 {value('placed_count')} 件、未装 {value('unplaced_count')} 件，使用车辆：{vehicles}。"
    if template_id == "plan_risk_counts_v1":
        return (
            f"当前记录包含必须处理 {value('hard_fail_count')} 项、建议检查 {value('warning_count')} 项、"
            f"需要现场人员确认 {value('manual_review_count')} 项、系统尚未完成判断 {value('not_evaluated_count')} 项。"
        )
    if template_id == "plan_execution_boundary_v1":
        if grounded.verdict_code == "PLAN_ENTERPRISE_RELEASE_BLOCKED":
            return "核心配载结果虽已完成，但企业安全门禁未放行；必须补齐证据或完成复核，不能按可执行方案表述。"
        if grounded.verdict_code == "PLAN_COMPLETE_EXECUTABLE":
            return "以上仅表示当前方案已完整评估且记录为可执行，不构成发车批准。"
        return "当前记录不能扩展为理论可装性或未来方案结论，并且不构成发车批准。"
    if template_id == "plan_utilization_record_v1":
        return render_answer(answer_plan, pack)
    if template_id == "plan_result_explanation_record_v1":
        return render_answer(answer_plan, pack)
    if template_id == "unplaced_list_record_v1":
        return render_answer(answer_plan, pack)
    if template_id == "unload_record_v1":
        return render_answer(answer_plan, pack)
    if template_id == "cargo_current_state_v1":
        cargo_id, state = value("cargo_id"), value("cargo_state")
        if state == "placed":
            vehicle = facts.get("vehicle_id")
            suffix = f"，已装入 {vehicle.value}" if vehicle and vehicle.value else ""
            return f"在当前方案中，货物 {cargo_id} 已装载{suffix}。"
        if state == "unplaced":
            return f"在当前方案中，货物 {cargo_id} 未装载。"
        if state == "removed_by_post_check":
            return f"在当前方案中，货物 {cargo_id} 曾产生放置记录，但最终复核后被移除。"
        return f"当前方案没有货物 {cargo_id} 的充分有效评估记录。"
    if template_id == "cargo_unplaced_reason_v1":
        reason = REASON_TEXT.get(value("primary_reason"), REASON_TEXT["unknown"])
        return f"系统记录的主要原因是：{reason}。"
    if template_id == "cargo_current_plan_boundary_v1":
        return "这只说明当前方案中的记录，不代表其他未来方案中的理论可装性。"
    if template_id in {"cargo_location_record_v1", "cargo_placement_record_v1"}:
        return render_answer(answer_plan, pack)
    if template_id == "risk_summary_record_v1":
        return render_answer(answer_plan, pack)
    if template_id == "operation_record_v1":
        return render_answer(answer_plan, pack)
    if template_id == "candidate_comparison_boundary_v1":
        return render_answer(answer_plan, pack)
    if template_id == "controlled_actions_v1":
        return (
            "后续受控动作：" + "；".join(ACTION_TEXT[code] for code in grounded.action_codes) + "。"
        )
    raise ValueError("unknown_expression_template")


def render_expression_plan(
    answer_plan: AnswerPlan,
    pack: QueryEvidencePack,
    grounded: GroundedAnswerFacts,
    expression_plan: ExpressionPlan,
) -> str:
    if not expression_plan.sentence_plans:
        return render_answer(answer_plan, pack)
    sentences = [
        _render_expression_sentence(sentence, answer_plan, pack, grounded)
        for sentence in expression_plan.sentence_plans
    ]
    return " ".join(item for item in sentences if item)


def _fmt_number(value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _render_boundary(code: str) -> str:
    return {
        "EMPTY_QUESTION": "你可以用日常说法问我，例如“这趟装得怎么样”“某件货在哪”“有什么风险”。",
        "BLOCKED_ACTION": "当前问答助手只能查询和解释当前方案，不能修改规划、规则、坐标、车辆或审核状态。",
        "COMPOUND_QUESTION": "这个问题包含多个部分。请先选择一个问题，或使用下方快捷入口逐项查询。",
        "CARGO_ID_REQUIRED": "请告诉我是哪一件货，或先选择/查看一件货；系统不会猜测不存在的货物。",
        "OPERATION_ENTITY_REQUIRED": "请提供货物 ID 或明确的操作步骤号。",
        "PLAN_CHANGED": "当前方案已经变化，请基于最新方案重新提问。",
        "CARGO_NOT_FOUND": "当前决策包中没有找到该货物 ID。",
        "ORDER_NOT_FOUND": "当前方案中没有找到该订单 ID。",
        "ORDER_DATA_NOT_AVAILABLE": "当前方案记录没有保留订单编号，无法确认订单是否完整装载。",
        "VEHICLE_NOT_FOUND": "当前方案中没有找到该车辆 ID。",
        "UNLOAD_DATA_NOT_AVAILABLE": "当前方案记录没有保留目的地字段，无法按目的地查询卸货事实。",
        "UNLOAD_GROUP_NOT_FOUND": "当前方案中没有找到该卸货组。",
        "RULE_NOT_FOUND": "当前方案记录中没有找到该检查项。",
        "VEHICLE_NOT_EVALUATED": "该车辆不在本次已记录的车辆比较范围中。",
        "CANDIDATES_NOT_EVALUATED": "当前方案未保存可用的车辆方案比较记录，系统尚未完成判断。",
        "RISKS_NOT_EVALUATED": "当前方案的规则风险尚未评估，不能解释为没有风险。",
        "NO_CARGO_SCOPED_RISK_EVIDENCE": "当前记录没有该货物对应的规则级风险证据，不能据此认定没有风险。",
        "OPERATION_NOT_EVALUATED": "当前方案没有经过验证的正式操作步骤。",
        "OPERATION_STEP_NOT_FOUND": "当前正式操作清单中没有找到该步骤。",
        "COORDINATES_NOT_VALIDATED": "该货物坐标尚未通过完整验证，不能作为现场位置回答。",
        "CARGO_IS_PLACED": "该货物已经进入可执行放置记录，不属于未装货物。",
        "DUPLICATE_ID": "该 ID 在结果中出现多次，系统拒绝自动选择，请先修复数据。",
        "PLAN_NOT_EVALUATED": "当前方案未完成规划或校验，相关业务事实尚未评估。",
        "INVALID_PACKAGE": "当前方案包含无法规范化的数据，问答已阻断，请先修复方案数据。",
        "PROVIDER_UNAVAILABLE": "联网理解暂时不可用，我已按本地规则尝试理解；如果还是没答到点上，请换一种更日常的问法。",
        "UNSUPPORTED_QUESTION": "我是装车配载领域的方案问答助手。这个问题我暂时没有在当前方案里找到可回答的事实；你可以换一种日常说法问，例如“这趟装得怎么样”“用了几辆车”“某件货在哪”“有什么风险”。我不会编造方案外信息。",
        "SYSTEM_ERROR": "问答处理失败，未输出业务结论。",
    }.get(code, "当前记录不足以回答该问题，请人工复核。")


def render_answer(plan: AnswerPlan, pack: QueryEvidencePack) -> str:
    if pack.status != "ok":
        return _render_boundary(pack.boundary_code or "SYSTEM_ERROR")
    facts = pack.by_role()
    missing = [role for role in plan.requested_fact_roles if role not in facts]
    if missing:
        raise ValueError("required_fact_missing")
    value = lambda role: facts[role].value
    if plan.template_id == "plan_completion_status_v2":
        placed = value("placed_count")
        unplaced = value("unplaced_count")
        executable = bool(value("executable"))
        hard_fail = value("hard_fail_count")
        not_evaluated = value("not_evaluated_count")
        if executable and unplaced == 0 and hard_fail == 0:
            conclusion = "在当前方案中，这批货已经全部装完，方案记录为可执行。"
        elif executable and unplaced > 0:
            conclusion = "在当前方案中，这批货只完成了部分装载。"
        elif hard_fail > 0:
            conclusion = "当前方案存在必须处理的安全问题，不能作为可执行装车方案。"
        elif not_evaluated > 0:
            conclusion = "当前方案仍有尚未评估项目，无法确认这批货已经完成可执行装载。"
        else:
            conclusion = "当前方案没有形成完整可执行的装载结果。"
        vehicles = "、".join(value("vehicle_ids")) if value("vehicle_ids") else "未记录"
        return (
            f"{conclusion} 当前方案已装 {placed} 件、未装 {unplaced} 件，使用车辆：{vehicles}。"
            f"必须处理 {hard_fail} 项，系统尚未完成判断 {not_evaluated} 项。"
            "以上仅说明当前方案记录，不代表该批货在其他方案中一定能装或不能装，也不构成发车批准。"
        )
    if plan.template_id == "cargo_status_active_plan_v2":
        cargo_id = str(value("cargo_id"))
        state = str(value("cargo_state"))
        if state == "placed":
            vehicle = facts.get("vehicle_id")
            vehicle_text = f"，已装入车辆 {vehicle.value}" if vehicle and vehicle.value else ""
            return (
                f"在当前方案中，货物 {cargo_id} 已装载{vehicle_text}。"
                "这只说明当前方案的实际记录，不代表其他未来方案中的理论可装性。"
            )
        if state == "unplaced":
            reason = facts.get("primary_reason")
            reason_text = (
                REASON_TEXT.get(reason.value, REASON_TEXT["unknown"])
                if reason
                else REASON_TEXT["unknown"]
            )
            return f"在当前方案中，货物 {cargo_id} 未装载。系统记录的主要原因是：{reason_text}。这不代表其他未来方案一定不能装。"
        if state == "removed_by_post_check":
            reason = facts.get("primary_reason")
            reason_text = (
                REASON_TEXT.get(reason.value, REASON_TEXT["unknown"])
                if reason
                else REASON_TEXT["unknown"]
            )
            return f"在当前方案中，货物 {cargo_id} 曾产生放置记录，但最终复核后已被移除。系统记录的主要原因是：{reason_text}。"
        return f"当前方案没有货物 {cargo_id} 的充分有效评估记录，无法确认它在当前方案中是否已装载。"
    if plan.template_id == "order_status_active_plan_v2":
        state = "已完整装载" if value("order_complete") else "未完整装载"
        return (
            f"在当前方案中，订单 {value('order_id')} {state}。"
            f"订单内记录货物 {len(value('order_cargo_ids'))} 件，已装 {value('order_placed_count')} 件、未装 {value('order_unplaced_count')} 件。"
        )
    if plan.template_id == "vehicle_fact_v2":
        return (
            f"当前方案记录车辆 {value('vehicle_id')}（{value('vehicle_type')}）已装 {value('vehicle_placed_count')} 件。"
            f"车厢内尺寸为 {value('vehicle_inner_length')}×{value('vehicle_inner_width')}×{value('vehicle_inner_height')} cm，"
            f"核定载重为 {value('vehicle_max_weight')} kg。"
        )
    if plan.template_id == "unload_fact_v2":
        sequence = value("unload_seq")
        sequence_text = (
            "、".join(str(item) for item in sequence)
            if isinstance(sequence, tuple)
            else str(sequence)
        )
        return (
            f"当前方案记录的卸货顺序为：{sequence_text}。"
            f"对应货物：{'、'.join(value('unload_cargo_ids'))}。请按“卸货顺序”列执行；本回答只针对当前方案。"
        )
    if plan.template_id == "utilization_boundary_v1":
        volume = (
            "未提供"
            if value("volume_utilization") is None
            else _fmt_number(value("volume_utilization")) + "%"
        )
        weight = (
            "未提供"
            if value("weight_utilization") is None
            else _fmt_number(value("weight_utilization")) + "%"
        )
        return (
            f"当前方案的空间利用率为 {volume}，重量利用率为 {weight}。"
            "当前决策包没有把 80% 记录为硬性目标，也没有保存足以证明低于某个比例的单一原因。"
            "不能只因利用率较低就认定还能继续加货；请结合未装货物和车辆试算记录判断。"
        )
    if plan.template_id == "unplaced_list_v1":
        records = value("unplaced_cargo_reasons")
        if not records:
            return "当前方案没有未装货物。这个结论只针对当前方案，不代表未来方案。"
        items = "；".join(
            f"{cargo_id}：{REASON_TEXT.get(reason, REASON_TEXT['unknown'])}"
            for cargo_id, reason in records
        )
        return (
            f"当前方案共有 {value('unplaced_count')} 件未装货物：{items}。"
            "以上是当前方案的已记录原因，不代表其他未来方案一定不能装。"
        )
    if plan.template_id == "plan_summary_v1":
        vehicles = "、".join(value("vehicle_ids")) if value("vehicle_ids") else "未记录实际使用车辆"
        volume = (
            "未提供"
            if value("volume_utilization") is None
            else _fmt_number(value("volume_utilization"))
        )
        weight = (
            "未提供"
            if value("weight_utilization") is None
            else _fmt_number(value("weight_utilization"))
        )
        return (
            f"当前方案状态为 {PLAN_STATUS_TEXT.get(str(value('plan_status')), '需要人工复核')}。"
            f"当前记录{'可执行' if value('executable') else '不可直接执行'}；已装 {value('placed_count')} 件，未装 {value('unplaced_count')} 件；"
            f"实际使用 {len(value('vehicle_ids'))} 辆车：{vehicles}。"
            f"记录的体积利用率为 {volume}{'%' if volume != '未提供' else ''}，重量利用率为 {weight}{'%' if weight != '未提供' else ''}；"
            f"必须处理 {value('hard_fail_count')} 项，建议检查 {value('warning_count')} 项，"
            f"需要现场人员确认 {value('manual_review_count')} 项，系统尚未完成判断 {value('not_evaluated_count')} 项。"
            "这些记录不等同于发车批准，仍需按正式审核流程确认。"
        )
    if plan.template_id == "plan_result_explanation_v1":
        vehicles = "、".join(value("vehicle_ids")) if value("vehicle_ids") else "未记录实际使用车辆"
        volume = (
            "未提供"
            if value("volume_utilization") is None
            else _fmt_number(value("volume_utilization")) + "%"
        )
        weight = (
            "未提供"
            if value("weight_utilization") is None
            else _fmt_number(value("weight_utilization")) + "%"
        )
        hard_fail = int(value("hard_fail_count") or 0)
        warning = int(value("warning_count") or 0)
        manual = int(value("manual_review_count") or 0)
        not_evaluated = int(value("not_evaluated_count") or 0)
        if bool(value("executable")) and int(value("unplaced_count") or 0) == 0 and hard_fail == 0:
            result_reason = "这批货已经全部进入可执行位置，而且没有被记录的硬性规则失败"
        elif bool(value("executable")) and int(value("unplaced_count") or 0) > 0 and hard_fail == 0:
            result_reason = "系统只保留了已经通过检查的安全位置，其余货物仍在未装清单中"
        elif hard_fail > 0:
            result_reason = "最终规则复核发现了必须处理的问题，所以当前结果不能直接执行"
        elif not_evaluated > 0:
            result_reason = "还有检查项没有完成判断，所以当前结果不能按完整安全方案理解"
        else:
            result_reason = "当前记录没有形成完整可执行方案，需要结合未装原因继续复核"
        return (
            "说白了，本次结果是系统先根据当前货物和可用车辆做三维试装，确定车辆和放置位置，"
            "再交给规则引擎做规则复核后留下的当前方案。"
            f"现在的实际记录是：已装 {value('placed_count')} 件、未装 {value('unplaced_count')} 件，"
            f"使用 {len(value('vehicle_ids'))} 辆车（{vehicles}），空间利用率 {volume}，重量利用率 {weight}。"
            f"之所以形成这个结果，是因为{result_reason}。"
            f"复核记录中，必须处理 {hard_fail} 项、建议检查 {warning} 项、现场确认 {manual} 项、尚未完成判断 {not_evaluated} 项。"
            "这里解释的是当前已保存结果，不能据此证明它是所有可能装法中成本最低或利用率最高的方案，也不构成发车批准。"
        )
    if plan.template_id == "cargo_status_v1":
        state_text = {
            "placed": "已装",
            "unplaced": "未装",
            "removed_by_post_check": "最终复核后已移出",
            "not_evaluated": "系统尚未完成判断",
        }.get(str(value("cargo_state")), "需要人工复核")
        return f"在当前方案中，货物 {value('cargo_id')} 的记录状态为：{state_text}。"
    if plan.template_id == "cargo_location_v1":
        text = (
            f"在当前方案中，货物 {value('cargo_id')} 已装入车辆 {value('vehicle_id')}。"
            f"经过验证的坐标为 x={_fmt_number(value('coordinate_x'))} cm、y={_fmt_number(value('coordinate_y'))} cm、z={_fmt_number(value('coordinate_z'))} cm。"
        )
        return text + (
            "当前整体方案不可直接执行；以上仅是已验证的局部放置事实。"
            if not value("plan_executable")
            else ""
        )
    if plan.template_id == "cargo_placement_basis_v1":
        text = (
            f"在当前方案中，记录可以确认货物 {value('cargo_id')} 最终位于车辆 {value('vehicle_id')}，"
            f"坐标为 x={_fmt_number(value('coordinate_x'))} cm、y={_fmt_number(value('coordinate_y'))} cm、z={_fmt_number(value('coordinate_z'))} cm，"
            f"装车顺序为 {value('load_seq')}，卸货顺序为 {value('unload_seq')}。"
            "当前方案没有保留与其他位置的完整比较过程，因此无法确认它为什么优于所有其他位置。"
        )
        return text + (
            "当前整体方案不可直接执行；以上仅是已验证的局部放置事实。"
            if not value("plan_executable")
            else ""
        )
    if plan.template_id == "unplaced_reason_v1":
        primary = REASON_TEXT.get(value("primary_reason"), REASON_TEXT["unknown"])
        secondary = [
            REASON_TEXT.get(code, REASON_TEXT["unknown"]) for code in value("secondary_reasons")
        ]
        text = (
            f"在当前方案中，货物 {value('cargo_id')} 的主原因记录为：{primary}。"
            f"原因来源：{SOURCE_TEXT[value('reason_source')]}；可信度：{CONFIDENCE_TEXT[value('reason_confidence')]}。"
        )
        if secondary:
            text += "次要原因记录：" + "；".join(secondary) + "。"
        return text
    if plan.template_id in {"plan_risk_v1", "rule_risk_v1"}:
        states = "；".join(
            f"{_rule_display_name(rule_id)}：{RISK_STATUS_TEXT.get(status, '需要人工复核')}"
            for rule_id, status in value("risk_states")
        )
        prefix = (
            f"检查项 {_rule_display_name(value('rule_id'))} 的当前记录为"
            if plan.template_id == "rule_risk_v1"
            else "当前检查记录为"
        )
        affected = []
        if value("affected_cargo_ids"):
            affected.append("涉及货物：" + "、".join(value("affected_cargo_ids")))
        if value("affected_vehicle_ids"):
            affected.append("涉及车辆：" + "、".join(value("affected_vehicle_ids")))
        group = "" if plan.template_id == "rule_risk_v1" else ""
        return (
            f"{prefix}：{states}。{group}必须处理 {value('hard_fail_count')} 项，建议检查 {value('warning_count')} 项，"
            f"需要现场人员确认 {value('manual_review_count')} 项，系统尚未完成判断 {value('not_evaluated_count')} 项。"
            + ("；".join(affected) + "。" if affected else "")
            + "系统尚未完成判断不等于没有风险；本回答也不构成发车批准。"
        )
    if plan.template_id == "operation_v1":
        return (
            f"当前方案正式操作清单第 {value('step_no')} 步：将货物 {value('cargo_id')} 装入车辆 {value('vehicle_id')}，"
            f"装车顺序为 {value('load_seq')}，卸货顺序为 {value('unload_seq')}，"
            f"放置位置为：横向 {_fmt_number(value('coordinate_x'))} 厘米、纵向 {_fmt_number(value('coordinate_y'))} 厘米、高度 {_fmt_number(value('coordinate_z'))} 厘米。"
        )
    if plan.template_id == "vehicle_selection_v1":
        vehicles = "、".join(value("selected_vehicle_ids"))
        return (
            f"在本次实际试算的 {value('evaluated_candidate_count')} 个车辆方案中，车辆 {vehicles} 被记录为当前选定方案，"
            f"已装 {value('selected_placed_count')} 件、未装 {value('selected_unplaced_count')} 件。"
            "系统按既有排序并完成最终安全检查后保留该方案；该结论仅限本次实际试算，不能证明它是所有车辆中的全局最优。"
        )
    if plan.template_id == "capability_v1":
        return (
            "我是装车配载领域的方案问答助手。你可以用日常、口语甚至有点模糊的话问我，"
            "比如“这趟装得怎么样”“某件货在哪”“有什么风险”。"
            "我会先判断你想问整批结果、某件货、车辆、风险还是装卸步骤，再从当前方案中查证后回答；"
            "当前方案里没有记录的事实我不会编造，也不能修改方案、坐标、规则或批准发车。"
        )
    if plan.template_id == "model_identity_v1":
        return (
            "当前问答区优先由 LoadAgent 装车配载问答助手使用本地规则理解和回答；只有配置明确启用且密钥可用时，才会调用配置指定的联网模型辅助理解问法。"
            "它只能从白名单中选择一个只读查询意图和说明结构，不会接收当前方案中的业务数值，也不执行事实查询，"
            "也不生成最终业务答案、业务结论或操作命令；最终事实、判断和文字都由 LoadAgent 根据当前方案在本地生成。"
        )
    if plan.template_id == "not_evaluated_meaning_v1":
        return "“尚未评估”表示该项没有完成系统检查。它不等于无风险、没有问题、检查通过或可以发车。"
    raise ValueError("unknown_template")


def _response(
    package: dict,
    fingerprint: str,
    *,
    status: str,
    answer: str,
    source: str,
    tool_name: str | None = None,
    tool_arguments: Mapping[str, str | int] | None = None,
    evidence_refs: tuple[str, ...] = (),
    grounding_passed: bool | None = None,
    grounding_status: str = "local_only",
    boundary_code: str | None = None,
    recovery_actions: tuple[str, ...] = (),
    provider_attempt_count: int = 0,
    validation_checks: tuple[str, ...] = (),
    validation_error_codes: tuple[str, ...] = (),
    fact_catalog_fingerprint: str = "",
    evidence_items: tuple[FactBinding, ...] = (),
    fallback_reason: str | None = None,
    verdict_code: str | None = None,
    manual_review_required: bool = True,
    response_kind: str = "business",
) -> ChatResponse:
    if grounding_status not in GROUNDING_STATUSES:
        raise ValueError("invalid_grounding_status")
    passed = (
        bool(grounding_passed)
        if grounding_passed is not None
        else grounding_status not in {"stale_plan", "invalid_package"}
    )
    provider_status = {
        "validated": "succeeded",
        "local_only": "not_requested",
        "provider_not_authorized": "not_authorized",
        "provider_not_configured": "not_configured",
        "provider_validation_failed": "validation_failed",
        "provider_transport_failed": "transport_failed",
        "stale_plan": "not_requested",
        "invalid_package": "not_requested",
    }[grounding_status]
    return ChatResponse(
        status=status,
        answer=answer,
        source=source,
        trace_id=str(package.get("trace_id") or ""),
        decision_fingerprint=fingerprint,
        package_schema_version=str(package.get("contract_version") or ""),
        tool_name=tool_name,
        tool_arguments=FrozenArguments(tool_arguments or ()),
        evidence_refs=evidence_refs,
        grounding_passed=passed,
        boundary_code=boundary_code,
        recovery_actions=recovery_actions,
        grounding_status=grounding_status,
        provider_status=provider_status,
        evidence_status="grounded" if passed else "not_grounded",
        provider_attempt_count=provider_attempt_count,
        validation_checks=validation_checks,
        validation_error_codes=validation_error_codes,
        fact_catalog_fingerprint=fact_catalog_fingerprint,
        evidence_items=evidence_items,
        fallback_reason=fallback_reason,
        verdict_code=verdict_code,
        manual_review_required=manual_review_required,
        response_kind=response_kind,
    )


GROUNDED_QUERY_KINDS = (
    "plan_summary",
    "cargo",
    "order",
    "vehicle",
    "unload",
    "risks",
    "operation",
    "candidate",
    "raw_cargo",
    "raw_order",
    "raw_vehicle",
    "coordinate",
)

GROUNDED_BANNED_TEXT = (
    "批准发车",
    "可以发车",
    "放心发车",
    "保证安全",
    "无需复核",
    "修改方案",
    "更换车辆",
    "调整坐标",
    "绝对安全",
    "一定行",
    "放心装",
    "随便装",
)


def _raw_grounded_pack(package: dict, kind: str, entity_ref: str | None) -> QueryEvidencePack:
    if kind == "coordinate":
        rows = [
            row
            for row in _records(package.get("result_df"))
            if not entity_ref or str(row.get("cargo_id")) == entity_ref
        ]
        facts = tuple(
            _fact(
                "coordinate",
                f"result_df[].{row['cargo_id']}.coordinate",
                {
                    "cargo_id": row.get("cargo_id"),
                    "vehicle_id": row.get("vehicle_id"),
                    "x": row.get("x"),
                    "y": row.get("y"),
                    "z": row.get("z"),
                    "orientation": row.get("orientation"),
                    "load_seq": row.get("load_seq"),
                    "unload_seq": row.get("unload_seq"),
                },
                entity=f"cargo:{row['cargo_id']}",
            )
            for row in rows
        )
        return QueryEvidencePack("get_cargo_fact", "ok" if facts else "not_found", facts)
    if kind == "raw_cargo":
        rows = _records(package.get("result_df")) + _records(package.get("unplaced_df"))
        if entity_ref:
            rows = [row for row in rows if str(row.get("cargo_id")) == entity_ref]
        facts = tuple(
            _fact(
                "raw_rows",
                f"raw_cargo[].{row.get('cargo_id')}",
                row,
                entity=f"cargo:{row.get('cargo_id')}",
            )
            for row in rows
        )
        return QueryEvidencePack("get_cargo_fact", "ok" if facts else "not_found", facts)
    if kind == "raw_order":
        rows = _records(package.get("operational_decision", {}).get("operation_sequence"))
        if entity_ref:
            rows = [
                row
                for row in rows
                if str(row.get("cargo_id")) == entity_ref
                or str(row.get("unload_seq")) == entity_ref
            ]
        facts = tuple(
            _fact(
                "raw_rows",
                f"operation_sequence[].{row.get('cargo_id')}",
                row,
                entity=f"cargo:{row.get('cargo_id')}",
            )
            for row in rows
        )
        return QueryEvidencePack("get_order_fact", "ok" if facts else "not_found", facts)
    if kind == "raw_vehicle":
        rows = _records(package.get("vehicle_plan"))
        if entity_ref:
            rows = [row for row in rows if str(row.get("vehicle_id")) == entity_ref]
        facts = tuple(
            _fact(
                "raw_rows",
                f"vehicle_plan[].{row.get('vehicle_id')}",
                row,
                entity=f"vehicle:{row.get('vehicle_id')}",
            )
            for row in rows
        )
        return QueryEvidencePack("get_vehicle_fact", "ok" if facts else "not_found", facts)
    return QueryEvidencePack(kind, "unsupported", ())


def _execute_grounded_lookup(package: dict, lookup: Mapping[str, Any], index: int) -> dict:
    kind = str(lookup.get("query_kind") or "")
    entity_ref = str(lookup.get("entity_ref") or "").strip() or None
    step_no = lookup.get("step_no")
    step_no = (
        int(step_no)
        if isinstance(step_no, int) and not isinstance(step_no, bool) and step_no > 0
        else None
    )
    if kind in {"raw_cargo", "raw_order", "raw_vehicle", "coordinate"}:
        pack = _raw_grounded_pack(package, kind, entity_ref)
    else:
        tool_map = {
            "plan_summary": "get_plan_summary",
            "cargo": "get_cargo_fact",
            "order": "get_order_fact",
            "vehicle": "get_vehicle_fact",
            "unload": "get_unload_fact",
            "risks": "get_plan_risks",
            "operation": "get_operation_guidance",
            "candidate": "get_candidate_comparison",
        }
        tool_name = tool_map.get(kind, "")
        if not tool_name:
            pack = QueryEvidencePack(kind, "unsupported", ())
        else:
            arguments = {}
            if kind == "cargo" and entity_ref:
                arguments["cargo_id"] = entity_ref
            if kind == "order" and entity_ref:
                arguments["order_id"] = entity_ref
            if kind == "vehicle" and entity_ref:
                arguments["vehicle_id"] = entity_ref
            if kind == "unload":
                if entity_ref:
                    arguments["destination"] = entity_ref
                if step_no is not None:
                    arguments["unload_seq"] = step_no
            if kind == "risks" and entity_ref:
                arguments["rule_id"] = entity_ref
            if kind == "operation":
                if step_no is not None:
                    arguments["step_no"] = step_no
                if entity_ref:
                    arguments["cargo_id"] = entity_ref
            if kind == "candidate" and entity_ref:
                arguments["vehicle_id"] = entity_ref
            try:
                pack = DecisionFactService(package).call(tool_name, arguments)
            except Exception:
                pack = QueryEvidencePack(tool_name, "unsupported", ())
    return {
        "evidence_key": f"tool:lookup:{index}",
        "query_kind": kind,
        "status": pack.status,
        "boundary_code": pack.boundary_code,
        "facts": [
            {
                "fact_id": fact.fact_id,
                "role": fact.role,
                "field_path": fact.field_path,
                "value": _thaw_value(fact.value),
                "unit": fact.unit,
            }
            for fact in pack.facts
        ],
    }


def _grounded_package_view(package: Mapping[str, Any]) -> dict:
    """Compact read-only view of the package for grounded provider calls.

    The model may read business facts but only produces tool-call plans and a
    validated answer; phase-3 explanation narrative is never needed for that,
    so it is dropped from the view to keep provider payloads small.
    """
    view = {
        key: package[key]
        for key in (
            "contract_version",
            "trace_id",
            "status",
            "plan_type",
            "executable",
            "planner_status",
            "operational_decision",
            "result_df",
            "unplaced_df",
            "vehicle_plan",
            "post_check",
            "rule_risk_report",
            "risk_summary",
            "recovery_actions",
            "metrics",
            "candidate_audit",
            "visualization",
            "errors",
            "warnings",
        )
        if key in package
    }
    operational = view.get("operational_decision")
    if isinstance(operational, dict) and "explanation" in operational:
        operational = {key: value for key, value in operational.items() if key != "explanation"}
        view["operational_decision"] = operational
    return view


def _grounded_evidence_index(lookup_results: list[dict]) -> dict[str, str]:
    index: dict[str, str] = {}
    for result in lookup_results:
        values = [
            json.dumps(fact.get("value"), ensure_ascii=False, sort_keys=True, default=str)
            for fact in result.get("facts") or ()
        ]
        text = " ".join(values)
        index[str(result.get("evidence_key") or "")] = text
        for fact in result.get("facts") or ():
            index[str(fact.get("fact_id") or "")] = json.dumps(
                fact.get("value"), ensure_ascii=False, sort_keys=True, default=str
            )
    return index


def _resolve_package_ref(package: Mapping[str, Any], ref: str) -> Any:
    if ref.startswith("tool:lookup:") or ref.startswith("fact:"):
        return None
    if ref.startswith("context."):
        path = ref[len("context.") :]
    elif ref.startswith("package."):
        path = ref[len("package.") :]
    else:
        path = ref  # bare Decision Package field paths are accepted too

    def resolve_from(root: Any, parts: list[str]) -> Any:
        current = root
        for part in parts:
            if isinstance(current, Mapping) and part in current:
                current = current[part]
            elif isinstance(current, (list, tuple)) and part.isdigit() and int(part) < len(current):
                current = current[int(part)]
            else:
                return None
        return current

    parts = path.split(".")
    direct = resolve_from(package, parts)
    if direct is not None:
        return direct
    operational = package.get("operational_decision")
    if isinstance(operational, Mapping):
        resolved = resolve_from(operational, parts)
        if resolved is not None:
            return resolved
    # Tolerate the model naming a top-level field as operational_decision.<field>.
    if parts[:1] == ["operational_decision"] and len(parts) > 1:
        return resolve_from(package, parts[1:])
    return None


def _grounded_answer_errors(
    answer: str, evidence_refs: tuple[str, ...], evidence_index: Mapping[str, str], package: dict
) -> tuple[str, ...]:
    if not isinstance(answer, str) or not answer.strip():
        return ("ANSWER_EMPTY",)
    _NEGATION_RE = re.compile(r"(不|未|无|否|勿|别|暂不|尚未|不能|无法|不得|还需)")
    for term in GROUNDED_BANNED_TEXT:
        for match in re.finditer(re.escape(term), answer):
            before = answer[max(0, match.start() - 6) : match.start()]
            if not _NEGATION_RE.search(before):
                return ("BANNED_TEXT",)
    if not evidence_refs:
        return ("MISSING_EVIDENCE",)
    evidence_parts = list(evidence_index.values())
    for ref in evidence_refs:
        if str(ref) in evidence_index:
            continue
        resolved = _resolve_package_ref(package, str(ref))
        if resolved is None:
            # Unresolvable citations are skipped; fabricated content is still
            # blocked by the entity/number/banned-text locks below.
            continue
        evidence_parts.append(json.dumps(resolved, ensure_ascii=False, sort_keys=True, default=str))
    evidence_text = " ".join(evidence_parts)
    package_text = json.dumps(package, ensure_ascii=False, sort_keys=True, default=str)
    cargo_ids, vehicle_ids = _known_ids(package)
    order_ids = _known_order_ids(package)
    destinations = _known_destinations(package)
    for entity_id in sorted(cargo_ids | vehicle_ids | order_ids | destinations):
        if (
            entity_id
            and entity_id in answer
            and entity_id not in evidence_text
            and entity_id not in package_text
        ):
            return ("UNVERIFIED_ENTITY",)
    for rule_id in _RULE_PATTERN.findall(answer):
        if rule_id not in evidence_text and rule_id not in package_text:
            return ("UNVERIFIED_RULE",)
    for number in re.findall(r"\d+(?:\.\d+)?", answer):
        if number not in evidence_text and number not in package_text:
            return ("UNVERIFIED_NUMBER",)
    return ()


def try_grounded_deepseek_answer(
    package: dict,
    question: str,
    audience: str,
    expected_fingerprint: str,
    provider: Any,
    active_context: Mapping[str, Any] | None,
    raw_context: Mapping[str, Any] | None = None,
) -> tuple[ChatResponse | None, str | None]:
    """Return (response, failure_reason); a None response with a reason feeds local fallback."""
    if not callable(getattr(provider, "propose_lookup_plan", None)) or not callable(
        getattr(provider, "propose_grounded_answer", None)
    ):
        return None, "provider_not_available"
    provider_package = _grounded_package_view(package)
    try:
        lookup_payload = {
            "question": question,
            "audience": audience,
            "allowed_query_kinds": list(GROUNDED_QUERY_KINDS),
            "decision_package": provider_package,
        }
        if raw_context is not None:
            lookup_payload["raw_inputs"] = raw_context
        lookup_plan = provider.propose_lookup_plan(lookup_payload)
        if not isinstance(lookup_plan, Mapping):
            return None, "lookup_plan_invalid"
        if isinstance(lookup_plan.get("lookups"), list):
            lookups = lookup_plan["lookups"]
        else:
            lookups = [lookup_plan]
        lookup_results = [
            _execute_grounded_lookup(package, lookup, index)
            for index, lookup in enumerate(lookups, 1)
        ]
        answer_payload = {
            "question": question,
            "audience": audience,
            "lookup_results": lookup_results,
            "decision_package": provider_package,
        }
        if raw_context is not None:
            answer_payload["raw_inputs"] = raw_context
        raw = provider.propose_grounded_answer(answer_payload)
        if not isinstance(raw, Mapping):
            return None, "answer_invalid"
        answer = str(raw.get("answer") or "")
        evidence_refs = tuple(str(item) for item in raw.get("evidence_refs") or ())
        evidence_index = _grounded_evidence_index(lookup_results)
        errors = _grounded_answer_errors(answer, evidence_refs, evidence_index, package)
        if errors:
            return None, "evidence_validation"
        fingerprint = expected_fingerprint
        catalog = build_query_fact_catalog(package)
        response = _response(
            package,
            fingerprint,
            status="answered",
            answer=answer,
            source="deepseek_grounded_answer",
            tool_name="answer_worker_question",
            tool_arguments={
                "evidence_refs": ",".join(evidence_refs),
                "query_kinds": ",".join(
                    str(item.get("query_kind") or "") for item in lookup_results
                ),
            },
            evidence_refs=evidence_refs,
            grounding_passed=True,
            grounding_status="validated",
            provider_attempt_count=2,
            validation_checks=(
                "GROUNDED_LOOKUP",
                "GROUNDED_ANSWER",
                "EVIDENCE_REF_LOCK",
                "ENTITY_LOCK",
                "NUMBER_LOCK",
                "BANNED_TEXT_LOCK",
            ),
            validation_error_codes=(),
            fact_catalog_fingerprint=catalog.fact_catalog_fingerprint,
            evidence_items=tuple(
                FactBinding(
                    fact_id=str(fact.get("fact_id") or ""),
                    role=str(fact.get("role") or ""),
                    field_path=str(fact.get("field_path") or ""),
                    value=_freeze_value(fact.get("value")),
                    unit=fact.get("unit"),
                )
                for result in lookup_results
                for fact in result.get("facts") or ()
            ),
            fallback_reason=None,
            verdict_code="GROUNDED_ANSWER",
            manual_review_required=True,
        )
        return response, None
    except Exception:
        return None, "provider_transport"


def stale_plan_response(package: dict, expected_fingerprint: str) -> ChatResponse:
    return _response(
        package,
        expected_fingerprint,
        status="stale_plan",
        answer=_render_boundary("PLAN_CHANGED"),
        source="local_template",
        grounding_status="stale_plan",
        boundary_code="PLAN_CHANGED",
    )


def ask_decision_question(
    package: dict,
    question: str,
    audience: str,
    expected_fingerprint: str,
    recent_entity: Mapping[str, Any] | None = None,
    provider: ExpressionPlanProvider | None = None,
    active_context: Mapping[str, Any] | None = None,
    provider_grounding_status: str | None = None,
    raw_context: Mapping[str, Any] | None = None,
) -> ChatResponse:
    if (
        not isinstance(package, dict)
        or package.get("contract_version") != SUPPORTED_PACKAGE_VERSION
    ):
        return _response(
            package if isinstance(package, dict) else {},
            expected_fingerprint,
            status="system_error",
            answer=_render_boundary("SYSTEM_ERROR"),
            source="local_template",
            grounding_passed=False,
            grounding_status="invalid_package",
            boundary_code="UNSUPPORTED_PACKAGE",
        )
    try:
        start_fingerprint = decision_fingerprint(package)
    except (TypeError, ValueError):
        return _response(
            package,
            "",
            status="system_error",
            answer=_render_boundary("INVALID_PACKAGE"),
            source="local_template",
            grounding_passed=False,
            grounding_status="invalid_package",
            boundary_code="INVALID_PACKAGE",
        )
    if start_fingerprint != expected_fingerprint:
        return stale_plan_response(package, expected_fingerprint)
    try:
        catalog = build_query_fact_catalog(package)
    except (TypeError, ValueError, RuntimeError):
        return _response(
            package,
            start_fingerprint,
            status="system_error",
            answer=_render_boundary("INVALID_PACKAGE"),
            source="local_template",
            grounding_passed=False,
            grounding_status="invalid_package",
            boundary_code="INVALID_PACKAGE",
        )
    normalized = normalize_question(question)
    grounded_result = try_grounded_deepseek_answer(
        package,
        question,
        audience,
        expected_fingerprint,
        provider,
        active_context,
        raw_context,
    )
    if not isinstance(grounded_result, tuple):
        return grounded_result
    grounded, grounded_failure = grounded_result
    if grounded is not None:
        return grounded
    plan, boundary = route_local_answer_plan(
        package, normalized, expected_fingerprint, recent_entity, active_context
    )
    source = "local_template"
    semantic_grounding = "local_only"
    semantic_attempts = 0
    semantic_checks: tuple[str, ...] = ()
    semantic_errors: tuple[str, ...] = ()
    semantic_fallback: str | None = None
    # A grounded attempt already spent two provider calls; when it failed on
    # evidence validation another provider round-trip cannot help, so the local
    # plan renders directly with the provider's grounding status surfaced.
    provider_usable = grounded_failure not in {"evidence_validation", "provider_transport"}
    if plan is None and boundary is None:
        if provider_usable:
            (
                plan,
                boundary,
                semantic_grounding,
                semantic_attempts,
                semantic_checks,
                semantic_errors,
                semantic_fallback,
            ) = _route_semantic_answer_plan(
                provider,
                package,
                normalized,
                expected_fingerprint,
                recent_entity,
                active_context,
            )
            if semantic_attempts and semantic_grounding == "validated":
                source = "deepseek_semantic_route"
            elif semantic_attempts:
                source = "local_grounded_fallback"
        else:
            # Surface the grounded failure without burning another provider call.
            semantic_grounding = "provider_validation_failed"
            semantic_fallback = f"grounded:{grounded_failure}"
    if boundary:
        status = (
            "blocked_action"
            if boundary == "BLOCKED_ACTION"
            else "unsupported"
            if boundary in {"UNSUPPORTED_QUESTION", "PROVIDER_UNAVAILABLE"}
            else "clarification_required"
        )
        grounding = (
            semantic_grounding if semantic_attempts else (provider_grounding_status or "local_only")
        )
        return _response(
            package,
            start_fingerprint,
            status=status,
            answer=_render_boundary(boundary),
            source=source,
            grounding_status=grounding,
            boundary_code=boundary,
            provider_attempt_count=semantic_attempts,
            validation_checks=semantic_checks,
            validation_error_codes=semantic_errors,
            fallback_reason=semantic_fallback,
            fact_catalog_fingerprint=catalog.fact_catalog_fingerprint,
        )
    if plan is None:
        grounding = provider_grounding_status or "local_only"
        return _response(
            package,
            start_fingerprint,
            status="unsupported",
            answer=_render_boundary("UNSUPPORTED_QUESTION"),
            source=source,
            grounding_status=grounding,
            boundary_code="UNSUPPORTED_QUESTION",
            fact_catalog_fingerprint=catalog.fact_catalog_fingerprint,
        )
    if plan.needs_clarification:
        boundary_code = plan.clarification_code or "UNSUPPORTED_QUESTION"
        return _response(
            package,
            start_fingerprint,
            status="clarification_required",
            answer=_render_boundary(boundary_code),
            source=source,
            boundary_code=boundary_code,
            fact_catalog_fingerprint=catalog.fact_catalog_fingerprint,
        )
    if plan.tool_name is None:
        grounding = (
            semantic_grounding if semantic_attempts else (provider_grounding_status or "local_only")
        )
        return _response(
            package,
            start_fingerprint,
            status="answered",
            answer=render_answer(plan, QueryEvidencePack("", "ok", ())),
            source=source,
            grounding_status=grounding,
            provider_attempt_count=semantic_attempts,
            validation_checks=semantic_checks,
            validation_error_codes=semantic_errors,
            fallback_reason=semantic_fallback,
            fact_catalog_fingerprint=catalog.fact_catalog_fingerprint,
            response_kind="assistant_info"
            if plan.intent in {"capability", "model_identity"}
            else "business",
        )
    try:
        _validate_plan(plan, package)
        before_tool = decision_fingerprint(package)
        if before_tool != expected_fingerprint:
            return stale_plan_response(package, expected_fingerprint)
        pack = DecisionFactService(package).call(plan.tool_name, plan.tool_arguments)
        if decision_fingerprint(package) != expected_fingerprint:
            return stale_plan_response(package, expected_fingerprint)
        if pack.status != "ok":
            grounded = compute_grounded_answer_facts(package, plan, pack, active_context)
            status = {
                "not_found": "not_found",
                "not_evaluated": "not_evaluated",
                "unsupported": "unsupported",
            }.get(pack.status, "system_error")
            local_grounding = provider_grounding_status or "local_only"
            return _response(
                package,
                start_fingerprint,
                status=status,
                answer=_render_boundary(pack.boundary_code or "SYSTEM_ERROR"),
                source=source,
                tool_name=plan.tool_name,
                tool_arguments=plan.tool_arguments,
                evidence_refs=grounded.evidence_refs,
                grounding_status=local_grounding,
                boundary_code=pack.boundary_code,
                recovery_actions=grounded.action_codes,
                fact_catalog_fingerprint=catalog.fact_catalog_fingerprint,
                evidence_items=pack.facts,
                verdict_code=grounded.verdict_code,
                manual_review_required=grounded.manual_review_required,
            )
        grounded = compute_grounded_answer_facts(package, plan, pack, active_context)
        recovery = grounded.action_codes
        redacted_question = _provider_safe_question(package, normalized)
        payload = expression_provider_payload(
            redacted_question=redacted_question,
            answer_plan=plan,
            pack=pack,
            grounded=grounded,
            audience=audience,
        )
        expression_provider = None if semantic_attempts or not provider_usable else provider
        expression, expression_grounding, expression_source, attempts, checks, errors, fallback = (
            _select_expression_plan(
                expression_provider,
                payload,
                answer_plan=plan,
                pack=pack,
                audience=audience,
            )
        )
        if provider is None:
            expression_grounding = (
                provider_grounding_status
                if provider_grounding_status
                in {"provider_not_authorized", "provider_not_configured"}
                else "local_only"
            )
        if not callable(getattr(expression_provider, "propose_expression_plan", None)):
            expression_source = source
        if semantic_attempts and semantic_grounding == "validated":
            expression_source = "deepseek_semantic_route"
            if expression_grounding == "local_only":
                expression_grounding = "validated"
        answer = render_expression_plan(plan, pack, grounded, expression)
        if decision_fingerprint(package) != expected_fingerprint:
            return stale_plan_response(package, expected_fingerprint)
        evidence_refs = (
            grounded.evidence_refs
            if plan.template_id.endswith("_v2")
            else tuple(
                fact.fact_id for fact in pack.facts if fact.role in plan.requested_fact_roles
            )
        )
        final_checks = (
            semantic_checks
            + checks
            + (
                "LOCAL_VERDICT_LOCK",
                "LOCAL_ACTION_SELECTION",
                "LOCAL_MANUAL_REVIEW_LOCK",
                "LOCAL_DETERMINISTIC_RENDERER",
                "DECISION_FINGERPRINT_RECHECK",
            )
        )
        combined_fallback = fallback or semantic_fallback
        return _response(
            package,
            start_fingerprint,
            status="answered",
            answer=answer,
            source=expression_source,
            tool_name=plan.tool_name,
            tool_arguments=plan.tool_arguments,
            evidence_refs=evidence_refs,
            grounding_status=expression_grounding,
            recovery_actions=recovery,
            provider_attempt_count=semantic_attempts + attempts,
            validation_checks=final_checks,
            validation_error_codes=semantic_errors + errors,
            fact_catalog_fingerprint=catalog.fact_catalog_fingerprint,
            evidence_items=pack.facts,
            fallback_reason=combined_fallback,
            verdict_code=grounded.verdict_code,
            manual_review_required=grounded.manual_review_required,
        )
    except Exception:
        return _response(
            package,
            start_fingerprint,
            status="system_error",
            answer=_render_boundary("SYSTEM_ERROR"),
            source="local_template",
            tool_name=plan.tool_name,
            tool_arguments=plan.tool_arguments,
            grounding_passed=False,
            grounding_status="invalid_package",
            boundary_code="SYSTEM_ERROR",
            fact_catalog_fingerprint=catalog.fact_catalog_fingerprint,
        )


def ensure_response_current(response: ChatResponse, current_package: dict) -> ChatResponse:
    if not isinstance(current_package, dict):
        return stale_plan_response({}, response.decision_fingerprint)
    try:
        current_fingerprint = decision_fingerprint(current_package)
    except (TypeError, ValueError):
        return _response(
            current_package,
            "",
            status="system_error",
            answer=_render_boundary("INVALID_PACKAGE"),
            source="local_template",
            grounding_passed=False,
            grounding_status="invalid_package",
            boundary_code="INVALID_PACKAGE",
        )
    if (
        response.trace_id != str(current_package.get("trace_id") or "")
        or response.package_schema_version != str(current_package.get("contract_version") or "")
        or response.decision_fingerprint != current_fingerprint
    ):
        return stale_plan_response(current_package, response.decision_fingerprint)
    return response


def next_recent_entity(response: ChatResponse) -> dict | None:
    if response.status != "answered":
        return None
    cargo_id = response.tool_arguments.get("cargo_id")
    vehicle_id = response.tool_arguments.get("vehicle_id")
    rule_id = response.tool_arguments.get("rule_id")
    if cargo_id:
        return {
            "entity_type": "cargo",
            "entity_id": cargo_id,
            "fingerprint": response.decision_fingerprint,
        }
    if vehicle_id:
        return {
            "entity_type": "vehicle",
            "entity_id": vehicle_id,
            "fingerprint": response.decision_fingerprint,
        }
    if rule_id:
        return {
            "entity_type": "rule",
            "entity_id": rule_id,
            "fingerprint": response.decision_fingerprint,
        }
    return None


def build_chat_audit_entry(
    question: str,
    audience: str,
    response: ChatResponse,
    displayed_fingerprint: str,
    *,
    include_raw_question: bool = False,
) -> dict:
    if include_raw_question:
        raise ValueError("raw_question_audit_forbidden")
    normalized = normalize_question(question)
    entry = {
        "contract_version": CHAT_CONTRACT_VERSION,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "normalized_question": redact_question_for_audit(normalized),
        "redacted_question": redact_question_for_audit(normalized),
        "question_sha256": hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        "audience": str(audience),
        "submitted_trace_id": response.trace_id,
        "submitted_fingerprint": response.decision_fingerprint,
        "displayed_fingerprint": displayed_fingerprint,
        "package_schema_version": response.package_schema_version,
        "answer_plan_version": ANSWER_PLAN_VERSION,
        "route": {
            "source": response.source,
            "tool_name": response.tool_name,
            "tool_arguments": dict(response.tool_arguments),
            "boundary_code": response.boundary_code,
        },
        "evidence_refs": list(response.evidence_refs),
        "status": response.status,
        "grounding_passed": response.grounding_passed,
        "grounding": response.grounding_status in {"validated", "local_only"},
        "grounding_status": response.grounding_status,
        "provider_attempt_count": response.provider_attempt_count,
        "validation_checks": list(response.validation_checks),
        "validation_error_codes": list(response.validation_error_codes),
        "fact_catalog_fingerprint": response.fact_catalog_fingerprint,
        "fallback_reason": response.fallback_reason,
        "verdict_code": response.verdict_code,
        "manual_review_required": response.manual_review_required,
        "response_kind": response.response_kind,
        "recovery_action_codes": list(response.recovery_actions),
        "answer": response.answer,
    }
    return entry


def chat_audit_json_bytes(entries: list[dict]) -> bytes:
    payload = {"contract_version": CHAT_CONTRACT_VERSION, "entries": list(entries)}
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
    ).encode("utf-8")
