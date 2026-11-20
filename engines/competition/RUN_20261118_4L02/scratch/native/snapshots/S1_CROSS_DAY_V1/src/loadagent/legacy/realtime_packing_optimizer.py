# -*- coding: utf-8 -*-
"""实战型智能优化器 - 基于实际装箱效果选择最优方案

核心思路：
1. 快速尝试多种排序策略
2. 实际装箱评估每种策略的效果
3. 选择装载率最高的方案
4. 控制在合理时间内（<500ms）
"""

from __future__ import annotations

import time
from typing import List, Tuple, Optional
from dataclasses import dataclass

from src.models import CargoItem, Vehicle
from src.optimizer import BinPacking3D


@dataclass
class PackingResult:
    """装箱结果"""
    sorted_items: List[CargoItem]
    strategy_name: str
    volume_utilization: float
    placed_count: int
    unplaced_count: int


class RealTimePackingOptimizer:
    """实时装箱优化器 - 基于实际装箱效果"""

    def __init__(self, vehicle: Vehicle):
        self.vehicle = vehicle
        self.strategies = self._build_strategies()

    def _build_strategies(self):
        """构建排序策略"""
        return [
            ("large_first", self._large_first_sort, "大件优先"),
            ("heavy_first", self._heavy_first_sort, "重货优先"),
            ("base_area_first", self._base_area_first_sort, "底面积优先"),
            ("density_first", self._density_first_sort, "密度优先"),
            ("hybrid", self._hybrid_sort, "混合策略"),
        ]

    def _large_first_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """大件优先"""
        return sorted(items, key=lambda x: (
            '易碎' in x.category,  # 易碎品最后
            -(x.length * x.width * x.height),  # 体积大优先
            -x.weight,
            x.destination_seq or 999,
        ))

    def _heavy_first_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """重货优先"""
        return sorted(items, key=lambda x: (
            '易碎' in x.category,
            -x.weight,  # 重量大优先
            -(x.length * x.width * x.height),
            x.destination_seq or 999,
        ))

    def _base_area_first_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """底面积优先"""
        return sorted(items, key=lambda x: (
            '易碎' in x.category,
            -(x.length * x.width),  # 底面积大优先
            -x.height,
            -x.weight,
            x.destination_seq or 999,
        ))

    def _density_first_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """密度优先"""
        return sorted(items, key=lambda x: (
            '易碎' in x.category,
            -(x.weight / max(x.length * x.width * x.height, 1)),  # 密度大优先
            -x.weight,
            x.destination_seq or 999,
        ))

    def _hybrid_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """混合策略"""
        def calc_priority(item):
            volume = item.length * item.width * item.height
            weight = item.weight
            # 综合评分
            score = (volume / 1e6) * 0.5 + (weight / 500) * 0.5
            if '易碎' in item.category:
                score *= 0.1  # 易碎品降低优先级
            return score

        return sorted(items, key=lambda x: (
            '易碎' in x.category,
            -calc_priority(x),
            x.destination_seq or 999,
        ))

    def _quick_pack_test(self, sorted_items: List[CargoItem]) -> Tuple[float, int, int]:
        """
        快速装箱测试

        Returns:
            (体积利用率, 已装数量, 未装数量)
        """
        packer = BinPacking3D(self.vehicle)
        placed_count = 0
        total_volume = 0.0

        for item in sorted_items:
            placement = packer.try_place_item(item)
            if placement:
                placed_count += 1
                total_volume += placement.length * placement.width * placement.height

        volume_util = (total_volume / self.vehicle.max_volume * 100) if self.vehicle.max_volume > 0 else 0
        unplaced_count = len(sorted_items) - placed_count

        return volume_util, placed_count, unplaced_count

    def find_best_strategy(
        self,
        items: List[CargoItem],
        max_strategies: int = 5,
        time_limit_ms: float = 300
    ) -> Tuple[List[CargoItem], dict]:
        """
        寻找最优装载策略

        Args:
            items: 货物列表
            max_strategies: 最多尝试的策略数
            time_limit_ms: 时间限制（毫秒）

        Returns:
            (最优排序, 优化信息)
        """
        if not items:
            return items, {"status": "empty"}

        start_time = time.perf_counter()
        results = []

        # 尝试每种策略
        for i, (name, sort_func, desc) in enumerate(self.strategies[:max_strategies]):
            # 检查时间限制
            elapsed = (time.perf_counter() - start_time) * 1000
            if elapsed > time_limit_ms:
                break

            # 应用排序
            sorted_items = sort_func(items)

            # 实际装箱测试
            volume_util, placed, unplaced = self._quick_pack_test(sorted_items)

            results.append(PackingResult(
                sorted_items=sorted_items,
                strategy_name=name,
                volume_utilization=volume_util,
                placed_count=placed,
                unplaced_count=unplaced,
            ))

        # 选择最优策略：优先最大化已装数量，其次体积利用率
        if results:
            best_result = max(results, key=lambda r: (r.placed_count, r.volume_utilization))
        else:
            # 超时或无结果，返回原始顺序
            return items, {"status": "timeout"}

        elapsed_total = (time.perf_counter() - start_time) * 1000

        info = {
            "status": "success",
            "best_strategy": best_result.strategy_name,
            "best_volume_util": best_result.volume_utilization,
            "best_placed": best_result.placed_count,
            "best_unplaced": best_result.unplaced_count,
            "attempts": len(results),
            "processing_time_ms": elapsed_total,
            "all_results": {
                r.strategy_name: {
                    "volume_util": r.volume_utilization,
                    "placed": r.placed_count,
                    "unplaced": r.unplaced_count,
                }
                for r in results
            },
        }

        return best_result.sorted_items, info


def optimize_for_vehicle(
    items: List[CargoItem],
    vehicle: Vehicle,
    verbose: bool = False
) -> List[CargoItem]:
    """
    为指定车辆优化货物装载顺序

    这是推荐的使用接口：
    1. 快速尝试5种排序策略
    2. 实际装箱测试每种策略
    3. 选择装载效果最好的
    4. 控制在300ms内完成

    Example:
        vehicle = VehicleLibrary.get_vehicle("V6800")
        optimized_items = optimize_for_vehicle(items, vehicle)
    """
    optimizer = RealTimePackingOptimizer(vehicle)
    optimized_items, info = optimizer.find_best_strategy(items)

    if verbose and info.get("status") == "success":
        print(f"[优化] 尝试 {info['attempts']} 种策略")
        print(f"[优化] 最优: {info['best_strategy']}")
        print(f"[优化] 体积利用率: {info['best_volume_util']:.2f}%")
        print(f"[优化] 已装/未装: {info['best_placed']}/{info['best_unplaced']}")
        print(f"[优化] 耗时: {info['processing_time_ms']:.0f}ms")

    return optimized_items
