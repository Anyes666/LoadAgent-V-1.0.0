"""Date/version and exact saved-observation prefix UI; never reads a live session."""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
import streamlit as st

from src.loadagent.application.calendar_history import latest_view, replay_prefix, sequence_at
from src.loadagent.infrastructure.persistence.calendar_history import (
    CalendarHistoryError,
    CalendarHistoryRepository,
    default_history_path,
)

STATES = {
    "WAITING": "等待配载",
    "QUEUED": "已接收待计算",
    "ASSIGNED": "已配载待装车",
    "PARTIAL_LOAD": "部分模拟装载",
    "LOADED": "已模拟装载",
    "PARTIAL_DISPATCH": "部分模拟离场",
    "DISPATCHED": "已模拟离场",
}


def _params(**values):
    merged = {**st.query_params.to_dict(), **{k: str(v) for k, v in values.items()}}
    if merged != st.query_params.to_dict():
        st.query_params.from_dict(merged)


def _clear():
    for key in (
        "calhist_seq",
        "calhist_states",
        "calhist_search",
        "calhist_seek_date",
        "calhist_seek_time",
        "calhist_seek_second",
        "calhist_seek_error",
    ):
        st.session_state.pop(key, None)


def _active_callback(key):
    if (
        st.session_state.get("_history_source_reset")
        or st.query_params.get("history_source") != "calendar"
    ):
        return None
    return st.session_state.get(key)


def _date_changed(by_date):
    day = _active_callback("calhist_date")
    if day not in by_date:
        return
    _params(history_date=day, history_run=by_date[day][-1]["run_id"], history_seq=0)
    _clear()


def _run_changed():
    run_id = _active_callback("calhist_run")
    if run_id is None:
        return
    _params(history_run=run_id, history_seq=0)
    _clear()


def _mode_changed():
    mode = _active_callback("calhist_mode")
    if mode in {"latest", "prefix"}:
        _params(history_view=mode)


def _seq_changed():
    seq = _active_callback("calhist_seq")
    if seq is not None:
        _params(history_seq=seq)


def _seek(run):
    instant = datetime.combine(
        st.session_state["calhist_seek_date"],
        st.session_state["calhist_seek_time"].replace(
            second=int(st.session_state["calhist_seek_second"])
        ),
        tzinfo=timezone(timedelta(hours=8)),
    )
    try:
        seq = sequence_at(run, instant.isoformat())
        st.session_state["calhist_seq"] = seq
        st.session_state.pop("calhist_seek_error", None)
        _params(history_seq=seq)
    except CalendarHistoryError as exc:
        st.session_state["calhist_seek_error"] = str(exc)


def _table(rows, empty):
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    else:
        st.info(empty)


def render_calendar_history():
    st.title("运行历史")
    st.caption("只读已保存事实 · 本地数据库 · SIMULATION_ONLY · 不重新计算配载")
    st.warning(
        "合成、计划、模拟装载和模拟离场均不是设备实测；不能证明企业收益、物理安全或机械可执行性。"
    )
    try:
        repository = CalendarHistoryRepository(default_history_path())
        catalog = repository.catalog()
        if not catalog:
            st.info("实时历史库尚无运行登记，请在计划页导入计划；不会用S01替代。")
            return
        by_date = {}
        for meta in catalog:
            for day in meta["business_dates"]:
                by_date.setdefault(day, []).append(meta)
        requested_date = st.query_params.get("history_date", sorted(by_date)[-1])
        if requested_date not in by_date:
            raise CalendarHistoryError("链接指定业务日期不存在，未自动切换日期。")
        options = by_date[requested_date]
        by_id = {r["run_id"]: r for r in options}
        requested_run = st.query_params.get("history_run", options[-1]["run_id"])
        if requested_run not in by_id:
            raise CalendarHistoryError("链接指定运行不属于该日期，未自动切换版本。")
        _params(history_source="calendar", history_date=requested_date, history_run=requested_run)
        st.session_state["calhist_date"] = requested_date
        st.selectbox(
            "业务日期（计划到场日）",
            sorted(by_date),
            key="calhist_date",
            on_change=_date_changed,
            args=(by_date,),
        )
        st.session_state["calhist_run"] = requested_run
        st.selectbox(
            "运行版本",
            list(by_id),
            key="calhist_run",
            format_func=lambda rid: (
                f"登记#{by_id[rid]['registration_no']} · {by_id[rid]['version_label'] or '默认版本'}"
            ),
            on_change=_run_changed,
        )
        meta = by_id[requested_run]
        with st.expander("运行与版本审计", expanded=False):
            st.caption(f"完整运行ID：{requested_run}")
            st.caption(
                f"运行创建：{meta['created_at']} · 同一天可有多个独立版本；订单按此到场日筛选，车辆和任务覆盖所选运行。"
            )
            st.caption(
                f"计划指纹 {meta['plan_fingerprint'][:16]} · 参数指纹 {meta['parameters_fingerprint'][:16]} · 来源 CAL，不与S01策略结果合并。"
            )
            if meta["coverage"] != "FULL_FROM_REGISTRATION":
                raise CalendarHistoryError("该运行缺少完整历史前缀，禁止从终态或重算结果倒填。")
            run = repository.load(requested_run)
        mode = st.query_params.get("history_view", "latest")
        if mode not in {"latest", "prefix"}:
            raise CalendarHistoryError("链接指定历史视图无效，未自动改用最新状态。")
        st.session_state["calhist_mode"] = mode
        st.radio(
            "查看范围",
            ["latest", "prefix"],
            format_func=lambda v: "最新已保存事实" if v == "latest" else "事件观察点回看",
            horizontal=True,
            key="calhist_mode",
            on_change=_mode_changed,
        )
        if mode == "prefix":
            try:
                seq = int(st.query_params.get("history_seq", "0"))
            except (ValueError, TypeError) as exc:
                raise CalendarHistoryError("历史观察序号无效，未改用终点。") from exc
            if not 0 <= seq <= len(run.observations):
                raise CalendarHistoryError("历史观察序号越界，未改用终点。")
            st.session_state["calhist_seq"] = seq
            st.number_input(
                "保存观察点序号（包含该批事实，0为未观察）",
                min_value=0,
                max_value=len(run.observations),
                step=1,
                key="calhist_seq",
                on_change=_seq_changed,
            )
            st.caption(
                "观察点是已保存的一批输入/计算/模拟作业变化；不伪造该批内部未保存的中间状态。按时间定位包含该时刻全部已保存观察点。"
            )
            first = datetime.fromisoformat(run.observations[0]["observed_at"])
            columns = st.columns([2, 2, 1, 1])
            columns[0].date_input("定位日期", value=first.date(), key="calhist_seek_date")
            columns[1].time_input(
                "定位时分",
                value=first.time().replace(second=0, microsecond=0),
                step=60,
                key="calhist_seek_time",
            )
            columns[2].number_input(
                "定位秒",
                min_value=0,
                max_value=59,
                value=first.second,
                step=1,
                key="calhist_seek_second",
            )
            columns[3].button("定位保存前缀", on_click=_seek, args=(run,))
            if st.session_state.get("calhist_seek_error"):
                st.error(st.session_state["calhist_seek_error"])
            view = replay_prefix(run, seq, requested_date)
            _params(history_view=mode, history_seq=seq)
        else:
            view = latest_view(run, requested_date)
            _params(history_view=mode)
        st.caption(f"已保存至 {view['observed_at'] or '尚未观察'}")
        with st.expander("观察点与来源序号", expanded=False):
            st.caption(
                f"观察点 {view['observation_seq']} / {len(run.observations)} · 输入日志序号 {view['source_input_seq']} · 模拟作业序号 {view['source_operation_revision']}"
            )
        st.info(
            "最新保存点不是业务观察结束；发射接收、配载、模拟装载和模拟离场分别计数。数据库不包含真实设备完成确认。"
        )
        counts = view["counts"]
        cols = st.columns(4)
        cols[0].metric("已观察订单", counts["orders"])
        cols[1].metric("已接收货物单元", counts["received_pieces"])
        cols[2].metric("已模拟离场单元", counts["departed_pieces"])
        cols[3].metric("尚未模拟离场单元", counts["not_departed_pieces"])
        if view["state"]:
            st.caption(
                f"当时发射状态 {view['state']['emission_state']} · {view['state']['reason']}"
            )
        tabs = st.tabs(["订单事实", "车辆事实", "模拟任务", "已观察事件", "异常与错过"])
        with tabs[0]:
            selected = st.multiselect(
                "订单状态筛选（留空显示全部）",
                list(STATES),
                format_func=lambda v: STATES[v],
                key="calhist_states",
            )
            needle = st.text_input("筛选运行内订单ID", key="calhist_search").strip()
            orders = [
                o
                for o in view["orders"]
                if (not selected or o["state"] in selected) and (not needle or needle in o["id"])
            ]
            st.caption(
                f"当日已观察订单 {len(view['orders'])} 票 · 筛选显示 {len(orders)} 票；筛选不改变分母。"
            )
            _table(
                [
                    {
                        "订单ID": o["id"],
                        "目的专线": o["lane"],
                        "状态": STATES[o["state"]],
                        "件数": o["quantity"],
                        "到场已接收": o["accepted_at"],
                        "计算已完成": o["computed_at"],
                        "已配载件数": o["assigned_quantity"],
                        "已模拟装载件数": o["loaded_quantity"],
                        "已模拟离场件数": o["departed_quantity"],
                        "未配载件数": o["unassigned_quantity"],
                    }
                    for o in orders
                ],
                "该前缀或筛选下没有已观察订单。",
            )
        with tabs[1]:
            _table(
                [
                    {
                        "车辆ID": v["id"],
                        "状态": v["state"],
                        "已到场": v["arrived_at"],
                        "配载件数": len(v["cargo_ids"]),
                        "已模拟装载件数": len(v["loaded_cargo_ids"]),
                        "已观察装车开始": v["loading_started_at"],
                        "已观察装完": v["loaded_at"],
                        "计划离场_不是已离场": v["planned_departure_at"],
                        "已模拟离场": v["departed_at"],
                    }
                    for v in view["vehicles"]
                ],
                "该前缀尚未观察到车辆。",
            )
        with tabs[2]:
            _table(
                [
                    {
                        "任务ID": t["id"],
                        "车辆ID": t["vehicle_id"],
                        "状态": t["state"],
                        "配载承诺时刻": t["committed_at"],
                        "货物ID": ", ".join(t["cargo_ids"]),
                        "已模拟装载件数": len(t["loaded_cargo_ids"]),
                        "计划离场_不是已离场": t["planned_departure_at"],
                        "已模拟离场": t["departed_at"],
                        "范围": "SIMULATION",
                    }
                    for t in view["tasks"]
                ],
                "该前缀尚未建立任务。",
            )
        with tabs[3]:
            limit = st.selectbox(
                "已观察事件显示范围", [100, 500, "全部"], key="calhist_event_limit"
            )
            for label, stream in [
                ("输入/计算日志", view["input_events"]),
                ("模拟作业事件", view["operation_events"]),
            ]:
                st.caption(f"{label} · 已观察 {len(stream)} 条；独立来源序号不能相互替代。")
                shown = stream if limit == "全部" else stream[-limit:]
                _table(
                    [
                        {
                            "来源序号": e["sequence"],
                            "类型": e["kind"],
                            "保存事实时刻": e.get("recorded_at", e.get("at")),
                        }
                        for e in shown
                    ],
                    "尚无该来源事件。",
                )
        with tabs[4]:
            _table(
                [
                    {
                        "事件ID": e["event_id"],
                        "类型": e["kind"],
                        "计划到场": e["planned_at"],
                        "原因": e["reason"],
                    }
                    for e in view["missed_inputs"]
                ],
                "该前缀未记录错过输入。无异常记录不等于物理安全已验证。",
            )
    except CalendarHistoryError as exc:
        st.error(str(exc))
        st.info("已阻断此实时历史查询；不显示实时终态缓存，也不自动换到S01或其他版本。")
