"""固定社会车辆车型库的只读校验与运行时适配。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pandas as pd


SOURCE_REQUIRED_COLUMNS = (
    "vehicle_id",
    "vehicle_type",
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
    "notes",
)
CAPACITY_COLUMNS = (
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
)
RUNTIME_COLUMNS = [
    "vehicle_type_id",
    "vehicle_type_name",
    "vehicle_type",
    *CAPACITY_COLUMNS,
    "notes",
]
CSV_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "gbk")


def _finite_positive(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _blocked(error: str) -> dict:
    return {
        "status": "blocked",
        "errors": [error],
        "warnings": [],
        "vehicle_type_df": pd.DataFrame(columns=RUNTIME_COLUMNS),
        "rejected_vehicle_df": pd.DataFrame(columns=[*SOURCE_REQUIRED_COLUMNS, "rejection_codes"]),
        "metrics": {
            "total_vehicle_types": 0,
            "valid_vehicle_types": 0,
            "invalid_vehicle_types": 0,
        },
    }


def load_fixed_social_vehicle_master(path: str | Path) -> dict:
    """只读加载固定车型库，并生成 daily_vehicle_pool 可消费的适配副本。"""
    source = Path(path)
    if not source.is_file():
        return _blocked("fixed_vehicle_master_not_found")
    frame = None
    for encoding in CSV_ENCODINGS:
        try:
            frame = pd.read_csv(source, dtype=str, keep_default_na=False, encoding=encoding)
            break
        except UnicodeError:
            continue
        except (OSError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
            return _blocked(f"fixed_vehicle_master_read_failed:{type(exc).__name__}")
    if frame is None:
        return _blocked("fixed_vehicle_master_read_failed:UnicodeDecodeError")

    missing = [column for column in SOURCE_REQUIRED_COLUMNS if column not in frame.columns]
    if missing:
        result = _blocked(f"missing_required_columns:{','.join(missing)}")
        result["metrics"]["total_vehicle_types"] = len(frame)
        return result

    ids = frame["vehicle_id"].astype(str).str.strip()
    duplicate_ids = set(ids[ids.duplicated(keep=False)])
    valid_records: list[dict] = []
    rejected_records: list[dict] = []
    for _, row in frame.iterrows():
        vehicle_type_id = str(row["vehicle_id"]).strip()
        codes: list[str] = []
        if not vehicle_type_id:
            codes.append("missing_vehicle_id")
        elif vehicle_type_id in duplicate_ids:
            codes.append("duplicate_vehicle_id")
        capacities = {column: _finite_positive(row[column]) for column in CAPACITY_COLUMNS}
        if any(value is None for value in capacities.values()):
            codes.append("invalid_vehicle_type_capacity")
        if codes:
            rejected = row.to_dict()
            rejected["rejection_codes"] = ",".join(codes)
            rejected_records.append(rejected)
            continue
        vehicle_type_name = str(row["vehicle_type"]).strip()
        valid_records.append(
            {
                "vehicle_type_id": vehicle_type_id,
                "vehicle_type_name": vehicle_type_name,
                "vehicle_type": vehicle_type_name,
                **capacities,
                "notes": str(row["notes"]).strip(),
            }
        )

    valid = pd.DataFrame(valid_records, columns=RUNTIME_COLUMNS)
    rejected = pd.DataFrame(rejected_records, columns=[*SOURCE_REQUIRED_COLUMNS, "rejection_codes"])
    invalid_count = len(rejected)
    return {
        "status": "ok" if invalid_count == 0 and not valid.empty else "blocked",
        "errors": []
        if invalid_count == 0 and not valid.empty
        else ["invalid_fixed_vehicle_master_records"],
        "warnings": [],
        "vehicle_type_df": valid,
        "rejected_vehicle_df": rejected,
        "metrics": {
            "total_vehicle_types": len(frame),
            "valid_vehicle_types": len(valid),
            "invalid_vehicle_types": invalid_count,
        },
    }
