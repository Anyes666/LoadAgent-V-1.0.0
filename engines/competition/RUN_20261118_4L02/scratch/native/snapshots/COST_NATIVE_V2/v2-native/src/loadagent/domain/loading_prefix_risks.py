"""Read-only loading-prefix checks; never changes the planner or release state.

Geometry is in cm. R003 shares the packing predicate; R010 shares the exact
rectangle union and existing 80%/1cm support policy. No global rule-engine caches.
"""

from functools import lru_cache
import json
import math

from src.loadagent.domain.packing.collision import boxes_collide
from src.loadagent.domain.rules.rule_engine import _rectangle_union_area


def _number(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("prefix_non_finite_geometry")
    return value


@lru_cache(maxsize=64)
def prefix_risk_index(encoded_vehicle: str) -> tuple:
    """Return immutable first occurrences, indexed by proposed loading step.

    Computing the plan index once avoids evaluating rules on animation frames.
    The caller exposes only occurrences reached by loaded/active cargo. A risk
    remains recorded after a later normal cargo; this is not a human clearance.
    """
    vehicle = json.loads(encoded_vehicle)
    boxes = sorted(vehicle["boxes"], key=lambda b: (int(b["load_seq"]), b["cargo_id"]))
    if len({b["cargo_id"] for b in boxes}) != len(boxes):
        raise ValueError("prefix_duplicate_cargo")
    if len({int(b["load_seq"]) for b in boxes}) != len(boxes):
        raise ValueError("prefix_duplicate_load_seq")
    for box in boxes:
        for axis in "xyz":
            box[axis] = _number(box[axis])
            box["dim_" + axis] = _number(box["dim_" + axis])
            if box["dim_" + axis] <= 0:
                raise ValueError("prefix_non_positive_dimension")
    issues, seen, prefix = [], set(), []
    cumulative_weight = 0.0

    def add(step, rid, ids, problem):
        key = (rid, tuple(sorted(ids)))
        if key not in seen:
            seen.add(key)
            issues.append((step, rid, key[1], problem))

    for step, box in enumerate(boxes, 1):
        cid = box["cargo_id"]
        for previous in prefix:
            if boxes_collide(box, box, previous, previous):
                add(
                    step,
                    "R003",
                    [cid, previous["cargo_id"]],
                    "当时已装货物与当前件存在正体积重叠；坐标不可直接执行。",
                )
        limits = [vehicle.get(k) for k in ("inner_length_cm", "inner_width_cm", "inner_height_cm")]
        if all(v is not None for v in limits):
            if any(
                box[a] < 0 or box[a] + box["dim_" + a] > _number(limit)
                for a, limit in zip("xyz", limits)
            ):
                add(step, "R002", [cid], "当前件的保存坐标超出车厢可用边界。")
        if box["z"] > 0:
            rectangles = []
            for lower in prefix:
                if abs(lower["z"] + lower["dim_z"] - box["z"]) <= 1:
                    rectangles.append(
                        (
                            max(box["x"], lower["x"]),
                            max(box["y"], lower["y"]),
                            min(box["x"] + box["dim_x"], lower["x"] + lower["dim_x"]),
                            min(box["y"] + box["dim_y"], lower["y"] + lower["dim_y"]),
                        )
                    )
            ratio = _rectangle_union_area(rectangles) / (box["dim_x"] * box["dim_y"])
            if ratio + 1e-9 < 0.80:
                add(
                    step,
                    "R010",
                    [cid],
                    f"首次相关装载前缀的几何支撑率为{ratio:.2%}，低于原规则80%；尚未装载的箱体不计作支撑。",
                )
        if box.get("weight_kg") is not None:
            weight = _number(box["weight_kg"])
            if weight <= 0:
                raise ValueError("prefix_invalid_weight")
            cumulative_weight += weight
        # Missing weights keep the total unknown, but known positive weights
        # already exceeding capacity are sufficient evidence of overload.
        if vehicle.get("max_weight_kg") is not None and cumulative_weight > _number(
            vehicle["max_weight_kg"]
        ):
            add(
                step,
                "R001",
                [],
                f"此前装载前缀累计已知重量{cumulative_weight:g}kg超过车辆额定载重{vehicle['max_weight_kg']}kg。",
            )
        prefix.append(box)
    return tuple(issues)
