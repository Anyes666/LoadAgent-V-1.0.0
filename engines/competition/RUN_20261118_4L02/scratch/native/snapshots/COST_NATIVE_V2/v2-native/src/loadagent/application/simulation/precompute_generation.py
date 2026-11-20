"""Enterprise historical demand by default; explicit bounded synthetic example."""

from copy import deepcopy
from datetime import datetime, time, timedelta
from hashlib import sha256
import json
import math
from pathlib import Path
import random

from src.loadagent.application.realtime.calendar_generation import (
    generate_plan as generate_cargo_template,
)
from src.loadagent.application.realtime.calendar_plan import LOCAL_TZ, normalize_plan, timestamp
from .precompute_driver import validate_support

REFERENCE_PATH = Path(__file__).with_name("fixtures") / "enterprise_arrival_reference_v1.json"


def load_reference(path=REFERENCE_PATH):
    try:
        raw = Path(path).read_bytes()
        profile = json.loads(raw)
        counts = profile["cargo_minute_counts"]
        if (
            profile.get("version") != "enterprise-warehouse-arrival-minute-v1"
            or profile.get("scope") != "ANONYMIZED_EMPIRICAL_TIME_REFERENCE_SIMULATION_ONLY"
            or len(counts) != 1440
            or any(type(n) is not int or n < 0 for n in counts)
            or sum(counts) <= 0
            or sum(counts) != profile["cargo_samples"]
        ):
            raise ValueError("到场时间参考数据无效；不使用均匀随机数据冒充企业参考")
        return profile, sha256(raw).hexdigest()
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("到场时间参考数据缺失或损坏；生成已阻断") from exc


def _minute_slots(lower, upper, counts):
    slots = []
    for minute, count in enumerate(counts):
        a, b = max(lower, minute * 60), min(upper, (minute + 1) * 60)
        if count and a < b:
            slots.append((a, b, count * (b - a) / 60))
    return slots


def sample_arrival(start, end, counts, rng):
    """Weighted minute-of-day on a closed start/open end, O(1440), not O(days).

    Partial boundary days keep only observed support in those clock hours.
    Complete interior days share the same mass. Never squeeze a daytime pattern
    into a night window, assume an actual weekday effect, or infer throughput.
    """
    first = datetime.combine(start.date(), time.min, tzinfo=LOCAL_TZ)
    last = datetime.combine(end.date(), time.min, tzinfo=LOCAL_TZ)
    first_second = (start - first).total_seconds()
    last_second = (end - last).total_seconds()
    days = (last - first).days
    if days == 0:
        groups = [(first, 1, _minute_slots(first_second, last_second, counts))]
    else:
        groups = [(first, 1, _minute_slots(first_second, 86400, counts))]
        if days > 1:
            groups.append((first + timedelta(days=1), days - 1, _minute_slots(0, 86400, counts)))
        if last_second > 0:
            groups.append((last, 1, _minute_slots(0, last_second, counts)))
    weights = [n * sum(w for _, _, w in slots) for _, n, slots in groups]
    if not sum(weights):
        raise ValueError(
            "所选区间没有企业到场时间参考样本，请调整开始时间或延长区间；未补造夜间样本"
        )
    base, n, slots = rng.choices(groups, weights=weights, k=1)[0]
    day = base + timedelta(days=rng.randrange(n))
    a, b, _ = rng.choices(slots, weights=[w for _, _, w in slots], k=1)[0]
    # Keep integer seconds for transparent input and stable cross-language clocks.
    second = min(math.ceil(b) - 1, max(math.ceil(a), int(rng.uniform(a, b))))
    return day + timedelta(seconds=second)


def generate_small_example(
    *, start, duration_hours=24.0, vehicles_per_day=1, seed=11, operations=None
):
    if (
        isinstance(duration_hours, bool)
        or not isinstance(duration_hours, (int, float))
        or not math.isfinite(duration_hours)
        or duration_hours < 0.5
    ):
        raise ValueError("计划时长须为至少0.5小时的有限数值，不设固定时间上限")
    if type(vehicles_per_day) is not int or vehicles_per_day != 1:
        raise ValueError("候选模拟计划保持总计1车；时长扩大不自动增加日均车辆或截断输入")
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError("随机种子必须为0至4294967295的整数")
    start = timestamp(start)
    try:
        end = start + timedelta(hours=duration_hours)
    except OverflowError as exc:
        raise ValueError("计划结束超出日期时间可表示范围；未生成或截断") from exc
    profile, profile_digest = load_reference()
    # The already-tested generator supplies cargo, vehicle and operations only.
    # Its 0.5-hour internal template is never used as the user's observation window.
    template = generate_cargo_template(
        now=datetime(2026, 1, 1, 8, tzinfo=LOCAL_TZ),
        duration_hours=0.5,
        vehicles_per_day=1,
        seed=seed,
        operations=operations,
    )
    plan = deepcopy(template["plan"])
    orders = [e for e in plan["events"] if e["kind"] == "ORDER_ARRIVAL"]
    rng = random.Random(seed)
    arrivals = sorted(
        sample_arrival(start, end, profile["cargo_minute_counts"], rng) for _ in orders
    )
    for event, at in zip(orders, arrivals):
        event["at"] = event["original_at"] = at.isoformat()
    # No measured origin vehicle availability exists in the source package.
    # Do not substitute destination-arrival or dispatch times as origin arrivals.
    vehicle_at = min(
        end, arrivals[-1] + timedelta(seconds=min(90, (end - arrivals[-1]).total_seconds()))
    )
    vehicles = [e for e in plan["events"] if e["kind"] == "VEHICLE_ARRIVAL"]
    for event in vehicles:
        event["at"] = event["original_at"] = vehicle_at.isoformat()
    batches = deepcopy(template["batches"])
    for batch in batches:
        batch["at"] = vehicle_at.isoformat()
        try:
            batch["estimated_finish"] = (
                vehicle_at
                + timedelta(
                    seconds=batch["estimated_loading_seconds"]
                    + plan["operations"]["departure_seconds"]
                )
            ).isoformat()
        except OverflowError as exc:
            raise ValueError("预计作业结束超出日期时间可表示范围") from exc
        batch["synthetic_time_adjustment"] = True
    meta = {
        **plan["generation"],
        "generator_version": "candidate-enterprise-arrival-reference-v1",
        "cargo_template_generator_version": plan["generation"]["generator_version"],
        "time_basis": start.isoformat(),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "duration_hours": float(duration_hours),
        "vehicles_total": 1,
        "planned_vehicles": 1,
        "estimated_finish": batches[0]["estimated_finish"],
        "cargo_time_basis": "ENTERPRISE_WAREHOUSE_SCAN_MINUTE_PROFILE",
        "cargo_reference_samples": profile["cargo_samples"],
        "arrival_profile_version": profile["version"],
        "arrival_profile_sha256": profile_digest,
        "arrival_sampling_rule": profile["sampling_rule"],
        "vehicle_time_basis": profile["vehicle_time_basis"],
        "vehicle_arrival_is_measured": False,
        "synthetic_time_adjustment_batches": 1,
    }
    # Old proxy metadata would incorrectly describe the new cargo schedule.
    for key in ["vehicles_per_day", "profile_sha256", "profile_version"]:
        meta.pop(key, None)
    plan["generation"] = meta
    plan = normalize_plan(plan)
    plan, summary = validate_support(plan, start, end)
    warnings = [
        "货物到场按企业入库扫描的北京时间日内分钟分布采样；当前只有历史分布参考，不是这批真实订单或预测。",
        "企业没有已确认的始发地车辆到场时间；车辆在最后一票到场后90秒合成到场（不超过观察结束），不是企业车辆事实。",
        "时长没有固定上限；本次总计1车，不按天放大数量。原计算、内存、输入及归档资源预算保留，超预算明确失败，不截断。",
        "观察终点可以保留余货或在装任务；不会为回放成功而清空库存。",
    ]
    warnings.extend(template["warnings"][2:])
    return {
        **template,
        "plan": plan,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "server_now": start.isoformat(),
        "summary_checked": summary,
        "batches": batches,
        "warnings": warnings,
        "summary": {
            **template["summary"],
            "bytes": len(json.dumps(plan, ensure_ascii=False).encode("utf-8")),
        },
    }


def generate_daily_synthetic(
    *, start, duration_hours=24, vehicles_per_day=50, seed=11, operations=None
):
    """Explicit synthetic throughput, scaled by time; never an enterprise forecast."""
    if (
        isinstance(duration_hours, bool)
        or not isinstance(duration_hours, (int, float))
        or not math.isfinite(duration_hours)
        or not 0.5 <= duration_hours <= 648
    ):
        raise ValueError("合成测试时长须为0.5至648小时")
    if type(vehicles_per_day) is not int or not 1 <= vehicles_per_day <= 100:
        raise ValueError("日均车数须为1至100的整数")
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError("随机种子须为0至4294967295的整数")
    total = max(1, math.floor(duration_hours * vehicles_per_day / 24 + 0.5))
    if total > 100:
        raise ValueError(
            f"按时长与日均车数需要{total}辆，单次最多100辆；请缩短时长或降低日均车数，未截断"
        )
    lower = timestamp(start)
    upper = lower + timedelta(hours=duration_hours)
    rng = random.Random(seed)
    slot = (upper - lower).total_seconds() / total
    events = []
    for i in range(total):
        lane = ["北京", "上海"][i % 2]
        code = f"SYN-{seed}-{i + 1:03d}"
        cargo_at = lower + timedelta(seconds=int((i + 0.12 + rng.random() * 0.08) * slot))
        truck_at = cargo_at + timedelta(seconds=max(1, int(min(300, slot * 0.18))))
        events += [
            {
                "event_id": code + "-O",
                "kind": "ORDER_ARRIVAL",
                "lane": lane,
                "at": cargo_at.isoformat(),
                "payload": {
                    "order_id": code + "-O",
                    "cargo_name": "合成标准大包装单元",
                    "quantity": 8,
                    "unit_length_m": 1.6,
                    "unit_width_m": 1.2,
                    "unit_height_m": 3.0,
                    "unit_weight_kg": 300,
                    "freight_currency": 3200,
                    "urgent": False,
                    "fragile": False,
                    "fresh": False,
                },
            },
            {
                "event_id": code + "-V",
                "kind": "VEHICLE_ARRIVAL",
                "lane": lane,
                "at": truck_at.isoformat(),
                "payload": {"vehicle_id": code + "-V", "vehicle_type_id": "6.8米", "count": 1},
            },
        ]
    plan = normalize_plan(
        {
            "contract_version": "loadagent-calendar-plan-v1",
            "timezone": "UTC+08:00",
            "events": events,
            "operations": {
                "load_seconds": 30,
                "departure_seconds": 30,
                "rolling_matching_enabled": False,
                **(operations or {}),
            },
            "generation": {
                "kind": "SYNTHETIC_DAILY_RATE_V1",
                "scope": "SIMULATION_ONLY",
                "seed": seed,
                "duration_hours": float(duration_hours),
                "vehicles_per_day": vehicles_per_day,
                "vehicles_total": total,
                "quantity_per_vehicle": 8,
                "unit_semantics": "STANDARD_LARGE_PACKAGES_NOT_EMPIRICAL_BOX_COUNTS",
                "freight_basis": "EXPLICIT_SYNTHETIC_3200_PER_BATCH_NOT_ENTERPRISE_QUOTE",
                "arrival_basis": "SEEDED_STRATIFIED_SYNTHETIC_NOT_MEASURED_LOCATION_OR_DEMAND",
            },
        }
    )
    plan, summary = validate_support(plan, lower, upper)
    return {
        "plan": plan,
        "start": lower.isoformat(),
        "end": upper.isoformat(),
        "summary_checked": summary,
        "summary": {
            **summary,
            "cargo_pieces": 8 * total,
            "cargo_volume_m3": round(46.08 * total, 2),
            "vehicles": total,
            "events": len(events),
            "vehicles_per_day": vehicles_per_day,
        },
        "warnings": [
            "这是按时长与日均车数生成的合成测试数据，不是企业需求预测。",
            "货量按每辆6.8米车8个1.6×1.2×3米大包装单元生成，约46.08立方米/车；不是常见小箱件数。",
            "每批3200元为显式合成运费参数，不代表真实报价或收益；实际装载和离场由原CAL逻辑决定。",
            "观察终点不强制清场；作业时间较长时可以保留在装或待配对象。",
        ],
    }


def generate_plan(
    *,
    start,
    duration_hours=24.0,
    mode="enterprise_history",
    vehicles_per_day=None,
    seed=11,
    operations=None,
    reference_kind="typical",
    reference_start=None,
    warehouse_profile=None,
    cargo_mix="boxes",
):
    if mode == "warehouse_orders":
        from .warehouse_order_plan import generate_orders

        return generate_orders(
            start=start,
            duration_hours=duration_hours,
            vehicles_per_day=50 if vehicles_per_day is None else vehicles_per_day,
            seed=seed,
            operations=operations,
            profile=warehouse_profile,
            cargo_mix=cargo_mix,
        )
    if cargo_mix != "boxes":
        raise ValueError("混合圆柱测试只支持固定仓库订单模式")
    if mode == "daily_synthetic":
        return generate_daily_synthetic(
            start=start,
            duration_hours=duration_hours,
            vehicles_per_day=50 if vehicles_per_day is None else vehicles_per_day,
            seed=seed,
            operations=operations,
        )
    if mode == "enterprise_simulation":
        if vehicles_per_day is not None:
            raise ValueError("整批仿真使用版本化车池，请勿叠加日均车数")
        if operations is not None:
            raise ValueError("整批仿真作业参数已在版本化配置中声明，请勿叠加小样例参数")
        from .enterprise_simulation import generate

        return generate(
            start=start,
            duration_hours=duration_hours,
            reference_kind=reference_kind,
            reference_start=reference_start,
        )
    if mode == "small_example":
        return generate_small_example(
            start=start,
            duration_hours=duration_hours,
            vehicles_per_day=1 if vehicles_per_day is None else vehicles_per_day,
            seed=seed,
            operations=operations,
        )
    if mode != "enterprise_history":
        raise ValueError("不支持的计划生成模式")
    if vehicles_per_day is not None:
        raise ValueError("企业历史需求不能用固定日均车数代替可用车池；请选择小样例或补齐明确车池")
    from .precompute_enterprise import generate_demand

    return generate_demand(
        start=start,
        duration_hours=duration_hours,
        reference_kind=reference_kind,
        reference_start=reference_start,
    )
