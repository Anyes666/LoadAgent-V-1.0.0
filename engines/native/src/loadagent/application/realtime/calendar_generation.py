"""Synthetic paired arrivals, never dispatch decisions or enterprise predictions."""

from __future__ import annotations

from bisect import bisect_left
from datetime import datetime, timedelta
from hashlib import sha256
import json
import math
from pathlib import Path
import random
import secrets

from src.loadagent.application.dispatch.contracts import load_lane_fixture
from src.loadagent.domain.density_classification import classify_order_density
from .calendar_operations import operation_settings
from .loading_time_policy import MODE, estimate_loading_time
from .cargo_generation_profiles import (
    PROFILE_VERSION,
    PROFILES,
    VEHICLE_GRIDS,
    mix_summary,
    piece_count_bounds,
    paired_orders as paired_orders,
)
from .calendar_plan import LANES, LOCAL_TZ, MAX_EVENTS, VERSION, normalize_plan

GENERATOR_VERSION = "calendar-paired-demo-v3"
PROFILE_PATH = Path(__file__).with_name("fixtures") / "linyi_time_proxy_v1.json"
WARNINGS = [
    "SIMULATION_ONLY：装车演示优先的合成计划，不是企业真实订单、到场预测或算法普遍收益证明。",
    "企业仅提供运单开单时间、配载创建时间的日内代理规律，不是实际进场时间；首批和夜间补充为人工演示安排。",
    "每车4种明显不同尺寸，包含紧凑件、普通箱、高箱及扁平/扁长件；按兼容包装组合生成，不是任意随机来货的普适性证明。",
    "货物规则尺寸、平整承压包装和可堆叠属性均为明确的仿真假设，不是现场安全证据。",
    "沿用现有仿真计价，不设置直接运费、不强制发车；实际装载率、等待与能否发车以原S1和BlockSpace结果为准。",
    "末班装车可能超出到场窗口；修改作业时长会使原排程/收尾估计失效。暂停、停机或电脑睡眠仍可能错过事件。",
]


def validate_parameters(duration_hours, vehicles_per_day):
    if isinstance(duration_hours, bool) or not isinstance(duration_hours, (int, float)):
        raise ValueError("时长必须为0.5–720小时，步长0.5小时")
    if (
        not math.isfinite(duration_hours)
        or not 0.5 <= duration_hours <= 720
        or duration_hours * 2 != int(duration_hours * 2)
    ):
        raise ValueError("时长必须为0.5–720小时，步长0.5小时")
    if (
        isinstance(vehicles_per_day, bool)
        or not isinstance(vehicles_per_day, int)
        or vehicles_per_day < 1
    ):
        raise ValueError("日均车辆数必须为正整数")
    count = max(1, math.ceil(vehicles_per_day * duration_hours / 24))
    if count * 5 > MAX_EVENTS:
        raise ValueError(f"预计{count * 5}条事件超过{MAX_EVENTS}条限制，请降低日均车辆数")
    return count


def scale_estimate(duration_hours, vehicles_per_day):
    count = validate_parameters(duration_hours, vehicles_per_day)
    # First vehicle stays small so the opening scene has a bounded workload.
    return {
        "vehicles": count,
        "events": count * 5,
        "cargo_pieces_min": count * piece_count_bounds()[0],
        "cargo_pieces_max": count * piece_count_bounds()[1],
    }


def _desired_arrivals(start, end, count, profile, rng):
    # Piecewise empirical intensity; 2% uniform component is explicitly synthetic.
    points, cumulative = [], []
    cursor = start + timedelta(seconds=90)
    total = 0.0
    orders, vehicles = profile["order_hour_counts"], profile["vehicle_hour_counts"]
    while cursor < end:
        stop = min(end, cursor.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
        rate = 0.7 * vehicles[cursor.hour] / sum(vehicles) + 0.3 * orders[cursor.hour] / sum(orders)
        weight = (0.98 * rate + 0.02 / 24) * (stop - cursor).total_seconds()
        points.append((cursor, stop, total, weight))
        total += weight
        cumulative.append(total)
        cursor = stop
    values = [start + timedelta(seconds=90)]
    for i in range(1, count):
        quantile = (i - 1 + rng.uniform(0.25, 0.75)) / max(1, count - 1)
        cursor, stop, lower, weight = points[
            min(bisect_left(cumulative, quantile * total), len(points) - 1)
        ]
        values.append(cursor + (stop - cursor) * ((quantile * total - lower) / weight))
    return sorted(values)


def generate_plan(
    *, now: datetime, duration_hours=24.0, vehicles_per_day=50, seed=None, operations=None
):
    count = validate_parameters(duration_hours, vehicles_per_day)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("生成计划必须使用带时区的后台当前时间")
    if seed is None:
        seed = secrets.randbits(32)
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2**32 - 1:
        raise ValueError("随机种子必须为0至4294967295的整数")
    now = now.astimezone(LOCAL_TZ)
    start = now + timedelta(minutes=5)
    end = start + timedelta(hours=duration_hours)
    rng = random.Random(seed)
    raw_profile = PROFILE_PATH.read_bytes()
    profile = json.loads(raw_profile)
    settings = operation_settings({"timing_mode": MODE} if operations is None else operations)
    fleet = load_lane_fixture()["vehicle_types"]
    by_type = {v["vehicle_type_id"]: v for v in fleet}
    if set(by_type) != set(VEHICLE_GRIDS):
        raise ValueError("车型配置与已验证合成组合不一致，不能生成")
    vehicle_ids = list(VEHICLE_GRIDS)
    types = []
    while len(types) < count:
        cycle = list(vehicle_ids)
        rng.shuffle(cycle)
        types.extend(cycle)
    first = types.index("6.8米")
    types[0], types[first] = types[first], types[0]
    types = types[:count]
    identity = sha256(
        f"{now.isoformat()}:{duration_hours}:{vehicles_per_day}:{seed}".encode()
    ).hexdigest()[:12]
    lane_names = list(LANES)
    ready = {lane: start for lane in lane_names}
    desired = _desired_arrivals(start, end, count, profile, rng)
    events, batches = [], []
    mix_cycle = list(PROFILES)
    rng.shuffle(mix_cycle)
    for index, (typ, intended) in enumerate(zip(types, desired)):
        lane = min(lane_names, key=lambda name: (ready[name], lane_names.index(name)))
        arrival = max(intended, ready[lane] + timedelta(seconds=90))
        if arrival >= end:
            raise ValueError(
                "当前车辆数超过所选时间内的单专线工位排程容量，请降低日均车辆数或延长时长；未截断计划"
            )
        prefix = f"SYN-{identity}-{index + 1:04d}"
        vehicle = by_type[typ]
        profile_id = mix_cycle[index % len(mix_cycle)]
        orders = paired_orders(vehicle, rng, prefix, profile_id=profile_id)
        for i, order in enumerate(orders):
            at = arrival - timedelta(seconds=90 - i * 20)
            events.append(
                {
                    "event_id": order["order_id"],
                    "kind": "ORDER_ARRIVAL",
                    "lane": lane,
                    "at": at.isoformat(),
                    "payload": order,
                }
            )
        vid = prefix + "-V"
        events.append(
            {
                "event_id": vid,
                "kind": "VEHICLE_ARRIVAL",
                "lane": lane,
                "at": arrival.isoformat(),
                "payload": {"vehicle_id": vid, "vehicle_type_id": typ, "count": 1},
            }
        )
        pieces = sum(o["quantity"] for o in orders)
        loading_seconds = sum(
            o["quantity"] * estimate_loading_time(o, settings)["duration_seconds"] for o in orders
        )
        finish = arrival + timedelta(seconds=loading_seconds + settings["departure_seconds"])
        # Reserve the lane until the estimated job completes plus a one-minute buffer.
        ready[lane] = finish + timedelta(seconds=60)
        batches.append(
            {
                "vehicle_id": vid,
                "vehicle_type_id": typ,
                "lane": lane,
                "at": arrival.isoformat(),
                "estimated_finish": finish.isoformat(),
                "pieces": pieces,
                "cargo_profile": profile_id,
                **mix_summary(orders),
                "estimated_loading_seconds": loading_seconds,
                "planned_volume_utilization": sum(
                    o["quantity"] * o["unit_volume_m3"] for o in orders
                )
                / vehicle["volume_m3"],
                "planned_weight_utilization": sum(
                    o["quantity"] * o["unit_weight_kg"] for o in orders
                )
                / vehicle["max_weight_kg"],
                "synthetic_time_adjustment": index == 0
                or arrival != intended
                or profile["vehicle_hour_counts"][arrival.hour] == 0,
            }
        )
    meta = {
        "generator_version": GENERATOR_VERSION,
        "cargo_profile_version": PROFILE_VERSION,
        "cargo_profiles": sorted({b["cargo_profile"] for b in batches}),
        "scope": "SIMULATION_ONLY",
        "time_basis": now.isoformat(),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "duration_hours": float(duration_hours),
        "vehicles_per_day": vehicles_per_day,
        "seed": seed,
        "profile_sha256": sha256(raw_profile).hexdigest(),
        "profile_version": profile["version"],
        "planned_vehicles": count,
        "estimated_finish": max(b["estimated_finish"] for b in batches),
        "operations_basis": settings,
        "synthetic_time_adjustment_batches": sum(b["synthetic_time_adjustment"] for b in batches),
    }
    plan = normalize_plan(
        {"contract_version": VERSION, "events": events, "operations": settings, "generation": meta}
    )
    data = json.dumps(plan, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(
        "utf-8"
    )
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("生成计划超过8MB，请降低日均车辆数；未截断计划")
    cargo = [e["payload"] for e in plan["events"] if e["kind"] == "ORDER_ARRIVAL"]
    summary = {
        "vehicles": count,
        **mix_summary(cargo),
        "order_events": len(cargo),
        "events": len(events),
        "bytes": len(data),
        "cargo_pieces": sum(o["quantity"] for o in cargo),
        "heavy_pieces": sum(
            o["quantity"] for o in cargo if classify_order_density(o).label == "重货"
        ),
        "bulky_pieces": sum(
            o["quantity"] for o in cargo if classify_order_density(o).label == "抛货"
        ),
        "cargo_volume_m3": sum(o["quantity"] * o["unit_volume_m3"] for o in cargo),
        "cargo_weight_kg": sum(o["quantity"] * o["unit_weight_kg"] for o in cargo),
    }
    return {
        "plan": plan,
        "server_now": now.isoformat(),
        "past_count": 0,
        "summary": summary,
        "batches": batches,
        "warnings": list(WARNINGS),
    }
