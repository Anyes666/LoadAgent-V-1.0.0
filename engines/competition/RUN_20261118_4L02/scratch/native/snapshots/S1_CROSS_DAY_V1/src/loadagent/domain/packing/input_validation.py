"""Deterministic validation for Planner's public CSV contract."""

from __future__ import annotations

import math

import pandas as pd


CARGO_REQUIRED_COLUMNS = {
    "cargo_id",
    "length_cm",
    "width_cm",
    "height_cm",
    "weight_kg",
    "fragile",
    "can_rotate",
    "can_stack",
    "unload_seq",
}
VEHICLE_REQUIRED_COLUMNS = {
    "vehicle_id",
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
}

_CARGO_POSITIVE_COLUMNS = ("length_cm", "width_cm", "height_cm", "weight_kg")
_VEHICLE_POSITIVE_COLUMNS = (
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
)
_BOOLEAN_VALUES = {"yes", "no", "true", "false", "1", "0"}
_TRUE_BOOLEAN_VALUES = {"yes", "true", "1"}
_FALSE_BOOLEAN_VALUES = {"no", "false", "0"}


def parse_bool(value, *, default: bool = False) -> bool:
    """按公开输入契约解析布尔值；非法或缺失值使用显式默认值。"""
    normalized = str(value).strip().lower()
    if normalized in _TRUE_BOOLEAN_VALUES:
        return True
    if normalized in _FALSE_BOOLEAN_VALUES:
        return False
    return default


def _missing(columns, required: set[str]) -> list[str]:
    return sorted(required - set(columns))


def _invalid_positive_rows(frame: pd.DataFrame, columns: tuple[str, ...]) -> list[str]:
    invalid = []
    for column in columns:
        values = pd.to_numeric(frame[column], errors="coerce")
        mask = values.isna() | ~values.map(math.isfinite) | (values <= 0)
        if mask.any():
            invalid.append(column)
    return invalid


def validate_planner_inputs(cargo_df: pd.DataFrame, vehicle_df: pd.DataFrame) -> list[str]:
    """Return stable public validation codes; an empty list means valid input."""
    errors: list[str] = []
    missing_cargo = _missing(cargo_df.columns, CARGO_REQUIRED_COLUMNS)
    missing_vehicle = _missing(vehicle_df.columns, VEHICLE_REQUIRED_COLUMNS)
    if missing_cargo:
        errors.append("cargo_missing_columns:" + ",".join(missing_cargo))
    if missing_vehicle:
        errors.append("vehicle_missing_columns:" + ",".join(missing_vehicle))
    if errors:
        return errors

    cargo_ids = cargo_df["cargo_id"].astype("string").str.strip()
    vehicle_ids = vehicle_df["vehicle_id"].astype("string").str.strip()
    if cargo_ids.isna().any() or (cargo_ids == "").any():
        errors.append("cargo_id_missing")
    if cargo_ids.duplicated().any():
        errors.append("cargo_id_duplicate")
    if vehicle_ids.isna().any() or (vehicle_ids == "").any():
        errors.append("vehicle_id_missing")
    if vehicle_ids.duplicated().any():
        errors.append("vehicle_id_duplicate")

    invalid_cargo = _invalid_positive_rows(cargo_df, _CARGO_POSITIVE_COLUMNS)
    invalid_vehicle = _invalid_positive_rows(vehicle_df, _VEHICLE_POSITIVE_COLUMNS)
    if invalid_cargo:
        errors.append("cargo_non_positive_or_non_numeric:" + ",".join(invalid_cargo))
    if invalid_vehicle:
        errors.append("vehicle_non_positive_or_non_numeric:" + ",".join(invalid_vehicle))

    unload = pd.to_numeric(cargo_df["unload_seq"], errors="coerce")
    if unload.isna().any() or ~unload.map(math.isfinite).all() or (unload < 0).any():
        errors.append("cargo_unload_seq_invalid")
    for column in ("fragile", "can_rotate", "can_stack"):
        values = cargo_df[column].astype("string").str.strip().str.lower()
        if values.isna().any() or not values.isin(_BOOLEAN_VALUES).all():
            errors.append(f"cargo_boolean_invalid:{column}")
    if "quantity" in cargo_df:
        quantity = pd.to_numeric(cargo_df["quantity"], errors="coerce")
        invalid_quantity = (
            quantity.isna() | ~quantity.map(math.isfinite) | (quantity <= 0) | (quantity % 1 != 0)
        )
        if invalid_quantity.any():
            errors.append("cargo_quantity_invalid")
        elif (quantity != 1).any():
            errors.append("cargo_quantity_requires_piece_expansion")
    return errors
