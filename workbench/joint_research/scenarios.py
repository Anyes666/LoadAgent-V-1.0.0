"""Versioned synthetic four-line worlds, with the historical simulation fleet and tariff."""

import hashlib
import json
import math
import random
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

from warehouse_execution.competition_docks.economic_20h.fleet import QUOTES, ROUTE_KM, TARIFF_VERSION, TRUCKS
from workbench.competition.input import LANES


SCHEMA_VERSION = "J12-WORLD-1"
PROFILE_VERSION = "J12-PROFILE-1"
TEMPLATE_FILE = Path(__file__).resolve().parents[2] / "reference/joint_research/packaging_templates.json"
PHYSICAL = ("l", "w", "h", "kg", "rotate", "top_load_kg", "can_stack", "group")
POLICIES = ("never", "necessary", "allowed")
SCALES = ("four", "structure", "target", "stress")
QUALITIES = ("accurate", "coarse", "biased")
# Each period jointly changes cadence, admissible slack and composition. Seeds index separate traces.
PERIOD_PROFILES = {
    "dev": {"spacing": 92, "peak_spacing": 28, "slack": [425, 705], "wide_share": 0.15},
    "validation": {"spacing": 82, "peak_spacing": 33, "slack": [400, 675], "wide_share": 0.19},
    "holdout": {"spacing": 104, "peak_spacing": 23, "slack": [385, 655], "wide_share": 0.22},
}
FEES = {
    "booking_cents": 1200, "stop_cents": 5000, "load_hu_cents": 160,
    "unload_hu_cents": 140, "origin_wait_cents_per_min": 200,
    "node_wait_cents_per_min": 100, "overflow_cents_per_hu_min": 3,
    "split_cents": 1800, "rework_cents_per_hu": 900, "late_cents_per_min": 10,
    "exception_cents": 50000, "cancel_cents": 3000,
}


@lru_cache(maxsize=1)
def _template_file():
    return json.loads(TEMPLATE_FILE.read_text(encoding="utf-8"))


def cargo_templates():
    """Public nominal records. Callers can edit returned copies without changing future worlds."""
    return deepcopy(_template_file())


def _rng(seed, *keys):
    data = json.dumps([seed, *keys], ensure_ascii=False, separators=(",", ":")).encode()
    return random.Random(int.from_bytes(hashlib.sha256(data).digest()[:16], "big"))


def _line_key(lane, replica):
    return lane if replica == 0 else f"{lane}·模拟{replica + 1}"


def _line(lane, index, replica, scale):
    key = _line_key(lane, replica)
    count = 2 if index in (0, 2, 3) else 1
    nodes = [f"{key}/研究网点{seq + 1}" for seq in range(count)]
    # Total duration is a synthetic driving time. No historical departure or arrival is replayed.
    trunk = math.ceil(60 * ROUTE_KM[lane] / 70)
    travel = [trunk - 50, 50] if count == 2 else [trunk]
    window = [360, 1380] if scale == "stress" else [0, 1440]
    return {
        "id": key, "dock": f"D{4 * replica + index + 1:02d}",
        "base_route": lane, "nodes": nodes, "travel": travel,
        "node_windows": {n: window.copy() for n in nodes},
        "prices": QUOTES[lane].copy(), "currency": "CNY", "quote_version": TARIFF_VERSION,
        "route_version": "J12-STOPS-1", "route_km_profile": ROUTE_KM[lane],
        "dock_map_source": "existing_simulation" if replica == 0 else "synthetic",
    }


def _vehicles(lines):
    result = []
    for key, vehicle in TRUCKS.items():
        length = vehicle["length_cm"] * 10
        payload = vehicle["max_kg"]
        result.append({
            "id": key, "l": length, "w": vehicle["width_cm"] * 10,
            "h": vehicle["height_cm"] * 10, "kg": payload,
            "rated_m3": vehicle["rated_m3"], "effective_m3": vehicle["max_m3"],
            "door_w": 2400, "door_h": 2900, "door_position": "rear_x0",
            "floor_max_kg_m2": 4000, "axles": {
                "x_mm": [0.2 * length, 0.8 * length], "tare_kg": [0.15 * payload] * 2,
                "limits_kg": [0.9 * payload] * 2, "minimum_kg": [0, 0],
            }, "load_model_source": "synthetic",
            "price": QUOTES[LANES[0]][key], "price_by_line": {ln["id"]: ln["prices"][key] for ln in lines},
            "lead_min": 30, "spec_version": "J12-VEHICLE-1", "quote_version": TARIFF_VERSION,
        })
    return result


def _settings(scale, peak):
    multiplier = 6 if scale == "target" else 1
    tight = scale == "stress"
    return {
        "review_min": 30, "tail_minutes": 10080, "lead_min": 30,
        "staging_slots": (58 if peak else 92) * multiplier,
        "yard_slots": (2 if peak else 4) * multiplier,
        "forklifts": (1 if peak else 3) * multiplier, "crews": (2 if peak else 3) * multiplier,
        "standard_forklift_max_kg": 2500, "heavy_forklifts": 1, "forklift_max_kg": 16000,
        "node_lift_max_kg": 16000,
        "booking_slots": (4 if peak else 8) * multiplier, "node_servers": 1,
        "shift_open": 0, "shift_close": 840 if tight else 1440,
        "node_open": 360 if tight else 0, "node_close": 1380 if tight else 1440,
        "origin_free_min": 30, "node_free_min": 15, **FEES,
    }


def _observations(hu, quality):
    observed = {k: hu[k] for k in PHYSICAL}
    if quality == "coarse":
        for key in ("l", "w", "h"):
            observed[key] = 100 * math.ceil(hu[key] / 100)
    elif quality == "biased" and hu["template_id"] in {"SENSITIVE", "WIDE", "WRAPPED"}:
        for key in ("l", "w"):
            observed[key] = max(1, hu[key] - 120)
    return observed


def _build_order(seed, family, scale, period, quality, split_mode, lines, i, copy_id, seq):
    lane = LANES[i]
    source = f"{i + 1:02d}-{copy_id:02d}-{seq + 1:02d}"
    order_id = f"O-{source}"
    # The structure test repartitions the same four streams, preserving HU mix and timing.
    replica = seq // 2 if scale == "structure" else copy_id
    line = lines[_line_key(lane, replica)]
    physical = _rng(seed, period, source, "goods")
    arrivals = _rng(seed, period, source, "arrival")
    wave = _rng(seed, period, copy_id, seq // 3, "station-wave")
    profile = PERIOD_PROFILES[period]
    compressed = family == "peak" or scale == "stress"
    spacing = profile["peak_spacing"] if compressed else profile["spacing"]
    phase = (0 if compressed else 12 * (i + copy_id % 3))
    arrival = 10 + phase + (seq // 3) * spacing + wave.randrange(6) + arrivals.randrange(9 if compressed else 24)
    node_index = seq % len(line["nodes"])
    node = line["nodes"][node_index]
    due = arrival + sum(line["travel"][:node_index + 1]) + arrivals.randint(*profile["slack"])
    # A declared three-HU machine order exceeds every vehicle's payload in aggregate.
    heavy = i == 0 and seq == 4
    policy = ("necessary" if heavy else POLICIES[(seq + 2 * i) % len(POLICIES)])
    if split_mode != "mixed":
        policy = split_mode
    count = 3 if heavy else physical.choice((1, 2, 2, 2, 3, 3, 4))
    order = {
        "id": order_id, "line": line["id"], "node": node, "due": due,
        "ultimate_destination": f"{lane}/模拟收货地{node_index + 1}", "eligible_line_ids": [line["id"]],
        "split": policy, "min_qty": 1, "max_parts": 1 if policy == "never" else count,
        "max_gap": 10080, "total_hus": count, "quantity": count, "quantity_unit": "HU",
        "cross_line_allowed": False, "revenue_cents": None, "rule_version": "J12-SPLIT-1",
        "source": "synthetic",
    }
    catalog = {t["id"]: t for t in _template_file()["templates"]}
    hus = []
    for j in range(count):
        if heavy:
            kind = "MACHINE"
        else:
            # One order is a single merchandise family; food/odor conflicts remain inter-order.
            product = _rng(seed, period, source, "product").random()
            if product < 0.13:
                kind = "FOOD"
            elif product < 0.23:
                kind = "ODOR"
            elif product < 0.23 + profile["wide_share"]:
                kind = "WIDE"
            else:
                kind = physical.choice(("WRAPPED", "WRAPPED", "CASE", "SENSITIVE"))
        nominal = catalog[kind]
        item_arrival = arrival + (arrivals.randrange(0, 25) if j else 0)
        ready = item_arrival + arrivals.randint(4, 18)
        known = ready + arrivals.choice((0, 2, 5, 10))
        item = {
            "id": f"H-{source}-{j + 1:02d}", "order_id": order_id, "node": node, "qty": 1,
            "quantity_unit": "HU", "template_id": kind, "template_version": nominal["version"],
            "packaging": nominal["packaging"], "fragile": nominal["fragile"], "special_class": "normal",
            "arrival": item_arrival, "ready": ready, "known": known,
            "physical_source": "synthetic", "observation_source": "synthetic",
            "observation_basis": quality, "observation_version": "J12-OBS-1",
            "mass_certified": True, "dimensions_certified": quality == "accurate",
            "rotate": nominal["rotate"], "top_load_kg": nominal["top_load_kg"],
            "can_stack": nominal["can_stack"], "group": nominal["group"],
        }
        for key in ("l", "w", "h"):
            item[key] = nominal[key] + physical.choice((-30, -10, 0, 20, 40))
        item["kg"] = round(nominal["kg"] * physical.uniform(0.97, 1.04))
        item["observed"] = _observations(item, quality)
        hus.append(item)
    return order, hus


def make_world(seed=101, family="normal", scale="four", quality="accurate", split_mode="mixed", period="dev"):
    """Generate one external trajectory. No strategy or execution module is called."""
    if type(seed) is not int:
        raise ValueError("seed 须为整数")
    for label, value, allowed in (
        ("family", family, ("normal", "peak")), ("scale", scale, SCALES),
        ("quality", quality, QUALITIES), ("split_mode", split_mode, ("mixed", *POLICIES)),
        ("period", period, PERIOD_PROFILES),
    ):
        if value not in allowed:
            raise ValueError(f"{label}={value!r} 不在支持范围内")
    replicas = 1 if scale == "four" else 6
    lines = [_line(lane, i, n, scale) for n in range(replicas) for i, lane in enumerate(LANES)]
    by_line = {line["id"]: line for line in lines}
    orders, hus = [], []
    streams = 6 if scale in ("target", "stress") else 1
    for copy_id in range(streams):
        for i in range(len(LANES)):
            for seq in range(12):
                order, items = _build_order(seed, family, scale, period, quality, split_mode,
                                            by_line, i, copy_id, seq)
                orders.append(order)
                hus.extend(items)
    return {
        "schema_version": SCHEMA_VERSION, "profile_version": PROFILE_VERSION,
        "mode": "SIMULATION", "seed": seed, "family": family, "scale": scale,
        "quality": quality, "split_mode": split_mode, "period": period,
        "lines": lines, "vehicles": _vehicles(lines), "orders": orders, "hus": hus,
        "settings": _settings(scale, family == "peak" or scale == "stress"),
        "provenance": {
            "business_facts": "four existing line IDs and dedicated dock mapping",
            "reused_simulation": TARIFF_VERSION, "template_set": "J12-PACKAGE-1",
            "observation_regime": quality, "source_class": "synthetic",
            "units": {"length": "mm", "mass": "kg", "time": "min", "cash": "CNY cents", "qty": "HU"},
        },
    }


def _unique(rows, label):
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{label} 须为非空列表")
    by_id = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            raise ValueError(f"{label} 记录缺有效 id")
        if row["id"] in by_id:
            raise ValueError(f"{label} 重复 id {row['id']}")
        by_id[row["id"]] = row
    return by_id


def _integer(value, label, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label} 须为不小于 {minimum} 的整数")


def _number(value, label, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(f"{label} 数值或单位无效")


def validate_world(world):
    """Reject malformed contracts. Count missing/unknown information separately from numeric zero."""
    if not isinstance(world, dict) or world.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("schema_version 不是 J12-WORLD-1")
    line_by_id, vehicles, orders, hus = (
        _unique(world.get(k), k) for k in ("lines", "vehicles", "orders", "hus")
    )
    manual = []
    for line in line_by_id.values():
        nodes = line.get("nodes")
        if not isinstance(nodes, list) or not nodes or any(not isinstance(n, str) or not n for n in nodes):
            raise ValueError(f"{line['id']} 缺少合法有序网点")
        if len(nodes) != len(set(nodes)) or not line.get("dock"):
            raise ValueError(f"{line['id']} 站序重复或月台缺失")
        if len(nodes) != len(line.get("travel", [])):
            raise ValueError(f"{line['id']} 路段时间数与站序不同")
        for minutes in line["travel"]:
            _integer(minutes, f"{line['id']}.travel", 1)
        for node in nodes:
            window = line.get("node_windows", {}).get(node)
            if not isinstance(window, (list, tuple)) or len(window) != 2 or any(
                type(t) is not int or t < 0 or t > 1440 for t in window
            ) or window[0] == window[1]:
                raise ValueError(f"{line['id']}.{node} 每日窗口无效")
        for vehicle_id in vehicles:
            _integer(line.get("prices", {}).get(vehicle_id), f"{line['id']}/{vehicle_id} 报价")
    if len({line["dock"] for line in line_by_id.values()}) != len(line_by_id):
        raise ValueError("不同专线使用了同一专属月台")
    for vehicle in vehicles.values():
        for k in ("l", "w", "h", "door_w", "door_h", "kg"):
            _number(vehicle.get(k), f"{vehicle['id']}.{k}", positive=True)
        if vehicle["door_w"] > vehicle["w"] or vehicle["door_h"] > vehicle["h"]:
            raise ValueError(f"{vehicle['id']} 门洞大于内廓")
    totals = {oid: 0 for oid in orders}
    for oid, order in orders.items():
        line = line_by_id.get(order.get("line"))
        if not line:
            raise ValueError(f"{oid}.line 缺失或未知；需要受控专线路由")
        if order.get("node") is None:
            manual.append({"id": oid, "field": "node", "action": "manual"})
        elif order["node"] not in line["nodes"]:
            raise ValueError(f"{oid}.node 不属于该线")
        split = order.get("split")
        if split in (None, "unknown"):
            manual.append({"id": oid, "field": "split", "action": "whole_order_only"})
        elif split not in POLICIES:
            raise ValueError(f"{oid}.split 政策无效")
        if order.get("cross_line_allowed") or order.get("eligible_line_ids", [line["id"]]) != [line["id"]]:
            raise ValueError(f"{oid} 跨线选择超出此合同的已实现动作")
        for k in ("min_qty", "max_parts", "total_hus"):
            _integer(order.get(k), f"{oid}.{k}", 1)
        _integer(order.get("max_gap"), f"{oid}.max_gap")
        _integer(order.get("due"), f"{oid}.due")
        if order.get("quantity_unit", "HU") != "HU" or order.get("quantity", order["total_hus"]) != order["total_hus"]:
            raise ValueError(f"{oid} 履约计量须与原始 HU 数一致")
        if order["min_qty"] > order["total_hus"]:
            raise ValueError(f"{oid}.min_qty 超出原订单数量")
    for hid, hu in hus.items():
        oid = hu.get("order_id")
        if oid not in totals:
            raise ValueError(f"{hid}.order_id 未登记")
        if hu.get("qty", 1) != 1 or type(hu.get("qty", 1)) is not int:
            raise ValueError(f"{hid} 须为一个完整 HU")
        if hu.get("node") != orders[oid].get("node"):
            raise ValueError(f"{hid}.node 与所属原订单不一致")
        for k in ("arrival", "ready", "known"):
            _integer(hu.get(k), f"{hid}.{k}")
        if hu["arrival"] > hu["ready"]:
            raise ValueError(f"{hid}.ready 早于外部到场")
        if hu.get("special_class") != "normal":
            manual.append({"id": hid, "field": "special_class", "action": "manual"})
        for view, row in (("truth", hu), ("observed", hu.get("observed"))):
            if not isinstance(row, dict):
                raise ValueError(f"{hid}.{view} 缺少字段表，未知值请显式填 null")
            for k in PHYSICAL:
                # Missing keys must not be interpreted as permission to read hidden values.
                if k not in row:
                    raise ValueError(f"{hid}.{view}.{k} 未提供；未知请显式填 null")
                value = row[k]
                if value is None or (k == "group" and value == "unknown"):
                    manual.append({"id": hid, "field": f"{view}.{k}", "action": "manual"})
                elif k in ("l", "w", "h", "kg", "top_load_kg"):
                    _number(value, f"{hid}.{view}.{k}", positive=k != "top_load_kg")
                elif k in ("rotate", "can_stack") and type(value) is not bool:
                    raise ValueError(f"{hid}.{view}.{k} 须为布尔值或 null")
                elif k == "group" and value not in ("ordinary", "odor", "food"):
                    raise ValueError(f"{hid}.{view}.group 没有已登记相容规则")
        totals[oid] += 1
    for oid, n in totals.items():
        if n != orders[oid]["total_hus"]:
            raise ValueError(f"{oid} 声明 {orders[oid]['total_hus']} HU，轨迹实际 {n} HU")
    settings = world.get("settings", {})
    for k in ("review_min", "tail_minutes", "staging_slots", "yard_slots", "crews", "forklifts", "booking_slots", "node_servers"):
        _integer(settings.get(k), f"settings.{k}", 1)
    for k in FEES:
        _integer(settings.get(k), f"settings.{k}")
    for k in ("standard_forklift_max_kg", "forklift_max_kg", "node_lift_max_kg"):
        _number(settings.get(k), f"settings.{k}", positive=True)
    _integer(settings.get("heavy_forklifts"), "settings.heavy_forklifts")
    if settings["heavy_forklifts"] > settings["forklifts"] or settings["standard_forklift_max_kg"] > settings["forklift_max_kg"]:
        raise ValueError("重型叉车数量或设备额载与总设备池不一致")
    return {
        "schema_version": SCHEMA_VERSION, "lines": len(line_by_id), "docks": len(line_by_id),
        "orders": len(orders), "hus": len(hus), "unknown_or_review": manual,
    }


def load_world(path):
    """Import the same verified JSON contract used by all research strategies."""
    from .scenarios_sources import HU_FIELDS, observed_provenance

    with Path(path).open(encoding="utf-8-sig") as stream:
        world = json.load(stream)
    validate_world(world)
    # A real owner must explicitly approve each split permission and merchandise class.
    for order in world["orders"]:
        if order.get("split") in (None, "unknown"):
            order["split"] = "never"
            order["split_basis"] = "conservative_unknown"
            order["max_parts"] = 1
    for hu in world["hus"]:
        if hu.get("special_class") is None:
            hu["special_class"] = "unknown"
        for view in (hu, hu["observed"]):
            if view["group"] == "unknown":
                view["group"] = None
        if hu.get("field_meta"):
            # All-or-nothing observation model: publish at the last required field's known time.
            field_times = [observed_provenance(hu, k)["known_at"] for k in HU_FIELDS]
            for t in field_times:
                _integer(t, f"{hu['id']}.field_meta.known_at")
            hu["known"] = max(hu["known"], *field_times)
    return world
