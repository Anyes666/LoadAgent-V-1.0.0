"""Thin candidate plan input, durable task status and read-only replay UI."""

import base64
from datetime import datetime, timedelta, timezone
import json
import uuid

import streamlit as st
from src.loadagent.presentation.calendar_console import api

LABELS = {
    "READY": "待开始",
    "COMPUTING": "计算中",
    "FINALIZING": "归档与校验中",
    "REPLAY_READY": "可回放",
    "FAILED": "失败",
    "CANCELLED": "已取消",
    "INTERRUPTED": "已中断",
}


def failure_explanation(row):
    reason = row.get("error_reason") or ""
    code = row.get("error_code") or ""
    metrics = row.get("worker_metrics") or {}
    if "rss" in reason or code == "MEMORY_BUDGET":
        text = "计算内存超过1GiB预算，本次没有发布归档。"
    elif (
        "compute_time" in reason
        or "fixed_performance_budget" in reason
        or code == "PERFORMANCE_BUDGET"
    ):
        text = "计算或归档阶段超过固定耗时预算，本次没有发布归档。"
    elif "源历史终点" in reason:
        text = "归档中的源历史没有保存到观察终点，完整性校验未通过。"
    elif "64MiB" in reason:
        text = "完整归档超过64MiB预算，回放已阻断。"
    elif row["status"] == "CANCELLED":
        text = "本次已取消，没有发布完整归档。"
    elif row["status"] == "INTERRUPTED":
        text = "工作进程中断，没有发布完整归档。"
    else:
        text = "本次计算或归档失败，没有发布完整结果。"
    if metrics.get("worker_os_peak_rss_bytes"):
        text += f" 实测峰值内存{metrics['worker_os_peak_rss_bytes'] / 1024**2:.1f}MiB。"
    if metrics.get("last_business_at"):
        text += " 最后业务时刻：" + metrics["last_business_at"] + "。"
    phase = metrics.get("phase")
    text += (
        " 失败阶段："
        + ({"COMPUTING": "计算", "FINALIZING": "归档与校验"}.get(phase, "旧记录未保存阶段"))
        + "。"
    )
    if metrics.get("elapsed_seconds") is not None:
        text += f" 已耗时{metrics['elapsed_seconds']:.2f}秒；计算预算180秒，归档预算5秒。"
    return text


def _clear_preview():
    for key in ("precompute_preview", "precompute_active_job", "precompute_request_key"):
        st.session_state.pop(key, None)


def _switch_to_small_example():
    _clear_preview()
    st.session_state["precompute_generate_mode"] = "小样例（1车）"


def _restore_saved_input(preview):
    _clear_preview()
    st.session_state["precompute_preview"] = preview
    st.session_state["precompute_request_key"] = uuid.uuid4().hex
    st.session_state["precompute_source"] = "导入计划"
    st.session_state["precompute_page"] = "新建计划"
    st.session_state.pop("precompute_version_label", None)
    st.query_params.pop("precompute_job", None)


@st.fragment(run_every="1s")
def _status(job_id):
    try:
        row = api("/precompute/jobs/" + job_id)
        st.markdown("**运行状态：" + LABELS[row["status"]] + "**")
        if row["status"] in {"COMPUTING", "FINALIZING"}:
            st.progress(row["progress"], text="按业务时间计算；网页关闭不会删除任务")
            if st.button("取消本次计算", key="cancel-" + job_id):
                api("/precompute/jobs/" + job_id, {"action": "cancel"})
                st.rerun(scope="fragment")
        if row["status"] in {"FAILED", "CANCELLED", "INTERRUPTED"}:
            st.warning(failure_explanation(row))
            st.caption(
                "错误代码："
                + str(row.get("error_code") or "未记录")
                + "；原始原因："
                + str(row.get("error_reason") or "未记录")
            )
            st.caption("不自动续算。可重新核对原输入，新建一个独立版本。")
        if row["status"] == "REPLAY_READY":
            if st.button("查看60×回放", key="open-" + job_id, type="primary"):
                st.query_params["precompute_job"] = job_id
                st.session_state["precompute_page"] = "已有运行"
                st.rerun()
    except ValueError as exc:
        st.error(str(exc))


def _input():
    source = st.radio(
        "计划来源",
        ["导入计划", "生成模拟计划"],
        horizontal=True,
        on_change=_clear_preview,
        key="precompute_source",
    )
    if source == "导入计划":
        file = st.file_uploader(
            "上传JSON或Excel计划",
            type=["json", "xlsx"],
            key="precompute_file",
            on_change=_clear_preview,
        )
        if st.button("校验计划", disabled=file is None):
            try:
                if file.size > 4 * 1024 * 1024:
                    raise ValueError("输入文件超过4MiB，未上传")
                preview = api(
                    "/precompute/parse",
                    {"base64": base64.b64encode(file.getvalue()).decode(), "filename": file.name},
                    timeout=30,
                )
                preview.update(input_origin="import", name=file.name, seed=None)
                st.session_state["precompute_preview"] = preview
                st.session_state["precompute_request_key"] = uuid.uuid4().hex
            except ValueError as exc:
                st.error(str(exc))
        st.caption(
            "输入文件最大4MiB（平台显示的200MB不是本系统业务上限）。原CAL计划最多8票、128件、2车、2条线路；企业整批仿真按独立合同校验，最多68,115票、110万已知件、648小时，参数须与声明的模拟版本一致。"
        )
    else:
        generation_mode = st.radio(
            "生成模式",
            ["企业历史参考", "企业整批仿真", "小样例（1车）"],
            horizontal=True,
            key="precompute_generate_mode",
            on_change=_clear_preview,
            format_func=lambda mode: (
                "企业历史参考（仅需求预览）" if mode == "企业历史参考" else mode
            ),
        )
        if generation_mode == "企业历史参考":
            st.info(
                "当前模式生成企业需求预览。需要运行完整需求的模拟计算，请选择“企业整批仿真”并核对模拟参数；功能演示可选择“小样例（1车）”。"
            )
        reference_kind, whole = "typical", False
        if generation_mode in {"企业历史参考", "企业整批仿真"}:
            options = ["典型完整窗口", "历史峰值日（24小时）"]
            if generation_mode == "企业整批仿真":
                options.append("全部参考（27天）")
            choice = st.selectbox(
                "历史窗口", options, key="precompute_reference_kind", on_change=_clear_preview
            )
            whole = choice == "全部参考（27天）"
            reference_kind = "peak_day" if choice.startswith("历史峰值") else "typical"
        if generation_mode == "企业整批仿真":
            st.info(
                "保留所选完整窗口的全部订单和已知件数，使用明确模拟的统一箱规、车池和装卸参数。全量选择覆盖27天；缺件数订单隔离保留。"
            )
        col1, col2 = st.columns(2)
        start = col1.text_input(
            "计划开始（北京时间）",
            value=(
                datetime.now().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            ).isoformat()
            + "+08:00",
            key="precompute_generate_start",
            on_change=_clear_preview,
        )
        if whole:
            duration = 648.0
            col2.metric("完整参考时长（小时）", 648)
        else:
            duration = col2.number_input(
                "计划时长（小时）",
                min_value=0.5,
                max_value=None,
                value=24.0,
                step=0.5,
                key="precompute_generate_duration",
                on_change=_clear_preview,
                help="完整窗口；资源预算仍适用。",
            )
        seed, load, depart = 11, 30.0, 30.0
        if generation_mode == "小样例（1车）":
            with st.expander("复现参数与作业时长"):
                seed = st.number_input(
                    "随机种子",
                    min_value=0,
                    max_value=4294967295,
                    value=11,
                    key="precompute_generate_seed",
                    on_change=_clear_preview,
                )
                load = st.number_input(
                    "每件装车秒数（仿真假设）",
                    min_value=1.0,
                    max_value=3600.0,
                    value=30.0,
                    key="precompute_generate_load",
                    on_change=_clear_preview,
                )
                depart = st.number_input(
                    "发车准备秒数（仿真假设）",
                    min_value=1.0,
                    max_value=3600.0,
                    value=30.0,
                    key="precompute_generate_departure",
                    on_change=_clear_preview,
                )
        elif generation_mode == "企业整批仿真":
            st.caption(
                "采用版本化统一包装仿真参数；不抽样、不按比例缩货。生成后可核对参数并开始计算。"
            )
        else:
            st.caption("历史窗口按固定规则选择，不随机缩放；作业参数待车池和包装资料补齐后核对。")
        generate_label = "生成企业需求预览" if generation_mode == "企业历史参考" else "生成并校验"
        if st.button(generate_label, type="primary"):
            try:
                mode = {
                    "企业历史参考": "enterprise_history",
                    "企业整批仿真": "enterprise_simulation",
                    "小样例（1车）": "small_example",
                }[generation_mode]
                body = {
                    "start": start,
                    "duration_hours": duration,
                    "seed": seed,
                    "mode": mode,
                    "reference_kind": "all_reference" if whole else reference_kind,
                }
                if generation_mode == "小样例（1车）":
                    body["operations"] = {"load_seconds": load, "departure_seconds": depart}
                preview = api("/precompute/generate", body, timeout=30)
                preview.update(
                    input_origin="generate",
                    name="企业整批仿真" if generation_mode == "企业整批仿真" else "模拟计划",
                    seed=seed,
                )
                st.session_state["precompute_preview"] = preview
                st.session_state["precompute_request_key"] = uuid.uuid4().hex
            except ValueError as exc:
                st.error(str(exc))
        st.caption(
            "企业模式按完整历史窗口逐票生成；时长和开始时刻参与窗口选择，覆盖不足明确阻断。小样例保持1车，仅用于功能验证。"
        )
    preview = st.session_state.get("precompute_preview")
    if not preview:
        return
    if preview.get("restored_from_job"):
        st.info(
            "已读取历史任务原输入："
            + preview["restored_from_job"]
            + "。请重新核对并确认；开始计算会新建版本，旧记录保持不变。"
        )
    if preview.get("warnings"):
        st.info(preview["warnings"][0])
    if (
        isinstance(preview.get("plan"), dict)
        and preview["plan"].get("contract_version") == "loadagent-enterprise-simulation-plan-v1"
    ):
        from src.loadagent.presentation.enterprise_simulation_console import render_input

        render_input(preview, api, _status)
        return
    if preview.get("demand"):
        st.divider()
        st.subheader("核对企业需求预览")
        summary = preview["summary"]
        cols = st.columns(4)
        cols[0].metric("订单票数", summary["orders"])
        cols[1].metric("已知企业物理件数", summary["physical_pieces"])
        cols[2].metric("模拟装卸单元", "待确认")
        cols[3].metric("可用车辆", "待确认")
        st.warning("需求生成完成；配载计算尚未开放：" + "；".join(preview["blocked_reasons"]))
        blocked, example = st.columns(2)
        blocked.button(
            "开始计算",
            disabled=True,
            key="precompute_enterprise_blocked_start",
            help="这份企业需求尚无可执行配载计划；请先补齐车池、包装与装卸转换输入，并通过企业规模验收。",
        )
        example.button("切换到可运行小样例（1车）", on_click=_switch_to_small_example)
        st.caption(
            "切换后保留开始时间和时长，需要重新生成并核对样例。小样例使用单独的模拟数据，不会运行、缩放或替换这批企业需求。"
        )
        demand = preview["demand"]
        st.caption("观察区间：" + preview["start"] + " — " + preview["end"])
        st.caption("历史参考：" + demand["historical_start"] + " — " + demand["historical_end"])
        st.caption(
            "件数缺失："
            + str(summary["missing_quantity_orders"])
            + "票；匿名网点组："
            + str(summary["routes"])
            + "组。省份汇总不代替实际网点线路。"
        )
        st.dataframe(preview["hourly"], hide_index=True, width="stretch")
        with st.expander("省份分布与逐票需求"):
            st.dataframe(preview["provinces"], hide_index=True, width="stretch")
            st.dataframe(demand["orders"], hide_index=True, width="stretch")
        for warning in preview["warnings"][1:]:
            st.caption(warning)
        return
    plan = preview["plan"]
    orders = [e for e in plan["events"] if e["kind"] == "ORDER_ARRIVAL"]
    st.divider()
    st.subheader("核对计划")
    cols = st.columns(3)
    cols[0].metric("订单", len(orders))
    cols[1].metric("货物件数", sum(e["payload"]["quantity"] for e in orders))
    cols[2].metric(
        "车辆", sum(e["payload"]["count"] for e in plan["events"] if e["kind"] == "VEHICLE_ARRIVAL")
    )
    st.caption(
        "输入到场区间："
        + min(e["at"] for e in plan["events"])
        + " — "
        + max(e["at"] for e in plan["events"])
    )
    name = st.text_input(
        "运行版本名称", value=preview["name"], max_chars=80, key="precompute_version_label"
    )
    start = preview["start"]
    suggested = (
        preview.get("end") or (datetime.fromisoformat(start) + timedelta(minutes=90)).isoformat()
    )
    end = st.text_input(
        "观察结束（北京时间，可跨日，无固定时长上限）",
        value=suggested,
        key="precompute_observation_end_" + st.session_state["precompute_request_key"],
    )
    st.caption("输入区间和观察区间独立；终点可以有余货或在装任务，不无限计算到清空。")
    with st.expander("计划明细与参数"):
        st.dataframe(
            [
                {"类型": e["kind"], "编号": e["event_id"], "线路": e["lane"], "到场": e["at"]}
                for e in plan["events"]
            ],
            hide_index=True,
            width="stretch",
        )
        st.json(plan.get("operations", {}))
        for warning in preview.get("warnings", []):
            st.caption(warning)
        if plan.get("generation"):
            st.json(plan["generation"])
    confirmed = st.checkbox(
        "已核对观察结束时间及仿真假设",
        key="precompute_confirm_" + st.session_state["precompute_request_key"],
    )
    if st.button("开始计算", type="primary", disabled=not confirmed):
        try:
            row = api(
                "/precompute/jobs",
                {
                    "plan": plan,
                    "start": start,
                    "end": end,
                    "request_key": st.session_state["precompute_request_key"],
                    "version_label": name,
                    "input_origin": preview["input_origin"],
                    "seed": preview["seed"],
                },
            )
            st.session_state["precompute_active_job"] = row["job_id"]
            if row["status"] == "READY":
                api("/precompute/jobs/" + row["job_id"], {"action": "start"})
        except ValueError as exc:
            st.error(str(exc))
    active = st.session_state.get("precompute_active_job")
    if active:
        _status(active)


@st.cache_data(max_entries=2, show_spinner=False)
def _archive(job_id, fingerprint):
    from src.loadagent.presentation.calendar_console import BASE

    packet = api("/precompute/jobs/" + job_id + "/replay?mode=index", timeout=30)
    packet["segment_url"] = BASE + "/precompute/jobs/" + job_id + "/replay"
    return packet


def _history():
    try:
        rows = api("/precompute/jobs")
    except ValueError as exc:
        st.error(str(exc))
        return
    if not rows:
        st.info("暂无计划推演。先导入或生成一份计划。")
        return
    ready = sum(row["status"] == "REPLAY_READY" for row in rows)
    failed = sum(row["status"] == "FAILED" for row in rows)
    st.caption(
        f"已保存{len(rows)}个仿真任务：{ready}个可回放，{failed}个失败。失败和中断记录保留，不等于有完整回放。"
    )
    with st.expander("历史记录如何保存"):
        st.write(
            "点击开始计算后，后台先保存原输入和任务登记；计算在独立进程执行。完整结果通过归档校验后才显示“可回放”。"
        )
        st.write(
            "记录保存在本机候选的 state/precompute：jobs.sqlite3 是任务目录，inputs 保存原输入，archives 保存已发布回放，work 保存计算过程与诊断。关闭网页后仍保留；重启后台不自动续算未完成任务。"
        )
        st.caption(
            "业务日期取观察开始日期；运行版本名称由创建时填写，同名任务使用独立ID区分。回放读取当时保存的事实，不重新计算。历史名称包含“企业参考”也不能证明是企业全量，请核对实际输入规模。"
        )
    requested = st.query_params.get("precompute_job")
    if requested and not any(r["job_id"] == requested for r in rows):
        st.error("链接指定的计划推演运行不存在或不属于本系统；未自动换成其他归档。")
        return
    chosen = next((r for r in rows if r["job_id"] == requested), None)
    dates = sorted({r["business_date"] for r in rows}, reverse=True)
    day = st.selectbox(
        "业务日期",
        dates,
        index=dates.index(chosen["business_date"]) if chosen else 0,
        key="precompute_history_date",
    )
    versions = [r for r in rows if r["business_date"] == day]
    ids = [r["job_id"] for r in versions]
    identity = st.selectbox(
        "运行版本",
        ids,
        index=ids.index(requested) if requested in ids else 0,
        format_func=lambda k: next(
            r["version_label"] + " · " + LABELS[r["status"]] + " · " + r["run_id"][-6:]
            for r in versions
            if r["job_id"] == k
        ),
        key="precompute_history_version_" + day,
    )
    row = next(r for r in versions if r["job_id"] == identity)
    st.caption("运行ID：" + row["run_id"] + "；任务ID：" + identity)
    if row.get("created_at"):
        created = datetime.fromisoformat(row["created_at"]).astimezone(timezone(timedelta(hours=8)))
        st.caption("保存时间（北京时间）：" + created.isoformat())
    if row.get("observation_start") and row.get("observation_end"):
        st.caption("保存的观察区间：" + row["observation_start"] + " — " + row["observation_end"])
    original = None
    try:
        original = api("/precompute/jobs/" + identity + "/input")
        summary = original["summary"]
        st.caption(
            f"实际输入：{summary['orders']}票，{summary['physical_cargo_units']}个模拟装卸单元，{summary['physical_vehicles']}车，{summary['lanes']}条线路。此规模来自原输入，不能仅按版本名称判断为企业全量。"
        )
        if row["status"] in {"REPLAY_READY", "FAILED", "CANCELLED", "INTERRUPTED"}:
            st.button(
                "用原输入新建版本",
                key="restore-" + identity,
                on_click=_restore_saved_input,
                args=(original,),
            )
    except (ValueError, KeyError, TypeError) as exc:
        st.warning("历史原输入读取失败：" + str(exc) + "。未更换成其他输入。")
    # The selected archive is durable URL context, including a fresh browser refresh.
    if st.query_params.get("precompute_job") != identity:
        st.query_params["precompute_job"] = identity
    from src.loadagent.presentation.precompute_report_console import render_reports

    render_reports(row, api)
    if row["status"] != "REPLAY_READY":
        _status(identity)
        if row["status"] == "READY" and st.button("开始这份已保存计划"):
            try:
                api("/precompute/jobs/" + identity, {"action": "start"})
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
        return
    enterprise = (
        isinstance(original, dict)
        and isinstance(original.get("plan"), dict)
        and original["plan"].get("contract_version") == "loadagent-enterprise-simulation-plan-v1"
    )
    if enterprise or original is None:
        try:
            index = api("/precompute/jobs/" + identity + "/replay?mode=index", timeout=30)
            if index.get("contract") == "loadagent-enterprise-simulation-replay-v1":
                from src.loadagent.presentation.enterprise_simulation_console import render_replay

                render_replay(identity, row, api, index)
                return
        except ValueError as error:
            st.error("回放已阻断：" + str(error))
            return
    st.caption("只读归档 · 北京时间 · 默认60× · 不重新计算")
    try:
        from src.loadagent.presentation.loading_viewer_component import (
            render_completed_replay_artifact,
        )

        with st.spinner("正在校验并载入已保存回放…"):
            packet = _archive(identity, row["artifact_fingerprint"])
            result = render_completed_replay_artifact(
                packet,
                key="precompute-viewer-" + identity,
                agent_answer=st.session_state.get("precompute_agent_answer:" + identity),
                on_agent_request_change=lambda: None,
            )
        request = getattr(result, "agent_request", None)
        if request and request.get("token") != st.session_state.get(
            "precompute_agent_token:" + identity
        ):
            st.session_state["precompute_agent_token:" + identity] = request["token"]
            try:
                body = {k: v for k, v in request.items() if k != "token"}
                body["artifact_fingerprint"] = row["artifact_fingerprint"]
                st.session_state["precompute_agent_answer:" + identity] = api(
                    "/precompute/jobs/" + identity + "/agent", body, timeout=60
                )
            except ValueError as exc:
                st.session_state["precompute_agent_answer:" + identity] = {"error": str(exc)}
            st.rerun()
    except (ValueError, RuntimeError) as exc:
        st.error("回放已阻断：" + str(exc))


def render_precompute_console():
    st.title("计划推演")
    st.caption("先计算完整观察区间，再随时打开历史回放；不下发设备指令。")
    default = "已有运行" if st.query_params.get("precompute_job") else "新建计划"
    index = None if "precompute_page" in st.session_state else (0 if default == "新建计划" else 1)
    choice = st.radio(
        "推演工作区", ["新建计划", "已有运行"], horizontal=True, key="precompute_page", index=index
    )
    _input() if choice == "新建计划" else _history()
