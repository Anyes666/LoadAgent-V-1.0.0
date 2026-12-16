"""临沂同票直立叠具的地板投影面积下界，供必要条件研究。"""

from collections import defaultdict


def _column_count(units, clearance_mm, layers, allowance_g):
    heights = sorted(unit["mm"][2] for unit in units)
    lifts = sorted(unit["liftMm"] for unit in units)
    masses = sorted(unit["grossG"] for unit in units)
    max_layers = 1
    for depth in range(min(layers, len(units)), 1, -1):
        # 任取 depth 具，列高至少为最矮 depth 具之和，最大举升量至少是
        # 第 depth 小的举升量。底具之上 depth-1 具的毛重至少为最轻
        # depth-1 具之和。各项独立取小值，允许不同装具实现这些小值。
        if (sum(heights[:depth]) + lifts[depth - 1] <= clearance_mm
                and sum(masses[:depth - 1]) <= allowance_g):
            max_layers = depth
            break

    # 每列最多容纳 max_layers 具，且总净高最多为净空减组内最小举升量。
    # 超过承压假设的重具只能在底部，一列最多一具。三项均是独立下界。
    height_per_column = clearance_mm - lifts[0]
    return max(
        (len(units) + max_layers - 1) // max_layers,
        (sum(heights) + height_per_column - 1) // height_per_column,
        sum(mass > allowance_g for mass in masses),
    )


def floor_area(profile, truck, layers, allowance_g):
    """返回一票装具的乐观面积（平方毫米）。几何与单具通过性由上游核对。

    allowance_g 是每具对其上方全部装具毛重的独立假设，0 表示禁叠。
    票内包装的承压参数 maxTopG 不参与装具叠放计算。
    """
    if type(layers) is not int or layers not in (1, 2, 3):
        raise ValueError("layers 须为 1、2 或 3")
    if type(allowance_g) is not int or allowance_g < 0:
        raise ValueError("allowance_g 须为非负整数克数")

    units = profile["units"]
    if layers == 1 or allowance_g == 0 or profile["recipe"]["topProhibited"]:
        return sum(unit["mm"][0] * unit["mm"][1] for unit in units)

    clearance_mm = min(truck["mm"][2], truck["door_mm"][1])
    groups = defaultdict(list)
    area = 0
    for unit in units:
        length, width, height = unit["mm"]
        carrier = unit["carrier"]
        if carrier not in ("LOOSE", "BUNDLE") or height + unit["liftMm"] > clearance_mm:
            # 超高单具也只计其投影面积，由独立检查识别单具超限。
            area += length * width
        else:
            groups[carrier, length, width].append(unit)

    # 竖直同轴且长宽一致时，每列恰占一具的投影面积。各组无法共列。
    for (_, length, width), group in groups.items():
        area += length * width * _column_count(group, clearance_mm, layers, allowance_g)
    return area
