"""固定顺序的单层排放及名义外廓复核。坐标单位为毫米，质量单位为克。

门在 x=0，货物直进直出，刚性长方体在整块水平地板上落位。
未建模装卸设备、系固、轴荷、实物质量分布或动态稳定性。
"""
from math import prod


END = 150
GAP = 50


def _positive(value, field):
    if type(value) is not int or value <= 0:
        raise ValueError(f"{field} 须为正整数")


def _dimensions(values, count, field):
    if type(values) not in (list, tuple) or len(values) != count:
        raise ValueError(f"{field} 应有 {count} 个尺寸")
    for n in values:
        _positive(n, field)


def _validate(units, vehicle):
    if type(vehicle) is not dict:
        raise ValueError("vehicle 应为字典")
    _dimensions(vehicle.get("mm"), 3, "vehicle.mm")
    _dimensions(vehicle.get("door_mm"), 2, "vehicle.door_mm")
    for field in ("payload_g", "limit_mm3"):
        _positive(vehicle.get(field), f"vehicle.{field}")
    inset = vehicle["mm"][1] - vehicle["door_mm"][0]
    if inset < 0 or inset % 2:
        raise ValueError("vehicle.door_mm 门宽应不超过厢宽，居中后两边须为整数毫米")
    if type(units) is not list or not units:
        raise ValueError("units 应为非空列表")
    seen = set()
    for i, unit in enumerate(units):
        if type(unit) is not dict:
            raise ValueError(f"units[{i}] 应为字典")
        key = unit.get("id")
        if type(key) is not str or not key.strip() or key in seen:
            raise ValueError(f"units[{i}].id 缺失或重复")
        seen.add(key)
        _dimensions(unit.get("mm"), 3, f"units[{i}].mm")
        for field in ("grossG", "liftMm"):
            _positive(unit.get(field), f"units[{i}].{field}")


def pack(units, vehicle):
    """不转向、不换序、不回填。None 仅表示本规则未通过。"""
    _validate(units, vehicle)
    length, width, height = vehicle["mm"]
    door_w, door_h = vehicle["door_mm"]
    left = (width - door_w) // 2 + GAP
    right = width - left
    gross = volume = 0
    placements = []
    x, y, depth = length - END, left, 0
    for unit in units:
        dx, dy, dz = unit["mm"]
        gross += unit["grossG"]
        volume += dx * dy * dz
        if (gross > vehicle["payload_g"] or volume > vehicle["limit_mm3"]
                or dy > right - left or dz + unit["liftMm"] > min(height, door_h)):
            return None
        if dx > depth or y + dy > right:
            high = x - GAP if placements else x
            x, y, depth = high - dx, left, dx
            if x < END:
                return None
        placements.append([unit["id"], x, y, 0])
        y += dy + GAP
    return dict(placements=placements, grossG=gross, outerMm3=volume, depthMm=length - END - x)


def _clear(box, parked, index):
    # 入厢与退出共用同一包络。沿 x 平移的扫掠范围为 [0, far]，
    # 落放或举升时为 [near, far]。横向区间固定，留车货物均从地板起算。
    near, far, left, right, _, lift = box
    for x0, x1, y0, y1, top, _ in parked:
        if right + GAP <= y0 or y1 + GAP <= left:
            continue
        if far > x0 and lift < top:
            raise ValueError(f"placements[{index}] 水平扫掠受阻")
        if far + GAP > x0 and x1 + GAP > near:
            raise ValueError(f"placements[{index}] 落位或举升外廓冲突或间距不足")


def check_sweep(units, vehicle, placements):
    """逐件进厢落位，再逆序举升退出。独立复算，不依赖排号或排放结果的汇总值。"""
    _validate(units, vehicle)
    if type(placements) is not list or len(placements) != len(units):
        raise ValueError("placements 须与 units 一一对应")
    if sum(u["grossG"] for u in units) > vehicle["payload_g"]:
        raise ValueError("总重超出 vehicle.payload_g")
    if sum(prod(u["mm"]) for u in units) > vehicle["limit_mm3"]:
        raise ValueError("外廓总体积超出 vehicle.limit_mm3")
    length, width, height = vehicle["mm"]
    door_w, door_h = vehicle["door_mm"]
    parked = []
    for i, (u, p) in enumerate(zip(units, placements)):
        if type(p) is not list or len(p) != 4 or p[0] != u["id"]:
            raise ValueError(f"placements[{i}] 格式或装车顺序错误")
        _, x, y, z = p
        if any(type(n) is not int for n in (x, y, z)) or z != 0:
            raise ValueError(f"placements[{i}] 须为整数毫米且由地板支撑")
        dx, dy, dz = u["mm"]
        if (x < END or x + dx > length - END or 2 * (y - GAP) < width - door_w
                or 2 * (y + dy + GAP) > width + door_w
                or dz + u["liftMm"] > min(height, door_h)):
            raise ValueError(f"placements[{i}] 超出车厢或门洞允许范围")
        box = (x, x + dx, y, y + dy, dz, u["liftMm"])
        _clear(box, parked, i)
        parked.append(box)
    while parked:
        box = parked.pop()
        _clear(box, parked, len(parked))
    return True


def center_block(units, vehicle, placements):
    """整块沿 x 居中，同一近门面的各排独立沿 y 居中。半毫米向下取整。"""
    check_sweep(units, vehicle, placements)
    length, width, _ = vehicle["mm"]
    near = min(p[1] for p in placements)
    far = max(p[1] + u["mm"][0] for u, p in zip(units, placements))
    shift_x = (length - far - near) // 2
    rows = {}
    for u, (_, x, y, _) in zip(units, placements):
        left, right = rows.get(x, (width, 0))
        rows[x] = min(left, y), max(right, y + u["mm"][1])
    centered = []
    for key, x, y, z in placements:
        left, right = rows[x]
        centered.append([key, x + shift_x, y + (width - left - right) // 2, z])
    check_sweep(units, vehicle, centered)
    return centered


def projected(units, vehicle, placements):
    """按单元内质量均匀假设计算货物质心投影，偏移量相对厢中心带符号。"""
    check_sweep(units, vehicle, placements)
    length, width, _ = vehicle["mm"]
    mass = mx = my = 0
    for u, (_, x, y, _) in zip(units, placements):
        grams = u["grossG"]
        mass += grams
        mx += grams * (2 * x + u["mm"][0])
        my += grams * (2 * y + u["mm"][1])
    # 二倍静矩以整数比较，避免边界处浮点舍入影响判定。
    denom = 2 * mass
    centered = (length * denom <= 5 * mx <= 4 * length * denom
                and abs(my - width * mass) <= 200 * denom)
    return dict(xMm=mx / denom, yMm=my / denom, dxMm=(mx - length * mass) / denom,
                dyMm=(my - width * mass) / denom, centered=centered,
                assumption="UNIFORM_UNIT_MASS", safetyCertified=False)
