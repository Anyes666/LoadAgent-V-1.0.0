"""增强2D预估：考虑3D约束的近似检查。

核心思路：
1. 基础容量检查（已有）
2. 底面积约束：货物不能100%填满底面（有间隙）
3. 堆叠高度约束：易碎品、不可堆叠货物占据独立垂直空间
4. 支撑率预估：R009要求≥70%底面被下层支撑
5. 卸货顺序可行性：R006后到不能压前到
"""

from __future__ import annotations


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


class Enhanced2DEstimator:
    """增强2D预估器：从简单容量检查 → 考虑3D约束的近似。"""

    def __init__(
        self,
        *,
        floor_utilization_max: float = 0.85,
        stacking_efficiency: float = 0.8,
        min_heavy_ratio: float = 0.3,
        heavy_threshold: float = 1.5,
        light_threshold: float = 4.0,
    ):
        """
        参数:
            floor_utilization_max: 底面积利用率上限（考虑摆放间隙）
            stacking_efficiency: 堆叠效率（易碎品影响）
            min_heavy_ratio: 重货最低占比（作为底层支撑）
            heavy_threshold: 重货容重比阈值（<1.5为重货）
            light_threshold: 轻货容重比阈值（>4为轻泡货）
        """
        self.floor_utilization_max = floor_utilization_max
        self.stacking_efficiency = stacking_efficiency
        self.min_heavy_ratio = min_heavy_ratio
        self.heavy_threshold = heavy_threshold
        self.light_threshold = light_threshold

    def estimate_feasibility(self, orders: list[dict], vehicle: dict) -> tuple[bool, str]:
        """综合可行性评估：返回(是否可行, 失败原因)。"""

        # 1. 基础容量检查
        ok, reason = self._capacity_check(orders, vehicle)
        if not ok:
            return False, reason

        # 2. 底面积约束
        ok, reason = self._floor_area_check(orders, vehicle)
        if not ok:
            return False, reason

        # 3. 堆叠高度约束
        ok, reason = self._stacking_height_check(orders, vehicle)
        if not ok:
            return False, reason

        # 4. 支撑率预估
        ok, reason = self._support_ratio_check(orders)
        if not ok:
            return False, reason

        # 5. 卸货顺序可行性
        ok, reason = self._unload_order_check(orders)
        if not ok:
            return False, reason

        return True, "feasible"

    def _capacity_check(self, orders: list[dict], vehicle: dict) -> tuple[bool, str]:
        """基础容量检查：体积和重量必须在车辆限制内。"""
        total_vol = sum(order_volume_m3(o) for o in orders)
        total_wgt = sum(order_weight_kg(o) for o in orders)

        vehicle_vol = vehicle.get("volume_m3", 0)
        vehicle_wgt = vehicle.get("max_weight_kg", 0)

        if total_vol > vehicle_vol + 1e-6:
            return False, "volume_exceeded"

        if total_wgt > vehicle_wgt + 1e-6:
            return False, "weight_exceeded"

        return True, ""

    def _floor_area_check(self, orders: list[dict], vehicle: dict) -> tuple[bool, str]:
        """底面积约束：考虑摆放间隙，底面积利用率≤85%。

        启发式规则：
        - 货物底面积 = 每件货物的最大底面（length × width）
        - 车辆底面积 = vehicle.length × vehicle.width
        - 实际可用率 ≤ 85%（15%为摆放间隙、转角浪费）
        """
        cargo_floor_area = 0.0
        for order in orders:
            unit_length = float(order.get("unit_length_m", 0)) * 100  # 转cm
            unit_width = float(order.get("unit_width_m", 0)) * 100
            unit_height = float(order.get("unit_height_m", 0)) * 100
            quantity = int(order.get("quantity", 1))

            # 最大底面积（取长×宽或长×高中较大者）
            max_base = max(
                unit_length * unit_width, unit_length * unit_height, unit_width * unit_height
            )
            cargo_floor_area += max_base * quantity

        vehicle_length = float(vehicle.get("inner_length_cm", 0))
        vehicle_width = float(vehicle.get("inner_width_cm", 0))
        vehicle_floor_area = vehicle_length * vehicle_width

        if cargo_floor_area > vehicle_floor_area * self.floor_utilization_max:
            return False, "floor_area_insufficient"

        return True, ""

    def _stacking_height_check(self, orders: list[dict], vehicle: dict) -> tuple[bool, str]:
        """堆叠高度约束：易碎品、不可堆叠货物占据独立垂直空间。

        简化模型：
        - 易碎品/不可堆叠货物：占据完整高度（不允许堆叠）
        - 可堆叠货物：考虑堆叠效率（80%）
        """
        fragile_height = 0.0
        stackable_volume = 0.0

        for order in orders:
            unit_height = float(order.get("unit_height_m", 0))
            quantity = int(order.get("quantity", 1))
            vol = order_volume_m3(order)

            is_fragile = order.get("fragile", False)
            can_stack = order.get("can_stack", True)

            if is_fragile or not can_stack:
                # 易碎品：占据独立高度
                fragile_height += unit_height * quantity
            else:
                # 可堆叠货物：计入可堆叠体积
                stackable_volume += vol

        vehicle_height = float(vehicle.get("inner_height_cm", 0)) / 100  # 转米
        vehicle_vol = float(vehicle.get("volume_m3", 0))

        # 易碎品高度不能超过车高（允许20%重叠，因为可能有小件填充）
        if fragile_height > vehicle_height * 1.2:
            return False, "stacking_height_exceeded"

        # 可堆叠货物体积（考虑堆叠效率80%）
        if stackable_volume > vehicle_vol * self.stacking_efficiency:
            return False, "stackable_volume_exceeded"

        return True, ""

    def _support_ratio_check(self, orders: list[dict]) -> tuple[bool, str]:
        """支撑率预估：R009要求每层≥70%底面被下层支撑。

        简化检查：重货占比 > 30%（重货做底层支撑）。
        """
        total_weight = sum(order_weight_kg(o) for o in orders)
        if total_weight <= 1e-9:
            return True, ""

        heavy_weight = sum(
            order_weight_kg(o) for o in orders if order_density_ratio(o) < self.heavy_threshold
        )

        heavy_ratio = heavy_weight / total_weight

        if heavy_ratio < self.min_heavy_ratio:
            return False, "insufficient_support_insufficient_heavy_cargo"

        return True, ""

    def _unload_order_check(self, orders: list[dict]) -> tuple[bool, str]:
        """卸货顺序可行性：R006后到货不能压前到货（深度顺序）。

        简化检查：
        - 如果有明确的unload_seq，检查是否有冲突
        - 否则假设可行（由3D引擎精确检查）
        """
        # 按到达时间排序
        sorted_orders = sorted(
            orders, key=lambda o: (o.get("arrival_day", 1), o.get("arrival_hour", 8.0))
        )

        # 如果订单数量少（<10单），认为卸货顺序可行
        if len(sorted_orders) < 10:
            return True, ""

        # 如果订单跨度超过1天，可能有卸货顺序冲突
        first_day = sorted_orders[0].get("arrival_day", 1)
        last_day = sorted_orders[-1].get("arrival_day", 1)

        if last_day - first_day > 1:
            # 检查体积占比：如果第2天货物占比>50%，可能装不下
            day1_vol = sum(
                order_volume_m3(o) for o in sorted_orders if o.get("arrival_day", 1) == first_day
            )
            day2_vol = sum(
                order_volume_m3(o) for o in sorted_orders if o.get("arrival_day", 1) > first_day
            )

            if day2_vol > day1_vol * 1.5:
                return False, "unload_order_conflict_day2_cargo_dominates"

        return True, ""

    def estimate_success_probability(self, orders: list[dict], vehicle: dict) -> float:
        """估算3D装载成功概率（0-1）。

        综合各项检查结果，给出成功概率。
        """
        checks = [
            self._capacity_check(orders, vehicle),
            self._floor_area_check(orders, vehicle),
            self._stacking_height_check(orders, vehicle),
            self._support_ratio_check(orders),
            self._unload_order_check(orders),
        ]

        passed = sum(1 for ok, _ in checks if ok)
        total = len(checks)

        # 基础概率（通过检查越多，概率越高）
        base_prob = passed / total

        # 容量利用率调整
        total_vol = sum(order_volume_m3(o) for o in orders)
        vehicle_vol = vehicle.get("volume_m3", 1)
        vol_util = total_vol / vehicle_vol

        # 利用率70-85%最优，过高或过低都降低概率
        if 0.7 <= vol_util <= 0.85:
            util_factor = 1.0
        elif vol_util < 0.5:
            util_factor = 0.8  # 货太少，可能不经济
        elif vol_util > 0.95:
            util_factor = 0.7  # 货太满，摆放困难
        else:
            util_factor = 0.9

        return base_prob * util_factor


def quick_2d_filter(orders: list[dict], vehicle: dict) -> tuple[bool, str]:
    """快速2D过滤：筛选明显不可行的组合。

    轻量级检查，用于车型预筛选阶段。
    """
    estimator = Enhanced2DEstimator()
    return estimator.estimate_feasibility(orders, vehicle)
