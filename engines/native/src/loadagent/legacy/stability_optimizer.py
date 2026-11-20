"""
装载稳定性优化器 (Stability Optimizer)
========================================
目标：在保证安全的前提下，最小化成本，最大化装载率

核心功能：
1. 重心稳定性约束 - R008重心偏移检测
2. 支撑稳定性约束 - R010完全支撑检查
3. 重量分层约束 - R007重货底置
4. 倒箱风险控制 - R006卸货顺序
5. 易碎品保护 - R005易碎品禁压

优化目标：
- 主目标：减少车辆数（成本最低）
- 次目标：提高装载率（体积利用率 + 重量利用率）
- 约束：所有安全规则必须满足

策略：
1. 货物预处理：按密度、重量、卸货顺序分组
2. 车辆选择：密度匹配 + 容量匹配
3. 装载顺序：重货先装、底层先装、后卸先装
4. 位置优化：重心居中、支撑充分、易碎品顶部
"""

from typing import List, Dict, Tuple, Optional
import pandas as pd
import numpy as np


class StabilityConfig:
    """稳定性优化配置"""

    # 重心约束
    MAX_CENTER_OFFSET_RATIO = 0.15  # 重心偏移不超过车长15%
    TARGET_CENTER_OFFSET_RATIO = 0.05  # 目标重心偏移5%以内

    # 支撑约束
    MIN_SUPPORT_RATIO = 0.7  # 最小支撑面积比例70%
    TARGET_SUPPORT_RATIO = 0.85  # 目标支撑比例85%

    # 重量分层
    HEAVY_CARGO_THRESHOLD_KG = 200  # 重货阈值200kg
    HEAVY_LAYER_HEIGHT_RATIO = 0.5  # 重货层高度占比50%

    # 装载率目标
    MIN_VOLUME_UTIL = 0.30  # 最低体积利用率30%
    TARGET_VOLUME_UTIL = 0.65  # 目标体积利用率65%
    MIN_WEIGHT_UTIL = 0.40  # 最低重量利用率40%
    TARGET_WEIGHT_UTIL = 0.75  # 目标重量利用率75%


class CargoGroup:
    """货物分组"""

    def __init__(self, cargo_df: pd.DataFrame):
        self.cargo_df = cargo_df.copy()
        self._calculate_properties()

    def _calculate_properties(self):
        """计算货物属性"""
        df = self.cargo_df

        # 计算体积
        if 'volume_m3' not in df.columns:
            df['volume_m3'] = (
                df['length_cm'] * df['width_cm'] * df['height_cm']
            ) / 1e6

        # 计算密度比
        if 'density_ratio' not in df.columns:
            df['density_ratio'] = df['volume_m3'] / df['weight_kg']

        # 判断重货
        if 'is_heavy' not in df.columns:
            df['is_heavy'] = df['weight_kg'] >= StabilityConfig.HEAVY_CARGO_THRESHOLD_KG

        # 判断易碎
        if 'fragile' not in df.columns:
            df['fragile'] = False
        else:
            # 处理字符串形式的布尔值 ('yes'/'no', 'true'/'false', '1'/'0')
            if df['fragile'].dtype == 'object':
                df['fragile'] = df['fragile'].astype(str).str.lower().isin(['yes', 'true', '1', 'y'])
            else:
                df['fragile'] = df['fragile'].fillna(False).astype(bool)

        # 卸货顺序
        if 'unload_seq' not in df.columns:
            if 'unload_sequence' in df.columns:
                df['unload_seq'] = df['unload_sequence']
            else:
                df['unload_seq'] = 1

    def segment_by_density(self) -> Dict[str, pd.DataFrame]:
        """按密度分段"""
        df = self.cargo_df
        return {
            'heavy_dense': df[df['density_ratio'] < 0.002].copy(),
            'medium': df[(df['density_ratio'] >= 0.002) & (df['density_ratio'] < 0.005)].copy(),
            'light_bulky': df[df['density_ratio'] >= 0.005].copy(),
        }

    def segment_by_weight(self) -> Dict[str, pd.DataFrame]:
        """按重量分段"""
        df = self.cargo_df
        return {
            'heavy': df[df['is_heavy']].copy(),
            'light': df[~df['is_heavy']].copy(),
        }

    def segment_by_unload_order(self) -> Dict[int, pd.DataFrame]:
        """按卸货顺序分组"""
        df = self.cargo_df
        groups = {}
        for seq in sorted(df['unload_seq'].unique()):
            groups[seq] = df[df['unload_seq'] == seq].copy()
        return groups

    def get_fragile_items(self) -> pd.DataFrame:
        """获取易碎品"""
        return self.cargo_df[self.cargo_df['fragile']].copy()


class VehicleSelector:
    """车辆选择器 - 密度匹配 + 容量匹配"""

    def __init__(self, vehicle_df: pd.DataFrame):
        self.vehicle_df = vehicle_df.copy()
        self._calculate_vehicle_properties()

    def _calculate_vehicle_properties(self):
        """计算车辆属性"""
        df = self.vehicle_df

        # 计算车辆容积
        if 'max_volume_m3' not in df.columns:
            df['max_volume_m3'] = (
                df['inner_length_cm'] * df['inner_width_cm'] * df['inner_height_cm']
            ) / 1e6

        # 计算车辆密度比
        if 'vehicle_density_ratio' not in df.columns:
            df['vehicle_density_ratio'] = df['max_volume_m3'] / df['max_weight_kg']

        # 按密度比排序
        df['density_rank'] = df['vehicle_density_ratio'].rank()

    def select_for_cargo_segment(
        self,
        cargo_segment: pd.DataFrame,
        segment_name: str,
    ) -> pd.DataFrame:
        """为货物段选择合适车辆"""

        total_weight = cargo_segment['weight_kg'].sum()
        total_volume = cargo_segment['volume_m3'].sum()
        avg_density_ratio = total_volume / total_weight if total_weight > 0 else 0

        # 筛选满足容量要求的车辆
        candidates = self.vehicle_df[
            (self.vehicle_df['max_weight_kg'] >= total_weight * 0.1) &  # 至少能装10%
            (self.vehicle_df['max_volume_m3'] >= total_volume * 0.1)
        ].copy()

        if candidates.empty:
            return self.vehicle_df.copy()

        # 计算密度匹配度
        candidates['density_match_score'] = 1 - np.abs(
            candidates['vehicle_density_ratio'] - avg_density_ratio
        ) / avg_density_ratio

        # 按匹配度排序
        candidates = candidates.sort_values(
            'density_match_score',
            ascending=False
        )

        return candidates


class LoadingSequencer:
    """装载顺序优化器"""

    @staticmethod
    def sort_for_stability(cargo_df: pd.DataFrame) -> pd.DataFrame:
        """
        稳定性优先排序策略：
        1. 重货优先（降低重心）
        2. 密度大的优先（降低重心）
        3. 后卸货的先装（减少倒箱）
        4. 易碎品最后（避免被压）
        5. 体积大的优先（提高利用率）
        """
        df = cargo_df.copy()

        # 确保必要的列存在
        if 'volume_m3' not in df.columns:
            df['volume_m3'] = (
                df['length_cm'] * df['width_cm'] * df['height_cm']
            ) / 1e6

        if 'density_ratio' not in df.columns:
            df['density_ratio'] = df['volume_m3'] / df['weight_kg']

        if 'fragile' not in df.columns:
            df['fragile'] = False
        else:
            # 处理字符串形式的布尔值 ('yes'/'no', 'true'/'false', '1'/'0')
            if df['fragile'].dtype == 'object':
                df['fragile'] = df['fragile'].astype(str).str.lower().isin(['yes', 'true', '1', 'y'])
            else:
                df['fragile'] = df['fragile'].fillna(False).astype(bool)

        if 'unload_seq' not in df.columns:
            if 'unload_sequence' in df.columns:
                df['unload_seq'] = df['unload_sequence']
            else:
                df['unload_seq'] = 1

        # 计算综合排序分数
        df['sort_score'] = (
            df['weight_kg'] * 100 +  # 重量权重最高
            (1 / df['density_ratio']) * 50 +  # 密度权重中等
            (10 - df['unload_seq']) * 30 +  # 卸货顺序权重中等
            df['volume_m3'] * 1e6 * 10  # 体积权重较低
        )

        # 易碎品降权（排到后面）
        fragile_mask = df['fragile'] == True
        if fragile_mask.any():
            df.loc[fragile_mask, 'sort_score'] *= 0.1

        # 按分数降序排序
        return df.sort_values('sort_score', ascending=False)

    @staticmethod
    def sort_by_weight_heavy_first(cargo_df: pd.DataFrame) -> pd.DataFrame:
        """重货优先排序"""
        return cargo_df.sort_values('weight_kg', ascending=False)

    @staticmethod
    def sort_by_unload_reverse(cargo_df: pd.DataFrame) -> pd.DataFrame:
        """后卸先装排序"""
        return cargo_df.sort_values('unload_seq', ascending=False)

    @staticmethod
    def sort_by_density_dense_first(cargo_df: pd.DataFrame) -> pd.DataFrame:
        """高密度优先排序"""
        df = cargo_df.copy()

        # 确保 density_ratio 存在
        if 'density_ratio' not in df.columns:
            if 'volume_m3' not in df.columns:
                df['volume_m3'] = (
                    df['length_cm'] * df['width_cm'] * df['height_cm']
                ) / 1e6
            df['density_ratio'] = df['volume_m3'] / df['weight_kg']

        return df.sort_values('density_ratio', ascending=True)


class StabilityOptimizer:
    """装载稳定性优化器 - 主入口"""

    def __init__(self, config: Optional[StabilityConfig] = None):
        self.config = config or StabilityConfig()

    def optimize(
        self,
        cargo_df: pd.DataFrame,
        vehicle_df: pd.DataFrame,
        strategy: str = "stability_first"
    ) -> Dict:
        """
        优化装载方案

        Parameters:
        -----------
        cargo_df : pd.DataFrame
            货物数据，必须包含列：cargo_id, length_cm, width_cm, height_cm, weight_kg
        vehicle_df : pd.DataFrame
            车辆数据，必须包含列：vehicle_id, inner_length_cm, inner_width_cm,
                                 inner_height_cm, max_weight_kg
        strategy : str
            优化策略：
            - "stability_first": 稳定性优先（默认）
            - "cost_first": 成本优先（减少车辆数）
            - "utilization_first": 利用率优先

        Returns:
        --------
        Dict: {
            "strategy": str,
            "cargo_sorted": pd.DataFrame,  # 排序后的货物
            "vehicle_sorted": pd.DataFrame,  # 排序后的车辆
            "loading_plan": Dict,  # 装载计划
            "metrics": Dict,  # 优化指标
        }
        """

        # 1. 货物分组与分析
        cargo_group = CargoGroup(cargo_df)
        segments = cargo_group.segment_by_density()

        # 2. 车辆选择
        vehicle_selector = VehicleSelector(vehicle_df)

        # 3. 装载顺序优化
        if strategy == "stability_first":
            sorted_cargo = LoadingSequencer.sort_for_stability(cargo_df)
        elif strategy == "cost_first":
            # 成本优先：按体积降序，尽量填满车辆
            sorted_cargo = cargo_df.copy()
            sorted_cargo['volume_m3'] = (
                sorted_cargo['length_cm'] * sorted_cargo['width_cm'] * sorted_cargo['height_cm']
            ) / 1e6
            sorted_cargo = sorted_cargo.sort_values('volume_m3', ascending=False)
        elif strategy == "utilization_first":
            # 利用率优先：大件优先，填充率最高
            sorted_cargo = cargo_df.copy()
            sorted_cargo['volume_m3'] = (
                sorted_cargo['length_cm'] * sorted_cargo['width_cm'] * sorted_cargo['height_cm']
            ) / 1e6
            sorted_cargo = sorted_cargo.sort_values('volume_m3', ascending=False)
        else:
            sorted_cargo = LoadingSequencer.sort_for_stability(cargo_df)

        # 4. 车辆排序
        sorted_vehicle = vehicle_selector.vehicle_df.sort_values(
            'vehicle_density_ratio',
            ascending=True  # 低密度比车辆优先（适合重货）
        )

        # 5. 生成装载计划指导
        loading_plan = self._build_loading_plan(
            sorted_cargo,
            sorted_vehicle,
            segments,
            strategy
        )

        # 6. 计算预期指标
        metrics = self._calculate_expected_metrics(
            sorted_cargo,
            sorted_vehicle,
            loading_plan
        )

        return {
            "strategy": strategy,
            "cargo_sorted": sorted_cargo,
            "vehicle_sorted": sorted_vehicle,
            "loading_plan": loading_plan,
            "metrics": metrics,
        }

    def _build_loading_plan(
        self,
        sorted_cargo: pd.DataFrame,
        sorted_vehicle: pd.DataFrame,
        segments: Dict[str, pd.DataFrame],
        strategy: str
    ) -> Dict:
        """构建装载计划指导"""

        total_weight = sorted_cargo['weight_kg'].sum()
        total_volume = sorted_cargo['volume_m3'].sum()

        # 估算所需车辆数
        if not sorted_vehicle.empty:
            avg_vehicle_volume = sorted_vehicle['max_volume_m3'].mean()
            avg_vehicle_weight = sorted_vehicle['max_weight_kg'].mean()

            vehicles_needed_by_volume = int(np.ceil(total_volume / avg_vehicle_volume))
            vehicles_needed_by_weight = int(np.ceil(total_weight / avg_vehicle_weight))
            vehicles_needed = max(vehicles_needed_by_volume, vehicles_needed_by_weight)
        else:
            vehicles_needed = 0

        return {
            "total_cargo_count": len(sorted_cargo),
            "total_weight_kg": float(total_weight),
            "total_volume_m3": float(total_volume),
            "estimated_vehicles_needed": vehicles_needed,
            "segments": {
                name: {
                    "count": len(seg),
                    "weight_kg": float(seg['weight_kg'].sum()),
                    "volume_m3": float(seg['volume_m3'].sum()),
                }
                for name, seg in segments.items()
            },
            "loading_sequence_rules": [
                "1. 重货底层优先装载（降低重心）",
                "2. 后卸货物先装（减少倒箱风险）",
                "3. 易碎品顶层放置（避免被压）",
                "4. 重心尽量居中（偏移<15%车长）",
                "5. 每件货物底部支撑>=70%",
            ],
        }

    def _calculate_expected_metrics(
        self,
        sorted_cargo: pd.DataFrame,
        sorted_vehicle: pd.DataFrame,
        loading_plan: Dict
    ) -> Dict:
        """计算预期优化指标"""

        vehicles_needed = loading_plan["estimated_vehicles_needed"]

        if vehicles_needed > 0 and not sorted_vehicle.empty:
            # 使用前N辆车的平均容量
            selected_vehicles = sorted_vehicle.head(vehicles_needed)
            total_vehicle_volume = selected_vehicles['max_volume_m3'].sum()
            total_vehicle_weight = selected_vehicles['max_weight_kg'].sum()

            expected_volume_util = loading_plan["total_volume_m3"] / total_vehicle_volume
            expected_weight_util = loading_plan["total_weight_kg"] / total_vehicle_weight
        else:
            expected_volume_util = 0.0
            expected_weight_util = 0.0

        # 确保 fragile 是布尔类型
        fragile_col = sorted_cargo['fragile']
        if fragile_col.dtype == 'object':
            fragile_col = fragile_col.astype(str).str.lower().isin(['yes', 'true', '1', 'y'])
        else:
            fragile_col = fragile_col.astype(bool)

        return {
            "expected_vehicle_count": vehicles_needed,
            "expected_volume_utilization": round(expected_volume_util, 4),
            "expected_weight_utilization": round(expected_weight_util, 4),
            "cargo_count": len(sorted_cargo),
            "heavy_cargo_ratio": float((sorted_cargo['weight_kg'] >= 200).sum() / len(sorted_cargo)) if len(sorted_cargo) > 0 else 0.0,
            "fragile_cargo_count": int(fragile_col.sum()),
        }


def create_stability_optimizer(config_dict: Optional[Dict] = None) -> StabilityOptimizer:
    """
    工厂函数：创建稳定性优化器

    Parameters:
    -----------
    config_dict : Dict, optional
        配置字典，可包含：
        - max_center_offset_ratio: float
        - min_support_ratio: float
        - heavy_cargo_threshold_kg: float
        - target_volume_util: float
        - target_weight_util: float

    Returns:
    --------
    StabilityOptimizer
    """

    if config_dict:
        config = StabilityConfig()
        for key, value in config_dict.items():
            if hasattr(config, key.upper()):
                setattr(config, key.upper(), value)
        return StabilityOptimizer(config)

    return StabilityOptimizer()
