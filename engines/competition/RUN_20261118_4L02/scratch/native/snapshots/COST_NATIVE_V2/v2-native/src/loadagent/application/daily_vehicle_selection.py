"""当前会话车型选择到今日具体车辆实例的确定性适配。"""

from __future__ import annotations

from collections import Counter
from itertools import combinations_with_replacement
import math
import re
from typing import Any

import pandas as pd


SELECTION_REQUIRED_COLUMNS = (
    "selected",
    "vehicle_type_id",
    "available_count",
    "fixed_cost",
)
CAPACITY_COLUMNS = (
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
)
DAILY_VEHICLE_COLUMNS = [
    "vehicle_id",
    "vehicle_type_id",
    "vehicle_type",
    *CAPACITY_COLUMNS,
    "available_today",
    "fixed_cost",
    "location",
    "notes",
]


def classify_vehicle_group(vehicle_type_name: str) -> str:
    """按车型名称中的明确名义长度生成仅供展示的连续区间。"""
    text = str(vehicle_type_name).lower().replace("米", "m")
    match = re.search(r"(?<!\d)(\d+(?:\.\d+)?)\s*m", text)
    if not match:
        return "other"
    nominal = float(match.group(1))
    if 2 <= nominal < 4:
        return "2-4m"
    if 4 <= nominal < 6:
        return "4-6m"
    if 6 <= nominal < 8:
        return "6-8m"
    if 8 <= nominal < 10:
        return "8-10m"
    return "other"


def build_initial_vehicle_selection(vehicle_type_df: pd.DataFrame) -> pd.DataFrame:
    """建立新 Streamlit 会话的空车型选择表，不读取或写入持久化状态。"""
    types = vehicle_type_df.copy() if isinstance(vehicle_type_df, pd.DataFrame) else pd.DataFrame()
    rows = []
    for _, row in types.sort_values("vehicle_type_id", kind="stable").iterrows():
        name = str(row.get("vehicle_type_name") or row.get("vehicle_type") or "").strip()
        rows.append(
            {
                "selected": False,
                "vehicle_type_id": str(row.get("vehicle_type_id", "")).strip(),
                "vehicle_type_name": name,
                "vehicle_group": classify_vehicle_group(name),
                "inner_length_cm": row.get("inner_length_cm"),
                "inner_width_cm": row.get("inner_width_cm"),
                "inner_height_cm": row.get("inner_height_cm"),
                "max_weight_kg": row.get("max_weight_kg"),
                "available_count": 0,
                "fixed_cost": 0.0,
                "notes": str(row.get("notes", "")),
            }
        )
    return pd.DataFrame(rows)


def _parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text == "true":
        return True
    if text == "false":
        return False
    return None


def _nonnegative_integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0 or not number.is_integer():
        return None
    return int(number)


def _finite_nonnegative(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _finite_positive(value: Any) -> float | None:
    number = _finite_nonnegative(value)
    return number if number is not None and number > 0 else None


def upsert_vehicle_type_selection(
    selection_df: pd.DataFrame,
    vehicle_type_id: str,
    available_count: Any,
    fixed_cost: Any,
) -> dict:
    """在会话选择表中新增或覆盖一个车型，不修改输入表。"""
    selection = selection_df.copy() if isinstance(selection_df, pd.DataFrame) else pd.DataFrame()
    type_id = str(vehicle_type_id).strip()
    if "vehicle_type_id" not in selection.columns or type_id not in set(
        selection["vehicle_type_id"].astype(str).str.strip()
    ):
        return {
            "status": "blocked",
            "errors": ["unknown_vehicle_type_id"],
            "selection_df": selection,
        }
    count = _nonnegative_integer(available_count)
    if count is None:
        return {
            "status": "blocked",
            "errors": ["invalid_available_count"],
            "selection_df": selection,
        }
    if count <= 0:
        return {
            "status": "blocked",
            "errors": ["selected_type_requires_positive_count"],
            "selection_df": selection,
        }
    cost = _finite_nonnegative(fixed_cost)
    if cost is None:
        return {"status": "blocked", "errors": ["invalid_fixed_cost"], "selection_df": selection}
    mask = selection["vehicle_type_id"].astype(str).str.strip().eq(type_id)
    selection.loc[mask, ["selected", "available_count", "fixed_cost"]] = [True, count, cost]
    return {"status": "ok", "errors": [], "selection_df": selection}


def remove_vehicle_type_selection(selection_df: pd.DataFrame, vehicle_type_id: str) -> dict:
    """从当前会话移除车型，其他车型保持不变。"""
    selection = selection_df.copy() if isinstance(selection_df, pd.DataFrame) else pd.DataFrame()
    if "vehicle_type_id" not in selection.columns:
        return {
            "status": "blocked",
            "errors": ["unknown_vehicle_type_id"],
            "selection_df": selection,
        }
    type_id = str(vehicle_type_id).strip()
    mask = selection["vehicle_type_id"].astype(str).str.strip().eq(type_id)
    if not bool(mask.any()):
        return {
            "status": "blocked",
            "errors": ["unknown_vehicle_type_id"],
            "selection_df": selection,
        }
    selection.loc[mask, ["selected", "available_count", "fixed_cost"]] = [False, 0, 0.0]
    return {"status": "ok", "errors": [], "selection_df": selection}


def build_vehicle_addition_candidates(
    selection_df: pd.DataFrame,
    lane_length_shortfall_cm: Any,
    *,
    max_added_vehicles: int = 3,
    max_candidates: int = 10,
) -> dict:
    """枚举跨过安全车道长度缺口的有界补车组合。"""
    shortfall = _finite_positive(lane_length_shortfall_cm)
    if shortfall is None:
        return {"status": "blocked", "errors": ["invalid_lane_length_shortfall"], "candidates": []}
    if (
        isinstance(max_added_vehicles, bool)
        or not isinstance(max_added_vehicles, int)
        or max_added_vehicles < 1
        or isinstance(max_candidates, bool)
        or not isinstance(max_candidates, int)
        or max_candidates < 1
    ):
        return {"status": "blocked", "errors": ["invalid_candidate_limit"], "candidates": []}
    selection = selection_df.copy() if isinstance(selection_df, pd.DataFrame) else pd.DataFrame()
    missing = [column for column in SELECTION_REQUIRED_COLUMNS if column not in selection.columns]
    if missing or "inner_length_cm" not in selection.columns:
        return {"status": "blocked", "errors": ["invalid_vehicle_selection"], "candidates": []}

    configured: list[dict] = []
    for _, row in selection.sort_values("vehicle_type_id", kind="stable").iterrows():
        if _parse_bool(row.get("selected")) is not True:
            continue
        type_id = str(row.get("vehicle_type_id", "")).strip()
        count = _nonnegative_integer(row.get("available_count"))
        length = _finite_positive(row.get("inner_length_cm"))
        cost = _finite_nonnegative(row.get("fixed_cost"))
        if not type_id or count is None or count < 1 or length is None or cost is None:
            continue
        configured.append(
            {
                "vehicle_type_id": type_id,
                "vehicle_type_name": str(
                    row.get("vehicle_type_name") or row.get("vehicle_type") or type_id
                ).strip(),
                "lane_length_cm": int(2 * math.floor(length)),
                "unit_fixed_cost": float(cost),
            }
        )
    if not configured:
        return {"status": "blocked", "errors": ["no_configured_vehicle_type"], "candidates": []}

    raw: list[dict] = []
    type_indices = range(len(configured))
    for added_count in range(1, max_added_vehicles + 1):
        for combination in combinations_with_replacement(type_indices, added_count):
            additions = Counter(combination)
            added_lane_length = sum(
                configured[index]["lane_length_cm"] * count for index, count in additions.items()
            )
            if added_lane_length + 1e-9 < shortfall:
                continue
            addition_rows = [
                {
                    "vehicle_type_id": configured[index]["vehicle_type_id"],
                    "vehicle_type_name": configured[index]["vehicle_type_name"],
                    "additional_count": int(count),
                    "unit_fixed_cost": configured[index]["unit_fixed_cost"],
                    "added_lane_length_cm": configured[index]["lane_length_cm"] * count,
                }
                for index, count in sorted(additions.items())
            ]
            raw.append(
                {
                    "additions": addition_rows,
                    "added_vehicle_count": added_count,
                    "added_lane_length_cm": int(added_lane_length),
                    "lane_length_margin_cm": int(math.floor(added_lane_length - shortfall)),
                    "incremental_fixed_cost": round(
                        sum(
                            row["unit_fixed_cost"] * row["additional_count"]
                            for row in addition_rows
                        ),
                        2,
                    ),
                    "cost_basis": "demonstration_fixed_cost",
                    "commercial_cost_confirmed": False,
                    "advisory_only": True,
                    "availability_confirmed": False,
                    "requires_3d_validation": True,
                    "requires_operator_confirmation": True,
                }
            )
    raw.sort(
        key=lambda row: (
            row["incremental_fixed_cost"],
            row["added_vehicle_count"],
            row["lane_length_margin_cm"],
            tuple(item["vehicle_type_id"] for item in row["additions"]),
        )
    )
    candidates = []
    for index, row in enumerate(raw[:max_candidates], 1):
        candidates.append({**row, "candidate_id": f"ADD-{index:03d}"})
    return {
        "status": "ok" if candidates else "blocked",
        "errors": [] if candidates else ["no_bounded_addition_candidate"],
        "lane_length_shortfall_cm": int(math.ceil(shortfall)),
        "max_added_vehicles": max_added_vehicles,
        "candidates": candidates,
    }


def apply_vehicle_addition_candidate(
    selection_df: pd.DataFrame,
    candidate: dict,
) -> dict:
    """把已确认的补车组合应用到会话选择表；调用方负责确认真实车源。"""
    selection = selection_df.copy() if isinstance(selection_df, pd.DataFrame) else pd.DataFrame()
    if "vehicle_type_id" not in selection.columns or not isinstance(candidate, dict):
        return {
            "status": "blocked",
            "errors": ["invalid_addition_candidate"],
            "selection_df": selection,
        }
    additions = candidate.get("additions")
    if not isinstance(additions, list) or not additions:
        return {
            "status": "blocked",
            "errors": ["invalid_addition_candidate"],
            "selection_df": selection,
        }
    for addition in additions:
        if not isinstance(addition, dict):
            return {
                "status": "blocked",
                "errors": ["invalid_addition_candidate"],
                "selection_df": selection,
            }
        type_id = str(addition.get("vehicle_type_id", "")).strip()
        added_count = _nonnegative_integer(addition.get("additional_count"))
        mask = selection["vehicle_type_id"].astype(str).str.strip().eq(type_id)
        if added_count is None or added_count < 1 or not bool(mask.any()):
            return {
                "status": "blocked",
                "errors": ["invalid_addition_candidate"],
                "selection_df": selection_df.copy(),
            }
        current_count = _nonnegative_integer(selection.loc[mask, "available_count"].iloc[0])
        if current_count is None:
            return {
                "status": "blocked",
                "errors": ["invalid_available_count"],
                "selection_df": selection_df.copy(),
            }
        selection.loc[mask, ["selected", "available_count"]] = [True, current_count + added_count]
    return {"status": "ok", "errors": [], "selection_df": selection}


def _empty_result(errors: list[str], invalid_count: int) -> dict:
    return {
        "status": "blocked",
        "errors": list(dict.fromkeys(errors)),
        "warnings": [],
        "daily_vehicle_df": pd.DataFrame(columns=DAILY_VEHICLE_COLUMNS),
        "metrics": {
            "selected_type_count": 0,
            "generated_vehicle_count": 0,
            "invalid_selection_count": invalid_count,
            "total_available_capacity_volume": 0.0,
            "total_available_weight_capacity": 0.0,
            "configured_fixed_cost_ceiling": 0.0,
        },
    }


def build_daily_vehicle_instances_from_selection(
    selection_df: pd.DataFrame,
    vehicle_type_df: pd.DataFrame,
) -> dict:
    """校验会话选择，并生成稳定、唯一的今日具体车辆实例。"""
    selection = selection_df.copy() if isinstance(selection_df, pd.DataFrame) else pd.DataFrame()
    types = vehicle_type_df.copy() if isinstance(vehicle_type_df, pd.DataFrame) else pd.DataFrame()
    missing = [column for column in SELECTION_REQUIRED_COLUMNS if column not in selection.columns]
    if missing:
        return _empty_result([f"missing_selection_columns:{','.join(missing)}"], len(selection))
    if "vehicle_type_id" not in types.columns:
        return _empty_result(["missing_vehicle_type_columns:vehicle_type_id"], len(selection))

    type_ids = types["vehicle_type_id"].astype(str).str.strip()
    type_lookup = {
        type_id: row
        for type_id, (_, row) in zip(type_ids, types.iterrows())
        if type_id and list(type_ids).count(type_id) == 1
    }
    normalized: list[tuple[pd.Series, pd.Series, int, float]] = []
    errors: list[str] = []
    invalid_rows = 0
    for _, row in selection.iterrows():
        row_errors: list[str] = []
        selected = _parse_bool(row.get("selected"))
        if selected is None:
            row_errors.append("invalid_selected")
        count = _nonnegative_integer(row.get("available_count"))
        if count is None:
            row_errors.append("invalid_available_count")
        type_id = str(row.get("vehicle_type_id", "")).strip()
        type_row = type_lookup.get(type_id)
        if type_row is None:
            row_errors.append("unknown_vehicle_type_id")
        elif any(_finite_positive(type_row.get(column)) is None for column in CAPACITY_COLUMNS):
            row_errors.append("invalid_vehicle_type_capacity")
        cost = _finite_nonnegative(row.get("fixed_cost")) if selected else 0.0
        if selected and count == 0:
            row_errors.append("selected_type_requires_positive_count")
        if selected and cost is None:
            row_errors.append("invalid_fixed_cost")
        if row_errors:
            invalid_rows += 1
            errors.extend(row_errors)
        elif selected:
            normalized.append((row, type_row, count, cost))
    if errors:
        return _empty_result(errors, invalid_rows)
    if not normalized:
        return _empty_result(["no_selected_vehicle_type"], 0)

    records: list[dict] = []
    total_volume = 0.0
    total_weight = 0.0
    total_cost = 0.0
    for selection_row, type_row, count, cost in sorted(
        normalized, key=lambda item: str(item[0]["vehicle_type_id"])
    ):
        type_id = str(selection_row["vehicle_type_id"]).strip()
        vehicle_type = str(
            type_row.get("vehicle_type") or type_row.get("vehicle_type_name") or ""
        ).strip()
        capacities = {column: float(type_row[column]) for column in CAPACITY_COLUMNS}
        for index in range(1, count + 1):
            records.append(
                {
                    "vehicle_id": f"TODAY-{type_id}-{index:03d}",
                    "vehicle_type_id": type_id,
                    "vehicle_type": vehicle_type,
                    **capacities,
                    "available_today": True,
                    "fixed_cost": float(cost),
                    "location": "",
                    "notes": str(type_row.get("notes", "")),
                }
            )
        total_volume += (
            count
            * capacities["inner_length_cm"]
            * capacities["inner_width_cm"]
            * capacities["inner_height_cm"]
        )
        total_weight += count * capacities["max_weight_kg"]
        total_cost += count * float(cost)
    daily = pd.DataFrame(records, columns=DAILY_VEHICLE_COLUMNS)
    if not daily["vehicle_id"].is_unique:
        return _empty_result(["generated_vehicle_id_not_unique"], len(normalized))
    return {
        "status": "ok",
        "errors": [],
        "warnings": ["session_only_demo_vehicle_selection"],
        "daily_vehicle_df": daily,
        "metrics": {
            "selected_type_count": len(normalized),
            "generated_vehicle_count": len(daily),
            "invalid_selection_count": 0,
            "total_available_capacity_volume": float(total_volume),
            "total_available_weight_capacity": float(total_weight),
            "configured_fixed_cost_ceiling": float(total_cost),
        },
    }
