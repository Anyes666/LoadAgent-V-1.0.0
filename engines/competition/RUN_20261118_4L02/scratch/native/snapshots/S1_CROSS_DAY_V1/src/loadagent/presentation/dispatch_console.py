"""动态配载台（产品首屏，阶段 B）。

以动态车货匹配引擎（src.loadagent.application.dispatch）替代原「今日订单与车辆配置」
的选车选货环节：订单动态入场、车辆按计划/手动到场、引擎实时决策；发运单以
「建议卡」呈现，操作员【确认装车】后进入确认集（阶段 C 接入 3D 配载管线）。

依赖边界：只 import 产品层（dispatch 引擎 / order_import / benefit 域），不依赖 experiments。
"""

from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

import streamlit as st

from src.loadagent.application.dispatch.contracts import load_lane_fixture
from src.loadagent.application.dispatch.interactive import InteractiveSession
from src.loadagent.application.dispatch.order_import import load_orders
from src.loadagent.application.dispatch.order_source import SimulatedOrderSource
from src.loadagent.application.operator_application import decision_fingerprint
from src.loadagent.application.simulation.coordinator import (
    SimulationCoordinator,
    validate_automatic_economic_override_rule_evidence,
)
from src.loadagent.application.simulation.decision_package_adapter import (
    decision_package_matches_task,
)
from src.loadagent.application.simulation.rolling_dispatch_runtime import (
    build_rolling_dispatch_runtime,
)
from src.loadagent.exports.delivery_exports import write_delivery_bundle
from src.loadagent.infrastructure.delivery_paths import resolve_delivery_output_root
from src.loadagent.presentation.loading_viewer_component import render_loading_viewer
from src.loadagent.presentation.dispatch_advice_panel import render_dispatch_advice_panel


def _runtime_coordinator_kwargs(dependencies) -> dict:
    return {
        "rolling_dispatch_config": dependencies.config,
        "rolling_dispatch_advisor": dependencies.advisor,
        "decision_snapshot_builder": dependencies.decision_snapshot_builder,
    }


_SESSION_KEY = "dc_session"
_COORDINATOR_KEY = "dc_simulation_coordinator"
_CONFIRMED_KEY = "dc_confirmed_ids"
_SKIPPED_KEY = "dc_skipped_ids"
_LANE_KEY = "dc_lane"
_TIME_FEEDBACK_KEY = "dc_time_feedback"
_TIME_BUDGET_KEY = "dc_3d_time_budget"
_UNLIMITED_CONFIRM_KEY = "dc_3d_unlimited_confirm"
_AUTO_PAUSE_KEY = "dc_auto_pause_reason"
_AUTO_WAIT_KEY = "dc_auto_wait_reason"
_AUTO_PROPOSAL_STATE_KEY = "dc_auto_proposal_state"
_AUTO_RETRY_MINUTES = 15
_WAREHOUSE_RUNNING_KEY = "dc_warehouse_running"
_WAREHOUSE_MODE_KEY = "dc_warehouse_mode"
_WAREHOUSE_ACTION_TOKEN_KEY = "dc_warehouse_action_token"
_WAREHOUSE_CLOCK_OWNER_KEY = "dc_warehouse_clock_owner"
_WAREHOUSE_CLOCK_STATUS_KEY = "dc_warehouse_clock_status"
_WAREHOUSE_PENDING_CANDIDATE_KEY = "dc_warehouse_pending_candidate_id"
_WAREHOUSE_CLOCK_LEASE_SECONDS = 3.0
_WAREHOUSE_CLOCK_LEASE_LOCK = threading.Lock()
_WAREHOUSE_CLOCK_LEASES: dict[str, tuple[str, float]] = {}
_AUTO_SIMULATION_ECONOMIC_OVERRIDE = "AUTO_SIMULATION_ECONOMIC_OVERRIDE"
_AUTOMATIC_ALLOWED_OPTIMIZATION_GATES = frozenset({"BLOCKED_DATA_ACCESS"})
_OPERATOR_CONFIRMABLE_STATUSES = {
    "SAFE_FOR_CONFIRMATION",
    "SAFE_FOR_OPERATOR_CONFIRMATION",
}
_ORDER_COLORS = (
    "#2f80ed",
    "#eb5757",
    "#27ae60",
    "#f2994a",
    "#9b51e0",
    "#00a6a6",
    "#e04f9f",
    "#7b8b00",
    "#8d6e63",
    "#4f6d7a",
    "#c44536",
    "#118ab2",
)

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
ORDER_TEMPLATE_CN = _PROJECT_ROOT / "data" / "templates" / "dynamic_order_template_cn.csv"
ORDER_TEMPLATE_ENTERPRISE18 = (
    _PROJECT_ROOT / "data" / "templates" / "dynamic_order_template_enterprise18.csv"
)


def _download_csv_bytes(path: Path) -> bytes:
    """Return an Excel-friendly UTF-8 CSV without duplicating an existing BOM."""
    content = path.read_bytes()
    return content if content.startswith(b"\xef\xbb\xbf") else b"\xef\xbb\xbf" + content


def _claim_warehouse_clock_lease(
    scenario_id: str,
    owner_token: str,
    *,
    now: float | None = None,
) -> bool:
    timestamp = time.monotonic() if now is None else float(now)
    with _WAREHOUSE_CLOCK_LEASE_LOCK:
        current = _WAREHOUSE_CLOCK_LEASES.get(str(scenario_id))
        if (
            current is not None
            and current[0] != str(owner_token)
            and timestamp - current[1] <= _WAREHOUSE_CLOCK_LEASE_SECONDS
        ):
            return False
        _WAREHOUSE_CLOCK_LEASES[str(scenario_id)] = (str(owner_token), timestamp)
        return True


def _release_warehouse_clock_lease(scenario_id: str, owner_token: str) -> None:
    with _WAREHOUSE_CLOCK_LEASE_LOCK:
        current = _WAREHOUSE_CLOCK_LEASES.get(str(scenario_id))
        if current is not None and current[0] == str(owner_token):
            _WAREHOUSE_CLOCK_LEASES.pop(str(scenario_id), None)


def _clear_warehouse_clock_leases() -> None:
    with _WAREHOUSE_CLOCK_LEASE_LOCK:
        _WAREHOUSE_CLOCK_LEASES.clear()


# 工作日常用车辆计划模板（时刻, 车型, 辆数）——阶段 E 数据文件化后从 data/reference 读取
WEEKDAY_SCHEDULE_TEMPLATE = (
    "8:00 17.5米 x1\n10:30 13.75米 x1\n14:00 9.6米 x1\n16:00 9.6米 x1\n20:30 6.8米 x1"
)


def parse_schedule_text(
    text: str, valid_type_ids: list[str]
) -> tuple[list[tuple[float, str, int]], list[str]]:
    """车辆计划文本 → [(时刻, 车型, 辆数)]。

    每行格式：`8:00 17.5米 x1` 或 `8 17.5米 1`（时刻支持 8 / 8:30 / 8.5）。
    返回 (条目, 错误列表)；错误行跳过并说明原因，不静默丢弃。
    """
    entries: list[tuple[float, str, int]] = []
    errors: list[str] = []
    for lineno, raw in enumerate(str(text or "").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.replace("×", "x").split()
        if len(parts) != 3:
            errors.append(f"第 {lineno} 行「{line}」格式应为：时刻 车型 x数量")
            continue
        t, tid, cnt = parts
        hour: float | None = None
        if ":" in t:
            h, m = t.split(":", 1)
            try:
                hour = int(h) + int(m) / 60.0
            except ValueError:
                hour = None
        else:
            try:
                hour = float(t)
            except ValueError:
                hour = None
        if hour is None or not (0 <= hour < 24):
            errors.append(f"第 {lineno} 行「{line}」时刻无法解析（支持 8 / 8:30 / 8.5）")
            continue
        if tid not in valid_type_ids:
            errors.append(f"第 {lineno} 行车型「{tid}」不在车型池 {valid_type_ids}")
            continue
        try:
            n = int(cnt.lstrip("xX").strip())
        except ValueError:
            errors.append(f"第 {lineno} 行「{line}」数量无法解析")
            continue
        if n < 1 or n > 20:
            errors.append(f"第 {lineno} 行数量 {n} 超出 1-20")
            continue
        entries.append((round(hour, 2), tid, n))
    return entries, errors


def build_vehicle_options(lane: dict) -> dict[str, str]:
    """车型标签 → 车型 id（标签含容积/载重/报价，便于操作员选择）。"""
    opts: dict[str, str] = {}
    for v in lane.get("vehicle_types", []):
        quote = (v.get("quote") or {}).get("avg")
        label = f"{v['vehicle_type_id']}｜{v['volume_m3']}m³ / {v['max_weight_kg'] / 1000:.0f}t" + (
            f"｜报价 {quote} 元" if quote else ""
        )
        opts[label] = v["vehicle_type_id"]
    return opts


def _exact_demo_orders(*, count: int, seed: int) -> list[dict]:
    requested = max(1, int(count))
    source = SimulatedOrderSource(
        seed=int(seed),
        days=1,
        orders_per_day=requested + 2,
    )
    orders = [dict(event.order) for event in source.events() if event.type == "arrival"]
    if len(orders) < requested:
        raise RuntimeError(
            f"demo_order_source_underflow:requested={requested}:generated={len(orders)}"
        )
    return orders[:requested]


def _render_order_details(session: InteractiveSession) -> None:
    """Show the current order pool as collapsible, per-order cargo details."""
    pending = list(session.pool.pending(session.day, session.hour))
    if not pending:
        return
    piece_count = sum(int(order.get("quantity") or 0) for order in pending)
    with st.expander(
        f"📦 查看逐单货物详情（{len(pending)} 单 / {piece_count} 件）",
        expanded=False,
    ):
        st.caption("以下内容来自当前待配货物池；每个订单可单独展开查看货物、尺寸、重量和时效属性。")
        fields = (
            ("order_id", "订单编号"),
            ("cargo_name", "货物名称"),
            ("quantity", "数量（件）"),
            ("destination", "目的地"),
            ("unit_length_m", "单件长度（米）"),
            ("unit_width_m", "单件宽度（米）"),
            ("unit_height_m", "单件高度（米）"),
            ("unit_volume_m3", "单件体积（立方米）"),
            ("unit_weight_kg", "单件重量（千克）"),
            ("package", "包装"),
            ("category", "货物类别"),
            ("shape", "外形"),
            ("urgent", "加急"),
            ("fresh", "生鲜"),
            ("fragile", "易碎"),
            ("arrival_day", "到达日"),
            ("arrival_hour", "到达时刻"),
            ("max_delay_days", "最大可延误天数"),
        )
        for index, order in enumerate(pending, 1):
            order_id = str(order.get("order_id") or f"订单 {index}")
            cargo_name = str(order.get("cargo_name") or "未提供名称")
            with st.expander(f"{order_id} · {cargo_name}", expanded=False):
                st.dataframe(
                    [{"字段": label, "值": str(order.get(key, ""))} for key, label in fields],
                    width="stretch",
                    hide_index=True,
                )


def _ensure_session(
    lane: dict,
    *,
    strategy: str,
    backhaul: bool,
    h_gate: float,
    trig: float,
    repository=None,
    expose_warehouse_route: bool = False,
    runtime_config=None,
    runtime_factory=build_rolling_dispatch_runtime,
    runtime_dependencies=None,
) -> InteractiveSession:
    dependencies = runtime_dependencies or runtime_factory(runtime_config)
    params = (strategy, bool(backhaul), float(h_gate), float(trig))
    coordinator = st.session_state.get(_COORDINATOR_KEY)
    if coordinator is None or st.session_state.get("dc_params") != params:
        coordinator = None
        scenario_id = str(st.query_params.get("warehouse_scenario") or "").strip()
        if repository is not None and scenario_id:
            try:
                restored = SimulationCoordinator.restore(
                    repository,
                    scenario_id,
                    **_runtime_coordinator_kwargs(dependencies),
                )
                restored_params = (
                    restored.session.engine.strategy,
                    bool(restored.session.engine.include_backhaul),
                    float(restored.session.engine.min_utilization_h),
                    float(restored.session.engine.dispatch_utilization),
                )
                if restored_params == params:
                    coordinator = restored
            except (KeyError, RuntimeError, ValueError):
                coordinator = None
        if coordinator is None:
            sess = InteractiveSession(
                lane,
                strategy=strategy,
                include_backhaul=backhaul,
                min_utilization_h=float(h_gate),
                dispatch_utilization=float(trig),
                deep_check="block_space",
                auto_commit=False,
            )
            scenario_id = f"WAREHOUSE-UI-{uuid4().hex.upper()}"
            coordinator = SimulationCoordinator(
                sess,
                repository=repository,
                scenario_id=scenario_id if repository is not None else None,
                **_runtime_coordinator_kwargs(dependencies),
            )
            if repository is not None and expose_warehouse_route:
                st.query_params["warehouse_scenario"] = scenario_id
        st.session_state[_COORDINATOR_KEY] = coordinator
        st.session_state[_SESSION_KEY] = coordinator.session
        st.session_state["dc_params"] = params
        st.session_state.setdefault(_CONFIRMED_KEY, [])
        st.session_state.setdefault(_SKIPPED_KEY, [])
        for key in (
            "dc_pending_day",
            "dc_pending_hour",
            "dc_day_input",
            "dc_hour_input",
            _TIME_FEEDBACK_KEY,
        ):
            st.session_state.pop(key, None)
    st.session_state[_SESSION_KEY] = coordinator.session
    return coordinator.session


def _apply_time_jump() -> None:
    coordinator = st.session_state.get(_COORDINATOR_KEY)
    if not isinstance(coordinator, SimulationCoordinator):
        return
    sess = coordinator.session
    result = coordinator.advance_clock(
        int(st.session_state.get("dc_day_input", sess.day)),
        float(st.session_state.get("dc_hour_input", sess.hour)),
        idempotency_key=f"clock-{uuid4().hex}",
        actor=str(st.session_state.get("phase4_operator_name") or "调度员"),
    )
    st.session_state[_TIME_FEEDBACK_KEY] = result
    st.session_state["dc_pending_day"] = sess.day
    st.session_state["dc_pending_hour"] = sess.hour
    st.session_state["dc_day_input"] = sess.day
    st.session_state["dc_hour_input"] = sess.hour


_MATCHING_STATUS_MESSAGES = {
    "no_pending_cargo": ("info", "当前没有待配货物。"),
    "no_available_vehicle": ("warning", "待配池已有货物，但当前没有可用车辆。"),
    "no_triggerable_candidate": ("info", "已有车辆可参与匹配，但当前候选未达到发车触发条件。"),
    "planning_utilization_below_gate": ("info", "已有容量候选，但预计利用率低于 B004 门槛。"),
    "actual_3d_utilization_below_gate": ("warning", "已有车辆候选，但实际3D利用率低于 B004 门槛。"),
    "non_positive_benefit": ("warning", "已有车辆候选，但当前预计收益不为正。"),
    "hard_safety_rule_failed": ("error", "已有车辆候选，但未通过安全硬规则。"),
    "manual_safety_review_required": ("warning", "已有车辆候选，但需要人工安全复核。"),
    "dispatch_window_closed": ("warning", "当前时刻不在司机和月台共同发车时间窗内。"),
    "dispatch_created": ("success", "匹配已生成发运建议。"),
}


def _render_matching_status(status: dict) -> None:
    level, message = _MATCHING_STATUS_MESSAGES.get(
        str(status.get("reason_code") or ""),
        ("warning", "匹配已执行，但当前没有可直接发车的候选。"),
    )
    detail = (
        f"待配 {int(status.get('pending_piece_count') or 0)} 件；"
        f"在场可用车辆 {int(status.get('available_vehicle_count') or 0)} 辆。"
    )
    getattr(st, level)(f"{message} {detail}")


_DISPATCH_STATUS_LABELS = {
    "COMPLETE_FEASIBLE": "3D 完整可行",
    "PARTIAL_FEASIBLE": "3D 部分可行",
    "NEEDS_REVIEW": "3D 需要复核",
    "CAPACITY_ONLY": "仅容量预筛",
}


def _confirm_card(d: dict) -> None:
    """单张发车建议卡：确认后由统一交接函数立即进入 3D。"""
    confirmed = set(st.session_state.get(_CONFIRMED_KEY) or [])
    skipped = set(st.session_state.get(_SKIPPED_KEY) or [])
    did = d["dispatch_id"]
    if did in confirmed:
        st.success(
            f"✅ {did} 已确认装车（待进入 3D 配载）｜{' + '.join(d['vehicle_ids'])}"
            f"｜{d['order_count']} 单 / {d['piece_count']} 件｜效益 {d['benefit']:,.0f} 元"
        )
        return
    if did in skipped:
        with st.expander(
            f"⏸ {did} 已暂缓｜{' + '.join(d['vehicle_ids'])}｜{d['order_count']} 单｜效益 {d['benefit']:,.0f} 元"
        ):
            if st.button("恢复待确认", key=f"dc_restore_{did}"):
                st.session_state[_SKIPPED_KEY] = [
                    x for x in st.session_state[_SKIPPED_KEY] if x != did
                ]
                st.rerun()
        return
    with st.container(border=True):
        # 第一行：基本信息
        vehicle_ids = list(d["vehicle_ids"])
        dispatch_time = "未记录"
        if d.get("day") is not None and d.get("dispatch_hour") is not None:
            total_minutes = round(float(d["dispatch_hour"]) * 60)
            dispatch_hour, dispatch_minute = divmod(total_minutes, 60)
            dispatch_time = f"D{int(d['day'])} {dispatch_hour:02d}:{dispatch_minute:02d}"
        c1, c2, c3 = st.columns(3)
        c1.metric("发车时间", dispatch_time)
        c2.metric("使用车辆", f"{len(vehicle_ids)} 辆")
        c3.metric("实装订单/件", f"{d['order_count']} / {d['piece_count']}")
        st.caption("车辆明细：" + " + ".join(vehicle_ids))
        c3, c4 = st.columns(2)
        c3.metric("容积利用率", f"{float(d['volume_utilization']) * 100:.0f}%")
        c4.metric("载重利用率", f"{float(d['weight_utilization']) * 100:.0f}%")

        # 第二行：效益详情
        e1, e2 = st.columns(2)
        e1.metric(
            "预计效益(元)",
            f"{d['benefit']:,.0f}",
            delta=f"+{d['benefit']:,.0f}",
            delta_color="normal",
        )
        e2.metric("运费收入(元)", f"{d['revenue']:,.0f}")
        e3, e4 = st.columns(2)
        e3.metric("车辆成本(元)", f"{d['cost']:,.0f}")
        e4.metric("回程收益(元)", f"{d['backhaul_revenue']:,.0f}")

        # 操作按钮
        status = str(d.get("status") or "CAPACITY_ONLY")
        status_label = _DISPATCH_STATUS_LABELS.get(status, status)
        st.caption(
            f"方案状态：{status_label}；实际装载 {d.get('piece_count', 0)} / "
            f"预选 {d.get('selected_piece_count', d.get('piece_count', 0))} 件；"
            f"未装 {d.get('unplaced_piece_count', 0)} 件。"
        )
        if status in {"NEEDS_REVIEW", "CAPACITY_ONLY"}:
            st.warning("当前结果不能直接视为完整安全方案，需进入 3D/人工复核。")
        planning_volume = float(
            d.get("planning_volume_utilization", d.get("volume_utilization", 0.0))
        )
        planning_weight = float(
            d.get("planning_weight_utilization", d.get("weight_utilization", 0.0))
        )
        st.caption(
            f"预筛利用率（仅触发依据）：体积 {planning_volume * 100:.1f}% / "
            f"载重 {planning_weight * 100:.1f}%；上方利用率为实际提交件数。"
        )
        b1, b2, _ = st.columns([1, 1, 2])
        unlimited_ok = bool(st.session_state.get(_UNLIMITED_CONFIRM_KEY, True))
        if b1.button(
            "确认装车",
            key=f"dc_confirm_{did}",
            type="primary",
            disabled=not unlimited_ok,
            help="不限时模式需先完成统一区域的二次确认" if not unlimited_ok else None,
        ):
            st.session_state[_CONFIRMED_KEY].append(did)
            st.session_state["dc_immediate_dispatch_id"] = did
            st.rerun()
        if b2.button("暂缓", key=f"dc_skip_{did}"):
            st.session_state[_SKIPPED_KEY].append(did)
            st.rerun()


def _execute_candidate(
    coordinator: SimulationCoordinator,
    proposal,
    candidate,
    *,
    actor: str,
    automatic: bool,
) -> dict:
    prefix = "auto" if automatic else "operator"
    committed = coordinator.commit_loading(
        proposal_set_id=proposal.proposal_set_id,
        candidate_id=candidate.candidate_id,
        candidate_sha256=candidate.candidate_sha256,
        expected_scenario_version=coordinator.scenario_version,
        idempotency_key=f"{prefix}-commit-{candidate.candidate_sha256}",
        actor=actor,
    )
    if committed.get("status") != "RESERVED":
        return committed
    task_id = committed["task_id"]
    coordinator.start_loading(
        task_id,
        idempotency_key=f"{prefix}-start-{candidate.candidate_sha256}",
        actor=actor,
    )
    loaded = coordinator.load_next(
        task_id,
        count=len(candidate.placements),
        idempotency_key=f"{prefix}-load-{candidate.candidate_sha256}",
        actor=actor,
    )
    if automatic:
        coordinator.seal_after_review(
            task_id,
            review={
                "approved": True,
                "note": "自动仿真：完整安全候选通过确定性门禁",
                "mode": "AUTOMATIC_SIMULATION",
            },
            idempotency_key=f"auto-seal-{candidate.candidate_sha256}",
            actor="simulation-policy",
        )
        return coordinator.approve_dispatch(
            task_id,
            approval={
                "approved": True,
                "note": "仅模拟发车，无外部写回",
                "mode": "AUTOMATIC_SIMULATION",
            },
            execution_scope="SIMULATION",
            idempotency_key=f"auto-dispatch-{candidate.candidate_sha256}",
            actor="simulation-policy",
        )
    return loaded


def _execute_automatic_proposal(
    coordinator: SimulationCoordinator,
    proposal,
) -> dict | None:
    safe = next(
        (
            candidate
            for candidate in proposal.candidates
            if candidate.status == "SAFE_FOR_CONFIRMATION"
        ),
        None,
    )
    if safe is None:
        statuses = sorted({candidate.status for candidate in proposal.candidates})
        reason = ",".join(statuses) if statuses else "NO_SAFE_CANDIDATE"
        st.session_state[_AUTO_PAUSE_KEY] = reason
        return None
    try:
        result = _execute_candidate(
            coordinator,
            proposal,
            safe,
            actor="simulation-policy",
            automatic=True,
        )
    except Exception as exc:  # noqa: BLE001
        st.session_state[_AUTO_PAUSE_KEY] = f"{type(exc).__name__}:{exc}"
        st.error(f"自动仿真已暂停：{type(exc).__name__}: {exc}")
        return None
    st.session_state.pop(_AUTO_PAUSE_KEY, None)
    return result


def _render_candidate_panel(
    coordinator: SimulationCoordinator,
    *,
    actor: str,
    automatic: bool,
) -> None:
    proposal = coordinator.latest_proposal()
    if proposal is None:
        st.info("订单和车辆到场后，点击“刷新安全候选”。候选生成不会锁车或消耗货物。")
        return
    if not proposal.candidates:
        st.warning("当前没有满足触发条件的候选；系统未锁车、未锁货。")
        return
    for index, candidate in enumerate(proposal.candidates, 1):
        with st.container(border=True):
            st.markdown(
                f"**候选 {index}** · {' + '.join(candidate.vehicle_type_ids)} · "
                f"{candidate.loaded_piece_count}/{candidate.selected_piece_count} 件"
            )
            c1, c2, c3 = st.columns(3)
            c1.metric("体积利用率", f"{candidate.volume_utilization * 100:.1f}%")
            c2.metric("载重利用率", f"{candidate.weight_utilization * 100:.1f}%")
            c3.metric("状态", candidate.status)
            if candidate.status not in _OPERATOR_CONFIRMABLE_STATUSES:
                st.warning("该候选尚未形成完整安全装载事实，不能确认装车。")
                continue
            if candidate.status == "SAFE_FOR_OPERATOR_CONFIRMATION":
                st.warning(
                    "该单车子方案已通过 B004 与硬安全后检，"
                    "但低于普通单车自动触发门槛，只允许操作员人工确认。"
                )
            if automatic:
                st.info("自动仿真模式会沿用确认、装载、复核、封车和模拟发车事件链。")
                continue
            acknowledged = st.checkbox(
                "我已核对车辆、货物、3D完整性和规则结果",
                key=f"dc_candidate_ack_{candidate.candidate_id}",
            )
            if st.button(
                "最终确认并开始模拟装车",
                key=f"dc_candidate_commit_{candidate.candidate_id}",
                type="primary",
                disabled=not acknowledged or not actor.strip(),
            ):
                try:
                    result = _execute_candidate(
                        coordinator,
                        proposal,
                        candidate,
                        actor=actor,
                        automatic=False,
                    )
                    st.session_state["dc_last_command_result"] = result
                    if result.get("status") in {"RESERVED", "PARTIALLY_LOCKED"}:
                        st.session_state.pop(_WAREHOUSE_PENDING_CANDIDATE_KEY, None)
                    st.rerun(scope="app")
                except Exception as exc:  # noqa: BLE001
                    st.error(f"确认失败：{type(exc).__name__}: {exc}")


@st.dialog("装车候选确认", width="large")
def _render_warehouse_candidate_dialog(
    coordinator: SimulationCoordinator,
) -> None:
    st.caption("候选由后端确定性规则和 3D 后检生成；人工确认只启动仿真装车，不代表真实车辆放行。")
    _render_candidate_panel(
        coordinator,
        actor=str(st.session_state.get("phase4_operator_name") or "调度员"),
        automatic=False,
    )


def _simulation_visualization_model(
    task: dict,
    lane: dict,
    orders: dict[str, dict] | None = None,
) -> dict:
    """Project persisted loading facts into the existing viewer contract."""
    candidate = task["candidate"]
    placements = [
        *(candidate.get("placements") or []),
        *(task.get("manual_placements") or []),
    ]
    order_ids = sorted(
        {
            *(str(value) for value in candidate.get("order_ids") or []),
            *(str(value) for value in (orders or {}).keys()),
        },
        key=len,
        reverse=True,
    )
    loaded_ids = {str(value) for value in task.get("loaded_cargo_ids") or []}
    vehicle_ids = sorted(str(value) for value in (task.get("load_states") or {}))
    instance_ids = [str(value) for value in candidate.get("vehicle_instance_ids") or []]
    type_ids = [str(value) for value in candidate.get("vehicle_type_ids") or []]
    if len(instance_ids) != len(type_ids) or len(set(instance_ids)) != len(instance_ids):
        raise ValueError("simulation_vehicle_identity_invalid")
    type_by_instance = dict(zip(instance_ids, type_ids))
    vehicle_types = {
        str(row.get("vehicle_type_id")): row for row in lane.get("vehicle_types") or []
    }
    vehicles = []
    for vehicle_id in vehicle_ids:
        vehicle_type_id = type_by_instance.get(vehicle_id)
        if vehicle_type_id is None:
            raise ValueError(f"simulation_vehicle_type_not_found:{vehicle_id}")
        vehicle_type = vehicle_types.get(vehicle_type_id)
        if vehicle_type is None:
            raise ValueError(f"simulation_vehicle_dimensions_not_found:{vehicle_type_id}")
        boxes = []
        for row in placements:
            cargo_id = str(row.get("cargo_id") or "")
            if str(row.get("vehicle_id") or "") != vehicle_id or cargo_id not in loaded_ids:
                continue
            placement = row.get("placement") or {}
            if placement.get("resolution") != "EXACT":
                continue
            order_id = next(
                (
                    value
                    for value in order_ids
                    if cargo_id == value or cargo_id.startswith(f"{value}-")
                ),
                "",
            )
            order = (orders or {}).get(order_id) or {}
            waybill_no = str(order.get("waybill_no") or "").strip()
            label_source = waybill_no or order_id
            piece_suffix = cargo_id.rsplit("-", 1)[-1]
            waybill_label = (
                f"{label_source[-4:]}-{piece_suffix}"
                if label_source and piece_suffix.isdigit()
                else label_source[-4:]
            )
            boxes.append(
                {
                    "vehicle_id": vehicle_id,
                    "cargo_id": cargo_id,
                    "order_id": order_id,
                    "waybill_no": waybill_no,
                    "waybill_label": waybill_label,
                    "cargo_name": cargo_id,
                    "category": "",
                    "weight_kg": None,
                    "unload_seq": None,
                    "load_seq": int(row.get("load_seq") or len(boxes) + 1),
                    "orientation": placement.get("orientation", 0),
                    "x": float(placement["x_cm"]),
                    "y": float(placement["y_cm"]),
                    "z": float(placement["z_cm"]),
                    "dim_x": float(row["dim_x_cm"]),
                    "dim_y": float(row["dim_y_cm"]),
                    "dim_z": float(row["dim_z_cm"]),
                    "risk_codes": [],
                }
            )
        vehicles.append(
            {
                "vehicle_id": vehicle_id,
                "vehicle_type": vehicle_type.get("vehicle_type") or vehicle_type_id,
                "inner_length_cm": float(vehicle_type["inner_length_cm"]),
                "inner_width_cm": float(vehicle_type["inner_width_cm"]),
                "inner_height_cm": float(vehicle_type["inner_height_cm"]),
                "max_weight_kg": float(vehicle_type["max_weight_kg"]),
                "boxes": boxes,
            }
        )
    if not vehicles:
        raise ValueError("simulation_visualization_has_no_vehicles")
    return {
        "valid": True,
        "trace_id": str(task["task_id"]),
        "drawn_count": sum(len(vehicle["boxes"]) for vehicle in vehicles),
        "unplaced_cargo_ids": sorted(
            str(row.get("cargo_id") or "")
            for row in placements
            if str(row.get("cargo_id") or "") not in loaded_ids
        ),
        "vehicles": vehicles,
    }


def _warehouse_overview_visualization_model(
    coordinator: SimulationCoordinator,
    lane: dict,
) -> dict:
    """Project only registered vehicles and exact loaded cargo into the warehouse stage."""
    vehicle_types = {
        str(row.get("vehicle_type_id")): row for row in lane.get("vehicle_types") or []
    }
    vehicles_by_id: dict[str, dict] = {}
    unplaced_ids: set[str] = set()
    fact_package = coordinator.fact_package()
    tasks = (fact_package.get("simulation") or {}).get("tasks") or []
    for task in tasks:
        task_model = _simulation_visualization_model(
            task,
            lane,
            coordinator.session.pool.orders,
        )
        unplaced_ids.update(str(value) for value in task_model["unplaced_cargo_ids"])
        for vehicle in task_model["vehicles"]:
            if str(task.get("status") or "") == "SIMULATED_DISPATCH":
                vehicle["scene_role"] = "departed_vehicle"
                vehicle["vehicle_status"] = "已模拟发车"
            vehicles_by_id[str(vehicle["vehicle_id"])] = vehicle

    availability = coordinator.session.snapshot().get("vehicles") or {}
    for type_id, count in sorted(availability.items()):
        vehicle_type = vehicle_types.get(str(type_id))
        if vehicle_type is None:
            continue
        for index in range(1, int(count or 0) + 1):
            vehicle_id = f"{type_id}-待命-{index}"
            vehicles_by_id.setdefault(
                vehicle_id,
                {
                    "vehicle_id": vehicle_id,
                    "vehicle_type": f"{type_id}（在场待命）",
                    "scene_role": "vehicle",
                    "inner_length_cm": float(vehicle_type["inner_length_cm"]),
                    "inner_width_cm": float(vehicle_type["inner_width_cm"]),
                    "inner_height_cm": float(vehicle_type["inner_height_cm"]),
                    "max_weight_kg": float(vehicle_type["max_weight_kg"]),
                    "boxes": [],
                    "vehicle_status": "在场待命",
                },
            )

    if not vehicles_by_id:
        reference = next(
            (
                row
                for row in lane.get("vehicle_types") or []
                if str(row.get("vehicle_type_id") or "").startswith("9.6")
            ),
            (lane.get("vehicle_types") or [])[0],
        )
        vehicles_by_id["EMPTY-BAY"] = {
            "vehicle_id": "EMPTY-BAY",
            "vehicle_type": "月台空闲（无业务车辆）",
            "scene_role": "empty_bay",
            "inner_length_cm": float(reference["inner_length_cm"]),
            "inner_width_cm": float(reference["inner_width_cm"]),
            "inner_height_cm": float(reference["inner_height_cm"]),
            "max_weight_kg": None,
            "boxes": [],
        }

    vehicles = list(vehicles_by_id.values())
    return {
        "valid": True,
        "trace_id": coordinator.scenario_id or "WAREHOUSE-SESSION",
        "fact_package_sha256": fact_package["fact_package_sha256"],
        "drawn_count": sum(len(vehicle["boxes"]) for vehicle in vehicles),
        "unplaced_cargo_ids": sorted(unplaced_ids),
        "vehicles": vehicles,
    }


def _warehouse_dashboard_data(
    coordinator: SimulationCoordinator,
) -> dict:
    fact_package = coordinator.fact_package()
    session_snapshot = fact_package["session"]
    simulation_snapshot = fact_package["simulation"]
    tasks = simulation_snapshot.get("tasks") or []
    color_map = st.session_state.setdefault("dc_warehouse_order_colors", {})
    used_colors = {str(value) for value in color_map.values()}
    orders = []
    current_time = (
        int(coordinator.session.day),
        float(coordinator.session.hour),
    )
    for order in sorted(
        session_snapshot.get("orders") or [],
        key=lambda row: str(row.get("order_id") or ""),
    ):
        order_id = str(order.get("order_id") or "")
        if not order_id:
            continue
        if (
            int(order.get("arrival_day") or 1),
            float(order.get("arrival_hour") or 0.0),
        ) > current_time:
            continue
        if order_id not in color_map:
            color_map[order_id] = next(
                (color for color in _ORDER_COLORS if color not in used_colors),
                _ORDER_COLORS[len(color_map) % len(_ORDER_COLORS)],
            )
            used_colors.add(color_map[order_id])
        related_tasks = [
            task
            for task in tasks
            if order_id in (task.get("candidate") or {}).get("order_ids", [])
            or any(
                str(row.get("cargo_id") or "").startswith(f"{order_id}-")
                for row in task.get("manual_placements") or []
            )
        ]
        status = "待配"
        if any(task.get("status") == "SIMULATED_DISPATCH" for task in related_tasks):
            status = "已模拟发车"
        elif related_tasks:
            status = str(related_tasks[-1].get("status") or "装载中")
        quantity = int(order.get("quantity") or 0)
        orders.append(
            {
                "order_id": order_id,
                "waybill_no": str(order.get("waybill_no") or ""),
                "destination": str(order.get("destination") or ""),
                "quantity": quantity,
                "pending_quantity": 0 if status == "已模拟发车" else quantity,
                "status": status,
                "priority": (
                    "加急"
                    if order.get("urgent") or order.get("fresh") or order.get("must_ship_same_day")
                    else "普通"
                ),
                "color": color_map[order_id],
                "unit_length_m": float(order.get("unit_length_m") or 1.0),
                "unit_width_m": float(order.get("unit_width_m") or 1.0),
                "unit_height_m": float(order.get("unit_height_m") or 1.0),
                "shape": str(order.get("shape") or "长方体"),
            }
        )
    latest_proposal = coordinator.latest_proposal()
    candidate_risks = sum(
        1
        for candidate in (latest_proposal.candidates if latest_proposal else [])
        if candidate.status != "SAFE_FOR_CONFIRMATION"
    )
    incomplete_geometry = sum(
        1
        for task in tasks
        for row in (task.get("candidate") or {}).get("placements", [])
        if (row.get("placement") or {}).get("resolution") != "EXACT"
    )
    running = bool(st.session_state.get(_WAREHOUSE_RUNNING_KEY, False))
    automatic = st.session_state.get(_WAREHOUSE_MODE_KEY) == "AUTOMATIC_SIMULATION"
    pause_reason = str(st.session_state.get(_AUTO_PAUSE_KEY) or "")
    wait_reason = str(st.session_state.get(_AUTO_WAIT_KEY) or "")
    clock_status = str(st.session_state.get(_WAREHOUSE_CLOCK_STATUS_KEY) or "")
    best_candidate = max(
        (latest_proposal.candidates if latest_proposal else ()),
        key=lambda candidate: max(
            float(candidate.volume_utilization),
            float(candidate.weight_utilization),
        ),
        default=None,
    )
    candidate_detail = ""
    if best_candidate is not None:
        candidate_detail = (
            f"；当前最佳实际体积利用率 "
            f"{best_candidate.volume_utilization * 100:.1f}%，"
            f"B004 门槛 {coordinator.session.engine.min_utilization_h * 100:.0f}%"
        )
    reason_text = {
        "WAITING_FOR_CARGO": "等待已到达货物",
        "WAITING_FOR_VEHICLE": "等待可用车辆",
        "WAITING_NO_CANDIDATE": "等待新的可行候选",
        "MANUAL_REVIEW_REQUIRED": "候选需要人工复核，自动模式不会绕过安全门禁",
        "OPERATOR_CONFIRMATION_REQUIRED": "已生成通过 B004 的安全单车子方案，等待操作员确认装车",
        "OPERATOR_DISPATCH_REQUIRED": "车辆已封车，等待工作人员同意模拟发车",
        "HARD_RULE_REJECTED": "候选全部触发硬规则拒绝",
    }
    if clock_status == "FOLLOWER":
        status_text = "只读跟随：另一窗口正在推进该场景，本窗口不写入业务时钟"
    elif running and wait_reason:
        status_text = f"仿真运行中：{reason_text.get(wait_reason, wait_reason)}{candidate_detail}"
    elif running:
        status_text = "仿真运行中：真实 1 秒 = 业务 1 分钟；外部写回为 0"
    elif pause_reason:
        status_text = f"仿真已暂停：{reason_text.get(pause_reason, pause_reason)}"
    else:
        status_text = "仿真已暂停；3D 只投影后端坐标和事件事实"
    timeline = []
    for index, event in enumerate(session_snapshot.get("decision_log") or []):
        try:
            event_day = int(event.get("day") or coordinator.session.day)
            event_hour = float(event.get("hour") or 0.0)
        except (TypeError, ValueError):
            continue
        timeline.append(
            {
                "index": index,
                "day": event_day,
                "minute_of_day": int(round(event_hour * 60)),
                "event": str(event.get("event") or ""),
                "note": str(event.get("note") or event.get("reason_code") or ""),
            }
        )
    if not timeline:
        timeline.append(
            {
                "index": 0,
                "day": int(coordinator.session.day),
                "minute_of_day": int(round(float(coordinator.session.hour) * 60)),
                "event": "clock",
                "note": "当前场景起点",
            }
        )
    elif len(timeline) == 1:
        first = timeline[0]
        timeline.insert(
            0,
            {
                "index": -1,
                "day": int(first["day"]),
                "minute_of_day": max(0, int(first["minute_of_day"]) - 1),
                "event": "scenario_start",
                "note": "场景起点（只读）",
            },
        )
    return {
        "enabled": True,
        "fact_package_sha256": fact_package["fact_package_sha256"],
        "clock": {
            "day": int(coordinator.session.day),
            "minute_of_day": int(round(float(coordinator.session.hour) * 60)),
            "running": running,
            "role": clock_status or "UNCLAIMED",
        },
        "mode": "AUTOMATIC_SIMULATION" if automatic else "HUMAN_ASSISTED",
        "routes": [
            {
                "route_id": "LY-BJ",
                "name": "北京专线",
                "destinations": ["北京"],
                "status": "ACTIVE",
            },
            {
                "route_id": "RESERVED-SH",
                "name": "上海专线",
                "destinations": ["上海"],
                "status": "RESERVED",
            },
            {
                "route_id": "RESERVED-HN",
                "name": "河南专线",
                "destinations": ["河南"],
                "status": "RESERVED",
            },
        ],
        "orders": orders,
        "risk_count": candidate_risks + incomplete_geometry,
        "task_count": len(tasks),
        "simulated_dispatch_count": sum(
            1 for task in tasks if task.get("status") == "SIMULATED_DISPATCH"
        ),
        "timeline": timeline[-240:],
        "status_text": status_text,
    }


def _pause_automatic_runtime(reason: str) -> dict[str, str]:
    st.session_state[_AUTO_PAUSE_KEY] = reason
    st.session_state.pop(_AUTO_WAIT_KEY, None)
    st.session_state[_WAREHOUSE_RUNNING_KEY] = False
    return {"status": "AUTO_PAUSED", "reason": reason}


def _automatic_economic_override_block_reason(
    coordinator: SimulationCoordinator,
    candidate,
) -> str | None:
    try:
        validate_automatic_economic_override_rule_evidence(candidate)
    except ValueError:
        return "AUTOMATIC_SAFETY_EVIDENCE_BLOCKED"

    facts = coordinator.fact_package()
    if facts.get("execution_scope") != "SIMULATION":
        return "AUTOMATIC_SCOPE_BLOCKED"
    writeback_count = facts.get("external_writeback_count")
    if type(writeback_count) is not int or writeback_count != 0:
        return "AUTOMATIC_WRITEBACK_BLOCKED"
    state = coordinator.export_state()
    optimization_gate = (state.get("rolling_dispatch_config") or {}).get("optimization_gate")
    if optimization_gate not in _AUTOMATIC_ALLOWED_OPTIMIZATION_GATES:
        return "AUTOMATIC_OPTIMIZATION_GATE_BLOCKED"
    return None


def _advance_automatic_runtime(
    coordinator: SimulationCoordinator,
) -> dict | None:
    tasks = coordinator.snapshot().get("tasks") or []
    active = next(
        (task for task in reversed(tasks) if task.get("status") != "SIMULATED_DISPATCH"),
        None,
    )
    if active is not None:
        st.session_state.pop(_AUTO_WAIT_KEY, None)
        st.session_state.pop(_AUTO_PAUSE_KEY, None)
        task_id = str(active["task_id"])
        status = str(active.get("status") or "")
        if status == "RESERVED":
            return coordinator.start_loading(
                task_id,
                idempotency_key=f"runtime-start-{task_id}",
                actor="simulation-policy",
            )
        if status in {"LOADING", "PARTIALLY_LOCKED"}:
            candidate = active.get("candidate") or {}
            placements = candidate.get("placements") or []
            loaded = active.get("loaded_cargo_ids") or []
            if len(loaded) < len(placements):
                return coordinator.load_next(
                    task_id,
                    count=1,
                    idempotency_key=f"runtime-load-{task_id}-{len(loaded) + 1}",
                    actor="simulation-policy",
                )
            return coordinator.seal_after_review(
                task_id,
                review={
                    "approved": True,
                    "note": "自动仿真：完整安全候选已逐件装载并通过确定性复核门禁",
                    "mode": "AUTOMATIC_SIMULATION",
                },
                idempotency_key=f"runtime-seal-{task_id}",
                actor="simulation-policy",
            )
        if status == "SEALED":
            return coordinator.approve_dispatch(
                task_id,
                approval={
                    "approved": True,
                    "note": "仅模拟发车，无外部写回",
                    "mode": "AUTOMATIC_SIMULATION",
                },
                execution_scope="SIMULATION",
                idempotency_key=f"runtime-dispatch-{task_id}",
                actor="simulation-policy",
            )
        return None

    session_snapshot = coordinator.session.snapshot()
    if int(session_snapshot["pool"]["pending_pieces"]) <= 0:
        st.session_state[_AUTO_WAIT_KEY] = "WAITING_FOR_CARGO"
        st.session_state.pop(_AUTO_PAUSE_KEY, None)
        return {"status": "AUTO_WAITING", "reason": "WAITING_FOR_CARGO"}
    if sum(session_snapshot.get("vehicles", {}).values()) <= 0:
        st.session_state[_AUTO_WAIT_KEY] = "WAITING_FOR_VEHICLE"
        st.session_state.pop(_AUTO_PAUSE_KEY, None)
        return {"status": "AUTO_WAITING", "reason": "WAITING_FOR_VEHICLE"}
    current_time = (
        int(getattr(coordinator.session, "day", 1)),
        float(getattr(coordinator.session, "hour", 0.0)),
    )
    arrived_orders = tuple(
        sorted(
            (
                str(order.get("order_id") or ""),
                int(order.get("quantity") or 0),
                int(order.get("partial_dispatched_pieces") or 0),
                order.get("dispatched_day"),
            )
            for order in (session_snapshot.get("orders") or [])
            if (
                int(order.get("arrival_day") or 1),
                float(order.get("arrival_hour") or 0.0),
            )
            <= current_time
        )
    )
    decision_signature = (
        arrived_orders,
        tuple(
            sorted(
                (str(vehicle_type), int(count))
                for vehicle_type, count in (session_snapshot.get("vehicles") or {}).items()
            )
        ),
        int(session_snapshot["pool"]["pending_pieces"]),
    )
    current_minute = (current_time[0] - 1) * 1440 + int(round(current_time[1] * 60))
    previous_proposal = st.session_state.get(_AUTO_PROPOSAL_STATE_KEY) or {}
    previous_wait_reason = str(st.session_state.get(_AUTO_WAIT_KEY) or "")
    if (
        previous_wait_reason
        and previous_proposal.get("signature") == decision_signature
        and current_minute - int(previous_proposal.get("minute", -_AUTO_RETRY_MINUTES))
        < _AUTO_RETRY_MINUTES
    ):
        return {"status": "AUTO_WAITING", "reason": previous_wait_reason}
    proposal = coordinator.propose_decisions(
        actor="simulation-policy",
        persist=False,
    )
    st.session_state[_AUTO_PROPOSAL_STATE_KEY] = {
        "signature": decision_signature,
        "minute": current_minute,
    }
    safe = next(
        (
            candidate
            for candidate in proposal.candidates
            if candidate.status == "SAFE_FOR_CONFIRMATION"
        ),
        None,
    )
    automatic_policy_event = None
    if safe is None:
        economic_override = next(
            (
                candidate
                for candidate in proposal.candidates
                if candidate.status == "SAFE_FOR_OPERATOR_CONFIRMATION"
                and candidate.gate_reason == "non_positive_benefit"
            ),
            None,
        )
        if economic_override is not None:
            blocked = _automatic_economic_override_block_reason(
                coordinator,
                economic_override,
            )
            if blocked is not None:
                return _pause_automatic_runtime(blocked)
            safe = economic_override
            automatic_policy_event = _AUTO_SIMULATION_ECONOMIC_OVERRIDE

    if safe is None:
        statuses = {str(candidate.status) for candidate in proposal.candidates}
        if statuses and statuses <= {"REJECTED_HARD_RULE"}:
            return _pause_automatic_runtime("HARD_RULE_REJECTED")
        if "MANUAL_LOAD_REVIEW" in statuses:
            return _pause_automatic_runtime("MANUAL_REVIEW_REQUIRED")
        operator_candidate = next(
            (
                candidate
                for candidate in proposal.candidates
                if candidate.status == "SAFE_FOR_OPERATOR_CONFIRMATION"
            ),
            None,
        )
        if operator_candidate is not None:
            st.session_state[_WAREHOUSE_PENDING_CANDIDATE_KEY] = operator_candidate.candidate_id
            return _pause_automatic_runtime("OPERATOR_CONFIRMATION_REQUIRED")
        reason = "WAITING_NO_CANDIDATE"
        st.session_state[_AUTO_WAIT_KEY] = reason
        st.session_state.pop(_AUTO_PAUSE_KEY, None)
        return {"status": "AUTO_WAITING", "reason": reason}
    st.session_state.pop(_AUTO_PAUSE_KEY, None)
    st.session_state.pop(_AUTO_WAIT_KEY, None)
    commit_kwargs = {
        "proposal_set_id": proposal.proposal_set_id,
        "candidate_id": safe.candidate_id,
        "candidate_sha256": safe.candidate_sha256,
        "expected_scenario_version": coordinator.scenario_version,
        "idempotency_key": f"runtime-commit-{safe.candidate_sha256}",
        "actor": (
            f"simulation-policy:{automatic_policy_event}"
            if automatic_policy_event is not None
            else "simulation-policy"
        ),
    }
    if automatic_policy_event is not None:
        commit_kwargs["audit_context"] = {
            "automatic_policy_event": automatic_policy_event,
            "economic_basis": "NON_ENTERPRISE_FIXTURE",
            "optimization_gate": "BLOCKED_DATA_ACCESS",
            "profit_optimization_claimed": False,
            "field_operator_signoff": "NOT_RUN",
        }
    committed = coordinator.commit_loading(**commit_kwargs)
    if automatic_policy_event is None:
        return committed
    return {
        **committed,
        "automatic_policy_event": automatic_policy_event,
        "candidate_id": safe.candidate_id,
        "gate_reason": safe.gate_reason,
        "economic_basis": "NON_ENTERPRISE_FIXTURE",
        "optimization_gate": "BLOCKED_DATA_ACCESS",
        "profit_optimization_claimed": False,
        "field_operator_signoff": "NOT_RUN",
    }


def _advance_human_assisted_runtime(
    coordinator: SimulationCoordinator,
) -> dict | None:
    tasks = coordinator.snapshot().get("tasks") or []
    active = next(
        (task for task in reversed(tasks) if task.get("status") != "SIMULATED_DISPATCH"),
        None,
    )
    if active is not None:
        task_id = str(active.get("task_id") or "")
        status = str(active.get("status") or "")
        candidate = active.get("candidate") or {}
        placements = candidate.get("placements") or []
        loaded = active.get("loaded_cargo_ids") or []
        if status == "RESERVED":
            # The operator already approved this reservation; execute loading.
            st.session_state.pop(_AUTO_WAIT_KEY, None)
            return coordinator.start_loading(
                task_id,
                idempotency_key=f"human-runtime-start-{task_id}",
                actor="simulation-policy",
            )
        if status in {"LOADING", "PARTIALLY_LOCKED"}:
            if len(loaded) < len(placements):
                st.session_state.pop(_AUTO_WAIT_KEY, None)
                return coordinator.load_next(
                    task_id,
                    count=1,
                    idempotency_key=f"human-runtime-load-{task_id}-{len(loaded) + 1}",
                    actor="simulation-policy",
                )
            st.session_state[_AUTO_WAIT_KEY] = "MANUAL_REVIEW_REQUIRED"
            return {"status": "OPERATOR_REVIEW_REQUIRED", "task_id": task_id}
        if status == "SEALED":
            st.session_state[_AUTO_WAIT_KEY] = "OPERATOR_DISPATCH_REQUIRED"
            return {"status": "OPERATOR_DISPATCH_REQUIRED", "task_id": task_id}
        return None
    session_snapshot = coordinator.session.snapshot()
    if int(session_snapshot["pool"]["pending_pieces"]) <= 0:
        st.session_state[_AUTO_WAIT_KEY] = "WAITING_FOR_CARGO"
        return {"status": "AUTO_WAITING", "reason": "WAITING_FOR_CARGO"}
    if sum(session_snapshot.get("vehicles", {}).values()) <= 0:
        st.session_state[_AUTO_WAIT_KEY] = "WAITING_FOR_VEHICLE"
        return {"status": "AUTO_WAITING", "reason": "WAITING_FOR_VEHICLE"}

    current_time = (
        int(getattr(coordinator.session, "day", 1)),
        float(getattr(coordinator.session, "hour", 0.0)),
    )
    arrived_orders = tuple(
        sorted(
            (
                str(order.get("order_id") or ""),
                int(order.get("quantity") or 0),
                int(order.get("partial_dispatched_pieces") or 0),
                order.get("dispatched_day"),
            )
            for order in (session_snapshot.get("orders") or [])
            if (
                int(order.get("arrival_day") or 1),
                float(order.get("arrival_hour") or 0.0),
            )
            <= current_time
        )
    )
    decision_signature = (
        arrived_orders,
        tuple(
            sorted(
                (str(vehicle_type), int(count))
                for vehicle_type, count in (session_snapshot.get("vehicles") or {}).items()
            )
        ),
        int(session_snapshot["pool"]["pending_pieces"]),
    )
    current_minute = (current_time[0] - 1) * 1440 + int(round(current_time[1] * 60))
    previous_proposal = st.session_state.get(_AUTO_PROPOSAL_STATE_KEY) or {}
    pending_candidate_id = str(st.session_state.get(_WAREHOUSE_PENDING_CANDIDATE_KEY) or "")
    if pending_candidate_id and previous_proposal.get("signature") == decision_signature:
        return {
            "status": "OPERATOR_CONFIRMATION_REQUIRED",
            "candidate_id": pending_candidate_id,
        }
    previous_wait_reason = str(st.session_state.get(_AUTO_WAIT_KEY) or "")
    if (
        previous_wait_reason
        and previous_proposal.get("signature") == decision_signature
        and current_minute - int(previous_proposal.get("minute", -_AUTO_RETRY_MINUTES))
        < _AUTO_RETRY_MINUTES
    ):
        return {"status": "AUTO_WAITING", "reason": previous_wait_reason}

    proposal = coordinator.propose_decisions(
        actor="simulation-policy",
        persist=False,
    )
    st.session_state[_AUTO_PROPOSAL_STATE_KEY] = {
        "signature": decision_signature,
        "minute": current_minute,
    }
    candidate = next(
        (item for item in proposal.candidates if item.status in _OPERATOR_CONFIRMABLE_STATUSES),
        None,
    )
    if candidate is None:
        st.session_state[_AUTO_WAIT_KEY] = "MANUAL_REVIEW_REQUIRED"
        return {"status": "AUTO_WAITING", "reason": "MANUAL_REVIEW_REQUIRED"}
    st.session_state[_WAREHOUSE_PENDING_CANDIDATE_KEY] = candidate.candidate_id
    st.session_state[_AUTO_WAIT_KEY] = "OPERATOR_CONFIRMATION_REQUIRED"
    return {
        "status": "OPERATOR_CONFIRMATION_REQUIRED",
        "candidate_id": candidate.candidate_id,
    }


@st.fragment(run_every=1.0)
def _warehouse_runtime_fragment(
    coordinator: SimulationCoordinator,
    *,
    runtime_config=None,
    runtime_factory=build_rolling_dispatch_runtime,
) -> None:
    owner_token = str(st.session_state.setdefault(_WAREHOUSE_CLOCK_OWNER_KEY, uuid4().hex))
    scenario_id = str(coordinator.scenario_id or f"memory-{id(coordinator)}")
    if not st.session_state.get(_WAREHOUSE_RUNNING_KEY, False):
        _release_warehouse_clock_lease(scenario_id, owner_token)
        return
    previous_clock_status = str(st.session_state.get(_WAREHOUSE_CLOCK_STATUS_KEY) or "")
    if not _claim_warehouse_clock_lease(scenario_id, owner_token):
        st.session_state[_WAREHOUSE_CLOCK_STATUS_KEY] = "FOLLOWER"
        if coordinator.repository is not None and coordinator.scenario_id:
            dependencies = runtime_factory(runtime_config)
            try:
                restored = SimulationCoordinator.restore(
                    coordinator.repository,
                    coordinator.scenario_id,
                    **_runtime_coordinator_kwargs(dependencies),
                )
            except (KeyError, RuntimeError, ValueError):
                restored = None
            if restored is not None and restored.storage_revision > coordinator.storage_revision:
                st.session_state[_COORDINATOR_KEY] = restored
                st.session_state[_SESSION_KEY] = restored.session
                st.rerun(scope="app")
                return
        if previous_clock_status != "FOLLOWER":
            st.rerun(scope="app")
        return
    st.session_state[_WAREHOUSE_CLOCK_STATUS_KEY] = "OWNER"
    clock_role_changed = previous_clock_status != "OWNER"
    current_total_minutes = int(round(float(coordinator.session.hour) * 60))
    target_total_minutes = current_total_minutes + 1
    target_day = int(coordinator.session.day)
    target_hour = target_total_minutes / 60.0
    try:
        coordinator.advance_clock(
            target_day,
            target_hour,
            idempotency_key=f"runtime-clock-D{target_day}-M{target_total_minutes}",
            actor="simulation-clock",
            persist=target_total_minutes % 60 == 0,
        )
    except RuntimeError as exc:
        if str(exc) != "simulation_storage_version_conflict":
            raise
        _release_warehouse_clock_lease(scenario_id, owner_token)
        st.session_state[_WAREHOUSE_CLOCK_STATUS_KEY] = "FOLLOWER"
        dependencies = runtime_factory(runtime_config)
        restored = SimulationCoordinator.restore(
            coordinator.repository,
            coordinator.scenario_id,
            **_runtime_coordinator_kwargs(dependencies),
        )
        st.session_state[_COORDINATOR_KEY] = restored
        st.session_state[_SESSION_KEY] = restored.session
        st.session_state[_AUTO_WAIT_KEY] = "ANOTHER_WINDOW_RUNNING"
        st.rerun(scope="app")
        return
    changed = None
    previous_wait_reason = str(st.session_state.get(_AUTO_WAIT_KEY) or "")
    try:
        if st.session_state.get(_WAREHOUSE_MODE_KEY) == "AUTOMATIC_SIMULATION":
            changed = _advance_automatic_runtime(coordinator)
        else:
            changed = _advance_human_assisted_runtime(coordinator)
    except Exception as exc:  # noqa: BLE001
        reason = f"RUNTIME_ERROR:{type(exc).__name__}:{exc}"
        st.session_state[_AUTO_PAUSE_KEY] = reason
        st.session_state.pop(_AUTO_WAIT_KEY, None)
        st.session_state[_WAREHOUSE_RUNNING_KEY] = False
        st.error(f"仿真已暂停：{reason}")
        changed = {"status": "AUTO_PAUSED", "reason": reason}
    wait_reason_changed = str(st.session_state.get(_AUTO_WAIT_KEY) or "") != previous_wait_reason
    if _runtime_requires_app_rerun(
        clock_role_changed=clock_role_changed,
        changed=changed,
        wait_reason_changed=wait_reason_changed,
    ):
        st.rerun(scope="app")


_RUNTIME_STABLE_WAIT_STATUSES = frozenset(
    {
        "AUTO_WAITING",
        "OPERATOR_CONFIRMATION_REQUIRED",
        "OPERATOR_REVIEW_REQUIRED",
        "OPERATOR_DISPATCH_REQUIRED",
    }
)


def _runtime_requires_app_rerun(
    *,
    clock_role_changed: bool,
    changed: dict | None,
    wait_reason_changed: bool,
) -> bool:
    """Only rerun the full app for state transitions, not a stable wait tick."""
    if clock_role_changed:
        return True
    if changed is None:
        return False
    return (
        str(changed.get("status") or "") not in _RUNTIME_STABLE_WAIT_STATUSES or wait_reason_changed
    )


def _render_warehouse_stage(
    coordinator: SimulationCoordinator,
    lane: dict,
    *,
    runtime_config=None,
    runtime_factory=build_rolling_dispatch_runtime,
) -> None:
    st.markdown(
        """
        <style>
        [data-testid="stHeader"], [data-testid="stToolbar"],
        [data-testid="stDecoration"], [data-testid="stStatusWidget"] { display: none !important; }
        [data-testid="stMain"] { height: 100vh; overflow: hidden; }
        [data-testid="stMainBlockContainer"] {
          width: 100%; max-width: none; height: 100vh; padding: 0 !important;
        }
        [data-testid="stAppViewContainer"] { background: #eef1f3; }
        </style>
        """,
        unsafe_allow_html=True,
    )
    render_dispatch_advice_panel(
        coordinator,
        actor="simulation-operator",
        follower=st.session_state.get(_WAREHOUSE_CLOCK_STATUS_KEY) == "FOLLOWER",
    )
    visualization = _warehouse_overview_visualization_model(coordinator, lane)
    initial_vehicle_id = next(
        (
            str(vehicle["vehicle_id"])
            for vehicle in visualization["vehicles"]
            if vehicle.get("scene_role") not in {"empty_bay", "departed_vehicle"}
        ),
        next(
            (
                str(vehicle["vehicle_id"])
                for vehicle in visualization["vehicles"]
                if vehicle.get("scene_role") != "empty_bay"
            ),
            str(visualization["vehicles"][0]["vehicle_id"]),
        ),
    )
    viewer_result = render_loading_viewer(
        visualization,
        initial_vehicle_id,
        key="dc_warehouse_overview",
        include_all_vehicles=True,
        dashboard=_warehouse_dashboard_data(coordinator),
        on_vehicle_selected_change=lambda: None,
        on_report_requested_change=lambda: None,
        on_action_requested_change=lambda: None,
    )
    action_request = getattr(viewer_result, "action_requested", None)
    if isinstance(action_request, dict):
        action = str(action_request.get("action") or "")
        token = str(action_request.get("token") or "")
        if token and token != st.session_state.get(_WAREHOUSE_ACTION_TOKEN_KEY):
            st.session_state[_WAREHOUSE_ACTION_TOKEN_KEY] = token
            actor = "simulation-operator"
            if action == "back_to_console":
                st.query_params.pop("warehouse_scenario", None)
            elif action == "toggle_running":
                st.session_state[_WAREHOUSE_RUNNING_KEY] = not bool(
                    st.session_state.get(_WAREHOUSE_RUNNING_KEY, False)
                )
                if st.session_state[_WAREHOUSE_RUNNING_KEY]:
                    st.session_state.pop(_AUTO_PAUSE_KEY, None)
                else:
                    _release_warehouse_clock_lease(
                        str(coordinator.scenario_id or f"memory-{id(coordinator)}"),
                        str(st.session_state.get(_WAREHOUSE_CLOCK_OWNER_KEY) or ""),
                    )
            elif action == "toggle_mode":
                st.session_state[_WAREHOUSE_MODE_KEY] = (
                    "HUMAN_ASSISTED"
                    if st.session_state.get(_WAREHOUSE_MODE_KEY) == "AUTOMATIC_SIMULATION"
                    else "AUTOMATIC_SIMULATION"
                )
            elif action == "demo_orders":
                demo = _exact_demo_orders(
                    count=8,
                    seed=20260822 + len(coordinator.session.pool.orders),
                )
                coordinator.register_order_batch(
                    demo,
                    idempotency_key=f"dashboard-demo-{token}",
                    actor=actor,
                )
            elif action == "add_vehicle":
                vehicle_type_id = next(
                    (
                        str(row["vehicle_type_id"])
                        for row in lane.get("vehicle_types") or []
                        if str(row.get("vehicle_type_id") or "").startswith("9.6")
                    ),
                    str((lane.get("vehicle_types") or [])[0]["vehicle_type_id"]),
                )
                coordinator.register_vehicles(
                    vehicle_type_id,
                    1,
                    idempotency_key=f"dashboard-vehicle-{token}",
                    actor=actor,
                )
            elif action == "propose":
                proposal = coordinator.propose_decisions(actor=actor)
                if st.session_state.get(_WAREHOUSE_MODE_KEY) != "AUTOMATIC_SIMULATION":
                    candidate = next(
                        (
                            item
                            for item in proposal.candidates
                            if item.status in _OPERATOR_CONFIRMABLE_STATUSES
                        ),
                        None,
                    )
                    if candidate is not None:
                        st.session_state[_WAREHOUSE_PENDING_CANDIDATE_KEY] = candidate.candidate_id
            st.rerun()

    selected_order_id = str(getattr(viewer_result, "order_selected", "") or "")
    selected_vehicle_id = str(getattr(viewer_result, "vehicle_selected", "") or "")
    report_vehicle_id = str(getattr(viewer_result, "report_requested", "") or "")
    if selected_order_id or selected_vehicle_id or report_vehicle_id:
        _render_warehouse_detail_dialog(
            coordinator,
            lane,
            order_id=selected_order_id or None,
            vehicle_id=selected_vehicle_id or report_vehicle_id or None,
        )
    elif st.session_state.get(_WAREHOUSE_PENDING_CANDIDATE_KEY):
        _render_warehouse_candidate_dialog(coordinator)
    _warehouse_runtime_fragment(
        coordinator,
        runtime_config=runtime_config,
        runtime_factory=runtime_factory,
    )


@st.dialog("订单与车辆装载详情", width="large")
def _render_warehouse_detail_dialog(
    coordinator: SimulationCoordinator,
    lane: dict,
    *,
    order_id: str | None = None,
    vehicle_id: str | None = None,
) -> None:
    session_snapshot = coordinator.session.snapshot()
    tasks = coordinator.snapshot().get("tasks") or []
    selected_order = next(
        (
            row
            for row in session_snapshot.get("orders") or []
            if str(row.get("order_id") or "") == str(order_id or "")
        ),
        None,
    )
    related_tasks = [
        task
        for task in tasks
        if (not order_id or str(order_id) in (task.get("candidate") or {}).get("order_ids", []))
        and (not vehicle_id or str(vehicle_id) in (task.get("load_states") or {}))
    ]
    task = related_tasks[-1] if related_tasks else None
    if selected_order is not None:
        st.markdown(f"### 订单 {order_id}")
        columns = st.columns(4)
        columns[0].metric("目的地", str(selected_order.get("destination") or "未提供"))
        columns[1].metric("件数", int(selected_order.get("quantity") or 0))
        columns[2].metric("到达日", f"D{int(selected_order.get('arrival_day') or 1)}")
        columns[3].metric("到达时刻", f"{float(selected_order.get('arrival_hour') or 0):05.2f}")

    if task is None:
        if vehicle_id:
            try:
                overview = _warehouse_overview_visualization_model(coordinator, lane)
                render_loading_viewer(
                    overview,
                    str(vehicle_id),
                    key=f"dashboard_empty_vehicle_viewer_{vehicle_id}",
                    include_all_vehicles=False,
                )
                st.info(
                    "当前车辆尚未绑定装车任务；上方视图显示该车辆当前真实状态。请先在候选确认中锁定装车方案。"
                )
            except (KeyError, TypeError, ValueError) as exc:
                st.error(f"车辆详情事实投影不可用：{type(exc).__name__}: {exc}")
        proposal = coordinator.latest_proposal()
        safe = next(
            (
                candidate
                for candidate in (proposal.candidates if proposal else [])
                if candidate.status == "SAFE_FOR_CONFIRMATION"
                and (not order_id or str(order_id) in candidate.order_ids)
            ),
            None,
        )
        if safe is None:
            st.warning("当前订单尚未形成可确认的安全候选；请等待车辆到场后点击左侧“匹配”。")
        else:
            st.success(
                f"安全候选 {safe.candidate_id}｜{safe.loaded_piece_count} 件｜"
                f"体积利用率 {safe.volume_utilization * 100:.1f}%"
            )
            acknowledged = st.checkbox(
                "我已核对车辆、货物、精确坐标和规则状态",
                key=f"dashboard_candidate_ack_{safe.candidate_id}",
            )
            if st.button(
                "确认并生成逐件装车指导",
                type="primary",
                disabled=not acknowledged,
                key=f"dashboard_commit_{safe.candidate_id}",
            ):
                result = coordinator.commit_loading(
                    proposal_set_id=proposal.proposal_set_id,
                    candidate_id=safe.candidate_id,
                    candidate_sha256=safe.candidate_sha256,
                    expected_scenario_version=coordinator.scenario_version,
                    idempotency_key=f"dashboard-commit-{safe.candidate_sha256}",
                    actor="simulation-operator",
                )
                if result.get("status") == "RESERVED":
                    coordinator.start_loading(
                        result["task_id"],
                        idempotency_key=f"dashboard-start-{result['task_id']}",
                        actor="simulation-operator",
                    )
                st.rerun()
        return

    candidate = task.get("candidate") or {}
    vehicle_ids = sorted(str(value) for value in (task.get("load_states") or {}))
    selected_vehicle_id = (
        str(vehicle_id)
        if vehicle_id and str(vehicle_id) in vehicle_ids
        else (vehicle_ids[0] if vehicle_ids else "")
    )
    # Keep the operational gate above the large 3D viewport so it is reachable
    # without scrolling through the scene. The detailed tabs below retain the
    # same facts and loading-step replay context.
    status = str(task.get("status") or "UNKNOWN")
    loaded_count = len(task.get("loaded_cargo_ids") or [])
    placement_count = len(candidate.get("placements") or [])
    st.markdown("#### 当前车辆操作")
    st.caption(f"任务状态：{status}；已装 {loaded_count}/{placement_count} 件")
    if status in {"LOADING", "PARTIALLY_LOCKED"} and loaded_count < placement_count:
        if st.button(
            "记录下一件装车",
            type="primary",
            key=f"dashboard_header_load_{task['task_id']}_{loaded_count}",
        ):
            coordinator.load_next(
                task["task_id"],
                count=1,
                idempotency_key=f"dashboard-header-load-{task['task_id']}-{loaded_count + 1}",
                actor="simulation-operator",
            )
            st.rerun()
    elif status == "PARTIALLY_LOCKED" and loaded_count == placement_count and placement_count > 0:
        header_review = st.checkbox(
            "人工复核通过，允许封车",
            key=f"dashboard_header_review_{task['task_id']}",
        )
        if st.button(
            "复核并封车",
            disabled=not header_review,
            key=f"dashboard_header_seal_{task['task_id']}",
        ):
            coordinator.seal_after_review(
                task["task_id"],
                review={"approved": True, "note": "仓库驾驶舱人工复核"},
                idempotency_key=f"dashboard-header-seal-{task['task_id']}",
                actor="simulation-operator",
            )
            st.rerun()
    elif status == "SEALED":
        header_dispatch = st.checkbox(
            "工作人员批准模拟发车",
            key=f"dashboard_header_dispatch_ack_{task['task_id']}",
        )
        if st.button(
            "批准模拟发车",
            type="primary",
            disabled=not header_dispatch,
            key=f"dashboard_header_dispatch_{task['task_id']}",
        ):
            coordinator.approve_dispatch(
                task["task_id"],
                approval={"approved": True, "note": "仓库驾驶舱工作人员批准"},
                execution_scope="SIMULATION",
                idempotency_key=f"dashboard-header-dispatch-{task['task_id']}",
                actor="simulation-operator",
            )
            st.rerun()
    elif status == "SIMULATED_DISPATCH":
        st.success("车辆已模拟发车，已移出当前作业位；待命车辆可在主场景接替")
    if selected_vehicle_id:
        try:
            visualization = _simulation_visualization_model(
                task,
                lane,
                coordinator.session.pool.orders,
            )
            render_loading_viewer(
                visualization,
                selected_vehicle_id,
                key=f"dashboard_detail_viewer_{task['task_id']}_{selected_vehicle_id}",
                include_all_vehicles=True,
            )
        except (KeyError, TypeError, ValueError) as exc:
            st.error(f"3D 事实投影不可用：{type(exc).__name__}: {exc}")

    cargo_rows = [
        {
            "货物": row.get("cargo_id"),
            "车辆": row.get("vehicle_id"),
            "装载序号": row.get("load_seq"),
            "坐标状态": (row.get("placement") or {}).get("resolution"),
            "当前状态": (
                "已装并锁定"
                if row.get("cargo_id") in (task.get("loaded_cargo_ids") or [])
                else "待装"
            ),
        }
        for row in candidate.get("placements") or []
        if (not order_id or str(row.get("cargo_id") or "").startswith(f"{order_id}-"))
        and (not selected_vehicle_id or str(row.get("vehicle_id") or "") == selected_vehicle_id)
    ]
    cargo_tab, risk_tab, report_tab = st.tabs(["货物清单", "风险与审批", "四份报告"])
    status = str(task.get("status") or "UNKNOWN")
    loaded_count = len(task.get("loaded_cargo_ids") or [])
    placement_count = len(candidate.get("placements") or [])
    st.markdown("#### 当前车辆操作")
    st.caption(
        f"任务状态：{status}；已装 {loaded_count}/{placement_count} 件。"
        "装车回溯只在下方 3D 视图中使用，不会修改后端状态。"
    )
    if status in {"LOADING", "PARTIALLY_LOCKED"} and loaded_count < placement_count:
        if st.button(
            "记录下一件装车",
            type="primary",
            key=f"dashboard_action_load_{task['task_id']}_{loaded_count}",
        ):
            coordinator.load_next(
                task["task_id"],
                count=1,
                idempotency_key=f"dashboard-action-load-{task['task_id']}-{loaded_count + 1}",
                actor="simulation-operator",
            )
            st.rerun()
    elif status == "PARTIALLY_LOCKED" and loaded_count == placement_count and placement_count > 0:
        approved = st.checkbox(
            "人工复核通过，允许封车",
            key=f"dashboard_action_review_{task['task_id']}",
        )
        if st.button(
            "复核并封车",
            disabled=not approved,
            key=f"dashboard_action_seal_{task['task_id']}",
        ):
            coordinator.seal_after_review(
                task["task_id"],
                review={"approved": True, "note": "仓库驾驶舱人工复核"},
                idempotency_key=f"dashboard-action-seal-{task['task_id']}",
                actor="simulation-operator",
            )
            st.rerun()
    elif status == "SEALED":
        dispatch_approved = st.checkbox(
            "工作人员批准模拟发车",
            key=f"dashboard_action_dispatch_ack_{task['task_id']}",
        )
        if st.button(
            "批准模拟发车",
            type="primary",
            disabled=not dispatch_approved,
            key=f"dashboard_action_dispatch_{task['task_id']}",
        ):
            coordinator.approve_dispatch(
                task["task_id"],
                approval={"approved": True, "note": "仓库驾驶舱工作人员批准"},
                execution_scope="SIMULATION",
                idempotency_key=f"dashboard-action-dispatch-{task['task_id']}",
                actor="simulation-operator",
            )
            st.rerun()
    elif status == "SIMULATED_DISPATCH":
        st.success("车辆已模拟发车，车辆移出场景；待命车辆可在主场景接替。")
    else:
        st.info("等待后端装车任务进入可操作状态。")
    with cargo_tab:
        st.dataframe(cargo_rows, width="stretch", hide_index=True, height=260)
        status = str(task.get("status") or "")
        loaded_count = len(task.get("loaded_cargo_ids") or [])
        placement_count = len(candidate.get("placements") or [])
        if status in {"LOADING", "PARTIALLY_LOCKED"} and loaded_count < placement_count:
            if st.button(
                "记录下一件已装",
                type="primary",
                key=f"dashboard_load_next_{task['task_id']}_{loaded_count}",
            ):
                coordinator.load_next(
                    task["task_id"],
                    count=1,
                    idempotency_key=f"dashboard-load-{task['task_id']}-{loaded_count + 1}",
                    actor="simulation-operator",
                )
                st.rerun()
    with risk_tab:
        non_exact = [
            str(row.get("cargo_id") or "")
            for row in candidate.get("placements") or []
            if (row.get("placement") or {}).get("resolution") != "EXACT"
        ]
        st.metric("任务状态", str(task.get("status") or "UNKNOWN"))
        if non_exact:
            st.error(f"{len(non_exact)} 件货物缺少精确坐标，不能作为自动装载依据。")
        elif str(candidate.get("status") or "") == "SAFE_FOR_CONFIRMATION":
            st.success("候选状态为 SAFE_FOR_CONFIRMATION；仍需人工复核后才能封车。")
        else:
            st.warning(f"候选状态：{candidate.get('status') or 'UNKNOWN'}")
        loaded_count = len(task.get("loaded_cargo_ids") or [])
        placement_count = len(candidate.get("placements") or [])
        if (
            str(task.get("status") or "") == "PARTIALLY_LOCKED"
            and loaded_count == placement_count
            and placement_count > 0
        ):
            approved = st.checkbox(
                "人工复核通过，允许封车",
                key=f"dashboard_review_ack_{task['task_id']}",
            )
            if st.button(
                "复核并封车",
                disabled=not approved,
                key=f"dashboard_seal_{task['task_id']}",
            ):
                coordinator.seal_after_review(
                    task["task_id"],
                    review={"approved": True, "note": "仓库驾驶舱人工复核"},
                    idempotency_key=f"dashboard-seal-{task['task_id']}",
                    actor="simulation-operator",
                )
                st.rerun()
        if str(task.get("status") or "") == "SEALED":
            dispatch_approved = st.checkbox(
                "工作人员批准模拟发车",
                key=f"dashboard_dispatch_ack_{task['task_id']}",
            )
            if st.button(
                "批准模拟发车",
                disabled=not dispatch_approved,
                key=f"dashboard_dispatch_{task['task_id']}",
            ):
                coordinator.approve_dispatch(
                    task["task_id"],
                    approval={"approved": True, "note": "仓库驾驶舱人工批准"},
                    execution_scope="SIMULATION",
                    idempotency_key=f"dashboard-dispatch-{task['task_id']}",
                    actor="simulation-operator",
                )
                st.rerun()
    with report_tab:
        _render_warehouse_report_tab(task)


def _warehouse_report_eligibility(
    task: dict,
    *,
    clock_status: str,
) -> dict[str, object]:
    if str(clock_status).upper() == "FOLLOWER":
        return {"enabled": False, "reason": "FOLLOWER_READ_ONLY"}
    status = str(task.get("status") or "").upper()
    if "WAIT" in status:
        return {"enabled": False, "reason": "WAIT_HAS_NO_LOADING_REPORT"}
    if "STALE" in status:
        return {"enabled": False, "reason": "STALE_TASK"}
    package = task.get("decision_package")
    if task.get("decision_package_status") != "BOUND" or not isinstance(package, dict):
        return {"enabled": False, "reason": "DECISION_PACKAGE_NOT_BOUND"}
    if not decision_package_matches_task(task, package):
        return {"enabled": False, "reason": "DECISION_PACKAGE_STALE"}
    return {"enabled": True, "reason": "AVAILABLE"}


def _warehouse_report_identity(task: dict, package: dict) -> dict[str, object]:
    candidate = task.get("candidate") or {}
    candidate_status = (
        candidate.get("status")
        if isinstance(candidate, dict)
        else getattr(candidate, "status", "UNKNOWN")
    )
    return {
        "task_id": str(task.get("task_id") or ""),
        "version_no": 1,
        "trace_id": str(package.get("trace_id") or ""),
        "decision_fingerprint": decision_fingerprint(package),
        "result_sha256": str(task.get("decision_package_sha256") or ""),
        "safety_status": str(candidate_status or "UNKNOWN"),
        "review_eligible": True,
        "planning_gate_passed": True,
        "field_release_status": "AWAITING_FIELD_EVIDENCE",
        "release_allowed": False,
    }


def _render_warehouse_report_tab(task: dict) -> dict[str, object]:
    st.markdown("装车指导 PDF · 风险提示 PDF · 交互式 3D HTML · 逐件装车明细 XLSX")
    st.warning(
        "NO_GO_PRODUCTION_AUTOMATION：报告仅用于仿真影子复核，"
        "field_operator_signoff=NOT_RUN，不能作为生产自动发车依据。"
    )
    eligibility = _warehouse_report_eligibility(
        task,
        clock_status=str(st.session_state.get(_WAREHOUSE_CLOCK_STATUS_KEY) or ""),
    )
    if not eligibility["enabled"]:
        reason = str(eligibility["reason"])
        message = {
            "FOLLOWER_READ_ONLY": "当前窗口为只读 follower，不能生成新的交付目录。",
            "WAIT_HAS_NO_LOADING_REPORT": "WAIT 决策没有装车坐标，不能生成装车报告。",
            "STALE_TASK": "当前任务已过期，不能导出旧坐标报告。",
            "DECISION_PACKAGE_NOT_BOUND": (
                "当前任务未绑定完整 Decision Package；仅有动画或坐标快照时禁止导出。"
            ),
            "DECISION_PACKAGE_STALE": (
                "Decision Package 与当前任务指纹不一致，请重新生成安全候选。"
            ),
        }.get(reason, f"报告不可用：{reason}")
        st.warning(message)
    clicked = st.button(
        "生成并导出四份报告",
        type="primary",
        disabled=not bool(eligibility["enabled"]),
        key=f"dashboard_reports_{task.get('task_id')}",
    )
    result_key = f"dc_warehouse_report_result_{task.get('task_id')}"
    if not clicked:
        if not eligibility["enabled"]:
            return {"status": "blocked", "reason": eligibility["reason"]}
        previous = st.session_state.get(result_key)
        result = previous if isinstance(previous, dict) else {"status": "ready"}
    else:
        package = task["decision_package"]
        result = write_delivery_bundle(
            package,
            resolve_delivery_output_root(None, project_root=_PROJECT_ROOT),
            f"Warehouse_{task['task_id']}",
            None,
            report_identity=_warehouse_report_identity(task, package),
        )
        st.session_state[result_key] = result

    if result.get("status") != "ok":
        if result.get("status") == "ready":
            return result
        st.error(
            f"四份报告导出失败：{result.get('reason') or result.get('error_code') or 'unknown'}"
        )
        return result

    download_specs = (
        ("loading_guide_pdf", "下载装车指导 PDF", "application/pdf", b"%PDF-"),
        ("risk_pdf", "下载风险提示 PDF", "application/pdf", b"%PDF-"),
        ("visualization_html", "下载交互式 3D HTML", "text/html", b"<!doctype html"),
        (
            "loading_detail_xlsx",
            "下载逐件装车明细 XLSX",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            b"PK\x03\x04",
        ),
    )
    files = result.get("files")
    if not isinstance(files, dict) or set(files) != {name for name, *_ in download_specs}:
        st.error("四份报告导出结果不完整，下载已阻断。")
        return result
    downloads = []
    for name, label, mime, magic in download_specs:
        path = Path(str(files[name]))
        if not path.is_file():
            st.error(f"报告文件不存在，下载已阻断：{path.name}")
            return result
        data = path.read_bytes()
        if not data.startswith(magic):
            st.error(f"报告文件格式校验失败，下载已阻断：{path.name}")
            return result
        downloads.append((name, label, mime, path.name, data))

    st.success(f"四份报告已原子导出到：{result.get('public_dir')}")
    for name, label, mime, file_name, data in downloads:
        st.download_button(
            label,
            data=data,
            file_name=file_name,
            mime=mime,
            key=f"dashboard_download_{name}_{task.get('task_id')}",
            on_click="ignore",
            use_container_width=True,
        )
    return result


def _render_vehicle_workbench(
    coordinator: SimulationCoordinator,
    lane: dict,
    *,
    actor: str,
) -> None:
    tasks = coordinator.snapshot()["tasks"]
    if not tasks:
        return
    st.subheader("单车装载工作台")
    task_by_id = {task["task_id"]: task for task in tasks}
    selected_task_id = st.selectbox(
        "装载任务",
        list(task_by_id),
        key="dc_selected_task_id",
    )
    task = task_by_id[selected_task_id]
    candidate = task["candidate"]
    vehicle_ids = sorted(task["load_states"])
    selected_vehicle_id = str(st.session_state.get("dc_selected_vehicle_id") or vehicle_ids[0])
    if selected_vehicle_id not in vehicle_ids:
        selected_vehicle_id = vehicle_ids[0]
        st.session_state["dc_selected_vehicle_id"] = selected_vehicle_id
    try:
        visualization = _simulation_visualization_model(
            task,
            lane,
            coordinator.session.pool.orders,
        )
        viewer_result = render_loading_viewer(
            visualization,
            selected_vehicle_id,
            key=f"dc_warehouse_viewer_{selected_task_id}",
            include_all_vehicles=True,
        )
    except (KeyError, TypeError, ValueError) as exc:
        st.error(f"3D事实投影不可用：{exc}")
    selected_vehicle = st.selectbox(
        "车辆",
        vehicle_ids,
        key="dc_selected_vehicle_id",
    )
    placements = [
        row for row in candidate["placements"] if str(row.get("vehicle_id")) == selected_vehicle
    ]
    load_state = task["load_states"][selected_vehicle]
    utilization = float(candidate.get("volume_utilization") or 0.0)
    if utilization >= coordinator.review_volume_ratio:
        st.warning(
            f"可复核：体积利用率 {utilization * 100:.1f}% 已达到 "
            f"{coordinator.review_volume_ratio * 100:.0f}% 检查点；这不代表已允许发车。"
        )
    overview, cargo, sequence, rules, review, dispatch = st.tabs(
        ["概览", "货物", "装载顺序", "规则", "人工操作", "发车状态"]
    )
    with overview:
        c1, c2, c3 = st.columns(3)
        c1.metric("任务状态", task["status"])
        c2.metric("已锁货物", len(load_state.get("cargo") or []))
        c3.metric("体积利用率", f"{utilization * 100:.1f}%")
    with cargo:
        st.dataframe(
            [
                {
                    "货物": row.get("cargo_id"),
                    "车辆": row.get("vehicle_id"),
                    "装载序号": row.get("load_seq"),
                    "位置精度": (row.get("placement") or {}).get("resolution"),
                }
                for row in placements
            ],
            width="stretch",
            hide_index=True,
        )
    with sequence:
        st.dataframe(
            sorted(placements, key=lambda row: int(row.get("load_seq") or 0)),
            width="stretch",
            hide_index=True,
        )
    with rules:
        st.write(
            {
                "候选状态": candidate.get("status"),
                "门禁原因": candidate.get("gate_reason"),
                "候选哈希": candidate.get("candidate_sha256"),
                "装载事件链头": load_state.get("event_chain_head_sha256"),
            }
        )
    with review:
        review_open = task["status"] == "PARTIALLY_LOCKED"
        approved = st.checkbox(
            "现场复核通过，允许封车",
            key=f"dc_review_approved_{selected_task_id}",
            disabled=not review_open,
        )
        note = st.text_input(
            "复核意见",
            key=f"dc_review_note_{selected_task_id}",
            disabled=not review_open,
        )
        if task["status"] == "PARTIALLY_LOCKED":
            if st.button(
                "确认封车",
                key=f"dc_seal_{selected_task_id}",
                disabled=not approved or not actor.strip(),
            ):
                coordinator.seal_after_review(
                    selected_task_id,
                    review={"approved": True, "note": note},
                    idempotency_key=f"ui-seal-{uuid4().hex}",
                    actor=actor,
                )
                st.rerun()
        else:
            st.write(task.get("review") or "等待装载完成后复核")
    with dispatch:
        st.write(task.get("approval") or "尚未批准发车")
        if task["status"] == "SEALED":
            release = st.checkbox(
                "工作人员确认：仅执行模拟发车",
                key=f"dc_dispatch_approved_{selected_task_id}",
            )
            if st.button(
                "批准模拟发车",
                key=f"dc_dispatch_{selected_task_id}",
                type="primary",
                disabled=not release or not actor.strip(),
            ):
                coordinator.approve_dispatch(
                    selected_task_id,
                    approval={"approved": True, "note": "工作人员批准模拟发车"},
                    execution_scope="SIMULATION",
                    idempotency_key=f"ui-dispatch-{uuid4().hex}",
                    actor=actor,
                )
                st.rerun()


def render_dispatch_console(
    *,
    operator_name: str = "调度员",
    repository=None,
    warehouse_first: bool = False,
    runtime_config=None,
    runtime_factory=build_rolling_dispatch_runtime,
) -> None:
    """动态配载台主体（由 operator_console 在 dispatch_mode=dynamic 时调用）。"""
    runtime_dependencies = runtime_factory(runtime_config)
    if _LANE_KEY not in st.session_state:
        st.session_state[_LANE_KEY] = load_lane_fixture()
    lane = st.session_state[_LANE_KEY]
    vopts = build_vehicle_options(lane)

    if warehouse_first:
        strategy = str(st.session_state.get("dc_strategy") or "S1")
        backhaul = bool(st.session_state.get("dc_backhaul", False))
        h_gate = float(st.session_state.get("dc_h", 0.8))
        trig = float(st.session_state.get("dc_trig", 0.9))
        st.session_state.setdefault(_WAREHOUSE_RUNNING_KEY, True)
        st.session_state.setdefault(_WAREHOUSE_MODE_KEY, "HUMAN_ASSISTED")
    else:
        with st.expander("⚙️ 参数与重置", expanded=False):
            c1, c2, c3, c4 = st.columns(4)
            strategy = c1.selectbox("策略", ["S1", "S0"], key="dc_strategy")
            backhaul = c2.checkbox("计入回程期望 g×R", key="dc_backhaul")
            h_gate = c3.slider("B004 利用率门槛 h", 0.5, 1.0, 0.8, 0.05, key="dc_h")
            trig = c4.slider("满车触发利用率", 0.5, 1.0, 0.9, 0.05, key="dc_trig")
            st.caption(
                "参数修改后点击重置生效；车辆运费为调研真实值，货物运价/回程为待标定参数（模拟口径）。"
            )
            if st.button("↻ 重置动态台（清空当前进度）", key="dc_reset"):
                for k in (
                    _SESSION_KEY,
                    _COORDINATOR_KEY,
                    _CONFIRMED_KEY,
                    _SKIPPED_KEY,
                    "dc_pending_day",
                    "dc_pending_hour",
                    "dc_day_input",
                    "dc_hour_input",
                    _TIME_FEEDBACK_KEY,
                    "dc_immediate_dispatch_id",
                    _TIME_BUDGET_KEY,
                    _UNLIMITED_CONFIRM_KEY,
                    _AUTO_PAUSE_KEY,
                    _AUTO_WAIT_KEY,
                    _AUTO_PROPOSAL_STATE_KEY,
                ):
                    st.session_state.pop(k, None)
                st.query_params.pop("warehouse_scenario", None)
                st.rerun()

    sess = _ensure_session(
        lane,
        strategy=strategy,
        backhaul=backhaul,
        h_gate=h_gate,
        trig=trig,
        repository=repository,
        expose_warehouse_route=warehouse_first,
        runtime_config=runtime_config,
        runtime_factory=runtime_factory,
        runtime_dependencies=runtime_dependencies,
    )
    coordinator: SimulationCoordinator = st.session_state[_COORDINATOR_KEY]
    actor = str(operator_name or "").strip()
    hh, mm = int(sess.hour), int(round((sess.hour - int(sess.hour)) * 60))

    if warehouse_first:
        _render_warehouse_stage(
            coordinator,
            lane,
            runtime_config=runtime_config,
            runtime_factory=runtime_factory,
        )
        return

    # 时间显示与调整（主界面可见）
    time_col1, time_col2, time_col3, time_col4 = st.columns([2, 1, 1, 1])
    time_col1.markdown(
        f"**⏱ 第 {sess.day} 天 {hh:02d}:{mm:02d}** ｜ 已确认 "
        f"{len(st.session_state.get(_CONFIRMED_KEY) or [])} 趟待装车"
    )

    # 使用 session_state 来保持输入值的同步
    if "dc_pending_day" not in st.session_state:
        st.session_state["dc_pending_day"] = sess.day
    if "dc_pending_hour" not in st.session_state:
        st.session_state["dc_pending_hour"] = sess.hour
    if "dc_day_input" not in st.session_state:
        st.session_state["dc_day_input"] = int(st.session_state["dc_pending_day"])
    if "dc_hour_input" not in st.session_state:
        st.session_state["dc_hour_input"] = float(st.session_state["dc_pending_hour"])

    manual_day = time_col2.number_input("调整天数", min_value=1, max_value=30, key="dc_day_input")
    manual_hour = time_col3.number_input(
        "调整时刻", min_value=0.0, max_value=23.99, step=0.5, format="%.1f", key="dc_hour_input"
    )

    # 更新待定值
    st.session_state["dc_pending_day"] = manual_day
    st.session_state["dc_pending_hour"] = manual_hour

    time_col4.button(
        "⏰ 应用",
        key="dc_jump_time",
        help="推进到指定时间",
        use_container_width=True,
        on_click=_apply_time_jump,
    )
    time_feedback = st.session_state.get(_TIME_FEEDBACK_KEY)
    if isinstance(time_feedback, dict):
        before = time_feedback.get("before") or {}
        after = time_feedback.get("after") or {}
        if time_feedback.get("status") == "REJECTED_BACKWARD":
            st.warning(
                f"时间未调整：当前为第 {before.get('day')} 天 {float(before.get('hour') or 0):05.2f}，"
                "运行时钟不能倒退。"
            )
        else:
            st.success(
                f"时间事件已执行：第 {before.get('day')} 天 {float(before.get('hour') or 0):05.2f} → "
                f"第 {after.get('day')} 天 {float(after.get('hour') or 0):05.2f}；"
                f"新增发运建议 {int(time_feedback.get('dispatches_created') or 0)} 个。"
            )

    st.subheader("3D 装车时间")
    budget_label = st.selectbox(
        "统一控制本次确认后的 3D 运算时间",
        ["30 秒标准", "不限时全车接力（不穷举）"],
        key=_TIME_BUDGET_KEY,
    )
    unlimited_ok = True
    if budget_label.startswith("不限时"):
        st.warning(
            "不限时模式不设置墙钟终止，可能运行数分钟或更久；"
            "候选组合仍有上限，找到首个完整安全方案后停止，不会穷举全部车辆组合。"
        )
        unlimited_ok = st.checkbox(
            "我确认不限时模式可能运行数分钟或更久。",
            key=_UNLIMITED_CONFIRM_KEY,
        )
    else:
        st.session_state[_UNLIMITED_CONFIRM_KEY] = True

    col_in, col_board, col_log = st.columns([1.05, 1.55, 1.05])

    # ── 左栏：订单入场 + 车辆到场 ──
    with col_in:
        _render_order_details(sess)
        st.subheader("📥 订单入场")
        csv_file = st.file_uploader("订单 CSV（中文模板 / 企业18列）", type=["csv"], key="dc_csv")
        st.download_button(
            "下载中文模板（推荐）",
            data=_download_csv_bytes(ORDER_TEMPLATE_CN),
            file_name="LoadAgent_订单导入中文模板.csv",
            mime="text/csv",
            key="dc_download_order_template_cn",
            use_container_width=True,
        )
        st.download_button(
            "下载企业18列模板",
            data=_download_csv_bytes(ORDER_TEMPLATE_ENTERPRISE18),
            file_name="LoadAgent_订单导入企业18列模板.csv",
            mime="text/csv",
            key="dc_download_order_template_enterprise18",
            use_container_width=True,
        )
        use_csv_time = st.checkbox("使用 CSV 内到达时间（默认=当前时刻）", key="dc_use_csv_time")
        if st.button("本批订单入库", key="dc_add_orders", type="primary"):
            if csv_file is None:
                st.error("请先上传订单 CSV。")
            else:
                try:
                    with tempfile.TemporaryDirectory(prefix="dc_import_") as td:
                        path = Path(td) / "orders.csv"
                        path.write_bytes(csv_file.getvalue())
                        orders, _assumptions = load_orders(path, lane=lane)
                    res = coordinator.register_order_batch(
                        orders,
                        use_csv_time=bool(use_csv_time),
                        idempotency_key=f"ui-orders-{uuid4().hex}",
                        actor=actor,
                    )
                    sess = coordinator.session
                    st.success(f"入库 {res['added']} 单（第 {sess.day} 天 {hh:02d}:{mm:02d} 到达）")
                except Exception as exc:  # noqa: BLE001 —— 导入错误如实呈现
                    st.error(f"订单导入失败：{type(exc).__name__}: {exc}")
        n_demo = st.number_input("或生成演示批次（单数）", 1, 50, 8, key="dc_demo_n")
        if st.button("🎲 演示到一批货", key="dc_demo"):
            demo = _exact_demo_orders(
                count=int(n_demo),
                seed=20260817 + len(sess.pool.orders),
            )
            coordinator.register_order_batch(
                demo,
                idempotency_key=f"ui-demo-{uuid4().hex}",
                actor=actor,
            )
            st.rerun()

        st.subheader("🚚 车辆到场")
        v_label = st.selectbox("车型", list(vopts), key="dc_vtype")
        v_count = st.number_input("数量（辆）", 1, 10, 1, key="dc_vcount")
        if st.button("车辆到场（触发匹配）", key="dc_add_vehicle", type="primary"):
            coordinator.register_vehicles(
                vopts[v_label],
                int(v_count),
                idempotency_key=f"ui-vehicle-{uuid4().hex}",
                actor=actor,
            )
            proposal = coordinator.propose_decisions(actor=actor)
            if st.session_state.get("dc_operation_mode") == "全自动仿真":
                _execute_automatic_proposal(coordinator, proposal)
            st.rerun()
        with st.expander("📅 当日车辆计划（时刻表）", expanded=False):
            sched_text = st.text_area(
                "每行：时刻 车型 x数量", WEEKDAY_SCHEDULE_TEMPLATE, height=120, key="dc_sched_text"
            )
            if st.button("载入计划（逐条到场）", key="dc_load_sched"):
                entries, errors = parse_schedule_text(
                    sched_text, [v["vehicle_type_id"] for v in lane["vehicle_types"]]
                )
                for e in errors:
                    st.warning(e)
                if entries:
                    for hour, tid, cnt in sorted(entries):
                        if hour < sess.hour - 1e-9:
                            st.warning(
                                f"跳过已过时刻 {hour:.2f} 的计划车辆 {tid}，请先推进到下一营业日。"
                            )
                            continue
                        coordinator.advance_clock(
                            sess.day,
                            hour,
                            idempotency_key=f"ui-schedule-clock-{uuid4().hex}",
                            actor=actor,
                        )
                        coordinator.register_vehicles(
                            tid,
                            cnt,
                            idempotency_key=f"ui-schedule-vehicle-{uuid4().hex}",
                            actor=actor,
                        )
                        sess = coordinator.session
                    st.success(
                        f"已按计划到场 {len(entries)} 班（时钟推进到 "
                        f"{int(sess.hour):02d}:{int(round((sess.hour - int(sess.hour)) * 60)):02d}）"
                    )
                    st.rerun()
        if st.button("🌙 结束当天（日末结算）", key="dc_endday"):
            coordinator.close_business_day(
                idempotency_key=f"ui-close-day-{uuid4().hex}",
                actor=actor,
            )
            st.rerun()

    # ── 中栏：决策看板 ──
    with col_board:
        snap = sess.snapshot()
        p = snap["pool"]
        # 第一行：订单统计
        m1, m2, m3 = st.columns(3)
        m1.metric("待配订单/件", f"{p['pending_orders']} / {p['pending_pieces']}")
        m2.metric("体积(m³)", f"{p['pending_volume_m3']:.0f}")
        m3.metric("起重(t)", f"{p['pending_weight_t']:.1f}")
        # 第二行：业务分级
        m4, m5, m6 = st.columns(3)
        m4.metric("池容重比", f"{p['pending_density_ratio']:.2f}")
        m5.metric("加急/生鲜", p["urgent_pending"])
        m6.metric("到期必发", p["forced_due"])
        # 第三行：车辆
        m7, m8, m9 = st.columns(3)
        m7.metric("在场车辆", sum(snap["vehicles"].values()))
        m8.caption("")  # 占位
        m9.caption("")  # 占位
        st.caption("业务分级：" + "；".join(f"{k} {v}" for k, v in p["by_priority"].items()))
        st.caption("物理分级：" + "；".join(f"{k} {v}" for k, v in p["by_density"].items()))

        st.subheader("候选与装车确认")
        _render_matching_status(snap["matching_status"])
        operation_mode = st.radio(
            "运行模式",
            ["人机协同", "全自动仿真"],
            horizontal=True,
            key="dc_operation_mode",
        )
        automatic = operation_mode == "全自动仿真"
        if automatic:
            st.warning("全自动仅作用于仿真；不会调用 TMS/WMS、闸机或车辆放行接口。")
            pause_reason = str(st.session_state.get(_AUTO_PAUSE_KEY) or "")
            if pause_reason:
                st.error(f"自动仿真已暂停，等待人工处理：{pause_reason}")
        if st.button("刷新安全候选", key="dc_refresh_candidates"):
            try:
                proposal = coordinator.propose_decisions(actor=actor)
                if automatic:
                    _execute_automatic_proposal(coordinator, proposal)
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(f"候选生成失败：{type(exc).__name__}: {exc}")
        _render_candidate_panel(
            coordinator,
            actor=actor,
            automatic=automatic,
        )
        _render_vehicle_workbench(coordinator, lane, actor=actor)

    # ── 右栏：决策日志 ──
    with col_log:
        st.subheader("📜 决策日志（最新在前）")
        rows = []
        event_map = {
            "arrival": "到货",
            "vehicle_arrival": "加车",
            "scan": "扫描",
            "day_end": "日末",
            "wait": "等待",
            "dispatch": "发车",
            "time_change": "时间",
        }
        for e in list(sess.decision_log)[-15:][::-1]:
            note = e.get("note") or (
                f"{e.get('order_count', '')} 单" if e.get("event") == "dispatch" else ""
            )
            reason_message = _MATCHING_STATUS_MESSAGES.get(str(e.get("reason_code") or ""))
            if reason_message:
                note = reason_message[1]
            rows.append(
                {
                    "时刻": f"D{e.get('day', '?')} "
                    + (
                        f"{int(e['hour']):02d}:{int(round((e['hour'] - int(e['hour'])) * 60)):02d}"
                        if e.get("hour") is not None
                        else "日末"
                    ),
                    "事件": event_map.get(e.get("event"), e.get("event", "")),
                    "说明": note,
                }
            )
        st.dataframe(
            rows if rows else [{"时刻": "—", "事件": "—", "说明": "暂无"}],
            width="stretch",
            hide_index=True,
        )
