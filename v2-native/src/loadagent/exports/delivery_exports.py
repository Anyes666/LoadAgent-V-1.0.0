"""Minimal, fact-locked public delivery exports for the operator console.

The optional provider may read the Decision Package, but it can only return
placeholder skeletons; this module owns facts, tables, filenames and the
filesystem transaction. Provider output is validated before local facts are
filled back in.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, Mapping
from uuid import uuid4

from src.loadagent.application.decision_package import json_safe
from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.exports.loading_guide import build_loading_guide_model, write_loading_detail_xlsx
from src.loadagent.exports.loading_guide_pdf import (
    render_loading_guide_pdf as _render_loading_guide_pdf,
)
from src.loadagent.exports.loading_visualization import visualization_html_bytes
from src.loadagent.exports.playwright_pdf_runtime import (
    close_reusable_chromium,
    reusable_chromium,
)
from src.loadagent.application.operator_application import decision_fingerprint
from src.loadagent.presentation.operator_view import build_operator_view, risk_status_label
from src.loadagent.exports.rule_risk_report import RULE_CATALOG


DELIVERY_POLISH_VERSION = "delivery-polish-v6"
REPORT_POLISH_VERSION = "report-polish-v1"
DELIVERY_KIND_LOADING = "loading_list"
DELIVERY_KIND_RISK = "risk_notice"
DELIVERY_KINDS = (DELIVERY_KIND_LOADING, DELIVERY_KIND_RISK)
_TOKEN_RE = re.compile(r"\{\{([a-z_]+)\}\}")
_ILLEGAL_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_BANNED_TEXT = (
    "批准发车",
    "可以发车",
    "放心发车",
    "保证安全",
    "无需复核",
    "修改方案",
    "更换车辆",
    "调整坐标",
    "绝对安全",
    "保证不超",
    "一定行",
    "放心装",
    "随便装",
    "无需检查",
    "不用查",
)

DEFAULT_SKELETONS = {
    DELIVERY_KIND_LOADING: (
        "【当前结论】{{execution_message}}这次共安排 {{placed_count}} 件货、{{vehicle_count}} 辆车；"
        "{{unplaced_statement}}。\n\n"
        "【为什么这样安排】装车位置是按车辆容量、货物尺寸重量、能不能放下和规则检查排出来的。"
        "逐车安排为：{{vehicle_brief}}。现场以报告里的货物编号、车辆编号和坐标为准，不凭经验猜。\n\n"
        "【现场怎么做】{{loading_sequence}}。每装一件，先核对货物编号、车辆编号和装车顺序号；"
        "不换货、不换车、不换位置。\n\n"
        "【重点复核】{{review_focus}}。开工前还要核对任务版本、车厢实际尺寸、地板和包装，"
        "并按报告完成人工审核。{{next_action}}\n\n"
        "【异常时怎么处理】{{exception_action}}"
    ),
    DELIVERY_KIND_RISK: (
        "【当前结论】规则检查记录：必须处理 {{hard_fail_count}} 项，建议检查 {{warning_count}} 项，"
        "现场确认 {{manual_review_count}} 项，还没判断 {{not_evaluated_count}} 项。{{release_boundary}}\n\n"
        "【为什么这样安排】系统把没通过的项目单独列出来，是为了让现场知道要查哪条规则、"
        "哪辆车、哪件货，不是只说一句“注意安全”。当前重点为：{{risk_focus}}。\n\n"
        "【现场怎么做】按风险表逐项核对受影响的车和货，并执行：{{risk_actions}}。"
        "查完记下人员、时间和结果，不能只口头说查过了。\n\n"
        "【重点复核】先核对规则风险报告里的货物编号和车辆编号，再检查车厢、包装、支撑、重心和装卸条件。"
        "{{next_action}}\n\n"
        "【异常时怎么处理】{{exception_action}}"
    ),
}

_BRIEFING_TITLES = (
    "当前结论",
    "为什么这样安排",
    "现场怎么做",
    "重点复核",
    "异常时怎么处理",
)


def _tokens(kind: str) -> tuple[str, ...]:
    if kind not in DEFAULT_SKELETONS:
        raise ValueError("invalid_delivery_kind")
    return tuple(_TOKEN_RE.findall(DEFAULT_SKELETONS[kind]))


def build_delivery_polish_request(kind: str) -> dict:
    """Return an intentionally fact-free provider request payload."""
    return {
        "version": DELIVERY_POLISH_VERSION,
        "report_kind": kind,
        "allowed_placeholders": list(_tokens(kind)),
        "default_skeleton": DEFAULT_SKELETONS[kind],
    }


def validate_polished_skeleton(kind: str, raw: Mapping[str, Any]) -> str:
    """Reject anything except a one-field, token-preserving style skeleton."""
    if not isinstance(raw, Mapping) or set(raw) != {"polished_skeleton"}:
        raise ValueError("delivery_polish_schema_invalid")
    text = raw.get("polished_skeleton")
    if not isinstance(text, str) or not 24 <= len(text.strip()) <= 1600:
        raise ValueError("delivery_polish_text_invalid")
    if any(term in text for term in _BANNED_TEXT):
        raise ValueError("delivery_polish_unsafe_text")
    expected = Counter(_tokens(kind))
    actual = Counter(_TOKEN_RE.findall(text))
    if actual != expected:
        raise ValueError("delivery_polish_placeholder_invalid")
    placeholder_free = _TOKEN_RE.sub("", text)
    if "{{" in placeholder_free or "}}" in placeholder_free:
        raise ValueError("delivery_polish_placeholder_invalid")
    if re.search(r"\d|[A-Za-z]|%|cm|kg|m3|m³", placeholder_free, re.IGNORECASE):
        raise ValueError("delivery_polish_fact_text_forbidden")
    if any(text.count(f"【{title}】") != 1 for title in _BRIEFING_TITLES):
        raise ValueError("delivery_polish_structure_invalid")
    if any(not _TOKEN_RE.search(section["text"]) for section in _briefing_sections(text)):
        raise ValueError("delivery_polish_placeholder_invalid")
    return text.strip()


def _operational_rows(view: dict) -> list[dict]:
    return [row for row in view.get("placed_rows") or [] if isinstance(row, dict)]


def _vehicle_brief(view: dict) -> str:
    rows = _operational_rows(view)
    selected_ids = [str(value) for value in view.get("selected_vehicle_ids") or []]
    summaries = []
    for vehicle_id in selected_ids[:6]:
        vehicle_rows = [row for row in rows if str(row.get("vehicle_id")) == vehicle_id]
        unload_groups = sorted(
            {
                str(row.get("unload_seq"))
                for row in vehicle_rows
                if row.get("unload_seq") is not None
            }
        )
        suffix = f"，卸货顺序组 {'、'.join(unload_groups)}" if unload_groups else ""
        summaries.append(f"{vehicle_id} 装 {len(vehicle_rows)} 件{suffix}")
    remaining = max(len(selected_ids) - len(summaries), 0)
    if remaining:
        summaries.append(f"其余 {remaining} 辆车见逐车清单")
    return "；".join(summaries) or "当前没有可执行车辆安排"


def _loading_sequence(view: dict) -> str:
    rows = _operational_rows(view)
    selected_ids = [str(value) for value in view.get("selected_vehicle_ids") or []]
    summaries = []
    for vehicle_id in selected_ids[:6]:
        vehicle_rows = [row for row in rows if str(row.get("vehicle_id")) == vehicle_id]
        sequences = sorted(
            {
                int(row["load_seq"])
                for row in vehicle_rows
                if isinstance(row.get("load_seq"), (int, float))
            }
        )
        if sequences:
            summaries.append(
                f"{vehicle_id} 按装车顺序号 {sequences[0]} 至 {sequences[-1]} 依次装入"
            )
        else:
            summaries.append(f"{vehicle_id} 按逐件装车明细从上到下执行")
    remaining = max(len(selected_ids) - len(summaries), 0)
    if remaining:
        summaries.append(f"其余 {remaining} 辆车继续按各自逐件清单执行")
    return "；".join(summaries) or "当前没有可执行装车顺序"


def _risk_focus_and_actions(decision: dict) -> tuple[str, str]:
    focus = []
    actions = []
    for row in decision.get("rule_risk_report") or []:
        if not isinstance(row, dict) or row.get("status") in {"pass", "not_applicable"}:
            continue
        catalog = RULE_CATALOG.get(str(row.get("rule_id")), {})
        name = str(catalog.get("rule_name") or row.get("rule_name") or "已记录风险")
        action = (
            str(
                row.get("recommended_action")
                or catalog.get("recommended_action")
                or "按风险表完成现场复核"
            )
            .strip()
            .rstrip("。；、 ")
        )
        if name not in focus:
            focus.append(name)
        if action not in actions:
            actions.append(action)
    return (
        "、".join(focus[:4]) or "当前无额外非通过规则项目",
        "；".join(actions[:4]) or "按装车清单和现场条件完成最终复核",
    )


def _briefing_sections(rendered: str) -> list[dict[str, str]]:
    pattern = re.compile(
        r"【(" + "|".join(re.escape(title) for title in _BRIEFING_TITLES) + r")】"
        r"(.*?)(?=【(?:" + "|".join(re.escape(title) for title in _BRIEFING_TITLES) + r")】|$)",
        re.S,
    )
    return [{"title": title, "text": body.strip()} for title, body in pattern.findall(rendered)]


def _percent_text(value: object) -> str:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "当前报告未提供"
    return f"{float(value) * 100:.1f}%"


def _rule_evidence_text(row: Mapping[str, Any], field: str) -> list[str]:
    values = []
    for evidence in row.get("evidence") or []:
        if not isinstance(evidence, Mapping):
            continue
        text = str(evidence.get(field) or "").strip()
        if text and text not in values:
            values.append(text)
    return values


def _bounded_text(value: object, *, limit: int = 220) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip("；、，。 ") + "……完整原文见风险提示 PDF 对应规则记录。"


def _bounded_ids(values: list[str], *, limit: int = 8) -> str:
    visible = values[:limit]
    remaining = len(values) - len(visible)
    suffix = f"（其余 {remaining} 个见风险提示 PDF 对应规则记录）" if remaining else ""
    return "、".join(visible) + suffix


REPORT_SECTION_IDS = (
    "plan_status",
    "cargo_status",
    "vehicle_usage",
    "operation_sequence",
    "efficiency_cost",
    "rule_summary",
    "review_boundary",
    "detail_guide",
)


def _report_overview_facts(decision: dict) -> dict[str, str]:
    view = build_operator_view(decision)
    presentation = view.get("presentation") or {}
    counts = view.get("counts") or {}
    commercial = view.get("commercial") or {}
    rule_rows = _rule_status_overview(decision)
    status_counts = Counter(row["status"] for row in rule_rows)
    placed_rows = _operational_rows(view)
    vehicle_lines = []
    for vehicle in presentation.get("vehicle_utilization") or []:
        if not isinstance(vehicle, Mapping):
            continue
        weight = (
            _percent_text(vehicle.get("weight_utilization"))
            if vehicle.get("weight_utilization_available")
            else "报告未保留逐车重量利用率"
        )
        vehicle_lines.append(
            f"{str(vehicle.get('vehicle_id') or '未编号车辆')} 装 {int(vehicle.get('placed_count') or 0)} 件，"
            f"体积利用率 {_percent_text(vehicle.get('volume_utilization'))}，重量利用率 {weight}"
        )
    if not vehicle_lines:
        vehicle_lines = [
            f"{vehicle_id} 装 {sum(1 for row in placed_rows if str(row.get('vehicle_id')) == vehicle_id)} 件"
            for vehicle_id in view.get("selected_vehicle_ids") or []
        ]
    visible_vehicle_lines = vehicle_lines[:4]
    remaining_vehicle_count = len(vehicle_lines) - len(visible_vehicle_lines)
    vehicle_summary = "；".join(visible_vehicle_lines)
    if remaining_vehicle_count:
        vehicle_summary += (
            f"；其余 {remaining_vehicle_count} 辆车见本指导书车辆索引、逐车总览及装车明细 XLSX"
        )
    unload_groups = sorted(
        {str(row.get("unload_seq")) for row in placed_rows if row.get("unload_seq") is not None}
    )
    cost_text = (
        f"当前报告记录车辆成本字段为 {commercial.get('vehicle_cost')}；这只是当前字段值，不代表运输免费。"
        if commercial.get("cost_available")
        else "当前报告没有可核对的车辆成本值，不能自行估算。"
    )
    operational = (
        decision.get("operational_decision")
        if isinstance(decision.get("operational_decision"), Mapping)
        else decision
    )
    metrics = operational.get("metrics") if isinstance(operational.get("metrics"), Mapping) else {}
    solver_text = str(metrics.get("solver") or "当前报告未提供求解器名称")
    elapsed = metrics.get("elapsed_ms")
    elapsed_text = f"{elapsed} 毫秒" if isinstance(elapsed, (int, float)) else "当前报告未提供"
    return {
        "status_label": str(
            presentation.get("status_label") or view.get("decision_status") or "未提供"
        ),
        "execution_message": str(presentation.get("execution_message") or "当前报告未提供执行结论"),
        "executable_label": "是" if view.get("executable", True) else "否",
        "trace_id": str(view.get("trace_id") or decision.get("trace_id") or "未提供"),
        "cargo_count": str(int(counts.get("cargo", 0) or 0)),
        "placed_count": str(int(counts.get("placed", 0) or 0)),
        "unplaced_count": str(int(counts.get("unplaced", 0) or 0)),
        "completion_rate": _percent_text(commercial.get("completion_ratio")),
        "vehicle_count": str(len(view.get("selected_vehicle_ids") or [])),
        "vehicle_brief": vehicle_summary,
        "loading_sequence": _loading_sequence(view),
        "unload_groups": "、".join(unload_groups) if unload_groups else "未提供",
        "volume_utilization": _percent_text(commercial.get("volume_utilization")),
        "weight_utilization": _percent_text(commercial.get("weight_utilization")),
        "cost_text": cost_text,
        "solver_text": solver_text,
        "elapsed_text": elapsed_text,
        "rule_count": str(len(rule_rows)),
        "pass_count": str(status_counts["pass"]),
        "fail_count": str(status_counts["fail"]),
        "warning_count": str(status_counts["warning"]),
        "manual_review_count": str(status_counts["manual_review"]),
        "not_evaluated_count": str(status_counts["not_evaluated"]),
        "not_applicable_count": str(status_counts["not_applicable"]),
        "review_message": str(presentation.get("review_message") or "当前报告未提供审核结论"),
        "next_action": str(presentation.get("next_action") or "按规则报告完成复核").rstrip("。"),
    }


def _report_overview_default_skeletons() -> dict[str, str]:
    return {
        "plan_status": (
            "当前记录为“{{status_label}}”。{{execution_message}} "
            "可执行字段：{{executable_label}}；追溯编号：{{trace_id}}。"
        ),
        "cargo_status": (
            "本单共 {{cargo_count}} 件；已安排 {{placed_count}} 件，未装 {{unplaced_count}} 件，"
            "完成率 {{completion_rate}}。逐件的车辆、坐标、方向和顺序看“货物明细”。"
        ),
        "vehicle_usage": (
            "共使用 {{vehicle_count}} 辆车：{{vehicle_brief}}。这些数字来自当前方案的逐车放置记录。"
        ),
        "operation_sequence": (
            "{{loading_sequence}}。报告中的卸货顺序组为 {{unload_groups}}；每件货都要核对货物编号、"
            "车辆编号、装车顺序号和卸货组，不能只看这段摘要。"
        ),
        "efficiency_cost": (
            "当前决策包记录整体体积利用率 {{volume_utilization}}，"
            "整体重量利用率 {{weight_utilization}}。{{cost_text}}"
            "本次求解器为 {{solver_text}}，计算耗时 {{elapsed_text}}；"
            "这些值只代表当前方案，不代表全局最优。"
        ),
        "rule_summary": (
            "规则报告共 {{rule_count}} 项：{{pass_count}} 项通过、{{fail_count}} 项必须处理、"
            "{{warning_count}} 项建议检查、{{manual_review_count}} 项现场确认、"
            "{{not_evaluated_count}} 项尚未判断、{{not_applicable_count}} 项当前不适用。"
            "通过、不适用和未判断是三种不同状态，下面逐项列出。"
        ),
        "review_boundary": (
            "{{review_message}} 推荐下一步：{{next_action}}。"
            "现场与清单不一致、对象无法确认或检查结果异常时，停止操作并上报；"
            "不能自己改车、改坐标或跳过规则。"
        ),
        "detail_guide": (
            "逐件货物和未装原因看“货物明细”；车辆方案与利用率看“结果总览/方案比较”；"
            "坐标和方向看“空间可视化/装车指导书”；全部规则证据看规则风险和导出的风险报告。"
        ),
    }


def _report_overview_specs(facts: Mapping[str, str]) -> list[dict[str, object]]:
    titles = {
        "plan_status": "方案现在是什么状态",
        "cargo_status": "货物装完了没有",
        "vehicle_usage": "用了哪些车、每辆车装多少",
        "operation_sequence": "现场按什么顺序装卸",
        "efficiency_cost": "装载效率和成本怎么看",
        "rule_summary": "14 项安全规则查得怎么样",
        "review_boundary": "审核、放行和异常边界",
        "detail_guide": "详细数据去哪里核对",
    }
    del facts
    defaults = _report_overview_default_skeletons()
    return [
        {
            "section_id": section_id,
            "title": titles[section_id],
            "allowed_placeholders": list(_TOKEN_RE.findall(defaults[section_id])),
            "default_skeleton": defaults[section_id],
        }
        for section_id in REPORT_SECTION_IDS
    ]


def validate_report_section_skeleton(spec: Mapping[str, object], raw: Mapping[str, object]) -> str:
    if not isinstance(raw, Mapping) or set(raw) != {"polished_skeleton"}:
        raise ValueError("report_polish_schema_invalid")
    text = raw.get("polished_skeleton")
    if not isinstance(text, str) or not 12 <= len(text.strip()) <= 1800:
        raise ValueError("report_polish_text_invalid")
    if any(term in text for term in _BANNED_TEXT):
        raise ValueError("report_polish_unsafe_text")
    allowed = [str(item) for item in spec.get("allowed_placeholders") or ()]
    actual = Counter(_TOKEN_RE.findall(text))
    expected = Counter(allowed)
    if actual != expected:
        raise ValueError("report_polish_placeholder_invalid")
    placeholder_free = _TOKEN_RE.sub("", text)
    if "{{" in placeholder_free or "}}" in placeholder_free:
        raise ValueError("report_polish_placeholder_invalid")
    if re.search(r"\d|[A-Za-z]|%|cm|kg|m3|m³", placeholder_free, re.IGNORECASE):
        raise ValueError("report_polish_fact_text_forbidden")
    return text.strip()


def _report_section_payload(value: object) -> Mapping[str, object]:
    if isinstance(value, str):
        return {"polished_skeleton": value}
    if isinstance(value, Mapping) and set(value) == {"polished_skeleton"}:
        return value
    raise ValueError("report_polish_schema_invalid")


def validate_report_polish_sections(
    raw: Mapping[str, object], specs: list[dict[str, object]]
) -> dict[str, str]:
    if not isinstance(raw, Mapping) or set(raw) != {"sections"}:
        raise ValueError("report_polish_schema_invalid")
    sections = raw.get("sections")
    if not isinstance(sections, Mapping) or set(sections) != set(REPORT_SECTION_IDS):
        raise ValueError("report_polish_sections_invalid")
    by_id = {str(spec["section_id"]): spec for spec in specs}
    result = {}
    for section_id in REPORT_SECTION_IDS:
        result[section_id] = validate_report_section_skeleton(
            by_id[section_id], _report_section_payload(sections[section_id])
        )
    return result


def _report_polish_package_view(decision: dict) -> dict:
    """Compact package view for the report-polish provider call.

    The phase-3 explanation narrative can reach hundreds of KB and is never
    needed to polish placeholder skeletons; dropping it keeps provider payloads
    small and cuts timeout failures on large batches.
    """
    view = dict(decision)
    operational = view.get("operational_decision")
    if isinstance(operational, dict) and "explanation" in operational:
        operational = {key: value for key, value in operational.items() if key != "explanation"}
        view["operational_decision"] = operational
    return view


def build_report_polish_request(
    decision: dict, raw_context: Mapping[str, Any] | None = None
) -> dict:
    facts = _report_overview_facts(decision)
    payload = {
        "version": REPORT_POLISH_VERSION,
        "sections": _report_overview_specs(facts),
        "fact_context": facts,
        "decision_package": _report_polish_package_view(decision),
    }
    if raw_context is not None:
        payload["raw_inputs"] = raw_context
    return payload


def render_report_overview(
    decision: dict, polished_sections: Mapping[str, str] | None = None
) -> list[dict[str, str]]:
    facts = _report_overview_facts(decision)
    defaults = _report_overview_default_skeletons()
    result = []
    for spec in _report_overview_specs(facts):
        section_id = str(spec["section_id"])
        skeleton = (
            polished_sections.get(section_id)
            if polished_sections is not None
            else defaults[section_id]
        )
        if polished_sections is not None:
            validate_report_section_skeleton(spec, {"polished_skeleton": skeleton})
        text = _TOKEN_RE.sub(lambda match: str(facts[match.group(1)]), skeleton)
        result.append({"title": str(spec["title"]), "text": text})
    return result


def _affected_text(row: Mapping[str, Any], *, complete: bool = False) -> str:
    vehicle_ids = [str(value) for value in row.get("vehicle_ids") or [] if str(value)]
    cargo_ids = [
        str(value)
        for value in row.get("cargo_ids") or []
        if str(value) and str(value).lower() != "all"
    ]
    parts = []
    if vehicle_ids:
        parts.append("车辆 " + ("、".join(vehicle_ids) if complete else _bounded_ids(vehicle_ids)))
    if cargo_ids:
        parts.append("货物 " + ("、".join(cargo_ids) if complete else _bounded_ids(cargo_ids)))
    return "；".join(parts) or "规则记录未绑定具体车辆或货物编号"


def _check_scope(category: object, rule_id: object = "") -> str:
    specific = {
        "R007": "重货是否放在底层、下层货能不能承重，以及现场绑扎是否可靠",
        "R008": "货物前后左右是否平衡、实测重心、车轴承重和绑扎是否还在安全范围",
        "R011": "每辆车空间装了多少、车型容量够不够，以及能不能换小车、拼车或补货",
    }.get(str(rule_id))
    if specific:
        return specific
    return {
        "weight": "车辆核定载重、实际装载重量和车轴承重",
        "geometry": "车厢有效尺寸、货物实际尺寸、方向和位置",
        "operation": "货物属性、方向、装载率和现场固定条件",
        "support": "上下接触面、承重能力、禁压要求和支撑情况",
        "sequence": "装卸顺序、目的地批次和是否需要倒箱",
        "stability": "重货底置、前后左右分布、重心、支撑和绑扎",
    }.get(str(category), "规则涉及的车辆、货物和现场条件")


def _evidence_rows(row: Mapping[str, Any]) -> list[dict[str, str | int]]:
    rows = []
    for index, evidence in enumerate(row.get("evidence") or [], 1):
        if not isinstance(evidence, Mapping):
            continue
        rows.append(
            {
                "sequence": index,
                "fact": str(evidence.get("problem") or "当前证据记录未提供问题说明"),
                "action": str(evidence.get("suggestion") or "按本规则建议完成现场复核"),
            }
        )
    return rows


def _check_details(decision: dict, *, complete: bool = False) -> list[dict[str, Any]]:
    details = []
    for row in decision.get("rule_risk_report") or []:
        if not isinstance(row, Mapping) or row.get("status") in {"pass", "not_applicable"}:
            continue
        rule_id = str(row.get("rule_id") or "")
        catalog = RULE_CATALOG.get(rule_id, {})
        status = str(row.get("status") or "not_evaluated")
        problems = _rule_evidence_text(row, "problem")
        suggestions = _rule_evidence_text(row, "suggestion")
        affected = _affected_text(row, complete=complete)
        if status == "not_evaluated":
            why = (
                "当前 Decision Package 没有完成该规则判断的证据；这不能说明已经发生问题，"
                "也不能说明已经通过；只能说明本项还没有明确结论。"
            )
            action = "补齐该规则所需的货物、车辆或现场信息后重新检查，并保留明确判断记录。"
            stop_condition = "在得到明确判断前不得当作已经通过；若该项属于硬规则，不得放行。"
        else:
            why = "；".join(problems) or str(
                row.get("risk_description")
                or catalog.get("risk_description")
                or "规则引擎记录了需要复核的项目。"
            )
            action = "；".join(suggestions) or str(
                row.get("recommended_action")
                or catalog.get("recommended_action")
                or "按规则报告完成现场复核。"
            )
            if status == "fail":
                stop_condition = "这是必须处理项；处理完成并重新通过规则检查前不得执行或放行。"
            elif status == "manual_review":
                stop_condition = "完成人工确认并留下审核记录前，不得把本项当作已经通过。"
            else:
                stop_condition = (
                    "警告本身不等于硬规则失败；但若现场复核与方案不一致、无法确认或发现异常，"
                    "必须停止当前操作并上报。"
                )
        if complete and status != "not_evaluated" and len(_evidence_rows(row)) > 8:
            why = str(
                row.get("risk_description")
                or catalog.get("risk_description")
                or "规则引擎记录了需要复核的项目；完整逐条事实见下表。"
            )
            action = str(
                row.get("recommended_action")
                or catalog.get("recommended_action")
                or "按下方逐条建议完成现场复核。"
            )
        details.append(
            {
                "rule_id": rule_id,
                "rule_name": str(row.get("rule_name") or catalog.get("rule_name") or "未命名规则"),
                "status": status,
                "status_label": risk_status_label(status),
                "what_to_check": f"先核对{affected}，再检查{_check_scope(row.get('category') or catalog.get('category'), rule_id)}。",
                "why": why if complete else _bounded_text(why),
                "impact": str(
                    row.get("operational_impact")
                    or catalog.get("operational_impact")
                    or "当前报告未提供进一步影响说明。"
                )
                if complete
                else _bounded_text(
                    row.get("operational_impact")
                    or catalog.get("operational_impact")
                    or "当前报告未提供进一步影响说明。"
                ),
                "affected": affected,
                "action": action if complete else _bounded_text(action),
                "stop_condition": stop_condition,
                "evidence_rows": _evidence_rows(row) if complete else [],
                "fact_basis": (
                    f"{str(row.get('source') or 'RuleEngine')} / "
                    f"{str(row.get('evaluation_scope') or '当前规则报告')} / "
                    f"{str(row.get('confidence') or '未标注置信方式')}"
                ),
            }
        )
    return details


def _rule_status_overview(decision: dict, *, complete: bool = False) -> list[dict[str, str]]:
    rows = []
    for row in decision.get("rule_risk_report") or []:
        if not isinstance(row, Mapping):
            continue
        rule_id = str(row.get("rule_id") or "")
        catalog = RULE_CATALOG.get(rule_id, {})
        status = str(row.get("status") or "not_evaluated")
        problems = _rule_evidence_text(row, "problem")
        if status == "pass":
            summary = "本次规则记录为通过。"
        elif status == "not_applicable":
            summary = "当前货物条件下不适用；该项没有作为通过项。"
        elif status == "not_evaluated":
            summary = "系统没有完成本项判断，不能当作通过。"
        else:
            summary = "；".join(problems) or str(
                row.get("risk_description")
                or catalog.get("risk_description")
                or "本项需要进一步复核。"
            )
        if complete and status not in {"pass", "not_applicable", "not_evaluated"}:
            summary = str(
                row.get("risk_description")
                or catalog.get("risk_description")
                or "本项完整逐条事实与处理建议见前文对应规则表。"
            )
        rows.append(
            {
                "rule_id": rule_id,
                "rule_name": str(row.get("rule_name") or catalog.get("rule_name") or "未命名规则"),
                "status": status,
                "status_label": risk_status_label(status),
                "plain_summary": summary if complete else _bounded_text(summary, limit=140),
            }
        )
    return rows


def _report_overview(decision: dict) -> list[dict[str, str]]:
    return render_report_overview(decision)


def _risk_counts(decision: dict) -> dict:
    report = decision.get("rule_risk_report") or []
    counts = {name: 0 for name in ("fail", "warning", "manual_review", "not_evaluated")}
    for row in report:
        if isinstance(row, dict) and row.get("status") in counts:
            counts[str(row["status"])] += 1
    if not report:
        view = build_operator_view(decision)
        counts["fail"] = int((view.get("counts") or {}).get("hard_fail", 0) or 0)
        counts["warning"] = int((view.get("counts") or {}).get("warning", 0) or 0)
    return counts


def _facts(decision: dict, kind: str) -> dict[str, str]:
    view = build_operator_view(decision)
    presentation = view.get("presentation") or {}
    counts = view.get("counts") or {}
    risk_focus, risk_actions = _risk_focus_and_actions(decision)
    if kind == DELIVERY_KIND_LOADING:
        unplaced_count = int(counts.get("unplaced", 0) or 0)
        unplaced_statement = (
            "没有未装货物"
            if unplaced_count == 0
            else f"还有 {unplaced_count} 件未装，必须隔离，不许混进这次清单"
        )
        exception_action = (
            f"发现清单外货物、车辆不符、尺寸包装变化或坐标无法执行时，立即停止当前操作并上报；"
            f"本方案另有 {unplaced_count} 件未装，必须隔离标识并另行处理。"
            if unplaced_count
            else "发现清单外货物、车辆不符、尺寸包装变化或坐标无法执行时，立即停止当前操作，保留现场状态并上报调度员重新确认。"
        )
        return {
            "execution_message": str(
                presentation.get("execution_message")
                or presentation.get("headline")
                or "请按当前方案执行前复核。"
            ),
            "placed_count": str(int(counts.get("placed", 0) or 0)),
            "unplaced_count": str(unplaced_count),
            "unplaced_statement": unplaced_statement,
            "vehicle_count": str(
                int(counts.get("vehicle", len(view.get("selected_vehicle_ids") or [])) or 0)
            ),
            "vehicle_brief": _vehicle_brief(view),
            "loading_sequence": _loading_sequence(view),
            "review_focus": risk_focus,
            "exception_action": exception_action,
            "next_action": str(
                presentation.get("next_action")
                or presentation.get("review_message")
                or "请按下方清单逐车操作。"
            ),
        }
    risk = _risk_counts(decision)
    blocking = risk["fail"] + risk["not_evaluated"]
    release_boundary = (
        "存在必须处理或尚未判断事项，处理完成前不得进入现场执行。"
        if blocking
        else "当前没有硬规则失败，但仍需完成建议检查、现场确认和正式审核。"
    )
    return {
        "hard_fail_count": str(risk["fail"]),
        "warning_count": str(risk["warning"]),
        "manual_review_count": str(risk["manual_review"]),
        "not_evaluated_count": str(risk["not_evaluated"]),
        "risk_focus": risk_focus,
        "risk_actions": risk_actions,
        "release_boundary": release_boundary,
        "exception_action": "现场情况与报告不一致、风险对象无法确认或检查结果异常时，立即停止当前操作，拍照记录并上报调度员；不得自行改坐标、换车或跳过规则。",
        "next_action": str(
            presentation.get("next_action")
            or presentation.get("review_message")
            or "请按下方风险表完成现场处理。"
        ),
    }


def _fact_basis(decision: dict, kind: str) -> list[dict[str, str]]:
    """Return the locally locked facts that support the public explanation."""
    facts = _facts(decision, kind)
    if kind == DELIVERY_KIND_LOADING:
        return [
            {
                "事实项": "已安排货物",
                "事实值": f"{facts['placed_count']} 件",
                "本地来源": "当前方案装载结果",
            },
            {
                "事实项": "使用车辆",
                "事实值": f"{facts['vehicle_count']} 辆",
                "本地来源": "当前方案车辆选择结果",
            },
            {
                "事实项": "未装货物",
                "事实值": f"{facts['unplaced_count']} 件",
                "本地来源": "当前方案未装清单",
            },
        ]
    return [
        {
            "事实项": "必须处理",
            "事实值": f"{facts['hard_fail_count']} 项",
            "本地来源": "规则风险报告",
        },
        {
            "事实项": "建议检查",
            "事实值": f"{facts['warning_count']} 项",
            "本地来源": "规则风险报告",
        },
        {
            "事实项": "现场确认",
            "事实值": f"{facts['manual_review_count']} 项",
            "本地来源": "规则风险报告",
        },
        {
            "事实项": "尚未判断",
            "事实值": f"{facts['not_evaluated_count']} 项",
            "本地来源": "规则风险报告",
        },
        {"事实项": "重点关注", "事实值": facts["risk_focus"], "本地来源": "非通过规则项目"},
    ]


def render_delivery_summary(
    decision: dict,
    kind: str,
    skeleton: str | None = None,
    *,
    source: str = "local_template",
    fallback_reason: str | None = None,
    report_overview: list[dict[str, str]] | None = None,
    report_overview_source: str = "local_template",
    report_overview_fallback_reason: str | None = None,
) -> dict:
    skeleton = skeleton or DEFAULT_SKELETONS[kind]
    skeleton = validate_polished_skeleton(kind, {"polished_skeleton": skeleton})
    facts = _facts(decision, kind)
    rendered = _TOKEN_RE.sub(lambda match: facts[match.group(1)], skeleton)
    short_text = (
        f"{facts['execution_message']}已安排 {facts['placed_count']} 件、{facts['vehicle_count']} 辆车，"
        f"未装 {facts['unplaced_count']} 件；开工前必须核对任务版本、车辆和货物编号。"
        if kind == DELIVERY_KIND_LOADING
        else f"风险汇总：必须处理 {facts['hard_fail_count']} 项、建议检查 {facts['warning_count']} 项、"
        f"现场确认 {facts['manual_review_count']} 项、尚未判断 {facts['not_evaluated_count']} 项。"
    )
    return {
        "report_kind": kind,
        "decision_fingerprint": decision_fingerprint(decision),
        "source": source,
        "fallback_reason": fallback_reason,
        "skeleton": skeleton,
        "rendered_text": rendered,
        "short_text": short_text,
        "briefing_sections": _briefing_sections(rendered),
        "report_overview": report_overview
        if report_overview is not None
        else _report_overview(decision),
        "report_overview_source": report_overview_source,
        "report_overview_fallback_reason": report_overview_fallback_reason,
        "rule_status_overview": _rule_status_overview(
            decision, complete=kind == DELIVERY_KIND_RISK
        ),
        "check_details": _check_details(decision, complete=kind == DELIVERY_KIND_RISK),
        "fact_basis": _fact_basis(decision, kind),
    }


def generate_report_polish(
    decision: dict, provider: Any, raw_context: Mapping[str, Any] | None = None
) -> dict:
    request = build_report_polish_request(decision, raw_context)
    raw = provider.propose_report_polish(request)
    sections = validate_report_polish_sections(raw, request["sections"])
    return {
        "version": REPORT_POLISH_VERSION,
        "sections": sections,
        "source": "deepseek_style_skeleton",
        "overview": render_report_overview(decision, sections),
    }


def generate_delivery_polish(
    decision: dict, provider: Any = None, raw_context: Mapping[str, Any] | None = None
) -> dict:
    """Produce both summaries; every provider failure falls back independently."""
    report_polish = None
    report_fallback = None
    if provider is not None and callable(getattr(provider, "propose_report_polish", None)):
        try:
            report_polish = generate_report_polish(decision, provider, raw_context)
        except Exception as exc:
            report_polish = None
            report_fallback = f"report_polish_fallback:{type(exc).__name__}"
    report_overview = report_polish["overview"] if report_polish is not None else None
    report_overview_source = (
        report_polish["source"] if report_polish is not None else "local_template"
    )
    items: dict[str, dict] = {}
    for kind in DELIVERY_KINDS:
        fallback_reason = "provider_not_requested" if provider is None else None
        skeleton = DEFAULT_SKELETONS[kind]
        source = "local_template"
        if provider is not None:
            try:
                proposed = provider.propose_delivery_polish(build_delivery_polish_request(kind))
                skeleton = validate_polished_skeleton(kind, proposed)
                source = "deepseek_style_skeleton"
            except Exception as exc:  # provider is optional, local facts remain usable
                fallback_reason = f"provider_fallback:{type(exc).__name__}"
        items[kind] = render_delivery_summary(
            decision,
            kind,
            skeleton,
            source=source,
            fallback_reason=fallback_reason,
            report_overview=report_overview,
            report_overview_source=report_overview_source,
            report_overview_fallback_reason=report_fallback,
        )
    return {
        "version": DELIVERY_POLISH_VERSION,
        "decision_fingerprint": decision_fingerprint(decision),
        "items": items,
    }


def ensure_delivery_polish_current(polish: Mapping[str, Any] | None, decision: dict) -> bool:
    return bool(
        isinstance(polish, Mapping)
        and polish.get("version") == DELIVERY_POLISH_VERSION
        and polish.get("decision_fingerprint") == decision_fingerprint(decision)
        and isinstance(polish.get("items"), Mapping)
        and set(polish["items"]) == set(DELIVERY_KINDS)
    )


def resolve_delivery_polish(
    decision: dict,
    polish: Mapping[str, Any] | None = None,
    provider: Any = None,
    raw_context: Mapping[str, Any] | None = None,
) -> dict:
    """Reuse a current explanation or generate one with the authorized provider."""
    if ensure_delivery_polish_current(polish, decision):
        return dict(polish)
    return generate_delivery_polish(decision, provider, raw_context)


def sanitize_batch_label(value: object) -> str:
    label = _ILLEGAL_FILENAME.sub("_", str(value or "")).strip(" ._")
    label = re.sub(r"\s+", " ", label)
    return (label or "当前货物批次")[:48]


def default_batch_label(decision: dict) -> str:
    names: list[str] = []
    for row in list(decision.get("result_df") or []) + list(decision.get("unplaced_df") or []):
        if isinstance(row, dict):
            name = str(row.get("cargo_name") or row.get("name") or "").strip()
            if name and name not in names:
                names.append(name)
    if len(names) == 1:
        return sanitize_batch_label(names[0])
    if names:
        return sanitize_batch_label(f"{names[0]}等{len(names)}种货物")
    return "当前货物批次"


def _table(rows: list[dict]) -> str:
    if not rows:
        return "<p>无对应记录。</p>"
    columns = list(rows[0])
    head = "".join(f"<th>{escape(str(column))}</th>" for column in columns)
    body = "".join(
        "<tr>"
        + "".join(f"<td>{escape(str(row.get(column, '未提供')))}</td>" for column in columns)
        + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _risk_rows(decision: dict) -> list[dict]:
    rows = []
    for risk in decision.get("rule_risk_report") or []:
        if not isinstance(risk, dict) or risk.get("status") == "pass":
            continue
        catalog = RULE_CATALOG.get(str(risk.get("rule_id")), {})
        cargo = "、".join(str(item) for item in risk.get("cargo_ids") or []) or "未提供"
        vehicle = "、".join(str(item) for item in risk.get("vehicle_ids") or []) or "未提供"
        rows.append(
            {
                "风险事项": catalog.get("rule_name") or "已记录风险",
                "现场结论": risk_status_label(risk.get("status")),
                "影响对象": f"货物：{cargo}；车辆：{vehicle}",
                "现场动作": catalog.get("recommended_action") or "请人工复核。",
                "判断状态": (
                    "当前规则不适用，未作为通过项"
                    if risk.get("status") == "not_applicable"
                    else "系统尚未完成判断"
                    if risk.get("status") == "not_evaluated"
                    else "已记录"
                ),
            }
        )
    if not rows:
        rows.append(
            {
                "风险事项": "当前无额外风险记录",
                "现场结论": "已记录",
                "影响对象": "未提供",
                "现场动作": "仍请按装车清单执行现场复核。",
                "判断状态": "已记录",
            }
        )
    return rows


def _report_identity(
    decision: dict,
    value: Mapping[str, Any] | None,
) -> dict[str, Any]:
    fingerprint = decision_fingerprint(decision)
    identity = dict(value or {})
    supplied = str(identity.get("decision_fingerprint") or fingerprint)
    if supplied != fingerprint:
        raise ValueError("report_identity_fingerprint_mismatch")
    return {
        "task_id": str(identity.get("task_id") or "未绑定任务"),
        "version_no": identity.get("version_no"),
        "trace_id": str(identity.get("trace_id") or decision.get("trace_id") or ""),
        "decision_fingerprint": fingerprint,
        "result_sha256": str(identity.get("result_sha256") or ""),
        "safety_status": str(identity.get("safety_status") or "未提供"),
        "review_eligible": bool(identity.get("review_eligible")),
        "planning_gate_passed": bool(identity.get("planning_gate_passed")),
        "field_release_status": str(
            identity.get("field_release_status") or "AWAITING_FIELD_EVIDENCE"
        ),
        "release_allowed": bool(identity.get("release_allowed")),
    }


def _identity_token(identity: Mapping[str, Any]) -> str:
    task_id = sanitize_batch_label(identity.get("task_id") or "未绑定任务")
    version = identity.get("version_no")
    return f"{task_id}_V{int(version)}" if version is not None else task_id


def _walkthrough_html(summary: Mapping[str, Any]) -> str:
    overview = "".join(
        "<section class='overview-card'>"
        f"<h3>{escape(str(section.get('title') or '报告说明'))}</h3>"
        f"<p>{escape(str(section.get('text') or ''))}</p>"
        "</section>"
        for section in summary.get("report_overview") or []
    )
    check_rows = []
    for index, detail in enumerate(summary.get("check_details") or [], 1):
        evidence_rows = [
            {
                "序号": row.get("sequence"),
                "事实记录": row.get("fact") or "当前证据记录未提供问题说明",
                "现场处理建议": row.get("action") or "按本规则建议完成现场复核",
            }
            for row in detail.get("evidence_rows") or []
            if isinstance(row, Mapping)
        ]
        evidence_html = (
            "<section class='evidence-block'>"
            f"<h3>{escape(str(detail.get('rule_id') or ''))} · 完整逐条事实与处理建议（{len(evidence_rows)} 条）</h3>"
            "<p class='source'>以下逐条记录直接来自当前 Decision Package 的规则证据；未做省略或模型改写。</p>"
            + _table(evidence_rows)
            + "</section>"
            if evidence_rows
            else ""
        )
        check_rows.append(
            "<section class='check-card'>"
            f"<h3>{index}. {escape(str(detail.get('rule_id') or ''))} · {escape(str(detail.get('rule_name') or '检查项'))}</h3>"
            f"<p class='check-status'><b>检查结论：</b>{escape(str(detail.get('status_label') or '未提供'))}</p>"
            f"<p><b>要检查什么：</b>{escape(str(detail.get('what_to_check') or ''))}</p>"
            f"<p><b>为什么需要检查（当前记录）：</b>{escape(str(detail.get('why') or ''))}</p>"
            f"<p><b>可能影响：</b>{escape(str(detail.get('impact') or ''))}</p>"
            f"<p><b>影响对象：</b>{escape(str(detail.get('affected') or ''))}</p>"
            f"<p><b>现场怎么处理：</b>{escape(str(detail.get('action') or ''))}</p>"
            f"<p><b>什么情况下必须停：</b>{escape(str(detail.get('stop_condition') or ''))}</p>"
            f"<small>事实依据：{escape(str(detail.get('fact_basis') or ''))}</small>"
            "</section>" + evidence_html
        )
    checks = (
        "".join(check_rows)
        or "<p class='no-checks'>当前规则报告没有必须处理、建议检查、现场确认或尚未判断项目。</p>"
    )
    rule_rows = [
        {
            "规则": f"{row.get('rule_id') or ''} · {row.get('rule_name') or ''}",
            "本次状态": row.get("status_label") or "未提供",
            "人话说明": row.get("plain_summary") or "",
        }
        for row in summary.get("rule_status_overview") or []
    ]
    report_source_label = (
        "DeepSeek 通俗润色"
        if summary.get("report_overview_source") == "deepseek_style_skeleton"
        else "本地事实模板"
    )
    return (
        "<h2>整份报告先用人话说一遍</h2>"
        "<p class='source'>以下内容覆盖当前报告主要栏目；业务事实均由本地 Decision Package 和规则报告填入。</p>"
        f"<p class='source'>文案来源：{report_source_label}；事实来源：本地 Decision Package。</p>"
        f"<div class='overview-grid'>{overview}</div>"
        f"<h2>需要处理或检查的项目：{len(check_rows)} 项</h2>{checks}"
        "<h2>14 项规则检查全貌</h2>"
        "<p class='source'>全部规则都列出；通过、当前不适用和尚未判断不会混为一谈。</p>"
        + _table(rule_rows)
    )


def _html_document(
    title: str,
    summary: dict,
    sections: list[tuple[str, list[dict]]],
    report_identity: Mapping[str, Any] | None = None,
) -> str:
    llm_used = summary.get("source") == "deepseek_style_skeleton"
    source = (
        "已调用 DeepSeek（仅润色无事实占位骨架）"
        if llm_used
        else "本次未调用 LLM，使用本地事实模板"
    )
    identity = dict(report_identity or {})
    version = identity.get("version_no")
    version_label = f"V{int(version)}" if version is not None else "未绑定版本"
    fingerprint = str(identity.get("decision_fingerprint") or summary["decision_fingerprint"])
    result_hash = str(identity.get("result_sha256") or "")
    release_allowed = bool(identity.get("release_allowed"))
    release_label = "现场签字放行已生效" if release_allowed else "现场放行未授权，禁止发车"
    review_label = "可提交人工审核" if identity.get("review_eligible") else "不可提交审核"
    planning_label = "通过" if identity.get("planning_gate_passed") else "未通过"
    identity_html = (
        "<section class='identity'>"
        f"<strong>任务：{escape(str(identity.get('task_id') or '未绑定任务'))}</strong>"
        f"<strong>版本：{escape(version_label)}</strong>"
        f"<strong>安全状态：{escape(str(identity.get('safety_status') or '未提供'))}</strong>"
        f"<strong>审核资格：{escape(review_label)}</strong>"
        f"<strong>规划安全门禁：{escape(planning_label)}</strong>"
        f"<strong>现场放行状态：{escape(str(identity.get('field_release_status') or 'AWAITING_FIELD_EVIDENCE'))}</strong>"
        f"<span class='identity-wide'>技术追溯编号：{escape(str(identity.get('trace_id') or ''))}</span>"
        f"<span class='identity-wide'>方案指纹：{escape(fingerprint)}</span>"
        f"<span class='identity-wide'>版本结果哈希：{escape(result_hash)}</span>"
        f"<b class='release'>{escape(release_label)}</b>"
        "</section>"
    )
    briefing_html = "".join(
        "<section class='briefing-section'>"
        f"<h3>{escape(str(section.get('title') or '现场说明'))}</h3>"
        f"<p>{escape(str(section.get('text') or ''))}</p>"
        "</section>"
        for section in list(summary.get("briefing_sections") or [])
    )
    if not briefing_html:
        briefing_html = f"<p>{escape(str(summary['rendered_text']))}</p>"
    section_html = "".join(f"<h2>{escape(name)}</h2>{_table(rows)}" for name, rows in sections)
    return f"""<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>{escape(title)}</title>
<style>@page{{size:A4;margin:14mm}}body{{font-family:'Microsoft YaHei','Noto Sans CJK SC',sans-serif;color:#172033;font-size:10pt}}h1{{font-size:20pt}}h2{{font-size:14pt;margin-top:20px;page-break-after:avoid}}.identity{{display:grid;grid-template-columns:repeat(3,1fr);gap:5px 12px;padding:10px;border:1px solid #cbd5e1;background:#f8fafc;font-size:8.5pt;overflow-wrap:anywhere}}.identity-wide{{grid-column:1/-1;font-family:monospace}}.identity .release{{grid-column:1/-1;color:#b91c1c}}.overview-grid{{display:grid;grid-template-columns:1fr 1fr;gap:8px}}.overview-card{{border:1px solid #cbd5e1;background:#f8fafc;padding:8px;page-break-inside:avoid}}.overview-card h3,.check-card h3,.evidence-block h3{{color:#1d4ed8;font-size:11pt;margin:0 0 4px}}.overview-card p,.check-card p{{margin:3px 0;line-height:1.55}}.check-card{{border:1px solid #cbd5e1;border-left:4px solid #f59e0b;padding:10px;margin:8px 0;page-break-inside:avoid}}.check-status{{background:#fffbeb;padding:5px}}.check-card small{{color:#64748b}}.evidence-block{{margin:10px 0 18px;break-before:auto}}.evidence-block table{{font-size:8.5pt}}.evidence-block th:first-child,.evidence-block td:first-child{{width:8%;text-align:center}}.evidence-block th:nth-child(2),.evidence-block td:nth-child(2){{width:38%}}.no-checks{{padding:10px;background:#ecfdf5;color:#047857}}.briefing{{border-left:4px solid #2563eb;background:#f8fafc;padding:5px 14px 8px;line-height:1.65}}.briefing-section{{page-break-inside:avoid;border-bottom:1px solid #dbe4ee;padding:7px 0}}.briefing-section:last-child{{border-bottom:0}}.briefing-section h3{{color:#1d4ed8;font-size:11pt;margin:0 0 3px}}.briefing-section p{{margin:0}}.source{{color:#64748b;font-size:9pt;line-height:1.6}}table{{width:100%;border-collapse:collapse;table-layout:fixed}}thead{{display:table-header-group}}th,td{{border:1px solid #cbd5e1;padding:6px;vertical-align:top;overflow-wrap:anywhere}}th{{background:#e2e8f0}}tr{{page-break-inside:avoid}}</style>
<body><h1>{escape(title)}</h1>{identity_html}{_walkthrough_html(summary)}<h2>班前交底解读</h2><p class='source'>调用状态：{source}。模型不接收货物明细、坐标、规则记录或决策结果，也不能修改方案；下列事实值均由本地程序在模型返回后填入。</p><div class='briefing'>{briefing_html}</div><h2>解释依据（本地锁定）</h2>{_table(list(summary.get("fact_basis") or []))}{section_html}</body></html>"""


def _render_pdf(html: str, target: Path) -> None:
    try:
        browser = reusable_chromium()
        page = browser.new_page()
        try:
            page.set_content(html, wait_until="load")
            page.pdf(path=str(target), format="A4", print_background=True)
        finally:
            page.close()
    finally:
        close_reusable_chromium()
    if not target.is_file() or target.stat().st_size < 100:
        raise RuntimeError("pdf_render_failed")


def _manifest(files: Mapping[str, Path]) -> dict:
    return {
        name: {"sha256": sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size}
        for name, path in files.items()
    }


def _export_error_code(exc: BaseException) -> str:
    parts = []
    current: BaseException | None = exc
    while current is not None and len(parts) < 4:
        message = re.sub(r"\s+", " ", str(current)).strip()
        item = type(current).__name__ + (f":{message}" if message else "")
        if item not in parts:
            parts.append(item)
        current = current.__cause__ or current.__context__
    return " <- ".join(parts)[:500]


def _publish_delivery_directories(
    public_run: Path,
    audit_run: Path,
    destination: Path,
    audit_destination: Path,
) -> None:
    """Commit internal evidence before making a public bundle visible."""
    shutil.move(str(audit_run), str(audit_destination))
    shutil.move(str(public_run), str(destination))


def write_delivery_bundle(
    decision: dict,
    output_root: str | Path,
    batch_label: str,
    polish: Mapping[str, Any] | None,
    *,
    provider: Any = None,
    completed_at: datetime | None = None,
    report_identity: Mapping[str, Any] | None = None,
    audit_attachment: Mapping[str, Any] | None = None,
) -> dict:
    """Publish audit evidence first and expose the public bundle last."""
    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    timestamp = (completed_at or datetime.now()).strftime("%Y%m%d_%H%M%S")
    label = sanitize_batch_label(batch_label)
    active_polish = resolve_delivery_polish(decision, polish, provider)
    identity = _report_identity(decision, report_identity)
    identity_token = _identity_token(identity)
    public_stage = Path(tempfile.mkdtemp(prefix=".delivery_stage_", dir=root))
    audit_stage = Path(tempfile.mkdtemp(prefix=".delivery_audit_", dir=root))
    destination: Path | None = None
    audit_destination: Path | None = None
    stage = "prepare"
    try:
        public_run = public_stage / f"{label}_{timestamp}"
        public_run.mkdir(parents=True)
        files = {
            "loading_guide_pdf": public_run / f"{label}_{identity_token}_装车指导_{timestamp}.pdf",
            "risk_pdf": public_run / f"{label}_{identity_token}_风险提示_{timestamp}.pdf",
            "visualization_html": public_run
            / f"{label}_{identity_token}_3D可视化_{timestamp}.html",
            "loading_detail_xlsx": public_run
            / f"{label}_{identity_token}_装车明细_{timestamp}.xlsx",
        }
        view = build_operator_view(decision)
        visualization = decision.get("visualization") or view.get("visualization") or {}
        guide = build_loading_guide_model(decision)
        stage = "loading_guide_pdf"
        _render_loading_guide_pdf(
            visualization,
            guide,
            active_polish["items"][DELIVERY_KIND_LOADING],
            identity,
            files["loading_guide_pdf"],
        )
        stage = "risk_pdf"
        _render_pdf(
            _html_document(
                "风险提示",
                active_polish["items"][DELIVERY_KIND_RISK],
                [("风险与现场动作", _risk_rows(decision))],
                identity,
            ),
            files["risk_pdf"],
        )
        stage = "visualization_html"
        files["visualization_html"].write_bytes(
            visualization_html_bytes(
                visualization,
                report_identity=identity,
            )
        )
        stage = "loading_detail_xlsx"
        write_loading_detail_xlsx(
            guide,
            files["loading_detail_xlsx"],
            report_identity=identity,
        )
        if audit_attachment is not None:
            stage = "audit_attachment_json"
            attachment_body = {
                **json_safe(dict(audit_attachment)),
                "source_files": _manifest(files),
            }
            attachment = {
                **attachment_body,
                "audit_attachment_payload_sha256": canonical_sha256(attachment_body),
            }
            files["audit_attachment_json"] = (
                public_run / f"{label}_{identity_token}_审计附件_{timestamp}.json"
            )
            files["audit_attachment_json"].write_text(
                json.dumps(
                    attachment,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                    allow_nan=False,
                ),
                encoding="utf-8",
            )
        stage = "validate_public_bundle"
        expected_file_count = 5 if audit_attachment is not None else 4
        if len(list(public_run.iterdir())) != expected_file_count:
            raise RuntimeError("public_delivery_file_count_invalid")

        trace = sanitize_batch_label(decision.get("trace_id") or "unknown_trace")
        stage = "write_internal_audit"
        audit_run = audit_stage / trace / public_run.name
        audit_run.mkdir(parents=True)
        with (audit_run / "decision_package.json").open("w", encoding="utf-8") as stream:
            json.dump(
                json_safe(decision),
                stream,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        (audit_run / "delivery_polish_audit.json").write_text(
            json.dumps(json_safe(active_polish), ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        (audit_run / "manifest.json").write_text(
            json.dumps(
                {
                    "decision_fingerprint": decision_fingerprint(decision),
                    "report_identity": identity,
                    "public_files": _manifest(files),
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )

        stage = "publish_bundle"
        destination = root / f"{public_run.name}_{uuid4().hex[:8]}"
        internal_root = root / "_internal_audit"
        internal_root.mkdir(exist_ok=True)
        audit_destination = internal_root / trace / destination.name
        audit_destination.parent.mkdir(parents=True, exist_ok=True)
        _publish_delivery_directories(
            public_run,
            audit_run,
            destination,
            audit_destination,
        )
        llm_explanation_used = all(
            item.get("source") == "deepseek_style_skeleton"
            for item in active_polish["items"].values()
        )
        return {
            "status": "ok",
            "public_dir": str(destination),
            "files": {name: str(destination / path.name) for name, path in files.items()},
            "audit_dir": str(audit_destination),
            "decision_fingerprint": decision_fingerprint(decision),
            "report_identity": identity,
            "llm_explanation_used": llm_explanation_used,
        }
    except Exception as exc:
        if destination is not None and destination.exists():
            shutil.rmtree(destination, ignore_errors=True)
        if audit_destination is not None and audit_destination.exists():
            shutil.rmtree(audit_destination, ignore_errors=True)
        return {
            "status": "blocked",
            "reason": f"delivery_export_failed:{stage}:{type(exc).__name__}",
            "error_code": _export_error_code(exc),
            "decision_fingerprint": decision_fingerprint(decision),
        }
    finally:
        shutil.rmtree(public_stage, ignore_errors=True)
        shutil.rmtree(audit_stage, ignore_errors=True)
