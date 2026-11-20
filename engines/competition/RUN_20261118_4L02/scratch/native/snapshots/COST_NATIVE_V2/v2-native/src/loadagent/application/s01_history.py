"""Deterministic S01 prefix projections and same-condition paired comparison.

No simulator, production solver, live service or legacy imports. Actual lifecycle
fields are reconstructed from the prefix, not copied from end-state snapshots.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from decimal import Decimal
from typing import Any

from src.loadagent.infrastructure.persistence.s01_history import HistoryArchiveError, SavedS01Run

COMMON_KEYS = (
    "inputs",
    "clock",
    "fleet",
    "operation",
    "technical_policy",
    "economics",
    "outputs",
    "simulation_allowed",
    "physical_execution_allowed",
    "deployment_allowed",
    "is_runtime_import_config",
    "approvals",
)
INPUT_FIELDS = (
    "order_id",
    "candidate",
    "arrival_at",
    "deadline_at",
    "destination_id",
    "quantity",
    "weight_kg",
    "volume_m3",
)
ORDER_TRANSITIONS = {
    "NOT_ARRIVED": {"WAITING", "INPUT_PENDING", "TERMINAL_EXCEPTION"},
    "WAITING": {"RESERVED"},
    "RESERVED": {"LOADING"},
    "LOADING": {"DEPARTED"},
}
VEHICLE_TRANSITIONS = {
    "NOT_ARRIVED": {"AVAILABLE"},
    "AVAILABLE": {"RESERVED"},
    "RESERVED": {"LOADING"},
    "LOADING": {"DEPARTED"},
}


def stamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise HistoryArchiveError("档案时刻格式无效，不能执行事件回看。") from exc
    if parsed.utcoffset() is None:
        raise HistoryArchiveError("档案时刻缺少时区，不能执行日期或事件回看。")
    return parsed


def minutes(start: str, end: str) -> float:
    return (stamp(end) - stamp(start)).total_seconds() / 60


def average(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def replay_prefix(run: SavedS01Run, seq: int, business_date: str) -> dict[str, Any]:
    if business_date not in run.business_dates:
        raise HistoryArchiveError("指定业务日期不属于这个运行版本。")
    if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq <= len(run.events):
        raise HistoryArchiveError("回看事件序号超出当前运行范围。")
    source = {r["order_id"]: r for r in run.orders}
    all_vehicles = {r["vehicle_id"]: r for r in run.vehicles}
    states = dict.fromkeys(source, "NOT_ARRIVED")
    vehicle_states = dict.fromkeys(all_vehicles, "NOT_ARRIVED")
    orders, vehicles, tasks = {}, {}, {}
    now = run.config["clock"]["start"]
    stopped = False
    previous = stamp(now)
    for ordinal, event in enumerate(run.events[:seq], 1):
        now, kind, key, payload = event["at"], event["kind"], event["entity_id"], event["payload"]
        current = stamp(now)
        if (
            event["seq"] != ordinal
            or current < previous
            or current > stamp(run.config["clock"]["stop"])
        ):
            raise HistoryArchiveError("档案事件序号、时序或观察范围不一致。")
        previous = current
        if kind == "ORDER_STATE":
            if (
                key not in source
                or payload["previous"] != states[key]
                or payload["state"] not in ORDER_TRANSITIONS.get(states[key], set())
            ):
                raise HistoryArchiveError("订单事件状态链不一致。")
            if key not in orders:
                r = {f: source[key][f] for f in INPUT_FIELDS}
                if r["arrival_at"] != now:
                    raise HistoryArchiveError("订单到货事件与输入时刻不一致。")
                r.update(
                    state=payload["state"],
                    task_id=None,
                    reserved_at=None,
                    loading_at=None,
                    departed_at=None,
                    unfinished_reason=None,
                )
                if payload["state"] == "INPUT_PENDING":
                    # Intake quality reasons are known on arrival, not a future result.
                    r["unfinished_reason"] = (
                        source[key].get("review_reasons") or "INPUT_FIELDS_PENDING"
                    )
                if payload["state"] == "TERMINAL_EXCEPTION":
                    r["unfinished_reason"] = "INDIVISIBLE_ORDER_OVER_CAPACITY"
                orders[key] = r
            states[key] = payload["state"]
            orders[key]["state"] = payload["state"]
            field = {
                "RESERVED": "reserved_at",
                "LOADING": "loading_at",
                "DEPARTED": "departed_at",
            }.get(payload["state"])
            if field:
                orders[key][field] = now
        elif kind == "VEHICLE_STATE":
            if (
                key not in all_vehicles
                or payload["previous"] != vehicle_states[key]
                or payload["state"] not in VEHICLE_TRANSITIONS.get(vehicle_states[key], set())
            ):
                raise HistoryArchiveError("车辆事件状态链不一致。")
            if key not in vehicles:
                if all_vehicles[key]["arrival_at"] != now:
                    raise HistoryArchiveError("车辆到场事件与输入时刻不一致。")
                vehicles[key] = {
                    "vehicle_id": key,
                    "arrival_at": now,
                    "task_id": None,
                    "reserved_at": None,
                    "loading_at": None,
                    "departed_at": None,
                }
            vehicle_states[key] = payload["state"]
            vehicles[key]["state"] = payload["state"]
            field = {
                "RESERVED": "reserved_at",
                "LOADING": "loading_at",
                "DEPARTED": "departed_at",
            }.get(payload["state"])
            if field:
                vehicles[key][field] = now
        elif kind == "TASK_COMMITTED":
            if (
                key in tasks
                or payload["vehicle_id"] not in vehicles
                or any(oid not in orders for oid in payload["order_ids"])
            ):
                raise HistoryArchiveError("任务引用了尚未到场实体或重复任务。")
            if (
                payload["economic_approval"] != "NOT_EVALUATED"
                or payload["geometry_status"] != "NOT_EVALUATED"
            ):
                raise HistoryArchiveError("容量仿真不能冒充经济或几何批准。")
            tasks[key] = {
                "task_id": key,
                **{
                    k: payload[k]
                    for k in (
                        "vehicle_id",
                        "destination_id",
                        "quantity",
                        "weight_kg",
                        "volume_m3",
                        "trigger",
                        "economic_approval",
                        "geometry_status",
                    )
                },
                "order_ids": list(payload["order_ids"]),
                "state": "RESERVED",
                "committed_at": now,
                "loading_at": None,
                "departed_at": None,
                "duration_seconds": None,
                "scheduled_departure_at": None,
                "workcell_id": None,
            }
            for oid in payload["order_ids"]:
                orders[oid]["task_id"] = key
            vehicles[payload["vehicle_id"]]["task_id"] = key
        elif kind == "TASK_STARTED":
            if key not in tasks or tasks[key]["state"] != "RESERVED":
                raise HistoryArchiveError("任务开始事件缺少配载承诺。")
            tasks[key].update(
                state="LOADING",
                loading_at=now,
                **{
                    k: payload[k]
                    for k in ("duration_seconds", "scheduled_departure_at", "workcell_id")
                },
            )
        elif kind == "TASK_DEPARTED":
            if key not in tasks or tasks[key]["state"] != "LOADING":
                raise HistoryArchiveError("任务离场事件缺少装车开始事实。")
            tasks[key].update(state="DEPARTED", departed_at=now)
        elif kind == "RUN_STOPPED":
            if now != run.config["clock"]["stop"] or ordinal != len(run.events):
                raise HistoryArchiveError("观察截止事件不在档案终点。")
            stopped = True
        elif kind == "RUN_STARTED":
            if ordinal != 1 or not payload.get("simulation_only"):
                raise HistoryArchiveError("不是合法的仿真运行起点。")
        elif kind == "DEADLINE_EXCEEDED":
            if key not in orders or stamp(now) <= stamp(orders[key]["deadline_at"]):
                raise HistoryArchiveError("超期事件缺少已到货且已过截止的订单。")
        else:
            raise HistoryArchiveError("遇到未支持的S01事件类型，未用终态替代回看。")
    for key, r in orders.items():
        departed = r["departed_at"]
        r["overdue"] = bool(r["candidate"] and stamp(departed or now) > stamp(r["deadline_at"]))
        r["right_censored"] = (
            bool(r["candidate"] and r["state"] not in ("DEPARTED", "TERMINAL_EXCEPTION"))
            if stopped
            else None
        )
        r["waiting_minutes"] = (
            minutes(r["arrival_at"], r["loading_at"] or now) if r["candidate"] else None
        )
        if stopped:
            r["unfinished_reason"] = source[key].get("unfinished_reason")
    if stopped:
        # Snapshot facts are only used as a terminal consistency check, never to fill
        # actual departure/loading/task fields in an earlier projection.
        for key, saved in source.items():
            if key not in orders or any(
                orders[key][k] != saved[k]
                for k in (
                    "state",
                    "task_id",
                    "loading_at",
                    "departed_at",
                    "overdue",
                    "right_censored",
                )
            ):
                raise HistoryArchiveError("事件回看终点与保存的订单事实不一致。")
        for key, saved in all_vehicles.items():
            if key not in vehicles or any(
                vehicles[key][k] != saved[k]
                for k in ("state", "task_id", "loading_at", "departed_at")
            ):
                raise HistoryArchiveError("事件回看终点与保存的车辆事实不一致。")
        for saved in run.tasks:
            key = saved["task_id"]
            if key not in tasks or any(
                tasks[key][k] != saved[k]
                for k in (
                    "state",
                    "vehicle_id",
                    "order_ids",
                    "committed_at",
                    "loading_at",
                    "departed_at",
                    "duration_seconds",
                )
            ):
                raise HistoryArchiveError("事件回看终点与保存的任务事实不一致。")
    selected = [r for r in orders.values() if r["arrival_at"][:10] == business_date]
    return {
        "run_id": run.run_id,
        "business_date": business_date,
        "seq": seq,
        "observed_at": now,
        "observation_complete": stopped,
        "orders": sorted(selected, key=lambda r: r["order_id"]),
        "vehicles": sorted(vehicles.values(), key=lambda r: r["vehicle_id"]),
        "tasks": sorted(tasks.values(), key=lambda r: r["task_id"]),
        "events": [{k: e[k] for k in ("seq", "at", "kind", "entity_id")} for e in run.events[:seq]],
        "counts": dict(Counter(r["state"] for r in selected)),
        "plan_scope": sum(r["arrival_at"][:10] == business_date for r in run.orders),
    }


def final_view(run: SavedS01Run, business_date: str) -> dict[str, Any]:
    view = replay_prefix(run, len(run.events), business_date)
    if not view["observation_complete"]:
        raise HistoryArchiveError("档案没有观察结束事实，不能展示终态。")
    return view


def compare_runs(left: SavedS01Run, right: SavedS01Run, business_date: str) -> dict[str, Any]:
    if any(left.config[k] != right.config[k] for k in COMMON_KEYS):
        raise HistoryArchiveError("两份档案的共同条件不同，不能称为同条件对照。")
    a = {r["order_id"]: r for r in left.orders}
    b = {r["order_id"]: r for r in right.orders}
    if set(a) != set(b) or any(any(a[k][f] != b[k][f] for f in INPUT_FIELDS) for k in a):
        raise HistoryArchiveError("两份档案的订单范围或固定属性不同，不能配对。")
    if [(v["vehicle_id"], v["arrival_at"]) for v in left.vehicles] != [
        (v["vehicle_id"], v["arrival_at"]) for v in right.vehicles
    ]:
        raise HistoryArchiveError("两份档案的虚拟车队到场条件不同。")
    ends = [final_view(r, business_date) for r in (left, right)]
    pairs = []
    for x, y in zip(ends[0]["orders"], ends[1]["orders"]):
        xd, yd = x["state"] == "DEPARTED", y["state"] == "DEPARTED"
        role = (
            "待补数据"
            if not x["candidate"]
            else "共同完成"
            if xd and yd
            else "新增完成"
            if yd
            else "新增未完成"
            if xd
            else "共同未完成"
        )
        pairs.append(
            {
                "订单ID": x["order_id"],
                "配对结果": role,
                "FIFO状态": x["state"],
                "第二策略状态": y["state"],
                "共同完成装车等待差值_分钟": minutes(x["loading_at"], y["loading_at"])
                if xd and yd
                else None,
            }
        )
    common = {p["订单ID"] for p in pairs if p["配对结果"] == "共同完成"}
    counts = dict(Counter(p["配对结果"] for p in pairs))
    values = []
    for run, view in zip((left, right), ends):
        orders, tasks, vehicles = view["orders"], view["tasks"], view["vehicles"]
        completed = [t for t in tasks if t["state"] == "DEPARTED"]
        n = len(completed)
        fleet = run.config["fleet"]
        values.append(
            {
                "按时模拟离场票数": sum(
                    r["state"] == "DEPARTED" and not r["overdue"] for r in orders
                ),
                "未离场候选票数": sum(r["candidate"] and r["state"] != "DEPARTED" for r in orders),
                "待补数据票数": sum(not r["candidate"] for r in orders),
                "已离场车辆数": sum(v["state"] == "DEPARTED" for v in vehicles),
                "共同完成平均装车等待_分钟": average(
                    [r["waiting_minutes"] for r in orders if r["order_id"] in common]
                ),
                "车辆平均站内停留_分钟": average(
                    [
                        minutes(v["arrival_at"], v["departed_at"])
                        for v in vehicles
                        if v["departed_at"]
                    ]
                ),
                "平均重量利用率_百分比": float(
                    sum((Decimal(t["weight_kg"]) for t in completed), Decimal(0))
                    / (Decimal(str(fleet["payload_kg"])) * n)
                    * 100
                )
                if n
                else None,
                "平均体积利用率_百分比": float(
                    sum((Decimal(t["volume_m3"]) for t in completed), Decimal(0))
                    / (Decimal(str(fleet["volume_m3"])) * n)
                    * 100
                )
                if n
                else None,
                "全候选受限装车等待_分钟": average(
                    [r["waiting_minutes"] for r in orders if r["candidate"]]
                ),
            }
        )
    metrics = [
        {
            "指标": k,
            "FIFO": values[0][k],
            "第二策略": values[1][k],
            "差值_第二减FIFO": values[1][k] - values[0][k]
            if values[0][k] is not None and values[1][k] is not None
            else None,
        }
        for k in values[0]
    ]
    return {
        "metrics": metrics,
        "pairs": pairs,
        "role_counts": counts,
        "common_n": len(common),
        "condition_sections": list(COMMON_KEYS),
        "same_conditions": True,
    }


def sequence_at(run: SavedS01Run, observed_at: str) -> int:
    target = stamp(observed_at)
    if not stamp(run.config["clock"]["start"]) <= target <= stamp(run.config["clock"]["stop"]):
        raise HistoryArchiveError("定位时刻超出这个运行的观察窗口。")
    return max((e["seq"] for e in run.events if stamp(e["at"]) <= target), default=0)
