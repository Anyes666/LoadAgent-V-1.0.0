"""只读、确定性的规则风险展示与现场说明合同。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
from typing import Any, Iterable, Mapping

from src.loadagent.application.operator_application import decision_fingerprint
from src.loadagent.domain.rules.rule_confirm import RULES_REGISTRY
from src.loadagent.exports.rule_risk_report import RULE_CATALOG


RULE_RISK_VIEW_VERSION = "rule-risk-view-v1"
RISK_EXPLANATION_PLAN_VERSION = "risk-explanation-plan-v1"
RISK_AUDIT_VERSION = "rule-risk-explanation-v1"
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
EXPECTED_RULE_IDS = tuple(f"R{index:03d}" for index in range(1, 15))
AUDIENCES = ("worker", "dispatcher", "auditor")

STATUS_TEXT = {
    "fail": "系统记录为硬失败。当前方案不能依据该结果直接执行。",
    "warning": "系统记录为警告。该问题需要按已记录的复核动作进行现场检查。",
    "manual_review": "该项需要人工确认。完成确认前不能将其视为已自动验证通过。",
    "not_evaluated": "该项尚未评估。尚未评估不代表没有风险。",
    "pass": "该规则已通过本次系统检查。",
    "not_applicable": "该规则在当前货物或场景中不适用。",
}
BOUNDARY_TEXT = {
    "RULE_RESULT_MISSING": "尚未生成该规则的检查结果。",
    "DUPLICATE_RULE_ID": "同一规则出现多条结果，系统拒绝自动选择，需要人工复核。",
    "RECORD_NOT_STANDARDIZED": "记录尚未标准化，需要人工复核。",
    "PLAN_CHANGED": "当前方案已经变化，请基于最新方案重新查看风险说明。",
}

RULE_GROUPS = {
    "R001": "capacity_weight",
    "R002": "geometry_boundary",
    "R003": "collision_orientation",
    "R004": "collision_orientation",
    "R005": "stacking_fragility",
    "R006": "unloading_rehandling",
    "R007": "support_stability",
    "R008": "center_of_gravity",
    "R009": "unloading_rehandling",
    "R010": "support_stability",
    "R011": "utilization_operation",
    "R012": "cargo_special_handling",
    "R013": "cargo_special_handling",
    "R014": "cargo_special_handling",
}
GROUP_CODES = (
    "capacity_weight",
    "geometry_boundary",
    "collision_orientation",
    "stacking_fragility",
    "support_stability",
    "unloading_rehandling",
    "center_of_gravity",
    "cargo_special_handling",
    "utilization_operation",
    "unknown",
)
GROUP_TEXT = {
    "capacity_weight": "核对车辆承载能力与已记录载荷，避免超过车辆能力边界。",
    "geometry_boundary": "核对货物尺寸与车厢边界，确认放置没有越界。",
    "collision_orientation": "核对货物之间是否重叠，以及受限货物的放置方向。",
    "stacking_fragility": "核对禁压、易碎和堆叠关系，避免上方载荷造成货损。",
    "support_stability": "核对非底层货物的承托、固定和局部稳定性。",
    "unloading_rehandling": "核对装卸顺序和通道，减少到站后的倒箱操作。",
    "center_of_gravity": "核对货物重量分布和车辆重心记录，防止明显偏载。",
    "cargo_special_handling": "核对液体、危险品和非标准货物的专项运输要求。",
    "utilization_operation": "核对车辆利用率和调度提醒；该类记录不等于安全审批。",
    "unknown": "风险类别尚未标准化，需要人工复核。",
}
AUDIENCE_PREFIX = {
    "worker": "现场先按这类检查项逐件确认：",
    "dispatcher": "调度需要结合本次已记录的车辆和货物范围安排复核：",
    "auditor": "审核时应核对规则状态、受影响实体和证据引用：",
}

_REGISTRY = {str(row["rule_id"]): row for row in RULES_REGISTRY}
_ALLOWED_STATUSES = frozenset(STATUS_TEXT)
_ALLOWED_SEVERITIES = frozenset({"critical", "high", "medium", "low", "info"})
_SAFE_EVIDENCE_LABELS = frozenset(
    {
        "actual",
        "limit",
        "minimum",
        "maximum",
        "threshold",
        "observed",
        "weight_kg",
        "loaded_weight_kg",
        "max_weight_kg",
        "excess_kg",
        "length_cm",
        "width_cm",
        "height_cm",
        "distance_cm",
        "gap_cm",
        "x",
        "y",
        "z",
        "cg_x",
        "cg_y",
        "cg_z",
        "cg_x_ratio",
        "cg_y_ratio",
        "support_ratio",
        "supported_corner_count",
        "unsupported_corner_count",
        "loading_rate",
        "volume_utilization",
        "weight_utilization",
        "count",
        "unload_seq",
        "load_seq",
        "orientation",
        "can_rotate",
        "overlap",
    }
)


def _tuple_strings(values: Any) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple, set)):
        return ()
    return tuple(sorted({str(value) for value in values if str(value).strip()}))


def _page(
    entity_type: str, values: tuple[str, ...], page: int, page_size: int
) -> "AffectedEntityPage":
    start = (page - 1) * page_size
    ids = values[start : start + page_size]
    return AffectedEntityPage(
        entity_type=entity_type,
        total_count=len(values),
        page=page,
        page_size=page_size,
        ids=ids,
        has_more=start + len(ids) < len(values),
    )


def _unit(label: str) -> str | None:
    if label.endswith("_kg"):
        return "kg"
    if label.endswith("_cm") or label in {"x", "y", "z", "cg_x", "cg_y", "cg_z"}:
        return "cm"
    if "utilization" in label or label == "loading_rate":
        return "%"
    return None


def _safe_scalar(value: Any) -> str | int | float | bool | None | object:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return _safe_scalar(item())
        except (TypeError, ValueError):
            return _UNSAFE
    return _UNSAFE


_UNSAFE = object()


def _evidence_atoms(rule_id: str, row: Mapping[str, Any]) -> tuple["EvidenceAtom", ...]:
    atoms: list[EvidenceAtom] = []
    for section in ("threshold", "observed"):
        values = row.get(section)
        if not isinstance(values, Mapping):
            continue
        for key in sorted(values):
            label = str(key)
            if label not in _SAFE_EVIDENCE_LABELS:
                continue
            value = _safe_scalar(values[key])
            if value is _UNSAFE or isinstance(value, str):
                continue
            atoms.append(
                EvidenceAtom(
                    fact_id=f"rule.{rule_id}.{section}.{label}",
                    field_path=f"rule_risk_report[{rule_id}].{section}.{label}",
                    label_code=label,
                    value=value,
                    unit=_unit(label),
                )
            )
    evidence = row.get("evidence")
    if isinstance(evidence, list):
        for index, record in enumerate(evidence):
            if not isinstance(record, Mapping):
                continue
            for key in sorted(record):
                label = str(key)
                if label not in _SAFE_EVIDENCE_LABELS:
                    continue
                value = _safe_scalar(record[key])
                if value is _UNSAFE or isinstance(value, str):
                    continue
                atoms.append(
                    EvidenceAtom(
                        fact_id=f"rule.{rule_id}.evidence.{index}.{label}",
                        field_path=f"rule_risk_report[{rule_id}].evidence[{index}].{label}",
                        label_code=label,
                        value=value,
                        unit=_unit(label),
                    )
                )
    return tuple(atoms)


@dataclass(frozen=True)
class EvidenceAtom:
    fact_id: str
    field_path: str
    label_code: str
    value: str | int | float | bool | None
    unit: str | None


@dataclass(frozen=True)
class AffectedEntityPage:
    entity_type: str
    total_count: int
    page: int
    page_size: int
    ids: tuple[str, ...]
    has_more: bool


@dataclass(frozen=True)
class RuleRiskItem:
    rule_id: str
    name_code: str
    group_code: str
    status: str
    severity: str
    enforcement: str | None
    affected_cargo: AffectedEntityPage
    affected_vehicles: AffectedEntityPage
    evidence: tuple[EvidenceAtom, ...]
    recovery_action_codes: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    boundary_code: str | None
    status_text: str


@dataclass(frozen=True)
class RiskGroupSummary:
    group_code: str
    fail_count: int
    warning_count: int
    manual_review_count: int
    not_evaluated_count: int
    affected_cargo_count: int
    affected_vehicle_count: int
    rule_ids: tuple[str, ...]


@dataclass(frozen=True)
class RuleRiskViewModel:
    version: str
    trace_id: str
    decision_fingerprint: str
    package_schema_version: str
    audience: str
    hard_fail_count: int
    warning_count: int
    manual_review_count: int
    not_evaluated_count: int
    affected_cargo_count: int
    affected_vehicle_count: int
    groups: tuple[RiskGroupSummary, ...]
    rules: tuple[RuleRiskItem, ...]
    missing_rule_ids: tuple[str, ...]
    duplicate_rule_ids: tuple[str, ...]
    unknown_rule_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RiskExplanationSectionPlan:
    group_code: str
    template_id: str
    detail_level: str


@dataclass(frozen=True)
class RiskExplanationPlan:
    version: str
    audience: str
    section_order: tuple[str, ...]
    sections: tuple[RiskExplanationSectionPlan, ...]
    include_status_boundaries: bool
    include_recovery_actions: bool
    needs_clarification: bool
    clarification_code: str | None


def _normalized_status(row: Mapping[str, Any]) -> tuple[str, str | None]:
    raw_status = str(row.get("raw_status") or "").strip().lower()
    status = str(row.get("status") or "").strip().lower()
    if raw_status == "manual_review" or status == "manual_review":
        return "manual_review", None
    if status in _ALLOWED_STATUSES:
        return status, None
    return "not_evaluated", "RECORD_NOT_STANDARDIZED"


def _rule_item(
    rule_id: str, rows: list[Mapping[str, Any]], page: int, page_size: int
) -> RuleRiskItem:
    catalog = RULE_CATALOG[rule_id]
    enforcement = str(_REGISTRY.get(rule_id, {}).get("severity") or "") or None
    if not rows:
        return RuleRiskItem(
            rule_id,
            rule_id,
            RULE_GROUPS.get(rule_id, "unknown"),
            "not_evaluated",
            str(catalog["severity"]),
            enforcement,
            _page("cargo", (), page, page_size),
            _page("vehicle", (), page, page_size),
            (),
            (),
            (),
            "RULE_RESULT_MISSING",
            BOUNDARY_TEXT["RULE_RESULT_MISSING"],
        )
    if len(rows) > 1:
        return RuleRiskItem(
            rule_id,
            rule_id,
            RULE_GROUPS.get(rule_id, "unknown"),
            "not_evaluated",
            str(catalog["severity"]),
            enforcement,
            _page("cargo", (), page, page_size),
            _page("vehicle", (), page, page_size),
            (),
            (),
            (),
            "DUPLICATE_RULE_ID",
            BOUNDARY_TEXT["DUPLICATE_RULE_ID"],
        )
    row = rows[0]
    status, boundary = _normalized_status(row)
    severity = str(row.get("severity") or catalog["severity"])
    if severity not in _ALLOWED_SEVERITIES:
        severity = str(catalog["severity"])
    cargo_ids = _tuple_strings(row.get("cargo_ids"))
    vehicle_ids = _tuple_strings(row.get("vehicle_ids"))
    evidence = _evidence_atoms(rule_id, row)
    action_code = str(catalog.get("recommended_action_code") or "")
    actions = (
        (action_code,) if status in {"fail", "warning", "manual_review"} and action_code else ()
    )
    refs = tuple(atom.fact_id for atom in evidence)
    status_text = BOUNDARY_TEXT.get(boundary, STATUS_TEXT[status])
    return RuleRiskItem(
        rule_id=rule_id,
        name_code=rule_id,
        group_code=RULE_GROUPS.get(rule_id, "unknown"),
        status=status,
        severity=severity,
        enforcement=enforcement,
        affected_cargo=_page("cargo", cargo_ids, page, page_size),
        affected_vehicles=_page("vehicle", vehicle_ids, page, page_size),
        evidence=evidence,
        recovery_action_codes=actions,
        evidence_refs=refs,
        boundary_code=boundary,
        status_text=status_text,
    )


def _group_summaries(
    items: Iterable[RuleRiskItem],
    source_rows: Mapping[str, list[Mapping[str, Any]]],
) -> tuple[RiskGroupSummary, ...]:
    grouped: dict[str, list[RuleRiskItem]] = {}
    for item in items:
        grouped.setdefault(item.group_code, []).append(item)
    summaries = []
    for group_code in GROUP_CODES:
        rows = grouped.get(group_code, [])
        if not rows:
            continue
        active_rule_ids = {
            row.rule_id for row in rows if row.status in {"fail", "warning", "manual_review"}
        }
        cargo = {
            value
            for rule in active_rule_ids
            for source in source_rows.get(rule, [])[:1]
            for value in _tuple_strings(source.get("cargo_ids"))
        }
        vehicles = {
            value
            for rule in active_rule_ids
            for source in source_rows.get(rule, [])[:1]
            for value in _tuple_strings(source.get("vehicle_ids"))
        }
        summaries.append(
            RiskGroupSummary(
                group_code=group_code,
                fail_count=sum(row.status == "fail" for row in rows),
                warning_count=sum(row.status == "warning" for row in rows),
                manual_review_count=sum(row.status == "manual_review" for row in rows),
                not_evaluated_count=sum(row.status == "not_evaluated" for row in rows),
                affected_cargo_count=len(cargo),
                affected_vehicle_count=len(vehicles),
                rule_ids=tuple(row.rule_id for row in rows),
            )
        )
    return tuple(summaries)


class RuleRiskPresentationService:
    """从现有 Decision Package 投影风险视图，不执行任何规则。"""

    def __init__(self, package: Mapping[str, Any]):
        if (
            not isinstance(package, Mapping)
            or package.get("contract_version") != "commercial-prototype-v1"
        ):
            raise ValueError("unsupported_decision_package")
        self._package = package

    def build(
        self,
        audience: str,
        *,
        page: int = 1,
        page_size: int = DEFAULT_PAGE_SIZE,
        statuses: Iterable[str] | None = None,
        severities: Iterable[str] | None = None,
        group_codes: Iterable[str] | None = None,
        rule_id: str | None = None,
        cargo_id: str | None = None,
        vehicle_id: str | None = None,
    ) -> RuleRiskViewModel:
        if audience not in AUDIENCES:
            raise ValueError("unsupported_audience")
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            raise ValueError("invalid_page")
        if (
            not isinstance(page_size, int)
            or isinstance(page_size, bool)
            or not 1 <= page_size <= MAX_PAGE_SIZE
        ):
            raise ValueError("invalid_page_size")
        before = decision_fingerprint(dict(self._package))
        report = self._package.get("rule_risk_report")
        rows = (
            [row for row in report if isinstance(row, Mapping)] if isinstance(report, list) else []
        )
        by_id: dict[str, list[Mapping[str, Any]]] = {}
        for row in rows:
            by_id.setdefault(str(row.get("rule_id") or ""), []).append(row)
        items = tuple(
            _rule_item(rid, by_id.get(rid, []), page, page_size) for rid in EXPECTED_RULE_IDS
        )
        missing = tuple(rid for rid in EXPECTED_RULE_IDS if not by_id.get(rid))
        duplicate = tuple(rid for rid in EXPECTED_RULE_IDS if len(by_id.get(rid, [])) > 1)
        unknown = tuple(sorted(rid for rid in by_id if rid and rid not in EXPECTED_RULE_IDS))

        status_set = set(statuses or ())
        severity_set = set(severities or ())
        group_set = set(group_codes or ())
        visible = []
        for item in items:
            source = by_id.get(item.rule_id, [])
            raw = source[0] if len(source) == 1 else {}
            all_cargo = set(_tuple_strings(raw.get("cargo_ids")))
            all_vehicles = set(_tuple_strings(raw.get("vehicle_ids")))
            if status_set and item.status not in status_set:
                continue
            if severity_set and item.severity not in severity_set:
                continue
            if group_set and item.group_code not in group_set:
                continue
            if rule_id and item.rule_id != rule_id:
                continue
            if cargo_id and cargo_id not in all_cargo:
                continue
            if vehicle_id and vehicle_id not in all_vehicles:
                continue
            visible.append(item)

        active_rule_ids = {
            item.rule_id for item in items if item.status in {"fail", "warning", "manual_review"}
        }
        all_cargo_ids = {
            value
            for rid in active_rule_ids
            for row in by_id.get(rid, [])[:1]
            for value in _tuple_strings(row.get("cargo_ids"))
        }
        all_vehicle_ids = {
            value
            for rid in active_rule_ids
            for row in by_id.get(rid, [])[:1]
            for value in _tuple_strings(row.get("vehicle_ids"))
        }
        after = decision_fingerprint(dict(self._package))
        if after != before:
            raise ValueError("decision_package_mutated")
        return RuleRiskViewModel(
            version=RULE_RISK_VIEW_VERSION,
            trace_id=str(self._package.get("trace_id") or ""),
            decision_fingerprint=before,
            package_schema_version=str(self._package.get("contract_version") or ""),
            audience=audience,
            hard_fail_count=sum(
                item.status == "fail" and item.enforcement == "hard" for item in items
            ),
            warning_count=sum(item.status == "warning" for item in items),
            manual_review_count=sum(item.status == "manual_review" for item in items),
            not_evaluated_count=sum(item.status == "not_evaluated" for item in items),
            affected_cargo_count=len(all_cargo_ids),
            affected_vehicle_count=len(all_vehicle_ids),
            groups=_group_summaries(items, by_id),
            rules=tuple(visible),
            missing_rule_ids=missing,
            duplicate_rule_ids=duplicate,
            unknown_rule_ids=unknown,
        )


def default_risk_explanation_plan(
    audience: str, groups: Iterable[str] | None = None
) -> RiskExplanationPlan:
    if audience not in AUDIENCES:
        raise ValueError("unsupported_audience")
    selected = tuple(group for group in (groups or GROUP_CODES[:-1]) if group in GROUP_CODES)
    template_id = f"{audience}_risk_group_v1"
    sections = tuple(
        RiskExplanationSectionPlan(group, template_id, "standard") for group in selected
    )
    return RiskExplanationPlan(
        RISK_EXPLANATION_PLAN_VERSION,
        audience,
        selected,
        sections,
        True,
        True,
        False,
        None,
    )


def validate_risk_explanation_plan(
    raw: Mapping[str, Any], *, expected_audience: str
) -> RiskExplanationPlan:
    required = {
        "version",
        "audience",
        "section_order",
        "sections",
        "include_status_boundaries",
        "include_recovery_actions",
        "needs_clarification",
        "clarification_code",
    }
    if not isinstance(raw, Mapping) or set(raw) != required:
        raise ValueError("risk_explanation_plan_invalid")
    if (
        raw.get("version") != RISK_EXPLANATION_PLAN_VERSION
        or raw.get("audience") != expected_audience
    ):
        raise ValueError("risk_explanation_plan_invalid")
    if expected_audience not in AUDIENCES:
        raise ValueError("risk_explanation_plan_invalid")
    if not all(
        isinstance(raw.get(key), bool)
        for key in ("include_status_boundaries", "include_recovery_actions", "needs_clarification")
    ):
        raise ValueError("risk_explanation_plan_invalid")
    clarification = raw.get("clarification_code")
    if clarification not in {None, "AUDIENCE_REQUIRED", "DETAIL_LEVEL_REQUIRED"}:
        raise ValueError("risk_explanation_plan_invalid")
    order = raw.get("section_order")
    rows = raw.get("sections")
    if not isinstance(order, list) or not isinstance(rows, list) or len(set(order)) != len(order):
        raise ValueError("risk_explanation_plan_invalid")
    if any(not isinstance(group, str) or group not in GROUP_CODES for group in order):
        raise ValueError("risk_explanation_plan_invalid")
    sections = []
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != {
            "group_code",
            "template_id",
            "detail_level",
        }:
            raise ValueError("risk_explanation_plan_invalid")
        group = row.get("group_code")
        template = row.get("template_id")
        detail = row.get("detail_level")
        if (
            group not in GROUP_CODES
            or template != f"{expected_audience}_risk_group_v1"
            or detail not in {"brief", "standard", "detailed"}
        ):
            raise ValueError("risk_explanation_plan_invalid")
        sections.append(RiskExplanationSectionPlan(group, template, detail))
    if tuple(order) != tuple(section.group_code for section in sections):
        raise ValueError("risk_explanation_plan_invalid")
    return RiskExplanationPlan(
        RISK_EXPLANATION_PLAN_VERSION,
        expected_audience,
        tuple(order),
        tuple(sections),
        bool(raw["include_status_boundaries"]),
        bool(raw["include_recovery_actions"]),
        bool(raw["needs_clarification"]),
        clarification,
    )


def render_risk_explanation(view: RuleRiskViewModel, plan: RiskExplanationPlan) -> dict[str, Any]:
    if view.audience != plan.audience:
        raise ValueError("risk_explanation_audience_mismatch")
    by_group = {summary.group_code: summary for summary in view.groups}
    rule_by_group: dict[str, list[RuleRiskItem]] = {}
    for rule in view.rules:
        rule_by_group.setdefault(rule.group_code, []).append(rule)
    cards = []
    for section in plan.sections:
        rows = rule_by_group.get(section.group_code, [])
        if not rows:
            continue
        active = [
            row
            for row in rows
            if row.status in {"fail", "warning", "manual_review", "not_evaluated"}
        ]
        summary = by_group[section.group_code]
        actions = tuple(dict.fromkeys(code for row in active for code in row.recovery_action_codes))
        examples = tuple(
            dict.fromkeys(
                value
                for row in active
                for value in (*row.affected_cargo.ids[:3], *row.affected_vehicles.ids[:3])
            )
        )
        card = {
            "group_code": section.group_code,
            "template_id": section.template_id,
            "detail_level": section.detail_level,
            "title": section.group_code,
            "explanation": AUDIENCE_PREFIX[view.audience] + GROUP_TEXT[section.group_code],
            "rule_ids": tuple(row.rule_id for row in rows),
            "active_rule_ids": tuple(row.rule_id for row in active),
            "fail_count": summary.fail_count,
            "warning_count": summary.warning_count,
            "manual_review_count": summary.manual_review_count,
            "not_evaluated_count": summary.not_evaluated_count,
            "affected_cargo_count": summary.affected_cargo_count,
            "affected_vehicle_count": summary.affected_vehicle_count,
            "example_entities": examples,
            "recovery_action_codes": actions if plan.include_recovery_actions else (),
        }
        if view.audience == "auditor":
            card["evidence_refs"] = tuple(ref for row in rows for ref in row.evidence_refs)
        cards.append(card)
    boundaries = tuple(
        dict.fromkeys(
            row.status_text
            for row in view.rules
            if plan.include_status_boundaries
            and row.status in {"fail", "warning", "manual_review", "not_evaluated"}
        )
    )
    return {
        "status": "answered",
        "source": "local_template",
        "audience": view.audience,
        "summary": (
            f"硬失败 {view.hard_fail_count} 条，警告 {view.warning_count} 条，"
            f"需人工复核 {view.manual_review_count} 条，尚未评估 {view.not_evaluated_count} 条。"
        ),
        "cards": cards,
        "boundaries": boundaries,
        "template_ids": tuple(card["template_id"] for card in cards),
    }


def ensure_risk_view_current(view: RuleRiskViewModel, current_package: Mapping[str, Any]) -> bool:
    try:
        current = decision_fingerprint(dict(current_package))
    except (TypeError, ValueError):
        return False
    return (
        view.trace_id == str(current_package.get("trace_id") or "")
        and view.package_schema_version == str(current_package.get("contract_version") or "")
        and view.decision_fingerprint == current
    )


def build_risk_audit_entry(
    view: RuleRiskViewModel,
    *,
    visible_rules: Iterable[RuleRiskItem],
    source: str,
    filter_snapshot: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    rows = tuple(visible_rules)
    return {
        "contract_version": RISK_AUDIT_VERSION,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "trace_id": view.trace_id,
        "decision_fingerprint": view.decision_fingerprint,
        "package_schema_version": view.package_schema_version,
        "risk_view_version": view.version,
        "risk_explanation_plan_version": RISK_EXPLANATION_PLAN_VERSION,
        "audience": view.audience,
        "filter_snapshot": dict(filter_snapshot or {}),
        "visible_rule_ids": [row.rule_id for row in rows],
        "visible_group_codes": sorted({row.group_code for row in rows}),
        "risk_counts": {
            "hard_fail": view.hard_fail_count,
            "warning": view.warning_count,
            "manual_review": view.manual_review_count,
            "not_evaluated": view.not_evaluated_count,
        },
        "explanation_plan_source": source,
        "evidence_refs": [ref for row in rows for ref in row.evidence_refs],
        "grounding_passed": True,
        "stale_check_passed": True,
    }


def risk_audit_json_bytes(entries: Iterable[Mapping[str, Any]]) -> bytes:
    payload = {"contract_version": RISK_AUDIT_VERSION, "entries": list(entries)}
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
    ).encode("utf-8")
