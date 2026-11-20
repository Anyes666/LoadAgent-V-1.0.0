# -*- coding: utf-8 -*-
"""
运费计算引擎 (Transportation Cost Calculator)
==============================================
根据车型、距离、货物量自动计算运输费用，支持：
- 单程/往返计费
- 高速费、装卸费、燃油附加费
- 多目的地分段计费
- 混合车型组合费用汇总
"""

from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, field
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache

from .models import CargoItem, Vehicle, VehicleLibrary, LoadingPlan


# ============================================================
# 费用费率表（市场参考价，单位：元）
# ============================================================

@dataclass
class VehicleRate:
    """单车型费率"""
    vehicle_key: str          # 车型标识
    vehicle_type: str         # 车型名称
    base_fee: float           # 起步价 / 基础出车费 (元)
    per_km_rate: float        # 每公里运费 (元/km)
    load_fee: float           # 装车费 (元/车)
    unload_fee: float         # 卸车费 (元/车)
    fuel_surcharge_rate: float = 0.0   # 燃油附加费率 (占基本运费百分比, 0.15=15%)
    highway_toll_rate: float = 0.0     # 高速费 (元/km, 部分车型含此费用)
    overtime_rate: float = 0.0         # 超时等候费 (元/小时)
    min_charge: float = 0.0            # 最低收费 (元)
    # 阶梯费率：超过基准距离后的折扣
    distance_tiers: List[Tuple[float, float]] = field(default_factory=list)
    # [(距离上限km, 折扣系数)], 如 [(100, 1.0), (300, 0.9), (9999, 0.85)]


# 常见物流车型费率表
VEHICLE_RATES: Dict[str, VehicleRate] = {
    "微面": VehicleRate(
        vehicle_key="微面", vehicle_type="微型面包车",
        base_fee=200, per_km_rate=3.0,
        load_fee=50, unload_fee=30,
        fuel_surcharge_rate=0.10,
        highway_toll_rate=0.40,
        min_charge=150,
    ),
    "4.2米货车": VehicleRate(
        vehicle_key="4.2米货车", vehicle_type="4.2米厢式货车",
        base_fee=350, per_km_rate=5.0,
        load_fee=100, unload_fee=80,
        fuel_surcharge_rate=0.12,
        highway_toll_rate=0.60,
        distance_tiers=[(100, 1.0), (300, 0.92), (99999, 0.85)],
    ),
    "6.8米货车": VehicleRate(
        vehicle_key="6.8米货车", vehicle_type="6.8米厢式货车",
        base_fee=550, per_km_rate=7.0,
        load_fee=180, unload_fee=150,
        fuel_surcharge_rate=0.12,
        highway_toll_rate=0.80,
        distance_tiers=[(100, 1.0), (300, 0.90), (99999, 0.82)],
    ),
    "7.6米货车": VehicleRate(
        vehicle_key="7.6米货车", vehicle_type="7.6米厢式货车",
        base_fee=650, per_km_rate=8.5,
        load_fee=220, unload_fee=180,
        fuel_surcharge_rate=0.12,
        highway_toll_rate=0.90,
        distance_tiers=[(100, 1.0), (300, 0.88), (99999, 0.80)],
    ),
    "9.6米货车": VehicleRate(
        vehicle_key="9.6米货车", vehicle_type="9.6米厢式货车",
        base_fee=800, per_km_rate=10.0,
        load_fee=300, unload_fee=260,
        fuel_surcharge_rate=0.12,
        highway_toll_rate=1.10,
        distance_tiers=[(100, 1.0), (300, 0.88), (99999, 0.80)],
    ),
    "9.6米高栏": VehicleRate(
        vehicle_key="9.6米高栏", vehicle_type="9.6米高栏车",
        base_fee=750, per_km_rate=9.5,
        load_fee=280, unload_fee=240,
        fuel_surcharge_rate=0.12,
        highway_toll_rate=1.00,
        distance_tiers=[(100, 1.0), (300, 0.88), (99999, 0.80)],
    ),
    "13米半挂": VehicleRate(
        vehicle_key="13米半挂", vehicle_type="13米半挂车",
        base_fee=1200, per_km_rate=14.0,
        load_fee=450, unload_fee=400,
        fuel_surcharge_rate=0.15,
        highway_toll_rate=1.50,
        distance_tiers=[(100, 1.0), (300, 0.88), (99999, 0.78)],
    ),
    "17.5米半挂": VehicleRate(
        vehicle_key="17.5米半挂", vehicle_type="17.5米半挂车",
        base_fee=1500, per_km_rate=18.0,
        load_fee=600, unload_fee=550,
        fuel_surcharge_rate=0.15,
        highway_toll_rate=2.00,
        distance_tiers=[(100, 1.0), (300, 0.85), (99999, 0.75)],
    ),
}


class CostCalculator:
    """
    运输费用计算器
    支持方案级费用估算、多车汇总、多目的地分段
    """

    @classmethod
    def get_rate(cls, vehicle_key: str) -> Optional[VehicleRate]:
        """获取指定车型费率"""
        return VEHICLE_RATES.get(vehicle_key)

    @classmethod
    @lru_cache(maxsize=1)
    def get_all_rates(cls) -> List[Dict]:
        """获取所有车型费率（结果缓存）"""
        return [
            {
                "vehicle_key": r.vehicle_key,
                "vehicle_type": r.vehicle_type,
                "base_fee": r.base_fee,
                "per_km_rate": r.per_km_rate,
                "load_fee": r.load_fee,
                "unload_fee": r.unload_fee,
                "has_tiers": len(r.distance_tiers) > 0,
            }
            for r in VEHICLE_RATES.values()
        ]

    @classmethod
    def calculate_single_vehicle_cost(
        cls, vehicle_key: str, distance_km: float,
        destination_count: int = 1, overtime_hours: float = 0,
        is_round_trip: bool = False,
    ) -> Dict:
        """
        计算单辆车运输费用

        参数:
            vehicle_key: 车型标识
            distance_km: 总里程 (km)
            destination_count: 卸货地点数
            overtime_hours: 超时等候时长 (小时)
            is_round_trip: 是否往返（往返 = 2×距离）

        返回: 费用明细 dict
        """
        rate = cls.get_rate(vehicle_key)
        if rate is None:
            return {"error": f"未知车型: {vehicle_key}"}

        # 往返双倍里程
        effective_distance = distance_km * (2 if is_round_trip else 1)

        # 阶梯折扣
        tier_discount = 1.0
        for dist_limit, discount in rate.distance_tiers:
            if effective_distance <= dist_limit:
                tier_discount = discount
                break

        # 基本运费
        distance_fee = rate.per_km_rate * effective_distance * tier_discount

        # 燃油附加费
        fuel_surcharge = distance_fee * rate.fuel_surcharge_rate

        # 高速费
        highway_toll = rate.highway_toll_rate * effective_distance

        # 装卸费（多目的地加收）
        load_total = rate.load_fee
        unload_total = rate.unload_fee * destination_count

        # 超时费
        overtime_fee = rate.overtime_rate * overtime_hours

        # 总费用
        subtotal = (
            rate.base_fee + distance_fee + fuel_surcharge +
            highway_toll + load_total + unload_total + overtime_fee
        )
        total = max(subtotal, rate.min_charge)

        return {
            "vehicle_type": rate.vehicle_type,
            "vehicle_key": vehicle_key,
            "distance_km": round(effective_distance, 1),
            "tier_discount": round(tier_discount, 3),
            "breakdown": {
                "base_fee": round(rate.base_fee, 2),
                "distance_fee": round(distance_fee, 2),
                "fuel_surcharge": round(fuel_surcharge, 2),
                "highway_toll": round(highway_toll, 2),
                "load_fee": round(load_total, 2),
                "unload_fee": round(unload_total, 2),
                "overtime_fee": round(overtime_fee, 2),
            },
            "subtotal": round(subtotal, 2),
            "total": round(total, 2),
            "rate_info": {
                "base_fee": rate.base_fee,
                "per_km": rate.per_km_rate,
                "discounted_per_km": round(rate.per_km_rate * tier_discount, 2),
            },
        }

    @classmethod
    def calculate_plan_cost(
        cls, plan: LoadingPlan, distance_km: float = 0,
        is_round_trip: bool = False, overtime_hours: float = 0,
    ) -> Dict:
        """
        计算单个装载方案的费用

        参数:
            plan: 装载方案
            distance_km: 运输距离 (如果为0，则按目的地估算)
            is_round_trip: 是否往返
        """
        # 匹配车型到费用表
        vehicle_type = plan.vehicle.vehicle_type
        matched_key = cls._match_vehicle_key(vehicle_type)

        # 统计目的地数量
        destinations = set(p.destination for p in plan.placed_items)
        dest_count = len(destinations)

        # 如果未指定距离，默认按300km估算
        if distance_km <= 0:
            distance_km = 300

        cost = cls.calculate_single_vehicle_cost(
            matched_key, distance_km,
            destination_count=dest_count,
            overtime_hours=overtime_hours,
            is_round_trip=is_round_trip,
        )

        # 附加装载信息
        cost["plan_id"] = plan.plan_id
        cost["cargo_info"] = {
            "total_items": len(plan.placed_items),
            "total_weight": round(plan.total_weight, 1),
            "volume_utilization": plan.volume_utilization,
            "destinations": list(destinations),
            "destination_count": dest_count,
        }

        return cost

    @classmethod
    def calculate_multi_plan_cost(
        cls, plans: List[LoadingPlan], distance_km: float = 0,
        is_round_trip: bool = False, overtime_hours: float = 0,
    ) -> Dict:
        """
        计算多车方案的总费用
        """
        per_vehicle = []
        grand_total = 0.0
        grand_breakdown = defaultdict(float)

        for plan in plans:
            cost = cls.calculate_plan_cost(
                plan, distance_km, is_round_trip, overtime_hours
            )
            per_vehicle.append(cost)
            grand_total += cost["total"]
            for key, val in cost["breakdown"].items():
                grand_breakdown[key] += val

        return {
            "vehicle_count": len(plans),
            "per_vehicle": per_vehicle,
            "grand_total": round(grand_total, 2),
            "grand_breakdown": {
                k: round(v, 2) for k, v in grand_breakdown.items()
            },
            "avg_per_vehicle": round(grand_total / len(plans), 2) if plans else 0,
        }

    @classmethod
    def estimate_from_analysis(
        cls, vehicle_key: str, vehicle_count: int,
        cargo_items: List[CargoItem], distance_km: float = 0,
        is_round_trip: bool = False,
    ) -> Dict:
        """
        根据自动分配结果估算费用（不需要完整方案）
        """
        # 默认距离
        if distance_km <= 0:
            distance_km = 300

        # 统计目的地
        destinations = set(i.destination for i in cargo_items)

        per_vehicle_cost = cls.calculate_single_vehicle_cost(
            vehicle_key, distance_km,
            destination_count=len(destinations),
            is_round_trip=is_round_trip,
        )

        total = per_vehicle_cost["total"] * vehicle_count

        return {
            "vehicle_key": vehicle_key,
            "vehicle_count": vehicle_count,
            "distance_km": distance_km,
            "destinations": len(destinations),
            "per_vehicle_cost": per_vehicle_cost,
            "total_cost": round(total, 2),
        }

    @classmethod
    def compare_vehicle_options(
        cls, cargo_items: List[CargoItem], distance_km: float = 300,
        candidate_keys: List[str] = None,
    ) -> List[Dict]:
        """
        比较不同车型组合方案的费用（并行评估）
        返回按总费用排序的方案列表
        """
        from .auto_allocator import AutoAllocator

        if candidate_keys is None:
            candidate_keys = list(VEHICLE_RATES.keys())

        def _eval_one(key):
            """评估单个车型"""
            alloc = AutoAllocator.allocate(cargo_items, force_vehicle_key=key)
            if alloc.get("error"):
                return None

            vehicle_count = alloc.get("vehicle_count", 0)
            if vehicle_count == 0:
                return None

            cost = cls.estimate_from_analysis(
                key, vehicle_count, cargo_items, distance_km
            )

            # 提取分配详情
            rec = alloc.get("recommended", {})
            vol_rate = rec.get("volume_rate", 0)
            wgt_rate = rec.get("weight_rate", 0)
            if not vol_rate and alloc.get("per_vehicle_analysis"):
                pa = alloc["per_vehicle_analysis"]
                total_vol = sum(a.get("total_volume_m3", 0) for a in pa)
                vehicle = VehicleLibrary.get_vehicle(key)
                if vehicle:
                    vol_rate = round(total_vol / (vehicle.max_volume / 1e6) * 100 / max(1, vehicle_count), 1)
            cost["allocation"] = {
                "vehicle_type": alloc.get("vehicle_type", ""),
                "volume_rate": vol_rate,
                "weight_rate": wgt_rate,
                "recommendation": rec.get("recommendation", f"{vehicle_count}辆{alloc.get('vehicle_type', key)}"),
            }
            return cost

        # 并行评估所有候选车型
        results = []
        with ThreadPoolExecutor(max_workers=min(len(candidate_keys), 4)) as executor:
            futures = {executor.submit(_eval_one, key): key for key in candidate_keys}
            for future in as_completed(futures):
                cost = future.result()
                if cost is not None:
                    results.append(cost)

        # 按总费用升序
        results.sort(key=lambda r: r["total_cost"])
        return results

    @classmethod
    @lru_cache(maxsize=64)
    def _match_vehicle_key(cls, vehicle_type: str) -> str:
        """将车型名匹配到费率表 key（结果缓存）"""
        type_lower = vehicle_type.lower()
        for key in VEHICLE_RATES:
            if key in vehicle_type or vehicle_type in key:
                return key
            if key.replace("米", "").replace("货车", "") in type_lower:
                return key
        # fallback: 模糊匹配
        for key in VEHICLE_RATES:
            for word in key.split():
                if word and word in type_lower:
                    return key
        return "9.6米货车"  # 默认

    @classmethod
    def generate_cost_report(
        cls, plan_or_plans, distance_km: float = 0,
        is_round_trip: bool = False,
        cargo_items: List[CargoItem] = None,
    ) -> Dict:
        """
        生成完整的费用报告（供前端展示和PDF嵌入）

        plan_or_plans: 单个 LoadingPlan 或 List[LoadingPlan]
        """
        if isinstance(plan_or_plans, list):
            plans_list = plan_or_plans
        else:
            plans_list = [plan_or_plans]

        multi_cost = cls.calculate_multi_plan_cost(
            plans_list, distance_km, is_round_trip
        )

        # 补充货物维度信息
        total_items = sum(len(p.placed_items) for p in plans_list)
        total_weight = round(sum(p.total_weight for p in plans_list), 1)
        total_volume = round(sum(p.total_volume for p in plans_list) / 1e6, 3)

        # 只读摘要（去除内部 plan 引用等）
        summary = []
        for vc in multi_cost["per_vehicle"]:
            summary.append({
                "plan_id": vc.get("plan_id", ""),
                "vehicle_type": vc["vehicle_type"],
                "distance_km": vc["distance_km"],
                "breakdown": vc["breakdown"],
                "total": vc["total"],
                "cargo_info": vc.get("cargo_info", {}),
            })

        return {
            "vehicle_count": len(plans_list),
            "distance_km": distance_km,
            "is_round_trip": is_round_trip,
            "per_vehicle": summary,
            "grand_total": multi_cost["grand_total"],
            "grand_breakdown": multi_cost["grand_breakdown"],
            "cargo_summary": {
                "total_items": total_items,
                "total_weight_kg": total_weight,
                "total_volume_m3": total_volume,
            },
            "note": (
                "费用为平台估算参考价，实际费用以运输服务商报价为准。"
                "含基本运费、装卸费、高速费及燃油附加费。"
            ),
        }
