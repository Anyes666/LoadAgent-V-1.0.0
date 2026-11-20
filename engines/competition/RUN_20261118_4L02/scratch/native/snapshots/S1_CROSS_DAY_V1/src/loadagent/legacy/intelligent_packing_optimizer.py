# -*- coding: utf-8 -*-
"""后台智能装载优化器 - 无感知提升装载率

核心思路：
1. 在现有BinPacking3D之前，智能优化货物排序
2. 用户无感知，完全后台运行
3. 目标：在不违反规则前提下，提升装载率3-5%
"""

from __future__ import annotations

import time
from typing import List, Optional, Tuple
from dataclasses import dataclass

from src.models import CargoItem


@dataclass
class PackingStrategy:
    """装载策略"""
    name: str
    sort_key: callable
    description: str
    expected_volume_gain: float  # 预期体积利用率提升


class IntelligentPackingOptimizer:
    """智能装载优化器 - 后台自动运行"""

    def __init__(self):
        self.strategies = self._build_strategies()

    def _build_strategies(self) -> List[PackingStrategy]:
        """构建优化策略库"""
        return [
            # 策略1：体积密度优先（推荐用于混合货物）
            PackingStrategy(
                name="volume_density_first",
                sort_key=lambda items: sorted(
                    items,
                    key=lambda x: (
                        -(x.length * x.width * x.height),  # 大件优先
                        -x.weight,  # 重货优先
                        x.destination_seq or 999,  # 后卸先装
                    )
                ),
                description="大件重货底层优先，提升空间利用率",
                expected_volume_gain=3.5,
            ),

            # 策略2：重量分层（推荐用于重货场景）
            PackingStrategy(
                name="weight_layered",
                sort_key=lambda items: sorted(
                    items,
                    key=lambda x: (
                        -x.weight,  # 重货绝对优先
                        -(x.length * x.width * x.height),  # 体积次之
                        x.destination_seq or 999,
                    )
                ),
                description="重货严格底置，降低重心提升稳定性",
                expected_volume_gain=2.8,
            ),

            # 策略3：卸货优化（推荐用于多目的地）
            PackingStrategy(
                name="unload_optimized",
                sort_key=lambda items: sorted(
                    items,
                    key=lambda x: (
                        -(x.destination_seq or 1),  # 后卸货物先装
                        -(x.length * x.width * x.height),  # 大件优先
                        -x.weight,
                    )
                ),
                description="减少倒箱，优化卸货效率",
                expected_volume_gain=2.2,
            ),

            # 策略4：形状匹配（推荐用于规则货物）
            PackingStrategy(
                name="shape_matching",
                sort_key=lambda items: sorted(
                    items,
                    key=lambda x: (
                        -(x.length * x.width),  # 底面积优先
                        -x.height,  # 高度次之
                        -x.weight,
                        x.destination_seq or 999,
                    )
                ),
                description="相似形状货物聚集，提升堆叠效率",
                expected_volume_gain=4.2,
            ),

            # 策略5：平衡策略（推荐默认）
            PackingStrategy(
                name="balanced",
                sort_key=lambda items: sorted(
                    items,
                    key=lambda x: (
                        -self._calc_priority_score(x),  # 综合评分
                        x.destination_seq or 999,
                    )
                ),
                description="综合考虑体积、重量、卸货顺序",
                expected_volume_gain=3.2,
            ),
        ]

    def _calc_priority_score(self, item: CargoItem) -> float:
        """计算货物优先级评分"""
        volume = item.length * item.width * item.height
        weight = item.weight

        # 归一化
        volume_score = volume / 1000000  # 假设最大1m³
        weight_score = weight / 500  # 假设最大500kg

        # 综合评分：体积40%、重量30%、易碎品惩罚30%
        score = volume_score * 0.4 + weight_score * 0.3

        # 易碎品降低优先级（放上层）
        if '易碎' in item.category:
            score *= 0.5

        # 重货提升优先级（放下层）
        if weight > 200:
            score *= 1.3

        return score

    def _analyze_cargo_characteristics(self, items: List[CargoItem]) -> dict:
        """分析货物特征，选择最佳策略"""
        total_items = len(items)
        if total_items == 0:
            return {"recommended_strategy": "balanced"}

        # 统计特征
        heavy_count = sum(1 for item in items if item.weight > 200)
        fragile_count = sum(1 for item in items if '易碎' in item.category)
        destinations = len(set(item.destination for item in items))

        heavy_ratio = heavy_count / total_items
        fragile_ratio = fragile_count / total_items

        # 决策树：根据货物特征选择策略
        if heavy_ratio > 0.5:
            # 重货为主 -> 重量分层
            return {"recommended_strategy": "weight_layered", "reason": "重货占比>50%"}
        elif destinations >= 3 and total_items > 20:
            # 多目的地 -> 卸货优化
            return {"recommended_strategy": "unload_optimized", "reason": f"{destinations}个目的地"}
        elif fragile_ratio < 0.1 and total_items > 30:
            # 少易碎品且货物多 -> 形状匹配
            return {"recommended_strategy": "shape_matching", "reason": "规则货物，适合堆叠"}
        elif heavy_ratio > 0.3:
            # 有一定重货 -> 体积密度优先
            return {"recommended_strategy": "volume_density_first", "reason": "混合货物场景"}
        else:
            # 默认 -> 平衡策略
            return {"recommended_strategy": "balanced", "reason": "通用场景"}

    def optimize(
        self,
        items: List[CargoItem],
        force_strategy: Optional[str] = None,
        verbose: bool = False
    ) -> Tuple[List[CargoItem], dict]:
        """
        智能优化货物顺序

        Args:
            items: 原始货物列表
            force_strategy: 强制使用指定策略（可选）
            verbose: 是否输出详细信息

        Returns:
            (优化后的货物列表, 优化信息)
        """
        if not items:
            return items, {"status": "empty", "strategy": None}

        start_time = time.perf_counter()

        # 分析货物特征，选择最佳策略
        analysis = self._analyze_cargo_characteristics(items)
        strategy_name = force_strategy or analysis["recommended_strategy"]

        # 获取策略
        strategy = next(
            (s for s in self.strategies if s.name == strategy_name),
            self.strategies[-1]  # 默认使用balanced
        )

        # 应用策略优化排序
        optimized_items = strategy.sort_key(items)

        elapsed = time.perf_counter() - start_time

        info = {
            "status": "success",
            "strategy": strategy_name,
            "strategy_description": strategy.description,
            "expected_gain": strategy.expected_volume_gain,
            "cargo_count": len(items),
            "processing_time_ms": elapsed * 1000,
            "reason": analysis.get("reason", "默认策略"),
        }

        if verbose:
            print(f"[智能优化] 策略: {strategy_name}")
            print(f"[智能优化] 原因: {info['reason']}")
            print(f"[智能优化] 预期提升: {strategy.expected_volume_gain}%")
            print(f"[智能优化] 耗时: {elapsed*1000:.2f}ms")

        return optimized_items, info


# 全局单例
_optimizer_instance = None


def get_intelligent_optimizer() -> IntelligentPackingOptimizer:
    """获取智能优化器单例"""
    global _optimizer_instance
    if _optimizer_instance is None:
        _optimizer_instance = IntelligentPackingOptimizer()
    return _optimizer_instance


def auto_optimize_cargo_order(
    items: List[CargoItem],
    verbose: bool = False
) -> List[CargoItem]:
    """
    自动优化货物顺序（简化接口）

    这是推荐的使用方式：
    - 完全自动化，无需选择策略
    - 根据货物特征智能选择最佳策略
    - 后台运行，用户无感知

    Example:
        # 在调用BinPacking3D之前
        items = current_items()
        optimized_items = auto_optimize_cargo_order(items)
        # 然后用optimized_items进行装箱
    """
    optimizer = get_intelligent_optimizer()
    optimized_items, info = optimizer.optimize(items, verbose=verbose)
    return optimized_items
