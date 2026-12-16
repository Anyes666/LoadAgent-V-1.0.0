"""R 固定舱位的名义几何复核。无摆位搜索、移货、转向或实车安全判定。

x 从后门向车头，y 从车厢左侧起算。xyz 为装具外廓的最小坐标。
cg2 为相对该坐标的二倍质心投影，计入装具自重。全部长度用毫米，质量用克。
"""
from math import prod

from experiments.linyi_service.strip import END, GAP


def _vector(row, field, size, positive=False):
    values = row.get(field)
    if (not isinstance(values, (list, tuple)) or len(values) != size
            or any(type(v) is not int or (positive and v <= 0) for v in values)):
        raise ValueError(f"{field} 应含 {size} 个{'正' if positive else ''}整数")
    return values


def _validate(truck, units):
    if not isinstance(truck, dict) or not isinstance(units, list):
        raise ValueError("truck 须为字典，units 须为列表")
    _, width, _ = _vector(truck, "mm", 3, True)
    door_w, _ = _vector(truck, "door_mm", 2, True)
    if door_w > width:
        raise ValueError("door_mm 门宽不能大于厢宽")
    for field in ("payload_g", "limit_mm3"):
        if type(truck.get(field)) is not int or truck[field] <= 0:
            raise ValueError(f"truck.{field} 须为正整数")
    seen = set()
    for i, unit in enumerate(units):
        if not isinstance(unit, dict):
            raise ValueError(f"units[{i}] 须为字典")
        key = unit.get("key")
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError(f"units[{i}].key 须为非空且唯一的字符串")
        seen.add(key)
        if unit.get("owner") not in ("BASE", "LOCAL") or type(unit.get("stop")) is not int:
            raise ValueError(f"units[{i}] 的 owner 或 stop 无效")
        if type(unit.get("grams")) is not int or unit["grams"] <= 0:
            raise ValueError(f"units[{i}].grams 须为正整数")
        if type(unit.get("lift_mm")) is not int or unit["lift_mm"] < 0:
            raise ValueError(f"units[{i}].lift_mm 须为非负整数")
        _vector(unit, "xyz", 3)
        dx, dy, _ = _vector(unit, "mm", 3, True)
        cx, cy = _vector(unit, "cg2", 2)
        if not (0 <= cx <= 2 * dx and 0 <= cy <= 2 * dy):
            raise ValueError(f"units[{i}].cg2 超出装具外廓")


def _geometry(truck, units):
    length, width, height = truck["mm"]
    door_w, door_h = truck["door_mm"]
    parked = []
    for i, unit in enumerate(units):
        x, y, z = unit["xyz"]
        dx, dy, dz = unit["mm"]
        far, right = x + dx, y + dy
        lift = unit["lift_mm"]
        if z != 0:
            yield f"FLOOR[{i}]"
        if x < END or far > length - END:
            yield f"END_GAP[{i}]"
        if 2 * (y - GAP) < width - door_w or 2 * (right + GAP) > width + door_w:
            yield f"DOOR_SIDE[{i}]"
        if dz + lift > min(height, door_h):
            yield f"LIFT_HEIGHT[{i}]"
        # 逆序退出时留车集合恰好也是装入前缀，两个方向扫过同一区域。
        # 保守地禁止举升越过其他装具，即使底面已高于其顶面。
        for j, (x0, x1, y0, y1) in enumerate(parked):
            if y1 + GAP <= y or right + GAP <= y0:
                continue
            if far + GAP > x0 and x1 + GAP > x:
                yield f"UNIT_GAP[{i},{j}]"
            if far > x0:
                yield f"SWEEP[{i},{j}]"
        parked.append((x, far, y, right))


def _leg(stage, units, truck, errors, stop=None):
    length, width, _ = truck["mm"]
    mass = volume = mx = my = 0
    for unit in units:
        x, y, _ = unit["xyz"]
        cx, cy = unit["cg2"]
        grams = unit["grams"]
        mass += grams
        volume += prod(unit["mm"])
        mx += grams * (2 * x + cx)
        my += grams * (2 * y + cy)
    # 直接比较二倍静矩，输出的浮点坐标仅供展示。空车没有货物质心。
    denom = 2 * mass
    x_ok = length * denom <= 5 * mx <= 4 * length * denom
    y_ok = abs(my - width * mass) <= 200 * denom
    label = stage if stop is None else f"{stage},{stop}"
    if not x_ok:
        errors.append(f"CG_X[{label}]")
    if not y_ok:
        errors.append(f"CG_Y[{label}]")
    return dict(stage=stage, stop=stop, count=len(units), mass_g=mass, volume_mm3=volume,
                moment2_g_mm=[mx, my], cg_mm=[mx / denom, my / denom] if mass else None,
                centered=(x_ok and y_ok) if mass else None)


def inspect(truck, units):
    """按完整装入顺序校验。错误下标从 0 起，重心错误标出阶段及卸货站。

    同站逆装卸货，BASE 必须先于 LOCAL 装入。顺序违规时，逐站余货记录
    仅描述按指定站号卸完的目标状态，不表示该顺序可执行。
    """
    _validate(truck, units)
    errors = [] if units else ["EMPTY"]
    for i in range(1, len(units)):
        before, current = units[i - 1], units[i]
        if before["owner"] == "LOCAL" and current["owner"] == "BASE":
            errors.append(f"BASE_ORDER[{i}]")
        if before["stop"] < current["stop"]:
            errors.append(f"STOP_ORDER[{i}]")
    errors.extend(_geometry(truck, units))
    base = [u for u in units if u["owner"] == "BASE"]
    legs = [_leg("PRELOAD", base, truck, errors), _leg("DEPARTURE", units, truck, errors)]
    if legs[1]["mass_g"] > truck["payload_g"]:
        errors.append("PAYLOAD")
    if legs[1]["volume_mm3"] > truck["limit_mm3"]:
        errors.append("VOLUME")
    for stop in sorted({u["stop"] for u in units}):
        remaining = [u for u in units if u["stop"] > stop]
        legs.append(_leg("AFTER_STOP", remaining, truck, errors, stop))
    return dict(ok=not errors, errors=errors, legs=legs, safety_certified=False)
