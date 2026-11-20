"""Read-only presentation for rolling dispatch advice.

Business facts remain owned by ``DispatchAdvice`` and ``SimulationCoordinator``;
this module only normalizes them for the operator view and sends explicit actions
back through the coordinator command boundary.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

import streamlit as st


_ASSURANCE = {
    "product_label": "RESEARCH_PROTOTYPE",
    "evidence_label": "NON_ENTERPRISE_FIXTURE",
    "release_decision": "NO_GO_PRODUCTION_AUTOMATION",
    "field_operator_signoff": "NOT_RUN",
}


def _profit_quantiles(raw: Mapping[str, Any]) -> dict[str, float | None]:
    return {
        key: raw.get(source)
        for key, source in (
            ("p10", "contribution_profit_p10_yuan"),
            ("p50", "contribution_profit_p50_yuan"),
            ("p90", "contribution_profit_p90_yuan"),
        )
    }


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _profit_breakdown(raw: Mapping[str, Any]) -> dict[str, Any]:
    # Do not infer unavailable cost components from a profit quantile.
    return {
        "revenue_yuan": None,
        "vehicle_cost_yuan": None,
        "waiting_cost_yuan": None,
        "sla_penalty_yuan": None,
        "temporary_vehicle_cost_yuan": None,
        "loading_rework_cost_yuan": None,
        "carryover_cost_yuan": None,
        "contribution_profit_p10_yuan": raw.get("contribution_profit_p10_yuan"),
        "contribution_profit_p50_yuan": raw.get("contribution_profit_p50_yuan"),
        "contribution_profit_p90_yuan": raw.get("contribution_profit_p90_yuan"),
        "incremental_profit_vs_now_p50_yuan": raw.get("incremental_profit_vs_now_p50_yuan"),
        "cost_completeness": str(raw.get("cost_completeness") or "UNKNOWN").upper(),
    }


def _cargo_groups(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    cargo_ids = [str(value) for value in row.get("cargo_ids") or ()]
    groups = []
    for order_id in row.get("order_ids") or ():
        order = str(order_id)
        matching = [value for value in cargo_ids if value == order or value.startswith(f"{order}-")]
        groups.append({"order_id": order, "cargo_ids": matching, "piece_count": len(matching)})
    return groups


def build_dispatch_advice_view(
    advice: Mapping[str, Any],
    *,
    now: datetime,
    follower: bool,
) -> dict[str, Any]:
    if not isinstance(advice, Mapping) or not advice.get("advice_sha256"):
        raise ValueError("dispatch_advice_required")
    status = str(advice.get("status") or "UNKNOWN").upper()
    rows: list[dict[str, Any]] = []
    for raw in advice.get("alternatives") or ():
        if not isinstance(raw, Mapping):
            raise ValueError("dispatch_advice_alternative_invalid")
        action = str(raw.get("action") or "").upper()
        if status == "FORECAST_NOT_READY" and action != "DISPATCH_NOW":
            continue
        wait_minutes = raw.get("wait_minutes")
        action_label = (
            "DISPATCH_NOW"
            if action == "DISPATCH_NOW"
            else f"WAIT_{int(wait_minutes)}"
            if action == "WAIT" and wait_minutes is not None
            else action
        )
        dispatch_now = action == "DISPATCH_NOW"
        reason_codes = list(raw.get("reason_codes") or ())
        feasibility_scope = str(raw.get("feasibility_scope") or "").upper()
        calibration_status = next(
            (
                code.removeprefix("FORECAST_CALIBRATION_")
                for code in reason_codes
                if code.startswith("FORECAST_CALIBRATION_")
            ),
            None,
        )
        command_reason = "WAIT_NOT_CURRENT_3D_RULE_VERIFIED" if action == "WAIT" else None
        rows.append(
            {
                "alternative_id": str(raw.get("alternative_id") or ""),
                "action": action_label,
                "action_type": action,
                "wait_minutes": wait_minutes,
                "candidate_id": raw.get("candidate_id") if dispatch_now else None,
                "order_ids": list(raw.get("current_order_ids") or ()) if dispatch_now else [],
                "cargo_ids": list(raw.get("current_cargo_ids") or ()) if dispatch_now else [],
                "vehicle_type_ids": list(raw.get("vehicle_type_ids") or ()),
                "piece_count": int(raw.get("current_cargo_piece_count") or 0),
                "profit_quantiles": _profit_quantiles(raw),
                "incremental_profit_p50_yuan": raw.get("incremental_profit_vs_now_p50_yuan"),
                "sla_breach_probability": raw.get("sla_breach_probability"),
                "reason_codes": reason_codes,
                "feasibility_scope": feasibility_scope,
                "geometry_rule_validation": (
                    "VERIFIED"
                    if feasibility_scope == "CURRENT_3D_RULE_VERIFIED"
                    else "NOT_RUN"
                    if action == "WAIT"
                    else "UNKNOWN"
                ),
                "forecast_scenario_semantics": (
                    "HISTORICAL_QUANTILES"
                    if "HISTORICAL_QUANTILE_SCENARIOS" in reason_codes
                    else None
                ),
                "forecast_calibration_status": calibration_status,
                "cargo_groups": _cargo_groups(
                    {
                        "order_ids": list(raw.get("current_order_ids") or ())
                        if dispatch_now
                        else [],
                        "cargo_ids": list(raw.get("current_cargo_ids") or ())
                        if dispatch_now
                        else [],
                    }
                ),
                "profit_breakdown": _profit_breakdown(raw),
                "defer_reasons": list(raw.get("reason_codes") or ()) if action == "WAIT" else [],
                "reports_enabled": bool(dispatch_now and not follower and status == "ADVICE_READY"),
                "commands": {
                    "accept": {
                        "enabled": bool(dispatch_now and not follower and status == "ADVICE_READY"),
                        "reason": command_reason,
                    },
                    "export": {
                        "enabled": False,
                        "reason": command_reason or "REPORT_BACKEND_NOT_BOUND",
                    },
                },
            }
        )
    recommended_id = str(advice.get("recommended_alternative_id") or "")
    recommended = next((row for row in rows if row["alternative_id"] == recommended_id), None)
    stale = status != "ADVICE_READY" or follower
    accept_enabled = bool(
        recommended and recommended["action_type"] == "DISPATCH_NOW" and not stale
    )
    next_calculation_at = _iso(advice.get("valid_until"))
    recommended_breakdown = (
        recommended["profit_breakdown"] if recommended else _profit_breakdown({})
    )
    commands = {
        "accept": {"enabled": accept_enabled, "reason_code_required": True},
        "next_calculation": {
            "enabled": bool(status == "ADVICE_READY" and not follower),
            "at": next_calculation_at,
        },
        "report": {"enabled": False, "reason": "REPORT_BACKEND_NOT_BOUND"},
        "manual_deviation": {
            "enabled": False,
            "reason": "MANUAL_REVIEW_BACKEND_NOT_BOUND",
        },
    }
    return {
        "status": status,
        "generated_at": advice.get("generated_at"),
        "valid_until": advice.get("valid_until"),
        "advice_sha256": advice.get("advice_sha256"),
        "source_snapshot_sha256": advice.get("source_snapshot_sha256"),
        "recommended_action": recommended["action"] if recommended else None,
        "recommended_alternative_id": recommended_id or None,
        "recommended_profit_p50_yuan": (
            recommended["profit_quantiles"]["p50"] if recommended else None
        ),
        "action_rows": rows,
        "accept_enabled": accept_enabled,
        "read_only": bool(follower),
        "assurance": dict(_ASSURANCE),
        "now": now.isoformat(),
        "metrics": {
            "recommended_action": recommended["action"] if recommended else None,
            "recommended_at": _iso(advice.get("generated_at")),
            "vehicle_type_ids": list(recommended["vehicle_type_ids"]) if recommended else [],
            "vehicle_count": len(recommended["vehicle_type_ids"]) if recommended else 0,
            "profit_p50_yuan": recommended_breakdown["contribution_profit_p50_yuan"],
            "incremental_profit_p50_yuan": recommended_breakdown[
                "incremental_profit_vs_now_p50_yuan"
            ],
            "sla_breach_probability": recommended["sla_breach_probability"]
            if recommended
            else None,
            "evidence_label": str(advice.get("evidence_label") or ""),
            "next_calculation_at": next_calculation_at,
        },
        "profit_breakdown": recommended_breakdown,
        "cargo_groups": recommended["cargo_groups"] if recommended else [],
        "defer_reasons": [
            {
                "alternative_id": row["alternative_id"],
                "wait_minutes": row["wait_minutes"],
                "reason_codes": row["defer_reasons"],
            }
            for row in rows
            if row["action_type"] == "WAIT"
        ],
        "commands": commands,
    }


def render_dispatch_advice_panel(
    coordinator: Any,
    *,
    actor: str,
    follower: bool,
) -> None:
    advice = coordinator.current_dispatch_advice()
    if advice is None:
        st.info("暂无滚动发运建议；发生到货或时钟事件后重新计算。")
        if (
            getattr(coordinator, "_rolling_dispatch_config", None)
            and coordinator._rolling_dispatch_config.enabled
        ):
            if st.button("计算当前滚动建议", key="rolling_dispatch_refresh_empty"):
                coordinator.refresh_dispatch_advice(
                    trigger_event_id=f"UI-REFRESH-{coordinator.scenario_version}",
                    trigger_event_type="HEARTBEAT",
                    trigger_sequence=coordinator.scenario_version + 1,
                    actor=actor,
                )
                st.rerun()
        return
    now = getattr(coordinator, "_last_event_at", None)
    if not isinstance(now, datetime):
        now = datetime.now(timezone.utc)
    view = build_dispatch_advice_view(advice.to_dict(), now=now, follower=follower)
    st.subheader("专线发运建议")
    st.caption(
        f"状态 {view['status']} · 建议 {view['recommended_action'] or '暂无'} · "
        f"证据 {view['advice_sha256']}"
    )
    st.warning("NO_GO_PRODUCTION_AUTOMATION · field_operator_signoff=NOT_RUN")
    metrics = view["metrics"]
    metric_columns = st.columns(5)
    metric_columns[0].metric("Recommended", metrics["recommended_action"] or "N/A")
    metric_columns[1].metric(
        "P50 profit",
        metrics["profit_p50_yuan"] if metrics["profit_p50_yuan"] is not None else "不可判定",
    )
    metric_columns[2].metric(
        "Incremental P50",
        metrics["incremental_profit_p50_yuan"]
        if metrics["incremental_profit_p50_yuan"] is not None
        else "不可判定",
    )
    metric_columns[3].metric(
        "SLA risk",
        metrics["sla_breach_probability"]
        if metrics["sla_breach_probability"] is not None
        else "不可判定",
    )
    metric_columns[4].metric("Next calculation", metrics["next_calculation_at"] or "不可判定")
    st.dataframe(
        [
            {
                "动作": row["action"],
                "可行性范围": row["feasibility_scope"],
                "验证层级": (
                    "理论容量/收益预选；未执行3D与完整规则后检"
                    if row["geometry_rule_validation"] == "NOT_RUN"
                    else "当前3D与规则已验证"
                    if row["geometry_rule_validation"] == "VERIFIED"
                    else "未知"
                ),
                "预测证据": (
                    "历史分位场景/未校准"
                    if row["forecast_scenario_semantics"] == "HISTORICAL_QUANTILES"
                    and row["forecast_calibration_status"] == "NOT_RUN"
                    else "不适用"
                ),
                "命令状态": (
                    "不可接受/不可导出：未执行3D与完整规则后检"
                    if row["commands"]["accept"]["reason"] == "WAIT_NOT_CURRENT_3D_RULE_VERIFIED"
                    else "按当前候选状态执行"
                ),
                "车型": ", ".join(row["vehicle_type_ids"]),
                "P10": row["profit_quantiles"]["p10"],
                "P50": row["profit_quantiles"]["p50"],
                "P90": row["profit_quantiles"]["p90"],
                "SLA风险": row["sla_breach_probability"],
                "原因": ", ".join(row["reason_codes"]),
            }
            for row in view["action_rows"]
        ],
        hide_index=True,
        width="stretch",
    )
    st.caption("Profit breakdown")
    st.dataframe(
        [
            {
                key: ("不可判定" if value is None else value)
                for key, value in view["profit_breakdown"].items()
            }
        ],
        hide_index=True,
        width="stretch",
    )
    if view["cargo_groups"]:
        st.caption("Cargo groups")
        st.dataframe(view["cargo_groups"], hide_index=True, width="stretch")
    if view["defer_reasons"]:
        st.caption("Deferred cargo reasons")
        st.dataframe(view["defer_reasons"], hide_index=True, width="stretch")
    recommended_id = view["recommended_alternative_id"]
    if recommended_id and st.button(
        "接受当前发运建议",
        key="rolling_dispatch_accept",
        disabled=not view["accept_enabled"],
        type="primary",
    ):
        result = coordinator.select_dispatch_action(
            advice_sha256=view["advice_sha256"],
            alternative_id=recommended_id,
            actor=actor,
            reason_code="OPERATOR_ACCEPTED_RECOMMENDATION",
            idempotency_key=f"ui-accept-{view['advice_sha256']}",
        )
        st.session_state["rolling_dispatch_action_result"] = result
        st.rerun()
    command_columns = st.columns(3)
    next_command = view["commands"]["next_calculation"]
    if command_columns[0].button(
        "Next calculation",
        key="rolling_dispatch_next_calculation",
        disabled=(
            not next_command["enabled"]
            or not callable(getattr(coordinator, "refresh_dispatch_advice", None))
        ),
    ):
        coordinator.refresh_dispatch_advice(
            trigger_event_id=f"UI-REFRESH-{coordinator.scenario_version}",
            trigger_event_type="HEARTBEAT",
            trigger_sequence=coordinator.scenario_version + 1,
            actor=actor,
        )
        st.rerun()
    command_columns[1].button(
        "Report",
        key="rolling_dispatch_report",
        disabled=not view["commands"]["report"]["enabled"],
        help=view["commands"]["report"]["reason"],
    )
    command_columns[2].button(
        "Manual deviation",
        key="rolling_dispatch_manual_deviation",
        disabled=not view["commands"]["manual_deviation"]["enabled"],
        help=view["commands"]["manual_deviation"]["reason"],
    )
    if view["read_only"]:
        st.info("当前窗口为 follower，只读展示，不允许推进业务动作。")
    elif view["status"] != "ADVICE_READY":
        if st.button("重新计算滚动建议", key="rolling_dispatch_refresh_stale"):
            coordinator.refresh_dispatch_advice(
                trigger_event_id=f"UI-REFRESH-{coordinator.scenario_version}",
                trigger_event_type="HEARTBEAT",
                trigger_sequence=coordinator.scenario_version + 1,
                actor=actor,
            )
            st.rerun()


__all__ = ["build_dispatch_advice_view", "render_dispatch_advice_panel"]
