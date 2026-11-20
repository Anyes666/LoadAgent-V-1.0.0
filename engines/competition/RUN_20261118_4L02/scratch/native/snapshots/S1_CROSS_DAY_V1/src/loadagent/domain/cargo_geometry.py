"""Versioned transport outer shape; the solver still reserves an AABB envelope."""

from copy import deepcopy
import math

VERSION = "loadagent-cargo-geometry-v1"
CYLINDERS = {"圆柱体", "圆柱", "cylinder", "cylindrical"}
BOXES = {"长方体", "标准长方体", "box", "cuboid", "rectangular"}


def is_cylinder(shape):
    return isinstance(shape, str) and shape.strip().lower() in CYLINDERS


def positive(value, label):
    if (
        isinstance(value, bool)
        or not isinstance(value, (float, int))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{label}必须是有限正数")
    return float(value)


def normalize_geometry(payload):
    """Only explicit cylinder inputs acquire new metadata; old boxes stay byte-compatible."""
    shape = payload.get("shape")
    supplied = payload.get("cargo_geometry")
    if not is_cylinder(shape):
        if supplied is not None or payload.get("diameter_m") is not None:
            raise ValueError("圆柱直径/几何元数据必须明确对应圆柱体形状")
        if shape and str(shape).strip().lower() not in BOXES:
            raise ValueError("本版形状仅支持长方体与竖直圆柱体；其他形状未静默转成纸箱")
        return
    diameter = positive(payload.get("diameter_m"), "圆柱直径米")
    height = positive(payload.get("unit_height_m"), "圆柱高度米")
    for key in ("unit_length_m", "unit_width_m"):
        value = payload.get(key)
        if value is not None and not math.isclose(
            positive(value, key), diameter, abs_tol=1e-8, rel_tol=1e-8
        ):
            raise ValueError("竖直圆柱的外接长、宽必须等于直径，不能缩小占位")
        payload[key] = diameter
    if payload.get("pose", "UPRIGHT") != "UPRIGHT":
        raise ValueError("圆柱首版只支持竖直落地；横放或倾斜未接入")
    if payload.get("can_rotate") is True or payload.get("can_stack") is True:
        raise ValueError("圆柱首版必须禁止旋转和上方承载；不能自动堆叠")
    if any(
        key in payload and type(payload[key]) is not bool for key in ("can_rotate", "can_stack")
    ):
        raise ValueError("允许旋转/堆叠必须是布尔值")
    source = payload.get("dimension_source", "declared")
    if source not in {"measured", "declared", "synthetic"}:
        raise ValueError("尺寸来源只能是measured、declared或synthetic")
    geometry = {
        "version": VERSION,
        "shape": "CYLINDER",
        "pose": "UPRIGHT",
        "floor_only": True,
        "diameter_m": diameter,
        "height_m": height,
        "dimension_source": source,
        "outer_volume_m3": math.pi * diameter * diameter * height / 4,
        "envelope_volume_m3": diameter * diameter * height,
        "packing_basis": "AABB_ENVELOPE",
        "supports_other_cargo": False,
    }
    if supplied is not None and supplied != geometry:
        raise ValueError("圆柱几何快照与原尺寸/约束不一致")
    payload.update(
        shape="圆柱体",
        pose="UPRIGHT",
        can_rotate=False,
        can_stack=False,
        dimension_source=source,
        cargo_geometry=deepcopy(geometry),
    )


def validate_cylinder_records(orders, records):
    """An independent postcondition at the CAL seam, including optional refinement."""
    units = {
        cid: order
        for order in orders
        if is_cylinder(order.get("shape"))
        for cid in order.get(
            "cargo_ids", [f"{order['order_id']}-{i}" for i in range(1, int(order["quantity"]) + 1)]
        )
    }
    for record in records:
        order = units.get(record["cargo_id"])
        if order is None:
            continue
        diameter, height = order["diameter_m"] * 100, order["unit_height_m"] * 100
        if abs(float(record["z"])) > 0.001 or any(
            not math.isclose(float(record[key]), expected, abs_tol=0.001, rel_tol=0)
            for key, expected in (("dim_x", diameter), ("dim_y", diameter), ("dim_z", height))
        ):
            raise ValueError("圆柱方案违反竖直落地与外接占位约束")
        for other in records:
            if other is record or other["vehicle_id"] != record["vehicle_id"]:
                continue
            overlap = all(
                float(record[k]) + float(record[d]) > float(other[k]) + 0.001
                and float(other[k]) + float(other[d]) > float(record[k]) + 0.001
                for k, d in (("x", "dim_x"), ("y", "dim_y"))
            )
            if overlap and float(other["z"]) >= float(record["z"]) + float(record["dim_z"]) - 0.001:
                raise ValueError("圆柱首版不得承托上方货物")
