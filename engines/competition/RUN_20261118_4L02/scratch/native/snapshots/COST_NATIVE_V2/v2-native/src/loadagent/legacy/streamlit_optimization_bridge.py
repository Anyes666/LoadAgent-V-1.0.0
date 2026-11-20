# -*- coding: utf-8 -*-
"""Streamlit后台智能优化集成模块

集成实时装箱优化器到LoadingAgent流程中
"""

from __future__ import annotations

from typing import List, Optional
from src.models import CargoItem, Vehicle, VehicleLibrary
from src.realtime_packing_optimizer import optimize_for_vehicle


def smart_optimize_before_packing(
    items: List[CargoItem],
    vehicle_key: Optional[str] = None,
    objective_mode: str = "balanced"
) -> List[CargoItem]:
    """
    在装箱前智能优化货物顺序

    Args:
        items: 货物列表
        vehicle_key: 指定车辆类型（如"V6800"）
        objective_mode: 优化目标模式

    Returns:
        优化后的货物列表
    """
    if not items:
        return items

    # 获取目标车辆
    if vehicle_key:
        vehicle = VehicleLibrary.get_vehicle(vehicle_key)
    else:
        # 自动选择：估算货物总体积，选择合适车辆
        total_volume = sum(
            item.length * item.width * item.height * item.quantity
            for item in items
        )
        total_weight = sum(item.weight * item.quantity for item in items)

        # 根据体积选择车辆
        if total_volume < 10_000_000:  # 10m³
            vehicle = VehicleLibrary.get_vehicle("V4200")
        elif total_volume < 30_000_000:  # 30m³
            vehicle = VehicleLibrary.get_vehicle("V6800")
        else:
            vehicle = VehicleLibrary.get_vehicle("V9600")

    if not vehicle:
        # 如果无法获取车辆，使用默认车辆
        vehicle = Vehicle(
            id="DEFAULT",
            vehicle_type="标准车辆",
            length=680,
            width=240,
            height=250,
            max_weight=10000,
        )

    # 执行优化
    try:
        optimized_items = optimize_for_vehicle(items, vehicle, verbose=False)
        return optimized_items
    except Exception:
        # 优化失败，返回原始顺序
        return items


def get_simple_sort_strategy(objective_mode: str) -> str:
    """根据优化目标返回简单的排序策略"""
    strategy_map = {
        "space_first": "large_first",
        "delivery_first": "base_area_first",
        "damage_first": "heavy_first",
        "balanced": "hybrid",
    }
    return strategy_map.get(objective_mode, "hybrid")
