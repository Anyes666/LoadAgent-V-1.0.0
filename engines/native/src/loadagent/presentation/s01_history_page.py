"""Local read-only S01 history page, independent of the live calendar context."""

from __future__ import annotations

from datetime import datetime
import streamlit as st

from src.loadagent.application.s01_history import (
    compare_runs,
    final_view,
    replay_prefix,
    sequence_at,
    stamp,
)
from src.loadagent.infrastructure.persistence.s01_history import (
    HistoryArchiveError,
    S01HistoryRepository,
    default_index_path,
)

STATE_LABELS = {
    "NOT_ARRIVED": "未到场",
    "WAITING": "等待配载",
    "INPUT_PENDING": "待补数据",
    "TERMINAL_EXCEPTION": "不可拆票超容量",
    "AVAILABLE": "可用",
    "RESERVED": "已预留",
    "LOADING": "模拟装车中",
    "DEPARTED": "已模拟离场",
}
REASONS = {
    "NO_AVAILABLE_VEHICLE": "无可用车辆",
    "DISPATCH_TRIGGER_NOT_MET": "尚未达到配载触发条件",
    "WORKCELL_QUEUE_AT_STOP": "截止时仍排队",
    "SERVICE_NOT_FINISHED_AT_STOP": "截止时作业未完成",
    "INDIVISIBLE_ORDER_OVER_CAPACITY": "不可拆票超过单车容量",
    "INPUT_FIELDS_PENDING": "输入字段待补",
}
KINDS = {
    "RUN_STARTED": "运行开始",
    "RUN_STOPPED": "观察结束",
    "ORDER_STATE": "订单状态更新",
    "VEHICLE_STATE": "车辆状态更新",
    "TASK_COMMITTED": "配载任务建立",
    "TASK_STARTED": "模拟装车开始",
    "TASK_DEPARTED": "模拟任务离场",
    "DEADLINE_EXCEEDED": "订单超过截止",
}


def _params(**changes):
    updated = {**st.query_params.to_dict(), **{k: str(v) for k, v in changes.items()}}
    if updated != st.query_params.to_dict():
        st.query_params.from_dict(updated)


def _clear_selection_filters():
    for key in (
        "s01_seek_date",
        "s01_seek_time",
        "s01_seek_second",
        "s01_seek_error",
        "s01_order_states",
        "s01_order_search",
        "s01_pair_roles",
    ):
        st.session_state.pop(key, None)


def _date_changed(run_ids_by_date):
    selected = st.session_state["s01_history_date"]
    _params(history_date=selected, history_run=run_ids_by_date[selected][0], history_seq=0)
    st.session_state.pop("s01_history_seq", None)
    _clear_selection_filters()


def _run_changed():
    _params(history_run=st.session_state["s01_history_run"], history_seq=0)
    st.session_state.pop("s01_history_seq", None)
    _clear_selection_filters()


def _mode_changed():
    _params(history_view=st.session_state["s01_history_mode"])


def _seq_changed():
    _params(history_seq=int(st.session_state["s01_history_seq"]))


def _seek(run):
    try:
        selected = datetime.combine(
            st.session_state["s01_seek_date"],
            st.session_state["s01_seek_time"].replace(
                second=int(st.session_state["s01_seek_second"])
            ),
            tzinfo=stamp(run.config["clock"]["start"]).tzinfo,
        )
        seq = sequence_at(run, selected.isoformat())
        st.session_state["s01_history_seq"] = seq
        _params(history_seq=seq)
        st.session_state.pop("s01_seek_error", None)
    except HistoryArchiveError as exc:
        st.session_state["s01_seek_error"] = str(exc)


def _table(rows, empty):
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    else:
        st.info(empty)


def _detail_tables(view):
    order_tab, vehicle_tab, task_tab, event_tab = st.tabs(
        ["订单明细", "车辆记录", "模拟装车任务", "已观察事件"]
    )
    with order_tab:
        selected = st.multiselect(
            "订单状态筛选（留空显示全部）",
            list(STATE_LABELS),
            format_func=lambda v: STATE_LABELS[v],
            key="s01_order_states",
        )
        needle = st.text_input("筛选匿名订单ID", key="s01_order_search").strip()
        rows = []
        for r in view["orders"]:
            if selected and r["state"] not in selected or needle and needle not in r["order_id"]:
                continue
            rows.append(
                {
                    "订单ID": r["order_id"],
                    "目的地ID": r["destination_id"],
                    "状态": STATE_LABELS[r["state"]],
                    "候选": r["candidate"],
                    "件数": r["quantity"],
                    "重量kg": r["weight_kg"],
                    "体积m³": r["volume_m3"],
                    "到货时刻": r["arrival_at"],
                    "截止时刻": r["deadline_at"],
                    "任务ID": r["task_id"],
                    "已观察装车开始": r["loading_at"],
                    "已观察模拟离场": r["departed_at"],
                    "配载等待或当前暴露_分钟": r["waiting_minutes"],
                    "已超期": r["overdue"],
                    "观察结束截尾": r["right_censored"],
                    "已知原因": REASONS.get(r["unfinished_reason"], r["unfinished_reason"]),
                }
            )
        st.caption(
            f"当前已观察订单 {len(view['orders'])} 票 · 筛选显示 {len(rows)} 票；筛选不改变总数。"
        )
        _table(rows, "所选事件前缀尚未观察到订单，或筛选没有匹配结果。")
    with vehicle_tab:
        _table(
            [
                {
                    "车辆ID": v["vehicle_id"],
                    "状态": STATE_LABELS[v["state"]],
                    "到场时刻": v["arrival_at"],
                    "任务ID": v["task_id"],
                    "已观察装车开始": v["loading_at"],
                    "已观察模拟离场": v["departed_at"],
                }
                for v in view["vehicles"]
            ],
            "所选事件前缀尚未观察到车辆。",
        )
    with task_tab:
        _table(
            [
                {
                    "任务ID": t["task_id"],
                    "车辆ID": t["vehicle_id"],
                    "状态": STATE_LABELS[t["state"]],
                    "目的地ID": t["destination_id"],
                    "订单数": len(t["order_ids"]),
                    "匿名订单ID": ", ".join(t["order_ids"]),
                    "配载承诺时刻": t["committed_at"],
                    "已观察装车开始": t["loading_at"],
                    "计划离场_不是已离场": t["scheduled_departure_at"],
                    "已观察模拟离场": t["departed_at"],
                    "工位": t["workcell_id"],
                    "标量重量kg": t["weight_kg"],
                    "标量体积m³": t["volume_m3"],
                    "几何": "未验证",
                    "经济": "未评估",
                }
                for t in view["tasks"]
            ],
            "所选事件前缀尚未建立配载任务。",
        )
    with event_tab:
        limit = st.selectbox("已观察事件显示范围", [100, 500, "全部"], key="s01_event_limit")
        events = view["events"] if limit == "全部" else view["events"][-limit:]
        st.caption(
            f"已观察事件 {len(view['events'])} 条 · 当前显示 {len(events)} 条；不展示前缀之后的事件。"
        )
        _table(
            [
                {
                    "事件序号": e["seq"],
                    "业务时刻": e["at"],
                    "类型": KINDS[e["kind"]],
                    "实体ID": e["entity_id"],
                }
                for e in events
            ],
            "尚未观察到事件。",
        )


def render_s01_history():
    st.title("运行历史")
    st.warning(
        "仅本地仿真 · 历史订单输入 · 虚拟车队与合成作业时长 · 几何未验证 · 经济未评估。不是现场执行或发车批准。"
    )
    try:
        runs = S01HistoryRepository(default_index_path()).load_runs()
        dates = sorted({d for r in runs for d in r.business_dates})
        requested_date = st.query_params.get("history_date", dates[0])
        if requested_date not in dates:
            raise HistoryArchiveError("链接指定业务日期不存在，未自动切换日期。")
        by_date = {d: [r.run_id for r in runs if d in r.business_dates] for d in dates}
        ids = by_date[requested_date]
        requested_run = st.query_params.get("history_run", ids[0])
        if requested_run not in ids:
            raise HistoryArchiveError("链接指定运行不属于所选业务日期，未自动切换版本。")
        mode = st.query_params.get("history_view", "final")
        if mode not in ("final", "replay"):
            raise HistoryArchiveError("链接指定历史查看模式无效。")
        seq_text = st.query_params.get("history_seq", "0")
        try:
            seq = int(seq_text)
        except ValueError as exc:
            raise HistoryArchiveError("链接中的事件序号不是整数。") from exc
        run = next(r for r in runs if r.run_id == requested_run)
        if not 0 <= seq <= len(run.events):
            raise HistoryArchiveError("链接中的事件序号超出所选版本范围，未套用其他版本。")
        _params(
            history_date=requested_date,
            history_run=requested_run,
            history_view=mode,
            history_seq=seq,
        )
        st.session_state["s01_history_date"] = requested_date
        st.session_state["s01_history_run"] = requested_run
        st.session_state["s01_history_mode"] = mode
        c1, c2 = st.columns([1, 2])
        c1.selectbox(
            "业务日期（订单到达日）",
            dates,
            key="s01_history_date",
            on_change=_date_changed,
            args=(by_date,),
        )
        labels = {r.run_id: r.label for r in runs}
        c2.selectbox(
            "运行版本",
            ids,
            format_func=lambda key: f"{labels[key]} · {key}",
            key="s01_history_run",
            on_change=_run_changed,
        )
        st.radio(
            "查看方式",
            ["final", "replay"],
            format_func=lambda v: "完整终态与对照" if v == "final" else "事件前缀回看",
            key="s01_history_mode",
            horizontal=True,
            on_change=_mode_changed,
        )
        with st.expander("档案与查询范围", expanded=False):
            st.caption(
                f"当前档案 {run.run_id} · 指纹 {run.fingerprint[:16]} · 业务日期 {requested_date}（不是实验生成日期）。"
            )
            st.caption(
                "敏感衍生数据只读查询，不上传、不调用LLM、不写原档案；与实时运行及3D上下文独立。"
            )
        with st.expander("共同假设与观察窗口", expanded=False):
            fleet, op, clock = run.config["fleet"], run.config["operation"], run.config["clock"]
            st.write(f"观察窗口：{clock['start']} → {clock['stop']}（跨日尾部仍保留）。")
            st.write(
                f"虚拟车队：{fleet['count']}辆；每辆{fleet['payload_kg']}kg / {fleet['volume_m3']}m³；工位{op['workcells']}个。"
            )
            st.write(
                f"触发规则：占用阈值{run.config['technical_policy']['utilization_threshold']}，最长等待{run.config['technical_policy']['max_wait_hours']}小时。"
            )
            st.caption(
                "订单按所选到达日统计；车辆、任务和时间轴覆盖该运行。缺少尺寸时不生成3D坐标或设备指令。"
            )
        if mode == "replay":
            st.session_state["s01_history_seq"] = seq
            st.number_input(
                "回看事件序号（包含该事件，0为未观察事件）",
                min_value=0,
                max_value=len(run.events),
                step=1,
                key="s01_history_seq",
                on_change=_seq_changed,
            )
            observed = stamp(run.events[seq - 1]["at"] if seq else run.config["clock"]["start"])
            clock = run.config["clock"]
            c1, c2, c3 = st.columns([1, 1, 1])
            c1.date_input(
                "定位日期",
                value=observed.date(),
                min_value=stamp(clock["start"]).date(),
                max_value=stamp(clock["stop"]).date(),
                key="s01_seek_date",
            )
            c2.time_input(
                "定位时间（时分）",
                value=observed.time().replace(second=0, microsecond=0),
                step=60,
                key="s01_seek_time",
            )
            c2.number_input(
                "定位秒",
                min_value=0,
                max_value=59,
                value=observed.second,
                step=1,
                key="s01_seek_second",
            )
            c3.button("按时刻定位", on_click=_seek, args=(run,), key="s01_seek_button")
            st.caption(
                "按时刻定位包含该时刻全部已记录事件；按序号可以查看同一时刻的逐条状态更新。定位输入点击后才生效。"
            )
            if st.session_state.get("s01_seek_error"):
                st.error(st.session_state["s01_seek_error"])
            view = replay_prefix(run, seq, requested_date)
            st.subheader(f"事件前缀 {seq}/{len(run.events)} · 已观察至 {view['observed_at']}")
            st.caption(
                f"计划范围 {view['plan_scope']}票，不等于此刻已到货；未到货实体明细和未来终态均不展示。"
            )
        else:
            view = final_view(run, requested_date)
            st.subheader("完整观察终态")
        orders = view["orders"]
        candidate_n = sum(r["candidate"] for r in orders)
        departed = sum(r["state"] == "DEPARTED" for r in orders)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("完整订单范围" if mode == "final" else "已观察到货订单", len(orders))
        c2.metric("候选订单" if mode == "final" else "已到货候选", candidate_n)
        c3.metric("已模拟离场", departed)
        c4.metric("未离场候选" if mode == "final" else "当前未离场候选", candidate_n - departed)
        st.info(
            f"{'终态' if view['observation_complete'] else '当前前缀'}待补数据 {sum(not r['candidate'] for r in orders)}票；未离场候选和待补记录均保留。"
        )
        _detail_tables(view)
        if mode == "final":
            st.subheader("两版本同条件终态对照")
            comparison = compare_runs(runs[0], runs[1], requested_date)
            st.caption(
                f"共同条件逐项相同；同一{comparison['common_n']}票共同完成样本用于装车等待配对。未完成候选按共同观察截止截尾，不当作完成。"
            )
            _table(comparison["metrics"], "无可比较指标。")
            st.write("逐票配对结果：", comparison["role_counts"])
            roles = st.multiselect(
                "配对结果筛选（留空显示全部）",
                ["共同完成", "新增完成", "新增未完成", "共同未完成", "待补数据"],
                key="s01_pair_roles",
            )
            pairs = [r for r in comparison["pairs"] if not roles or r["配对结果"] in roles]
            st.caption(f"配对全范围 {len(comparison['pairs'])}票 · 当前筛选 {len(pairs)}票。")
            _table(pairs, "所选配对结果没有订单。")
            st.warning(
                "完成量、等待和利用率可能存在取舍；没有经济权重时不合成总分、不宣布统一优胜。虚拟车队结果不能证明人工、安全、利润或真实周转改善。"
            )
    except HistoryArchiveError as exc:
        st.error(str(exc))
        st.info("历史数据不可用时不会用实时运行或缓存的其他版本代替。请检查本地档案配置。")
