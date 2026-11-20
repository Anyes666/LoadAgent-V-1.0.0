"""RuleEngine R001-R014 的确定性风险报告合同。"""

from __future__ import annotations

from datetime import date, datetime
import math
import re
from typing import Any, Iterable

from src.loadagent.domain.rules.rule_confirm import RULES_REGISTRY


HARD_RULE_IDS = {
    "R001",
    "R002",
    "R003",
    "R004",
    "R005",
    "R006",
    "R012",
    "R013",
}

_RULE_DETAILS = {
    "R001": (
        "weight",
        "critical",
        "UPGRADE_VEHICLE",
        "车辆超载会造成违法运输、制动距离增加和车辆失稳。",
        "当前车辆不得按该装载重量发车。",
        "减少当前车辆载荷或更换更高额定载重车辆。",
    ),
    "R002": (
        "geometry",
        "critical",
        "ADD_LARGER_VEHICLE",
        "货物旋转后尺寸超过车厢可用尺寸。",
        "货物无法在当前车辆内形成物理可执行放置。",
        "改用更大车厢车辆，或将该货物留作拆批处理。",
    ),
    "R003": (
        "geometry",
        "critical",
        "RETRY_PLANNER",
        "同一车辆内货物占用空间发生正体积重叠。",
        "重叠坐标不可用于现场装车。",
        "重新规划冲突货物位置；无法消除时拆批或人工复核。",
    ),
    "R004": (
        "operation",
        "high",
        "RETRY_PLANNER",
        "不可倒置货物使用了不允许的放置方向。",
        "可能造成泄漏、设备损坏或装卸事故。",
        "保持原始高度方向重新规划该货物。",
    ),
    "R005": (
        "support",
        "critical",
        "RETRY_PLANNER",
        "易碎或不可堆叠货物上方存在其他货物。",
        "继续执行可能导致挤压货损。",
        "移开上方货物或将受保护货物调整到安全顶层。",
    ),
    "R006": (
        "sequence",
        "high",
        "ADJUST_UNLOAD_BATCH",
        "先卸货物被后卸货物阻挡。",
        "卸货时需要倒箱，可能破坏既定作业顺序。",
        "按后送先装原则重新规划；必要时调整卸货批次。",
    ),
    "R007": (
        "stability",
        "low",
        "MANUAL_REVIEW",
        "重货未位于稳定底层或下方承重关系较弱。",
        "运输振动下可能增加货物移位和重心风险。",
        "现场确认承重与绑扎，优先将重货放到底层。",
    ),
    "R008": (
        "stability",
        "high",
        "MANUAL_REVIEW",
        "装载后重心偏离配置的安全范围。",
        "车辆操控、轴荷或侧翻风险可能上升。",
        "调整货物前后或左右分布并重新复核重心。",
    ),
    "R009": (
        "sequence",
        "low",
        "ADJUST_UNLOAD_BATCH",
        "方案存在可量化的倒箱操作。",
        "会增加装卸时间和现场操作次数。",
        "评估倒箱成本；不可接受时重新规划卸货顺序。",
    ),
    "R010": (
        "support",
        "medium",
        "MANUAL_REVIEW",
        "非底层货物存在未完全支撑的角点。",
        "运输中可能倾斜、滑落或压坏下层货物。",
        "检查下方覆盖面并补充支撑或重新放置。",
    ),
    "R011": (
        "operation",
        "medium",
        "ADD_SAME_VEHICLE",
        "车辆装载率低于配置的发车提醒阈值。",
        "可能造成运力浪费和单位运输成本上升。",
        "评估换用小车型、拼车或补充同批货物。",
    ),
    "R012": (
        "stability",
        "critical",
        "RETRY_PLANNER",
        "液体货物没有保持直立。",
        "可能导致泄漏、污染和货损。",
        "以高度朝上的方向重新规划液体货物。",
    ),
    "R013": (
        "operation",
        "critical",
        "SPLIT_BATCH",
        "危险品与其他货物的隔离距离不足。",
        "可能违反危险品运输安全要求并放大事故后果。",
        "分车或拆批运输，并保持规定的安全隔离距离。",
    ),
    "R014": (
        "operation",
        "medium",
        "MANUAL_REVIEW",
        "非标准形状货物需要额外固定措施。",
        "运输中可能滚动、移位或碰撞其他货物。",
        "使用楔块、防滑垫、填充物和绑带完成现场固定。",
    ),
}

_REGISTRY_BY_ID = {item["rule_id"]: item for item in RULES_REGISTRY}


def _build_catalog() -> dict[str, dict[str, Any]]:
    catalog: dict[str, dict[str, Any]] = {}
    for index in range(1, 15):
        rule_id = f"R{index:03d}"
        registry = _REGISTRY_BY_ID[rule_id]
        category, severity, action_code, risk, impact, action = _RULE_DETAILS[rule_id]
        catalog[rule_id] = {
            "rule_name": registry["rule_name"],
            "category": category,
            "severity": severity,
            "hard_rule": rule_id in HARD_RULE_IDS,
            "risk_description": risk,
            "operational_impact": impact,
            "recommended_action_code": action_code,
            "recommended_action": action,
        }
    return catalog


RULE_CATALOG = _build_catalog()

_STATUS_MAP = {
    "pass": "pass",
    "fail": "fail",
    "warn": "warning",
    "warning": "warning",
    "manual_review": "manual_review",
    "info": "warning",
    "report_only": "warning",
}
_RECOVERY_RESULTS = {"not_attempted", "succeeded", "failed", "not_applicable"}
_NONSTANDARD_VALUES = {"圆柱体", "球体", "不规则形状", "长条状", "锥形"}
_PAIR_SEPARATOR = re.compile(r"\s*[&＆]\s*")
_IGNORED_ENTITY_VALUES = {"", "ALL", "all", "None", "none", "nan"}


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        items = [_json_safe(item) for item in value]
        return sorted(items, key=str) if isinstance(value, set) else items
    item_method = getattr(value, "item", None)
    if callable(item_method):
        try:
            return _json_safe(item_method())
        except (TypeError, ValueError):
            pass
    return str(value)


def _as_result_list(raw_results: Any) -> list[dict]:
    if isinstance(raw_results, list):
        return [item for item in raw_results if isinstance(item, dict)]
    if not isinstance(raw_results, dict):
        return []
    for key in ("rule_results", "results", "checks", "post_check"):
        value = raw_results.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    if raw_results.get("rule_id"):
        return [raw_results]
    return []


def _entity_values(value: Any, *, split_pair: bool = False) -> Iterable[str]:
    if isinstance(value, (list, tuple, set)):
        for item in value:
            yield from _entity_values(item, split_pair=split_pair)
        return
    if value is None:
        return
    text = str(value).strip()
    if text in _IGNORED_ENTITY_VALUES or re.fullmatch(r"\d+\s*对", text):
        return
    parts = _PAIR_SEPARATOR.split(text) if split_pair else [text]
    for part in parts:
        normalized = part.strip()
        if normalized and normalized not in _IGNORED_ENTITY_VALUES:
            yield normalized


def _structured_entities(violations: list[dict]) -> tuple[list[str], list[str]]:
    vehicle_ids: set[str] = set()
    cargo_ids: set[str] = set()
    for violation in violations:
        vehicle_ids.update(_entity_values(violation.get("vehicle_ids")))
        vehicle_ids.update(_entity_values(violation.get("vehicle_id")))
        cargo_ids.update(_entity_values(violation.get("cargo_ids"), split_pair=True))
        cargo_ids.update(_entity_values(violation.get("cargo_id"), split_pair=True))
    return sorted(vehicle_ids), sorted(cargo_ids)


def _is_not_applicable(rule_id: str, cargo_records: list[dict] | None) -> bool:
    if cargo_records is None:
        return False
    categories = {str(item.get("category", "")).strip() for item in cargo_records}
    shapes = {str(item.get("shape", "")).strip() for item in cargo_records}
    if rule_id == "R012":
        return bool(categories) and "" not in categories and not ({"液体", "liquid"} & categories)
    if rule_id == "R013":
        return (
            bool(categories) and "" not in categories and not ({"危险品", "hazardous"} & categories)
        )
    if rule_id == "R014":
        return (
            bool(categories)
            and bool(shapes)
            and "" not in categories
            and "" not in shapes
            and not bool((categories | shapes) & _NONSTANDARD_VALUES)
        )
    return False


def _merge_raw_results(raw_results: Any) -> dict[str, dict]:
    precedence = {None: 0, "pass": 1, "warning": 2, "manual_review": 3, "fail": 4}
    merged: dict[str, dict] = {}
    for item in _as_result_list(raw_results):
        rule_id = str(item.get("rule_id", "")).strip()
        if rule_id not in RULE_CATALOG:
            continue
        status = _STATUS_MAP.get(str(item.get("status", "")).strip().lower())
        current = merged.get(rule_id)
        if current is None:
            merged[rule_id] = dict(item)
            continue
        current_status = _STATUS_MAP.get(str(current.get("status", "")).strip().lower())
        combined = list(current.get("violations") or []) + list(item.get("violations") or [])
        if precedence.get(status, 0) > precedence.get(current_status, 0):
            replacement = dict(item)
            replacement["violations"] = combined
            merged[rule_id] = replacement
        else:
            current["violations"] = combined
    return merged


def build_rule_risk_report(
    raw_results: Any,
    *,
    recovery_evidence: dict[str, dict] | None = None,
    cargo_records: list[dict] | None = None,
    evaluation_scope: str = "final_placements",
) -> list[dict]:
    """将 RuleEngine 结果规范化为固定 14 行风险报告。"""
    merged = _merge_raw_results(raw_results)
    recovery_evidence = recovery_evidence or {}
    report: list[dict] = []

    for rule_id, template in RULE_CATALOG.items():
        raw = merged.get(rule_id)
        raw_status = None if raw is None else str(raw.get("status", "")).strip().lower() or None
        status = _STATUS_MAP.get(raw_status, "not_evaluated")
        if status in {"pass", "not_evaluated"} and _is_not_applicable(rule_id, cargo_records):
            status = "not_applicable"

        violations_value = [] if raw is None else raw.get("violations", [])
        violations = (
            [item for item in violations_value if isinstance(item, dict)]
            if isinstance(violations_value, list)
            else []
        )
        vehicle_ids, cargo_ids = _structured_entities(violations)
        recovery = recovery_evidence.get(rule_id, {})
        attempted = bool(recovery.get("attempted", False))
        recovery_result = str(recovery.get("result", "not_attempted"))
        if recovery_result not in _RECOVERY_RESULTS:
            recovery_result = "not_attempted"
        if status == "not_applicable" and not attempted:
            recovery_result = "not_applicable"

        row = {
            "rule_id": rule_id,
            **template,
            "status": status,
            "raw_status": raw_status,
            "vehicle_ids": vehicle_ids,
            "cargo_ids": cargo_ids,
            "evidence": _json_safe(violations),
            "threshold": _json_safe({} if raw is None else raw.get("threshold", {})),
            "observed": _json_safe({} if raw is None else raw.get("observed", {})),
            "auto_recovery_attempted": attempted,
            "auto_recovery_result": recovery_result,
            "source": "RuleEngine",
            "confidence": "deterministic",
            "evaluation_scope": str(evaluation_scope),
        }
        report.append(row)
    return report


def summarize_rule_risks(report: list[dict]) -> dict[str, Any]:
    """汇总标准化风险；硬规则未执行时不能声称可执行。"""
    counts = {
        status: sum(1 for item in report if item.get("status") == status)
        for status in ("pass", "warning", "manual_review", "not_applicable", "not_evaluated")
    }
    hard_fail_count = sum(
        1 for item in report if item.get("hard_rule") and item.get("status") == "fail"
    )
    affected = [
        item for item in report if item.get("status") in {"fail", "warning", "manual_review"}
    ]
    vehicle_ids = {str(value) for item in affected for value in item.get("vehicle_ids", [])}
    cargo_ids = {str(value) for item in affected for value in item.get("cargo_ids", [])}
    severity_order = ("critical", "high", "medium", "low", "info")
    severities = {str(item.get("severity")) for item in affected}
    highest_severity = next((value for value in severity_order if value in severities), "none")
    hard_rules_complete = all(
        item.get("status") in {"pass", "not_applicable"} for item in report if item.get("hard_rule")
    )
    return {
        "hard_fail_count": hard_fail_count,
        "warning_count": counts["warning"],
        "manual_review_count": counts["manual_review"],
        "pass_count": counts["pass"],
        "not_applicable_count": counts["not_applicable"],
        "not_evaluated_count": counts["not_evaluated"],
        "affected_vehicle_count": len(vehicle_ids),
        "affected_cargo_count": len(cargo_ids),
        "highest_severity": highest_severity,
        "executable": hard_fail_count == 0 and hard_rules_complete,
    }
