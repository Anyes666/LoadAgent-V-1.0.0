"""Diverse synthetic rectangular packages, not placements or safety evidence.

Four order events represent genuinely different packages. Compatible dimensions
preserve a plausible dense mix without calling or bypassing the real solver.
"""

PROFILE_VERSION = "mixed-size-rectangular-v1"
# Longitudinal grid count and candidate base lengths, in exact centimetres.
VEHICLE_GRIDS = {
    "6.8米": (6, (108, 110)),
    "9.6米": (8, (112, 116)),
    "13.75米": (12, (108, 112)),
    "17.5米": (14, (120, 122)),
}
# (base length multiplier, base width multiplier, height in metres).
# Dense compact crates + ordinary reinforced cases occupy the ground;
# tall low-density cases and flat packages use the remaining height.
PROFILES = {
    "compact_tall_long": ((0.5, 0.5, 0.6), (1, 1, 0.6), (1, 1, 2.2), (2, 1, 0.2)),
    "compact_tall_wide": ((0.5, 0.5, 0.8), (1, 1, 0.8), (1, 1, 2.0), (1, 2, 0.2)),
    "compact_tall_flat": ((0.5, 0.5, 1.0), (1, 1, 1.0), (1, 1, 1.8), (1, 1, 0.2)),
}


def base_dimensions(vehicle):
    rows, lengths = VEHICLE_GRIDS[vehicle["vehicle_type_id"]]
    return [
        (length, width)
        for length in lengths
        for width in (116, 120)
        if rows * length <= vehicle["inner_length_cm"]
        and 2 * width <= vehicle["inner_width_cm"]
        and vehicle["inner_height_cm"] >= 300
        and 0.85 <= rows * 2 * length * width * 300 / 1e6 / vehicle["volume_m3"] <= 0.95
    ]


def piece_count_bounds():
    counts = [
        int(
            sum(
                rows * 2 * share / (a * b)
                for share, (a, b, _) in zip((fraction, 1 - fraction, 1, 1), profile)
            )
        )
        for rows, _ in VEHICLE_GRIDS.values()
        for profile in PROFILES.values()
        for fraction in (0.25, 0.5)
    ]
    return min(counts), max(counts)


def mix_summary(orders):
    dimensions = {(o["unit_length_m"], o["unit_width_m"], o["unit_height_m"]) for o in orders}
    volumes = [a * b * c for a, b, c in dimensions]
    return {
        "dimension_variants": len(dimensions),
        "min_piece_volume_m3": min(volumes) if volumes else 0,
        "max_piece_volume_m3": max(volumes) if volumes else 0,
        "piece_volume_ratio": max(volumes) / min(volumes) if volumes else 0,
    }


def paired_orders(vehicle, rng, prefix, *, profile_id=None):
    """Randomize within bounded profiles; actual loading remains S1 + BlockSpace."""
    profile_id = profile_id if profile_id is not None else rng.choice(tuple(PROFILES))
    if profile_id not in PROFILES:
        raise ValueError("未知合成货物组合")
    choices = base_dimensions(vehicle)
    if not choices:
        raise ValueError("车型尺寸或额定容积与已验证的合成货物组合不兼容")
    length, width = rng.choice(choices)
    rows, _ = VEHICLE_GRIDS[vehicle["vehicle_type_id"]]
    floor = rows * 2
    fraction = rng.choice((0.25, 0.5))
    names = (
        ("合成金属紧凑箱", "合成紧固件密实箱"),
        ("合成五金加固箱", "合成设备方箱"),
        ("合成家纺高箱", "合成轻质家居高箱"),
        ("合成家居扁平包装", "合成板材扁平箱"),
    )
    orders = []
    for i, ((a, b, height), share) in enumerate(
        zip(PROFILES[profile_id], (fraction, 1 - fraction, 1, 1))
    ):
        x, y = length * a / 100, width * b / 100
        orders.append(
            {
                "order_id": f"{prefix}-O{i + 1}",
                "cargo_name": rng.choice(names[i]),
                "quantity": int(floor * share / (a * b)),
                "unit_length_m": x,
                "unit_width_m": y,
                "unit_height_m": height,
                "unit_volume_m3": x * y * height,
                "urgent": False,
                "fragile": False,
                "fresh": False,
                "can_rotate": False,
                "can_stack": True,
                "category": "general",
                "shape": "rectangular",
                "hazardous_status": "non_hazardous",
                "packaging_status": "adequate",
                "load_bearing_status": "adequate",
                "support_status": "adequate",
                "simulation_assumption": "SYNTHETIC_FLAT_STACKABLE_PACKAGING_NOT_FIELD_EVIDENCE",
            }
        )
    target = vehicle["max_weight_kg"] * rng.uniform(0.915, 0.94)
    # These density ranges are synthetic packaging assumptions, not measured goods.
    for order, density in zip(orders[2:], (rng.uniform(55, 60), rng.uniform(120, 135))):
        order["unit_weight_kg"] = round(order["unit_volume_m3"] * density, 4)
    remaining = target - sum(o["quantity"] * o["unit_weight_kg"] for o in orders[2:])
    dense_volume = sum(o["quantity"] * o["unit_volume_m3"] for o in orders[:2])
    orders[0]["unit_weight_kg"] = round(
        max(210, orders[0]["unit_volume_m3"] * remaining / dense_volume * 1.25), 4
    )
    orders[1]["unit_weight_kg"] = round(
        (remaining - orders[0]["quantity"] * orders[0]["unit_weight_kg"]) / orders[1]["quantity"], 4
    )
    if any(o["unit_weight_kg"] < 200 for o in orders[:2]) or any(
        o["unit_weight_kg"] >= 200 for o in orders[2:]
    ):
        raise ValueError("车型载重与合成包装配比不兼容；未降低安全门槛或重抽样")
    return orders
