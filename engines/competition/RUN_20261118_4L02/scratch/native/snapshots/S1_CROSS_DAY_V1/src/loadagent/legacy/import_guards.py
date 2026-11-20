# -*- coding: utf-8 -*-
"""Input guards for upload flows."""

from __future__ import annotations

from typing import Iterable


VEHICLE_COLUMN_HINTS = {
    "vehicle_id",
    "vehicle_type",
    "车辆编号",
    "车辆id",
    "车型",
    "车长",
    "车宽",
    "车高",
    "内长",
    "内宽",
    "内高",
    "载重",
    "最大载重",
    "额定载重",
    "适用场景",
    "参考车型",
    "车辆说明",
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
    "typical_cost_min",
    "typical_cost_max",
    "rain_protection",
    "rear_door_only",
}

CARGO_COLUMN_HINTS = {
    "cargo_id",
    "货物编号",
    "货物名称",
    "目的地",
    "类别",
    "order_id",
    "destination",
    "length_cm",
    "width_cm",
    "height_cm",
    "weight_kg",
    "fragile",
    "can_rotate",
    "can_stack",
    "unload_seq",
}


def _normalize_column(column: object) -> str:
    text = str(column or "").strip().lower()
    for token in ["(cm)", "（cm）", "(kg)", "（kg）", "cm", "kg"]:
        text = text.replace(token, "")
    return text.strip()


def looks_like_vehicle_table(columns: Iterable[object]) -> bool:
    """Return True when uploaded columns look like a vehicle/master table."""
    normalized = {_normalize_column(column) for column in columns}
    vehicle_hits = len(normalized & VEHICLE_COLUMN_HINTS)
    cargo_hits = len(normalized & CARGO_COLUMN_HINTS)

    if {"vehicle_id", "vehicle_type"} <= normalized:
        return True
    if {"车辆编号", "车型"} <= normalized:
        return True
    if {"vehicle_type", "inner_length_cm", "inner_width_cm", "inner_height_cm"} <= normalized:
        return True
    if vehicle_hits >= 3 and cargo_hits < 3:
        return True
    return False
