"""Common execution and billing rules for the research contract (minutes, mm, kg, CNY cents)."""
from __future__ import annotations

from collections import Counter
from math import ceil

from warehouse_execution.seven_resources import Calendar

DAY = 1440
PHYSICAL = ("l", "w", "h", "kg", "rotate", "top_load_kg", "can_stack", "group")
DEFAULTS = {
    "review_min": 15, "tail_minutes": 2880, "staging_slots": 80, "yard_slots": 2,
    "forklifts": 2, "crews": 2, "booking_slots": 4, "lead_min": 20,
    "standard_forklift_max_kg": 2500, "heavy_forklifts": 1, "forklift_max_kg": 16000,
    "node_lift_max_kg": 16000,
    "shift_open": 0, "shift_close": DAY, "node_open": 0, "node_close": DAY,
    "node_servers": 1, "origin_free_min": 30, "node_free_min": 15,
    "booking_cents": 1200, "stop_cents": 5000, "load_hu_cents": 160,
    "unload_hu_cents": 140, "origin_wait_cents_per_min": 200,
    "node_wait_cents_per_min": 100, "overflow_cents_per_hu_min": 3,
    "split_cents": 1800, "cancel_cents": 3000, "rework_cents_per_hu": 900,
    "late_cents_per_min": 10, "exception_cents": 50000,
    "load_base_min": 4, "load_min_per_hu": 2, "stack_extra_min": 1,
    "unload_base_min": 3, "unload_min_per_hu": 2,
    "rework_base_min": 4, "rework_min_per_hu": 2,
}

COST_RULES = {
    "procurement": ("trip", "route_vehicle_quote"), "booking": ("trip", "booking_cents"),
    "stop": ("stop", "stop_cents"), "loading": ("HU", "load_hu_cents"),
    "unloading": ("HU", "unload_hu_cents"), "origin_wait": ("min_after_free", "origin_wait_cents_per_min"),
    "node_wait": ("min_after_free", "node_wait_cents_per_min"),
    "overflow": ("HU_min", "overflow_cents_per_hu_min"),
    "split": ("extra_trip_per_order", "split_cents"), "cancel": ("trip", "cancel_cents"),
    "rework": ("HU", "rework_cents_per_hu"), "late": ("order_min_after_due", "late_cents_per_min"),
    "exception": ("incomplete_original_order", "exception_cents"),
}


def at_window(at, duration, window):
    """Earliest continuous daily shift fitting the whole non-preemptive service."""
    begin, end = window
    if not 0 <= begin < DAY or not 0 <= end <= DAY or begin == end:
        raise ValueError(f"无效服务窗 {window}")
    if begin == 0 and end == DAY:
        return at
    if end < begin:
        end += DAY
    if duration > end - begin:
        return None
    day = at // DAY
    for offset in (day - 1, day, day + 1):
        start = max(at, offset * DAY + begin)
        if start + duration <= offset * DAY + end:
            return start
    raise ValueError(f"无法定位服务窗 {window}")


def duration_for_load(placements, settings):
    return (settings["load_base_min"] + len(placements) * settings["load_min_per_hu"]
            + sum(p["z"] > 0 for p in placements) * settings["stack_extra_min"])


def duration_for_unload(placements, settings):
    return (settings["unload_base_min"] + len(placements) * settings["unload_min_per_hu"]
            + sum(p["z"] > 0 for p in placements) * settings["stack_extra_min"])


def pool_choice(calendar, groups, at, duration, window=(0, DAY)):
    """Earliest common slot, one interchangeable server from each resource group."""
    if any(not group for group in groups):
        return None
    while True:
        start = at_window(at, duration, window)
        if start is None:
            return None
        options = [min((calendar.gap([resource], start, duration), resource)
                       for resource in group) for group in groups]
        next_start = max(pair[0] for pair in options)
        if next_start == start:
            return start, [resource for _, resource in options]
        at = next_start


def active_pricing(vehicle, line, t):
    prices = line.get("prices", {})
    price = prices.get(vehicle["id"], vehicle.get("price_by_line", {}).get(line["id"], vehicle["price"]))
    return {**vehicle, "price": price, "quote_version": line.get("quote_version", vehicle.get("quote_version", "SIM-RATE-1")),
            "valid_from": vehicle.get("valid_from", 0),
            "valid_to": vehicle.get("valid_to", 10**10)}


def exact_split_basis(hus, vehicles):
    """A lower bound on known shipped mass/volume must exceed every eligible truck."""
    if not vehicles or not hus:
        return None
    mass = sum(h["kg"] for h in hus if h.get("mass_certified") and isinstance(h.get("kg"), (int, float)))
    # A biased or conservative envelope cannot prove aggregate physical volume.
    volume = sum(h["l"] * h["w"] * h["h"] for h in hus
                 if all(isinstance(h.get(k), (int, float)) for k in ("l", "w", "h"))
                 and h.get("dimensions_certified", False))
    def cubic_limit(vehicle):
        inner = vehicle["l"] * vehicle["w"] * vehicle["h"]
        return min(inner, vehicle.get("effective_m3", float("inf")) * 10**9,
                   vehicle.get("max_m3", float("inf")) * 10**9)
    if all(mass > v["kg"] or volume > cubic_limit(v) for v in vehicles):
        return {"kind": "capacity_lower_bound", "mass_kg": mass, "certified_volume_mm3": volume,
                "eligible_vehicle_ids": [v["id"] for v in vehicles]}
    return None


def split_check(order, n):
    rest = order["remaining_hus"]
    if n <= 0 or n > rest:
        return "order_quantity"
    if order["parts"] + 1 > order.get("max_parts", order["total_hus"]):
        return "max_parts"
    minimum = order.get("min_qty", 1)
    if n < minimum or (0 < rest - n < minimum):
        return "min_qty"
    if n < rest:
        policy = order.get("split", "never")
        if policy not in ("allowed", "necessary"):
            return "indivisible_order"
        if policy == "necessary" and not order.get("necessary_proof"):
            return "necessary_unproved"
        if order["parts"] + 1 >= order.get("max_parts", order["total_hus"]):
            return "last_part_incomplete"
    return None


def percentiles(values):
    vals = sorted(values)
    if not vals:
        return (0, 0, 0)
    return tuple(vals[max(0, ceil(p * len(vals)) - 1)] for p in (.5, .95, 1))


def cost_row(category, object_id, start, end, qty, rate, line, event, *, free=0):
    unit, rule = COST_RULES[category]
    return {"category": category, "object_id": object_id, "start": start, "end": end,
            "quantity": qty, "unit_rate_cents": rate, "amount_cents": qty * rate,
            "unit": unit, "rule": rule, "payer": "transport_organizer",
            "class": "contract_payable", "line": line, "event": event,
            "free_min": free, "version": "SIM-CASH-1"}


def event_peak(spans):
    changes = Counter()
    for start, end in spans:
        if start is not None and end is not None:
            changes[start] += 1
            changes[end] -= 1
    peak = used = 0
    for _, change in sorted(changes.items()):
        used += change
        peak = max(peak, used)
    return peak

