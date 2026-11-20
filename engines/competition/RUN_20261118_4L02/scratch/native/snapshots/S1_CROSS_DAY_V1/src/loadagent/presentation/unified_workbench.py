"""Live workbench with separate read-only CAL and S01 history sources."""

import base64
from datetime import datetime
from pathlib import Path
from src.loadagent.application.realtime.calendar_plan import LOCAL_TZ
from urllib.parse import quote
import streamlit as st

from src.loadagent.presentation.calendar_console import api, render_sender, _render_live
from src.loadagent.exports.calendar_reports import risk_rows, RISK_HEADERS
from src.loadagent.presentation.dispatch_workbench_view import build_dispatch_view


def _select_run():
    value = st.session_state["workbench_run_widget"]
    st.session_state["workbench_run_id"] = value
    st.query_params["calendar_run_id"] = value
    st.session_state["workbench_vehicle_id"] = None
    st.query_params.pop("calendar_vehicle_id", None)
    st.session_state.pop("workbench_evidence", None)
    st.session_state.pop("workbench_explanation", None)
    st.session_state.pop("workbench_export", None)


def _select_vehicle():
    value = st.session_state["workbench_vehicle_widget"]
    st.session_state["workbench_vehicle_id"] = None if value == "__ALL_ARRIVED__" else value
    if value == "__ALL_ARRIVED__":
        st.query_params.pop("calendar_vehicle_id", None)
    else:
        st.query_params["calendar_vehicle_id"] = value


def _history_page():
    from src.loadagent.presentation.history_workbench_page import render_history_workbench

    import os

    render_history_workbench(
        source_scope="candidate_calendar" if os.environ.get("LOADAGENT_CANDIDATE_ROOT") else None
    )


def _plan_page():
    with st.container(key="workbench_plan"):
        render_sender(unified=True)


def _scene_page():
    run_id = st.session_state.get("workbench_run_id")
    if not run_id:
        st.info(
            "历史运行正在恢复，可先在计划页导入新计划。"
            if st.session_state.get("workbench_recovery_pending")
            else "先导入计划并选择当前运行。"
        )
        return
    _render_live(run_id, st.session_state.get("workbench_vehicle_id"), shared_context=True)
    _report_sidebar(run_id, st.session_state.get("workbench_vehicle_id"))


@st.fragment(run_every="2s")
def _reports_live(run_id, vehicle_id):
    try:
        suffix = "?vehicle_id=" + quote(vehicle_id, safe="") if vehicle_id else ""
        evidence = api("/calendar/runs/" + run_id + "/evidence" + suffix)
    except ValueError as exc:
        st.error("当前实时证据不可用；不会显示历史替代报告：" + str(exc))
        return
    _render_report_tools(evidence, run_id, vehicle_id)


def _render_report_tools(evidence, run_id, vehicle_id):
    """Render tools from this refresh's evidence, not a second network snapshot."""
    fp = evidence["fingerprint"]
    if evidence["facts"].get("business", {}).get("enabled"):
        from src.loadagent.presentation.calendar_business_view import render_business_panel

        render_business_panel(evidence["facts"]["business"], vehicle_id=vehicle_id)
    facts = evidence["facts"]
    active = [r for r in risk_rows(evidence) if r[4] not in {"pass", "not_applicable"}]
    risks = evidence.get("loading_risks", {})
    cards = [c for c in risks.get("cards", []) if not vehicle_id or c["vehicle_id"] == vehicle_id]
    unknowns = [
        c for c in risks.get("unknowns", []) if not vehicle_id or c["vehicle_id"] == vehicle_id
    ]
    if cards:
        st.warning(f"当前前缀有{len(cards)}项需要关注；人工检查步骤在3D旁的独立风险框内。")
    if unknowns:
        st.caption(f"{len(unknowns)}辆车有资料待补全或部分检查未评估；详情保留，未评估不代表通过。")
    with st.expander("报告与解释", expanded=False):
        with st.expander("运行与证据版本", expanded=False):
            st.caption(f"运行 {run_id} · 冻结时刻 {evidence['observed_at']} · 证据 {fp}")
        with st.expander("风险详情", expanded=False):
            if active:
                st.dataframe(
                    [dict(zip(RISK_HEADERS, row)) for row in active],
                    hide_index=True,
                    width="stretch",
                )
            else:
                st.info("暂无已记录风险；未评估不等于安全通过。")
        st.caption(
            "点击时冻结所示证据。后台继续运行；若版本改变，旧文件会标为历史快照，旧解释不再显示。"
        )
        if st.button(
            "生成当前运行报告", key="workbench_generate_report", type="secondary", width="stretch"
        ):
            try:
                result = api(
                    "/calendar/runs/" + run_id + "/reports",
                    {"fingerprint": fp, "vehicle_id": vehicle_id},
                    timeout=120,
                )
                st.session_state["workbench_export"] = {
                    **result,
                    "run_id": run_id,
                    "vehicle_id": vehicle_id,
                }
            except ValueError as exc:
                st.error(str(exc))
        use_llm = st.checkbox(
            "请求已配置大模型解释（仅模板选择，不发送业务数据）", key="workbench_use_llm"
        )
        if st.button("解释当前运行风险", key="workbench_explain", width="stretch"):
            try:
                st.session_state["workbench_explanation"] = api(
                    "/calendar/runs/" + run_id + "/explanation",
                    {"fingerprint": fp, "vehicle_id": vehicle_id, "use_llm": use_llm},
                    timeout=60,
                )
            except ValueError as exc:
                st.error(str(exc))
        _daily_archive_panel()
    exported = st.session_state.get("workbench_export")
    if exported and exported["run_id"] == run_id and exported["vehicle_id"] == vehicle_id:
        if exported["fingerprint"] != fp:
            st.warning("已生成文件是历史冻结版本，不是当前最新事实；需要最新报告请重新生成。")
        st.caption(
            "下载版本：" + exported["fingerprint"] + " · " + exported["manifest"]["observed_at"]
        )
        st.download_button(
            "下载报告包（PDF / Excel / 3D HTML / 审计）",
            base64.b64decode(exported["base64"]),
            file_name=exported["filename"],
            mime="application/zip",
            key="workbench_download",
        )
    explanation = st.session_state.get("workbench_explanation")
    if explanation:
        if (explanation["run_id"], explanation["vehicle_id"], explanation["fingerprint"]) == (
            run_id,
            vehicle_id,
            fp,
        ):
            st.caption("解释模式：" + explanation["mode"])
            if explanation.get("error_type"):
                st.warning("大模型未执行或失败，已明确降级本地模板：" + explanation["error_type"])
            st.text(explanation["text"])
        else:
            st.info("先前解释已失效；运行、车辆或证据版本发生变化，请重新请求。")


def _daily_archive_panel():
    with st.expander("全天发车资料归档", expanded=False):
        st.caption(
            "按北京时间实际模拟发车日期，汇总本后台全部运行，不受当前单车筛选限制。尚未发车不计入；不是现场发车证明。"
        )
        day = st.date_input(
            "发车日期（北京时间）", value=datetime.now(LOCAL_TZ).date(), key="daily_archive_date"
        )
        st.caption(
            "保存到后台配置的报告目录/daily-departures/日期/独立批次；公网部署时是服务器目录，不是浏览器电脑。重复导出保留旧档。"
        )
        if st.button("一键导出并保存全天车辆资料", key="daily_archive_generate"):
            st.session_state.pop("daily_archive_result", None)
            try:
                with st.spinner("正在保存逐车3D、清单及装车指导，请等待完成…"):
                    st.session_state["daily_archive_result"] = api(
                        "/calendar/daily-archive", {"date": day.isoformat()}, timeout=600
                    )
            except ValueError as exc:
                st.error(str(exc))
        result = st.session_state.get("daily_archive_result")
        if result and result["manifest"]["date"] == day.isoformat():
            st.success(f"已保存 {result['manifest']['vehicle_count']} 辆次的资料")
            st.code(result["directory"], language=None)
            st.caption(
                "冻结截止："
                + result["manifest"]["captured_at"]
                + "；后续发车不会自动追加，请重新归档。"
            )
            st.download_button(
                "下载全天车辆资料ZIP",
                base64.b64decode(result["base64"]),
                file_name=result["filename"],
                mime="application/zip",
                key="daily_archive_download",
            )


def _report_sidebar(run_id, vehicle_id):
    # Keep the compatibility helper name; tools no longer reserve a sidebar.
    with st.container(key="workbench_report_tools"):
        _reports_live(run_id, vehicle_id)


def _table(rows, empty, key, *, page_size=30):
    if not rows:
        st.caption(empty)
        return
    pages = (len(rows) + page_size - 1) // page_size
    if pages > 1:
        page = st.selectbox(
            "数据页", range(pages), format_func=lambda x: f"第 {x + 1}/{pages} 页", key=key
        )
    else:
        page = 0
    st.caption(f"共 {len(rows)} 条记录")
    st.dataframe(rows[page * page_size : (page + 1) * page_size], hide_index=True, width="stretch")


@st.fragment(run_every="2s")
def _dispatch_page_live(run_id, vehicle_id):
    try:
        suffix = "?vehicle_id=" + quote(vehicle_id, safe="") if vehicle_id else ""
        evidence = api("/calendar/runs/" + run_id + "/evidence" + suffix)
        if evidence["facts"]["run_id"] != run_id or evidence["facts"]["vehicle_id"] != vehicle_id:
            raise ValueError("evidence_context_mismatch")
        view = build_dispatch_view(evidence)
    except (ValueError, KeyError) as exc:
        st.error("当前运行证据不可用，不展示旧数据：" + str(exc))
        return
    st.caption(f"观察时间 {evidence['observed_at']} · 北京时间 · 1×现实秒")
    st.caption("仿真任务 · 计划、模拟已装与现场执行不同；不下发设备指令。")
    with st.expander("运行与范围说明", expanded=False):
        st.caption(f"运行 {run_id}")
        st.caption(
            "车辆、任务和风险按所选车辆范围展示；到场货物与事件按其所属线路展示，未分配货物不能归属于某辆车。"
        )
        st.caption(
            "严格使用原方案装序与坐标（厘米）。未接入取货位置、抓取点、现场扫码反馈；不推测左右方位、承压能力或夹具参数。"
        )
    columns = st.columns(3)
    columns[0].metric("所选范围到场车辆", len(view["vehicles"]))
    columns[1].metric("正在装车", sum(v["状态"] == "正在装车" for v in view["vehicles"]))
    columns[2].metric("模拟已装件数", sum(v["模拟已装件数"] for v in view["vehicles"]))
    from src.loadagent.presentation.loading_agent_panel import render_loading_task_panel

    risks = evidence.get("loading_risks")
    render_loading_task_panel(risks, run_id, vehicle_id, request_api=api)
    if risks:
        marked = {(card["vehicle_id"], cid) for card in risks["cards"] for cid in card["cargo_ids"]}
        for task in view["tasks"]:
            task["需关注"] = "需人工核对" if (task["车辆"], task["货物"]) in marked else ""
    st.subheader("当前建议")
    _table(view["recommendations"], "尚无后台决策记录。", "dispatch_recommendations")
    with st.expander("候选方案（仅比较，不自动执行）", expanded=False):
        _table(
            view["candidates"],
            "后台尚未提供候选方案；不虚构等待或换车建议。",
            "dispatch_candidates",
        )
    st.subheader("车辆状态")
    _table(view["vehicles"], "当前范围还没有已到场车辆。", "dispatch_vehicles")
    st.subheader("装车步骤")
    st.caption("装序与坐标（厘米）来自固定方案；未接入取货点或现场反馈。")
    _table(
        view["tasks"],
        "当前范围暂无已分配装车方案；请查看当前建议和风险，不能直接认定为缺货。",
        "dispatch_tasks",
    )
    with st.expander("货物状态（按到场订单汇总）", expanded=False):
        _table(view["cargo"], "暂无已确认到场订单。未来计划不计入现场库存。", "dispatch_cargo")
    st.subheader("实时事件")
    st.caption("仅显示已发生的后台仿真事件，不包含未来计划。")
    _table(view["events"], "暂时没有作业事件。", "dispatch_events")
    active = [r for r in risk_rows(evidence) if r[4] not in {"pass", "not_applicable"}]
    with st.expander("完整后检记录（含经营提醒与未评估项）"):
        _table(
            [dict(zip(RISK_HEADERS, row)) for row in active],
            "暂无已记录后检项；未评估不能视为安全通过。",
            "dispatch_risks",
        )
    with st.container(key="workbench_report_tools"):
        _render_report_tools(evidence, run_id, vehicle_id)


def _dispatch_page():
    st.title("配载任务")
    run_id = st.session_state.get("workbench_run_id")
    if run_id:
        vehicle_id = st.session_state.get("workbench_vehicle_id")
        _dispatch_page_live(run_id, vehicle_id)
    else:
        st.info(
            "历史运行正在恢复，可先在计划页导入新计划。"
            if st.session_state.get("workbench_recovery_pending")
            else "请先在计划导入页载入计划。没有当前运行时不展示历史数据。"
        )


@st.fragment(run_every="2s")
def _recovery_banner(expected_ready, expected_pending, expected_failures):
    """Poll progress without resetting the page on every replayed event."""
    try:
        response = api("/calendar/runs")
    except ValueError as exc:
        st.error(str(exc))
        return
    ready = tuple(row["run_id"] for row in response["runs"])
    pending = response.get("recovering", [])
    pending_ids = tuple(row["run_id"] for row in pending)
    failures = tuple(response.get("failures", {}))
    if (ready, pending_ids, failures) != (expected_ready, expected_pending, expected_failures):
        st.rerun()
    if not pending:
        return
    with st.expander(
        f"后台恢复中 · 剩余 {len(pending)} 个 · 可导入新计划（查看进度）", expanded=False
    ):
        st.info(
            f"历史运行正在后台恢复：剩余 {len(pending)} 个。服务已连接，可导入新计划；"
            "恢复中的运行不会作为当前证据展示。恢复完成后保持暂停，不会自动发射。"
        )
        for row in pending:
            if row["status"] == "RESTORING":
                done, total = row["processed_events"], row["total_events"]
                total_label = total if total is not None else "—"
                st.caption(f"{row['run_id']} · 正在恢复 · 已处理 {done} / {total_label} 条历史事件")
                if total:
                    st.progress(min(done / total, 1.0))
            else:
                st.caption(f"{row['run_id']} · 等待恢复")
        st.caption(
            "事件进度不是预计耗时：单条事件可能包含配载求解和规则校验。"
            "全部历史恢复前，全天归档不可用。"
        )


def render_workbench(*, navigation=None):
    st.set_page_config(page_title="LoadAgent 实时物流工作台", page_icon="🚚", layout="wide")
    stylesheet = Path(__file__).with_name("static") / "workbench.css"
    st.html("<style>" + stylesheet.read_text(encoding="utf-8") + "</style>")
    pages = [
        st.Page(_plan_page, title="计划导入", url_path="plan", default=True),
        st.Page(_dispatch_page, title="配载任务", url_path="dispatch"),
        st.Page(_scene_page, title="3D仿真", url_path="scene"),
        st.Page(_history_page, title="运行历史", url_path="history"),
    ]
    navigation = navigation or st.navigation(pages, position="top")
    history_mode = navigation.url_path == "history"
    clock_label = "历史时钟 · 事件回看" if history_mode else "北京时间 · 1×现实秒"
    st.markdown(
        '<div class="la-workbench-brand">'
        '<div class="la-brand-lockup"><span class="la-brand-mark" aria-hidden="true">LA</span>'
        '<div class="la-brand-copy"><h3>LoadAgent <span class="la-brand-subtitle">｜ 工业调度工作台</span></h3>'
        "</div></div>"
        f'<div class="la-brand-meta"><span class="la-clock-label">{clock_label}</span>'
        '<span class="la-mode-badge">仅仿真 · SIMULATION_ONLY</span></div></div>',
        unsafe_allow_html=True,
    )
    st.caption("仿真原型 · 不下发设备指令；未评估不等于安全通过。")
    if history_mode:
        navigation.run()
        return
    if st.session_state.get("calendar_control_error"):
        st.error(st.session_state["calendar_control_error"])
    try:
        response = api("/calendar/runs")
        if response.get("failures"):
            st.error("存在恢复失败运行：" + str(response["failures"]))
        ids = [r["run_id"] for r in response["runs"]]
        pending_ids = [r["run_id"] for r in response.get("recovering", [])]
        st.session_state["workbench_recovery_pending"] = bool(pending_ids)
        if pending_ids:
            _recovery_banner(tuple(ids), tuple(pending_ids), tuple(response.get("failures", {})))
        requested = st.query_params.get("calendar_run_id")
        current = st.session_state.get("workbench_run_id")
        if (current or requested) in pending_ids:
            st.info("所选运行仍在恢复，请等待进度完成；不会自动切换到其他运行或展示旧报告。")
            if navigation.url_path in ("", "plan"):
                navigation.run()
            return
        if requested:
            if requested not in ids:
                st.error("链接指定实时运行不存在或不属于本系统；未自动换成其他运行。")
                return
            if requested != current:
                # A saved link is authoritative, not the previous UI selection.
                for key in (
                    "workbench_vehicle_id",
                    "workbench_evidence",
                    "workbench_explanation",
                    "workbench_export",
                ):
                    st.session_state.pop(key, None)
                current = requested
        if current and current not in ids:
            st.error("当前运行已不可用；请重新连接服务，未替换成其他运行。")
            return
        current = current or (ids[-1] if ids else None)
        st.session_state["workbench_run_id"] = current
        if current:
            with st.container(key="workbench_context"):
                run_column, vehicle_column = st.columns(
                    2, gap="medium", vertical_alignment="bottom"
                )
                st.session_state["workbench_run_widget"] = current
                run_column.selectbox(
                    "当前运行", ids, key="workbench_run_widget", on_change=_select_run
                )
                current = st.session_state["workbench_run_id"]
                st.query_params["calendar_run_id"] = current
                snapshot = api("/calendar/runs/" + current, view="context")
                vehicles = ["__ALL_ARRIVED__"] + [
                    v["vehicle_id"] for v in snapshot["operations"]["vehicles"]
                ]
                vehicle = st.session_state.get(
                    "workbench_vehicle_id", st.query_params.get("calendar_vehicle_id")
                )
                if vehicle not in vehicles:
                    vehicle = None
                st.session_state["workbench_vehicle_id"] = vehicle
                if vehicle:
                    st.query_params["calendar_vehicle_id"] = vehicle
                else:
                    st.query_params.pop("calendar_vehicle_id", None)
                st.session_state["workbench_vehicle_widget"] = vehicle or "__ALL_ARRIVED__"
                vehicle_column.selectbox(
                    "车辆（含已发车）",
                    vehicles,
                    format_func=lambda v: "全部到场车辆" if v == "__ALL_ARRIVED__" else v,
                    help="只含已到场车辆记录，包括已发车车辆；不等于当前在场车辆。",
                    key="workbench_vehicle_widget",
                    on_change=_select_vehicle,
                )
        else:
            if not pending_ids:
                st.info("还没有实时运行，请导入计划。")
    except ValueError as exc:
        st.error(str(exc))
        st.caption("后台不可用时不显示缓存的旧证据。")
        return
    navigation.run()
