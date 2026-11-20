"""Source selector: live-calendar saved history and frozen S01 archives never mix."""

from __future__ import annotations

import streamlit as st

from src.loadagent.infrastructure.persistence.calendar_history import default_history_path


def _source_changed():
    params = {k: v for k, v in st.query_params.to_dict().items() if not k.startswith("history_")}
    params["history_source"] = st.session_state["history_source_widget"]
    st.query_params.from_dict(params)
    # Several changed widgets can have callbacks in the same Streamlit rerun.
    # Deleting their keys inside this callback breaks later callbacks in that batch.
    st.session_state["_history_source_reset"] = True
    st.session_state["_history_source_params"] = params


def render_history_workbench(*, source_scope=None):
    if source_scope == "candidate_calendar":
        from src.loadagent.presentation.calendar_history_page import render_calendar_history

        render_calendar_history()
        return
    if st.session_state.pop("_history_source_reset", False):
        # Obsolete callbacks may have written old-source query fields in the batch.
        st.query_params.from_dict(st.session_state.pop("_history_source_params"))
        for key in list(st.session_state):
            if key.startswith(("calhist_", "s01_")):
                st.session_state.pop(key, None)
    requested = st.query_params.get("history_source")
    if requested is None:
        # Old S01 links remain valid. New workstations with a live registry open it by default.
        requested = (
            "s01"
            if str(st.query_params.get("history_run", "")).startswith("S01-")
            else ("calendar" if default_history_path().is_file() else "s01")
        )
    if requested not in {"calendar", "s01"}:
        st.error("历史来源链接无效，未自动切换数据源。")
        return
    st.session_state["history_source_widget"] = requested
    st.radio(
        "历史数据来源",
        ["calendar", "s01"],
        format_func=lambda value: (
            "实时运行（只读）" if value == "calendar" else "策略实验（S01只读）"
        ),
        key="history_source_widget",
        horizontal=True,
        on_change=_source_changed,
    )
    if requested == "calendar":
        from src.loadagent.presentation.calendar_history_page import render_calendar_history

        render_calendar_history()
    else:
        from src.loadagent.presentation.s01_history_page import render_s01_history

        render_s01_history()
