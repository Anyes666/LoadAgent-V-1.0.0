"""增量3D验证：逐单添加，精确识别未装原因。

核心思路：
1. 渐进式装载：按优先级逐单尝试装载
2. 失败立即记录：精确原因码 + 最后尝试位置
3. 部分装载方案：装20/28件，明确哪8件回流
4. 策略分支：加急到期必装 → 触发车辆升级
"""

from __future__ import annotations

from typing import Any


class IncrementalValidationResult:
    """增量验证结果。"""

    def __init__(self):
        self.placed_orders: list[dict] = []
        self.unplaced_details: list[dict] = []
        self.status: str = "unknown"  # SUCCESS / NEED_LARGER_VEHICLE / PARTIAL
        self.vehicle_upgrade_needed: bool = False
        self.critical_unplaced: list[dict] = []  # 加急/到期未装

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "placed_count": len(self.placed_orders),
            "unplaced_count": len(self.unplaced_details),
            "vehicle_upgrade_needed": self.vehicle_upgrade_needed,
            "critical_unplaced_count": len(self.critical_unplaced),
            "placed_orders": [o["order_id"] for o in self.placed_orders],
            "unplaced_details": self.unplaced_details,
        }


def incremental_3d_validation(
    orders: list[dict],
    vehicle: dict,
    *,
    current_day: int = 1,
    use_block_space: bool = True,
    work_dir: str | None = None,
) -> IncrementalValidationResult:
    """增量3D验证：逐单尝试装载，精确定位失败原因。

    参数:
        orders: 待装订单列表
        vehicle: 车辆规格
        current_day: 当前天数（判断加急/到期）
        use_block_space: 是否调用BlockSpace 3D引擎
        work_dir: 工作目录（3D引擎用）

    返回:
        IncrementalValidationResult 包含装载详情
    """
    result = IncrementalValidationResult()

    if not orders:
        result.status = "SUCCESS"
        return result

    # 按优先级排序（加急 → 高运费 → 早到达）
    sorted_orders = _sort_by_priority(orders, current_day)

    if use_block_space:
        # 调用真实3D引擎
        result = _incremental_with_block_space(sorted_orders, vehicle, current_day, work_dir)
    else:
        # 模拟模式（用于测试）
        result = _incremental_simulation(sorted_orders, vehicle, current_day)

    # 判断最终状态
    if len(result.unplaced_details) == 0:
        result.status = "SUCCESS"
    elif result.critical_unplaced:
        result.status = "NEED_LARGER_VEHICLE"
        result.vehicle_upgrade_needed = True
    else:
        result.status = "PARTIAL"

    return result


def _sort_by_priority(orders: list[dict], current_day: int) -> list[dict]:
    """按装载优先级排序。

    优先级：
    1. 加急且到期（最高优先级，必须装）
    2. 滞留到期（次高优先级）
    3. 高运费
    4. 早到达
    """

    def priority_key(order: dict) -> tuple:
        is_urgent = order.get("urgent", False) or order.get("fresh", False)
        deadline = order.get("deadline_day", current_day + 1)
        is_overdue = deadline <= current_day
        revenue = order.get("freight_currency", 0)
        arrival_day = order.get("arrival_day", current_day)
        arrival_hour = order.get("arrival_hour", 8.0)

        # 负号表示降序（优先级高的在前）
        return (
            -(is_urgent and is_overdue),  # 加急到期
            -is_overdue,  # 滞留到期
            -is_urgent,  # 加急
            -revenue,  # 高运费
            arrival_day,  # 早到达
            arrival_hour,
        )

    return sorted(orders, key=priority_key)


def _incremental_with_block_space(
    sorted_orders: list[dict],
    vehicle: dict,
    current_day: int,
    work_dir: str | None,
) -> IncrementalValidationResult:
    """使用BlockSpace引擎的增量验证。"""
    from src.loadagent.application.dispatch.dispatch_engine import block_space_3d

    result = IncrementalValidationResult()

    for order in sorted_orders:
        # 尝试装载当前已选订单 + 新订单
        test_orders = result.placed_orders + [order]

        # 调用BlockSpace 3D
        packing_result = block_space_3d(
            test_orders, [vehicle], work_dir=work_dir, tag=f"incremental_{order['order_id']}"
        )

        # 检查是否成功装载
        placed_cargo_ids = set()
        if packing_result.get("result_df") is not None:
            placed_cargo_ids = set(packing_result["result_df"]["cargo_id"].unique())

        # 检查新订单是否被装载
        order_cargo_ids = [
            f"{order['order_id']}-{k}" for k in range(1, order.get("quantity", 1) + 1)
        ]
        order_placed = all(cid in placed_cargo_ids for cid in order_cargo_ids)

        if order_placed:
            # 成功装载
            result.placed_orders.append(order)
        else:
            # 装载失败，记录详细原因
            unplaced_detail = _analyze_failure_reason(order, packing_result, current_day)
            result.unplaced_details.append(unplaced_detail)

            # 判断是否关键未装（加急/到期）
            is_critical = (order.get("urgent", False) or order.get("fresh", False)) and order.get(
                "deadline_day", current_day + 1
            ) <= current_day
            if is_critical:
                result.critical_unplaced.append(order)

    return result


def _incremental_simulation(
    sorted_orders: list[dict],
    vehicle: dict,
    current_day: int,
) -> IncrementalValidationResult:
    """模拟模式：用简单规则估算（不调用3D引擎）。

    用于快速原型和测试。
    """
    result = IncrementalValidationResult()

    remaining_vol = vehicle.get("volume_m3", 0)
    remaining_wgt = vehicle.get("max_weight_kg", 0)

    for order in sorted_orders:
        order_vol = (
            order.get("unit_length_m", 0)
            * order.get("unit_width_m", 0)
            * order.get("unit_height_m", 0)
            * order.get("quantity", 1)
        )
        order_wgt = order.get("unit_weight_kg", 0) * order.get("quantity", 1)

        # 简单容量检查
        if order_vol <= remaining_vol and order_wgt <= remaining_wgt:
            result.placed_orders.append(order)
            remaining_vol -= order_vol
            remaining_wgt -= order_wgt
        else:
            # 未装载
            if order_vol > remaining_vol:
                reason = "volume_insufficient"
            else:
                reason = "weight_exceeded"

            unplaced_detail = {
                "order_id": order["order_id"],
                "reason": reason,
                "is_critical": (
                    order.get("urgent", False)
                    and order.get("deadline_day", current_day + 1) <= current_day
                ),
                "order_volume": order_vol,
                "order_weight": order_wgt,
                "remaining_volume": remaining_vol,
                "remaining_weight": remaining_wgt,
            }
            result.unplaced_details.append(unplaced_detail)

            if unplaced_detail["is_critical"]:
                result.critical_unplaced.append(order)

    return result


def _analyze_failure_reason(
    order: dict,
    packing_result: dict,
    current_day: int,
) -> dict:
    """分析装载失败的详细原因。"""
    unplaced_df = packing_result.get("unplaced_df")

    # 从unplaced_df中提取原因
    order_cargo_ids = [f"{order['order_id']}-{k}" for k in range(1, order.get("quantity", 1) + 1)]

    reasons = []
    if unplaced_df is not None and len(unplaced_df) > 0:
        for cargo_id in order_cargo_ids:
            matching = unplaced_df[unplaced_df["cargo_id"] == cargo_id]
            if len(matching) > 0:
                reason = matching.iloc[0].get("unplaced_reason", "unknown")
                reasons.append(reason)

    # 统计最常见原因
    if reasons:
        from collections import Counter

        most_common = Counter(reasons).most_common(1)[0][0]
    else:
        most_common = "unknown"

    # 判断是否关键
    is_urgent = order.get("urgent", False) or order.get("fresh", False)
    deadline = order.get("deadline_day", current_day + 1)
    is_critical = is_urgent and deadline <= current_day

    return {
        "order_id": order["order_id"],
        "quantity": order.get("quantity", 1),
        "reason": most_common,
        "is_critical": is_critical,
        "is_urgent": is_urgent,
        "deadline_day": deadline,
        "order_volume_m3": (
            order.get("unit_length_m", 0)
            * order.get("unit_width_m", 0)
            * order.get("unit_height_m", 0)
            * order.get("quantity", 1)
        ),
        "order_weight_kg": order.get("unit_weight_kg", 0) * order.get("quantity", 1),
        "all_piece_reasons": reasons,  # 每件的详细原因
    }


def recommend_vehicle_upgrade(
    critical_unplaced: list[dict],
    current_vehicle: dict,
    fleet: list[dict],
) -> dict | None:
    """推荐车辆升级方案。

    当加急/到期货物装不下时，推荐更大车型。
    """
    if not critical_unplaced:
        return None

    # 计算关键未装货物的总需求
    total_vol = sum(
        o.get("unit_length_m", 0)
        * o.get("unit_width_m", 0)
        * o.get("unit_height_m", 0)
        * o.get("quantity", 1)
        for o in critical_unplaced
    )
    total_wgt = sum(o.get("unit_weight_kg", 0) * o.get("quantity", 1) for o in critical_unplaced)

    # 找到比当前车型更大的车型
    current_vol = current_vehicle.get("volume_m3", 0)
    current_wgt = current_vehicle.get("max_weight_kg", 0)

    candidates = []
    for vehicle in fleet:
        if (
            vehicle.get("volume_m3", 0) > current_vol
            or vehicle.get("max_weight_kg", 0) > current_wgt
        ):
            # 检查是否能装下关键货物
            if (
                vehicle.get("volume_m3", 0) >= total_vol
                and vehicle.get("max_weight_kg", 0) >= total_wgt
            ):
                cost_increase = vehicle.get("paper_cost_yuan", 0) - current_vehicle.get(
                    "paper_cost_yuan", 0
                )
                candidates.append(
                    {
                        "vehicle": vehicle,
                        "cost_increase": cost_increase,
                    }
                )

    if not candidates:
        return None

    # 选择成本增加最小的
    best = min(candidates, key=lambda c: c["cost_increase"])
    return best
