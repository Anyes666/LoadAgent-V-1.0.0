"""Deterministic CSV normalization for the operator console.

This module only maps public input fields into Planner's canonical schema.  It
does not choose vehicles, classify cargo, change dimensions, or infer packing
coordinates.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any, Iterable

import pandas as pd


@dataclass(frozen=True)
class _FieldSpec:
    target: str
    aliases: tuple[str, ...]


_CARGO_FIELDS = (
    _FieldSpec("cargo_id", ("cargo_id", "cargoid", "货物编号", "货号", "sku_id", "物料编号")),
    _FieldSpec(
        "cargo_name", ("cargo_name", "sku_name", "name", "货物名称", "品名", "产品名称", "物料名称")
    ),
    _FieldSpec("order_id", ("order_id", "订单号", "订单编号")),
    _FieldSpec("waybill_no", ("waybill_no", "waybill", "运单号", "托运单号")),
    _FieldSpec("length_cm", ("length_cm", "length", "长", "长度", "长(cm)", "长度cm", "外长")),
    _FieldSpec("width_cm", ("width_cm", "width", "宽", "宽度", "宽(cm)", "宽度cm", "外宽")),
    _FieldSpec("height_cm", ("height_cm", "height", "高", "高度", "高(cm)", "高度cm", "外高")),
    _FieldSpec("weight_kg", ("weight_kg", "weight", "重量", "体重", "重量(kg)", "单重", "毛重")),
    _FieldSpec(
        "quantity",
        (
            "quantity",
            "qty",
            "cargo_qty",
            "total_qty",
            "demand_qty",
            "stock_quantity",
            "piece_count",
            "item_count",
            "数量",
            "件数",
            "箱数",
            "总件数",
            "货物数量",
            "发货数量",
            "需求数量",
            "库存数量",
        ),
    ),
    _FieldSpec(
        "destination", ("destination", "目的地", "卸货地", "收货地", "到达地", "destination_id")
    ),
    _FieldSpec(
        "unload_seq",
        (
            "unload_seq",
            "destination_seq",
            "delivery_seq",
            "stop_seq",
            "route_seq",
            "卸货顺序",
            "卸货序号",
            "停靠顺序",
        ),
    ),
    _FieldSpec("fragile", ("fragile", "is_fragile", "易碎", "是否易碎")),
    _FieldSpec("can_rotate", ("can_rotate", "rotatable", "is_rotatable", "可旋转", "是否可旋转")),
    _FieldSpec("can_stack", ("can_stack", "stackable", "is_stackable", "可堆叠", "是否可堆叠")),
)

_VEHICLE_FIELDS = (
    _FieldSpec("vehicle_id", ("vehicle_id", "车辆编号", "车辆id", "车牌", "车牌号", "编号")),
    _FieldSpec("vehicle_type", ("vehicle_type", "车型", "车辆类型")),
    _FieldSpec(
        "inner_length_cm", ("inner_length_cm", "length_cm", "车厢内长", "内长", "车长", "长(cm)")
    ),
    _FieldSpec(
        "inner_width_cm", ("inner_width_cm", "width_cm", "车厢内宽", "内宽", "车宽", "宽(cm)")
    ),
    _FieldSpec(
        "inner_height_cm", ("inner_height_cm", "height_cm", "车厢内高", "内高", "车高", "高(cm)")
    ),
    _FieldSpec(
        "max_weight_kg",
        ("max_weight_kg", "capacity_kg", "载重(kg)", "最大载重", "额定载重", "载重"),
    ),
)

_TRUE_VALUES = {"yes", "true", "1", "y", "是", "可", "允许"}
_FALSE_VALUES = {"no", "false", "0", "n", "否", "不可", "不允许"}
MAX_EXPANDED_CARGO_PIECES = 25_000


def _column_key(value: Any) -> str:
    text = str(value or "").strip().lower()
    return re.sub(r"[\s_\-（）()]+", "", text)


def _find_column(columns: Iterable[Any], aliases: tuple[str, ...]) -> Any | None:
    indexed = {_column_key(column): column for column in columns}
    for alias in aliases:
        if _column_key(alias) in indexed:
            return indexed[_column_key(alias)]
    return None


def _apply_fields(
    frame: pd.DataFrame, specs: tuple[_FieldSpec, ...]
) -> tuple[pd.DataFrame, list[dict]]:
    result = frame.copy()
    mappings = []
    for spec in specs:
        source = _find_column(frame.columns, spec.aliases)
        if source is None:
            continue
        if spec.target not in result.columns:
            result[spec.target] = frame[source]
        mappings.append(
            {"source": str(source), "target": spec.target, "exact": str(source) == spec.target}
        )
    return result, mappings


def _normalize_boolean_column(frame: pd.DataFrame, column: str) -> None:
    def convert(value: Any) -> Any:
        if pd.isna(value):
            return value
        normalized = str(value).strip().lower()
        if normalized in _TRUE_VALUES:
            return "yes"
        if normalized in _FALSE_VALUES:
            return "no"
        return value

    frame[column] = frame[column].map(convert)


def _add_default(
    frame: pd.DataFrame, field: str, value: Any, reason: str, assumptions: list[dict]
) -> None:
    if field in frame.columns:
        return
    frame[field] = value
    assumptions.append({"field": field, "value": value, "row_count": len(frame), "reason": reason})


def _expand_quantity(frame: pd.DataFrame, report: dict) -> pd.DataFrame:
    if "quantity" not in frame.columns:
        frame["quantity"] = 1
        report["warnings"].append("未识别到数量列，当前按每行1件计算。")
        return frame
    values = pd.to_numeric(frame["quantity"], errors="coerce")
    valid = values.notna() & (values > 0) & (values % 1 == 0)
    if not valid.all():
        return frame
    if int(values.sum()) > MAX_EXPANDED_CARGO_PIECES:
        raise ValueError(f"cargo_quantity_limit_exceeded:{MAX_EXPANDED_CARGO_PIECES}")
    expanded = []
    for (_, row), quantity in zip(frame.iterrows(), values.astype(int)):
        base_id = str(row.get("cargo_id", "")).strip()
        for index in range(1, quantity + 1):
            item = row.copy()
            if quantity > 1:
                item["cargo_id"] = f"{base_id}-{index:03d}"
            item["quantity"] = 1
            expanded.append(item)
    if len(expanded) != len(frame):
        report["expanded_from_rows"] = len(frame)
        report["expanded_to_pieces"] = len(expanded)
    return pd.DataFrame(expanded, columns=frame.columns)


def _flag_ambiguous_batch_weight(
    cargo: pd.DataFrame,
    vehicles: pd.DataFrame,
    report: dict,
) -> None:
    if not {"weight_kg", "quantity"} <= set(cargo.columns):
        return
    if "max_weight_kg" not in vehicles.columns or vehicles.empty:
        return
    largest_capacity = pd.to_numeric(vehicles["max_weight_kg"], errors="coerce").max()
    if pd.isna(largest_capacity) or float(largest_capacity) <= 0:
        return
    quantities = pd.to_numeric(cargo["quantity"], errors="coerce")
    unit_weights = pd.to_numeric(cargo["weight_kg"], errors="coerce")
    ambiguous = (
        (quantities > 1)
        & (unit_weights > 0)
        & (quantities * unit_weights > float(largest_capacity))
    )
    if ambiguous.any():
        report["assumptions"].append(
            {
                "field": "weight_kg",
                "value": "按单件重量解释并按 quantity 逐件展开",
                "row_count": int(ambiguous.sum()),
                "reason": (
                    "同一来源行的 weight_kg × quantity 超过当前车型最大额定载重"
                    f"（{float(largest_capacity):g} kg）。请确认 weight_kg 填写的是单件重量，"
                    "不是整批总重量。"
                ),
            }
        )


def normalize_operator_inputs(
    cargo: pd.DataFrame, vehicles: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Return canonical copies plus a machine-readable, user-visible audit."""
    cargo_result, cargo_mappings = _apply_fields(cargo, _CARGO_FIELDS)
    vehicle_result, vehicle_mappings = _apply_fields(vehicles, _VEHICLE_FIELDS)
    report = {
        "cargo_field_mappings": cargo_mappings,
        "vehicle_field_mappings": vehicle_mappings,
        "assumptions": [],
        "warnings": [],
        "expanded_from_rows": len(cargo_result),
        "expanded_to_pieces": len(cargo_result),
    }

    if "cargo_id" not in cargo_result.columns:
        cargo_result["cargo_id"] = [
            f"CARGO-{index:06d}" for index in range(1, len(cargo_result) + 1)
        ]
        report["assumptions"].append(
            {
                "field": "cargo_id",
                "value": "CARGO-序号",
                "row_count": len(cargo_result),
                "reason": "未提供货物编号，按行生成稳定编号",
            }
        )
    else:
        missing = cargo_result["cargo_id"].isna() | (
            cargo_result["cargo_id"].astype(str).str.strip() == ""
        )
        for index in cargo_result.index[missing]:
            cargo_result.at[index, "cargo_id"] = f"CARGO-{int(index) + 1:06d}"
        if missing.any():
            report["assumptions"].append(
                {
                    "field": "cargo_id",
                    "value": "CARGO-序号",
                    "row_count": int(missing.sum()),
                    "reason": "空货物编号已按行补齐",
                }
            )

    if "vehicle_id" not in vehicle_result.columns:
        vehicle_result["vehicle_id"] = [
            f"VEHICLE-{index:04d}" for index in range(1, len(vehicle_result) + 1)
        ]
        report["assumptions"].append(
            {
                "field": "vehicle_id",
                "value": "VEHICLE-序号",
                "row_count": len(vehicle_result),
                "reason": "未提供车辆编号，按行生成稳定编号",
            }
        )
    else:
        missing = vehicle_result["vehicle_id"].isna() | (
            vehicle_result["vehicle_id"].astype(str).str.strip() == ""
        )
        for index in vehicle_result.index[missing]:
            vehicle_result.at[index, "vehicle_id"] = f"VEHICLE-{int(index) + 1:04d}"
        if missing.any():
            report["assumptions"].append(
                {
                    "field": "vehicle_id",
                    "value": "VEHICLE-序号",
                    "row_count": int(missing.sum()),
                    "reason": "空车辆编号已按行补齐",
                }
            )

    if "unload_seq" not in cargo_result.columns:
        if "destination" in cargo_result.columns:
            destinations = cargo_result["destination"].astype("string").fillna("未指定").str.strip()
            order = {
                value: index for index, value in enumerate(dict.fromkeys(destinations.tolist()), 1)
            }
            cargo_result["unload_seq"] = destinations.map(order)
            report["assumptions"].append(
                {
                    "field": "unload_seq",
                    "value": "按目的地首次出现顺序编号",
                    "row_count": len(cargo_result),
                    "reason": "未提供卸货顺序，已根据目的地分组生成；运行前需人工确认路线顺序",
                }
            )
        else:
            cargo_result["unload_seq"] = 1
            report["assumptions"].append(
                {
                    "field": "unload_seq",
                    "value": 1,
                    "row_count": len(cargo_result),
                    "reason": "未提供目的地或卸货顺序，暂按单一卸货组处理；运行前需人工确认",
                }
            )

    _add_default(
        cargo_result,
        "fragile",
        "no",
        "未提供易碎标记，暂按非易碎处理；运行前需人工确认",
        report["assumptions"],
    )
    _add_default(
        cargo_result,
        "can_rotate",
        "yes",
        "未提供旋转标记，暂按允许旋转处理；运行前需人工确认",
        report["assumptions"],
    )
    _add_default(
        cargo_result,
        "can_stack",
        "yes",
        "未提供堆叠标记，暂按允许堆叠处理；运行前需人工确认",
        report["assumptions"],
    )
    for field in ("fragile", "can_rotate", "can_stack"):
        _normalize_boolean_column(cargo_result, field)

    _flag_ambiguous_batch_weight(cargo_result, vehicle_result, report)
    cargo_result = _expand_quantity(cargo_result, report).reset_index(drop=True)
    vehicle_result = vehicle_result.reset_index(drop=True)
    # `available_today` controls daily-pool admission and is consumed before
    # Planner.  It is not part of the vehicle frame hashed by the solver.
    vehicle_result = vehicle_result.drop(columns=["available_today"], errors="ignore")
    for column in ("location", "notes"):
        if column in vehicle_result.columns:
            vehicle_result[column] = vehicle_result[column].fillna("")
    canonical_cargo = [spec.target for spec in _CARGO_FIELDS if spec.target in cargo_result.columns]
    canonical_vehicle = [
        spec.target for spec in _VEHICLE_FIELDS if spec.target in vehicle_result.columns
    ]
    cargo_result = cargo_result[
        canonical_cargo
        + [column for column in cargo_result.columns if column not in canonical_cargo]
    ]
    vehicle_result = vehicle_result[
        canonical_vehicle
        + [column for column in vehicle_result.columns if column not in canonical_vehicle]
    ]
    quantity_mapping = next((row for row in cargo_mappings if row["target"] == "quantity"), None)
    if quantity_mapping and any(
        token in _column_key(quantity_mapping["source"]) for token in ("stock", "库存")
    ):
        report["assumptions"].append(
            {
                "field": "quantity",
                "value": f"使用 {quantity_mapping['source']} 列",
                "row_count": len(cargo),
                "reason": "库存数量不一定等于本次发货数量，请确认该列确实代表本次要装车的件数",
            }
        )
    cargo_volume = (
        (
            pd.to_numeric(cargo_result.get("length_cm"), errors="coerce").fillna(0)
            * pd.to_numeric(cargo_result.get("width_cm"), errors="coerce").fillna(0)
            * pd.to_numeric(cargo_result.get("height_cm"), errors="coerce").fillna(0)
        ).sum()
        if {"length_cm", "width_cm", "height_cm"} <= set(cargo_result.columns)
        else 0
    )
    cargo_weight = (
        pd.to_numeric(cargo_result.get("weight_kg"), errors="coerce").fillna(0).sum()
        if "weight_kg" in cargo_result
        else 0
    )
    if {"inner_length_cm", "inner_width_cm", "inner_height_cm"} <= set(vehicle_result.columns):
        vehicle_volumes = (
            pd.to_numeric(vehicle_result["inner_length_cm"], errors="coerce").fillna(0)
            * pd.to_numeric(vehicle_result["inner_width_cm"], errors="coerce").fillna(0)
            * pd.to_numeric(vehicle_result["inner_height_cm"], errors="coerce").fillna(0)
        )
        largest_vehicle_volume = float(vehicle_volumes.max()) if len(vehicle_volumes) else 0
    else:
        largest_vehicle_volume = 0
    largest_vehicle_weight = (
        float(pd.to_numeric(vehicle_result.get("max_weight_kg"), errors="coerce").fillna(0).max())
        if "max_weight_kg" in vehicle_result and len(vehicle_result)
        else 0
    )
    volume_minimum = (
        math.ceil(float(cargo_volume) / largest_vehicle_volume) if largest_vehicle_volume > 0 else 1
    )
    weight_minimum = (
        math.ceil(float(cargo_weight) / largest_vehicle_weight) if largest_vehicle_weight > 0 else 1
    )
    capacity_minimum = max(volume_minimum, weight_minimum, 1)
    report["summary"] = {
        "source_cargo_rows": len(cargo),
        "recognized_cargo_pieces": len(cargo_result),
        "quantity_source_column": str(quantity_mapping["source"]) if quantity_mapping else None,
        "destination_group_count": int(cargo_result["unload_seq"].nunique(dropna=True))
        if "unload_seq" in cargo_result
        else 0,
        "vehicle_rows": len(vehicle_result),
        "total_weight_kg": round(float(cargo_weight), 2),
        "total_volume_m3": round(float(cargo_volume) / 1_000_000, 3),
        "capacity_minimum_vehicle_count": min(capacity_minimum, max(len(vehicle_result), 1)),
    }
    report["requires_confirmation"] = bool(report["assumptions"])
    return cargo_result, vehicle_result, report


_STANDARD_FIELD_LABELS = {
    "cargo_id": "货物编号",
    "cargo_name": "货物名称",
    "order_id": "订单编号",
    "length_cm": "长度（厘米）",
    "width_cm": "宽度（厘米）",
    "height_cm": "高度（厘米）",
    "weight_kg": "单件重量（公斤）",
    "quantity": "数量（件）",
    "destination": "目的地",
    "unload_seq": "卸货顺序",
    "fragile": "是否易碎",
    "can_rotate": "是否允许旋转",
    "can_stack": "是否允许堆叠",
    "vehicle_id": "车辆编号",
    "vehicle_type": "车型",
    "inner_length_cm": "车厢内长（厘米）",
    "inner_width_cm": "车厢内宽（厘米）",
    "inner_height_cm": "车厢内高（厘米）",
    "max_weight_kg": "车辆最大载重（公斤）",
}


def build_mapping_display_rows(report: dict) -> list[dict]:
    """Return Chinese mapping rows suitable for dispatchers and data owners."""
    mappings = report.get("cargo_field_mappings", []) + report.get("vehicle_field_mappings", [])
    return [
        {
            "您表格里的列名": row["source"],
            "系统理解为": _STANDARD_FIELD_LABELS.get(row["target"], row["target"]),
            "识别方式": "名称完全一致" if row.get("exact") else "自动识别别名",
        }
        for row in mappings
    ]


def standard_field_label(field: str) -> str:
    return _STANDARD_FIELD_LABELS.get(field, field)


def build_cargo_detail_rows(rows: Iterable[dict]) -> list[dict]:
    """Build one operator-facing detail record per normalized cargo piece."""
    preferred_fields = tuple(spec.target for spec in _CARGO_FIELDS)
    details = []
    for index, row in enumerate(rows, 1):
        source = dict(row)
        fields = []
        seen = set()
        for field in preferred_fields + tuple(source):
            if field in seen or field not in source:
                continue
            seen.add(field)
            value = source[field]
            if pd.isna(value):
                value = ""
            fields.append(
                {"field": field, "label": standard_field_label(field), "value": str(value)}
            )
        cargo_id = str(source.get("cargo_id") or f"第 {index} 件")
        cargo_name = str(source.get("cargo_name") or "未提供名称")
        details.append(
            {"index": index, "cargo_id": cargo_id, "cargo_name": cargo_name, "fields": fields}
        )
    return details


def build_assumption_display_rows(report: dict) -> list[dict]:
    return [
        {
            "系统补全的内容": standard_field_label(str(row.get("field", ""))),
            "暂用值": "" if row.get("value") is None else str(row.get("value")),
            "涉及记录数": row.get("row_count"),
            "为什么需要确认": row.get("reason"),
        }
        for row in report.get("assumptions", [])
    ]
