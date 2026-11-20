"""Deterministic cargo classification for BlockSpace placement constraints."""

from __future__ import annotations

import pandas as pd


FRAGILE_CATEGORIES = {"fragile", "pressure_sensitive", "易碎", "易碎品", "不承压"}
SPECIAL_CATEGORIES = {"special", "special_packaging", "特殊包装", "异形", "异形货物"}
HEAVY_CATEGORIES = {"heavy", "heavy_goods", "重货", "重型货物"}
STRONG_PACKAGING = {"high", "strong", "reinforced", "高", "高强度", "加固"}


def _normalized(value: object) -> str:
    return str(value or "").strip().lower()


def _is_yes(value: object, default: bool = False) -> bool:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return default
    if isinstance(value, bool):
        return value
    return _normalized(value) in {"yes", "true", "1", "y", "是"}


def _is_no(value: object, default: bool = False) -> bool:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return default
    if isinstance(value, bool):
        return not value
    return _normalized(value) in {"no", "false", "0", "n", "否"}


class CargoClassifier:
    """Add an F/N/S/M cargo class while preserving all source columns."""

    def __init__(self, heavy_threshold_kg: float = 200):
        self.heavy_threshold_kg = float(heavy_threshold_kg)

    def classify_row(self, row: pd.Series | dict) -> str:
        # Versioned carriers supply their own measured gross/top-load contract.
        # The legacy 200kg heuristic describes loose pieces, not carrier frames.
        if row.get('loading_unit_version')=='loading-unit-plan-v2':
            return 'M' if not _is_no(row.get('can_stack')) else 'N'
        category = _normalized(row.get("category", ""))
        fragile = _is_yes(row.get("fragile")) or category in FRAGILE_CATEGORIES
        pressure_sensitive = _is_yes(row.get("pressure_sensitive"))
        if fragile or pressure_sensitive:
            return "S"

        can_stack = not _is_no(row.get("can_stack"), default=False)
        uneven_top = _is_no(row.get("top_flat"), default=False)
        special_packaging = _is_yes(row.get("special_packaging")) or category in SPECIAL_CATEGORIES
        if not can_stack or uneven_top or special_packaging:
            return "N"

        try:
            weight = float(row.get("weight_kg", 0) or 0)
        except (TypeError, ValueError):
            weight = 0.0
        strong_packaging = _normalized(row.get("packaging_strength", "")) in STRONG_PACKAGING
        if can_stack and (
            weight >= self.heavy_threshold_kg or category in HEAVY_CATEGORIES or strong_packaging
        ):
            return "F"
        return "M"

    def classify(self, cargo_df: pd.DataFrame) -> pd.DataFrame:
        result = cargo_df.copy()
        result["cargo_class"] = result.apply(self.classify_row, axis=1)
        return result
