"""独立重建固定顺序的单排外廓，按原路径逆序卸车。

只检查居中刚性长方体沿 x 平移及落放、举升的扫掠区和层板接触面。
假设层板有独立支承。未建模支柱、叉具碰撞、实物强度、系固或动态稳定性。
整票完备、同点及装车顺序由上游核对。结果仅适用于本仿真假设。
"""
from math import prod
from re import fullmatch
from typing import NamedTuple


FAMILIES = {"PALLET", "BAG", "DRUM", "LONG", "PANEL", "COIL", "ODD"}
MIXED = {"PALLET", "BAG"}
DIVIDER = (50, 1400, 1600)
DECK = (1200, 1000, 100)
DECK_Z = 1250
UPPER_Z = DECK_Z + DECK[2]
END = 150
GAP = 50


class _Body(NamedTuple):
    role: str
    x: int
    z: int
    mm: tuple
    lift: int
    grams: int


def _positive(n, field, bits=64):
    if type(n) is not int or not 0 < n < 1 << (bits - 1):
        raise ValueError(f"{field} 须为正的 {bits} 位有符号整数")


def _dims(value, count, field):
    if type(value) not in (list, tuple) or len(value) != count:
        raise ValueError(f"{field} 应有 {count} 个尺寸")
    for n in value:
        _positive(n, field, 32)


def _validate_request(units, truck, mix, tier):
    if type(mix) is not bool or type(tier) is not bool:
        raise ValueError("mix、tier 须为布尔值")
    if type(truck) is not dict or type(units) not in (list, tuple):
        raise ValueError("truck 应为字典，units 应为序列")
    _dims(truck.get("mm"), 3, "truck.mm")
    _dims(truck.get("door_mm"), 2, "truck.door_mm")
    for key in ("payload_g", "limit_mm3"):
        _positive(truck.get(key), "truck." + key)


def _validate_units(units):
    seen = set()
    for i, u in enumerate(units):
        if type(u) is not dict:
            raise ValueError(f"units[{i}] 应为字典")
        key, family = u.get("id"), u.get("carrier")
        if (type(key) is not str or not key.isprintable() or
                not fullmatch(r"[^.\s]+\.[1-9][0-9]*", key) or key in seen):
            raise ValueError(f"units[{i}].id 格式错误或重复")
        seen.add(key)
        if type(family) is not str or family not in FAMILIES:
            raise ValueError(f"units[{i}].carrier 未知载具")
        _dims(u.get("mm"), 3, f"units[{i}].mm")
        _positive(u.get("grossG"), f"units[{i}].grossG")


def _pair(bottom, top, headroom):
    return (bottom["carrier"] == top["carrier"] == "PALLET"
            and bottom["id"].partition(".")[0] == top["id"].partition(".")[0]
            and tuple(bottom["mm"][:2]) == tuple(top["mm"][:2]) == DECK[:2]
            and max(bottom["grossG"], top["grossG"]) <= 750_000
            and bottom["mm"][2] <= 1100
            and UPPER_Z + top["mm"][2] + 105 <= headroom)


def _clear(body, parked):
    # 所有物体沿同一宽向中心线运动，y 区间必相交。x-z 平面取两个
    # 半开矩形的并集，分别对应高位水平移动与就位处垂直移动。
    end = body.x + body.mm[0]
    raised = body.z + body.lift
    ceiling = raised + body.mm[2]
    for other in parked:
        if other.x >= end or other.z >= ceiling:
            continue
        top = other.z + other.mm[2]
        if top > raised or (other.x + other.mm[0] > body.x and top > body.z):
            return False
    return True


def _supported(body, parked):
    if body.role in ("floor", "divider"):
        return body.z == 0
    if not parked:
        return False
    below = parked[-1]
    if (below.x, below.mm[:2]) != (body.x, body.mm[:2]):
        return False
    if body.role == "deck":
        return below.role == "floor" and body.z == DECK_Z and below.mm[2] <= body.z
    return (body.role == "upper" and below.role == "deck"
            and below.z + below.mm[2] == body.z)


def _replay(bodies, truck):
    length, width, height = truck["mm"]
    door_w, door_h = truck["door_mm"]
    parked = []
    for body in bodies:
        dx, dy, dz = body.mm
        if (body.x < END or body.x + dx > length - END or dy > min(width, door_w)
                or body.z + dz + body.lift > min(height, door_h)
                or not _supported(body, parked) or not _clear(body, parked)):
            return False
        parked.append(body)
    # 上货先撤，继而拆层板。换族时先卸后放入的货，再撤隔板。
    while parked:
        body = parked.pop()
        if not _clear(body, parked):
            return False
    return True


def layout(units, truck, *, mix=False, tier=False):
    """输入字段损坏抛 ValueError。空车、超限或指定规则下不适配返回 None。"""
    _validate_request(units, truck, mix, tier)
    if not 1 <= len(units) <= 7:
        return None
    _validate_units(units)
    families = {u["carrier"] for u in units}
    if len(families) > 1 and not (mix and families == MIXED):
        return None

    length, width, height = truck["mm"]
    headroom = min(height, truck["door_mm"][1])
    x = length - END
    positions, dividers, decks, bodies = [], [], [], []
    floor_length = 0
    for i, unit in enumerate(units, 1):
        mm = tuple(unit["mm"])
        previous = units[i - 2] if i > 1 else None
        upper = (tier and previous is not None and bodies[-1].role == "floor"
                 and _pair(previous, unit, headroom))
        if upper:
            decks.append(i)
            bodies.append(_Body("deck", x, DECK_Z, DECK, 85, 60_000))
            z = UPPER_Z
        else:
            if previous is not None:
                x -= GAP
                if previous["carrier"] != unit["carrier"]:
                    dividers.append(i)
                    x -= DIVIDER[0]
                    bodies.append(_Body("divider", x, 0, DIVIDER, 85, 35_000))
                    x -= GAP
            x -= mm[0]
            floor_length += mm[0]
            z = 0
        lift = 105 if unit["carrier"] == "PALLET" else 85
        bodies.append(_Body("upper" if upper else "floor", x, z, mm, lift, unit["grossG"]))
        spare = width - mm[1]
        positions.append([unit["id"], x, spare / 2 if spare % 2 else spare // 2, z])

    gross = sum(b.grams for b in bodies)
    outer = sum(prod(b.mm) for b in bodies)
    if (gross > truck["payload_g"] or outer > min(prod(truck["mm"]), truck["limit_mm3"])
            or not _replay(bodies, truck)):
        return None
    return dict(positions=positions, grossG=gross, outerMm3=outer, dividers=dividers,
                decks=decks, lengthMm=floor_length)
