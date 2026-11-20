"""车型预筛选：O(n²) → O(n) 加速车辆组合生成。

核心思路：
1. 根据货物总量计算理论最少车辆数
2. 只生成 [min_vehicles, min_vehicles+2] 范围的组合
3. 容重比匹配：货物容重比 vs 车辆容重比差距 < 阈值
4. 效益下界：最坏情况（最贵车+最低运费）仍赚钱
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Iterator


def order_volume_m3(order: dict) -> float:
    """订单总体积（m³）。"""
    unit = (
        float(order.get("unit_length_m", 0))
        * float(order.get("unit_width_m", 0))
        * float(order.get("unit_height_m", 0))
    )
    return unit * int(order.get("quantity", 0))


def order_weight_kg(order: dict) -> float:
    """订单总重量（kg）。"""
    return float(order.get("unit_weight_kg", 0)) * int(order.get("quantity", 0))


def order_density_ratio(order: dict) -> float:
    """货物容重比 r = 体积(m³) / 重量(t)。"""
    w_ton = order_weight_kg(order) / 1000.0
    if w_ton <= 1e-9:
        return 0.0
    return order_volume_m3(order) / w_ton


def fast_vehicle_prescreening(
    pending_orders: list[dict],
    fleet: list[dict],
    *,
    max_candidates: int = 10,
    density_tolerance: float = 2.0,
) -> list[dict]:
    """快速车型预筛选：只保留最有希望的候选组合。

    参数:
        pending_orders: 待配订单列表
        fleet: 车型池（每种车型的规格）
        max_candidates: 最多返回多少个候选组合
        density_tolerance: 容重比匹配容差（m³/t）

    返回:
        候选车辆组合列表，每个元素为 dict{vehicles, total_cost, total_volume_m3, ...}
    """
    if not pending_orders or not fleet:
        return []

    # 1. 计算货物总量
    total_vol = sum(order_volume_m3(o) for o in pending_orders)
    total_wgt = sum(order_weight_kg(o) for o in pending_orders)
    avg_cargo_density = total_vol / (total_wgt / 1000.0) if total_wgt > 0 else 0.0

    if total_vol <= 0 and total_wgt <= 0:
        return []

    # 2. 计算理论最少车辆数
    max_vehicle_vol = max(v.get("volume_m3", 0) for v in fleet)
    max_vehicle_wgt = max(v.get("max_weight_kg", 0) for v in fleet)

    min_vehicles_by_vol = math.ceil(total_vol / max_vehicle_vol) if max_vehicle_vol > 0 else 1
    min_vehicles_by_wgt = math.ceil(total_wgt / max_vehicle_wgt) if max_vehicle_wgt > 0 else 1
    min_vehicles = max(min_vehicles_by_vol, min_vehicles_by_wgt, 1)

    # 3. 生成候选组合（只考虑 [min_vehicles, min_vehicles+2]）
    candidates = []
    capacity_candidates = []
    for n_vehicles in range(min_vehicles, min_vehicles + 3):
        # 单一车型组合（n辆同车型）
        for vehicle in fleet:
            combo = _make_vehicle_combo([vehicle] * n_vehicles)
            if combo and _check_capacity(combo, total_vol, total_wgt):
                capacity_candidates.append(combo)
                # 容重比匹配检查
                if abs(combo["density_ratio"] - avg_cargo_density) < density_tolerance * 2:
                    candidates.append(combo)

        # 混合车型组合（2-3种车型）
        if n_vehicles == 2:
            for i, v1 in enumerate(fleet):
                for v2 in fleet[i:]:
                    combo = _make_vehicle_combo([v1, v2])
                    if combo and _check_capacity(combo, total_vol, total_wgt):
                        capacity_candidates.append(combo)
                        if abs(combo["density_ratio"] - avg_cargo_density) < density_tolerance * 2:
                            candidates.append(combo)

    # 容重比是排序偏好，不得在有容量可行车辆时把候选集清空。
    if not candidates:
        candidates = capacity_candidates

    # 4. 容重比匹配排序：优先选择容重比接近的组合
    scored_candidates = []
    for combo in candidates:
        density_diff = abs(combo["density_ratio"] - avg_cargo_density)
        # 综合评分：容重比匹配度 + 成本效益
        score = -density_diff * 10 - combo["total_cost"]
        scored_candidates.append((score, combo))

    scored_candidates.sort(reverse=True)

    # 5. 去重（相同车型组合只保留一个）
    seen = set()
    unique_candidates = []
    for _, combo in scored_candidates:
        key = tuple(sorted(combo["vehicle_ids"]))
        if key not in seen:
            seen.add(key)
            unique_candidates.append(combo)
            if len(unique_candidates) >= max_candidates:
                break

    return unique_candidates


def _make_vehicle_combo(vehicles: list[dict]) -> dict | None:
    """构建车辆组合选项。"""
    if not vehicles:
        return None

    vehicle_ids = [v["vehicle_type_id"] for v in vehicles]
    total_cost = sum(v.get("paper_cost_yuan", 0) for v in vehicles)
    total_vol = sum(v.get("volume_m3", 0) for v in vehicles)
    total_wgt = sum(v.get("max_weight_kg", 0) for v in vehicles)
    density_ratio = total_vol / (total_wgt / 1000.0) if total_wgt > 0 else 0.0

    return {
        "vehicle_ids": vehicle_ids,
        "vehicles": vehicles,
        "total_cost": total_cost,
        "total_volume_m3": total_vol,
        "total_weight_kg": total_wgt,
        "density_ratio": density_ratio,
    }


def _check_capacity(combo: dict, required_vol: float, required_wgt: float) -> bool:
    """检查车辆组合是否满足容量需求。"""
    return (
        combo["total_volume_m3"] >= required_vol - 1e-9
        and combo["total_weight_kg"] >= required_wgt - 1e-9
    )


def generate_smart_combinations(
    fleet: list[dict],
    pending_orders: list[dict],
    *,
    max_vehicles: int = 5,
) -> Iterator[dict]:
    """智能生成车辆组合：优先生成最有希望的组合。

    策略：
    1. 先尝试单车方案（最经济）
    2. 再尝试同型多车（批量发运）
    3. 最后尝试混合车型（容重适配）
    """
    if not fleet or not pending_orders:
        return

    total_vol = sum(order_volume_m3(o) for o in pending_orders)
    total_wgt = sum(order_weight_kg(o) for o in pending_orders)

    # 按成本排序（优先尝试便宜车型）
    sorted_fleet = sorted(fleet, key=lambda v: v.get("paper_cost_yuan", 0))

    # 1. 单车方案
    for vehicle in sorted_fleet:
        combo = _make_vehicle_combo([vehicle])
        if combo and _check_capacity(combo, total_vol, total_wgt):
            yield combo

    # 2. 同型多车（2-max_vehicles辆）
    for vehicle in sorted_fleet:
        for n in range(2, max_vehicles + 1):
            combo = _make_vehicle_combo([vehicle] * n)
            if combo and _check_capacity(combo, total_vol, total_wgt):
                yield combo

    # 3. 混合车型（双车组合）
    for i, v1 in enumerate(sorted_fleet):
        for v2 in sorted_fleet[i:]:
            combo = _make_vehicle_combo([v1, v2])
            if combo and _check_capacity(combo, total_vol, total_wgt):
                yield combo
