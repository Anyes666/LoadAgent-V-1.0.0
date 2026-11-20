"""Integer geometry for explicitly uniform, synthetic cartons only."""

from itertools import permutations


def grid_capacity(box_mm, inner_mm, unit_grams, payload_grams):
    values = [*box_mm, *inner_mm, unit_grams, payload_grams]
    if len(box_mm) != 3 or len(inner_mm) != 3 or any(type(v) is not int or v <= 0 for v in values):
        raise ValueError("模拟几何和重量必须为正整数毫米/克")
    candidates = []
    for orientation in sorted(set(permutations(box_mm))):
        axes = tuple(a // b for a, b in zip(inner_mm, orientation))
        candidates.append((axes[0] * axes[1] * axes[2], orientation, axes))
    cells, orientation, axes = min(candidates, key=lambda row: (-row[0], row[1]))
    capacity = min(cells, payload_grams // unit_grams)
    if capacity <= 0:
        raise ValueError("模拟箱无法放入模拟车辆")
    return {
        "capacity": capacity,
        "orientation_mm": list(orientation),
        "axes": list(axes),
        "method": "IDENTICAL_CARTON_INTEGER_GRID_NOT_HETEROGENEOUS_SOLVER",
    }


def grid_position(index, grid):
    if type(index) is not int or not 0 <= index < grid["capacity"]:
        raise ValueError("模拟箱位置索引越界")
    nx, ny, _ = grid["axes"]
    dx, dy, dz = grid["orientation_mm"]
    return [(index % nx) * dx, ((index // nx) % ny) * dy, (index // (nx * ny)) * dz]
