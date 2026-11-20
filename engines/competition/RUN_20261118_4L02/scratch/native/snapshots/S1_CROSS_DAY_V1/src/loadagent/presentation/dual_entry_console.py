"""Candidate chooser with separate realtime and precompute workspaces."""

from pathlib import Path

import streamlit as st

REALTIME_PATHS = {"plan", "dispatch", "scene", "history"}
_REALTIME_STATE = (
    "workbench_",
    "calendar_",
    "calhist_",
    "history_",
    "_history_",
    "daily_archive_",
    "loading_agent_",
)
_PRECOMPUTE_STATE = ("precompute_",)
_REALTIME_QUERY = ("calendar_", "history_")
_PRECOMPUTE_QUERY = ("precompute_",)


def _clear_state(prefixes):
    # Only transient UI context is removed. Backend tasks and archives are not
    # stopped, deleted or transferred when a user leaves a workspace.
    for key in list(st.session_state):
        if str(key).startswith(prefixes):
            st.session_state.pop(key, None)


def _leave_mode():
    _clear_state(_REALTIME_STATE + _PRECOMPUTE_STATE)
    st.session_state.pop("candidate_mode", None)
    for key in list(st.query_params):
        if key.startswith(_REALTIME_QUERY + _PRECOMPUTE_QUERY):
            st.query_params.pop(key, None)


def _enter_mode(mode):
    if mode not in {"realtime", "precompute"}:
        raise ValueError("candidate_mode_invalid")
    _clear_state(_PRECOMPUTE_STATE if mode == "realtime" else _REALTIME_STATE)
    st.session_state["candidate_mode"] = mode


def render_dual_entry():
    from src.loadagent.presentation import unified_workbench as live
    from src.loadagent.presentation.precompute_console import render_precompute_console

    st.set_page_config(page_title="LoadAgent 候选试运行", page_icon="🚚", layout="wide")
    css = Path(__file__).with_name("static") / "workbench.css"
    st.html("<style>" + css.read_text("utf-8") + "</style>")

    def home():
        if st.session_state.get("candidate_mode"):
            _leave_mode()
            # An unregistered cross-mode URL can return to this default page.
            # Re-register the chooser's two destinations before any selection.
            st.rerun()
        _leave_mode()
        st.markdown("### LoadAgent")
        st.title("选择工作方式")
        st.caption("独立候选 · 仅仿真 · 两套系统的运行数据分别保存")
        left, right = st.columns(2, gap="large")
        with left:
            with st.container(border=True):
                st.subheader("实时演示")
                st.write("按计划时间接收到货与到车，持续观察配载和作业。")
                if st.button("进入实时系统", type="primary", width="stretch"):
                    _enter_mode("realtime")
                    st.switch_page(live_pages[0])
        with right:
            with st.container(border=True):
                st.subheader("计划推演")
                st.write("导入或生成计划，先算完、保存，再查看60×历史回放。")
                if st.button("进入计划推演", type="primary", width="stretch"):
                    _enter_mode("precompute")
                    st.switch_page(precompute_page)
        st.caption("返回入口仅退出当前页面，不取消后台任务、不删除已保存运行。")
        st.caption("当前仅支持小规模原型；无设备控制，不构成现场安全或企业收益证明。")

    home_page = st.Page(home, title="选择入口", default=True)
    live_pages = [
        st.Page(live._plan_page, title="计划导入", url_path="plan"),
        st.Page(live._dispatch_page, title="配载任务", url_path="dispatch"),
        st.Page(live._scene_page, title="3D仿真", url_path="scene"),
        st.Page(live._history_page, title="运行历史", url_path="history"),
    ]
    precompute_page = st.Page(render_precompute_console, title="计划推演", url_path="precompute")
    mode = st.session_state.get("candidate_mode")
    mode_pages = (
        live_pages
        if mode == "realtime"
        else [precompute_page]
        if mode == "precompute"
        else live_pages + [precompute_page]
    )
    nav = st.navigation([home_page] + mode_pages, position="hidden")
    from src.loadagent.presentation.ui_bootstrap import restore_bootstrap_page

    restore_bootstrap_page(st, {page.url_path: page for page in mode_pages})
    requested = (
        "precompute"
        if nav.url_path == "precompute"
        else "realtime"
        if nav.url_path in REALTIME_PATHS
        else None
    )
    if requested is None:
        nav.run()
        return

    def return_home():
        if st.button("返回入口", key="candidate-mode-return", width="stretch"):
            _leave_mode()
            st.switch_page(home_page)

    if mode and mode != requested:
        st.warning("不能直接切换到另一套系统，请先返回入口重新选择。")
        return_home()
        return
    _enter_mode(requested)
    foreign = _PRECOMPUTE_QUERY if requested == "realtime" else _REALTIME_QUERY
    if any(key.startswith(foreign) for key in st.query_params):
        st.error("链接含另一套系统的参数，已阻断；请返回入口选择正确系统，不会自动换成其他运行。")
        return_home()
        return

    st.caption(
        "实时演示系统 · 实时计划、运行历史与报告独立保存"
        if requested == "realtime"
        else "计划推演系统 · 推演输入、计算版本与回放归档独立保存"
    )
    if requested == "realtime":
        columns = st.columns(5)
        with columns[0]:
            return_home()
        for column, page in zip(columns[1:], live_pages):
            if column.button(
                page.title,
                key="candidate-nav-" + page.url_path,
                width="stretch",
                type="primary" if page.url_path == nav.url_path else "secondary",
            ):
                st.switch_page(page)
        live.render_workbench(navigation=nav)
    else:
        return_home()
        nav.run()
