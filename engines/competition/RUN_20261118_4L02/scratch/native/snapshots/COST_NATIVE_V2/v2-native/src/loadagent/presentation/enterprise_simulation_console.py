"""Explicit whole-enterprise simulation input and bounded saved-prefix UI."""

from datetime import datetime, timedelta, timezone
import math
import time
from urllib.parse import urlencode

import streamlit as st

from src.loadagent.application.realtime.calendar_plan import timestamp
from src.loadagent.application.simulation.enterprise_simulation import PROFILE
from src.loadagent.domain.simulation_capacity import grid_position


def render_input(preview, api, status):
    plan, summary = preview["plan"], preview["summary"]
    st.divider()
    st.subheader("核对整批仿真")
    columns = st.columns(4)
    for col, label, value in zip(
        columns,
        ("完整窗口票数", "已知物理件 / 模拟箱", "模拟到场车辆", "缺件数隔离票数"),
        (
            summary["orders"],
            summary["physical_pieces"],
            summary["physical_vehicles"],
            summary["missing_quantity_orders"],
        ),
    ):
        col.metric(label, value)
    st.caption(
        "完整历史窗口平移："
        + plan["historical_start"]
        + " → 目标观察区间："
        + plan["start"]
        + " — "
        + plan["end"]
    )
    st.warning(
        "统一箱规容量与装卸仿真：每个已知物理件对应一个模拟箱。箱规、重量、车池和装卸速度均为模拟；不是企业实测配载、原异构3D算法或收益证明。缺件数订单保留并隔离。"
    )
    st.caption(
        "参考总范围为64,730票；源企业68,115票中缺扫描、窗口外和时间异常的订单不自动纳入此参考。"
    )
    with st.expander("本次模拟参数与输入身份"):
        st.json(plan["profile"])
        st.caption(
            "来源参考SHA256："
            + plan["reference_sha256"]
            + "；逐票规范内容SHA256："
            + plan["rows_sha256"]
        )
        st.write(
            "同线路先进先出；每线路1个装卸位。整数网格支持统一模拟箱的旋转和堆叠。达到80%容量或最早待配箱等待6小时后发起装车，终点允许保留余货和在装任务。"
        )
    name = st.text_input(
        "运行版本名称",
        value=preview.get("name", "企业整批仿真"),
        max_chars=80,
        key="precompute_version_label",
    )
    confirmed = st.checkbox(
        "已核对完整窗口及明确的模拟参数",
        key="enterprise_confirm_" + st.session_state["precompute_request_key"],
    )
    if st.button("开始计算", type="primary", disabled=not confirmed):
        try:
            row = api(
                "/precompute/jobs",
                {
                    "plan": plan,
                    "start": plan["start"],
                    "end": plan["end"],
                    "request_key": st.session_state["precompute_request_key"],
                    "version_label": name,
                    "input_origin": preview.get("input_origin", "generate"),
                    "seed": preview.get("seed", 11),
                },
                timeout=30,
            )
            st.session_state["precompute_active_job"] = row["job_id"]
            if row["status"] == "READY":
                api("/precompute/jobs/" + row["job_id"], {"action": "start"})
        except ValueError as error:
            st.error(str(error))
    if st.session_state.get("precompute_active_job"):
        status(st.session_state["precompute_active_job"])


def _jump(job, offset):
    st.session_state["enterprise_cursor_" + job] = offset
    st.session_state["enterprise_playing_" + job] = False


def _toggle_play(job):
    key = "enterprise_playing_" + job
    st.session_state[key] = not st.session_state.get(key, False)
    st.session_state["enterprise_play_base_" + job] = (
        st.session_state["enterprise_cursor_" + job],
        time.monotonic(),
    )


def _grid_model(detail, run_id):
    boxes = []
    dimensions = detail["grid"]["orientation_mm"]
    for allocation in detail["allocations"]:
        for local in range(allocation["quantity"]):
            cell = allocation["first_cell"] + local
            if cell >= detail["loaded_quantity"]:
                break
            position = detail["positions_mm"][cell]
            boxes.append(
                {
                    "cargo_id": allocation["order_id"]
                    + "/"
                    + str(allocation["first_piece"] + local + 1),
                    "order_id": allocation["order_id"],
                    "cargo_name": "统一模拟箱",
                    "weight_kg": 5,
                    "load_seq": cell + 1,
                    "unload_seq": 1,
                    **dict(zip(("x", "y", "z"), [v / 10 for v in position])),
                    **dict(zip(("dim_x", "dim_y", "dim_z"), [v / 10 for v in dimensions])),
                }
            )
    return {
        "valid": True,
        "trace_id": run_id,
        "unplaced_cargo_ids": [],
        "vehicles": [
            {
                "vehicle_id": detail["id"],
                "vehicle_type": "明确模拟车",
                "lane_name": detail["lane"],
                "inner_length_cm": 960,
                "inner_width_cm": 240,
                "inner_height_cm": 240,
                "max_weight_kg": 20000,
                "boxes": boxes,
            }
        ],
    }


def _warehouse_boxes(vehicle, grid):
    dimensions = grid["orientation_mm"]
    boxes = []
    for allocation in vehicle.get("allocations") or []:
        for local in range(allocation["quantity"]):
            cell = allocation["first_cell"] + local
            position = grid_position(cell, grid)
            boxes.append(
                {
                    "cargo_id": allocation["order_id"]
                    + "/"
                    + str(allocation["first_piece"] + local + 1),
                    "order_id": allocation["order_id"],
                    "cargo_name": "统一模拟箱",
                    "weight_kg": 5,
                    "load_seq": cell + 1,
                    "unload_seq": 1,
                    **dict(zip(("x", "y", "z"), [value / 10 for value in position])),
                    **dict(zip(("dim_x", "dim_y", "dim_z"), [value / 10 for value in dimensions])),
                }
            )
    return sorted(boxes, key=lambda box: box["load_seq"])


def _warehouse_model(warehouse, run_id):
    vehicles = []
    for vehicle in warehouse["vehicles"]:
        vehicles.append(
            {
                "vehicle_id": vehicle["id"],
                "vehicle_type": "明确模拟车",
                "lane_name": vehicle["lane_label"],
                "scene_role": "departed_vehicle" if vehicle["state"] == "DISPATCHED" else "vehicle",
                "vehicle_status": vehicle["state"],
                "inner_length_cm": 960,
                "inner_width_cm": 240,
                "inner_height_cm": 240,
                "max_weight_kg": 20000,
                "boxes": _warehouse_boxes(vehicle, warehouse["grid"]),
            }
        )
    if not vehicles:
        vehicles.append(
            {
                "vehicle_id": "REF/WAREHOUSE",
                "vehicle_type": "空闲仓库参考位",
                "lane_name": "",
                "scene_role": "empty_bay",
                "vehicle_status": "REFERENCE_ONLY",
                "inner_length_cm": 960,
                "inner_width_cm": 240,
                "inner_height_cm": 240,
                "max_weight_kg": 0,
                "boxes": [],
            }
        )
    return {"valid": True, "trace_id": run_id, "unplaced_cargo_ids": [], "vehicles": vehicles}


def _warehouse_live_scene(warehouse, observation, run_id):
    orders = [
        {"order_id": row["id"], "lane": row["lane_label"], "quantity": row["quantity"]}
        for row in warehouse["orders"]
    ]
    vehicles = []
    for vehicle in warehouse["vehicles"]:
        boxes = _warehouse_boxes(vehicle, warehouse["grid"])
        loaded = vehicle["loaded_quantity"]
        active = None
        if vehicle["state"] == "LOADING" and loaded < len(boxes):
            start = datetime.fromtimestamp(vehicle["start"], timezone(timedelta(hours=8)))
            started = start + timedelta(seconds=loaded * PROFILE["load_seconds"])
            active = {
                "cargo_id": boxes[loaded]["cargo_id"],
                "load_seq": boxes[loaded]["load_seq"],
                "started_at": started.isoformat(),
                "ends_at": (started + timedelta(seconds=PROFILE["load_seconds"])).isoformat(),
            }
        vehicles.append(
            {
                "vehicle_id": vehicle["id"],
                "state": vehicle["state"],
                "arrived_at": vehicle["arrived_at_text"],
                "departed_at": vehicle.get("departed_at_text"),
                "loaded_cargo_ids": [box["cargo_id"] for box in boxes[:loaded]],
                "active_load": active,
            }
        )
    return {
        "contract_version": "loadagent-live-yard-v2",
        "run_id": run_id,
        "presentation_mode": "SAVED_REPLAY",
        "lane_catalog": warehouse["lane_catalog"],
        "observed_at": observation["at_text"],
        "execution_scope": "SIMULATION",
        "orders": orders,
        "vehicles": vehicles,
        "events": [],
    }


def _warehouse_dashboard(warehouse, observation):
    labels = list(dict.fromkeys(row["lane_label"] for row in warehouse["orders"]))
    return {
        "enabled": True,
        "scene_only": True,
        "mode": "AUTOMATIC_SIMULATION",
        "clock": {
            "day": 1,
            "minute_of_day": 0,
            "running": False,
            "role": "FOLLOWER",
            "speed_multiplier": 1,
        },
        "orders": [
            {
                "order_id": row["id"],
                "destination": row["lane_label"],
                "quantity": row["quantity"],
                "pending_quantity": row["quantity"],
                "status": "READY",
            }
            for row in warehouse["orders"]
        ],
        "routes": [
            {"route_id": label, "name": label + "专线", "destinations": [label], "status": "ACTIVE"}
            for label in labels
        ],
        "status_text": "只读整仓回放 · 车辆状态、装载箱和叉车由保存的模拟事实驱动",
        "risk_count": 0,
        "task_count": 0,
        "simulated_dispatch_count": observation["departed"],
    }


def render_replay(job, row, api, index):
    # Timer registration changes on a full run; paused replays do no background work.
    interval = "1s" if st.session_state.get("enterprise_playing_" + job) else None
    st.fragment(run_every=interval)(_render_replay)(job, row, api, index)


def _render_replay(job, row, api, index):
    lower, upper = timestamp(index["start"]), timestamp(index["end"])
    maximum = int((upper - lower).total_seconds())
    key, playing_key = "enterprise_cursor_" + job, "enterprise_playing_" + job
    if key not in st.session_state:
        saved = st.query_params.get("enterprise_at")
        try:
            offset = int((timestamp(saved) - lower).total_seconds()) if saved else 0
        except ValueError:
            offset = 0
        st.session_state[key] = min(maximum, max(0, offset))
    if st.session_state.get(playing_key):
        base, stamp = st.session_state["enterprise_play_base_" + job]
        st.session_state[key] = min(maximum, base + int((time.monotonic() - stamp) * 60))
        if st.session_state[key] == maximum:
            st.session_state[playing_key] = False
            st.rerun()
    controls = st.columns(3)
    playing = st.session_state.get(playing_key, False)
    changed = controls[0].button(
        "暂停" if playing else "播放 · 60×",
        key="enterprise_play_" + job,
        on_click=_toggle_play,
        args=(job,),
    )
    changed |= controls[1].button(
        "回到起点", key="enterprise_home_" + job, on_click=_jump, args=(job, 0)
    )
    changed |= controls[2].button(
        "跳到终点", key="enterprise_end_" + job, on_click=_jump, args=(job, maximum)
    )
    if changed:
        st.rerun()
    # While playing, frontend echoes of programmatic progress are not manual seeks.
    st.slider(
        "整批回放进度（秒）",
        min_value=0,
        max_value=maximum,
        key=key,
        disabled=playing,
        help="播放时先暂停，再拖动到指定时点。",
    )
    at = (lower + timedelta(seconds=st.session_state[key])).isoformat()
    st.query_params["enterprise_at"] = at
    base = "/precompute/jobs/" + job + "/replay?"
    try:
        lanes = ["全部线路", *index["lane_catalog"]]
        lane = st.selectbox("筛选模拟线路", lanes, key="enterprise_lane_" + job)
        page_key = "enterprise_page_" + job
        page = st.session_state.get(page_key, 0)
        params = {"at": at, "page": page}
        if lane != "全部线路":
            params["lane"] = lane
        packet = api(base + urlencode(params), timeout=30)
        if packet["run_id"] != row["run_id"]:
            raise ValueError("企业回放运行身份不一致")
        observation = packet["observation"]
        st.markdown("**保存的业务时刻：" + observation["at_text"] + "**")
        st.caption(
            "只读整批容量/装卸仿真 · 使用已保存事实 · 1物理件=1模拟箱 · 不重算、不代表现场放行"
        )
        cols = st.columns(5)
        for col, label, field in zip(
            cols,
            ("累计到场件数", "待配", "在装未完成", "已装未离场", "已离场"),
            ("arrived", "pending", "loading", "loaded", "departed"),
        ):
            col.metric(label, observation[field])
        st.caption(
            f"累计到场{observation['arrived_orders']}票；件数未知隔离{observation['quarantined_orders']}票；观察点{observation['seq']}/{index['observations']}。"
        )
        st.subheader("3D整仓回放")
        warehouse_key = "enterprise_warehouse_" + job
        identity = (observation["seq"], lane)
        cached = st.session_state.get(warehouse_key)
        warehouse_packet = cached["packet"] if cached and cached["identity"] == identity else None
        if warehouse_packet is None:
            warehouse_params = {"at": at, "warehouse": "1"}
            if lane != "全部线路":
                warehouse_params["lane"] = lane
            warehouse_packet = api(base + urlencode(warehouse_params), timeout=60)
            if warehouse_packet["run_id"] != row["run_id"]:
                raise ValueError("整仓回放运行身份不一致")
            st.session_state[warehouse_key] = {"identity": identity, "packet": warehouse_packet}
        warehouse = warehouse_packet.get("warehouse")
        if not warehouse:
            raise ValueError("整仓回放数据不可用")
        from src.loadagent.presentation.loading_viewer_component import render_loading_viewer

        if not warehouse["vehicles"]:
            st.info(
                "当前筛选和回放时刻没有已到场车辆，显示空仓库；播放或拖动进度可观察后续到货和车辆。"
            )
        st.caption(
            f"整仓视图：{len(warehouse['vehicles'])}辆累计到场车辆；车辆分页只影响明细。仓库、月台和车位为示意布局，保留原模拟线路编号。"
        )
        render_loading_viewer(
            _warehouse_model(warehouse, row["run_id"]),
            vehicle_id=None,
            include_all_vehicles=True,
            dashboard=_warehouse_dashboard(warehouse, observation),
            live_scene=_warehouse_live_scene(warehouse, observation, row["run_id"]),
            key="enterprise_warehouse_grid_" + job,
        )
        with st.expander("线路与车辆明细"):
            st.number_input(
                "车辆页（每页100辆，从0开始）",
                min_value=0,
                max_value=max(0, math.ceil(index["summary"]["physical_vehicles"] / 100) - 1),
                step=1,
                key=page_key,
            )
            ids = [v["id"] for v in packet["vehicles"]]
            automatic = "自动跟随装载车辆"
            vehicle_key = "enterprise_vehicle_" + job
            options = [automatic, *ids]
            if st.session_state.get(vehicle_key) not in options:
                st.session_state[vehicle_key] = automatic
            selected = st.selectbox(
                "查看该时点单车模拟装载", options, key=vehicle_key, disabled=not ids
            )
            vehicle = None
            if ids:
                if selected == automatic:
                    candidates = [
                        v for v in packet["vehicles"] if v["loaded_quantity"] > 0
                    ] or packet["vehicles"]
                    priority = {"LOADING": 0, "LOADED": 1, "DISPATCHED": 2, "AVAILABLE": 3}
                    vehicle = min(candidates, key=lambda v: priority.get(v["state"], 4))["id"]
                else:
                    vehicle = selected
            else:
                st.info("当前筛选和车辆页没有已到场车辆，请调整线路、车辆页或回放进度。")
            detail = None
            if vehicle:
                vehicle_packet = api(
                    base + urlencode({"at": at, "vehicle_id": vehicle}), timeout=30
                )
                detail = vehicle_packet["vehicle_detail"]
                if vehicle_packet["run_id"] != row["run_id"] or detail["id"] != vehicle:
                    raise ValueError("单车3D回放身份不一致")
                st.caption(
                    f"车辆：{vehicle}；此车已装{detail['loaded_quantity']}个模拟箱。坐标由声明的整数网格确定，仅展示该车当前前缀。"
                )
                if detail["loaded_quantity"] == 0:
                    st.info(
                        "此车在当前保存时刻尚未装入模拟箱，3D显示空车；拖动进度或播放后可查看后续装载。"
                    )
                elif (
                    next(v for v in packet["vehicles"] if v["id"] == vehicle)["state"]
                    == "DISPATCHED"
                ):
                    st.caption("该车已离场，展示离场前已装载的保存结果。")
            st.dataframe(packet["routes"], hide_index=True, width="stretch")
            st.caption(
                f"所选线路到场车辆共{packet['vehicle_total']}辆，本页{len(packet['vehicles'])}辆；模拟到场不等于已装车或已发车。"
            )
            st.dataframe(packet["vehicles"], hide_index=True, width="stretch")
            if detail:
                st.caption("所选车辆的订单分配")
                st.dataframe(detail["allocations"], hide_index=True, width="stretch")
        if packet["quarantined"]:
            with st.expander("件数未知订单（隔离保留）"):
                st.dataframe(packet["quarantined"], hide_index=True, width="stretch")
        with st.expander("模拟参数与验证范围"):
            st.json(index["profile"])
            st.caption(
                "统一箱整数网格容量模型；不等同原异构货物求解器、真实包装几何、企业实际车池或经济收益验证。"
            )
    except (ValueError, KeyError, TypeError) as error:
        st.session_state[playing_key] = False
        st.error("整批回放已阻断：" + str(error))
