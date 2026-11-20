"""Simple calendar sender UI. All scheduling/solving remains in the independent backend."""

from __future__ import annotations

import base64
from hashlib import sha256
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlencode

import streamlit as st

BASE = os.environ.get("LOADAGENT_CALENDAR_URL", "http://127.0.0.1:8512")


def api(path, body=None, *, timeout=10, view=None):
    if view is not None:
        if body is not None:
            raise ValueError("read_view_requires_get")
        path += ("&" if "?" in path else "?") + urlencode({"view": view})
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as exc:
        message = exc.read().decode("utf-8", errors="replace")
        raise ValueError(message) from exc
    except (URLError, TimeoutError) as exc:
        raise ValueError(
            "无法连接日历发射服务。请双击“启动实时计划发射系统.bat”，并保留启动窗口。"
        ) from exc


def _rows(snapshot):
    meanings = {
        "PENDING": "待发送",
        "QUEUED": "已接收/计算中",
        "SENT": "计算完成",
        "MISSED": "已错过（不补发）",
    }
    return [
        {
            "事件编号": row["event_id"],
            "类型": "货物到场" if row["kind"] == "ORDER_ARRIVAL" else "车辆到场",
            "专线": row["lane"],
            "计划原始日期时间": row["original_at"],
            "执行时刻（北京时间）": row["at"],
            "状态": meanings.get(row["status"], row["status"]),
            "实际接收时间": row.get("accepted_at") or "—",
            "延迟秒": row.get("late_by_seconds"),
            "说明": row.get("reason", ""),
        }
        for row in snapshot["rows"]
    ]


def _clear_plan_preview():
    for key in ("calendar_preview", "calendar_preview_hash", "calendar_preview_error"):
        st.session_state.pop(key, None)
    st.session_state["calendar_ack"] = False


@st.fragment(run_every="1s")
def _server_clock():
    try:
        st.caption(
            "后台当前北京时间："
            + api("/healthz")["server_now"]
            + " · 点击生成时固定为该时刻之后5分钟"
        )
    except ValueError as exc:
        st.error(str(exc))


def _reset_timing_ack():
    st.session_state["calendar_ack"] = False


def _timing_controls(settings, key):
    from src.loadagent.application.realtime.calendar_operations import operation_settings
    from src.loadagent.application.realtime.loading_time_policy import (
        MODE,
        ASSUMPTION,
        DEFAULT_SECONDS,
        TIERS,
        rule_table,
    )

    with st.expander("仿真装车与发车时长（现实秒，不是播放倍速）"):
        st.caption(ASSUMPTION)
        choices = ["按尺寸和重量分档", "固定每件秒数（兼容旧计划）"]
        mode = st.radio(
            "装车计时方式",
            choices,
            index=0 if settings.get("timing_mode") == MODE else 1,
            key=key + "_mode",
            on_change=_reset_timing_ack,
        )
        selected = {"departure_seconds": settings["departure_seconds"]}
        if mode == choices[0]:
            seconds = list(settings.get("tier_seconds", DEFAULT_SECONDS))
            columns = st.columns(4)
            for i, (code, label, *_limits) in enumerate(TIERS):
                seconds[i] = columns[i % 4].number_input(
                    f"{code} {label}（秒/件）",
                    min_value=1.0,
                    max_value=3600.0,
                    value=float(seconds[i]),
                    key=key + "_" + code,
                    on_change=_reset_timing_ack,
                )
            selected.update(timing_mode=MODE, tier_seconds=seconds)
            st.caption(
                "从T1起依次检查：最长边、实际几何体积和单重三项必须同时不超限；取首个满足档。"
            )
            # Markdown keeps the three existing preview grids and their roles unchanged.
            table = rule_table({"tier_seconds": list(DEFAULT_SECONDS)})
            st.markdown(
                "|档位|最长边≤m|体积≤m³|单重≤kg|默认秒/件|\n|---|---:|---:|---:|---:|\n"
                + "\n".join(
                    f"|{r['档位']} {r['类别']}|{r['最长边上限m']}|{r['体积上限m³']}|{r['单重上限kg']}|{r['每件秒数']:g}|"
                    for r in table
                )
            )
            st.caption(
                "上表列默认值；实际运行采用上方输入的秒数，并保存到计划。数据缺失使用最慢档并标注；超出3m/8m³/3000kg示例范围需另行评估设备，不因设为120秒就视为可作业。"
            )
        else:
            selected["load_seconds"] = st.number_input(
                "每件货物装车耗时（秒）",
                min_value=1.0,
                max_value=3600.0,
                value=float(settings["load_seconds"]),
                key="calendar_load_seconds_" + key,
                on_change=_reset_timing_ack,
            )
        selected["departure_seconds"] = st.number_input(
            "装完后等待发车（秒）",
            min_value=1.0,
            max_value=3600.0,
            value=float(settings["departure_seconds"]),
            key="calendar_departure_seconds_" + key,
            on_change=_reset_timing_ack,
        )
        selected["layout_refinement_enabled"] = st.checkbox(
            "新方案前壁对齐（几何候选，完整规则复检）",
            value=bool(settings.get("layout_refinement_enabled", False)),
            key="calendar_layout_refinement_" + key,
            on_change=_reset_timing_ack,
            help="只影响本次新建运行，旧运行、已分配或在装任务不移动。整体平移不提高装载率，规则通过不代表轴荷、固定措施或机械可达性已验证。",
        )
        selected["rolling_matching_enabled"] = st.checkbox(
            "开装前滚动换配（仿真，新运行默认关闭）",
            value=bool(settings.get("rolling_matching_enabled", False)),
            key="calendar_rolling_matching_" + key,
            disabled=bool(os.environ.get("LOADAGENT_CANDIDATE_ROOT")),
            on_change=_reset_timing_ack,
            help="每线路保留一份未扣资源的单车候选；到货/到车及分钟扫描重评，工位空闲才提交。已释放和在装任务不回退；企业费用未知阻断。",
        )
        try:
            return operation_settings(selected)
        except ValueError as exc:
            st.error(str(exc))
            return None


def _render_generation_controls():
    from src.loadagent.application.realtime.calendar_generation import scale_estimate
    from src.loadagent.application.realtime.calendar_plan import MAX_EVENTS
    import math

    st.subheader("模拟演示")
    _server_clock()
    with st.container(key="plan_configuration"):
        with st.container(key="plan_parameters"):
            st.markdown("**计划规模**")
            left, right = st.columns(2)
            hours = left.number_input(
                "模拟时长（小时）",
                min_value=0.5,
                max_value=4.0 if os.environ.get("LOADAGENT_CANDIDATE_ROOT") else 720.0,
                value=1.0 if os.environ.get("LOADAGENT_CANDIDATE_ROOT") else 24.0,
                step=0.5,
                key="calendar_generate_hours",
            )
            maximum = (
                math.floor(24 / hours)
                if os.environ.get("LOADAGENT_CANDIDATE_ROOT")
                else math.floor((MAX_EVENTS // 5) * 24 / hours)
            )
            daily = right.number_input(
                "日均到场车辆（辆）",
                min_value=1,
                max_value=maximum,
                value=1 if os.environ.get("LOADAGENT_CANDIDATE_ROOT") else min(50, maximum),
                step=1,
                key="calendar_generate_daily_" + str(hours),
            )
            try:
                estimate = scale_estimate(hours, daily)
            except ValueError as exc:
                st.error(str(exc))
                return
            c1, c2, c3 = st.columns(3)
            c1.metric("预计车辆", estimate["vehicles"])
            c2.metric(
                "预计货物件数范围", f"{estimate['cargo_pieces_min']}–{estimate['cargo_pieces_max']}"
            )
            c3.metric("预计到场事件", estimate["events"])
            with st.expander("生成规则与假设", expanded=False):
                st.caption(
                    "装车演示优先 · 企业仅参考日内时间代理 · 合成轻重货配套，不是实际到场预测"
                )
                st.caption(
                    "每辆车4组货物订单＋1个车辆事件；默认按尺寸和重量5–120秒/件。超过工位或文件容量会明确拒绝，不截断计划。"
                )
        with st.container(key="plan_options"):
            st.markdown("**作业设置与生成**")
            from src.loadagent.application.realtime.calendar_operations import operation_settings

            generation_settings = _timing_controls(
                operation_settings({"timing_mode": "size_weight_v1"}), "generate"
            )
            with st.expander("复现实验设置"):
                fixed = st.checkbox("使用固定随机种子", key="calendar_fixed_seed")
                seed = st.number_input(
                    "随机种子",
                    min_value=0,
                    max_value=4294967295,
                    value=17,
                    step=1,
                    disabled=not fixed,
                    key="calendar_generate_seed",
                )
            if st.button(
                "生成并预览",
                key="calendar_generate",
                type="primary",
                width="stretch",
                disabled=generation_settings is None,
            ):
                _clear_plan_preview()
                try:
                    body = {
                        "duration_hours": hours,
                        "vehicles_per_day": daily,
                        "operations": generation_settings,
                    }
                    if fixed:
                        body["seed"] = seed
                    with st.spinner("生成配套到场计划，不会启动发射…"):
                        preview = api("/calendar/generate", body, timeout=60)
                    encoded = json.dumps(
                        preview["plan"], ensure_ascii=False, sort_keys=True
                    ).encode("utf-8")
                    st.session_state["calendar_preview"] = preview
                    st.session_state["calendar_preview_hash"] = sha256(encoded).hexdigest()
                except ValueError as exc:
                    st.session_state["calendar_preview_error"] = (
                        "生成失败，未创建或替换运行；若后台为旧版请重启后台：" + str(exc)
                    )


def _render_plan_preview(preview, digest, *, unified=False):
    from src.loadagent.application.realtime.calendar_operations import operation_settings
    from src.loadagent.domain.density_classification import classify_order_density

    plan = preview["plan"]
    st.subheader("核对计划（不会自动调整日期）")
    metadata = plan.get("generation")
    if metadata:
        st.info(
            f"固定到场窗口：{metadata.get('window_start')} → {metadata.get('window_end')}；预计收尾：{metadata.get('estimated_finish')}（不是实际承诺）"
        )
        # Only known general explanations are folded; new warnings stay visible.
        general_warnings = {
            "SIMULATION_ONLY：装车演示优先的合成计划，不是企业真实订单、到场预测或算法普遍收益证明。",
            "企业仅提供运单开单时间、配载创建时间的日内代理规律，不是实际进场时间；首批和夜间补充为人工演示安排。",
            "每车4种明显不同尺寸，包含紧凑件、普通箱、高箱及扁平/扁长件；按兼容包装组合生成，不是任意随机来货的普适性证明。",
            "货物规则尺寸、平整承压包装和可堆叠属性均为明确的仿真假设，不是现场安全证据。",
            "沿用现有仿真计价，不设置直接运费、不强制发车；实际装载率、等待与能否发车以原S1和BlockSpace结果为准。",
        }
        with st.expander("生成来源与假设", expanded=False):
            st.caption(
                f"生成版本：{metadata.get('generator_version')} · 种子：{metadata.get('seed')} · 统计摘要：{metadata.get('profile_sha256')}"
            )
            for warning in preview.get("warnings", []):
                if isinstance(warning, str) and warning in general_warnings:
                    st.caption(warning)
            st.caption(
                "此生成标记由文件声明，不是企业真实性认证。刷新不会改期；过期请明确重新生成。"
            )
        for warning in preview.get("warnings", []):
            if not (isinstance(warning, str) and warning in general_warnings):
                st.caption(warning)
    if plan.get("business_policy"):
        st.info(
            "V2业务契约：临沂起点、真实目的网点、入库后48小时、逐车运费减车费3000元门槛；低收益时效例外留痕。"
        )
    else:
        st.warning(
            "旧版演示计划：未启用本次48小时/3000元业务契约。请下载V2模板并填写已确认金额后导入；旧生成器不会自动变成企业收益模型。"
        )
    events = plan["events"]
    orders = [e for e in events if e["kind"] == "ORDER_ARRIVAL"]
    vehicles = [e for e in events if e["kind"] == "VEHICLE_ARRIVAL"]
    c1, c2, c3 = st.columns(3)
    c1.metric("计划车辆", sum(e["payload"]["count"] for e in vehicles))
    c2.metric("计划货物件数", sum(e["payload"]["quantity"] for e in orders))
    c3.metric("计划事件", len(events))
    if orders:
        from src.loadagent.application.realtime.cargo_generation_profiles import mix_summary

        diversity = mix_summary([e["payload"] for e in orders])
        with st.expander("合成货物分布", expanded=False):
            st.caption(
                f"计划尺寸种类：{diversity['dimension_variants']}；"
                f"单件体积范围：{diversity['min_piece_volume_m3']:.3f}～{diversity['max_piece_volume_m3']:.3f} m³；"
                f"最大/最小单件体积：{diversity['piece_volume_ratio']:.1f}倍。"
                "多样合成配套不代表任意真实来货都能获得同样装载率。"
            )
    st.dataframe(
        [
            {
                "事件": e["event_id"],
                "专线": e["lane"],
                "原始日期时间": e["original_at"],
                "北京时间": e["at"],
                "输入类型": e["kind"],
            }
            for e in events
        ],
        hide_index=True,
        width="stretch",
        height=max(72, min(260, 35 * (len(events) + 1) + 3)),
    )
    settings = operation_settings(plan.get("operations"))
    selected_settings = _timing_controls(settings, digest)
    if selected_settings is None:
        return
    from src.loadagent.application.realtime.loading_time_policy import estimate_loading_time

    with st.expander("货物明细（抛货 / 重货）", expanded=True):
        st.dataframe(
            [
                {
                    "货物ID": e["payload"]["order_id"],
                    "名称": e["payload"].get("cargo_name", ""),
                    "到场时间": e["at"],
                    "专线": e["lane"],
                    "分类": classify_order_density(e["payload"]).label,
                    "仿真装车秒/件": estimate_loading_time(e["payload"], selected_settings)[
                        "duration_seconds"
                    ],
                    "仿真装车档位": estimate_loading_time(e["payload"], selected_settings)["tier"],
                    "件数": e["payload"]["quantity"],
                    "长m": e["payload"]["unit_length_m"],
                    "宽m": e["payload"]["unit_width_m"],
                    "高m": e["payload"]["unit_height_m"],
                    "单重kg": e["payload"]["unit_weight_kg"],
                    "总体积m³": round(e["payload"]["quantity"] * e["payload"]["unit_volume_m3"], 4),
                    "总重量kg": round(e["payload"]["quantity"] * e["payload"]["unit_weight_kg"], 3),
                }
                for e in orders
            ],
            hide_index=True,
            width="stretch",
            height=max(72, min(260, 35 * (len(orders) + 1) + 3)),
        )
    with st.expander("车辆明细", expanded=True):
        st.dataframe(
            [
                {
                    "车辆ID": e["payload"]["vehicle_id"],
                    "到场时间": e["at"],
                    "专线": e["lane"],
                    "车型": e["payload"]["vehicle_type_id"],
                    "数量": e["payload"]["count"],
                }
                for e in vehicles
            ],
            hide_index=True,
            width="stretch",
            height=max(72, min(200, 35 * (len(vehicles) + 1) + 3)),
        )
    st.warning(
        "过去日期的历史计划不会在今天重放。开启或恢复时已经过期的项会标为错过；只有未来的原定时刻会发送。"
    )
    acknowledged = st.checkbox(
        "我已核对日期；允许将过期项标为错过，不补发、不改期", key="calendar_ack"
    )
    if metadata and selected_settings != metadata.get("operations_basis"):
        st.warning("作业时长已改变：原预计收尾和工位排程估计已失效，实际排队与装车结果以后端为准。")
    selected_plan = {**plan, "operations": selected_settings}
    st.download_button(
        "下载当前预览 JSON",
        json.dumps(
            selected_plan, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8"),
        file_name="模拟到场计划-" + digest[:12] + ".json",
        mime="application/json",
        key="calendar_preview_download",
    )
    new_version = st.checkbox("创建独立运行版本（相同计划也另开一次）", key="calendar_new_version")
    version_label = st.text_input("版本备注（选填）", max_chars=80, key="calendar_version_label")
    request_id = None
    if new_version:
        from uuid import uuid4

        creation_signature = sha256(
            json.dumps(
                {"plan": selected_plan, "label": version_label.strip()},
                sort_keys=True,
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
        if st.session_state.get("calendar_creation_signature") != creation_signature:
            st.session_state["calendar_creation_signature"] = creation_signature
            st.session_state["calendar_creation_request"] = uuid4().hex
        if st.button("准备另一独立版本（不发送、不载入）", key="calendar_rotate_request"):
            st.session_state["calendar_creation_request"] = uuid4().hex
        request_id = st.session_state["calendar_creation_request"]
        with st.expander("独立版本与重试说明", expanded=False):
            st.caption(
                "当前页面重跑和接口失败重试会复用创建请求；浏览器完整刷新后可按运行ID查询原版本。需要再开独立实验时先明确准备另一版本，不改计划到场时间。"
            )
    if st.button("载入计划（先不发送）", type="primary", disabled=not acknowledged):
        try:
            saved = api(
                "/calendar/runs",
                {
                    "plan": selected_plan,
                    "acknowledge_past": acknowledged,
                    "new_version": new_version,
                    "request_id": request_id,
                    "version_label": version_label.strip(),
                },
                timeout=60,
            )
            st.session_state["calendar_selected"] = saved["run_id"]
            if unified:
                st.session_state["workbench_run_id"] = saved["run_id"]
                st.query_params["calendar_run_id"] = saved["run_id"]
                st.session_state["workbench_vehicle_id"] = None
                st.query_params.pop("calendar_vehicle_id", None)
                # Explicit load may select the new run; generation alone never does.
                for key in ("workbench_evidence", "workbench_explanation", "workbench_export"):
                    st.session_state.pop(key, None)
                st.rerun()
            st.success("计划已载入。点击下方“开启发射”后，将按原始日期时间发送。")
        except ValueError as exc:
            st.error(str(exc))


def render_sender(*, unified=False):
    st.title("计划导入")
    st.caption("按原定日期发送 · 北京时间 · 不改期、不加速 · 仅仿真")
    with st.container(key="plan_workflow"):
        st.markdown("**01 生成或导入**　 →　 **02 核对完整日期时间**　 →　 **03 载入并开启发射**")
        st.caption("网页关闭后后台仍发送；关闭后台、电脑睡眠或暂停期间错过的项不会补发。")
    try:
        health = api("/healthz")
        if health["service"] != "loadagent-calendar":
            st.error("连接到错误的后台服务，未发送任何计划。")
            return
        with urlopen(BASE + "/calendar/template.xlsx", timeout=10) as response:
            template = response.read()
    except (ValueError, URLError) as exc:
        st.error(str(exc))
        return
    source = st.radio(
        "计划来源",
        ["生成模拟计划", "导入已有计划"],
        horizontal=True,
        key="calendar_plan_source",
        on_change=_clear_plan_preview,
        format_func=lambda value: "模拟演示" if value == "生成模拟计划" else "导入计划",
    )
    if source == "生成模拟计划":
        _render_generation_controls()
    else:
        st.download_button(
            "下载 Excel 实时计划模板",
            template,
            file_name="实时到场计划模板.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        st.caption(
            "当前下载为V2：填写真实入库/车辆可用时间、实际目的网点、整票运费和含司机油费高速的整车费。未知/模拟金额不能通过3000元门槛；截止默认入库+48h。旧版生成计划仍为演示口径。"
        )
        uploaded = st.file_uploader("导入到场计划", type=["xlsx", "json"], key="calendar_upload")
        if uploaded:
            digest = sha256(uploaded.getvalue()).hexdigest()
            if st.session_state.get("calendar_preview_hash") != digest:
                _clear_plan_preview()
                try:
                    st.session_state["calendar_preview"] = api(
                        "/calendar/parse",
                        {
                            "filename": uploaded.name,
                            "base64": base64.b64encode(uploaded.getvalue()).decode("ascii"),
                        },
                        timeout=60,
                    )
                    st.session_state["calendar_preview_hash"] = digest
                except ValueError as exc:
                    st.session_state["calendar_preview_error"] = "计划未接收：" + str(exc)
        elif st.session_state.get("calendar_preview"):
            _clear_plan_preview()
    if st.session_state.get("calendar_preview_error"):
        st.error(st.session_state["calendar_preview_error"])
    if st.session_state.get("calendar_preview"):
        _render_plan_preview(
            st.session_state["calendar_preview"],
            st.session_state["calendar_preview_hash"],
            unified=unified,
        )
    _sender_monitor(unified=unified)


def _send_control(run_id, action):
    # Execute as a widget callback before page navigation/rerun can skip the monitor body.
    try:
        api("/calendar/runs/" + run_id, {"action": action})
        st.session_state.pop("calendar_control_error", None)
    except ValueError as exc:
        st.session_state["calendar_control_error"] = f"运行 {run_id} 的 {action} 未确认：{exc}"


@st.fragment(run_every="1s")
def _sender_monitor(*, unified=False):
    try:
        response = api("/calendar/runs")
        if response["failures"]:
            st.error("部分历史运行恢复失败，已停止自动发送：" + str(response["failures"]))
        ids = [r["run_id"] for r in response["runs"]]
        if not ids:
            st.caption("尚未载入计划")
            return
        selected = st.session_state.get("calendar_selected")
        if unified:
            run_id = st.session_state.get("workbench_run_id")
            if run_id not in ids:
                st.info("请在顶部选择当前运行，或载入新计划。")
                return
        else:
            run_id = st.selectbox(
                "当前计划",
                ids,
                index=ids.index(selected) if selected in ids else 0,
                key="calendar_monitor_run",
            )
        snapshot = api("/calendar/runs/" + run_id, view="sender")
        st.caption("服务器当前真实时间：" + snapshot["server_now"])
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("发射状态", snapshot["status"])
        c2.metric("待发送", sum(r["status"] == "PENDING" for r in snapshot["rows"]))
        c3.metric("已接收", sum(r["status"] in {"QUEUED", "SENT"} for r in snapshot["rows"]))
        c4.metric("已错过", sum(r["status"] == "MISSED" for r in snapshot["rows"]))
        st.caption(snapshot["reason"])
        if unified and snapshot.get("history"):
            from urllib.parse import urlencode

            history = snapshot["history"]
            st.link_button(
                "查看此运行的数据库历史",
                "/history?"
                + urlencode(
                    {
                        "history_source": "calendar",
                        "history_date": history["business_dates"][0],
                        "history_run": run_id,
                        "history_view": "latest",
                    }
                ),
            )
        left, middle, right = st.columns(3)
        left.button(
            "开启 / 恢复发射",
            disabled=snapshot["status"] in {"RUNNING", "ERROR"},
            use_container_width=True,
            on_click=_send_control,
            args=(run_id, "start"),
        )
        middle.button(
            "暂停发射",
            disabled=snapshot["status"] != "RUNNING",
            use_container_width=True,
            on_click=_send_control,
            args=(run_id, "pause"),
        )
        if st.session_state.get("calendar_control_error"):
            st.error(st.session_state["calendar_control_error"])
        if not unified:
            right.link_button(
                "打开现有 3D 实时接收",
                "http://127.0.0.1:8503/?surface=calendar&calendar_run_id=" + run_id,
                use_container_width=True,
            )
        st.dataframe(_rows(snapshot), hide_index=True, width="stretch")
        with st.expander("发送机制与审计", expanded=False):
            st.caption(
                "通常每 250 ms 检查一次日期时刻；早于计划时间绝不发送。迟到超过 2 秒标为错过，实际误差如实记录。计算在独立队列中，不阻塞到场发射。"
            )
    except ValueError as exc:
        st.error(str(exc))


def render_calendar_view():
    st.caption("实时接收 · 沿用现有 3D 界面 · 配载坐标仅来自已接收输入的后端计算")
    try:
        ids = [row["run_id"] for row in api("/calendar/runs")["runs"]]
        if not ids:
            st.info("请先在计划发射窗口载入计划。")
            return
        requested = st.query_params.get("calendar_run_id")
        selected = st.selectbox(
            "实时计划", ids, index=ids.index(requested) if requested in ids else 0
        )
        _render_live(selected)
    except ValueError as exc:
        st.error(str(exc))


@st.fragment(run_every="1s")
def _render_live(run_id, vehicle_id=None, *, shared_context=False):
    from src.loadagent.presentation.loading_viewer_component import render_loading_viewer

    try:
        snapshot = api("/calendar/runs/" + run_id, view="scene")
        st.caption(
            f"真实时间：{snapshot['server_now']} · {snapshot['status']} · {snapshot['reason']}"
        )
        if snapshot.get("business_facts"):
            from src.loadagent.presentation.calendar_business_view import render_business_panel

            render_business_panel(snapshot["business_facts"], vehicle_id=vehicle_id)
        rolling = snapshot.get("rolling_matching")
        if rolling:
            with st.expander("候选方案（未释放）", expanded=False):
                st.caption(
                    "预留不扣货、不占车；仅工位可开装时释放。已释放/在装不自动换配，设备指令写回为0。"
                )
                st.dataframe(
                    [
                        {
                            "线路": lane,
                            "版本": head["version"],
                            "状态": head["status"],
                            "预留车辆": (head.get("proposal") or {}).get(
                                "physical_vehicle_id", "—"
                            ),
                            "候选件数": len((head.get("proposal") or {}).get("records", [])),
                            "候选车型数": head.get("candidate_count", 0),
                        }
                        for lane, head in rolling["lanes"].items()
                    ],
                    hide_index=True,
                    width="stretch",
                )
                st.caption("近期预留变化；完整坐标与校验证据按需展开，预留不计入装车完成量。")
                st.dataframe(
                    [
                        {
                            "时间": event["at"],
                            "事件": event["kind"],
                            "线路": event["lane"],
                            "版本": event["head"]["version"],
                            "车辆": (
                                event["head"].get("proposal") or event.get("release") or {}
                            ).get("physical_vehicle_id", "—"),
                            "原因": event["head"].get("reason", "释放并提交仿真装车"),
                        }
                        for event in rolling["events"][-5:]
                    ],
                    hide_index=True,
                    width="stretch",
                )
                with st.expander("完整预留审计（按需展开）"):
                    st.json(rolling["events"][-5:])
        tail = snapshot.get("fixed_tail_shadow")
        if tail:
            with st.expander("研究建议（不执行）"):
                st.caption(
                    "整份已释放布局保持不变，仅尝试追加一件到车尾地面区；机械路径、固定措施及收益未验证，不可下发。"
                )
                for lane, observation in tail.items():
                    stale = (
                        observation["source_operation_revision"]
                        != snapshot["operations"]["revision"]
                    )
                    st.caption(
                        f"{lane} · {observation['observed_at']} · "
                        + ("旧观察，需下一触发重评" if stale else "当前保存观察")
                    )
                    if not observation.get("vehicles"):
                        st.caption("当前没有在装车辆，或影子评估已明确阻断。")
                    for item in observation.get("vehicles", []):
                        candidate = item.get("candidate") or {}
                        st.write(
                            {
                                "车辆": item["vehicle_id"],
                                "状态": item["status"],
                                "固定执行件数": len(item.get("fixed_execution_cargo_ids", [])),
                                "建议追加": candidate.get("added_cargo_id", "无"),
                                "新增体积m³": candidate.get("added_volume_m3", 0),
                                "说明": item.get("reason"),
                            }
                        )
                    with st.expander("影子坐标与规则证据 · " + lane):
                        st.json(observation)
        # Keep the viewer payload unchanged between backend state changes, so orbit controls survive polling.
        key = "calendar_projection_" + run_id
        cached = st.session_state.get(key)
        if (
            not cached
            or cached["seq"] != snapshot["seq"]
            or cached.get("operation_revision") != snapshot["operations"]["revision"]
        ):
            cached = api("/calendar/runs/" + run_id + "/projection")
            st.session_state[key] = cached
        columns = st.columns(2)
        columns[0].metric(
            "待配订单", sum(s["pool"]["pending_orders"] for s in snapshot["sessions"].values())
        )
        columns[1].metric(
            "待配件数", sum(s["pool"]["pending_pieces"] for s in snapshot["sessions"].values())
        )
        viewer_result = render_loading_viewer(
            cached["model"],
            vehicle_id=vehicle_id,
            include_all_vehicles=True,
            dashboard=cached["dashboard"],
            live_scene=cached["live_scene"],
            agent_answer=st.session_state.get("loading_agent_answer:" + run_id),
            on_agent_request_change=lambda: None,
            key="calendar_existing_viewer_" + run_id,
            on_vehicle_selected_change=(lambda: None) if shared_context else None,
        )
        request = getattr(viewer_result, "agent_request", None)
        if request and request.get("token") != st.session_state.get(
            "loading_agent_token:" + run_id
        ):
            st.session_state["loading_agent_token:" + run_id] = request["token"]
            try:
                body = {k: v for k, v in request.items() if k not in {"token", "temporal_scope"}}
                st.session_state["loading_agent_answer:" + run_id] = api(
                    "/calendar/runs/" + run_id + "/agent", body, timeout=60
                )
            except ValueError as exc:
                st.session_state["loading_agent_answer:" + run_id] = {"error": str(exc)}
            st.rerun(scope="fragment")

        selected_vehicle = getattr(viewer_result, "vehicle_selected", None)
        if (
            shared_context
            and selected_vehicle
            and selected_vehicle != st.session_state.get("workbench_vehicle_id")
        ):
            if selected_vehicle in {v["vehicle_id"] for v in snapshot["operations"]["vehicles"]}:
                st.session_state["workbench_vehicle_id"] = selected_vehicle
                st.rerun()
        st.caption(
            "箱体坐标来自 BlockSpace/规则后检；事件与叉车由后端按现实秒推进。均为仿真作业，不是现场装车或发车批准。"
        )
        with st.expander("后端决策与阻断原因"):
            audit_columns = st.columns(2)
            audit_columns[0].metric(
                "已计算批次", sum(len(s["dispatches"]) for s in snapshot["sessions"].values())
            )
            audit_columns[1].metric("外部写回", 0)
            st.json(
                {
                    lane: {
                        "matching_status": s["matching_status"],
                        "latest_decisions": s["decision_log"][-10:],
                    }
                    for lane, s in snapshot["sessions"].items()
                }
            )
    except (ValueError, KeyError) as exc:
        st.error("实时数据未能加载，未生成替代坐标：" + str(exc))
