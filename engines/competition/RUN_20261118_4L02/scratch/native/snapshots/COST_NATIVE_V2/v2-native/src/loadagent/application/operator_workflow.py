"""Read-only workflow projection and navigation definitions for the operator console."""

from __future__ import annotations

from typing import Any, Mapping

from src.loadagent.application.operator_status import build_operator_status_view


LEGACY_TABS = "legacy_tabs"
STAGED_WORKSPACE = "staged_workspace"
WORKFLOW_MODES = {LEGACY_TABS, STAGED_WORKSPACE}

DISPATCH_MANUAL = "manual"
DISPATCH_DYNAMIC = "dynamic"
DISPATCH_MODES = {DISPATCH_MANUAL, DISPATCH_DYNAMIC}
WORKFLOW_STAGES = (
    ("task_data", "1. 任务与数据"),
    ("plan_compare", "2. 方案生成与比较"),
    ("risk_review", "3. 风险审核与3D核对"),
    ("decision_delivery", "4. 人工决策与交付"),
)
REGION_STAGE_IDS = {
    "import": "task_data",
    "overview": "plan_compare",
    "candidate": "plan_compare",
    "llm": "risk_review",
    "chat": "risk_review",
    "detail": "risk_review",
    "visual": "risk_review",
    "export": "decision_delivery",
}


def resolve_workflow_mode(config: Mapping[str, Any] | None) -> str:
    """Return the safe default unless the local UI flag explicitly enables Slice 1."""
    ui = config.get("ui") if isinstance(config, Mapping) else None
    value = str(ui.get("workflow_mode") or LEGACY_TABS) if isinstance(ui, Mapping) else LEGACY_TABS
    return value if value in WORKFLOW_MODES else LEGACY_TABS


def resolve_dispatch_mode(config: Mapping[str, Any] | None) -> str:
    """首屏配载模式：manual=原导入流程（默认），dynamic=动态车货匹配台。

    与 workflow_mode 同风格：未知值一律回退安全默认 manual，保证一键回退。
    """
    ui = config.get("ui") if isinstance(config, Mapping) else None
    value = (
        str(ui.get("dispatch_mode") or DISPATCH_MANUAL)
        if isinstance(ui, Mapping)
        else DISPATCH_MANUAL
    )
    return value if value in DISPATCH_MODES else DISPATCH_MANUAL


def build_operator_workflow_view(
    result: Mapping[str, Any] | None,
    review: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Combine existing read-only result and status views without changing plan facts."""
    decision = result.get("decision") if isinstance(result, Mapping) else None
    view = result.get("view") if isinstance(result, Mapping) else None
    status = build_operator_status_view(decision if isinstance(decision, Mapping) else None, review)
    return {
        "status": status,
        "has_current_result": isinstance(decision, Mapping) and isinstance(view, Mapping),
        "decision_status": str(view.get("decision_status") or "NOT_AVAILABLE")
        if isinstance(view, Mapping)
        else "NOT_AVAILABLE",
        "display_status": str(view.get("display_status") or "NOT_AVAILABLE")
        if isinstance(view, Mapping)
        else "NOT_AVAILABLE",
        "stages": tuple(
            {"stage_id": stage_id, "label": label} for stage_id, label in WORKFLOW_STAGES
        ),
    }
