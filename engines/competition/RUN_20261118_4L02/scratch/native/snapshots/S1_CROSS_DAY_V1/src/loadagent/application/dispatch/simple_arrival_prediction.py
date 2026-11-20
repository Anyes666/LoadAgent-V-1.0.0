"""简单统计预测：无需RL，基于历史同时段数据预测到货。

核心思路：
1. 历史同时段平均到货量（简单有效）
2. 保守估计（80%分位数，避免过度乐观）
3. 发车决策：即时效益 vs 等待期望效益
4. 论文结论：1日预测覆盖50%次日订单即可拿全部收益

注：无需深度学习，简单统计即可。
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Any


class SimpleArrivalPredictor:
    """简单到货预测器：基于历史统计。"""

    def __init__(self):
        self.historical_data: dict[tuple[int, int], list[dict]] = defaultdict(list)
        # key: (day_of_week, hour_window), value: 历史到货记录

    def record_arrival(self, order: dict, day_of_week: int, hour: float):
        """记录历史到货数据。

        参数:
            order: 订单数据
            day_of_week: 星期几(0=周一, 6=周日)
            hour: 到达时刻（小时）
        """
        hour_window = int(hour)  # 整点时段（8.5 → 8）
        key = (day_of_week, hour_window)

        self.historical_data[key].append(
            {
                "order_id": order["order_id"],
                "volume_m3": (
                    order.get("unit_length_m", 0)
                    * order.get("unit_width_m", 0)
                    * order.get("unit_height_m", 0)
                    * order.get("quantity", 1)
                ),
                "weight_kg": order.get("unit_weight_kg", 0) * order.get("quantity", 1),
                "revenue": order.get("freight_currency", 0),
                "is_urgent": order.get("urgent", False),
            }
        )

    def predict_next_period(
        self,
        current_day_of_week: int,
        current_hour: float,
        *,
        period_minutes: int = 60,
        confidence_level: float = 0.8,
    ) -> dict:
        """预测未来一段时间的到货量。

        参数:
            current_day_of_week: 当前星期几
            current_hour: 当前时刻
            period_minutes: 预测时间窗口（分钟）
            confidence_level: 置信水平（0.8表示保守估计80%分位数）

        返回:
            预测结果字典
        """
        current_hour_window = int(current_hour)
        key = (current_day_of_week, current_hour_window)

        historical_records = self.historical_data.get(key, [])

        if not historical_records:
            # 无历史数据，返回零预测
            return {
                "orders_count": 0,
                "volume_m3": 0.0,
                "weight_kg": 0.0,
                "revenue": 0.0,
                "confidence": "no_data",
            }

        # 统计历史同时段指标
        counts = len(historical_records)
        volumes = [r["volume_m3"] for r in historical_records]
        weights = [r["weight_kg"] for r in historical_records]
        revenues = [r["revenue"] for r in historical_records]

        # 保守估计：使用指定分位数（默认80%，避免过度乐观）
        predicted_volume = (
            statistics.quantiles(volumes, n=10)[int(confidence_level * 10) - 1]
            if len(volumes) > 1
            else (sum(volumes) / counts if counts > 0 else 0)
        )
        predicted_weight = (
            statistics.quantiles(weights, n=10)[int(confidence_level * 10) - 1]
            if len(weights) > 1
            else (sum(weights) / counts if counts > 0 else 0)
        )
        predicted_revenue = (
            statistics.quantiles(revenues, n=10)[int(confidence_level * 10) - 1]
            if len(revenues) > 1
            else (sum(revenues) / counts if counts > 0 else 0)
        )

        # 按时间窗口比例调整（60分钟 → 完整预测，30分钟 → 0.5倍）
        time_factor = period_minutes / 60.0

        return {
            "orders_count": int(counts * time_factor * confidence_level),
            "volume_m3": predicted_volume * time_factor,
            "weight_kg": predicted_weight * time_factor,
            "revenue": predicted_revenue * time_factor,
            "confidence": f"based_on_{counts}_records",
            "sample_size": counts,
        }

    def should_wait_or_dispatch(
        self,
        current_benefit: float,
        current_vehicle_cost: float,
        forecast: dict,
        *,
        wait_cost_per_hour: float = 50.0,
        revenue_per_m3: float = 50.0,
        decision_threshold: float = 0.95,
    ) -> tuple[str, dict]:
        """发车决策：即时效益 vs 等待期望效益。

        参数:
            current_benefit: 当前立即发车的效益（元）
            current_vehicle_cost: 当前车辆成本（元）
            forecast: 预测结果（来自predict_next_period）
            wait_cost_per_hour: 等待成本（元/小时，考虑仓储、时效风险）
            revenue_per_m3: 平均运费（元/m³，用于估算新货效益）
            decision_threshold: 决策阈值（0.95表示等待收益需>即时收益5%才等）

        返回:
            (决策, 决策详情)
            决策: "DISPATCH" / "WAIT"
        """
        # 当前立即发车效益
        immediate_benefit = current_benefit

        # 等待期望效益
        # = 当前货效益 + 预测新货效益 - 等待成本
        expected_new_revenue = forecast["volume_m3"] * revenue_per_m3
        wait_cost = wait_cost_per_hour * 1.0  # 默认等1小时
        wait_benefit = current_benefit + expected_new_revenue - wait_cost

        # 决策：等待收益需明显高于即时收益（阈值容差）
        should_dispatch = immediate_benefit > wait_benefit * decision_threshold

        decision_details = {
            "immediate_benefit": immediate_benefit,
            "wait_benefit": wait_benefit,
            "expected_new_revenue": expected_new_revenue,
            "wait_cost": wait_cost,
            "forecast": forecast,
            "threshold": decision_threshold,
        }

        if should_dispatch:
            return "DISPATCH", decision_details
        else:
            return "WAIT", decision_details


class HistoricalDataBuilder:
    """历史数据构建器：从过去记录中学习。"""

    @staticmethod
    def build_from_past_orders(
        past_orders: list[dict],
        *,
        start_date: str = "2024-01-01",
    ) -> SimpleArrivalPredictor:
        """从历史订单构建预测器。

        参数:
            past_orders: 历史订单列表（需包含arrival_day, arrival_hour）
            start_date: 起始日期（用于计算星期几）

        返回:
            训练好的预测器
        """
        from datetime import datetime, timedelta

        predictor = SimpleArrivalPredictor()
        base_date = datetime.strptime(start_date, "%Y-%m-%d")

        for order in past_orders:
            arrival_day = order.get("arrival_day", 1)
            arrival_hour = order.get("arrival_hour", 8.0)

            # 计算星期几
            actual_date = base_date + timedelta(days=arrival_day - 1)
            day_of_week = actual_date.weekday()  # 0=周一, 6=周日

            predictor.record_arrival(order, day_of_week, arrival_hour)

        return predictor


def quick_forecast(
    historical_orders: list[dict],
    current_day: int,
    current_hour: float,
    *,
    lookback_days: int = 30,
) -> dict:
    """快速预测：从最近N天历史数据预测。

    简化版API，适合快速集成。
    """
    # 筛选最近lookback_days天的数据
    recent_orders = [
        o
        for o in historical_orders
        if current_day - lookback_days <= o.get("arrival_day", 0) <= current_day
    ]

    if not recent_orders:
        return {
            "next_30min": {"volume": 0, "weight": 0, "revenue": 0},
            "next_60min": {"volume": 0, "weight": 0, "revenue": 0},
        }

    # 计算同时段平均值
    same_hour_orders = [
        o for o in recent_orders if int(o.get("arrival_hour", 0)) == int(current_hour)
    ]

    if not same_hour_orders:
        return {
            "next_30min": {"volume": 0, "weight": 0, "revenue": 0},
            "next_60min": {"volume": 0, "weight": 0, "revenue": 0},
        }

    avg_vol = sum(
        o.get("unit_length_m", 0)
        * o.get("unit_width_m", 0)
        * o.get("unit_height_m", 0)
        * o.get("quantity", 1)
        for o in same_hour_orders
    ) / len(same_hour_orders)

    avg_wgt = sum(
        o.get("unit_weight_kg", 0) * o.get("quantity", 1) for o in same_hour_orders
    ) / len(same_hour_orders)

    avg_rev = sum(o.get("freight_currency", 0) for o in same_hour_orders) / len(same_hour_orders)

    return {
        "next_30min": {
            "volume": avg_vol * 0.5 * 0.8,  # 30分钟 × 保守估计80%
            "weight": avg_wgt * 0.5 * 0.8,
            "revenue": avg_rev * 0.5 * 0.8,
        },
        "next_60min": {
            "volume": avg_vol * 0.8,  # 保守估计80%
            "weight": avg_wgt * 0.8,
            "revenue": avg_rev * 0.8,
        },
        "confidence": f"based_on_{len(same_hour_orders)}_records",
    }
