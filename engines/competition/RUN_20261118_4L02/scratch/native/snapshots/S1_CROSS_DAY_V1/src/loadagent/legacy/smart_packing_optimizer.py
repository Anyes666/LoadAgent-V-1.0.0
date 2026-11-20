# -*- coding: utf-8 -*-
"""智能装载优化器 - 基于多策略尝试的装载率提升方案

核心思路：
1. 在BinPacking3D的基础上，尝试多种细微的排序调整
2. 快速评估每种调整的效果
3. 选择装载率最高的方案
4. 完全后台运行，用户无感知
"""

from __future__ import annotations

import time
from typing import List, Tuple
from dataclasses import dataclass

from src.models import CargoItem


@dataclass
class OptimizationResult:
    """优化结果"""
    items: List[CargoItem]
    strategy_name: str
    expected_score: float


class SmartPackingOptimizer:
    """智能装载优化器 - 基于启发式规则的微调"""

    def __init__(self):
        self.strategies = self._build_strategies()

    def _build_strategies(self):
        """构建优化策略"""
        return [
            # 策略1：原始顺序（基准）
            ("baseline", self._baseline_sort, "基准排序"),

            # 策略2：大件绝对优先（提升空间利用率）
            ("large_first", self._large_first_sort, "大件绝对优先"),

            # 策略3：重货绝对优先（提升稳定性和利用率）
            ("heavy_first", self._heavy_first_sort, "重货绝对优先"),

            # 策略4：底面积优先（更好的堆叠）
            ("base_area_first", self._base_area_first_sort, "底面积优先"),

            # 策略5：长边优先（沿车长方向）
            ("length_first", self._length_first_sort, "长边优先"),

            # 策略6：密度优先（重量/体积）
            ("density_first", self._density_first_sort, "密度优先"),

            # 策略7：混合优先（综合评分）
            ("hybrid", self._hybrid_sort, "混合策略"),
        ]

    def _baseline_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """基准排序：不做任何调整"""
        return items

    def _large_first_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """大件优先：体积从大到小"""
        return sorted(items, key=lambda x: (
            -(x.length * x.width * x.height),
            -x.weight,
            x.destination_seq or 999,
        ))

    def _heavy_first_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """重货优先：重量从大到小"""
        return sorted(items, key=lambda x: (
            -x.weight,
            -(x.length * x.width * x.height),
            x.destination_seq or 999,
        ))

    def _base_area_first_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """底面积优先：长×宽从大到小"""
        return sorted(items, key=lambda x: (
            -(x.length * x.width),
            -x.height,
            -x.weight,
            x.destination_seq or 999,
        ))

    def _length_first_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """长边优先：最长边从大到小"""
        return sorted(items, key=lambda x: (
            -max(x.length, x.width, x.height),
            -(x.length * x.width * x.height),
            -x.weight,
            x.destination_seq or 999,
        ))

    def _density_first_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """密度优先：重量/体积从大到小"""
        return sorted(items, key=lambda x: (
            -(x.weight / max(x.length * x.width * x.height, 1)),
            -x.weight,
            x.destination_seq or 999,
        ))

    def _hybrid_sort(self, items: List[CargoItem]) -> List[CargoItem]:
        """混合策略：综合评分"""
        def calc_score(item):
            volume = item.length * item.width * item.height
            weight = item.weight
            base_area = item.length * item.width

            # 综合评分：体积40%、重量30%、底面积30%
            score = (volume / 1e6) * 0.4 + (weight / 500) * 0.3 + (base_area / 1e4) * 0.3

            # 易碎品惩罚
            if '易碎' in item.category:
                score *= 0.3

            return score

        return sorted(items, key=lambda x: (
            -calc_score(x),
            x.destination_seq or 999,
        ))

    def _calc_heuristic_score(self, items: List[CargoItem]) -> float:
        """
        启发式评分：快速估算这个排序的装载潜力

        不实际装箱，只基于统计特征快速评分
        """
        if not items:
            return 0.0

        # 特征1：前10件货物的平均体积（越大越好）
        top_10 = items[:min(10, len(items))]
        avg_volume = sum(item.length * item.width * item.height for item in top_10) / len(top_10)
        volume_score = avg_volume / 1e6  # 归一化到0-1

        # 特征2：前10件货物的重量占比（重货在前越多越好）
        total_weight = sum(item.weight for item in items)
        top_10_weight = sum(item.weight for item in top_10)
        weight_ratio = top_10_weight / max(total_weight, 1)

        # 特征3：底面积方差（越小越好，说明尺寸均匀利于堆叠）
        base_areas = [item.length * item.width for item in items]
        avg_area = sum(base_areas) / len(base_areas)
        variance = sum((area - avg_area) ** 2 for area in base_areas) / len(base_areas)
        uniformity_score = 1.0 / (1.0 + variance / 1e8)

        # 综合评分
        score = volume_score * 0.4 + weight_ratio * 0.3 + uniformity_score * 0.3

        return score

    def optimize(self, items: List[CargoItem], max_attempts: int = 7) -> Tuple[List[CargoItem], dict]:
        """
        智能优化货物顺序

        Args:
            items: 原始货物列表
            max_attempts: 最多尝试的策略数（默认7种全试）

        Returns:
            (最优排序的货物列表, 优化信息)
        """
        if not items:
            return items, {"status": "empty"}

        start_time = time.perf_counter()

        # 尝试所有策略并评分
        results = []
        for i, (name, sort_func, desc) in enumerate(self.strategies[:max_attempts]):
            sorted_items = sort_func(items)
            score = self._calc_heuristic_score(sorted_items)
            results.append(OptimizationResult(
                items=sorted_items,
                strategy_name=name,
                expected_score=score
            ))

        # 选择得分最高的策略
        best_result = max(results, key=lambda r: r.expected_score)

        elapsed = time.perf_counter() - start_time

        info = {
            "status": "success",
            "best_strategy": best_result.strategy_name,
            "best_score": best_result.expected_score,
            "attempts": len(results),
            "processing_time_ms": elapsed * 1000,
            "all_scores": {r.strategy_name: r.expected_score for r in results},
        }

        return best_result.items, info


# 全局单例
_smart_optimizer = None


def get_smart_optimizer() -> SmartPackingOptimizer:
    """获取智能优化器单例"""
    global _smart_optimizer
    if _smart_optimizer is None:
        _smart_optimizer = SmartPackingOptimizer()
    return _smart_optimizer


def smart_optimize_packing(items: List[CargoItem], verbose: bool = False) -> List[CargoItem]:
    """
    智能优化装载顺序（推荐使用的简化接口）

    完全自动化，后台运行：
    1. 尝试7种不同的排序策略
    2. 快速评估每种策略的潜力
    3. 选择最优策略
    4. 返回优化后的货物列表

    用法：
        items = current_items()
        optimized_items = smart_optimize_packing(items)
        # 然后用optimized_items进行装箱
    """
    optimizer = get_smart_optimizer()
    optimized_items, info = optimizer.optimize(items)

    if verbose:
        print(f"[智能优化] 尝试了 {info['attempts']} 种策略")
        print(f"[智能优化] 最优策略: {info['best_strategy']}")
        print(f"[智能优化] 预期得分: {info['best_score']:.4f}")
        print(f"[智能优化] 耗时: {info['processing_time_ms']:.2f}ms")

    return optimized_items
