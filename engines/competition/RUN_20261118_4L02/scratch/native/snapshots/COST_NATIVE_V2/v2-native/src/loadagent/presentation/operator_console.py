"""Offline Streamlit operator console backed by Phase 2.5/3 contracts."""

from __future__ import annotations

from copy import deepcopy
from datetime import date
import hashlib
import json
import math
import os
from pathlib import Path
import sys

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# The root app still re-executes this authoritative entry on every rerun.
# Historical consoles are explicit opt-ins; the real-time workbench never starts a fast clock.
if (
    st.query_params.get("legacy_console") != "1"
    and st.query_params.get("full_auto") != "1"
    and not st.query_params.get("warehouse_scenario")
    and not st.session_state.get("_classic_home_console")
):
    from src.loadagent.presentation.unified_workbench import render_workbench

    render_workbench()
    st.stop()


from src.loadagent.application.decision_package import build_system_failure_package
from src.loadagent.infrastructure.persistence.repository import ShadowRepository
from src.loadagent.infrastructure.logging_setup import setup_logging
from src.loadagent.infrastructure.persistence.replay import run_replay
from src.loadagent.infrastructure.persistence.services import EnterpriseShadowService
from src.loadagent.infrastructure.audit.harness_audit import (
    append_event,
    audit_policy,
    chat_event as harness_chat_event,
    decision_event as harness_decision_event,
    field_trial_gate,
    review_event as harness_review_event,
)
from src.loadagent.infrastructure.artifact_paths import resolve_artifact
from src.loadagent.infrastructure.delivery_paths import resolve_delivery_output_root
from src.loadagent.integrations.llm.decision_chat import (
    audit_question_display,
    ask_decision_question,
    build_field_chat_presentation,
    build_chat_audit_entry,
    compact_field_chat_text,
    ensure_response_current,
    next_recent_entity,
    redact_question_entities,
    redact_question_for_audit,
)
from src.loadagent.integrations.llm.deepseek_answer_plan import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT_SECONDS,
    DeepSeekExpressionPlanProvider,
    resolve_deepseek_api_key,
)
from src.loadagent.integrations.llm.deepseek_delivery_polish_provider import (
    DeepSeekDeliveryPolishProvider,
)
from src.loadagent.integrations.llm.deepseek_explanation_provider import DeepSeekExplanationProvider
from src.loadagent.exports.delivery_exports import (
    DELIVERY_KIND_LOADING,
    DELIVERY_KIND_RISK,
    default_batch_label,
    ensure_delivery_polish_current,
    generate_delivery_polish,
    write_delivery_bundle,
)
from src.loadagent.exports.rule_risk_presentation import (
    GROUP_TEXT,
    RuleRiskPresentationService,
    build_risk_audit_entry,
    default_risk_explanation_plan,
    ensure_risk_view_current,
    render_risk_explanation,
    validate_risk_explanation_plan,
)
from src.loadagent.exports.rule_risk_report import RULE_CATALOG
from src.loadagent.presentation.loading_viewer_component import render_loading_viewer
from src.loadagent.application.daily_vehicle_selection import (
    build_vehicle_addition_candidates,
    build_daily_vehicle_instances_from_selection,
    build_initial_vehicle_selection,
    classify_vehicle_group,
    remove_vehicle_type_selection,
    upsert_vehicle_type_selection,
)
from src.loadagent.application.operator_application import (
    attach_package_explanation,
    build_operator_config,
    confirm_daily_vehicle_addition_candidate,
    create_review_record,
    decision_fingerprint,
    fixed_social_vehicle_master_artifact,
    input_template_artifacts,
    run_daily_vehicle_selection_workflow,
    run_daily_vehicle_workflow,
    preview_daily_vehicle_selection_capacity,
    run_operator_workflow,
    validate_daily_vehicle_pool_files,
    validate_daily_vehicle_addition_candidate,
    validate_input_files,
    visualization_for_vehicle,
)
from src.loadagent.application.demo_scenarios import demo_case_inputs, demo_specs, run_demo_case
from src.loadagent.application.operator_import import (
    build_assumption_display_rows,
    build_cargo_detail_rows,
    build_mapping_display_rows,
    standard_field_label,
)
from src.loadagent.application.operator_status import build_operator_status_view
from src.loadagent.application.operator_workflow import (
    DISPATCH_DYNAMIC,
    DISPATCH_MANUAL,
    LEGACY_TABS,
    REGION_STAGE_IDS,
    WORKFLOW_STAGES,
    build_operator_workflow_view,
    resolve_dispatch_mode,
    resolve_workflow_mode,
)
from src.loadagent.presentation.operator_view import (
    build_blocked_plan_view,
    build_candidate_display_rows,
    build_operator_view,
    build_plain_explanation,
    build_placed_display_rows,
    build_unplaced_display_rows,
    format_elapsed_hms,
    risk_status_label,
    vehicle_type_label,
)


AUDIENCES = {
    "现场工人": "operation",
    "调度员": "dispatcher",
    "审核人员": "reviewer",
    "管理人员": "manager",
    "司机": "driver",
}
RISK_AUDIENCES = {
    "现场工人": "worker",
    "调度员": "dispatcher",
    "审核人员": "auditor",
    "管理人员": "auditor",
    "司机": "worker",
}
STATUS_LABELS = {
    "complete_safe_plan": "完整安全方案",
    "partial_safe_plan": "部分安全方案",
    "no_safe_placement": "无安全放置",
    "input_repair_required": "需要修复输入",
    "planner_degraded": "计算结果需要复核",
    "system_failure": "系统故障",
    "complete": "完整安全方案",
    "partial": "部分安全方案",
    "blocked": "已阻断",
}
REVIEW_STATUS_LABELS = {
    "unreviewed": "尚未审核",
    "approved": "审核通过",
    "needs_review": "需要进一步复核",
    "rejected": "审核退回",
}
RISK_STATUS_FILTERS = {
    risk_status_label("fail"): "fail",
    risk_status_label("warning"): "warning",
    risk_status_label("manual_review"): "manual_review",
    risk_status_label("not_evaluated"): "not_evaluated",
    risk_status_label("pass"): "pass",
    risk_status_label("not_applicable"): "not_applicable",
}
_SEVERITY_LABELS = {
    "critical": "紧急",
    "high": "高",
    "medium": "一般",
    "low": "较低",
    "info": "提示",
}
_ENFORCEMENT_LABELS = {"hard": "必须遵守", "soft": "建议检查", "manual": "需要现场确认"}
_EVIDENCE_LABELS = {
    "actual": "实际值",
    "limit": "限值",
    "minimum": "最小值",
    "maximum": "最大值",
    "threshold": "阈值",
    "observed": "记录值",
    "weight_kg": "重量",
    "loaded_weight_kg": "已装重量",
    "max_weight_kg": "最大载重",
    "excess_kg": "超出重量",
    "length_cm": "长度",
    "width_cm": "宽度",
    "height_cm": "高度",
    "distance_cm": "距离",
    "gap_cm": "间隙",
    "x": "横向位置",
    "y": "纵向位置",
    "z": "高度",
    "support_ratio": "支撑比例",
    "loading_rate": "装载率",
    "volume_utilization": "空间利用率",
    "weight_utilization": "重量利用率",
    "count": "数量",
    "unload_seq": "卸货顺序",
    "load_seq": "装车顺序",
    "orientation": "放置方向",
}
PLANNING_MODES = {
    "自动选择（推荐）": "auto",
    "快速多车计算": "fast",
    "逐车方案比较": "compare",
    "多车组合计算": "multi",
}
SELECTION_ERROR_MESSAGES = {
    "selected_type_requires_positive_count": "车辆数量必须大于 0。",
    "invalid_available_count": "车辆数量必须是 1–100 的整数。",
    "invalid_fixed_cost": "单车固定成本必须是非负数字。",
    "unknown_vehicle_type_id": "所选车型已不在固定车型库中，请重新选择。",
}
HARNESS_GATE_REASON_DETAILS = {
    "enterprise_safety_warn": (
        "存在安全提示或建议检查项，尚未完成现场复核。",
        "查看“建议检查”和规则结果，确认现场条件后再由人工审核。",
    ),
    "enterprise_safety_unknown": (
        "部分安全项目尚未完成判断，不能确认达到现场放行条件。",
        "补齐缺失信息或完成未评估规则后重新计算。",
    ),
    "enterprise_safety_block": (
        "安全合同发现禁止放行的问题。",
        "按规则结果修正货物、车辆或装载方案后重新计算。",
    ),
    "compatibility_audit_write_failed": (
        "企业兼容性审计记录没有成功写入，当前结果不可追溯。",
        "检查本地审计目录权限和磁盘状态后重新运行。",
    ),
    "audit_write_failed": (
        "Harness 审计记录没有成功写入，当前结果不可追溯。",
        "检查本地审计目录权限和磁盘状态后重新运行。",
    ),
    "decision_not_complete_safe": (
        "未形成完整且通过安全检查的方案。",
        "查看未装货物和规则结果，修正后重新计算。",
    ),
    "cargo_unplaced": (
        "仍有货物未装载完成。",
        "增加可用车辆或处理未装货物后重新计算。",
    ),
    "trace_or_hash_missing": (
        "本次计算缺少任务追溯标识或输入校验信息。",
        "重新运行并确认任务记录已成功保存。",
    ),
    "cargo_conservation_failed": (
        "货物件数核对不一致，不能确认所有货物都被正确处理。",
        "检查导入数据和未装货物清单后重新计算。",
    ),
    "geometry_validation_failed": (
        "三维装载坐标校验未通过。",
        "不要现场执行；检查空间可视化和规则结果后重新计算。",
    ),
    "rule_or_manual_review_pending": (
        "仍有规则告警、人工复核项或未完成判断。",
        "完成“建议检查”和现场条件确认后再审核。",
    ),
    "audit_or_safety_status_missing": (
        "缺少审计或安全状态，无法判断是否满足放行条件。",
        "重新运行并确认审计与安全检查均已完成。",
    ),
}


def _harness_gate_reason_details(reasons: object) -> list[dict[str, str]]:
    values = reasons if isinstance(reasons, (list, tuple)) else []
    details = []
    for value in values or ["audit_or_safety_status_missing"]:
        code = str(value)
        lookup_code = code.split(":", 1)[0]
        reason, action = HARNESS_GATE_REASON_DETAILS.get(
            lookup_code,
            (
                "系统返回了未识别的门禁原因，当前不能作为现场执行依据。",
                "请导出审计记录并交由技术人员核对该代码。",
            ),
        )
        details.append({"code": code, "reason": reason, "action": action})
    return details


def _render_harness_gate_failure(reasons: object) -> None:
    details = _harness_gate_reason_details(reasons)
    st.markdown("**未通过原因（请逐项处理）**")
    for index, item in enumerate(details, 1):
        st.write(f"{index}. {item['reason']}")
        st.caption("处理建议：" + item["action"])
    with st.expander("查看审计门禁代码"):
        st.code("\n".join(item["code"] for item in details), language="text")


def _risk_name(rule_id: str) -> str:
    return str(RULE_CATALOG.get(str(rule_id), {}).get("rule_name") or rule_id)


def _chat_status_label(status: object) -> str:
    return {
        "answered": "已回答",
        "clarification_required": "需要补充信息",
        "blocked_action": "该请求不能由问答助手执行",
        "stale_plan": "方案已变化，回答已失效",
        "not_found": "当前方案未找到对应记录",
        "not_evaluated": "系统尚未完成判断",
        "unsupported": "暂不支持该问法",
        "system_error": "问答未输出业务结论",
    }.get(str(status), "需要人工复核")


def _chat_source_label(source: object, grounding_status: object) -> str:
    if str(source) == "deepseek_grounded_answer":
        return "联网读取当前方案后生成回答，事实已由本地证据校验锁定"
    if str(source) == "deepseek_semantic_route":
        return "联网理解问法并选择只读查询结构，事实、判断和文字均由本地生成"
    if str(source) == "deepseek_expression_plan":
        return "联网只选择说明结构，结论和文字均由本地事实生成"
    if str(source) == "local_grounded_fallback":
        return "联网不可用，已使用本地受约束说明"
    if str(grounding_status) in {"provider_not_authorized", "provider_not_configured"}:
        return "本地受约束说明（本次未启用联网）"
    return "本地受约束说明"


def _render_field_chat_response(response_meta: dict, audience: str) -> None:
    presentation = build_field_chat_presentation(response_meta, audience)
    st.caption("现场带班助手")
    verdict = str(presentation["verdict"])
    st.markdown(f"**{verdict}**")
    full_reason = str(presentation["reason"])
    compact_reason = compact_field_chat_text(full_reason)
    st.write(compact_reason)
    actions = tuple(presentation["actions"])
    if actions:
        st.markdown(f"**下一步：** {actions[0]}")
    st.caption(str(presentation["boundary"]))

    confirmations = tuple(presentation["confirmation"])
    with st.expander("查看完整说明"):
        st.write(str(presentation["opening"]))
        if compact_reason != full_reason:
            st.markdown("**完整依据**")
            st.write(full_reason)
        if len(actions) > 1:
            st.markdown("**其他建议动作**")
            for action in actions[1:]:
                st.write(f"- {action}")
        if confirmations:
            st.markdown("**到现场请再核对**")
            for item in confirmations:
                st.write(f"□ {item}")


def _render_chat_avatar(target, icon: str, label: str, background: str) -> None:
    """Render a static local avatar; no user or model text enters the HTML."""
    with target:
        st.markdown(
            f'<div title="{label}" style="width:40px;height:40px;border-radius:10px;'
            f"background:{background};display:flex;align-items:center;justify-content:center;"
            f'font-size:22px;border:1px solid rgba(49,51,63,.12);">{icon}</div>',
            unsafe_allow_html=True,
        )


def _export_label(artifact_key: str) -> str:
    labels = {
        "decision_package_json": "决策包 JSON（技术追溯）",
        "loading_csv": "技术坐标 CSV（系统对接）",
        "loading_crew_csv": "现场装车清单 CSV",
        "unplaced_csv": "未装原始记录 CSV（技术追溯）",
        "print_to_pdf_guide": "保存为 PDF 说明",
        "review": "审核记录 JSON",
        "manifest_json": "导出文件 SHA-256 清单",
    }
    return labels.get(artifact_key, artifact_key)


def _ratio_label(value: object) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{float(value):.1%}"
    return "未提供"


def _fleet_strategy_label(value: object) -> str:
    """Translate preselection metadata without changing the underlying comparison."""
    raw = str(value or "")
    base = raw.removesuffix("+1").removesuffix("+2")
    label = {
        "minimum_vehicle_count": "优先减少车辆数",
        "fixed_cost": "按演示成本试算",
        "balanced_capacity": "兼顾空间与载重余量",
        "all_available_relay": "使用全部已选车辆",
    }.get(base, "系统试算")
    if raw.endswith("+1"):
        return f"{label}，额外加入 1 辆车"
    if raw.endswith("+2"):
        return f"{label}，额外加入 2 辆车"
    return label


def _init_state() -> None:
    for key, value in {
        "phase4_result": None,
        "phase4_review": None,
        "phase4_running": False,
        "phase4_explanation_notice": "",
        "phase4_chat_messages": [],
        "phase4_chat_audit": [],
        "phase4_chat_recent_entity": None,
        "phase4_chat_fingerprint": None,
        "phase4_chat_last_question": "",
        "phase4_chat_persistence_error": "",
        "phase4_risk_plan": None,
        "phase4_risk_plan_source": "local_template",
        "phase4_risk_plan_fingerprint": None,
        "phase4_risk_audit": [],
        "phase4_delivery_polish": None,
        "phase4_delivery_polish_fingerprint": None,
        "phase4_delivery_polish_notice": "",
        "phase4_delivery_result": None,
        "phase4_delivery_batch_label": "",
        "phase4_plan_queue": [],
        "phase4_queue_delivery_results": [],
        "phase4_plan_queue_hydrated": False,
        "phase4_harness_audit": None,
        "phase4_field_trial_gate": None,
        "phase4_plan_identity": None,
        "phase4_persistence_error": "",
        "phase4_task_mode": "new_task",
        "phase4_replay_report": None,
        "phase4_history_integrity_checked": False,
        "phase4_history_integrity_result": "未运行（可手动执行深度检查）",
        "phase4_import_preview_cache": {},
        "daily_vehicle_addition_validation": None,
        "daily_vehicle_addition_notice": "",
        "daily_vehicle_pending_selection": None,
    }.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _cached_import_preview(layer: str, signature: tuple[object, ...], compute):
    cache = st.session_state["phase4_import_preview_cache"]
    entry = cache.get(layer)
    if isinstance(entry, dict) and entry.get("signature") == signature:
        return entry["value"]
    value = compute()
    cache[layer] = {"signature": signature, "value": value}
    return value


def _drop_import_preview_cache(*layers: str) -> None:
    cache = st.session_state["phase4_import_preview_cache"]
    for layer in layers:
        cache.pop(layer, None)


def _clear_chat_state() -> None:
    st.session_state["phase4_chat_messages"] = []
    st.session_state["phase4_chat_audit"] = []
    st.session_state["phase4_chat_recent_entity"] = None
    st.session_state["phase4_chat_fingerprint"] = None
    st.session_state["phase4_chat_last_question"] = ""
    st.session_state["phase4_chat_persistence_error"] = ""


def _clear_risk_state() -> None:
    st.session_state["phase4_risk_plan"] = None
    st.session_state["phase4_risk_plan_source"] = "local_template"
    st.session_state["phase4_risk_plan_fingerprint"] = None
    st.session_state["phase4_risk_audit"] = []


def _clear_delivery_state() -> None:
    st.session_state["phase4_delivery_polish"] = None
    st.session_state["phase4_delivery_polish_fingerprint"] = None
    st.session_state["phase4_delivery_polish_notice"] = ""
    st.session_state["phase4_delivery_result"] = None
    st.session_state["phase4_delivery_batch_label"] = ""


def _append_plan_queue(
    identity: dict | None, decision: dict | None, *, metadata: dict | None = None
) -> None:
    """Keep completed dynamic loading plans selectable for later export."""
    if not isinstance(identity, dict) or not isinstance(decision, dict):
        return
    record = {
        "task_id": str(identity.get("task_id") or ""),
        "version_no": int(identity.get("version_no") or 0),
        "decision_fingerprint": decision_fingerprint(decision),
        "decision": deepcopy(decision),
        "status": str(decision.get("status") or "UNKNOWN"),
        "safety_status": str(identity.get("safety_status") or "UNKNOWN"),
        "release_allowed": bool(identity.get("release_allowed", False)),
        **(metadata or {}),
    }
    if not record["task_id"] or record["version_no"] <= 0:
        return
    queue = list(st.session_state.get("phase4_plan_queue") or [])
    if any(
        str(item.get("task_id")) == record["task_id"]
        and int(item.get("version_no") or 0) == record["version_no"]
        for item in queue
        if isinstance(item, dict)
    ):
        return
    queue.append(record)
    st.session_state["phase4_plan_queue"] = queue


def _hydrate_plan_queue_from_shadow() -> None:
    """Restore dynamic loading plans after a Streamlit/process restart."""
    if st.session_state.get("phase4_plan_queue_hydrated"):
        return
    st.session_state["phase4_plan_queue_hydrated"] = True
    try:
        service = _enterprise_service()
        queue = list(st.session_state.get("phase4_plan_queue") or [])
        known = {
            (str(item.get("task_id")), int(item.get("version_no") or 0))
            for item in queue
            if isinstance(item, dict)
        }
        for task in service.repository.list_tasks(limit=200):
            task_id = str(task.get("task_id") or "")
            if not task_id:
                continue
            for version in service.repository.list_plan_versions(task_id):
                reason = str(version.get("reason") or "")
                if reason not in {"DISPATCH_CONFIRM_IMMEDIATE", "DISPATCH_HANDOFF"}:
                    continue
                version_no = int(version.get("version_no") or 0)
                if (task_id, version_no) in known:
                    continue
                decision = version.get("engine_decision")
                if not isinstance(decision, dict):
                    continue
                identity = service.report_identity(task_id, version_no)
                queue.append(
                    {
                        "task_id": task_id,
                        "version_no": version_no,
                        "decision_fingerprint": decision_fingerprint(decision),
                        "decision": decision,
                        "status": str(decision.get("status") or "UNKNOWN"),
                        "safety_status": str(identity.get("safety_status") or "UNKNOWN"),
                        "release_allowed": bool(identity.get("release_allowed", False)),
                        "planning_mode_note": "从影子库恢复的动态装车方案",
                    }
                )
                known.add((task_id, version_no))
        st.session_state["phase4_plan_queue"] = queue
    except Exception as exc:  # noqa: BLE001 - queue recovery must not block the console
        st.session_state["phase4_plan_queue_hydration_error"] = type(exc).__name__


def _render_plan_queue_export() -> None:
    """Render accumulated dynamic loading plans and export selected versions."""
    queue = [
        item for item in st.session_state.get("phase4_plan_queue") or [] if isinstance(item, dict)
    ]
    if not queue:
        return
    st.subheader("积攒的装车方案")
    st.caption("每条记录对应一次已持久化的 3D 装车方案；勾选方案后再导出，不会重新计算。")
    selected: list[dict] = []
    for item in queue:
        task_id = str(item.get("task_id") or "")
        version_no = int(item.get("version_no") or 0)
        label = (
            f"{task_id} / V{version_no}｜"
            f"{int(item.get('order_count') or 0)} 单 / "
            f"{int(item.get('piece_count') or 0)} 件｜"
            f"{item.get('status') or 'UNKNOWN'}｜"
            f"安全 {item.get('safety_status') or 'UNKNOWN'}"
        )
        if st.checkbox(label, key=f"phase4_queue_select_{task_id}_{version_no}"):
            selected.append(item)
    if not selected:
        st.info("请先勾选要导出的装车方案。")
        return
    batch_label = st.text_input(
        "选中方案导出批次名称",
        value="LoadAgent_装车方案批次",
        key="phase4_queue_batch_label",
    )
    if st.button("导出选中的装车方案", type="primary", key="phase4_queue_export"):
        results = []
        for item in selected:
            decision = item.get("decision")
            task_id = str(item.get("task_id") or "")
            version_no = int(item.get("version_no") or 0)
            if not isinstance(decision, dict):
                results.append(
                    {
                        "status": "blocked",
                        "task_id": task_id,
                        "version_no": version_no,
                        "reason": "方案事实未保存在当前会话",
                    }
                )
                continue
            try:
                identity = _enterprise_service().report_identity(task_id, version_no)
                result = write_delivery_bundle(
                    decision,
                    _delivery_output_root(),
                    f"{batch_label}_{task_id}_V{version_no}",
                    None,
                    provider=_delivery_polish_provider(),
                    report_identity=identity,
                )
                results.append({"task_id": task_id, "version_no": version_no, **result})
            except Exception as exc:  # noqa: BLE001 - each selected plan is reported independently
                results.append(
                    {
                        "status": "blocked",
                        "task_id": task_id,
                        "version_no": version_no,
                        "reason": f"{type(exc).__name__}: {exc}",
                    }
                )
        st.session_state["phase4_queue_delivery_results"] = results
    for result in st.session_state.get("phase4_queue_delivery_results") or []:
        if result.get("status") != "ok":
            st.error(
                f"{result.get('task_id')} / V{result.get('version_no')} 导出失败：{result.get('reason')}"
            )
            continue
        st.success(
            f"{result.get('task_id')} / V{result.get('version_no')} 已导出到：{result.get('public_dir')}"
        )
        for name, path_text in (result.get("files") or {}).items():
            path = Path(path_text)
            if not path.exists():
                continue
            mime = {
                ".html": "text/html",
                ".pdf": "application/pdf",
                ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            }.get(path.suffix, "application/octet-stream")
            st.download_button(
                f"下载 {name}",
                path.read_bytes(),
                path.name,
                mime,
                key=f"phase4_queue_download_{result.get('task_id')}_{result.get('version_no')}_{name}",
            )


def _invalidate_planning_result_state() -> None:
    """Invalidate every fact derived from planning inputs."""
    st.session_state["phase4_result"] = None
    st.session_state["phase4_plan_identity"] = None
    st.session_state["phase4_review"] = None
    st.session_state["phase4_harness_audit"] = None
    st.session_state["phase4_field_trial_gate"] = None
    st.session_state["phase4_persistence_error"] = ""
    st.session_state["daily_vehicle_addition_validation"] = None
    st.session_state["daily_vehicle_addition_notice"] = ""
    _clear_chat_state()
    _clear_risk_state()
    _clear_delivery_state()


def _deepseek_key() -> str:
    return resolve_deepseek_api_key()


def _llm_enabled() -> bool:
    settings = _console_config().get("llm")
    return bool(settings.get("enabled")) if isinstance(settings, dict) else False


def _llm_provider_options() -> dict[str, object]:
    settings = _console_config().get("llm")
    values = settings if isinstance(settings, dict) else {}
    return {
        "timeout_seconds": int(values.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)),
        "max_retries": int(values.get("max_retries", DEFAULT_MAX_RETRIES)),
        "business_fact_access": bool(values.get("business_fact_access", False)),
    }


def _chat_provider():
    key = _deepseek_key()
    return (
        DeepSeekExpressionPlanProvider(api_key=key, **_llm_provider_options())
        if _llm_enabled() and key
        else None
    )


def _chat_provider_grounding_status() -> str:
    if not _llm_enabled():
        return "provider_not_authorized"
    return "local_only" if _deepseek_key() else "provider_not_configured"


def _explanation_provider():
    key = _deepseek_key()
    return (
        DeepSeekExplanationProvider(api_key=key, **_llm_provider_options())
        if _llm_enabled() and key
        else None
    )


def _delivery_polish_provider():
    key = _deepseek_key()
    return (
        DeepSeekDeliveryPolishProvider(api_key=key, **_llm_provider_options())
        if _llm_enabled() and key
        else None
    )


def _delivery_output_root() -> Path:
    return resolve_delivery_output_root(_console_config(), project_root=ROOT)


def _console_config() -> dict:
    try:
        config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        return config if isinstance(config, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


@st.cache_resource
def _enterprise_service() -> EnterpriseShadowService:
    config = _console_config()
    settings = config.get("enterprise_shadow")
    settings = settings if isinstance(settings, dict) else {}
    environment_database = str(os.environ.get("LOADAGENT_SHADOW_DATABASE_PATH") or "").strip()
    configured = Path(
        environment_database
        or str(
            settings.get(
                "database_path",
                ".loadagent/loadagent_shadow_v1.sqlite3",
            )
        )
    )
    database = configured if configured.is_absolute() else ROOT / configured
    repository = ShadowRepository(
        database,
        busy_timeout_ms=int(settings.get("busy_timeout_ms", 5000)),
    )
    return EnterpriseShadowService(repository, workspace_root=ROOT)


def _current_report_identity() -> dict | None:
    value = st.session_state.get("phase4_plan_identity")
    return dict(value) if isinstance(value, dict) else None


def _target_task_id() -> str | None:
    identity = _current_report_identity()
    if st.session_state.get("phase4_task_mode") == "current_version" and identity:
        return str(identity["task_id"])
    return None


def _restore_plan(task_id: str, version_no: int) -> None:
    service = _enterprise_service()
    repository = service.repository
    load_verified_bundle = getattr(repository, "get_verified_plan_bundle", None)
    if callable(load_verified_bundle):
        verified_bundle = load_verified_bundle(task_id, version_no)
    else:
        # Streamlit may retain a cached repository instance created before a
        # hot reload added get_verified_plan_bundle(). Preserve the same
        # selected-plan and referenced-snapshot verification on that instance.
        plan = repository.get_plan_version(task_id, version_no)
        verified_bundle = {
            "plan": plan,
            "cargo_snapshot": repository.get_snapshot("cargo", str(plan["cargo_snapshot_id"])),
            "vehicle_snapshot": repository.get_snapshot(
                "vehicle", str(plan["vehicle_snapshot_id"])
            ),
        }
    plan = verified_bundle["plan"]
    decision = plan["engine_decision"]
    st.session_state["phase4_result"] = {
        "api_version": "phase4-local-api-v1",
        "status": decision.get("status"),
        "decision": decision,
        "view": build_operator_view(decision),
    }
    st.session_state["phase4_plan_identity"] = service.report_identity(
        task_id,
        version_no,
    )
    release_gate = plan["envelope"].get("release_gate") or {}
    st.session_state["phase4_field_trial_gate"] = {
        "field_trial_ready": bool(release_gate.get("eligible_for_review")),
        "reasons": list(release_gate.get("reasons") or []),
    }
    stored_review = service.repository.get_latest_review(task_id, version_no)
    if stored_review is None:
        st.session_state["phase4_review"] = None
    else:
        restored_review = create_review_record(
            decision,
            str(stored_review["review_status"]),
            "历史审核备注未明文存储（仅保留校验哈希）",
            reviewed_at=str(stored_review["reviewed_at"]),
            reviewer_name=str(stored_review["reviewer_name"]),
        )
        restored_review.update(
            {
                "reviewer_note_available": False,
                "reviewer_note_sha256": stored_review["reviewer_note_sha256"],
            }
        )
        st.session_state["phase4_review"] = restored_review
    st.session_state["phase4_persistence_error"] = ""
    _restore_chat_history(task_id, version_no)
    _clear_delivery_state()
    _clear_risk_state()


def _restore_chat_history(task_id: str, version_no: int) -> None:
    _clear_chat_state()
    identity = _current_report_identity()
    try:
        interactions = _enterprise_service().repository.list_llm_interactions(
            task_id,
            version_no,
        )
    except Exception as exc:
        st.session_state["phase4_chat_persistence_error"] = (
            f"历史问答读取失败：{type(exc).__name__}"
        )
        return
    for interaction in interactions:
        response = dict(interaction.get("response") or {})
        question_display = audit_question_display(str(interaction.get("question") or ""))
        st.session_state["phase4_chat_messages"].extend(
            [
                {
                    "role": "user",
                    "content": question_display,
                },
                {
                    "role": "assistant",
                    "content": str(interaction.get("answer") or ""),
                    "response": response,
                },
            ]
        )
        st.session_state["phase4_chat_audit"].append(dict(interaction.get("audit") or {}))
    recent = next(
        (
            item.get("recent_entity")
            for item in reversed(interactions)
            if isinstance(item.get("recent_entity"), dict)
        ),
        None,
    )
    st.session_state["phase4_chat_recent_entity"] = recent
    st.session_state["phase4_chat_last_question"] = (
        audit_question_display(str(interactions[-1].get("question") or "")) if interactions else ""
    )
    st.session_state["phase4_chat_fingerprint"] = (
        str(identity.get("decision_fingerprint") or "") if identity else None
    )


def _workflow_mode() -> str:
    return resolve_workflow_mode(_console_config())


def _dispatch_mode() -> str:
    """首屏配载模式：manual=原导入流程，dynamic=动态车货匹配台（LOADAGENT_DISPATCH_MODE 可覆盖，供测试）。"""
    override = os.getenv("LOADAGENT_DISPATCH_MODE", "").strip().lower()
    if override in (DISPATCH_MANUAL, DISPATCH_DYNAMIC):
        return override
    return resolve_dispatch_mode(_console_config())


def _render_dispatch_handoff() -> None:
    """动态台 → 既有 3D 配载管线交接（阶段 C）。

    已确认发运单 → cargo/vehicle CSV（既有契约）→ run_daily_vehicle_workflow
    （BlockSpace 3D + R001-R014 + 决策包 + 影子库持久化）；3D 未装件回流待配池。
    """
    from src.loadagent.application.dispatch.plan_handoff import (
        build_handoff_csvs,
        build_vehicle_type_frame,
        unplaced_cargo_ids_to_order_quantities,
    )

    sess = st.session_state.get("dc_session")
    confirmed = list(st.session_state.get("dc_confirmed_ids") or [])
    if sess is None or not confirmed:
        return
    lane = st.session_state.get("dc_lane") or {}
    handed_off = set(st.session_state.get("dc_handed_off_ids") or [])
    pending_ids = [i for i in confirmed if i not in handed_off]
    if not pending_ids:
        st.info("当前确认的发运单均已送入 3D 配载。")
        return

    budget_label = str(st.session_state.get("dc_3d_time_budget") or "30 秒标准")
    time_budget_seconds = 30.0 if budget_label.startswith("30") else None
    unlimited_confirmed = bool(st.session_state.get("dc_3d_unlimited_confirm", True))
    can_handoff = (
        not st.session_state["phase4_running"]
        and bool(operator_name.strip())
        and unlimited_confirmed
    )
    immediate_id = st.session_state.get("dc_immediate_dispatch_id")
    immediate_ids = [immediate_id] if immediate_id in pending_ids else []
    fallback_run = False
    if not immediate_ids:
        fallback_run = st.button(
            f"🚀 将 {len(pending_ids)} 趟已确认发运单送入 3D 配载（兼容批量交接）",
            type="secondary",
            disabled=not can_handoff,
            key="dc_handoff_run",
        )
    if immediate_ids or fallback_run:
        run_ids = immediate_ids or pending_ids
        st.session_state.pop("dc_immediate_dispatch_id", None)
        csvs = build_handoff_csvs(sess, run_ids, lane)
        if csvs.get("status") != "ok":
            st.error(f"交接失败：{csvs.get('reason', '未知原因')}")
            return

        def _run_dispatch_order():
            workflow = run_daily_vehicle_workflow(
                csvs["cargo_bytes"],
                csvs["vehicle_bytes"],
                "dispatch_confirmed_orders.csv",
                "dispatch_confirmed_vehicles.csv",
                time_budget_seconds=time_budget_seconds,
                vehicle_type_df=build_vehicle_type_frame(lane),
                planner_options={},
                assumptions_confirmed=True,
            )
            workflow["planning_mode_note"] = (
                f"动态配载台确认即装车｜{len(run_ids)} 趟发运单｜"
                f"{csvs['order_count']} 单 / {csvs['vehicle_count']} 辆｜{budget_label}"
            )
            return workflow

        with st.spinner("正在按既有管线执行 3D 配载与安全检查……"):
            _run_safely(
                _run_dispatch_order,
                {
                    "operator": operator_name,
                    "cargo_bytes": csvs["cargo_bytes"],
                    "vehicle_bytes": csvs["vehicle_bytes"],
                    "cargo_name": "dispatch_confirmed_orders.csv",
                    "vehicle_name": "dispatch_confirmed_vehicles.csv",
                    "task_id": _target_task_id(),
                    "reason": "DISPATCH_CONFIRM_IMMEDIATE",
                    "source_type": "OPERATOR",
                },
            )
            # 3D 未装件回流待配池（如实呈现，参与后续匹配）
            result = st.session_state.get("phase4_result")
            decision = result.get("decision") if isinstance(result, dict) else None
            audit = (decision or {}).get("audit") or {}
            unplaced = (
                (audit.get("candidate_cargo_conservation") or {}).get("unplaced_cargo_ids")
                or (audit.get("cargo_conservation") or {}).get("unplaced_cargo_ids")
                or []
            )
            returned_quantities = unplaced_cargo_ids_to_order_quantities(list(unplaced))
            returned = len(sess.pool.return_dispatch_quantities(returned_quantities))
            st.session_state["dc_handed_off_ids"] = sorted(handed_off | set(run_ids))
            st.session_state["dc_last_unplaced"] = len(unplaced)
            if returned:
                st.session_state["dc_returned_orders"] = returned
            result = st.session_state.get("phase4_result")
            decision = result.get("decision") if isinstance(result, dict) else None
            _append_plan_queue(
                st.session_state.get("phase4_plan_identity"),
                decision,
                metadata={
                    "dispatch_ids": list(run_ids),
                    "order_count": int(csvs.get("order_count") or 0),
                    "piece_count": int(csvs.get("piece_count") or 0),
                    "vehicle_count": int(csvs.get("vehicle_count") or 0),
                    "planning_mode_note": f"{budget_label}；确认即装车",
                },
            )
        st.rerun()
    if st.session_state.get("dc_last_unplaced"):
        st.warning(
            f"上次交接 3D 未装 {st.session_state['dc_last_unplaced']} 件，"
            f"对应 {st.session_state.get('dc_returned_orders', 0)} 单已回流待配池（如实呈现）。"
        )


def _workflow_regions(workflow: dict) -> tuple[dict[str, object], dict | None]:
    """Map existing tab bodies to either legacy tabs or Slice 1 stage containers."""
    labels = [
        "1. 订单导入",
        "2. 结果总览",
        "3. LLM 决策解读",
        "4. 当前方案问答",
        "5. 货物明细",
        "6. 方案比较",
        "7. 空间可视化",
        "8. 导出方案",
    ]
    if _workflow_mode() == LEGACY_TABS:
        tabs = st.tabs(labels)
        return dict(
            zip(
                ("import", "overview", "llm", "chat", "detail", "candidate", "visual", "export"),
                tabs,
            )
        ), None

    stage_labels = {stage_id: label for stage_id, label in WORKFLOW_STAGES}
    selected_stage = st.radio(
        "工作阶段",
        list(stage_labels),
        format_func=lambda stage_id: stage_labels[stage_id],
        horizontal=True,
        key="phase02_workflow_stage",
    )
    state_note = "已有当前运行" if workflow["has_current_result"] else "暂无当前运行"
    st.caption(
        f"流程型工作台（Slice 1，{state_note}）：沿用现有结果、规则、审核与导出链路；可在 config.json 中切回 legacy_tabs。"
    )
    placeholders = {stage_id: st.empty() for stage_id in stage_labels}
    containers = {
        stage_id: placeholder.container() for stage_id, placeholder in placeholders.items()
    }
    regions = {region_id: containers[stage_id] for region_id, stage_id in REGION_STAGE_IDS.items()}
    return regions, {
        "selected_stage": selected_stage,
        "placeholders": placeholders,
        "containers": containers,
    }


def _finalize_workflow_regions(layout: dict | None) -> None:
    if layout is None:
        return
    selected_stage = layout["selected_stage"]
    for stage_id, placeholder in layout["placeholders"].items():
        if stage_id != selected_stage:
            placeholder.empty()


def _harness_audit_policy():
    try:
        config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        config = {}
    output = config.get("output") if isinstance(config, dict) else None
    output = dict(output) if isinstance(output, dict) else {}
    output["dir"] = str(_delivery_output_root())
    config = {**config, "output": output} if isinstance(config, dict) else {"output": output}
    return audit_policy(config, ROOT)


def _record_harness_event(event: dict) -> dict:
    result = append_event(_harness_audit_policy(), event).to_dict()
    st.session_state["phase4_harness_audit"] = result
    return result


def _record_decision_harness_event(decision: dict) -> dict:
    fingerprint = decision_fingerprint(decision)
    audit = _record_harness_event(harness_decision_event(decision, fingerprint))
    st.session_state["phase4_field_trial_gate"] = field_trial_gate(decision, audit)
    return audit


def _field_trial_action_ready(presentation: dict) -> bool:
    gate = st.session_state.get("phase4_field_trial_gate") or {}
    return bool(presentation.get("direct_execution_ready") and gate.get("field_trial_ready"))


def _render_field_release_controls() -> None:
    identity = _current_report_identity()
    if identity is None:
        st.error("当前方案尚未持久化，不能提交现场安全证据。")
        return
    service = _enterprise_service()
    task_id = str(identity["task_id"])
    version_no = int(identity["version_no"])
    status = str(identity.get("field_release_status") or "AWAITING_FIELD_EVIDENCE")
    if identity.get("release_allowed"):
        st.success(f"现场放行状态：{status}")
    else:
        st.warning(f"现场放行状态：{status}；当前禁止发车。")
    template = service.field_release_evidence_template(task_id, version_no)
    template_bytes = json.dumps(
        template,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ).encode("utf-8")
    st.download_button(
        "下载现场安全证据模板",
        template_bytes,
        f"{task_id}_V{version_no}_field_safety_template.json",
        "application/json",
        key="phase4_download_field_safety_template",
    )
    evidence_file = st.file_uploader(
        "现场安全证据 JSON",
        type=["json"],
        key="phase4_field_safety_evidence",
    )
    operator = str(st.session_state.get("phase4_operator_name") or "").strip()
    if st.button(
        "校验并提交现场放行记录",
        key="phase4_submit_field_safety",
        disabled=evidence_file is None or not operator,
    ):
        try:
            evidence = json.loads(evidence_file.getvalue().decode("utf-8-sig"))
            if not isinstance(evidence, dict):
                raise ValueError("field_safety_evidence_object_required")
            record = service.submit_field_release_evidence(
                task_id,
                version_no,
                operator=operator,
                evidence=evidence,
            )
            st.session_state["phase4_plan_identity"] = service.report_identity(
                task_id,
                version_no,
            )
            _clear_delivery_state()
            assessment_status = str(record["assessment"]["status"])
            if record["assessment"]["release_allowed"]:
                st.success(f"现场签字放行已生效：{assessment_status}")
            else:
                st.error(f"现场放行未通过：{assessment_status}")
            st.rerun()
        except Exception as exc:
            st.error(f"现场证据提交失败：{type(exc).__name__}: {exc}")


def _render_audit_review_controls(decision: dict, presentation: dict) -> None:
    """Local human review record; it never changes locked plan facts."""
    approval_ready = _field_trial_action_ready(presentation)
    review_options = list(REVIEW_STATUS_LABELS)
    if not approval_ready:
        review_options = ["unreviewed", "needs_review", "rejected"]
        if st.session_state.get("phase4_review_status") == "approved":
            st.session_state["phase4_review_status"] = "needs_review"
        if presentation.get("direct_execution_ready"):
            gate = st.session_state.get("phase4_field_trial_gate") or {}
            reasons = _harness_gate_reason_details(gate.get("reasons"))
            st.warning(
                "Harness 治理门禁未通过，不能记录为审核通过："
                + "；".join(item["reason"] for item in reasons)
            )
        else:
            st.warning(str(presentation.get("review_message") or "当前不能记录为审核通过。"))
    else:
        st.info(str(presentation.get("review_message") or "请完成审核记录。"))
    review_status = st.selectbox(
        "审核状态",
        review_options,
        format_func=lambda value: REVIEW_STATUS_LABELS[value],
        key="phase4_review_status",
    )
    st.caption("本地人工审核记录：不代表系统、LLM 或企业现场自动批准。")
    reviewer_name = st.text_input("审核人名称", key="phase4_reviewer_name")
    reviewer_note = st.text_area("审核备注", key="phase4_reviewer_note")
    if st.button("保存审核记录", key="phase4_save_review"):
        if review_status == "unreviewed":
            st.error("请选择“需要复核”“审核通过”或“审核拒绝”后再保存。")
        elif review_status == "approved" and not approval_ready:
            st.error("当前方案不能记录为审核通过。请先完成方案、规则和现场确认。")
        elif not reviewer_name.strip():
            st.error("请填写审核人名称后再保存本地人工审核记录。")
        else:
            before = deepcopy(decision)
            review_record = create_review_record(
                decision,
                review_status,
                reviewer_note,
                reviewer_name=reviewer_name,
            )
            if decision == before:
                try:
                    identity = _current_report_identity()
                    if identity is None:
                        raise RuntimeError("plan_identity_missing")

                    def write_review_harness_event() -> None:
                        audit = _record_harness_event(
                            harness_review_event(
                                review_record,
                                decision.get("trace_id"),
                            )
                        )
                        if not audit.get("ok"):
                            raise RuntimeError(str(audit.get("error_code") or "audit_write_failed"))

                    _enterprise_service().repository.append_review(
                        str(identity["task_id"]),
                        int(identity["version_no"]),
                        operator=reviewer_name.strip(),
                        review_status=review_status,
                        note=reviewer_note,
                        before_commit=write_review_harness_event,
                    )
                    st.session_state["phase4_review"] = review_record
                    st.success("审核记录已写入业务数据库和技术审计；当前方案未改变。")
                except Exception as exc:
                    st.error(f"审核记录保存失败：{type(exc).__name__}: {exc}")
            else:
                st.error("审核动作异常修改了当前方案。")
    review = st.session_state.get("phase4_review")
    if review:
        st.info("当前审核记录：" + REVIEW_STATUS_LABELS.get(review.get("review_status"), "未提供"))
        with st.expander("专业人员：查看审核追溯字段"):
            st.json(review)


def _render_delivery_walkthrough(item: dict) -> None:
    st.subheader("整份报告先用人话说一遍")
    st.caption(
        "以下八部分覆盖当前报告的主要栏目；每个数字、状态和车辆编号都由本地 Decision Package 填入。"
    )
    report_source = (
        "DeepSeek 通俗润色"
        if item.get("report_overview_source") == "deepseek_style_skeleton"
        else "本地事实模板"
    )
    st.caption(f"本段文案来源：{report_source}｜事实来源：本地 Decision Package")
    if item.get("report_overview_fallback_reason"):
        st.warning("DeepSeek 报告润色未通过事实校验，已回退本地事实模板。")
    overview = list(item.get("report_overview") or [])
    for offset in range(0, len(overview), 2):
        columns = st.columns(2)
        for column, section in zip(columns, overview[offset : offset + 2]):
            with column:
                with st.container(border=True):
                    st.markdown(f"**{section['title']}**")
                    st.write(section["text"])

    checks = list(item.get("check_details") or [])
    st.subheader(f"需要处理或检查的项目：{len(checks)} 项")
    if not checks:
        st.success(
            "当前规则报告没有必须处理、建议检查、现场确认或尚未判断项目；正式审核和班前核对仍需按流程完成。"
        )
    for index, detail in enumerate(checks, 1):
        with st.container(border=True):
            st.markdown(f"### {index}. {detail['rule_id']} · {detail['rule_name']}")
            status = detail.get("status")
            message = f"检查结论：{detail['status_label']}"
            if status in {"fail", "not_evaluated"}:
                st.error(message)
            elif status in {"warning", "manual_review"}:
                st.warning(message)
            else:
                st.info(message)
            st.markdown("**要检查什么**")
            st.write(detail["what_to_check"])
            st.markdown("**为什么需要检查（当前记录）**")
            st.write(detail["why"])
            st.markdown("**可能影响**")
            st.write(detail["impact"])
            st.markdown("**影响对象**")
            st.write(detail["affected"])
            st.markdown("**现场怎么处理**")
            st.write(detail["action"])
            st.markdown("**什么情况下必须停**")
            st.write(detail["stop_condition"])
            st.caption("事实依据：" + detail["fact_basis"])

    st.subheader("14 项规则检查全貌")
    st.caption("全部规则都列出；“通过”“当前不适用”“尚未判断”不会混为一谈。")
    rule_rows = [
        {
            "规则": f"{row['rule_id']} · {row['rule_name']}",
            "本次状态": row["status_label"],
            "人话说明": row["plain_summary"],
        }
        for row in item.get("rule_status_overview") or []
    ]
    if rule_rows:
        st.dataframe(pd.DataFrame(rule_rows), width="stretch", hide_index=True)

    with st.expander("查看给工人看的现场交底措辞（不增加或修改事实）"):
        for section in item.get("briefing_sections") or []:
            st.markdown(f"**{section['title']}**")
            st.write(section["text"])
        st.caption(
            "DeepSeek 润色" if item.get("source") == "deepseek_style_skeleton" else "本地事实模板"
        )


def _render_status_bar(decision: dict | None) -> None:
    status = build_operator_status_view(decision, st.session_state.get("phase4_review"))
    st.subheader("当前运行状态")
    states = st.columns(3)
    states[0].info(status["calculation_label"])
    states[1].warning(
        status["rule_status"]
        if status["hard_failure_count"] or status["warning_count"] or status["not_evaluated_count"]
        else status["rule_status"]
    )
    states[2].info(
        "人工："
        + status["manual_review_label"]
        + (f"（审核人：{status['reviewer_name']}）" if status["reviewer_name"] else "")
    )
    notices = []
    if status["fallback_applied"]:
        notices.append("已使用求解备用路径，请核对来源。")
    if not status["is_current"]:
        notices.append("当前审核记录与方案指纹不一致，已作为历史记录失效。")
    if status["not_evaluated_count"]:
        notices.append("存在未评估规则，不等于规则已全部通过。")
    if notices:
        st.caption(" ".join(notices))
    if status["trace_id"] != "NOT_AVAILABLE":
        with st.expander("查看并复制完整运行身份"):
            st.code(status["trace_id"], language=None)
            st.code(status["solution_fingerprint"], language=None)


def _handle_chat_question(question: str, audience: str) -> None:
    result = st.session_state.get("phase4_result")
    package = result.get("decision") if isinstance(result, dict) else None
    if not isinstance(package, dict):
        return
    expected = decision_fingerprint(package)
    response = ask_decision_question(
        package,
        question,
        audience,
        expected,
        recent_entity=st.session_state.get("phase4_chat_recent_entity"),
        provider=_chat_provider(),
        active_context={
            "active_plan_id": package.get("trace_id"),
            "decision_fingerprint": expected,
            "active_vehicle_id": st.session_state.get("phase4_visual_vehicle"),
            "selected_cargo_ids": tuple(st.session_state.get("phase4_visual_highlight") or ()),
            "selected_order_ids": (),
            "enterprise_release_allowed": bool(
                (_current_report_identity() or {}).get("release_allowed", False)
            ),
            "enterprise_safety_status": str(
                (_current_report_identity() or {}).get("safety_status") or "UNKNOWN"
            ),
        },
        provider_grounding_status=_chat_provider_grounding_status(),
        raw_context=result.get("validation"),
    )
    current_result = st.session_state.get("phase4_result")
    current_package = current_result.get("decision") if isinstance(current_result, dict) else None
    response = ensure_response_current(response, current_package)
    displayed_fingerprint = (
        decision_fingerprint(current_package) if isinstance(current_package, dict) else ""
    )
    if response.status == "stale_plan":
        _clear_chat_state()
        _clear_risk_state()
        _clear_delivery_state()
    st.session_state["phase4_chat_messages"].extend(
        [
            {"role": "user", "content": str(question)},
            {"role": "assistant", "content": response.answer, "response": response.to_dict()},
        ]
    )
    st.session_state["phase4_chat_last_question"] = str(question)
    recent = next_recent_entity(response)
    if recent:
        st.session_state["phase4_chat_recent_entity"] = recent
    st.session_state["phase4_chat_fingerprint"] = displayed_fingerprint
    audit_entry = build_chat_audit_entry(
        question,
        audience,
        response,
        displayed_fingerprint,
    )
    st.session_state["phase4_chat_audit"].append(audit_entry)
    _record_harness_event(harness_chat_event(audit_entry))
    identity = _current_report_identity()
    try:
        if identity is None:
            raise RuntimeError("plan_identity_missing")
        if str(identity.get("decision_fingerprint") or "") != displayed_fingerprint:
            raise RuntimeError("plan_identity_fingerprint_mismatch")
        _enterprise_service().repository.append_llm_interaction(
            str(identity["task_id"]),
            int(identity["version_no"]),
            operator=str(st.session_state.get("phase4_operator_name") or "未提供"),
            audience=audience,
            question=redact_question_for_audit(redact_question_entities(package, question)[0]),
            response=response.to_dict(),
            audit=audit_entry,
            recent_entity=recent,
        )
        st.session_state["phase4_chat_persistence_error"] = ""
    except Exception as exc:
        st.session_state["phase4_chat_persistence_error"] = (
            f"本次回答已显示，但问答记录保存失败：{type(exc).__name__}"
        )


def _run_safely(callback, persistence: dict | None = None) -> None:
    if st.session_state["phase4_running"]:
        return
    st.session_state["phase4_running"] = True
    st.session_state["phase4_persistence_error"] = ""
    try:
        st.session_state["phase4_result"] = callback()
        st.session_state["phase4_review"] = None
        st.session_state["phase4_explanation_notice"] = ""
        _clear_chat_state()
        _clear_delivery_state()
        _clear_risk_state()
    except Exception as exc:
        errors = [
            {
                "code": "application_error",
                "message": "本地执行失败，请检查输入和配置。",
                "detail_type": type(exc).__name__,
            }
        ]
        package = None
        if isinstance(persistence, dict):
            try:
                package = _enterprise_service().build_bound_system_failure(
                    errors,
                    cargo_bytes=persistence["cargo_bytes"],
                    vehicle_bytes=persistence["vehicle_bytes"],
                    cargo_name=str(persistence["cargo_name"]),
                    vehicle_name=str(persistence["vehicle_name"]),
                    effective_config=persistence.get("effective_config"),
                )
            except Exception:
                package = None
        if package is None:
            package = build_system_failure_package(errors)
        package = attach_package_explanation(package)
        st.session_state["phase4_result"] = {
            "api_version": "phase4-local-api-v1",
            "status": package["status"],
            "errors": package["errors"],
            "decision": package,
            "view": build_operator_view(package),
        }
        _clear_chat_state()
    finally:
        result = st.session_state.get("phase4_result")
        decision = result.get("decision") if isinstance(result, dict) else None
        if isinstance(decision, dict):
            audit = _record_decision_harness_event(decision)
            if isinstance(persistence, dict):
                try:
                    plan = _enterprise_service().persist_workflow_result(
                        operator=str(persistence["operator"]),
                        cargo_bytes=persistence["cargo_bytes"],
                        vehicle_bytes=persistence["vehicle_bytes"],
                        cargo_name=str(persistence["cargo_name"]),
                        vehicle_name=str(persistence["vehicle_name"]),
                        workflow_result=result,
                        task_id=persistence.get("task_id"),
                        reason=str(persistence.get("reason") or "OPERATOR_CALCULATION"),
                        source_type=str(persistence.get("source_type") or "OPERATOR"),
                        compatibility_audit=audit,
                        effective_config=persistence.get("effective_config"),
                    )
                    st.session_state["phase4_plan_identity"] = (
                        _enterprise_service().report_identity(
                            plan["task_id"],
                            plan["version_no"],
                        )
                    )
                    release_gate = plan["envelope"].get("release_gate") or {}
                    st.session_state["phase4_field_trial_gate"] = {
                        "field_trial_ready": bool(release_gate.get("allowed")),
                        "reasons": list(release_gate.get("reasons") or []),
                    }
                except Exception as exc:
                    st.session_state["phase4_plan_identity"] = None
                    st.session_state["phase4_persistence_error"] = (
                        f"结果已计算但业务任务保存失败：{type(exc).__name__}"
                    )
        st.session_state["phase4_running"] = False


def _selected_vehicle_utilization(result: dict, view: dict, vehicle_id: str) -> dict | None:
    plan = result.get("simple_vehicle_plan") if isinstance(result, dict) else None
    utilization_rows = plan.get("per_vehicle_utilization") if isinstance(plan, dict) else None
    presentation_rows = (view.get("presentation") or {}).get("vehicle_utilization") or []
    utilization = next(
        (row for row in utilization_rows or [] if str(row.get("vehicle_id")) == vehicle_id),
        None,
    )
    if utilization is None:
        utilization = next(
            (row for row in presentation_rows if str(row.get("vehicle_id")) == vehicle_id),
            None,
        )
    vehicle = next(
        (
            row
            for row in view.get("selected_vehicles", [])
            if str(row.get("vehicle_id")) == vehicle_id
        ),
        None,
    )
    if not isinstance(utilization, dict) or not isinstance(vehicle, dict):
        return None
    try:
        capacity_volume_m3 = (
            float(vehicle["inner_length_cm"])
            * float(vehicle["inner_width_cm"])
            * float(vehicle["inner_height_cm"])
            / 1_000_000
        )
        capacity_weight_kg = float(vehicle["max_weight_kg"])
        volume_utilization = float(utilization["volume_utilization"])
    except (KeyError, TypeError, ValueError):
        return None
    weight_value = utilization.get("weight_utilization")
    try:
        weight_utilization = float(weight_value) if weight_value is not None else None
    except (TypeError, ValueError):
        weight_utilization = None
    values = (capacity_volume_m3, capacity_weight_kg, volume_utilization)
    if not all(math.isfinite(value) and value >= 0 for value in values):
        return None
    if weight_utilization is not None and (
        not math.isfinite(weight_utilization) or weight_utilization < 0
    ):
        weight_utilization = None
    return {
        "vehicle_type": vehicle_type_label(vehicle.get("vehicle_type")),
        "dimensions_cm": (
            float(vehicle["inner_length_cm"]),
            float(vehicle["inner_width_cm"]),
            float(vehicle["inner_height_cm"]),
        ),
        "placed_count": int(utilization.get("placed_count", 0) or 0),
        "capacity_volume_m3": capacity_volume_m3,
        "used_volume_m3": capacity_volume_m3 * volume_utilization,
        "volume_utilization": volume_utilization,
        "capacity_weight_kg": capacity_weight_kg,
        "used_weight_kg": capacity_weight_kg * weight_utilization
        if weight_utilization is not None
        else None,
        "weight_utilization": weight_utilization,
    }


def _visualization_figure(model: dict) -> go.Figure:
    fig = go.Figure()
    colors = ["#2563eb", "#16a34a", "#ea580c", "#9333ea", "#0891b2", "#dc2626"]

    def add_box(x, y, z, dx, dy, dz, color, name, opacity=0.72, hovertext=None):
        vertices = [
            (x, y, z),
            (x + dx, y, z),
            (x + dx, y + dy, z),
            (x, y + dy, z),
            (x, y, z + dz),
            (x + dx, y, z + dz),
            (x + dx, y + dy, z + dz),
            (x, y + dy, z + dz),
        ]
        faces = [
            (0, 1, 2),
            (0, 2, 3),
            (4, 5, 6),
            (4, 6, 7),
            (0, 1, 5),
            (0, 5, 4),
            (1, 2, 6),
            (1, 6, 5),
            (2, 3, 7),
            (2, 7, 6),
            (3, 0, 4),
            (3, 4, 7),
        ]
        fig.add_trace(
            go.Mesh3d(
                x=[item[0] for item in vertices],
                y=[item[1] for item in vertices],
                z=[item[2] for item in vertices],
                i=[item[0] for item in faces],
                j=[item[1] for item in faces],
                k=[item[2] for item in faces],
                color=color,
                opacity=opacity,
                name=name,
                hovertext=hovertext or name,
                hoverinfo="text",
            )
        )

    def add_wheel(center_x, y_start, y_end, center_z, radius, name):
        segments = 16
        vertices = []
        for y_value in (y_start, y_end):
            for index in range(segments):
                angle = 2 * 3.141592653589793 * index / segments
                vertices.append(
                    (
                        center_x + radius * math.cos(angle),
                        y_value,
                        center_z + radius * math.sin(angle),
                    )
                )
        faces = []
        for index in range(segments):
            next_index = (index + 1) % segments
            faces.extend(
                [
                    (index, next_index, segments + next_index),
                    (index, segments + next_index, segments + index),
                ]
            )
        fig.add_trace(
            go.Mesh3d(
                x=[item[0] for item in vertices],
                y=[item[1] for item in vertices],
                z=[item[2] for item in vertices],
                i=[item[0] for item in faces],
                j=[item[1] for item in faces],
                k=[item[2] for item in faces],
                color="#1f2937",
                opacity=1,
                name=name,
                hoverinfo="name",
                showlegend=False,
            )
        )

    vehicle = model.get("vehicle") or {}
    length = float(vehicle.get("inner_length_cm") or 0)
    width = float(vehicle.get("inner_width_cm") or 0)
    height = float(vehicle.get("inner_height_cm") or 0)
    if length > 0 and width > 0 and height > 0:
        corners = [
            (0, 0, 0),
            (length, 0, 0),
            (length, width, 0),
            (0, width, 0),
            (0, 0, height),
            (length, 0, height),
            (length, width, height),
            (0, width, height),
        ]
        edges = [
            (0, 1),
            (1, 2),
            (2, 3),
            (3, 0),
            (4, 5),
            (5, 6),
            (6, 7),
            (7, 4),
            (0, 4),
            (1, 5),
            (2, 6),
            (3, 7),
        ]
        line_x, line_y, line_z = [], [], []
        for start, end in edges:
            line_x.extend([corners[start][0], corners[end][0], None])
            line_y.extend([corners[start][1], corners[end][1], None])
            line_z.extend([corners[start][2], corners[end][2], None])
        fig.add_trace(
            go.Scatter3d(
                x=line_x,
                y=line_y,
                z=line_z,
                mode="lines",
                line=dict(color="#475569", width=5),
                name="车厢边界",
                hoverinfo="name",
            )
        )
        cab_length = min(max(length * 0.18, 100), 220)
        add_box(
            length,
            width * 0.08,
            0,
            cab_length,
            width * 0.84,
            height * 0.65,
            "#2563eb",
            "车头",
            0.9,
            "驾驶室（+X 方向示意）",
        )
        wheel_radius = max(min(width, height) * 0.11, 18)
        wheel_width = max(width * 0.08, 12)
        for axle_index, axle_x in enumerate((length + cab_length * 0.55, length * 0.76), 1):
            add_wheel(axle_x, -wheel_width, 0, wheel_radius, wheel_radius, f"车轮{axle_index}-左")
            add_wheel(
                axle_x,
                width,
                width + wheel_width,
                wheel_radius,
                wheel_radius,
                f"车轮{axle_index}-右",
            )
    for index, box in enumerate(model.get("boxes", [])):
        x, y, z = float(box["x"]), float(box["y"]), float(box["z"])
        dx, dy, dz = float(box["dim_x"]), float(box["dim_y"]), float(box["dim_z"])
        add_box(
            x,
            y,
            z,
            dx,
            dy,
            dz,
            colors[index % len(colors)],
            str(box["cargo_id"]),
            hovertext=f"{box['cargo_id']}｜步骤 {box['step_no']}｜姿态 {box['orientation']}",
        )
    fig.update_layout(
        height=560,
        margin=dict(l=0, r=0, t=30, b=0),
        scene=dict(
            xaxis_title="X / cm", yaxis_title="Y / cm", zaxis_title="Z / cm", aspectmode="data"
        ),
        showlegend=True,
    )
    return fig


def _layer_figure(model: dict, layer_z: float) -> go.Figure:
    fig = go.Figure()
    colors = ["#2563eb", "#16a34a", "#ea580c", "#9333ea", "#0891b2", "#dc2626"]
    vehicle = model.get("vehicle") or {}
    length = float(vehicle.get("inner_length_cm") or 0)
    width = float(vehicle.get("inner_width_cm") or 0)
    for index, box in enumerate(model.get("boxes", [])):
        z = float(box["z"])
        dz = float(box["dim_z"])
        if not (z - 1e-6 <= layer_z < z + dz - 1e-6):
            continue
        x, y = float(box["x"]), float(box["y"])
        dx, dy = float(box["dim_x"]), float(box["dim_y"])
        fig.add_trace(
            go.Scatter(
                x=[x, x + dx, x + dx, x, x],
                y=[y, y, y + dy, y + dy, y],
                fill="toself",
                fillcolor=colors[index % len(colors)],
                opacity=0.65,
                mode="lines+text",
                line=dict(color="#0f172a", width=1),
                text=[str(box["cargo_id"]), "", "", "", ""],
                textposition="middle center",
                name=str(box["cargo_id"]),
                hovertemplate=f"{box['cargo_id']}<br>高度范围 {z:g}–{z + dz:g} cm<extra></extra>",
            )
        )
    fig.update_xaxes(range=[0, length], title="车厢长度 X / cm", constrain="domain")
    fig.update_yaxes(range=[0, width], title="车厢宽度 Y / cm", scaleanchor="x", scaleratio=1)
    fig.update_layout(
        height=560,
        margin=dict(l=20, r=20, t=50, b=20),
        title=f"Z={layer_z:g} cm 水平分层俯视图",
        showlegend=True,
    )
    return fig


legacy_console_requested = str(st.query_params.get("legacy_console") or "").strip() == "1" or bool(
    st.query_params.get("warehouse_scenario")
)
warehouse_page_requested = legacy_console_requested and bool(
    str(st.query_params.get("warehouse_scenario") or "").strip()
)
st.set_page_config(
    page_title=(
        "LoadAgent 仓库装载仿真"
        if warehouse_page_requested
        else (
            "LoadAgent 调度员操作台" if legacy_console_requested else "LoadAgent 全自动仓库运营仿真"
        )
    ),
    page_icon="🚚",
    layout="wide",
)
setup_logging()
if not legacy_console_requested:
    from src.loadagent.presentation.full_auto_simulation_console import (
        render_full_auto_simulation_console,
    )

    render_full_auto_simulation_console()
    st.stop()
_init_state()
if warehouse_page_requested:
    from src.loadagent.presentation.dispatch_console import render_dispatch_console

    warehouse_scenario = str(st.query_params.get("warehouse_scenario") or "warehouse-view")
    render_dispatch_console(
        operator_name="调度员",
        repository=_enterprise_service().repository,
        warehouse_first=True,
        runtime_config=_console_config(),
    )
    components.html(
        f"""
        <script>
        (() => {{
          const scenario = {json.dumps(warehouse_scenario)};
          const marker = `loadagent-warehouse-route:${{scenario}}`;
          const parentDocument = window.parent.document;
          if (parentDocument.documentElement.dataset.loadagentWarehouseRoute !== marker) {{
            const scrollContainer = parentDocument.querySelector(
              '[data-testid="stMain"]'
            );
            if (scrollContainer) scrollContainer.scrollTo({{ top: 0, left: 0 }});
            parentDocument.documentElement.dataset.loadagentWarehouseRoute = marker;
          }}
        }})();
        </script>
        """,
        height=0,
        width=0,
    )
    st.stop()
_hydrate_plan_queue_from_shadow()
st.title("LoadAgent 调度员操作台")
st.caption("本地离线运行｜算法负责配载，规则引擎负责校验，解释层只说明已经验证的事实｜调度员操作台")
deepseek_key_available = bool(_deepseek_key())
if not _llm_enabled():
    st.warning("配置已禁用联网 LLM；即使检测到 Key，也只使用本地受约束说明。")
elif deepseek_key_available:
    st.success("联网 LLM 已显式启用且检测到 DeepSeek Key；仅用于受约束的问法理解与文字润色。")
else:
    st.warning(
        "未检测到 DeepSeek Key；LLM 相关功能将使用本地事实模板安全降级。请配置 DEEPSEEK_API_KEY 后重启 Streamlit。"
    )
status_placeholder = st.empty()

with st.sidebar:
    st.header("任务与版本")
    operator_name = st.text_input(
        "操作人",
        value="调度员",
        key="phase4_operator_name",
    )
    current_identity = _current_report_identity()
    if current_identity:
        st.success(f"当前任务：{current_identity['task_id']} / V{current_identity['version_no']}")
        st.caption(
            f"安全状态：{current_identity['safety_status']}｜"
            f"现场放行："
            f"{current_identity.get('field_release_status') or '等待现场证据'}｜"
            f"方案指纹：{current_identity['decision_fingerprint'][:12]}…"
        )
        task_modes = {
            "新建任务": "new_task",
            "在当前任务下生成新版本": "current_version",
        }
    else:
        task_modes = {"新建任务": "new_task"}
        st.info("当前尚未载入业务任务；下一次运行将创建 V1。")
    selected_mode = st.radio(
        "本次运行保存方式",
        list(task_modes),
        key="phase4_task_mode_label",
    )
    st.session_state["phase4_task_mode"] = task_modes[selected_mode]

    history_browser_open = st.toggle(
        "按日期载入历史任务",
        key="phase4_history_browser_open",
    )
    history_dates = []
    if history_browser_open:
        history_repository = _enterprise_service().repository
        if st.button(
            "深度检查全部历史数据",
            key="phase4_run_history_integrity",
            help="逐条校验全部快照和方案；数据较多时可能需要较长时间。",
        ):
            try:
                with st.spinner("正在深度检查全部业务数据……"):
                    integrity_result = history_repository.integrity_check()
            except Exception as exc:
                integrity_result = f"检查失败：{type(exc).__name__}: {exc}"
            st.session_state["phase4_history_integrity_result"] = integrity_result
            st.session_state["phase4_history_integrity_checked"] = True
        if st.session_state["phase4_history_integrity_checked"]:
            integrity_result = st.session_state["phase4_history_integrity_result"]
            if integrity_result == "ok":
                st.success("最近一次全库深度检查：通过")
            else:
                st.error(f"业务数据库深度检查未通过：{integrity_result}")
        history_dates = history_repository.list_task_dates()
    if history_dates:
        with st.container(border=True):
            available_dates = [
                date.fromisoformat(str(item["business_date"])) for item in history_dates
            ]
            total_history_tasks = sum(int(item["task_count"]) for item in history_dates)
            history_date = st.date_input(
                "历史日期",
                value=available_dates[0],
                min_value=min(available_dates),
                max_value=max(available_dates),
                key="phase4_history_date",
            )
            tasks = history_repository.list_tasks_for_date(history_date.isoformat())
            st.caption(
                f"数据库共保存 {total_history_tasks} 个任务；"
                f"{history_date.isoformat()} 当天 {len(tasks)} 个。"
            )
            if tasks:
                task_ids = [str(item["task_id"]) for item in tasks]
                history_task = st.selectbox(
                    "当天任务",
                    task_ids,
                    key=f"phase4_history_task_{history_date:%Y%m%d}",
                )
                selected_task = next(item for item in tasks if str(item["task_id"]) == history_task)
                active_version = selected_task.get("active_plan_version")
                st.caption(
                    f"任务状态：{selected_task.get('status') or '未提供'}｜"
                    f"当前激活版本："
                    f"{f'V{active_version}' if active_version is not None else '无'}"
                )
                history_versions = history_repository.list_plan_versions(history_task)
                version_numbers = [int(item["version_no"]) for item in history_versions]
                if version_numbers:
                    default_version = (
                        int(active_version)
                        if active_version in version_numbers
                        else version_numbers[-1]
                    )
                    history_version = st.selectbox(
                        "方案版本",
                        version_numbers,
                        index=version_numbers.index(default_version),
                        format_func=lambda value: f"V{value}",
                        key=f"phase4_history_version_{history_task}",
                    )
                    if st.button(
                        "载入该方案",
                        key="phase4_restore_plan",
                    ):
                        try:
                            _restore_plan(history_task, history_version)
                        except Exception as exc:
                            st.error(f"历史方案校验或载入失败：{type(exc).__name__}: {exc}")
                        else:
                            st.rerun()
                else:
                    st.info("该任务尚未保存可载入的方案版本。")
            else:
                st.info("所选日期没有历史任务，请选择带有记录的日期。")
    st.caption(f"最近一次全库深度检查：{st.session_state['phase4_history_integrity_result']}")
    st.divider()
    st.header("产品演示")
    specs = demo_specs()
    labels = {item["label"]: item["case_id"] for item in specs}
    demo_label = st.selectbox(
        "演示场景",
        list(labels),
        key="phase4_demo_case",
        on_change=_invalidate_planning_result_state,
    )
    # 操作台固定按调度员口径展示，避免让同一方案因界面受众不同而产生无效切换。
    audience_label = "调度员"
    if st.button(
        "运行真实演示",
        type="primary",
        width="stretch",
        disabled=st.session_state["phase4_running"] or not operator_name.strip(),
        key="phase4_run_demo",
    ):
        case_id = labels[demo_label]
        persistence = {
            **demo_case_inputs(case_id),
            "operator": operator_name,
            "task_id": _target_task_id(),
        }
        _run_safely(
            lambda: run_demo_case(case_id, AUDIENCES[audience_label]),
            persistence,
        )
        st.rerun()
    st.divider()
    st.caption("所有演示均使用基准数据、真实规划算法、正式决策结果和证据解释；不访问网络。")

workflow_view = build_operator_workflow_view(
    st.session_state.get("phase4_result"),
    st.session_state.get("phase4_review"),
)
workflow_regions, workflow_layout = _workflow_regions(workflow_view)
import_tab = workflow_regions["import"]
overview_tab = workflow_regions["overview"]
llm_tab = workflow_regions["llm"]
chat_tab = workflow_regions["chat"]
detail_tab = workflow_regions["detail"]
candidate_tab = workflow_regions["candidate"]
visual_tab = workflow_regions["visual"]
export_tab = workflow_regions["export"]

with import_tab:
    if _dispatch_mode() == DISPATCH_DYNAMIC:
        from src.loadagent.presentation.dispatch_console import render_dispatch_console

        render_dispatch_console(
            operator_name=operator_name,
            repository=_enterprise_service().repository,
            runtime_config=_console_config(),
        )
        _render_dispatch_handoff()
    else:
        st.subheader("今日订单与当天车辆池")
        st.info(
            "运行当天车辆选择原型时，只需上传今日货物 CSV，然后搜索车型、填写数量和单车固定成本，加入当前可用车辆。"
        )
        with st.expander("历史批次 Replay Center", expanded=False):
            st.caption(
                "上传历史货物和车辆 CSV 后，系统沿用正式规划路径计算，并自动保存为可恢复任务。"
                "可选人工方案仅比较“货物—车辆”分配，不代表坐标或安全等价。"
            )
            replay_enabled = st.checkbox(
                "开启历史批次导入",
                key="phase4_replay_enabled",
            )
            replay_cargo = (
                st.file_uploader(
                    "历史 cargo.csv",
                    type=["csv"],
                    key="phase4_replay_cargo",
                )
                if replay_enabled
                else None
            )
            replay_vehicle = (
                st.file_uploader(
                    "历史 vehicle.csv",
                    type=["csv"],
                    key="phase4_replay_vehicle",
                )
                if replay_enabled
                else None
            )
            replay_human = (
                st.file_uploader(
                    "可选 human_plan.csv",
                    type=["csv"],
                    key="phase4_replay_human",
                )
                if replay_enabled
                else None
            )
            replay_assumptions_confirmed = st.checkbox(
                "我已核对历史批次导入时由系统补全的字段与默认假设",
                key="phase4_replay_assumptions_confirmed",
                disabled=not replay_enabled,
            )
            if st.button(
                "运行并保存 Replay",
                key="phase4_run_replay",
                disabled=(
                    not operator_name.strip()
                    or replay_cargo is None
                    or replay_vehicle is None
                    or not replay_assumptions_confirmed
                ),
            ):
                try:
                    replay_report = run_replay(
                        _enterprise_service(),
                        operator=operator_name.strip(),
                        cargo_bytes=replay_cargo.getvalue(),
                        vehicle_bytes=replay_vehicle.getvalue(),
                        cargo_name=replay_cargo.name,
                        vehicle_name=replay_vehicle.name,
                        human_plan_bytes=(
                            replay_human.getvalue() if replay_human is not None else None
                        ),
                        human_plan_name=(replay_human.name if replay_human is not None else None),
                        assumptions_confirmed=replay_assumptions_confirmed,
                    )
                    st.session_state["phase4_replay_report"] = {
                        key: value
                        for key, value in replay_report.items()
                        if key not in {"json_bytes", "csv_bytes"}
                    }
                    _restore_plan(
                        str(replay_report["task_id"]),
                        int(replay_report["plan_version_no"]),
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(f"Replay 运行失败：{type(exc).__name__}: {exc}")
            replay_report = st.session_state.get("phase4_replay_report")
            if isinstance(replay_report, dict):
                st.success(
                    f"Replay 已保存：{replay_report['task_id']} / "
                    f"V{replay_report['plan_version_no']}"
                )
                replay_metrics = replay_report.get("ai_metrics") or {}
                replay_columns = st.columns(6)
                for column, key, label in zip(
                    replay_columns,
                    (
                        "total_cargo_count",
                        "placed_count",
                        "unplaced_count",
                        "vehicle_count",
                        "hard_fail_count",
                        "warning_count",
                    ),
                    ("总货量", "已装", "未装", "车辆数", "Hard Fail", "Warning"),
                ):
                    column.metric(label, replay_metrics.get(key, 0))
                if replay_report.get("human_plan_errors"):
                    st.warning(
                        "人工方案对比未执行：" + "；".join(replay_report["human_plan_errors"])
                    )
                elif replay_report.get("comparison"):
                    st.dataframe(
                        pd.DataFrame(
                            [
                                {
                                    "指标": key,
                                    "AI-人工差值": value,
                                }
                                for key, value in (
                                    replay_report["comparison"].get("metric_deltas") or {}
                                ).items()
                            ]
                        ),
                        width="stretch",
                        hide_index=True,
                    )
                st.caption("Replay 指标和技术报告已保存到业务数据库，不作为普通下载项。")
        templates = input_template_artifacts()
        st.download_button(
            "下载标准货物模板",
            templates["cargo"]["data"],
            templates["cargo"]["filename"],
            templates["cargo"]["mime"],
            key="phase4_cargo_template",
        )
        cargo_file = st.file_uploader(
            "今日货物 CSV",
            type=["csv"],
            key="phase4_cargo",
            on_change=_invalidate_planning_result_state,
        )
        cargo_bytes = cargo_file.getvalue() if cargo_file else None
        fixed_master = fixed_social_vehicle_master_artifact()
        fixed_master_digest = _sha256_bytes(fixed_master["data"])

        if cargo_bytes is not None and fixed_master["status"] == "ok":
            cargo_digest = _sha256_bytes(cargo_bytes)
            cargo_validation_signature = (
                "cargo-validation-v1",
                cargo_digest,
                cargo_file.name,
                fixed_master_digest,
            )
            cargo_preview_validation = _cached_import_preview(
                "cargo_validation",
                cargo_validation_signature,
                lambda: validate_input_files(
                    cargo_bytes,
                    fixed_master["data"],
                    cargo_file.name,
                    fixed_master["filename"],
                ),
            )
            st.subheader("货物数据概览")
            if cargo_preview_validation.get("files"):
                cargo_preview = cargo_preview_validation["files"][0]
                normalization = cargo_preview_validation.get("normalization") or {}
                cargo_summary = normalization.get("summary") or {}
                issue_count = (
                    len(cargo_preview_validation.get("errors") or [])
                    + len(normalization.get("warnings") or [])
                    + len(normalization.get("assumptions") or [])
                )
                cargo_metrics = st.columns(6)
                cargo_metrics[0].metric("源文件行数", cargo_summary.get("source_cargo_rows", 0))
                cargo_metrics[1].metric(
                    "系统识别件数", cargo_summary.get("recognized_cargo_pieces", 0)
                )
                cargo_metrics[2].metric(
                    "总重量/kg", f"{float(cargo_summary.get('total_weight_kg', 0)):,.2f}"
                )
                cargo_metrics[3].metric(
                    "总体积/m³", f"{float(cargo_summary.get('total_volume_m3', 0)):,.3f}"
                )
                cargo_metrics[4].metric("卸货组数", cargo_summary.get("destination_group_count", 0))
                cargo_metrics[5].metric("数据问题数", issue_count)
                normalized_preview = pd.DataFrame(cargo_preview.get("normalized_preview") or [])
                st.caption("下表是系统实际用于后续校验和规划的标准化货物数据（默认显示前 20 行）。")
                st.dataframe(
                    normalized_preview.head(20),
                    width="stretch",
                    hide_index=True,
                    key="cargo_normalized_preview",
                )
                cargo_details = build_cargo_detail_rows(
                    normalized_preview.to_dict(orient="records")
                )
                with st.expander(
                    f"查看逐件货物详情（{len(cargo_details)} 件）",
                    expanded=False,
                ):
                    st.caption(
                        "以下内容来自系统实际使用的标准化货物数据；数量展开后的每一件货物均单独列出。"
                    )
                    for detail in cargo_details:
                        with st.expander(
                            f"{detail['cargo_id']} · {detail['cargo_name']}",
                            expanded=False,
                        ):
                            st.dataframe(
                                pd.DataFrame(detail["fields"])[["label", "value"]].rename(
                                    columns={"label": "字段", "value": "值"}
                                ),
                                width="stretch",
                                hide_index=True,
                            )
                if len(normalized_preview) > 20:
                    with st.expander(f"查看全部已识别货物（{len(normalized_preview)} 件）"):
                        st.dataframe(
                            normalized_preview,
                            width="stretch",
                            hide_index=True,
                            key="cargo_normalized_preview_full",
                        )
                for warning in normalization.get("warnings") or []:
                    st.warning(warning)
                assumptions = build_assumption_display_rows(normalization)
                mappings = build_mapping_display_rows(normalization)
                if assumptions or mappings:
                    with st.expander("查看字段识别与系统补全"):
                        if mappings:
                            st.dataframe(pd.DataFrame(mappings), width="stretch", hide_index=True)
                        if assumptions:
                            st.dataframe(
                                pd.DataFrame(assumptions), width="stretch", hide_index=True
                            )
                if cargo_preview_validation["valid"]:
                    st.success("货物数据已识别；配置今日可用车辆后可进行限时配载。")
                else:
                    st.error("货物数据存在阻断问题，修正前不会进入系统计算。")
                    st.dataframe(
                        pd.DataFrame(cargo_preview_validation["errors"]),
                        width="stretch",
                        hide_index=True,
                    )
            else:
                st.error("货物 CSV 无法读取，请检查编码、表头和文件内容。")
        else:
            _drop_import_preview_cache(
                "cargo_validation",
                "daily_vehicle_validation",
                "capacity_preview",
            )

        st.subheader("固定社会车辆车型库")
        master_metrics = fixed_master["metrics"]
        master_columns = st.columns(4)
        master_columns[0].metric("车型总数", master_metrics["total_vehicle_types"])
        master_columns[1].metric("有效车型数", master_metrics["valid_vehicle_types"])
        master_columns[2].metric("异常车型数", master_metrics["invalid_vehicle_types"])
        master_columns[3].metric("固定库文件", fixed_master["filename"])
        st.caption(
            "本车型库为系统固定的社会车辆能力目录，用于提供车型尺寸和载重参数；固定库本身不表示今天实际有车。"
        )
        master_absolute_path = fixed_master.get("absolute_path") or str(
            resolve_artifact("data/reference/linyi_all_vehicles.csv").resolve()
        )
        st.caption(f"固定社会车辆库绝对路径：{master_absolute_path}")
        if fixed_master["status"] == "ok":
            with st.expander("查看固定社会车辆库"):
                st.dataframe(
                    fixed_master["vehicle_type_df"], width="stretch", hide_index=True, height=360
                )
            st.download_button(
                "下载固定社会车辆库",
                fixed_master["data"],
                fixed_master["filename"],
                fixed_master["mime"],
                key="fixed_social_vehicle_master_download",
            )
        else:
            st.error("固定社会车辆车型库读取失败；当天车辆优化已阻断。")
            st.dataframe(pd.DataFrame(fixed_master["errors"]), width="stretch", hide_index=True)

        st.subheader("今日车辆配置")
        st.warning(
            "当前车辆参数和成本用于系统功能验证，不代表真实社会车辆实时状态、正式结算报价或派车依据。"
        )
        daily_budget_label = st.selectbox(
            "限时规划模式",
            ["10 秒预览", "30 秒标准", "不限时全车接力（实验）"],
            key="simple_daily_budget",
            on_change=_invalidate_planning_result_state,
        )
        daily_budget = (
            10
            if daily_budget_label.startswith("10")
            else (30 if daily_budget_label.startswith("30") else None)
        )
        unlimited_confirmed = True
        if daily_budget is None:
            st.warning(
                "不限时实验不会设置墙钟终止，可能运行数分钟或更久；试算范围仍然有限，不会穷举全部车辆组合。"
            )
            unlimited_confirmed = st.checkbox(
                "我确认该实验可能运行数分钟或更久。",
                key="simple_daily_unlimited_confirm",
                on_change=_invalidate_planning_result_state,
            )
        if fixed_master["status"] == "ok":
            master_types = fixed_master["vehicle_type_df"]
            pending_selection = st.session_state.pop("daily_vehicle_pending_selection", None)
            if isinstance(pending_selection, pd.DataFrame):
                st.session_state["daily_vehicle_selection"] = pending_selection
                for _, pending_row in pending_selection.loc[
                    pending_selection["selected"].eq(True)
                ].iterrows():
                    pending_type_id = str(pending_row["vehicle_type_id"])
                    st.session_state[f"daily_selected_count_{pending_type_id}"] = int(
                        pending_row["available_count"]
                    )
                    st.session_state[f"daily_selected_cost_{pending_type_id}"] = float(
                        pending_row["fixed_cost"]
                    )
            if "daily_vehicle_selection" not in st.session_state:
                st.session_state["daily_vehicle_selection"] = build_initial_vehicle_selection(
                    master_types
                )
            selection_state = st.session_state["daily_vehicle_selection"].copy()
            selection_state["vehicle_group"] = selection_state["vehicle_type_name"].map(
                classify_vehicle_group
            )
            st.session_state["daily_vehicle_selection"] = selection_state
            if st.button("清空本次今日车辆选择", key="clear_daily_vehicle_selection"):
                _invalidate_planning_result_state()
                st.session_state["daily_vehicle_selection"] = build_initial_vehicle_selection(
                    master_types
                )
                for key in list(st.session_state):
                    if key.startswith(("daily_selected_count_", "daily_selected_cost_")):
                        del st.session_state[key]

            st.markdown("#### 添加今日可用车型")
            option_labels = {}
            for _, type_row in st.session_state["daily_vehicle_selection"].iterrows():
                type_id = str(type_row["vehicle_type_id"])
                weight = pd.to_numeric(type_row.get("max_weight_kg"), errors="coerce")
                weight_text = f"{weight:,.0f} kg" if pd.notna(weight) else "载重未知"
                option_labels[type_id] = (
                    f"{type_row['vehicle_type_name']}（{type_id}）｜{type_row['vehicle_group']}｜{weight_text}"
                )
            group_col, picker_col, count_col, cost_col, action_col = st.columns(
                [1.1, 2.4, 0.8, 1, 1]
            )
            selected_group = group_col.selectbox(
                "长度分类",
                ["全部", "2-4m", "4-6m", "6-8m", "8-10m", "other"],
                key="daily_vehicle_group_picker",
            )
            filtered_type_ids = [
                str(row["vehicle_type_id"])
                for _, row in st.session_state["daily_vehicle_selection"].iterrows()
                if selected_group == "全部" or row["vehicle_group"] == selected_group
            ]
            current_type_id = st.session_state.get("daily_vehicle_type_picker")
            if filtered_type_ids and current_type_id not in filtered_type_ids:
                st.session_state["daily_vehicle_type_picker"] = filtered_type_ids[0]
            vehicle_type_id = picker_col.selectbox(
                "搜索并选择车型",
                filtered_type_ids,
                format_func=lambda value: option_labels[value],
                key="daily_vehicle_type_picker",
            )
            available_count = count_col.number_input(
                "车辆数量",
                min_value=1,
                max_value=100,
                value=1,
                step=1,
                key="daily_vehicle_add_count",
            )
            fixed_cost = cost_col.number_input(
                "单车固定成本",
                min_value=0.0,
                value=0.0,
                step=10.0,
                key="daily_vehicle_add_cost",
            )
            action_col.write("")
            if action_col.button(
                "加入当前车辆",
                key="add_daily_vehicle_type",
                width="stretch",
                disabled=vehicle_type_id is None,
            ):
                add_result = upsert_vehicle_type_selection(
                    st.session_state["daily_vehicle_selection"],
                    vehicle_type_id,
                    available_count,
                    fixed_cost,
                )
                st.session_state["daily_vehicle_selection"] = add_result["selection_df"]
                if add_result["status"] == "ok":
                    _invalidate_planning_result_state()
                    st.session_state[f"daily_selected_count_{vehicle_type_id}"] = int(
                        available_count
                    )
                    st.session_state[f"daily_selected_cost_{vehicle_type_id}"] = float(fixed_cost)
                    st.success(f"已加入 {option_labels[vehicle_type_id]}。")
                else:
                    st.error(
                        SELECTION_ERROR_MESSAGES.get(add_result["errors"][0], "车辆配置无效。")
                    )

            st.markdown("#### 当前可用车辆")
            selected_rows = st.session_state["daily_vehicle_selection"]
            selected_rows = selected_rows[selected_rows["selected"].eq(True)].copy()
            if selected_rows.empty:
                st.info("尚未添加今日可用车辆。请在上方选择车型，填写数量和成本后加入。")
            for _, selected_row in selected_rows.sort_values(
                "vehicle_type_id", kind="stable"
            ).iterrows():
                type_id = str(selected_row["vehicle_type_id"])
                with st.container(border=True):
                    detail_col, row_count_col, row_cost_col, subtotal_col, remove_col = st.columns(
                        [3, 1, 1.2, 1, 0.8]
                    )
                    detail_col.markdown(f"**{selected_row['vehicle_type_name']}**  ")
                    detail_col.caption(
                        f"{type_id} ｜ {selected_row['vehicle_group']} ｜ "
                        f"{selected_row['inner_length_cm']}×{selected_row['inner_width_cm']}×{selected_row['inner_height_cm']} cm ｜ "
                        f"载重 {selected_row['max_weight_kg']} kg"
                    )
                    count_key = f"daily_selected_count_{type_id}"
                    cost_key = f"daily_selected_cost_{type_id}"
                    row_count = row_count_col.number_input(
                        "数量",
                        min_value=1,
                        max_value=100,
                        step=1,
                        key=count_key,
                        on_change=_invalidate_planning_result_state,
                        **(
                            {"value": int(selected_row["available_count"])}
                            if count_key not in st.session_state
                            else {}
                        ),
                    )
                    row_cost = row_cost_col.number_input(
                        "单车成本",
                        min_value=0.0,
                        step=10.0,
                        key=cost_key,
                        on_change=_invalidate_planning_result_state,
                        **(
                            {"value": float(selected_row["fixed_cost"])}
                            if cost_key not in st.session_state
                            else {}
                        ),
                    )
                    subtotal_col.metric("小计", f"{row_count * row_cost:,.2f}")
                    remove_col.write("")
                    if remove_col.button(
                        "移除", key=f"remove_daily_vehicle_{type_id}", width="stretch"
                    ):
                        _invalidate_planning_result_state()
                        remove_result = remove_vehicle_type_selection(
                            st.session_state["daily_vehicle_selection"], type_id
                        )
                        st.session_state["daily_vehicle_selection"] = remove_result["selection_df"]
                    else:
                        edit_result = upsert_vehicle_type_selection(
                            st.session_state["daily_vehicle_selection"],
                            type_id,
                            row_count,
                            row_cost,
                        )
                        st.session_state["daily_vehicle_selection"] = edit_result["selection_df"]

            selection_build = build_daily_vehicle_instances_from_selection(
                st.session_state["daily_vehicle_selection"], master_types
            )
            current = st.session_state["daily_vehicle_selection"]
            selected_rows = current[current["selected"].eq(True)].copy()
            selected_rows["_count"] = pd.to_numeric(
                selected_rows["available_count"], errors="coerce"
            ).fillna(0)
            selected_rows["_cost"] = pd.to_numeric(
                selected_rows["fixed_cost"], errors="coerce"
            ).fillna(0)
            group_counts = selected_rows.groupby("vehicle_group")["_count"].sum().to_dict()
            summary = st.columns(4)
            summary[0].metric("已勾选车型数", len(selected_rows))
            summary[1].metric("今日具体车辆总数", int(selected_rows["_count"].clip(lower=0).sum()))
            summary[2].metric(
                "演示固定成本上限（非报价）",
                f"{float((selected_rows['_count'] * selected_rows['_cost']).sum()):,.2f}",
            )
            summary[3].metric("配置错误数", selection_build["metrics"]["invalid_selection_count"])
            group_summary = st.columns(5)
            for column, label in zip(group_summary, ("2-4m", "4-6m", "6-8m", "8-10m", "other")):
                column.metric(f"{label} 数量", int(group_counts.get(label, 0)))
            st.caption(
                f"本次会话已配置 {len(selected_rows)} 种车型，共 {int(selected_rows['_count'].clip(lower=0).sum())} 辆今日可用车辆。"
            )
            st.caption("车辆选择仅在当前页面会话内保存。刷新页面、关闭页面或重启系统后将自动清空。")
            if st.session_state.get("daily_vehicle_addition_notice"):
                st.success(st.session_state["daily_vehicle_addition_notice"])
            if selection_build["status"] != "ok":
                if selection_build["errors"] == ["no_selected_vehicle_type"]:
                    pass
                else:
                    st.error("今日车辆配置存在错误；修正前不会启动系统计算。")
                    for error in selection_build["errors"]:
                        st.write(SELECTION_ERROR_MESSAGES.get(error, "车辆配置无效。"))
                    with st.expander("审计错误代码"):
                        st.dataframe(
                            pd.DataFrame({"错误代码": selection_build["errors"]}),
                            width="stretch",
                            hide_index=True,
                        )

            daily_validation = None
            daily_assumptions_confirmed = True
            if cargo_bytes is not None and selection_build["status"] == "ok":
                pool_bytes = (
                    selection_build["daily_vehicle_df"].to_csv(index=False).encode("utf-8-sig")
                )
                pool_digest = _sha256_bytes(pool_bytes)
                daily_validation_signature = (
                    "daily-vehicle-validation-v1",
                    cargo_digest,
                    cargo_file.name,
                    pool_digest,
                    fixed_master_digest,
                )
                daily_validation = _cached_import_preview(
                    "daily_vehicle_validation",
                    daily_validation_signature,
                    lambda: validate_daily_vehicle_pool_files(
                        cargo_bytes,
                        pool_bytes,
                        cargo_file.name,
                        "session_daily_vehicle_pool.csv",
                        vehicle_type_df=master_types,
                    ),
                )
                daily_assumptions = (daily_validation.get("normalization") or {}).get(
                    "assumptions"
                ) or []
                daily_assumptions_confirmed = not daily_assumptions
                if daily_assumptions:
                    st.warning("系统补全了部分货物字段，运行前必须人工确认。")
                    st.dataframe(
                        pd.DataFrame(
                            build_assumption_display_rows(daily_validation["normalization"])
                        ),
                        width="stretch",
                        hide_index=True,
                    )
                    daily_assumptions_confirmed = st.checkbox(
                        "我已确认当天车辆规划使用的输入假设",
                        key="simple_daily_assumptions",
                        on_change=_invalidate_planning_result_state,
                    )

                if daily_validation["valid"]:
                    max_capacity_candidates = 4 if daily_budget == 10 else 8
                    capacity_preview_signature = (
                        "capacity-preview-v1",
                        cargo_digest,
                        cargo_file.name,
                        pool_digest,
                        fixed_master_digest,
                        max_capacity_candidates,
                    )
                    capacity_preview = _cached_import_preview(
                        "capacity_preview",
                        capacity_preview_signature,
                        lambda: preview_daily_vehicle_selection_capacity(
                            cargo_bytes,
                            cargo_file.name,
                            st.session_state["daily_vehicle_selection"],
                            master_types,
                            max_candidates=max_capacity_candidates,
                        ),
                    )
                    st.markdown("#### 货物与车队预估")
                    if capacity_preview["status"] == "ok":
                        demand = capacity_preview["demand_summary"]
                        lower = capacity_preview["lower_bound_audit"]
                        candidates = capacity_preview["fleet_candidates"]
                        metrics = st.columns(6)
                        metrics[0].metric("货物总数", demand["cargo_count"])
                        metrics[1].metric("总体积/m³", f"{demand['total_volume_m3']:,.3f}")
                        metrics[2].metric("总重量/kg", f"{demand['total_weight_kg']:,.1f}")
                        metrics[3].metric("容量下界", lower["theoretical_lower_bound"])
                        metrics[4].metric("可用车辆", lower["available_vehicle_count"])
                        metrics[5].metric("可试算车队", len(candidates))
                        candidate_rows = [
                            {
                                "方案编号": row["candidate_id"],
                                "具体车辆": ", ".join(row["vehicle_ids"]),
                                "车辆数": row["vehicle_count"],
                                "总容积/m³": round(row["total_capacity_volume_m3"], 3),
                                "总载重/kg": round(row["total_capacity_weight_kg"], 1),
                                "演示固定成本（非报价）": round(row["estimated_fixed_cost"], 2),
                                "体积余量/m³": round(row["volume_capacity_margin_m3"], 3),
                                "重量余量/kg": round(row["weight_capacity_margin_kg"], 1),
                                "试算说明": _fleet_strategy_label(row["generation_strategy"]),
                            }
                            for row in candidates
                        ]
                        st.dataframe(pd.DataFrame(candidate_rows), width="stretch", hide_index=True)
                        st.info(
                            "第一阶段容量筛选仅用于排除明显不适配的车辆方案；最终结论仍以真实三维装载和安全检查为准。"
                        )
                    else:
                        st.error("当前货物与车辆没有形成满足安全容量下界的可试算车队。")
                        st.write(capacity_preview.get("errors", []))
                        lower = capacity_preview.get("lower_bound_audit") or {}
                        shortfall = lower.get("lane_length_shortfall_cm")
                        if isinstance(shortfall, (int, float)) and shortfall > 0:
                            st.warning(
                                f"安全层型至少还缺 {shortfall:,.0f} cm 总车道长度；"
                                "总体积或总载重足够不代表3D装载可行。"
                            )
                            addition_options = lower.get("capacity_only_addition_options") or []
                            if addition_options:
                                st.dataframe(
                                    pd.DataFrame(
                                        [
                                            {
                                                "参考车型": row.get("vehicle_type_id") or "未标定",
                                                "参考车辆": row.get(
                                                    "representative_vehicle_id", ""
                                                ),
                                                "建议新增数量": row.get("additional_vehicle_count"),
                                                "新增车道长度/cm": row.get(
                                                    "additional_lane_length_cm"
                                                ),
                                                "跨过下界后的余量/cm": row.get(
                                                    "lane_length_margin_cm"
                                                ),
                                                "演示增量固定成本/元": row.get(
                                                    "estimated_incremental_fixed_cost"
                                                ),
                                                "额外车辆可用性": "尚未确认",
                                                "后续要求": "重新执行逐车3D装载和安全后检",
                                            }
                                            for row in addition_options
                                        ]
                                    ),
                                    width="stretch",
                                    hide_index=True,
                                )
                                st.caption(
                                    "以上仅为跨过已证明容量下界的测算，不是完整装载承诺，"
                                    "也不是企业正式报价。"
                                )
                            bounded_additions = build_vehicle_addition_candidates(
                                st.session_state["daily_vehicle_selection"],
                                shortfall,
                                max_added_vehicles=3,
                                max_candidates=10,
                            )
                            if bounded_additions["status"] == "ok":
                                st.markdown("##### 补车组合3D验证")
                                addition_candidates = bounded_additions["candidates"]
                                st.dataframe(
                                    pd.DataFrame(
                                        [
                                            {
                                                "候选编号": row["candidate_id"],
                                                "补车组合": " + ".join(
                                                    f"{item['vehicle_type_name']}×{item['additional_count']}"
                                                    for item in row["additions"]
                                                ),
                                                "新增车辆": row["added_vehicle_count"],
                                                "新增车道长度/cm": row["added_lane_length_cm"],
                                                "车道余量/cm": row["lane_length_margin_cm"],
                                                "演示增量固定成本/元": row[
                                                    "incremental_fixed_cost"
                                                ],
                                            }
                                            for row in addition_candidates
                                        ]
                                    ),
                                    width="stretch",
                                    hide_index=True,
                                )
                                candidate_by_id = {
                                    row["candidate_id"]: row for row in addition_candidates
                                }
                                selected_addition_id = st.selectbox(
                                    "选择要验证的补车组合",
                                    list(candidate_by_id),
                                    format_func=lambda value: (
                                        f"{value}｜"
                                        + " + ".join(
                                            f"{item['vehicle_type_name']}×{item['additional_count']}"
                                            for item in candidate_by_id[value]["additions"]
                                        )
                                        + f"｜增量演示成本 {candidate_by_id[value]['incremental_fixed_cost']:,.0f} 元"
                                    ),
                                    key="daily_vehicle_addition_candidate_id",
                                )
                                if st.button(
                                    "运行补车组合3D与安全验证",
                                    key="validate_daily_vehicle_addition",
                                    disabled=(
                                        st.session_state["phase4_running"]
                                        or not daily_assumptions_confirmed
                                        or not unlimited_confirmed
                                    ),
                                ):
                                    st.session_state["phase4_running"] = True
                                    try:
                                        with st.spinner("正在临时车池中执行3D配载和硬规则后检……"):
                                            st.session_state[
                                                "daily_vehicle_addition_validation"
                                            ] = validate_daily_vehicle_addition_candidate(
                                                cargo_bytes,
                                                cargo_file.name,
                                                st.session_state["daily_vehicle_selection"],
                                                master_types,
                                                lane_length_shortfall_cm=float(shortfall),
                                                candidate_id=selected_addition_id,
                                                time_budget_seconds=daily_budget,
                                                assumptions_confirmed=daily_assumptions_confirmed,
                                            )
                                    except Exception as exc:
                                        st.session_state["daily_vehicle_addition_validation"] = {
                                            "status": "blocked",
                                            "errors": [
                                                {
                                                    "code": "addition_validation_failed",
                                                    "detail_type": type(exc).__name__,
                                                }
                                            ],
                                            "candidate_id": selected_addition_id,
                                            "three_d_verified": False,
                                            "availability_confirmed": False,
                                            "requires_operator_confirmation": True,
                                            "advisory_only": True,
                                        }
                                    finally:
                                        st.session_state["phase4_running"] = False
                                    st.rerun()

                                verification = st.session_state.get(
                                    "daily_vehicle_addition_validation"
                                )
                                if (
                                    isinstance(verification, dict)
                                    and verification.get("candidate_id") == selected_addition_id
                                ):
                                    if verification.get("three_d_verified"):
                                        if verification.get("complete_fulfillment"):
                                            st.success(
                                                "该临时补车组合已完成全部货物的3D装载和硬规则后检。"
                                            )
                                        else:
                                            st.warning(
                                                "该组合形成了安全的部分装载方案，但仍有货物未装；"
                                                "不能标记为完整履约。"
                                            )
                                    else:
                                        st.error("该补车组合未形成可执行的3D安全方案。")
                                    verify_metrics = st.columns(6)
                                    verify_metrics[0].metric(
                                        "已装/总数",
                                        f"{verification.get('placed_count', 0)} / "
                                        f"{verification.get('total_cargo_count', 0)}",
                                    )
                                    verify_metrics[1].metric(
                                        "未装货物", verification.get("unplaced_count", 0)
                                    )
                                    verify_metrics[2].metric(
                                        "硬规则失败", verification.get("hard_fail_count", 0)
                                    )
                                    verify_metrics[3].metric(
                                        "货物守恒",
                                        "通过"
                                        if verification.get("cargo_conservation_passed")
                                        else "未通过",
                                    )
                                    verify_metrics[4].metric(
                                        "逐车报告",
                                        f"{verification.get('vehicle_report_count', 0)} / "
                                        f"{verification.get('selected_vehicle_count', 0)}",
                                    )
                                    verify_metrics[5].metric(
                                        "增量演示成本",
                                        f"{verification.get('incremental_fixed_cost', 0):,.0f} 元",
                                    )
                                    st.caption(
                                        "验证结果只证明临时车池中的算法可行性；车源仍未确认，"
                                        "成本仍为演示固定成本，不能据此宣称真实盈利。"
                                    )
                                    availability_confirmed = st.checkbox(
                                        "我已人工确认该组合中的额外车辆当天真实可用",
                                        key=f"confirm_addition_availability_{selected_addition_id}",
                                        disabled=not verification.get("three_d_verified"),
                                    )
                                    if st.button(
                                        "应用已验证补车组合",
                                        key="apply_daily_vehicle_addition",
                                        disabled=(
                                            not verification.get("three_d_verified")
                                            or not availability_confirmed
                                            or not operator_name.strip()
                                        ),
                                    ):
                                        confirmed = confirm_daily_vehicle_addition_candidate(
                                            st.session_state["daily_vehicle_selection"],
                                            verification,
                                            availability_confirmed=availability_confirmed,
                                            operator=operator_name,
                                        )
                                        if confirmed["status"] == "ok":
                                            _invalidate_planning_result_state()
                                            st.session_state["daily_vehicle_pending_selection"] = (
                                                confirmed["selection_df"]
                                            )
                                            st.session_state["daily_vehicle_addition_notice"] = (
                                                "额外车源已确认并加入当前车辆池；请重新执行正式智能配载。"
                                            )
                                            st.rerun()
                                        else:
                                            st.error("补车组合应用失败，请重新验证当前输入。")
                            elif bounded_additions.get("errors"):
                                st.warning(
                                    "当前已配置车型无法形成有界补车组合，请补充可用车型或成本。"
                                )
                else:
                    _drop_import_preview_cache("capacity_preview")
            else:
                _drop_import_preview_cache(
                    "daily_vehicle_validation",
                    "capacity_preview",
                )

            def _run_daily_selection_order():
                workflow = run_daily_vehicle_selection_workflow(
                    cargo_bytes,
                    cargo_file.name,
                    st.session_state["daily_vehicle_selection"],
                    master_types,
                    time_budget_seconds=daily_budget,
                    planner_options={},
                    audience=AUDIENCES[audience_label],
                    assumptions_confirmed=daily_assumptions_confirmed,
                )
                workflow["planning_mode_note"] = (
                    f"会话内车型勾选｜{daily_budget_label}｜仅比较演示固定车辆成本"
                )
                return workflow

            can_run = bool(
                cargo_file
                and selection_build["status"] == "ok"
                and daily_validation
                and daily_validation["valid"]
                and daily_assumptions_confirmed
                and unlimited_confirmed
            )
            if st.button(
                "开始限时智能配载",
                type="primary",
                disabled=(
                    not can_run or st.session_state["phase4_running"] or not operator_name.strip()
                ),
                key="run_daily_vehicle_selection",
            ):
                with st.spinner("正在计算并完成安全检查，请稍候……"):
                    _run_safely(
                        _run_daily_selection_order,
                        {
                            "operator": operator_name,
                            "cargo_bytes": cargo_file.getvalue(),
                            "vehicle_bytes": pool_bytes,
                            "cargo_name": cargo_file.name,
                            "vehicle_name": "session_daily_vehicle_pool.csv",
                            "task_id": _target_task_id(),
                            "reason": "DAILY_VEHICLE_SELECTION",
                            "source_type": "OPERATOR",
                        },
                    )
                st.rerun()

result = st.session_state.get("phase4_result")
decision = result.get("decision") if isinstance(result, dict) else None
view = result.get("view") if isinstance(result, dict) else None
with status_placeholder.container():
    _render_status_bar(decision if isinstance(decision, dict) else None)
if st.session_state.get("phase4_persistence_error"):
    st.error(st.session_state["phase4_persistence_error"])
current_identity = _current_report_identity()
if current_identity and isinstance(decision, dict):
    st.info(
        f"当前展示：{current_identity['task_id']} / "
        f"V{current_identity['version_no']}｜"
        f"安全状态 {current_identity['safety_status']}｜"
        f"方案指纹 {current_identity['decision_fingerprint'][:16]}…"
    )
    if current_identity.get("recompute_required"):
        stale_parts = []
        if not current_identity.get("algorithm_current", True):
            stale_parts.append("算法版本")
        if not current_identity.get("config_current", True):
            stale_parts.append("规划配置")
        st.warning(
            "当前展示由历史算法或配置生成，不能代表当前算法能力。"
            f"变化项：{'、'.join(stale_parts) or '版本信息'}；"
            "原版本保留用于审计，重算会生成同任务的新版本。"
        )
        stale_key = (
            f"phase4_recompute_stale_confirmed_"
            f"{current_identity['task_id']}_{current_identity['version_no']}"
        )
        recompute_confirmed = st.checkbox(
            "我确认使用该历史版本绑定的原始货物和车辆快照，按当前算法重新计算",
            key=stale_key,
        )
        if st.button(
            "按当前算法重算为新版本",
            key="phase4_recompute_stale_plan",
            disabled=(
                not recompute_confirmed
                or not operator_name.strip()
                or st.session_state["phase4_running"]
            ),
        ):
            st.session_state["phase4_running"] = True
            try:
                with st.spinner("正在读取已校验快照并执行当前3D配载与安全后检……"):
                    replanned = _enterprise_service().replan_from_version(
                        str(current_identity["task_id"]),
                        int(current_identity["version_no"]),
                        operator=operator_name.strip(),
                        reason=(
                            "RECOMPUTE_WITH_CURRENT_ALGORITHM_FROM_"
                            f"V{current_identity['version_no']}"
                        ),
                        assumptions_confirmed=True,
                    )
                    _restore_plan(
                        str(replanned["task_id"]),
                        int(replanned["version_no"]),
                    )
                    st.session_state["phase4_recompute_notice"] = (
                        f"已保留V{current_identity['version_no']}并生成"
                        f"V{replanned['version_no']}；当前页面已切换到新结果。"
                    )
            except Exception as exc:
                st.session_state["phase4_persistence_error"] = (
                    "历史快照重算失败：" + type(exc).__name__
                )
            finally:
                st.session_state["phase4_running"] = False
            st.rerun()
    if st.session_state.get("phase4_recompute_notice"):
        st.success(st.session_state["phase4_recompute_notice"])

if result and not decision:
    with overview_tab:
        blocked_view = build_blocked_plan_view(result)
        st.error(blocked_view["headline"])
        st.write(blocked_view["summary"])
        if result.get("simple_vehicle_plan"):
            blocked_metrics = st.columns(len(blocked_view["metrics"]))
            for column, (label, value) in zip(blocked_metrics, blocked_view["metrics"].items()):
                column.metric(label, value)
        if blocked_view["rule_failure_rows"]:
            st.markdown("#### 具体阻断原因")
            st.dataframe(
                pd.DataFrame(blocked_view["rule_failure_rows"]), width="stretch", hide_index=True
            )
        with st.expander("技术详情"):
            st.json(blocked_view["technical"])

if decision and view:
    current_chat_fingerprint = decision_fingerprint(decision)
    stored_chat_fingerprint = st.session_state.get("phase4_chat_fingerprint")
    if stored_chat_fingerprint not in {None, current_chat_fingerprint}:
        _clear_chat_state()
    st.session_state["phase4_chat_fingerprint"] = current_chat_fingerprint
    if st.session_state.get("phase4_risk_plan_fingerprint") not in {None, current_chat_fingerprint}:
        _clear_risk_state()

    with overview_tab:
        presentation = view.get("presentation") or {}
        risk_counts = presentation.get("risk_counts") or {}
        if result.get("testing_notice"):
            st.warning(str(result["testing_notice"]))
        status_text = STATUS_LABELS.get(view["decision_status"], view["decision_status"])
        if view["decision_status"] == "planner_degraded":
            st.warning(f"方案状态：{status_text}。请先阅读下方“先看结论”，再决定是否继续。")
        elif view["display_status"] == "complete":
            st.success(f"方案状态：{status_text}")
        elif view["display_status"] == "partial":
            st.warning(f"方案状态：{status_text}")
        else:
            st.error(f"方案状态：{status_text}")
        st.subheader("先看结论")
        harness_audit = st.session_state.get("phase4_harness_audit") or {}
        field_gate = st.session_state.get("phase4_field_trial_gate") or {}
        if presentation.get("direct_execution_ready") and field_gate.get("field_trial_ready"):
            st.success(str(presentation.get("execution_message") or "当前装车清单可用于执行。"))
        elif presentation.get("direct_execution_ready"):
            st.error("方案计算已完成，但暂不能作为现场执行依据。")
            _render_harness_gate_failure(field_gate.get("reasons"))
        else:
            st.warning(str(presentation.get("execution_message") or "当前方案不能直接执行。"))
        if harness_audit.get("ok"):
            st.caption("Harness 审计：已写入脱敏本地事件记录。")
        else:
            audit_reason = _harness_gate_reason_details(
                [harness_audit.get("error_code") or "audit_write_failed"]
            )[0]
            st.error("Harness 审计记录未完成，当前不得现场放行。")
            st.caption("原因：" + audit_reason["reason"])
            st.caption("处理建议：" + audit_reason["action"])
        st.info("推荐下一步：" + str(presentation.get("next_action") or "请人工复核。"))
        columns = st.columns(5)
        execution_label = (
            "仅供影子复核"
            if not field_gate.get("field_trial_ready")
            else (
                "待复核"
                if view["decision_status"] == "planner_degraded"
                else ("可执行" if presentation.get("direct_execution_ready") else "不可直接执行")
            )
        )
        plan_label = {"complete": "完整", "partial": "部分", "blocked": "已阻断"}.get(
            view["display_status"], "需复核"
        )
        if view["decision_status"] == "planner_degraded" and plan_label == "完整":
            plan_label = "完整（需复核）"
        columns[0].metric("当前执行", execution_label)
        columns[1].metric("已装/总数", f"{view['counts']['placed']} / {view['counts']['cargo']}")
        columns[2].metric("未装货物", view["counts"]["unplaced"])
        columns[3].metric("使用车辆", view["counts"]["vehicle"])
        columns[4].metric("方案状态", plan_label)
        cause_summary = presentation.get("unplaced_cause_summary") or {}
        if view["counts"]["unplaced"] and cause_summary.get("available"):
            st.info(
                "未装原因总量拆分："
                + str(cause_summary.get("message"))
                + " 该拆分不能逐件证明某个货物绝对不可装。"
            )
        elif view["counts"]["unplaced"]:
            st.warning(
                "当前未装总数缺少可守恒的求解上下界，不能把页面中的单件提示"
                "解释成物理不可行结论；请重新运行当前算法后再判断。"
            )
        risk_columns = st.columns(5)
        risk_columns[0].metric("必须处理", risk_counts.get("hard_fail", 0))
        risk_columns[1].metric("建议检查", risk_counts.get("warning", 0))
        risk_columns[2].metric("现场确认", risk_counts.get("manual_review", 0))
        risk_columns[3].metric("尚未完成判断", risk_counts.get("not_evaluated", 0))
        risk_columns[4].metric("配载计算时长", format_elapsed_hms(decision.get("elapsed")))
        st.caption(
            "配载计算时长来自当前 Decision Package 的 elapsed 秒数；不包含页面停留、报告导出和人工审核时间。"
        )
        utilization_columns = st.columns(3)
        utilization_columns[0].metric(
            "空间利用率", _ratio_label(presentation.get("volume_utilization"))
        )
        utilization_columns[1].metric(
            "重量利用率", _ratio_label(presentation.get("weight_utilization"))
        )
        utilization_columns[2].metric(
            "尾车状态",
            str((presentation.get("tail_vehicle") or {}).get("vehicle_id") or "单车/未识别"),
        )
        st.caption(
            str((presentation.get("tail_vehicle") or {}).get("message") or "尾车信息未提供。")
        )
        st.caption(str(presentation.get("evaluation_message") or ""))
        st.write("已选车辆：", "、".join(view["selected_vehicle_ids"]) or "无")
        if result.get("simple_vehicle_plan"):
            st.write("演示固定车辆成本（非报价）：", view["commercial"]["vehicle_cost"])
            st.dataframe(
                pd.DataFrame(result["simple_vehicle_plan"]["vehicle_cost_breakdown"]),
                width="stretch",
                hide_index=True,
            )
            st.caption("该金额仅用于演示固定车辆成本比较，不是完整运费、报价、收入或净利润。")
            if result["simple_vehicle_plan"].get("time_budget_exhausted"):
                st.warning(
                    "运行时间已到。当前仅展示已完成安全校验的结果；未装货物中可能存在系统尚未完成判断的项目。"
                )
        else:
            st.write(
                "演示固定车辆成本（非报价）：",
                view["commercial"]["vehicle_cost"]
                if view["commercial"]["cost_available"]
                else "车辆表未提供报价",
            )
        safety_columns = st.columns(3)
        safety_columns[0].metric(
            "计算结果状态", "需要复核" if view["decision_status"] == "planner_degraded" else "正常"
        )
        safety_columns[1].metric(
            "备用计算结果", "已采用，请核对" if view["fallbacks"]["solver"] else "未采用"
        )
        safety_columns[2].metric(
            "说明服务状态",
            "已使用本地说明" if view["fallbacks"]["explanation"] else "本地受约束说明",
        )
        recognition = ((result.get("validation") or {}).get("normalization") or {}).get(
            "summary"
        ) or {}
        if len(view["selected_vehicle_ids"]) == 1 and view["counts"]["unplaced"] == 0:
            st.info(
                f"为什么只用 1 辆车？本次系统最终识别 {view['counts']['cargo']} 件货物，"
                f"车辆 {view['selected_vehicle_ids'][0]} 已经把全部货物装完。"
                "在能够全部装完的前提下，少用车辆通常能减少车辆成本、调度和交接次数，因此没有强行增加第二辆车。"
            )
            if recognition.get("source_cargo_rows") == recognition.get(
                "recognized_cargo_pieces"
            ) and not recognition.get("quantity_source_column"):
                st.warning(
                    f"请注意：您的货物表只有 {recognition.get('source_cargo_rows', view['counts']['cargo'])} 行，且未识别到数量列，"
                    "系统按一行一件计算。如果实际是 1000 件，请回到“订单导入”补充数量列后重新运行。"
                )
        if view["errors"]:
            st.error(
                "系统返回了待处理错误；当前不能把错误项当作已完成判断。请查看技术详情或修正输入后重试。"
            )
        st.info("完整检查项、受影响货物和现场处理说明请到“方案解释”页查看。")
        with st.expander("专业人员：查看计算与追溯信息"):
            st.json(
                {
                    "trace_id": view.get("trace_id"),
                    "decision_status": view.get("decision_status"),
                    "plan_type": view.get("plan_type"),
                    "errors": view.get("errors"),
                    "planning_mode_note": result.get("planning_mode_note"),
                }
            )

    with detail_tab:
        filter_columns = st.columns(3)
        vehicle_filter = filter_columns[0].selectbox(
            "按车辆筛选", ["全部"] + view["vehicle_filters"], key="phase4_vehicle_filter"
        )
        status_filter = filter_columns[1].selectbox(
            "按装载状态筛选", ["全部", "已装", "未装"], key="phase4_status_filter"
        )
        unload_filter = filter_columns[2].selectbox(
            "按卸货组筛选",
            ["全部"] + [str(item) for item in view["unload_filters"]],
            key="phase4_unload_filter",
        )
        placed = (
            view["placed_rows"]
            if vehicle_filter == "全部"
            else [row for row in view["placed_rows"] if row.get("vehicle_id") == vehicle_filter]
        )
        unplaced = view["unplaced_rows"]
        if unload_filter != "全部":
            placed = [row for row in placed if str(row.get("unload_seq")) == unload_filter]
            unplaced = [row for row in unplaced if str(row.get("unload_seq")) == unload_filter]
        if status_filter in {"全部", "已装"}:
            st.markdown("**已装货物**")
            st.dataframe(
                pd.DataFrame(build_placed_display_rows(placed)),
                width="stretch",
                hide_index=True,
                height=440,
            )
        if status_filter in {"全部", "未装"}:
            st.markdown("**未装货物及原因**")
            st.dataframe(
                pd.DataFrame(build_unplaced_display_rows(unplaced)),
                width="stretch",
                hide_index=True,
                height=360,
            )
        with st.expander("专业人员：查看原始装车与诊断字段"):
            st.markdown("**原始已装记录**")
            st.dataframe(pd.DataFrame(placed), width="stretch", hide_index=True, height=260)
            st.markdown("**原始未装诊断**")
            st.dataframe(pd.DataFrame(unplaced), width="stretch", hide_index=True, height=220)

    with candidate_tab:
        chain_rows = any(
            row.get("audit_type") == "vehicle_chain_step" for row in view["candidate_rows"]
        )
        st.subheader("车辆试算与使用情况" if chain_rows else "为什么要比较不同车辆方案？")
        if chain_rows:
            st.write(
                "大订单采用多车接力：前一辆装不下的货继续交给下一辆。下表说明每辆车实际装了多少，以及装完后还剩多少。"
            )
        else:
            st.write(
                "系统会试算不同车辆方案：先看能不能把货装完，再比较实际启用车辆的利用率、数量、成本和风险。未启用的备用车辆不计入当前方案；标注“✅ 最终采用”的才是当前正式方案。"
            )
        if view["candidate_rows"]:
            candidate_frame = pd.DataFrame(build_candidate_display_rows(view["candidate_rows"]))
            st.dataframe(candidate_frame, width="stretch", hide_index=True, height=380)
            st.caption(
                "“未提供”表示车辆数据中没有对应利用率或成本证据，不等于 0。最终选择来自原有规划和安全校验结果，界面只负责说明。"
            )
            with st.expander("专业人员：查看原始车辆试算审计字段"):
                st.dataframe(
                    pd.DataFrame(view["candidate_rows"]),
                    width="stretch",
                    hide_index=True,
                    height=300,
                )
        else:
            st.info(
                "本次只运行了一个车辆方案，因此没有多方案比较表。这不是故障。若要演示此功能，请运行左侧“小车部分装载与大车完整装载”，或在上传订单时选择“逐车方案比较”。"
            )
            if result.get("planning_mode_note"):
                st.caption(result["planning_mode_note"])

    with llm_tab:
        if not deepseek_key_available:
            st.warning("当前未配置 DEEPSEEK_API_KEY；多视角解释、问答和报告仍可使用本地事实模板。")
        else:
            st.info(
                "DeepSeek 功能已自动启用。模型可读取当前方案 Decision Package、货物、车辆、坐标、"
                "规则和订单数据用于通俗解释；它不能修改方案、规则、审核状态或现场操作。"
                "所有正式事实仍由本地代码锁定并做证据校验。"
            )
        st.subheader("当前方案的一句话结论")
        presentation = view.get("presentation") or {}
        st.info(
            str(
                presentation.get("headline")
                or presentation.get("execution_message")
                or "请根据当前方案完成现场复核。"
            )
        )
        st.caption(
            "以下解读只针对当前方案；DeepSeek 可读取当前方案数据，但所有正式事实由本地代码锁定并做证据校验。"
        )
        current_delivery_polish = st.session_state.get("phase4_delivery_polish")
        if not ensure_delivery_polish_current(current_delivery_polish, decision):
            current_delivery_polish = None
            st.session_state["phase4_delivery_polish"] = None
        if st.button("生成通俗解读", key="phase4_generate_delivery_polish", type="primary"):
            current_delivery_polish = generate_delivery_polish(
                decision,
                _delivery_polish_provider(),
                raw_context=result.get("validation"),
            )
            st.session_state["phase4_delivery_polish"] = current_delivery_polish
            st.session_state["phase4_delivery_polish_fingerprint"] = current_delivery_polish[
                "decision_fingerprint"
            ]
            st.session_state["phase4_delivery_polish_notice"] = (
                "已按当前方案生成解读；方案变化后会自动失效。"
            )
        if current_delivery_polish:
            _render_delivery_walkthrough(current_delivery_polish["items"][DELIVERY_KIND_RISK])
        else:
            st.caption("点击“生成通俗解读”后，系统才会尝试联网润色；未点击时不会调用 Provider。")
        if st.session_state.get("phase4_delivery_polish_notice"):
            st.success(st.session_state["phase4_delivery_polish_notice"])
        with st.expander("查看技术证据与约束说明"):
            st.caption(
                "模型只返回占位符文案骨架；系统随后填入本地锁定事实。任何非法输出、超时、无 Key 或方案指纹变化都会回退本地模板。"
            )
        st.subheader("一、系统规则风险（真实判定）")
        st.caption("以下内容直接来自当前方案的规则记录；不会重新执行规则，也不会由模型改写。")
        risk_audience = RISK_AUDIENCES[audience_label]
        filter_columns = st.columns(4)
        selected_risk_status_labels = filter_columns[0].multiselect(
            "检查结论",
            list(RISK_STATUS_FILTERS),
            default=[],
            placeholder="请选择",
            key="phase4_risk_statuses",
        )
        risk_statuses = [RISK_STATUS_FILTERS[label] for label in selected_risk_status_labels]
        risk_rule_id = filter_columns[1].selectbox(
            "检查项",
            ["全部"] + list(RULE_CATALOG),
            format_func=lambda value: (
                "全部"
                if value == "全部"
                else (
                    _risk_name(value)
                    if risk_audience == "worker"
                    else f"{value} · {_risk_name(value)}"
                )
            ),
            key="phase4_risk_rule_id",
        )
        risk_cargo_id = (
            filter_columns[2]
            .text_input(
                "货物 ID（精确匹配）",
                key="phase4_risk_cargo_id",
            )
            .strip()
        )
        risk_page = filter_columns[3].number_input(
            "受影响实体页码",
            min_value=1,
            value=1,
            step=1,
            key="phase4_risk_page",
        )
        risk_view = RuleRiskPresentationService(decision).build(
            risk_audience,
            page=int(risk_page),
            page_size=25,
            statuses=risk_statuses,
            rule_id=None if risk_rule_id == "全部" else risk_rule_id,
            cargo_id=risk_cargo_id or None,
        )
        risk_metrics = st.columns(6)
        risk_metrics[0].metric("必须处理", risk_view.hard_fail_count)
        risk_metrics[1].metric("建议检查", risk_view.warning_count)
        risk_metrics[2].metric("现场确认", risk_view.manual_review_count)
        risk_metrics[3].metric("尚未完成判断", risk_view.not_evaluated_count)
        risk_metrics[4].metric("受影响货物", risk_view.affected_cargo_count)
        risk_metrics[5].metric("受影响车辆", risk_view.affected_vehicle_count)
        if risk_view.missing_rule_ids:
            st.error(
                "缺少检查记录："
                + "、".join(_risk_name(rule_id) for rule_id in risk_view.missing_rule_ids)
            )
        if risk_view.duplicate_rule_ids:
            st.error(
                "同一检查项有重复记录，系统拒绝自动选择："
                + "、".join(_risk_name(rule_id) for rule_id in risk_view.duplicate_rule_ids)
            )
        risk_rows = []
        for item in risk_view.rules:
            catalog = RULE_CATALOG[item.rule_id]
            passed = item.status in {"pass", "not_applicable"}
            row = {
                "检查项": catalog["rule_name"],
                "现场结论": risk_status_label(item.status),
                "处理优先级": "无需处理"
                if passed
                else _SEVERITY_LABELS.get(item.severity, "已记录"),
                "处理方式": "本次无需动作"
                if passed
                else _ENFORCEMENT_LABELS.get(item.enforcement, "按现场说明处理"),
                "受影响货物总数": item.affected_cargo.total_count,
                "本页货物": "、".join(item.affected_cargo.ids),
                "受影响车辆总数": item.affected_vehicles.total_count,
                "本页车辆": "、".join(item.affected_vehicles.ids),
                "判断说明": "记录需要人工复核" if item.boundary_code else "已记录本次检查结论",
            }
            if risk_audience != "worker":
                row["技术编号"] = item.rule_id
            risk_rows.append(row)
        if risk_rows:
            st.dataframe(pd.DataFrame(risk_rows), width="stretch", hide_index=True)
        else:
            st.info("当前筛选条件下没有规则记录。ID 仅支持精确匹配。")
        for item in risk_view.rules:
            if item.status not in {"fail", "warning", "manual_review", "not_evaluated"}:
                continue
            catalog = RULE_CATALOG[item.rule_id]
            title = f"{catalog['rule_name']} · {risk_status_label(item.status)}"
            if risk_audience != "worker":
                title = f"{item.rule_id} · {title}"
            with st.expander(title):
                st.write("检查结论：", risk_status_label(item.status))
                st.write("现场影响：", catalog["operational_impact"])
                if item.recovery_action_codes:
                    st.write("已记录动作：", catalog["recommended_action"])
                if item.evidence:
                    evidence_rows = [
                        {
                            "证据项目": _EVIDENCE_LABELS.get(atom.label_code, "已记录数值"),
                            "记录值": atom.value,
                            "单位": atom.unit or "",
                        }
                        for atom in item.evidence
                    ]
                    st.dataframe(pd.DataFrame(evidence_rows), width="stretch", hide_index=True)
                    if risk_audience != "worker":
                        st.caption("技术字段：" + "、".join(atom.fact_id for atom in item.evidence))

        st.subheader("二、给当前岗位看的通俗说明")
        st.caption(
            "DeepSeek 最多选择风险类别顺序和本地模板编号；下面每个字和每个事实值仍由本地确定性代码生成。"
        )
        plan_source = "local_template"
        plan = default_risk_explanation_plan(risk_audience)
        stored_plan = st.session_state.get("phase4_risk_plan")
        if (
            isinstance(stored_plan, dict)
            and st.session_state.get("phase4_risk_plan_fingerprint") == current_chat_fingerprint
        ):
            try:
                plan = validate_risk_explanation_plan(stored_plan, expected_audience=risk_audience)
                plan_source = st.session_state.get("phase4_risk_plan_source") or "local_template"
            except ValueError:
                _clear_risk_state()
        if st.button("让 DeepSeek 选择说明结构（只读当前方案）", key="phase4_risk_plan_button"):
            provider = _explanation_provider()
            try:
                if provider is None:
                    raise RuntimeError("provider_unavailable")
                raw_plan = dict(provider.propose_risk_plan(risk_audience))
                selected_plan = validate_risk_explanation_plan(
                    raw_plan, expected_audience=risk_audience
                )
                if not ensure_risk_view_current(risk_view, decision):
                    raise ValueError("plan_changed")
                st.session_state["phase4_risk_plan"] = raw_plan
                st.session_state["phase4_risk_plan_source"] = "deepseek_risk_plan"
                st.session_state["phase4_risk_plan_fingerprint"] = current_chat_fingerprint
                plan = selected_plan
                plan_source = "deepseek_risk_plan"
            except Exception as exc:
                st.session_state["phase4_risk_plan"] = None
                st.session_state["phase4_risk_plan_source"] = "provider_fallback_template"
                st.session_state["phase4_risk_plan_fingerprint"] = current_chat_fingerprint
                plan = default_risk_explanation_plan(risk_audience)
                plan_source = "provider_fallback_template"
                st.warning("联网结构识别不可用，已使用本地模板。")
        risk_explanation = render_risk_explanation(risk_view, plan)
        st.info(risk_explanation["summary"])
        for card in risk_explanation["cards"]:
            active = (
                "、".join(
                    _risk_name(rule_id)
                    if risk_audience == "worker"
                    else f"{rule_id} · {_risk_name(rule_id)}"
                    for rule_id in card["active_rule_ids"]
                )
                or "无"
            )
            st.markdown(f"#### 需关注检查项：{active}")
            st.write(card["explanation"])
            st.caption(
                f"必须处理 {card['fail_count']}｜建议检查 {card['warning_count']}｜"
                f"现场确认 {card['manual_review_count']}｜尚未完成判断 {card['not_evaluated_count']}"
            )
            if card["example_entities"]:
                st.write("示例受影响实体：", "、".join(card["example_entities"]))
        for boundary in risk_explanation["boundaries"]:
            st.warning(boundary)
        source_label = {
            "local_template": "本地默认计划 + 本地模板",
            "deepseek_risk_plan": "DeepSeek 结构计划 + 本地模板",
            "provider_fallback_template": "联网不可用 + 本地模板",
        }[plan_source]
        st.caption(f"说明来源：{source_label}。方案变化后，这份说明会自动失效。")
        audit_controls = st.columns(2)
        if audit_controls[0].button("记录当前风险视图到审计", key="phase4_risk_audit_record"):
            if ensure_risk_view_current(risk_view, decision):
                risk_audit_entry = build_risk_audit_entry(
                    risk_view,
                    visible_rules=risk_view.rules,
                    source=plan_source,
                    filter_snapshot={
                        "statuses": risk_statuses,
                        "rule_id": risk_rule_id,
                        "cargo_id": risk_cargo_id,
                        "page": int(risk_page),
                    },
                )
                st.session_state["phase4_risk_audit"].append(risk_audit_entry)
                _record_harness_event(
                    {
                        "contract_version": risk_audit_entry["contract_version"],
                        "event_type": "risk_view_recorded",
                        "recorded_at": risk_audit_entry["recorded_at"],
                        "trace_id": risk_audit_entry["trace_id"],
                        "decision_fingerprint": risk_audit_entry["decision_fingerprint"],
                        "audience": risk_audit_entry["audience"],
                        "visible_rule_ids": risk_audit_entry["visible_rule_ids"],
                        "risk_counts": risk_audit_entry["risk_counts"],
                        "filter_snapshot": risk_audit_entry["filter_snapshot"],
                    }
                )
                st.success("当前视图已写入独立风险审计；正式 Decision Package 未改变。")
            else:
                _clear_risk_state()
                st.error("方案已变化，本次风险说明已废弃。")
        if st.session_state.get("phase4_risk_audit"):
            audit_controls[1].caption("风险解释技术留痕已写入后台，不作为普通下载项。")

        st.subheader("三、当前方案的本地说明")
        explanation = view.get("explanation") or {}
        if explanation.get("status") == "not_evaluated":
            st.info(explanation.get("summary") or "当前解释不适用，请按结构化错误与补救动作处理。")
            st.dataframe(
                pd.DataFrame(view.get("recovery_actions") or []), width="stretch", hide_index=True
            )
        elif explanation.get("status") == "explanation_validation_failed":
            st.error("解释上下文校验失败；没有输出业务 claim。")
            st.json(explanation.get("errors", []))
        else:
            plain = build_plain_explanation(view, AUDIENCES[audience_label])
            st.subheader(f"给{plain['audience_label']}看的结论")
            st.info(plain["verdict"])
            st.markdown(f"**你现在最需要关注：** {plain['focus']}")
            st.markdown("**为什么这批货这样装**")
            for reason in plain["why"]:
                st.markdown(f"- {reason}")
            st.caption(plain["why_boundary"])
            st.markdown("**下一步怎么做**")
            for action in plain["actions"]:
                st.markdown(f"- {action}")
            with st.expander(f"查看技术证据（{plain['technical_claim_count']} 条）"):
                st.caption(
                    "以下内容用于审计，字段来自 Grounded Explanation；日常操作不需要逐条阅读。"
                )
                claims = explanation.get("claims", [])
                page_size = 50
                page_count = max((len(claims) + page_size - 1) // page_size, 1)
                claim_page = st.selectbox(
                    "证据分页",
                    list(range(1, page_count + 1)),
                    format_func=lambda value: f"第 {value}/{page_count} 页",
                    key="phase4_claim_page",
                )
                start = (claim_page - 1) * page_size
                for claim in claims[start : start + page_size]:
                    st.markdown(f"- `{claim.get('claim_code')}`：{claim.get('message', '')}")
                st.caption(
                    f"表达来源：{plain['expression_source']}｜解释降级：{bool(explanation.get('explanation_fallback_applied'))}｜证据绑定：{len(explanation.get('bindings', {}))}"
                )
        if st.session_state.get("phase4_explanation_notice"):
            st.success(st.session_state["phase4_explanation_notice"])
        if st.button("按当前受众切换本地说明", key="phase4_rerender"):
            updated = attach_package_explanation(
                decision,
                audience=AUDIENCES[audience_label],
            )
            st.session_state["phase4_result"] = {
                **result,
                "decision": updated,
                "view": build_operator_view(updated),
            }
            st.session_state["phase4_explanation_notice"] = (
                f"已按“{audience_label}”重新组织说明；车辆、坐标、规则结果和评分均未改变。"
            )
            st.rerun()

    with chat_tab:
        st.subheader("四、当前方案问答")
        st.caption(
            "这里是装车配载领域的方案问答助手。日常模糊问法也能理解，但只回答当前方案里已经存在的事实；不会编造车辆、货物、坐标、风险或发车结论。"
        )

        chat_controls = st.columns([1, 3])
        if chat_controls[0].button("清空当前显示", key="phase4_chat_clear", width="stretch"):
            _clear_chat_state()
            st.session_state["phase4_chat_fingerprint"] = current_chat_fingerprint
            st.rerun()
        chat_controls[1].caption("问答按当前任务和版本保存；清空显示不会删除SQLite历史记录。")

        placed_ids = [
            str(row.get("cargo_id"))
            for row in decision.get("result_df") or []
            if row.get("cargo_id")
        ]
        unplaced_ids = [
            str(row.get("cargo_id"))
            for row in decision.get("unplaced_df") or []
            if row.get("cargo_id")
        ]
        quick_questions = [("装得怎么样", "这趟装得怎么样"), ("方案风险", "这个方案有哪些风险？")]
        if placed_ids:
            quick_questions.extend(
                [
                    (f"{placed_ids[0]} 位置", f"{placed_ids[0]} 在哪里？"),
                    (f"{placed_ids[0]} 放置事实", f"{placed_ids[0]} 为什么这样放？"),
                ]
            )
        if view.get("placed_rows"):
            quick_questions.append(("先装哪一件", "第 1 步装什么？"))
        if unplaced_ids:
            quick_questions.append(
                (f"{unplaced_ids[0]} 未装原因", f"{unplaced_ids[0]} 为什么没装进去？")
            )
        quick_questions.append(("使用车辆", "当前用了几辆车？"))
        if view.get("candidate_rows"):
            quick_questions.append(("车辆选择依据", "为什么选择这辆车？"))
        quick_columns = st.columns(min(3, max(len(quick_questions), 1)))
        for index, (label, question) in enumerate(quick_questions):
            if quick_columns[index % len(quick_columns)].button(
                label, key=f"phase4_chat_quick_{index}", width="stretch"
            ):
                _handle_chat_question(question, AUDIENCES[audience_label])
                st.rerun()

        chat_messages = st.session_state.get("phase4_chat_messages", [])
        with st.container(height=520, border=True):
            if not chat_messages:
                st.caption("还没有问答记录。可以点击上方快捷问题，或在下方输入框里直接提问。")
            for message in chat_messages:
                role = message.get("role", "assistant")
                if role == "user":
                    _, employee_body, employee_avatar = st.columns([3.0, 4.45, 0.55])
                    _render_chat_avatar(employee_avatar, "👤", "员工", "#E8F1FF")
                    with employee_body:
                        with st.container(border=True):
                            st.caption("员工")
                            st.markdown(message.get("content", ""))
                    continue

                robot_avatar, robot_body, _ = st.columns([0.55, 5.35, 2.1])
                _render_chat_avatar(robot_avatar, "🤖", "机器人", "#FFF1D6")
                with robot_body:
                    with st.container(border=True):
                        response_meta = message.get("response")
                        if isinstance(response_meta, dict):
                            _render_field_chat_response(response_meta, AUDIENCES[audience_label])
                            st.caption(
                                f"回答状态：{_chat_status_label(response_meta.get('status'))}｜"
                                f"说明来源：{_chat_source_label(response_meta.get('source'), response_meta.get('grounding_status'))}"
                            )
                            with st.expander("查看证据链"):
                                st.json(
                                    {
                                        "trace_id": response_meta.get("trace_id"),
                                        "tool_name": response_meta.get("tool_name"),
                                        "tool_arguments": response_meta.get("tool_arguments"),
                                        "verdict_code": response_meta.get("verdict_code"),
                                        "manual_review_required": response_meta.get(
                                            "manual_review_required"
                                        ),
                                        "evidence_refs": response_meta.get("evidence_refs"),
                                        "evidence_items": response_meta.get("evidence_items"),
                                        "boundary_code": response_meta.get("boundary_code"),
                                        "decision_fingerprint": response_meta.get(
                                            "decision_fingerprint"
                                        ),
                                        "fact_catalog_fingerprint": response_meta.get(
                                            "fact_catalog_fingerprint"
                                        ),
                                        "provider_attempt_count": response_meta.get(
                                            "provider_attempt_count"
                                        ),
                                        "validation_checks": response_meta.get("validation_checks"),
                                        "validation_error_codes": response_meta.get(
                                            "validation_error_codes"
                                        ),
                                        "fallback_reason": response_meta.get("fallback_reason"),
                                    }
                                )
                        else:
                            st.markdown(message.get("content", ""))
        last_response = next(
            (
                item.get("response")
                for item in reversed(st.session_state.get("phase4_chat_messages", []))
                if isinstance(item.get("response"), dict)
            ),
            None,
        )
        if last_response and last_response.get("boundary_code") == "COMPOUND_QUESTION":
            st.info("请使用上方快捷入口逐项查询；系统不会在一轮中连续调用多个工具。")

        chat_question = st.chat_input("用日常说法问当前方案…", key="phase4_chat_input")
        if chat_question:
            _handle_chat_question(chat_question, AUDIENCES[audience_label])
            st.rerun()

        if st.session_state.get("phase4_chat_persistence_error"):
            st.error(st.session_state["phase4_chat_persistence_error"])

        chat_audit = st.session_state.get("phase4_chat_audit") or []
        if chat_audit:
            st.caption("问答记录已按当前任务和版本写入SQLite；重新载入该历史方案时会恢复显示。")

    with visual_tab:
        options = view["selected_vehicle_ids"]
        if options:
            selected_vehicle = st.selectbox("查看车辆", options, key="phase4_visual_vehicle")
            model = visualization_for_vehicle(decision, selected_vehicle)
            utilization = _selected_vehicle_utilization(result, view, selected_vehicle)
            if utilization is None:
                st.info("当前方案未提供该车辆的逐车利用率，无法显示装载概况。")
            else:
                length, width, height = utilization["dimensions_cm"]
                st.markdown("#### 当前车辆装载概况")
                st.caption(
                    f"{utilization['vehicle_type']} ｜ 内部尺寸 {length:g}×{width:g}×{height:g} cm ｜ "
                    f"核定载重 {utilization['capacity_weight_kg']:,.1f} kg"
                )
                metric_columns = st.columns([1, 2, 1, 2])
                metric_columns[0].metric("当前车辆已装件数", utilization["placed_count"])
                metric_columns[1].metric(
                    "当前车辆容积",
                    f"{utilization['used_volume_m3']:.3f} / {utilization['capacity_volume_m3']:.3f} m³",
                )
                metric_columns[2].metric(
                    "当前车辆体积装载率", f"{utilization['volume_utilization']:.1%}"
                )
                with metric_columns[3]:
                    if utilization["weight_utilization"] is None:
                        st.metric("当前车辆重量装载率", "未提供")
                        st.caption("当前方案未保留逐车重量分布，不等于 0。")
                    else:
                        st.metric(
                            "当前车辆重量",
                            f"{utilization['used_weight_kg']:,.1f} / {utilization['capacity_weight_kg']:,.1f} kg",
                        )
                        st.metric("当前车辆重量装载率", f"{utilization['weight_utilization']:.1%}")
            if model["empty"]:
                st.info("当前车辆没有可视化货物。")
            else:
                st.caption(
                    "默认一次显示当前车辆全部货物；装车步骤、突出、隐藏、车头示意和分层视图均在浏览器本地更新，不会重新计算方案。"
                )
                render_loading_viewer(
                    decision["visualization"],
                    selected_vehicle,
                    key=f"phase4_three_viewer_{selected_vehicle}",
                    report_identity=_current_report_identity(),
                )
                st.markdown("#### 整车全量货物清单")
                st.caption(
                    f"以下清单固定显示当前车辆全部 {len(model['boxes'])} 件货物，不随3D步骤和隐藏筛选变化。"
                )
                visual_rows = [
                    {
                        "货物编号": box.get("cargo_id"),
                        "装车步骤": box.get("load_seq"),
                        "卸货顺序": box.get("unload_seq")
                        if box.get("unload_seq") is not None
                        else "未提供",
                        "放置坐标（厘米）": f"({box.get('x')}, {box.get('y')}, {box.get('z')})",
                        "实际占用尺寸（长×宽×高/厘米）": f"{box.get('dim_x')} × {box.get('dim_y')} × {box.get('dim_z')}",
                        "风险提示": box.get("risk_tags") or "无",
                    }
                    for box in model["boxes"]
                ]
                st.dataframe(pd.DataFrame(visual_rows), width="stretch", hide_index=True)
                with st.expander("专业人员：查看原始三维坐标字段"):
                    st.dataframe(pd.DataFrame(model["boxes"]), width="stretch", hide_index=True)
        else:
            presentation = view.get("presentation") or {}
            if view.get("display_status") == "blocked":
                st.markdown("#### 本场景的计算结果：未形成安全摆放方案")
                st.warning(str(presentation.get("status_label") or "当前方案已被系统阻断。"))
                for limitation in presentation.get("primary_limitations") or []:
                    st.write(f"- {limitation}")
                unplaced_display = build_unplaced_display_rows(view.get("unplaced_rows") or [])
                if unplaced_display:
                    st.markdown("**未装货物与原因**")
                    st.dataframe(pd.DataFrame(unplaced_display), width="stretch", hide_index=True)
                st.info(
                    "没有三维装载图，是因为系统没有得到通过校验的摆放坐标；为避免误导，不会生成虚假位置。"
                )
                next_action = str(
                    presentation.get("next_action") or "请根据未装原因调整车辆或货物后重新计算。"
                )
                st.markdown("**下一步建议**")
                st.write(next_action)
            else:
                st.info("当前方案没有可显示的空间可视化数据。")

    with export_tab:
        presentation = view.get("presentation") or {}
        _render_plan_queue_export()
        st.divider()
        with st.expander("现场安全证据与签字放行", expanded=False):
            _render_field_release_controls()
        with st.expander("本地人工审核记录", expanded=False):
            _render_audit_review_controls(decision, presentation)
        st.subheader("四份现场交付文件")
        st.caption(
            "公开目录保存装车指导 PDF、逐件装车明细 XLSX、风险提示 PDF 和交互式 3D HTML。技术留痕会单独保存，不作为普通下载项。"
        )
        current_label = st.session_state.get("phase4_delivery_batch_label") or default_batch_label(
            decision
        )
        batch_label = st.text_input(
            "本次导出批次名称", value=current_label, key="phase4_delivery_batch_label_input"
        )
        st.caption(f"保存根目录：{_delivery_output_root()}")
        report_identity = _current_report_identity()
        delivery_ready = bool(
            report_identity and not st.session_state.get("phase4_persistence_error")
        )
        if not delivery_ready:
            st.error("当前结果尚未形成可恢复的任务版本，不能生成可复核报告。")
        elif not report_identity["release_allowed"]:
            st.warning("当前方案不能自动放行；仍可生成带有明确禁止放行标记的影子复核材料。")
        if st.button(
            "保存四份交付文件",
            key="phase4_save_delivery_bundle",
            type="primary",
            disabled=not delivery_ready,
        ):
            polish = st.session_state.get("phase4_delivery_polish")
            if not ensure_delivery_polish_current(polish, decision):
                polish = None
            delivery_result = write_delivery_bundle(
                decision,
                _delivery_output_root(),
                batch_label,
                polish,
                provider=_delivery_polish_provider(),
                report_identity=report_identity,
            )
            if delivery_result.get("status") == "ok":
                st.session_state["phase4_delivery_polish_notice"] = (
                    "导出报告已包含 DeepSeek 辅助事实解读。"
                    if delivery_result.get("llm_explanation_used")
                    else "导出报告已包含事实解读；本次未调用 LLM，已明确标注本地模板降级。"
                )
            st.session_state["phase4_delivery_result"] = delivery_result
            st.session_state["phase4_delivery_batch_label"] = batch_label
        delivery_result = st.session_state.get("phase4_delivery_result")
        if isinstance(delivery_result, dict):
            if (
                delivery_result.get("status") == "ok"
                and delivery_result.get("decision_fingerprint") == decision_fingerprint(decision)
                and delivery_result.get("report_identity") == report_identity
            ):
                export_names = {
                    "loading_guide_pdf": "装车指导 PDF",
                    "risk_pdf": "风险提示 PDF",
                    "visualization_html": "交互式 3D 可视化 HTML",
                    "loading_detail_xlsx": "逐件装车明细 XLSX",
                }
                delivery_files = delivery_result.get("files")
                actual_file_keys = (
                    set(delivery_files) if isinstance(delivery_files, dict) else set()
                )
                if actual_file_keys == set(export_names):
                    st.success(f"已保存到：{delivery_result['public_dir']}")
                    for name, path_text in delivery_files.items():
                        path = Path(path_text)
                        mime = {
                            ".html": "text/html",
                            ".pdf": "application/pdf",
                            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        }[path.suffix]
                        st.download_button(
                            f"下载 {export_names[name]}",
                            path.read_bytes(),
                            path.name,
                            mime,
                            key=f"phase4_delivery_{name}",
                        )
                elif "loading_pdf" in actual_file_keys:
                    st.error(
                        "检测到旧版三文件导出结果，不能标记为四文件交付。"
                        "请重启操作台后重新点击“保存四份交付文件”。"
                    )
                else:
                    st.error("导出结果不符合四文件协议，请重新生成；若仍出现请重启操作台。")
            elif delivery_result.get("status") == "blocked":
                error_code = str(delivery_result.get("error_code") or "").strip()
                if error_code:
                    st.code(error_code, language=None)
                st.error(
                    "四份文件未完整生成：" + str(delivery_result.get("reason") or "未知导出错误")
                )
else:
    waiting_tabs = (
        overview_tab,
        llm_tab,
        chat_tab,
        detail_tab,
        candidate_tab,
        visual_tab,
        export_tab,
    )
    if workflow_layout is not None:
        waiting_tabs = tuple(workflow_layout["containers"].values())
    for tab in waiting_tabs:
        with tab:
            st.info("运行订单后显示此区域。")
    with export_tab:
        _render_plan_queue_export()

_finalize_workflow_regions(workflow_layout)
