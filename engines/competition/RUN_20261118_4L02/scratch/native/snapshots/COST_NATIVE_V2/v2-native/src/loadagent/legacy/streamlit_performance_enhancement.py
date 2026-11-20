# -*- coding: utf-8 -*-
"""Streamlit性能增强模块 - 混合算法优化"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from src.models import CargoItem, Vehicle
from src.stability_optimizer import StabilityOptimizer, StabilityConfig


class StreamlitPerformanceEnhancer:
    """Streamlit应用性能增强器 - 使用混合算法策略"""

    def __init__(self):
        self.stability_optimizer = None
        self.preview_cache = {}

    def quick_preview(
        self,
        cargo_items: List[CargoItem],
        strategy: str = "stability_first"
    ) -> Dict[str, Any]:
        """快速预览：使用StabilityOptimizer进行秒级估算

        Args:
            cargo_items: 货物列表
            strategy: 优化策略 (stability_first/cost_first/utilization_first)

        Returns:
            预览结果字典，包含：
            - vehicle_count: 预估车辆数
            - volume_utilization: 预估体积利用率
            - processing_time: 处理耗时
            - strategy_recommendation: 策略建议
        """
        start_time = time.perf_counter()

        # 初始化优化器
        if self.stability_optimizer is None:
            config = StabilityConfig()
            self.stability_optimizer = StabilityOptimizer(config)

        # 转换货物数据格式
        cargo_data = []
        for item in cargo_items:
            for _ in range(item.quantity):
                cargo_data.append({
                    'cargo_id': item.id,
                    'length_cm': item.length,
                    'width_cm': item.width,
                    'height_cm': item.height,
                    'weight_kg': item.weight,
                    'destination': item.destination,
                    'unload_seq': item.destination_seq or 1,
                    'category': item.category,
                    'fragile': 'yes' if '易碎' in item.category else 'no',
                    'can_rotate': 'yes' if item.is_rotatable else 'no',
                    'can_stack': 'yes' if item.is_stackable else 'no',
                })

        # 创建车辆数据（使用预设车辆库）
        import pandas as pd
        vehicle_data = [
            {
                'vehicle_id': 'V4200',
                'inner_length_cm': 420,
                'inner_width_cm': 180,
                'inner_height_cm': 180,
                'max_weight_kg': 1500,
            },
            {
                'vehicle_id': 'V6800',
                'inner_length_cm': 680,
                'inner_width_cm': 240,
                'inner_height_cm': 250,
                'max_weight_kg': 10000,
            },
            {
                'vehicle_id': 'V9600',
                'inner_length_cm': 960,
                'inner_width_cm': 240,
                'inner_height_cm': 250,
                'max_weight_kg': 18000,
            },
        ]

        cargo_df = pd.DataFrame(cargo_data)
        vehicle_df = pd.DataFrame(vehicle_data)

        # 运行快速优化
        result = self.stability_optimizer.optimize(cargo_df, vehicle_df, strategy=strategy)

        processing_time = time.perf_counter() - start_time

        # 提取结果
        metrics = result.get('metrics', {})
        vehicle_count = metrics.get('expected_vehicle_count', 0)
        volume_util = metrics.get('expected_volume_utilization', 0) * 100
        weight_util = metrics.get('expected_weight_utilization', 0) * 100

        # 获取优化后的货物顺序
        optimized_sequence = []
        if 'optimized_cargo' in result and isinstance(result['optimized_cargo'], pd.DataFrame):
            optimized_sequence = result['optimized_cargo']['cargo_id'].tolist()

        return {
            'vehicle_count': vehicle_count,
            'volume_utilization': volume_util,
            'weight_utilization': weight_util,
            'processing_time': processing_time,
            'strategy': strategy,
            'optimized_sequence': optimized_sequence,
            'status': 'success' if result.get('status') == 'success' else 'failed',
        }

    def compare_strategies(
        self,
        cargo_items: List[CargoItem]
    ) -> Dict[str, Dict[str, Any]]:
        """快速对比三种策略（总耗时<0.03秒）

        Returns:
            三种策略的对比结果
        """
        strategies = ['stability_first', 'cost_first', 'utilization_first']
        results = {}

        for strategy in strategies:
            results[strategy] = self.quick_preview(cargo_items, strategy)

        return results

    def get_optimized_sequence(
        self,
        cargo_items: List[CargoItem],
        strategy: str = "stability_first"
    ) -> List[CargoItem]:
        """获取优化后的货物排序（用于精确装箱）

        这个排序可以直接传给BinPacking3D，提升装箱效率
        """
        result = self.quick_preview(cargo_items, strategy)

        if result['status'] != 'success':
            return cargo_items  # 失败时返回原序列

        # 根据优化后的顺序重排cargo_items
        optimized_sequence = result.get('optimized_sequence', [])
        if not optimized_sequence:
            return cargo_items

        # 创建ID到item的映射
        item_map = {item.id: item for item in cargo_items}

        # 按优化后的顺序重组
        reordered = []
        seen = set()
        for cargo_id in optimized_sequence:
            if cargo_id in item_map and cargo_id not in seen:
                reordered.append(item_map[cargo_id])
                seen.add(cargo_id)

        # 添加未在序列中的货物
        for item in cargo_items:
            if item.id not in seen:
                reordered.append(item)

        return reordered


# 全局单例
_enhancer_instance = None


def get_performance_enhancer() -> StreamlitPerformanceEnhancer:
    """获取性能增强器单例"""
    global _enhancer_instance
    if _enhancer_instance is None:
        _enhancer_instance = StreamlitPerformanceEnhancer()
    return _enhancer_instance
