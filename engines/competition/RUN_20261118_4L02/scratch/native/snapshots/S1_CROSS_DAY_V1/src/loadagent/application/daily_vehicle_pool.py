"""演示型当天具体车辆池审计与 Planner 适配。

本模块只处理受控演示数据，不代表车辆已经通过正式派车核验。
"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd


POOL_REQUIRED_COLUMNS = (
    "vehicle_id",
    "vehicle_type_id",
    "available_today",
    "fixed_cost",
)
TYPE_REQUIRED_COLUMNS = (
    "vehicle_type_id",
    "vehicle_type",
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
)
PLANNER_COLUMNS = [
    "vehicle_id",
    "vehicle_type_id",
    "vehicle_type",
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
    "fixed_cost",
    "location",
    "notes",
]
DEMO_WARNING = "demo_vehicle_data_not_for_dispatch"


def _empty_valid_frame() -> pd.DataFrame:
    return pd.DataFrame(columns=PLANNER_COLUMNS)


def _empty_rejected_frame(pool: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(columns=[*pool.columns, "rejection_codes"])


def _parse_available(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text == "true":
        return True
    if text == "false":
        return False
    return None


def _finite_nonnegative(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _finite_positive(value: Any) -> float | None:
    number = _finite_nonnegative(value)
    if number is None or number <= 0:
        return None
    return number


def _base_result(pool: pd.DataFrame) -> dict:
    return {
        "status": "blocked",
        "errors": [],
        "warnings": [DEMO_WARNING],
        "valid_vehicle_df": _empty_valid_frame(),
        "rejected_vehicle_df": _empty_rejected_frame(pool),
        "metrics": {
            "total_vehicle_count": len(pool),
            "available_vehicle_count": 0,
            "unavailable_vehicle_count": 0,
            "invalid_vehicle_count": 0,
            "unknown_vehicle_type_count": 0,
        },
    }


def audit_daily_vehicle_pool(
    vehicle_pool_df: pd.DataFrame,
    vehicle_type_df: pd.DataFrame,
) -> dict:
    """审计演示车辆池，并输出可供 Planner 使用的当天具体车辆。"""
    pool = vehicle_pool_df.copy() if isinstance(vehicle_pool_df, pd.DataFrame) else pd.DataFrame()
    types = vehicle_type_df.copy() if isinstance(vehicle_type_df, pd.DataFrame) else pd.DataFrame()
    result = _base_result(pool)

    missing_pool = [column for column in POOL_REQUIRED_COLUMNS if column not in pool.columns]
    missing_types = [column for column in TYPE_REQUIRED_COLUMNS if column not in types.columns]
    if missing_pool or missing_types:
        if missing_pool:
            result["errors"].append(f"missing_required_columns:{','.join(missing_pool)}")
        if missing_types:
            result["errors"].append(f"missing_vehicle_type_columns:{','.join(missing_types)}")
        return result

    type_ids = types["vehicle_type_id"].astype(str).str.strip()
    unique_type_mask = ~type_ids.duplicated(keep=False) & type_ids.ne("")
    type_lookup = {
        type_id: row
        for type_id, (_, row) in zip(type_ids[unique_type_mask], types[unique_type_mask].iterrows())
    }
    vehicle_ids = pool["vehicle_id"].astype(str).str.strip()
    duplicated_ids = set(vehicle_ids[vehicle_ids.duplicated(keep=False)])
    valid_records: list[dict] = []
    rejected_records: list[dict] = []
    unavailable_count = 0
    invalid_count = 0
    unknown_type_count = 0

    for index, row in pool.iterrows():
        record = row.to_dict()
        vehicle_id = str(row.get("vehicle_id", "")).strip()
        vehicle_type_id = str(row.get("vehicle_type_id", "")).strip()
        rejection_codes: list[str] = []

        if not vehicle_id:
            rejection_codes.append("missing_vehicle_id")
        elif vehicle_id in duplicated_ids:
            rejection_codes.append("duplicate_vehicle_id")

        available = _parse_available(row.get("available_today"))
        if available is None:
            rejection_codes.append("invalid_available_today")

        fixed_cost = _finite_nonnegative(row.get("fixed_cost"))
        if fixed_cost is None:
            rejection_codes.append("invalid_fixed_cost")

        type_row = type_lookup.get(vehicle_type_id)
        if type_row is None:
            rejection_codes.append("unknown_vehicle_type_id")
            unknown_type_count += 1
        else:
            capacity_values = {
                field: _finite_positive(type_row.get(field))
                for field in (
                    "inner_length_cm",
                    "inner_width_cm",
                    "inner_height_cm",
                    "max_weight_kg",
                )
            }
            if any(value is None for value in capacity_values.values()):
                rejection_codes.append("invalid_vehicle_type_capacity")

        if rejection_codes:
            invalid_count += 1
            record["rejection_codes"] = ",".join(dict.fromkeys(rejection_codes))
            rejected_records.append(record)
            continue

        if available is False:
            unavailable_count += 1
            record["rejection_codes"] = "unavailable_today"
            rejected_records.append(record)
            continue

        valid_records.append(
            {
                "vehicle_id": vehicle_id,
                "vehicle_type_id": vehicle_type_id,
                "vehicle_type": str(type_row.get("vehicle_type", "")).strip(),
                "inner_length_cm": float(type_row["inner_length_cm"]),
                "inner_width_cm": float(type_row["inner_width_cm"]),
                "inner_height_cm": float(type_row["inner_height_cm"]),
                "max_weight_kg": float(type_row["max_weight_kg"]),
                "fixed_cost": fixed_cost,
                "location": "" if pd.isna(row.get("location")) else str(row.get("location", "")),
                "notes": "" if pd.isna(row.get("notes")) else str(row.get("notes", "")),
            }
        )

    valid = pd.DataFrame(valid_records, columns=PLANNER_COLUMNS)
    if not valid.empty:
        valid = valid.sort_values("vehicle_id", kind="stable").reset_index(drop=True)
    rejected = pd.DataFrame(rejected_records, columns=[*pool.columns, "rejection_codes"])
    result["valid_vehicle_df"] = valid
    result["rejected_vehicle_df"] = rejected.reset_index(drop=True)
    result["metrics"] = {
        "total_vehicle_count": len(pool),
        "available_vehicle_count": len(valid),
        "unavailable_vehicle_count": unavailable_count,
        "invalid_vehicle_count": invalid_count,
        "unknown_vehicle_type_count": unknown_type_count,
    }
    if valid.empty:
        result["errors"] = ["no_available_valid_vehicle"]
        return result
    result["status"] = "ok"
    return result


def filter_available_vehicles(
    vehicle_pool_df: pd.DataFrame,
    vehicle_type_df: pd.DataFrame,
) -> dict:
    """返回审计后的当天可用具体车辆，保持统一审计返回合同。"""
    return audit_daily_vehicle_pool(vehicle_pool_df, vehicle_type_df)
