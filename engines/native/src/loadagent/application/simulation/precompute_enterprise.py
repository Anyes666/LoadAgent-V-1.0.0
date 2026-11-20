"""Deterministic private historical demand; unknown operational inputs remain unknown."""

from datetime import datetime, timedelta
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from statistics import median

from src.loadagent.application.realtime.calendar_plan import timestamp
from .precompute_driver import LIMITS

MANIFEST_PATH = Path(__file__).with_name("fixtures") / "enterprise_order_reference_manifest_v2.json"


def load_reference(path=None, *, manifest_path=MANIFEST_PATH):
    configured = path or os.environ.get("LOADAGENT_ENTERPRISE_REFERENCE")
    if not configured:
        raise ValueError(
            "未配置企业逐票参考：请设置LOADAGENT_ENTERPRISE_REFERENCE指向本机已校验的私有参考文件；不会回落到54件小样例"
        )
    try:
        manifest = json.loads(Path(manifest_path).read_text("utf-8"))
        raw = Path(configured).read_bytes()
        if (
            manifest.get("schema") != "enterprise-order-reference-manifest-v2"
            or sha256(raw).hexdigest() != manifest["reference_sha256"]
        ):
            raise ValueError("企业逐票参考版本或哈希不匹配；请重新核对来源，未生成")
        reference = json.loads(raw)
        if reference.get("schema") != "enterprise-order-reference-v2":
            raise ValueError("企业逐票参考格式版本不支持")
        records = reference["records"]
        lower, upper = timestamp(reference["start"]), timestamp(reference["end"])
        keys, total, missing = set(), 0, 0
        for record in records:
            key, quantity = record["source_record_key"], record["quantity"]
            if (
                key in keys
                or not isinstance(key, str)
                or len(key) != 64
                or not lower <= timestamp(record["at"]) < upper
            ):
                raise ValueError("企业参考来源身份重复或时间越界")
            keys.add(key)
            if quantity is None:
                missing += 1
            elif type(quantity) is int and quantity > 0:
                total += quantity
            else:
                raise ValueError("企业件数必须为已知正整数或明确缺失；未补造")
        if (len(records), total, missing) != (
            manifest["record_count"],
            manifest["known_physical_pieces"],
            manifest["missing_quantity_orders"],
        ):
            raise ValueError("企业参考数量与来源登记不一致")
        return reference, manifest
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("企业逐票参考缺失或损坏；未使用小样例替代") from exc


def generate_demand(
    *,
    start,
    duration_hours=24.0,
    reference_kind="typical",
    reference_start=None,
    reference_path=None,
    manifest_path=MANIFEST_PATH,
):
    if (
        isinstance(duration_hours, bool)
        or not isinstance(duration_hours, (int, float))
        or not math.isfinite(duration_hours)
        or duration_hours < 0.5
    ):
        raise ValueError("计划时长须为至少0.5小时的有限数值")
    start = timestamp(start)
    try:
        duration = timedelta(hours=duration_hours)
        end = start + duration
    except OverflowError as exc:
        raise ValueError("计划结束超出日期范围；未截断") from exc
    if reference_kind not in {"typical", "peak_day"}:
        raise ValueError("不支持的企业历史参考选择规则")
    if reference_kind == "peak_day" and duration_hours != 24:
        raise ValueError("历史峰值日模式需要24小时；跨日请选择典型完整窗口")
    reference, manifest = load_reference(reference_path, manifest_path=manifest_path)
    lower, upper = timestamp(reference["start"]), timestamp(reference["end"])
    records = sorted(
        reference["records"], key=lambda r: (timestamp(r["at"]), r["source_record_key"])
    )
    candidates = []
    if reference_start:
        first = timestamp(reference_start)
        if first < lower or first + duration > upper:
            raise ValueError("历史覆盖不足，不能复制一天或截短观察区间")
        candidates = [first]
    else:
        clock = (
            start.timetz()
            if reference_kind == "typical"
            else datetime.min.time().replace(tzinfo=start.tzinfo)
        )
        first = datetime.combine(lower.date(), clock)
        if first < lower:
            first += timedelta(days=1)
        while first + duration <= upper:
            candidates.append(first)
            first += timedelta(days=1)
    if not candidates:
        raise ValueError("企业历史覆盖不足以提取这个完整窗口；未重复或截短数据")
    # Build summaries without N windows times N rows: binary search sorted timestamps.
    from bisect import bisect_left

    times = [timestamp(r["at"]) for r in records]
    pieces = [0]
    for record in records:
        pieces.append(pieces[-1] + (record["quantity"] or 0))
    windows = []
    for at in candidates:
        left, right = bisect_left(times, at), bisect_left(times, at + duration)
        windows.append((at, left, right, pieces[right] - pieces[left]))
    center = median(right - left for _, left, right, _ in windows)
    chosen = min(
        windows,
        key=(lambda w: (-w[3], w[0]))
        if reference_kind == "peak_day"
        else (lambda w: (abs(w[2] - w[1] - center), w[0])),
    )
    historical_start, left, right, _ = chosen
    orders, hourly, provinces, routes = [], {}, {}, {}
    for index, record in enumerate(records[left:right], 1):
        at = start + (timestamp(record["at"]) - historical_start)
        province = record.get("province") or "待核对省份"
        route = record.get("route_key") or "待核对网点"
        order = {
            "order_id": f"SIM-{index:06d}",
            "at": at.isoformat(),
            "quantity": record["quantity"],
            "province": province,
            "route_key": route,
            "handling_units": None,
            "geometry": None,
        }
        orders.append(order)
        hour = int((at - start).total_seconds() // 3600)
        for table, key in ((hourly, hour), (provinces, province), (routes, route)):
            row = table.setdefault(key, {"orders": 0, "known_pieces": 0, "missing_quantity": 0})
            row["orders"] += 1
            row["known_pieces"] += record["quantity"] or 0
            row["missing_quantity"] += record["quantity"] is None
    known = sum(o["quantity"] or 0 for o in orders)
    missing = sum(o["quantity"] is None for o in orders)
    blocks = ["始发地可用车池未确认", "包装几何、重量与装卸单元转换规则未确认"]
    if (
        len(orders) > LIMITS["orders"]
        or known > LIMITS["physical_cargo_units"]
        or len(routes) > LIMITS["lanes"]
    ):
        blocks.append(
            f"当前已验收计算范围为{LIMITS['orders']}票/{LIMITS['physical_cargo_units']}模拟单元/{LIMITS['lanes']}线路；企业规模尚未通过全流程资源验收"
        )
    if missing:
        blocks.append(f"{missing}票缺少已知件数，未填补")
    demand = {
        "contract_version": "loadagent-enterprise-demand-v2",
        "mode": "HISTORICAL_SHIFT_SIMULATION_NOT_FORECAST",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "orders": orders,
        "quantity_meaning": "PHYSICAL_ITEM_COUNT_NOT_HANDLING_UNITS",
        "historical_start": historical_start.isoformat(),
        "historical_end": (historical_start + duration).isoformat(),
        "reference_sha256": manifest["reference_sha256"],
        "selection_rule": reference_kind,
        "physical_execution_allowed": False,
    }
    summary = {
        "orders": len(orders),
        "physical_pieces": known,
        "missing_quantity_orders": missing,
        "handling_units": None,
        "physical_vehicles": None,
        "routes": len(routes),
    }
    return {
        "plan": None,
        "demand": demand,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "summary": summary,
        "summary_checked": summary,
        "executable": False,
        "blocked_reasons": blocks,
        "hourly": [{"hour_offset": key, **value} for key, value in sorted(hourly.items())],
        "provinces": [{"province": key, **value} for key, value in sorted(provinces.items())],
        "routes": [{"route_key": key, **value} for key, value in sorted(routes.items())],
        "warnings": [
            "按企业完整历史窗口逐票平移，保留件数和到场间隔；不是预测或企业现场执行计划。",
            "企业物理件数与装卸单元分别显示；车辆、包装几何及装卸转换未知，不填模拟事实冒充企业数据。",
            "当前派生表字节哈希与旧登记不同；新版本已逐源坐标重验件数和扫描时刻，旧登记保留，字节变化原因尚未查明。",
        ],
    }
