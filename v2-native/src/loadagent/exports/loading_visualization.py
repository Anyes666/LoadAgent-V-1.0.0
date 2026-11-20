"""基于最终 Solver 坐标的可验证 3D 模型与 Plotly 导出。"""

from __future__ import annotations

from collections import Counter
import heapq
from html import escape
import json
import math
from pathlib import Path
from typing import Any, Mapping

import pandas as pd
import plotly.graph_objects as go

from src.loadagent.application.decision_package import json_safe
from src.loadagent.domain.packing.collision import GEOMETRY_ARTIFACT_EXCLUSION_TOLERANCE_CM
from src.loadagent.exports.viewer_assets import loading_viewer_assets as _load_viewer_assets


VISUALIZATION_VERSION = "loading-visualization-v1"
VIEWER_SCHEMA_VERSION = "loadagent-viewer-v1"
_VIEWER_ASSET_DIR = (
    Path(__file__).resolve().parents[1] / "presentation" / "static" / "loading_viewer"
)
REQUIRED_PLACEMENT_FIELDS = {
    "vehicle_id",
    "cargo_id",
    "x",
    "y",
    "z",
    "orientation",
    "dim_x",
    "dim_y",
    "dim_z",
    "load_seq",
}
_ORIENTATION_DIMS = {
    0: ("length_cm", "width_cm", "height_cm"),
    1: ("width_cm", "length_cm", "height_cm"),
    2: ("length_cm", "height_cm", "width_cm"),
    3: ("height_cm", "length_cm", "width_cm"),
    4: ("width_cm", "height_cm", "length_cm"),
    5: ("height_cm", "width_cm", "length_cm"),
}
_ORIENTATION_NAMES = {
    "lwh": 0,
    "wlh": 1,
    "lhw": 2,
    "hlw": 3,
    "whl": 4,
    "hwl": 5,
}
_PALETTE = [
    "#7cacd5",
    "#d7b271",
    "#ce7376",
    "#52e5ca",
    "#a99acb",
    "#d79a70",
    "#85b69b",
    "#7f91c7",
]


def _records(value: Any) -> list[dict]:
    if isinstance(value, pd.DataFrame):
        return json_safe(value.astype(object).where(pd.notna(value), None).to_dict("records"))
    if isinstance(value, list):
        return json_safe([dict(item) for item in value if isinstance(item, dict)])
    return []


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _orientation_index(value: Any) -> int | None:
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _ORIENTATION_NAMES:
            return _ORIENTATION_NAMES[text]
        try:
            value = float(text)
        except ValueError:
            return None
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    index = int(number)
    return index if number == index and index in _ORIENTATION_DIMS else None


def _orientation_label(value: Any) -> str:
    """Use the same recorded orientation while keeping the hover label field-readable."""
    return {
        0: "按原始方向放置",
        1: "长宽互换后放置",
        2: "按系统指定方向放置（宽边朝上）",
        3: "按系统指定方向放置（宽边朝上）",
        4: "按系统指定方向放置（长边朝上）",
        5: "按系统指定方向放置（长边朝上）",
    }.get(_orientation_index(value), "按系统指定方向放置")


def _error(code: str, **evidence: Any) -> dict:
    return {"code": code, **json_safe(evidence)}


def _positive_overlap(
    a: dict, b: dict, tolerance: float = GEOMETRY_ARTIFACT_EXCLUSION_TOLERANCE_CM
) -> bool:
    """三轴均有正重叠（> tolerance）才算重叠——本函数是**排除判据**（决定是否把
    货件判为重叠/剔除），使用**排除侧容差** GEOMETRY_ARTIFACT_EXCLUSION_TOLERANCE_CM
    （0.01cm + 1e-6），**严格大于** 1 个量化单位。

    为何不用可行性口径的 0.01：一对 flush 相邻货的"显示重叠"是两条独立 round2
    坐标之差，其**上确界恰好 = 1 个量化单位（0.01）且可达**；若容差取 0.01，判定
    边界正压在 artifact 极值上，由 IEEE754 位模式决定（实测 0–2000cm 网格上
    11.27% 的"名义恰 1 单位"对会被误判为重叠加）。故排除侧取 0.01 + 1e-6 以确保
    稳健放行。

    与 R003 的关系（包含性/防越权剔除）：本函数用**更大**容差，故
    "本函数判重叠" ⊆ "aabb_overlap 三轴合取（0.01 口径）判重叠"——即排除侧
    永远不会剔除 R003 认为可行的货件。

    盲区：真实穿透 > 0.010001cm 仍被检出；真实穿透 ≤ 0.010001cm（物理上 ≤ 0.1mm）
    会被放行；恰好 0.01cm 的真实穿透与 artifact 不可分。
    """
    return all(
        min(a[axis] + a[f"dim_{axis}"], b[axis] + b[f"dim_{axis}"]) - max(a[axis], b[axis])
        > tolerance
        for axis in ("x", "y", "z")
    )


def _potential_overlap_pairs(
    boxes: list[dict],
    tolerance: float = 1e-9,
) -> list[tuple[int, int]]:
    """Return original-order pairs that can overlap on the least crowded axis."""
    if len(boxes) < 2:
        return []

    def ordered_intervals(axis: str):
        return sorted(
            (
                float(box[axis]),
                float(box[axis]) + float(box[f"dim_{axis}"]),
                index,
            )
            for index, box in enumerate(boxes)
        )

    def candidate_count(axis: str) -> int:
        active_ends: list[tuple[float, int]] = []
        count = 0
        for start, end, index in ordered_intervals(axis):
            while active_ends and active_ends[0][0] - start <= tolerance:
                heapq.heappop(active_ends)
            count += len(active_ends)
            heapq.heappush(active_ends, (end, index))
        return count

    axis = min(("x", "y", "z"), key=lambda name: (candidate_count(name), name))
    active: dict[int, float] = {}
    active_ends: list[tuple[float, int]] = []
    pairs: list[tuple[int, int]] = []
    for start, end, index in ordered_intervals(axis):
        while active_ends and active_ends[0][0] - start <= tolerance:
            expired_end, expired_index = heapq.heappop(active_ends)
            if active.get(expired_index) == expired_end:
                active.pop(expired_index, None)
        pairs.extend((min(other, index), max(other, index)) for other in active)
        active[index] = end
        heapq.heappush(active_ends, (end, index))
    return sorted(pairs)


# 方向/尺寸比对容差（**非重叠判据**）：用于校验"货件声明方向 → 推导尺寸"与实际
# 存储尺寸的一致性（见下方 :246 附近），**不是**重叠判定容差。值 0.005001 刻意与
# 两个重叠容差（可行性 0.01 / 排除侧 0.010001）区分，防止后人误读为口径二次发散。
_DIMENSION_QUANTIZATION_TOLERANCE_CM = 0.005001


def validate_visualization_data(
    result_df: pd.DataFrame | list[dict],
    unplaced_df: pd.DataFrame | list[dict],
    cargo_df: pd.DataFrame | list[dict],
    vehicle_df: pd.DataFrame | list[dict],
) -> dict:
    """在绘图前验证数量、身份、姿态尺寸、边界和正体积重叠。"""
    placements = _records(result_df)
    unplaced = _records(unplaced_df)
    cargo_records = _records(cargo_df)
    vehicle_records = _records(vehicle_df)
    errors: list[dict] = []

    cargo_by_id = {
        str(row.get("cargo_id", "")).strip(): row
        for row in cargo_records
        if str(row.get("cargo_id", "")).strip()
    }
    vehicle_by_id = {
        str(row.get("vehicle_id", "")).strip(): row
        for row in vehicle_records
        if str(row.get("vehicle_id", "")).strip()
    }
    placement_ids = [str(row.get("cargo_id", "")).strip() for row in placements]
    unplaced_ids = {str(row.get("cargo_id", "")).strip() for row in unplaced}

    placement_counts = Counter(cargo_id for cargo_id in placement_ids if cargo_id)
    duplicates = sorted(cargo_id for cargo_id, count in placement_counts.items() if count > 1)
    if duplicates:
        errors.append(_error("duplicate_drawn_cargo_id", cargo_ids=duplicates))
    intersection = sorted({cargo_id for cargo_id in placement_ids if cargo_id in unplaced_ids})
    if intersection:
        errors.append(_error("unplaced_cargo_drawn", cargo_ids=intersection))

    checked_boxes: list[dict] = []
    for index, row in enumerate(placements):
        missing = sorted(REQUIRED_PLACEMENT_FIELDS - set(row))
        if missing:
            errors.append(_error("missing_visualization_field", row_index=index, fields=missing))
            continue
        cargo_id = str(row.get("cargo_id", "")).strip()
        vehicle_id = str(row.get("vehicle_id", "")).strip()
        if not cargo_id or cargo_id not in cargo_by_id:
            errors.append(_error("unknown_cargo_id", row_index=index, cargo_id=cargo_id))
        vehicle = vehicle_by_id.get(vehicle_id)
        if vehicle is None:
            errors.append(
                _error(
                    "unknown_vehicle_id", row_index=index, vehicle_id=vehicle_id, cargo_id=cargo_id
                )
            )

        values = {
            field: _finite_number(row.get(field))
            for field in ("x", "y", "z", "dim_x", "dim_y", "dim_z")
        }
        nonfinite = sorted(field for field, value in values.items() if value is None)
        if nonfinite:
            errors.append(
                _error("non_finite_geometry", row_index=index, cargo_id=cargo_id, fields=nonfinite)
            )
            continue
        negative = sorted(field for field in ("x", "y", "z") if values[field] < 0)
        if negative:
            errors.append(
                _error("negative_coordinate", row_index=index, cargo_id=cargo_id, fields=negative)
            )
        nonpositive = sorted(field for field in ("dim_x", "dim_y", "dim_z") if values[field] <= 0)
        if nonpositive:
            errors.append(
                _error(
                    "non_positive_dimension", row_index=index, cargo_id=cargo_id, fields=nonpositive
                )
            )

        orientation = _orientation_index(row.get("orientation"))
        if orientation is None:
            errors.append(
                _error(
                    "invalid_orientation",
                    row_index=index,
                    cargo_id=cargo_id,
                    observed=row.get("orientation"),
                )
            )
        cargo = cargo_by_id.get(cargo_id)
        if cargo is not None and orientation is not None:
            dimension_fields = _ORIENTATION_DIMS[orientation]
            expected = [_finite_number(cargo.get(field)) for field in dimension_fields]
            observed = [values["dim_x"], values["dim_y"], values["dim_z"]]
            if any(value is None for value in expected) or any(
                abs(float(actual) - float(target)) > _DIMENSION_QUANTIZATION_TOLERANCE_CM
                for actual, target in zip(observed, expected)
                if actual is not None and target is not None
            ):
                errors.append(
                    _error(
                        "orientation_dimension_mismatch",
                        row_index=index,
                        cargo_id=cargo_id,
                        orientation=orientation,
                        expected={"dim_x": expected[0], "dim_y": expected[1], "dim_z": expected[2]},
                        observed={"dim_x": observed[0], "dim_y": observed[1], "dim_z": observed[2]},
                    )
                )

        if vehicle is not None:
            limits = {
                "x": _finite_number(vehicle.get("inner_length_cm")),
                "y": _finite_number(vehicle.get("inner_width_cm")),
                "z": _finite_number(vehicle.get("inner_height_cm")),
            }
            if any(value is None or value <= 0 for value in limits.values()):
                errors.append(_error("invalid_vehicle_dimensions", vehicle_id=vehicle_id))
            else:
                exceeded = {
                    axis: values[axis] + values[f"dim_{axis}"] - limits[axis]
                    for axis in ("x", "y", "z")
                    if values[axis] + values[f"dim_{axis}"] > limits[axis] + 1e-6
                }
                if exceeded:
                    errors.append(
                        _error(
                            "cargo_out_of_bounds",
                            row_index=index,
                            vehicle_id=vehicle_id,
                            cargo_id=cargo_id,
                            exceeded_cm=exceeded,
                        )
                    )

        checked_boxes.append(
            {
                "row_index": index,
                "vehicle_id": vehicle_id,
                "cargo_id": cargo_id,
                **values,
            }
        )

    by_vehicle: dict[str, list[dict]] = {}
    for box in checked_boxes:
        by_vehicle.setdefault(box["vehicle_id"], []).append(box)
    for vehicle_id, boxes in by_vehicle.items():
        for first_index, second_index in _potential_overlap_pairs(boxes):
            first = boxes[first_index]
            second = boxes[second_index]
            if _positive_overlap(first, second):
                errors.append(
                    _error(
                        "positive_volume_overlap",
                        vehicle_id=vehicle_id,
                        cargo_ids=sorted([first["cargo_id"], second["cargo_id"]]),
                    )
                )

    return {
        "valid": not errors,
        "errors": errors,
        "placed_count": len(placements),
        "checked_count": len(checked_boxes),
        "cargo_ids": placement_ids,
        "vehicle_ids": sorted(
            {str(row.get("vehicle_id", "")) for row in placements if row.get("vehicle_id")}
        ),
        "unplaced_cargo_ids": sorted(value for value in unplaced_ids if value),
    }


def _risk_codes_by_box(
    rule_risk_report: list[dict],
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    by_cargo: dict[str, set[str]] = {}
    by_vehicle: dict[str, set[str]] = {}
    for row in rule_risk_report:
        if not isinstance(row, dict) or row.get("status") not in {"fail", "warning"}:
            continue
        rule_id = str(row.get("rule_id", ""))
        cargo_ids = [str(value) for value in row.get("cargo_ids", []) if str(value)]
        vehicle_ids = [str(value) for value in row.get("vehicle_ids", []) if str(value)]
        for cargo_id in cargo_ids:
            by_cargo.setdefault(cargo_id, set()).add(rule_id)
        if not cargo_ids:
            for vehicle_id in vehicle_ids:
                by_vehicle.setdefault(vehicle_id, set()).add(rule_id)
    return by_cargo, by_vehicle


def build_visualization_package(
    decision_package: dict,
    cargo_df: pd.DataFrame | list[dict],
    vehicle_df: pd.DataFrame | list[dict],
) -> dict:
    """生成每车独立的、经验证的真实坐标可视化模型。"""
    placements = _records(decision_package.get("result_df"))
    unplaced = _records(decision_package.get("unplaced_df"))
    trace_id = str(decision_package.get("trace_id", ""))
    base = {
        "contract_version": VISUALIZATION_VERSION,
        "trace_id": trace_id,
        "coordinate_system": {
            "origin": "rear_door_lower_left_floor",
            "x_zero": "rear_door_loading_opening",
            "positive_x": "toward_vehicle_front_and_cargo_depth",
            "positive_y": "vehicle_width",
            "positive_z": "up",
            "unload_direction": "negative_x",
        },
        "placed_count": len(placements),
        "unplaced_cargo_ids": sorted(
            str(row.get("cargo_id")) for row in unplaced if row.get("cargo_id")
        ),
        "static_export": {
            "supported": False,
            "reason": "static_image_dependency_not_required",
        },
    }
    if not decision_package.get("executable") or not placements:
        return {
            **base,
            "valid": False,
            "status": "not_applicable",
            "validation_errors": [_error("no_executable_placement")],
            "drawn_count": 0,
            "vehicles": [],
        }

    validation = validate_visualization_data(placements, unplaced, cargo_df, vehicle_df)
    if not validation["valid"]:
        return {
            **base,
            "valid": False,
            "status": "invalid",
            "validation_errors": validation["errors"],
            "drawn_count": 0,
            "vehicles": [],
        }

    cargo_by_id = {
        str(row.get("cargo_id")): row for row in _records(cargo_df) if row.get("cargo_id")
    }
    vehicle_by_id = {
        str(row.get("vehicle_id")): row for row in _records(vehicle_df) if row.get("vehicle_id")
    }
    by_cargo, by_vehicle = _risk_codes_by_box(_records(decision_package.get("rule_risk_report")))
    ordered = sorted(
        placements,
        key=lambda row: (
            str(row.get("vehicle_id", "")),
            float(row.get("load_seq", 0) or 0),
            str(row.get("cargo_id", "")),
        ),
    )
    boxes_by_vehicle: dict[str, list[dict]] = {}
    for step_no, row in enumerate(ordered, 1):
        cargo_id = str(row["cargo_id"])
        vehicle_id = str(row["vehicle_id"])
        cargo = cargo_by_id[cargo_id]
        risk_codes = sorted(by_cargo.get(cargo_id, set()) | by_vehicle.get(vehicle_id, set()))
        box = {
            "step_no": step_no,
            "vehicle_id": vehicle_id,
            "cargo_id": cargo_id,
            "order_id": cargo.get("order_id", ""),
            "waybill_no": cargo.get("waybill_no", ""),
            "waybill_label": cargo.get("waybill_label", ""),
            "cargo_name": cargo.get("cargo_name", cargo.get("name", "")),
            "category": cargo.get("category", ""),
            "weight_kg": cargo.get("weight_kg"),
            "unload_seq": cargo.get("unload_seq"),
            "unload_group": cargo.get("unload_seq"),
            "load_seq": row.get("load_seq"),
            "orientation": row.get("orientation"),
            "x": row.get("x"),
            "y": row.get("y"),
            "z": row.get("z"),
            "dim_x": row.get("dim_x"),
            "dim_y": row.get("dim_y"),
            "dim_z": row.get("dim_z"),
            "position_cm": {"x": row.get("x"), "y": row.get("y"), "z": row.get("z")},
            "dimensions_cm": {
                "dim_x": row.get("dim_x"),
                "dim_y": row.get("dim_y"),
                "dim_z": row.get("dim_z"),
            },
            "risk_codes": risk_codes,
        }
        boxes_by_vehicle.setdefault(vehicle_id, []).append(json_safe(box))

    vehicles = []
    for vehicle_id in sorted(boxes_by_vehicle):
        vehicle = vehicle_by_id[vehicle_id]
        length = float(vehicle["inner_length_cm"])
        public_vehicle = dict(vehicle)
        public_vehicle.update(
            {
                "vehicle_id": vehicle_id,
                "boxes": boxes_by_vehicle[vehicle_id],
                "drawn_count": len(boxes_by_vehicle[vehicle_id]),
                "direction": {
                    "rear_door_x": 0.0,
                    "cab_begins_after_x": length,
                    "unload_direction": "negative_x",
                },
            }
        )
        vehicles.append(json_safe(public_vehicle))
    drawn_count = sum(len(item["boxes"]) for item in vehicles)
    return {
        **base,
        "valid": drawn_count == len(placements),
        "status": "valid" if drawn_count == len(placements) else "invalid",
        "validation_errors": []
        if drawn_count == len(placements)
        else [_error("drawn_count_mismatch", expected=len(placements), observed=drawn_count)],
        "drawn_count": drawn_count,
        "vehicles": vehicles if drawn_count == len(placements) else [],
    }


def _box_mesh(
    x: float,
    y: float,
    z: float,
    dx: float,
    dy: float,
    dz: float,
    *,
    color: str,
    name: str,
    hovertext: str,
    opacity: float,
    showlegend: bool = True,
) -> go.Mesh3d:
    vertices = [
        (x, y, z),
        (x + dx, y, z),
        (x + dx, y + dy, z),
        (x, y + dy, z),
        (x, y, z + dz),
        (x + dx, y, z + dz),
        (x + dx, y + dy, z + dz),
        (x, y + dy, z + dz),
    ]
    faces = [
        (0, 1, 2),
        (0, 2, 3),
        (4, 5, 6),
        (4, 6, 7),
        (0, 1, 5),
        (0, 5, 4),
        (1, 2, 6),
        (1, 6, 5),
        (2, 3, 7),
        (2, 7, 6),
        (3, 0, 4),
        (3, 4, 7),
    ]
    return go.Mesh3d(
        x=[item[0] for item in vertices],
        y=[item[1] for item in vertices],
        z=[item[2] for item in vertices],
        i=[item[0] for item in faces],
        j=[item[1] for item in faces],
        k=[item[2] for item in faces],
        color=color,
        opacity=opacity,
        name=name,
        hovertext=hovertext,
        hoverinfo="text",
        showlegend=showlegend,
    )


def _box_edges(
    x: float,
    y: float,
    z: float,
    dx: float,
    dy: float,
    dz: float,
    *,
    name: str,
    opacity: float,
) -> go.Scatter3d:
    vertices = [
        (x, y, z),
        (x + dx, y, z),
        (x + dx, y + dy, z),
        (x, y + dy, z),
        (x, y, z + dz),
        (x + dx, y, z + dz),
        (x + dx, y + dy, z + dz),
        (x, y + dy, z + dz),
    ]
    edges = [
        (0, 1),
        (1, 2),
        (2, 3),
        (3, 0),
        (4, 5),
        (5, 6),
        (6, 7),
        (7, 4),
        (0, 4),
        (1, 5),
        (2, 6),
        (3, 7),
    ]
    line_x: list[float | None] = []
    line_y: list[float | None] = []
    line_z: list[float | None] = []
    for start, end in edges:
        line_x.extend([vertices[start][0], vertices[end][0], None])
        line_y.extend([vertices[start][1], vertices[end][1], None])
        line_z.extend([vertices[start][2], vertices[end][2], None])
    return go.Scatter3d(
        x=line_x,
        y=line_y,
        z=line_z,
        mode="lines",
        line={"color": "#111111", "width": 2},
        opacity=opacity,
        name=name,
        hoverinfo="skip",
        showlegend=False,
    )


def _vehicle_from_model(model: dict, vehicle_id: str | None) -> dict:
    vehicles = model.get("vehicles") or []
    if vehicle_id is None and vehicles:
        return vehicles[0]
    for vehicle in vehicles:
        if str(vehicle.get("vehicle_id")) == str(vehicle_id):
            return vehicle
    raise ValueError("visualization_vehicle_not_found")


def build_loading_figure(
    model: dict,
    vehicle_id: str | None = None,
    *,
    highlight_cargo_ids: list[str] | None = None,
    hidden_cargo_ids: list[str] | None = None,
    max_load_seq: int | None = None,
    color_by: str = "unload_seq",
) -> go.Figure:
    """从已验证模型构建单车交互式 Plotly 3D。"""
    if not model.get("valid"):
        raise ValueError("invalid_visualization_model")
    vehicle = _vehicle_from_model(model, vehicle_id)
    length = float(vehicle["inner_length_cm"])
    width = float(vehicle["inner_width_cm"])
    height = float(vehicle["inner_height_cm"])
    figure = go.Figure()

    corners = [
        (0, 0, 0),
        (length, 0, 0),
        (length, width, 0),
        (0, width, 0),
        (0, 0, height),
        (length, 0, height),
        (length, width, height),
        (0, width, height),
    ]
    edges = [
        (0, 1),
        (1, 2),
        (2, 3),
        (3, 0),
        (4, 5),
        (5, 6),
        (6, 7),
        (7, 4),
        (0, 4),
        (1, 5),
        (2, 6),
        (3, 7),
    ]
    line_x: list[Any] = []
    line_y: list[Any] = []
    line_z: list[Any] = []
    for start, end in edges:
        line_x.extend([corners[start][0], corners[end][0], None])
        line_y.extend([corners[start][1], corners[end][1], None])
        line_z.extend([corners[start][2], corners[end][2], None])
    figure.add_trace(
        go.Scatter3d(
            x=line_x,
            y=line_y,
            z=line_z,
            mode="lines",
            line={"color": "#475569", "width": 5},
            name="真实车厢边界",
            hoverinfo="name",
        )
    )
    figure.add_trace(
        go.Mesh3d(
            x=[0, length, length, 0],
            y=[0, 0, width, width],
            z=[0, 0, 0, 0],
            i=[0, 0],
            j=[1, 2],
            k=[2, 3],
            color="#94a3b8",
            opacity=0.14,
            name="车厢地板 Z=0",
            hoverinfo="name",
        )
    )
    figure.add_trace(
        go.Scatter3d(
            x=[0, 0, 0, 0, 0],
            y=[0, width, width, 0, 0],
            z=[0, 0, height, height, 0],
            mode="lines",
            line={"color": "#dc2626", "width": 8},
            name="后门 / 装卸口（车尾侧）",
            hovertext="后门与装卸口在车尾一侧；卸货从此处向车外进行",
            hoverinfo="text",
        )
    )
    cab_length = min(max(length * 0.18, 80.0), 220.0)
    figure.add_trace(
        _box_mesh(
            length,
            width * 0.08,
            0,
            cab_length,
            width * 0.84,
            height * 0.65,
            color="#1d4ed8",
            name="车头 / 驾驶室（方向示意）",
            hovertext="车头与驾驶室位于车厢深处一侧（方向示意）",
            opacity=0.85,
        )
    )
    figure.add_trace(
        go.Cone(
            x=[0],
            y=[width / 2],
            z=[height * 0.82],
            u=[-max(length * 0.18, 30)],
            v=[0],
            w=[0],
            anchor="tail",
            sizemode="absolute",
            sizeref=max(min(length, width, height) * 0.18, 12),
            colorscale=[[0, "#dc2626"], [1, "#dc2626"]],
            showscale=False,
            name="卸货方向（从后门向外）",
            hovertext="卸货方向：从后门/装卸口一侧向车外",
            hoverinfo="text",
        )
    )

    highlighted = {str(value) for value in (highlight_cargo_ids or [])}
    hidden = {str(value) for value in (hidden_cargo_ids or [])}
    color_values: dict[str, int] = {}
    for box in vehicle.get("boxes", []):
        cargo_id = str(box["cargo_id"])
        if cargo_id in hidden:
            continue
        if max_load_seq is not None and float(box.get("load_seq", 0) or 0) > max_load_seq:
            continue
        color_value = box.get(color_by)
        color_key = json.dumps(color_value, ensure_ascii=False, sort_keys=True)
        if color_key not in color_values:
            color_values[color_key] = len(color_values)
        color = (
            "#facc15"
            if cargo_id in highlighted
            else _PALETTE[color_values[color_key] % len(_PALETTE)]
        )
        opacity = 0.92 if not highlighted or cargo_id in highlighted else 0.24
        risks = "有已记录风险提示，请查看方案解释" if box.get("risk_codes") else "无已记录风险提示"
        hover = (
            f"货物：{escape(cargo_id)}<br>名称：{escape(str(box.get('cargo_name', '')))}"
            f"<br>车辆：{escape(str(box.get('vehicle_id', '')))}"
            f"<br>放置位置（横向、纵向、高度）：({box['x']}, {box['y']}, {box['z']}) cm"
            f"<br>占用尺寸：{box['dim_x']} × {box['dim_y']} × {box['dim_z']} cm"
            f"<br>放置方向：{_orientation_label(box.get('orientation'))}"
            f"｜装车顺序：{box.get('load_seq')}｜卸货顺序：{box.get('unload_seq')}"
            f"<br>风险提示：{escape(risks)}"
        )
        figure.add_trace(
            _box_mesh(
                float(box["x"]),
                float(box["y"]),
                float(box["z"]),
                float(box["dim_x"]),
                float(box["dim_y"]),
                float(box["dim_z"]),
                color=color,
                name=f"货物 {cargo_id}",
                hovertext=hover,
                opacity=opacity,
            )
        )
        figure.add_trace(
            _box_edges(
                float(box["x"]),
                float(box["y"]),
                float(box["z"]),
                float(box["dim_x"]),
                float(box["dim_y"]),
                float(box["dim_z"]),
                name=f"货物 {cargo_id} 边框",
                opacity=opacity,
            )
        )

    figure.update_layout(
        title=f"LoadAgent 装车示意图｜车辆 {vehicle['vehicle_id']}｜后门在车尾一侧",
        height=620,
        margin={"l": 0, "r": 0, "t": 50, "b": 0},
        scene={
            "xaxis_title": "车厢长度（车尾→车头，厘米）",
            "yaxis_title": "车厢宽度（厘米）",
            "zaxis_title": "高度（厘米）",
            "aspectmode": "data",
            "xaxis": {"range": [-max(length * 0.2, 40), length + cab_length]},
        },
        showlegend=True,
    )
    return figure


def build_loading_layer_figure(
    model: dict,
    vehicle_id: str | None = None,
    *,
    layer_z: float = 0.0,
    color_by: str = "unload_seq",
) -> go.Figure:
    """Build an XY top-down slice at Z; only cargo intersecting the slice is shown."""
    if not model.get("valid"):
        raise ValueError("invalid_visualization_model")
    vehicle = _vehicle_from_model(model, vehicle_id)
    length = float(vehicle["inner_length_cm"])
    width = float(vehicle["inner_width_cm"])
    layer_z = float(layer_z)
    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=[0, length, length, 0, 0],
            y=[0, 0, width, width, 0],
            mode="lines",
            line={"color": "#475569", "width": 3},
            name="车厢边界",
            hoverinfo="skip",
        )
    )
    figure.add_trace(
        go.Scatter(
            x=[0, 0],
            y=[0, width],
            mode="lines",
            line={"color": "#dc2626", "width": 6},
            name="后门 / 装卸口（车尾）",
            hovertext="x=0：后门 / 装卸口所在平面",
            hoverinfo="text",
        )
    )

    color_values: dict[str, int] = {}
    for box in vehicle.get("boxes", []):
        z = float(box["z"])
        dz = float(box["dim_z"])
        if not z - 1e-6 <= layer_z < z + dz - 1e-6:
            continue
        color_key = json.dumps(box.get(color_by), ensure_ascii=False, sort_keys=True)
        if color_key not in color_values:
            color_values[color_key] = len(color_values)
        color = _PALETTE[color_values[color_key] % len(_PALETTE)]
        x = float(box["x"])
        y = float(box["y"])
        dx = float(box["dim_x"])
        dy = float(box["dim_y"])
        cargo_id = str(box["cargo_id"])
        hover = (
            f"货物：{escape(cargo_id)}<br>当前分层高度：Z={layer_z:g} cm"
            f"<br>放置坐标：({box['x']}, {box['y']}, {box['z']}) cm"
            f"<br>实际占用尺寸：{box['dim_x']} × {box['dim_y']} × {box['dim_z']} cm"
            f"<br>装车顺序：{box.get('load_seq')}｜卸货顺序：{box.get('unload_seq')}"
        )
        figure.add_trace(
            go.Scatter(
                x=[x, x + dx, x + dx, x, x],
                y=[y, y, y + dy, y + dy, y],
                mode="lines",
                fill="toself",
                fillcolor=color,
                line={"color": "#111111", "width": 2},
                opacity=0.84,
                name=f"货物 {cargo_id}",
                hovertext=hover,
                hoverinfo="text",
            )
        )

    figure.update_layout(
        title=f"车厢 {vehicle['vehicle_id']}｜Z={layer_z:g} cm 分层俯视图",
        height=620,
        margin={"l": 20, "r": 0, "t": 50, "b": 20},
        xaxis={"title": "车厢长度 X（车尾→车头，厘米）", "range": [0, length]},
        yaxis={
            "title": "车厢宽度 Y（厘米）",
            "range": [0, width],
            "scaleanchor": "x",
            "scaleratio": 1,
        },
        showlegend=True,
    )
    return figure


def visualization_json_bytes(model: dict) -> bytes:
    return json.dumps(
        json_safe(model),
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ).encode("utf-8")


def loading_viewer_assets() -> dict[str, str]:
    return _load_viewer_assets(_VIEWER_ASSET_DIR)


def build_loading_viewer_payload(
    model: dict,
    vehicle_id: str | None = None,
    *,
    report_identity: Mapping[str, Any] | None = None,
    snapshot_mode: bool = False,
    include_all_vehicles: bool = False,
    dashboard: Mapping[str, Any] | None = None,
) -> dict:
    """Derive the browser-only viewer contract without changing plan facts."""
    if not model.get("valid"):
        raise ValueError("invalid_visualization_model")
    vehicles = list(model.get("vehicles") or [])
    if vehicle_id is not None and not include_all_vehicles:
        vehicles = [
            vehicle for vehicle in vehicles if str(vehicle.get("vehicle_id")) == str(vehicle_id)
        ]
    if not vehicles:
        raise ValueError("visualization_vehicle_not_found")

    dashboard_data = dict(dashboard or {})
    dashboard_enabled = bool(dashboard_data.get("enabled"))
    order_colors = {
        str(row.get("order_id") or ""): str(row.get("color") or "")
        for row in dashboard_data.get("orders") or []
        if isinstance(row, Mapping) and str(row.get("order_id") or "")
    }
    unplaced_count = len(model.get("unplaced_cargo_ids") or [])
    public_vehicles: list[dict] = []
    for vehicle in vehicles:
        scene_role = str(vehicle.get("scene_role") or "vehicle")
        length = float(vehicle["inner_length_cm"])
        width = float(vehicle["inner_width_cm"])
        height = float(vehicle["inner_height_cm"])
        capacity_volume_m3 = (
            0.0 if scene_role == "empty_bay" else length * width * height / 1_000_000
        )
        color_values: dict[str, int] = {}
        public_boxes: list[dict] = []
        used_weight_kg = 0.0
        for box_index, box in enumerate(vehicle.get("boxes") or []):
            order_id = str(box.get("order_id") or "")
            color_key = json.dumps(
                order_id if dashboard_enabled and order_id else box.get("unload_seq"),
                ensure_ascii=False,
                sort_keys=True,
            )
            if color_key not in color_values:
                color_values[color_key] = len(color_values)
            dx = float(box["dim_x"])
            dy = float(box["dim_y"])
            dz = float(box["dim_z"])
            weight = _finite_number(box.get("weight_kg"))
            if weight is not None:
                used_weight_kg += weight
            public_boxes.append(
                {
                    "box_index": box_index,
                    "vehicle_id": str(vehicle.get("vehicle_id", "")),
                    "cargo_id": str(box.get("cargo_id", "")),
                    "order_id": order_id,
                    "waybill_no": str(box.get("waybill_no") or ""),
                    "waybill_label": str(box.get("waybill_label") or ""),
                    "cargo_name": str(box.get("cargo_name") or ""),
                    "category": str(box.get("category") or ""),
                    "weight_kg": weight,
                    **(
                        {"cargo_geometry": dict(box["cargo_geometry"]), "shape": "圆柱体"}
                        if box.get("cargo_geometry")
                        else {}
                    ),
                    "unload_seq": box.get("unload_seq"),
                    "load_seq": int(float(box.get("load_seq", 0) or 0)),
                    "orientation_label": _orientation_label(box.get("orientation")),
                    "x": float(box["x"]),
                    "y": float(box["y"]),
                    "z": float(box["z"]),
                    "dim_x": dx,
                    "dim_y": dy,
                    "dim_z": dz,
                    "volume_m3": dx * dy * dz / 1_000_000,
                    "risk_codes": [str(value) for value in (box.get("risk_codes") or [])],
                    "color": (
                        order_colors[order_id]
                        if dashboard_enabled and order_id in order_colors
                        else _PALETTE[color_values[color_key] % len(_PALETTE)]
                    ),
                }
            )
        cargo_volume_m3 = sum(box["volume_m3"] for box in public_boxes)
        capacity_weight = _finite_number(vehicle.get("max_weight_kg"))
        public_vehicles.append(
            {
                "vehicle_id": str(vehicle.get("vehicle_id", "")),
                "vehicle_type": str(vehicle.get("vehicle_type") or ""),
                "lane_name": str(vehicle.get("lane_name") or ""),
                "vehicle_status": str(vehicle.get("vehicle_status") or ""),
                "body_type": "BOX_TRUCK",
                "scene_role": scene_role,
                "inner_length_cm": length,
                "inner_width_cm": width,
                "inner_height_cm": height,
                "boxes": public_boxes,
                "totals": {
                    "placed_count": len(public_boxes),
                    "unplaced_count": unplaced_count,
                    "cargo_volume_m3": cargo_volume_m3,
                    "capacity_volume_m3": capacity_volume_m3,
                    "volume_utilization": (
                        cargo_volume_m3 / capacity_volume_m3 if capacity_volume_m3 > 0 else 0.0
                    ),
                    "used_weight_kg": used_weight_kg,
                    "capacity_weight_kg": capacity_weight,
                    "weight_utilization": (
                        used_weight_kg / capacity_weight
                        if capacity_weight and capacity_weight > 0
                        else None
                    ),
                },
            }
        )
    available_vehicle_ids = {
        str(public_vehicle["vehicle_id"]) for public_vehicle in public_vehicles
    }
    initial_vehicle_id = (
        str(vehicle_id)
        if vehicle_id is not None and str(vehicle_id) in available_vehicle_ids
        else str(public_vehicles[0]["vehicle_id"])
    )
    public_boxes = [box for public_vehicle in public_vehicles for box in public_vehicle["boxes"]]
    total_capacity_volume_m3 = sum(
        public_vehicle["totals"]["capacity_volume_m3"] for public_vehicle in public_vehicles
    )
    total_cargo_volume_m3 = sum(box["volume_m3"] for box in public_boxes)
    capacity_weights = [
        public_vehicle["totals"]["capacity_weight_kg"] for public_vehicle in public_vehicles
    ]
    total_capacity_weight_kg = (
        sum(capacity_weights) if all(value is not None for value in capacity_weights) else None
    )
    total_used_weight_kg = sum(
        public_vehicle["totals"]["used_weight_kg"] for public_vehicle in public_vehicles
    )
    return json_safe(
        {
            "schema_version": VIEWER_SCHEMA_VERSION,
            "trace_id": str(model.get("trace_id") or ""),
            "initial_vehicle_id": initial_vehicle_id,
            "vehicles": public_vehicles,
            "boxes": public_boxes,
            "totals": {
                "placed_count": len(public_boxes),
                "unplaced_count": unplaced_count,
                "cargo_volume_m3": total_cargo_volume_m3,
                "capacity_volume_m3": total_capacity_volume_m3,
                "volume_utilization": (
                    total_cargo_volume_m3 / total_capacity_volume_m3
                    if total_capacity_volume_m3 > 0
                    else 0.0
                ),
                "used_weight_kg": total_used_weight_kg,
                "capacity_weight_kg": total_capacity_weight_kg,
                "weight_utilization": (
                    total_used_weight_kg / total_capacity_weight_kg
                    if total_capacity_weight_kg and total_capacity_weight_kg > 0
                    else None
                ),
            },
            "defaults": {
                "mode": "three",
                "show_cab": True,
                "show_warehouse": True,
                "snapshot_mode": bool(snapshot_mode),
            },
            "report_identity": dict(report_identity or {}),
            **({"dashboard": dashboard_data} if dashboard_data else {}),
        }
    )


def visualization_html_bytes(
    model: dict,
    *,
    report_identity: Mapping[str, Any] | None = None,
    snapshot_mode: bool = False,
    include_all_vehicles: bool = False,
    dashboard: Mapping[str, Any] | None = None,
) -> bytes:
    """导出单文件离线 HTML；无可信坐标时只展示明确的校验错误。"""
    identity = dict(report_identity or {})
    version = identity.get("version_no")
    version_label = f"V{int(version)}" if version is not None else "未绑定版本"
    release_allowed = bool(identity.get("release_allowed"))
    release_label = "现场签字放行已生效" if release_allowed else "现场放行未授权，禁止发车"
    review_label = "可提交人工审核" if identity.get("review_eligible") else "不可提交审核"
    planning_label = "通过" if identity.get("planning_gate_passed") else "未通过"
    identity_html = (
        "<section class='report-identity'>"
        f"<strong>任务：{escape(str(identity.get('task_id') or '未绑定任务'))}</strong>"
        f"<strong>版本：{escape(version_label)}</strong>"
        f"<strong>安全状态：{escape(str(identity.get('safety_status') or '未提供'))}</strong>"
        f"<strong>审核资格：{escape(review_label)}</strong>"
        f"<strong>规划安全门禁：{escape(planning_label)}</strong>"
        f"<strong>现场放行状态：{escape(str(identity.get('field_release_status') or 'AWAITING_FIELD_EVIDENCE'))}</strong>"
        f"<span>技术追溯编号：{escape(str(identity.get('trace_id') or model.get('trace_id') or ''))}</span>"
        f"<span>方案指纹：{escape(str(identity.get('decision_fingerprint') or ''))}</span>"
        f"<span>版本结果哈希：{escape(str(identity.get('result_sha256') or ''))}</span>"
        f"<b>{escape(release_label)}</b>"
        "<b>3D 视图仅用于复核装载坐标，不是安全证明。</b>"
        "</section>"
    )
    if not model.get("valid"):
        errors = "".join(
            f"<li>{escape(str(item.get('code', 'unknown')))}</li>"
            for item in model.get("validation_errors", [])
            if isinstance(item, dict)
        )
        document = (
            "<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
            "<title>LoadAgent 3D 校验失败</title><body>"
            "<h1>LoadAgent 3D 未生成可信图</h1>"
            + identity_html
            + f"<p>trace_id: {escape(str(model.get('trace_id', '')))}</p><ul>{errors}</ul>"
            "</body></html>"
        )
        return document.encode("utf-8")

    assets = loading_viewer_assets()
    payload = build_loading_viewer_payload(
        model,
        report_identity=identity,
        snapshot_mode=snapshot_mode,
        include_all_vehicles=include_all_vehicles,
        dashboard=dashboard,
    )
    payload_json = (
        json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    viewer_script = assets["standalone.js"].replace("</script", "<\\/script")
    document = (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>LoadAgent 装车示意图</title><style>"
        "body{font-family:'Microsoft YaHei',Arial,sans-serif;margin:0;color:#172033;background:#f8fafc}"
        ".page{max-width:1520px;margin:0 auto;padding:28px 32px;background:#fff;min-height:100vh;box-sizing:border-box}"
        ".report-identity{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px 18px;margin:14px 0;padding:14px;border:1px solid #cbd5e1;border-radius:8px;background:#f8fafc;font-size:13px;overflow-wrap:anywhere}"
        ".report-identity b{grid-column:1/-1;color:#b91c1c}.source{color:#64748b}"
        "@media(max-width:800px){.page{padding:20px}.report-identity{grid-template-columns:1fr}}"
        + assets["viewer.css"]
        + "</style></head><body><main class='page'><h1>LoadAgent 装车示意图</h1>"
        "<section class='report-identity'>"
        "<strong data-report='task'></strong><strong data-report='version'></strong>"
        "<strong data-report='safety'></strong><strong data-report='review'></strong>"
        "<strong data-report='planning-gate'></strong><strong data-report='field-release'></strong>"
        "<span data-report='trace'></span>"
        "<span data-report='fingerprint'></span><span data-report='result-hash'></span>"
        "<b data-report='release'></b></section>"
        "<p class='source'>3D 视图仅用于复核装载坐标，不是安全证明。<span data-report='source-trace'></span>。后门 / 装卸口位于 X=0；车头方向为 X 正方向。</p>"
        "<div id='loadagent-viewer-root'></div>"
        f"<script type='application/json' id='loadagent-viewer-data'>{payload_json}</script>"
        f"<script>{viewer_script}</script>"
        "<script>(function(){var node=document.getElementById('loadagent-viewer-data');"
        "var payload=JSON.parse(node.textContent||'{}');"
        "var identity=payload.report_identity||{};"
        "function write(key,value){var target=document.querySelector('[data-report=\"'+key+'\"]');if(target){target.textContent=String(value||'');}}"
        "write('task','任务：'+(identity.task_id||'未绑定任务'));"
        "write('version','版本：'+(identity.version_no==null?'未绑定版本':'V'+identity.version_no));"
        "write('safety','安全状态：'+(identity.safety_status||'未提供'));"
        "write('review','审核资格：'+(identity.review_eligible?'可提交人工审核':'不可提交审核'));"
        "write('planning-gate','规划安全门禁：'+(identity.planning_gate_passed?'通过':'未通过'));"
        "write('field-release','现场放行状态：'+(identity.field_release_status||'AWAITING_FIELD_EVIDENCE'));"
        "write('trace','技术追溯编号：'+(identity.trace_id||payload.trace_id||''));"
        "write('fingerprint','方案指纹：'+(identity.decision_fingerprint||''));"
        "write('result-hash','版本结果哈希：'+(identity.result_sha256||''));"
        "write('release',identity.release_allowed?'现场签字放行已生效':'现场放行未授权，禁止发车');"
        "write('source-trace','技术追溯编号：'+(payload.trace_id||''));"
        "window.__loadagentViewerCleanup=LoadAgentViewer.mountViewer(document.getElementById('loadagent-viewer-root'),payload);"
        "})();</script></main></body></html>"
    )
    return document.encode("utf-8")
