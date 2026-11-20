"""Read-only business tables from ONE frozen calendar evidence response."""

from collections import Counter
from datetime import datetime

from src.loadagent.application.realtime.calendar_evidence import verify_evidence

EVENT_NAMES = {
    "CARGO_ARRIVED": "货物到场",
    "VEHICLE_ARRIVED": "车辆到场",
    "PLAN_ASSIGNED": "已分配配载方案",
    "LOADING_STARTED": "开始装车",
    "CARGO_LOADED": "货物装车完成",
    "LOADING_COMPLETED": "整车装载完成",
    "VEHICLE_DEPARTED": "车辆出发",
    "LOADING_RESUMED": "恢复装车",
    "DEPARTURE_RESUMED": "恢复发车等待",
}
STATES = {
    "WAITING": "等待配载",
    "QUEUED": "等待装车",
    "LOADING": "正在装车",
    "LOADED": "装好待发",
    "DISPATCHED": "已发车",
}
WAIT_REASONS = {
    "WAITING_FOR_VEHICLE": "已有待配货物，正在等待可用车辆。",
    "WAITING_FOR_DISPATCH_THRESHOLD": "当前未达到后台装车触发条件，继续等待下一次评估。",
    "NO_PENDING_CARGO": "当前没有待配货物。",
    "DISPATCH_CREATED": "后台已生成配载方案；实际装车进度以作业状态为准。",
    "WAITING_FOR_SAFE_PLAN": "当前未得到可采用的方案，需要查看阻断原因。",
    "WAITING_FOR_COMPATIBLE_VEHICLE": "存在尺寸或单件重量硬限制，需要核对货物数据或匹配合适车型。",
    "WAITING_FOR_ECONOMIC_GATE": "当前候选不满足经济门槛，请核对仿真报价与成本。",
    "WAITING_FOR_DISPATCH_WINDOW": "当前不在合同允许的发车时间窗口内。",
}
ACTIONS = {
    "DISPATCH_NOW": "立即发运候选",
    "WAIT": "等待后重新评估",
    "SWITCH_VEHICLE": "更换车辆候选",
    "PARTIAL_LOAD": "部分装车候选",
    "MANUAL_LOAD_REVIEW": "人工复核",
}


def _action(row):
    text = ACTIONS.get(row.get("action"), "未识别动作，需复核")
    if row.get("action") == "WAIT" and row.get("wait_minutes") is not None:
        text = f"等待 {row['wait_minutes']} 分钟后重新评估"
    return text


def build_dispatch_view(evidence):
    """No solver calls, future-arrival projection, or invented handling instructions."""
    if not verify_evidence(evidence):
        raise ValueError("evidence_fingerprint_mismatch")
    facts = evidence["facts"]
    selected = facts["vehicles"]
    lanes = (
        {v["operation"]["lane"] for v in selected}
        if facts["vehicle_id"]
        else set(facts["lane_status"])
    )
    events = [
        e
        for e in facts["events"]
        if not facts["vehicle_id"]
        or e.get("vehicle_id") == facts["vehicle_id"]
        or (not e.get("vehicle_id") and e.get("lane") in lanes)
    ]
    event_rows = [
        {
            "发生时间（北京时间）": e.get("at"),
            "事件": EVENT_NAMES.get(e.get("kind"), "其他作业事件"),
            "车辆": e.get("vehicle_id"),
            "订单": e.get("order_id"),
            "货物": e.get("cargo_id"),
            "件数": e.get("quantity"),
        }
        for e in sorted(events, key=lambda e: e.get("sequence", 0), reverse=True)
    ]
    vehicles, tasks, planned_orders, loaded_orders = [], [], Counter(), Counter()
    for item in selected:
        op = item["operation"]
        loaded = set(op.get("loaded_cargo_ids") or [])
        active = (op.get("active_load") or {}).get("cargo_id")
        vehicles.append(
            {
                "车辆": op["vehicle_id"],
                "线路": op["lane"],
                "车型": op.get("vehicle_type_id"),
                "状态": STATES.get(op["state"], "未知状态"),
                "到场时间": op.get("arrived_at"),
                "方案件数": len(item["planned_records"]),
                "模拟已装件数": len(loaded),
                "发车时间": op.get("departed_at"),
            }
        )
        for r in sorted(item["planned_records"], key=lambda r: r.get("load_seq", 0)):
            cid = f"{op['lane']}/{r['cargo_id']}"
            order_id = item["cargo_orders"].get(cid)
            if order_id:
                planned_orders[order_id] += 1
                loaded_orders[order_id] += int(cid in loaded)
            location = "、".join(
                f"{axis}={r[axis]}" for axis in ("x", "y", "z") if r.get(axis) is not None
            )
            complete_position = all(r.get(axis) is not None for axis in ("x", "y", "z"))
            instruction = (
                f"将货物 {cid} 按方案放入 {op['vehicle_id']}，目标坐标为 {location} 厘米。"
                if complete_position
                else f"货物 {cid} 的目标位置不完整，请先复核方案。"
            )
            tasks.append(
                {
                    "装序": r.get("load_seq"),
                    "车辆": op["vehicle_id"],
                    "货物": cid,
                    "怎么装": instruction,
                    "仿真耗时（秒/件）": op.get("cargo_timing", {})
                    .get(cid, {})
                    .get("duration_seconds"),
                    "耗时档位": op.get("cargo_timing", {})
                    .get(cid, {})
                    .get("tier", "历史记录未提供"),
                    "进度": "模拟已装"
                    if cid in loaded
                    else "正在模拟装车"
                    if cid == active
                    else "仅方案，尚未装车",
                    "方向（原始方案）": r.get("orientation") or "未提供",
                    "取货位置/抓取点": "未接入，不生成设备指令",
                }
            )
    # Arrival facts, not the emitter's PENDING future rows, establish on-site inventory.
    arrived = {e["order_id"] for e in facts["events"] if e.get("kind") == "CARGO_ARRIVED"}
    cargo = []
    for row in facts["rows"]:
        if row.get("kind") != "ORDER_ARRIVAL":
            continue
        payload = row["payload"]
        oid = f"{row['lane']}/{payload['order_id']}"
        if oid not in arrived or (facts["vehicle_id"] and row["lane"] not in lanes):
            continue
        cargo.append(
            {
                "订单": oid,
                "线路": row["lane"],
                "到场件数": payload["quantity"],
                "本车辆范围已计划件数": planned_orders[oid],
                "本车辆范围模拟已装件数": loaded_orders[oid],
                "到场时间": row.get("accepted_at"),
                "备货/称重/分拣": "未接入确认，不等同于可装",
            }
        )
    recommendations, candidates = [], []
    for lane, state in facts["lane_status"].items():
        if facts["vehicle_id"] and lane not in lanes:
            continue
        matching = state.get("matching_status") or {}
        matching = matching if isinstance(matching, dict) else {}
        current = WAIT_REASONS.get(
            matching.get("waiting_reason_code"), "暂无可解释的后台结论，请查看后续事件。"
        )
        shadow = state.get("shadow_advice") or {}
        advice = shadow.get("advice") or {}
        alternatives = advice.get("alternatives") or []
        recommended_id = advice.get("recommended_alternative_id")
        ready = shadow.get("status") == "ADVICE_READY" and advice.get("status") == "ADVICE_READY"
        ready = (
            ready
            and bool(shadow.get("snapshot_sha256"))
            and shadow.get("snapshot_sha256") == advice.get("source_snapshot_sha256")
        )
        try:
            ready = ready and datetime.fromisoformat(
                advice["valid_until"]
            ) > datetime.fromisoformat(evidence["observed_at"])
        except (KeyError, ValueError, TypeError):
            ready = False
        winner = next((a for a in alternatives if a.get("alternative_id") == recommended_id), None)
        suggestion = (
            _action(winner)
            if ready and winner
            else "未形成有效建议或建议已过期；不自动改变当前作业。"
        )
        if advice.get("status") == "PROFIT_NOT_DETERMINABLE":
            suggestion = "经济证据不足，无法判断哪种方案更划算；不能据此自动发车。"
        recommendations.append(
            {
                "线路": lane,
                "后台当前结论": current,
                "影子建议（尚未执行）": suggestion,
                "补充说明": matching.get("waiting_reason_detail") or "—",
            }
        )
        for a in alternatives:
            candidates.append(
                {
                    "线路": lane,
                    "候选编号": a.get("alternative_id"),
                    "候选方案": _action(a),
                    "当前有效推荐": bool(ready and a.get("alternative_id") == recommended_id),
                    "经济证据状态": a.get("cost_completeness"),
                    "预计增量收益P50（元，非实得）": a.get("incremental_profit_vs_now_p50_yuan"),
                    "时效违约概率（预测）": a.get("sla_breach_probability"),
                    "校验范围": a.get("feasibility_scope"),
                }
            )
    return {
        "events": event_rows,
        "vehicles": vehicles,
        "cargo": cargo,
        "tasks": tasks,
        "recommendations": recommendations,
        "candidates": candidates,
    }
