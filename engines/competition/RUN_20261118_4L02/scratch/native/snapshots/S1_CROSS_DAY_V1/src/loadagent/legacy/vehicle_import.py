# -*- coding: utf-8 -*-
"""Vehicle-table import helpers for the Streamlit prototype."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

import pandas as pd

from .models import Vehicle, VehicleLibrary


FIELD_ALIASES = {
    "id": ["vehicle_id", "车辆编号", "车辆ID", "车牌", "编号"],
    "vehicle_type": ["vehicle_type", "车型", "车辆类型", "类别"],
    "length": ["inner_length_cm", "length_cm", "车长", "内长", "长(cm)", "长"],
    "width": ["inner_width_cm", "width_cm", "车宽", "内宽", "宽(cm)", "宽"],
    "height": ["inner_height_cm", "height_cm", "车高", "内高", "高(cm)", "高"],
    "max_weight": ["max_weight_kg", "capacity_kg", "载重(kg)", "载重", "最大载重", "额定载重"],
}


def _clean_name(value: Any) -> str:
    return str(value or "").strip().lower().replace(" ", "").replace("_", "")


def _find_column(columns: Iterable[Any], aliases: List[str]) -> Any:
    normalized = {_clean_name(column): column for column in columns}
    for alias in aliases:
        key = _clean_name(alias)
        if key in normalized:
            return normalized[key]
    return None


def _read_vehicle_frame(raw: bytes, filename: str) -> pd.DataFrame:
    suffix = Path(filename).suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(io.BytesIO(raw))
    try:
        return pd.read_csv(io.BytesIO(raw), encoding="utf-8-sig")
    except UnicodeDecodeError:
        return pd.read_csv(io.BytesIO(raw), encoding="gbk")


def _to_float(value: Any, field_name: str, row_no: int) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"第 {row_no} 行车辆字段 {field_name} 不是有效数字。")


def parse_vehicle_upload(raw: bytes, filename: str) -> Tuple[List[Vehicle], Dict[str, Any]]:
    """Parse uploaded vehicle table bytes into Vehicle objects."""
    df = _read_vehicle_frame(raw, filename)
    columns = list(df.columns)
    mapping = {
        field: _find_column(columns, aliases)
        for field, aliases in FIELD_ALIASES.items()
    }
    required = ["id", "vehicle_type", "length", "width", "height", "max_weight"]
    missing = [field for field in required if mapping.get(field) is None]
    if missing:
        raise ValueError(f"车辆表缺少必要字段：{', '.join(missing)}。")

    vehicles: List[Vehicle] = []
    warnings: List[str] = []
    for index, row in df.iterrows():
        row_no = int(index) + 2
        if row.dropna().empty:
            continue
        vehicle_id = str(row[mapping["id"]]).strip()
        vehicle_type = str(row[mapping["vehicle_type"]]).strip()
        length = _to_float(row[mapping["length"]], "length", row_no)
        width = _to_float(row[mapping["width"]], "width", row_no)
        height = _to_float(row[mapping["height"]], "height", row_no)
        max_weight = _to_float(row[mapping["max_weight"]], "max_weight", row_no)
        if min(length, width, height, max_weight) <= 0:
            raise ValueError(f"第 {row_no} 行车辆尺寸或载重必须大于 0。")
        if not vehicle_id:
            vehicle_id = f"UPLOADED_{len(vehicles) + 1:03d}"
            warnings.append(f"第 {row_no} 行缺少车辆编号，已生成 {vehicle_id}。")
        vehicles.append(
            Vehicle(
                id=vehicle_id,
                vehicle_type=vehicle_type or vehicle_id,
                length=length,
                width=width,
                height=height,
                max_weight=max_weight,
            )
        )

    return vehicles, {
        "success": bool(vehicles),
        "vehicle_count": len(vehicles),
        "field_mapping": mapping,
        "warnings": warnings,
    }


def register_uploaded_vehicles(vehicles: Iterable[Vehicle]) -> List[str]:
    """Register uploaded vehicles into the existing vehicle library."""
    registered: List[str] = []
    for vehicle in vehicles:
        VehicleLibrary.PRESET_VEHICLES[vehicle.id] = vehicle
        registered.append(vehicle.id)
    return registered
