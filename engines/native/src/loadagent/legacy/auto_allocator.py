# -*- coding: utf-8 -*-
"""
自动分配引擎 (Auto Vehicle Allocator)
=====================================
当货物件数过多/总体积过大时，自动匹配最佳车型并计算所需车辆数量，
将货物合理拆分到多辆车中，每辆车生成独立方案。

v2.1: 支持混合车型组合分配（大小车混搭）以提升效率
"""

import copy
import uuid
from typing import List, Dict, Tuple, Optional
from collections import defaultdict

from .models import CargoItem, Vehicle, VehicleLibrary, LoadingPlan


class AutoAllocator:
    """
    自动车辆分配器
    - 根据货物总体积/总重量自动推荐最优车型
    - 自动计算所需车辆数量
    - 将货物按品类/目的地合理拆分到各车辆
    - v2.1: 支持混合车型组合（大车+小车搭配）
    """

    @classmethod
    def _expand_to_unit_items(cls, cargo_list: List[CargoItem]) -> List[CargoItem]:
        """把 quantity 展开成可跨车分配的单件货物。"""
        units = []
        for item in cargo_list:
            qty = max(1, int(item.quantity))
            for i in range(qty):
                unit = copy.copy(item)
                unit.quantity = 1
                if qty > 1:
                    unit.id = f"{item.id}_{i + 1:03d}"
                units.append(unit)
        return units

    @classmethod
    def analyze_cargo(cls, cargo_list: List[CargoItem]) -> Dict:
        """
        分析货物总体情况
        返回: {total_volume, total_weight, total_count, category_summary, destination_summary}
        """
        total_volume = 0.0
        total_weight = 0.0
        total_count = 0
        cat_stats = defaultdict(lambda: {"count": 0, "volume": 0.0, "weight": 0.0})
        dest_stats = defaultdict(lambda: {"count": 0, "volume": 0.0, "weight": 0.0})

        for item in cargo_list:
            vol = item.volume * item.quantity
            wgt = item.weight * item.quantity
            total_volume += vol
            total_weight += wgt
            total_count += item.quantity

            cat_stats[item.category]["count"] += item.quantity
            cat_stats[item.category]["volume"] += vol
            cat_stats[item.category]["weight"] += wgt

            dest_stats[item.destination]["count"] += item.quantity
            dest_stats[item.destination]["volume"] += vol
            dest_stats[item.destination]["weight"] += wgt

        return {
            "total_volume_cm3": round(total_volume, 1),
            "total_volume_m3": round(total_volume / 1e6, 3),
            "total_weight_kg": round(total_weight, 1),
            "total_quantity": total_count,
            "category_summary": {
                cat: {"count": s["count"], "volume_m3": round(s["volume"] / 1e6, 3), "weight": round(s["weight"], 1)}
                for cat, s in cat_stats.items()
            },
            "destination_summary": {
                dest: {"count": s["count"], "volume_m3": round(s["volume"] / 1e6, 3), "weight": round(s["weight"], 1)}
                for dest, s in dest_stats.items()
            },
        }

    @classmethod
    def recommend_vehicle(cls, cargo_list: List[CargoItem], objective_mode: str = "balanced") -> Dict:
        """
        推荐最优车型及数量
        策略：
        1. 选装载率最高且能装下的车型
        2. 如果单车型不足，选更大车型
        3. 计算需要多少辆同款车
        """
        analysis = cls.analyze_cargo(cargo_list)
        total_vol = analysis["total_volume_cm3"]
        total_wgt = analysis["total_weight_kg"]

        # 获取所有车型按容积升序
        all_vehicles = VehicleLibrary.get_all()
        all_vehicles.sort(key=lambda v: v["max_volume_m3"])

        # 逐个车型评估
        best_single = None
        best_multi = None

        for v_info in all_vehicles:
            v_key = v_info["key"]
            v_vol = v_info["max_volume_m3"] * 1e6  # 转换为 cm³
            v_wgt = v_info["max_weight"]
            v_type = v_info["vehicle_type"]
            v_id = v_info["id"]

            # 评估单辆车是否足够
            if v_vol >= total_vol and v_wgt >= total_wgt:
                vol_rate = round(total_vol / v_vol * 100, 1)
                wgt_rate = round(total_wgt / v_wgt * 100, 1)
                score = round((min(vol_rate, 100) + min(wgt_rate, 100)) / 2, 1)
                if best_single is None or (vol_rate >= 60 and wgt_rate >= 60 and score > best_single.get("score", 0)):
                    best_single = {
                        "vehicle_key": v_key,
                        "vehicle_id": v_id,
                        "vehicle_type": v_type,
                        "vehicle_count": 1,
                        "volume_rate": min(vol_rate, 100),
                        "weight_rate": min(wgt_rate, 100),
                        "score": score,
                        "recommendation": f"使用 1 辆 {v_type}，容积率 {min(vol_rate, 100)}%，载重率 {min(wgt_rate, 100)}%",
                    }

            # 评估多辆车方案
            vol_count = max(1, int(total_vol / (v_vol * 0.88)) + 1)  # 88%容积利用
            wgt_count = max(1, int(total_wgt / (v_wgt * 0.92)) + 1)  # 92%载重利用
            multi_count = max(vol_count, wgt_count)

            if multi_count >= 2:
                per_vehicle_vol_rate = round(total_vol / (multi_count * v_vol) * 100, 1)
                per_vehicle_wgt_rate = round(total_wgt / (multi_count * v_wgt) * 100, 1)
                score = round((min(per_vehicle_vol_rate, 100) + min(per_vehicle_wgt_rate, 100)) / 2, 1)

                candidate = {
                    "vehicle_key": v_key,
                    "vehicle_id": v_id,
                    "vehicle_type": v_type,
                    "vehicle_count": multi_count,
                    "volume_rate": min(per_vehicle_vol_rate, 100),
                    "weight_rate": min(per_vehicle_wgt_rate, 100),
                    "score": score,
                    "recommendation": f"使用 {multi_count} 辆 {v_type}，平均容积率 {min(per_vehicle_vol_rate, 100)}%",
                }

                if best_multi is None:
                    best_multi = candidate
                elif (per_vehicle_vol_rate >= 50 and per_vehicle_wgt_rate >= 50):
                    # 优先选择装载率适中的方案
                    if 60 <= score <= 95:
                        if best_multi["score"] < 60 or score > best_multi["score"]:
                            best_multi = candidate

        # 返回推荐结果
        result = {
            "analysis": analysis,
            "single_vehicle": best_single,
            "multi_vehicle": best_multi,
            "objective_mode": objective_mode,
        }

        # 推荐决策
        if best_single and (best_single.get("score", 0) >= 50):
            result["recommended"] = best_single
        elif best_multi:
            result["recommended"] = best_multi
        elif best_single:
            result["recommended"] = best_single
        else:
            result["recommended"] = None

        return result

    @classmethod
    def split_cargo_for_vehicles(
        cls, cargo_list: List[CargoItem], vehicle_count: int, objective_mode: str = "balanced"
    ) -> List[List[CargoItem]]:
        """
        将货物清单按目的地和品类拆分到多辆车中
        策略：按目的地保持集中，同品类不混装，均衡分配
        """
        if vehicle_count <= 1:
            return [list(cargo_list)]

        # 均衡分配到各车
        vehicle_bins: List[List[CargoItem]] = [[] for _ in range(vehicle_count)]
        vehicle_volumes = [0.0] * vehicle_count
        vehicle_weights = [0.0] * vehicle_count

        # 先按件拆开，避免同一货号 quantity 很大时只生成一辆有效车。
        unit_items = cls._expand_to_unit_items(cargo_list)
        if objective_mode == "space_first":
            unit_items.sort(key=lambda item: (-item.volume, -item.weight, -item.destination_seq))
        elif objective_mode == "delivery_first":
            unit_items.sort(key=lambda item: (-item.destination_seq, item.destination, -item.volume))
        elif objective_mode == "damage_first":
            unit_items.sort(key=lambda item: (
                1 if item.category == "易碎品" else 0,
                1 if item.category == "液体" else 0,
                -item.weight,
                -item.volume,
            ))
        else:
            unit_items.sort(
                key=lambda item: (
                    -item.destination_seq,
                    item.destination,
                    item.category,
                    -item.volume,
                    -item.weight,
                )
            )

        for item in unit_items:
            item_vol = item.volume
            item_wgt = item.weight
            # 主目标是均衡体积，轻微偏向已有相同目的地的车，方便现场卸货。
            min_idx = min(
                range(vehicle_count),
                key=lambda i: (
                    vehicle_volumes[i] - (item_vol * 0.15 if any(
                        existing.destination == item.destination for existing in vehicle_bins[i]
                    ) else 0),
                    vehicle_weights[i],
                ),
            )
            vehicle_bins[min_idx].append(item)
            vehicle_volumes[min_idx] += item_vol
            vehicle_weights[min_idx] += item_wgt

        return [b for b in vehicle_bins if b]

    @classmethod
    def allocate(
        cls, cargo_list: List[CargoItem], force_vehicle_key: Optional[str] = None,
        objective_mode: str = "balanced",
    ) -> Dict:
        """
        执行自动分配，返回完整分配方案
        - cargo_list: 货物清单
        - force_vehicle_key: 可选，强制使用指定车型
        返回: {
            recommendation: {...},
            vehicle_count: int,
            vehicle_info: {...},
            cargo_groups: [[CargoItem, ...], ...],
            per_vehicle_analysis: [{...}, ...],
        }
        """
        if not cargo_list:
            return {"recommendation": None, "vehicle_count": 0, "cargo_groups": [], "error": "货物清单为空"}

        # 1. 获取推荐/指定车型
        if force_vehicle_key:
            vehicle = VehicleLibrary.get_vehicle(force_vehicle_key)
            if vehicle is None:
                return {"recommendation": None, "vehicle_count": 0, "error": f"车型 {force_vehicle_key} 不存在"}
            v_info = {
                "vehicle_key": force_vehicle_key,
                "vehicle_id": vehicle.id,
                "vehicle_type": vehicle.vehicle_type,
                "max_volume_m3": vehicle.max_volume / 1e6,
                "max_weight": vehicle.max_weight,
            }
            recommendation = cls.recommend_vehicle(cargo_list, objective_mode=objective_mode)
            # 查找该强制车型在推荐列表中的信息
            single = recommendation.get("single_vehicle")
            multi = recommendation.get("multi_vehicle")
            if single and single.get("vehicle_key") == force_vehicle_key:
                rec_info = single
            elif multi and multi.get("vehicle_key") == force_vehicle_key:
                rec_info = multi
            else:
                # 车型不在推荐中，手动计算所需数量
                analysis = cls.analyze_cargo(cargo_list)
                total_vol = analysis["total_volume_cm3"]
                total_wgt = analysis["total_weight_kg"]
                v_vol = vehicle.max_volume
                v_wgt = vehicle.max_weight
                vol_count = max(1, int(total_vol / (v_vol * 0.88)) + 1)
                wgt_count = max(1, int(total_wgt / (v_wgt * 0.92)) + 1)
                req_count = max(vol_count, wgt_count)
                vol_rate = round(min(total_vol / (req_count * v_vol) * 100, 100), 1)
                wgt_rate = round(min(total_wgt / (req_count * v_wgt) * 100, 100), 1)
                rec_info = {
                    "vehicle_key": force_vehicle_key,
                    "vehicle_id": vehicle.id,
                    "vehicle_type": vehicle.vehicle_type,
                    "vehicle_count": req_count,
                    "volume_rate": vol_rate,
                    "weight_rate": wgt_rate,
                    "score": round((vol_rate + wgt_rate) / 2, 1),
                    "recommendation": f"使用 {req_count} 辆 {vehicle.vehicle_type}，容积率 {vol_rate}%",
                }
            recommendation["recommended"] = rec_info
        else:
            recommendation = cls.recommend_vehicle(cargo_list, objective_mode=objective_mode)

        rec = recommendation.get("recommended")
        if rec is None:
            return {**recommendation, "vehicle_count": 0, "cargo_groups": [], "error": "无法匹配合适车型"}

        vehicle_count = rec["vehicle_count"]
        vehicle_key = rec["vehicle_key"]
        vehicle_id = rec["vehicle_id"]
        vehicle_type = rec["vehicle_type"]

        # 2. 拆分货物
        cargo_groups = cls.split_cargo_for_vehicles(cargo_list, vehicle_count, objective_mode=objective_mode)

        # 3. 每车分析
        per_vehicle = []
        for i, group in enumerate(cargo_groups):
            analysis = cls.analyze_cargo(group)
            per_vehicle.append({
                "vehicle_index": i + 1,
                "vehicle_type": vehicle_type,
                "cargo_count": analysis["total_quantity"],
                "total_volume_m3": analysis["total_volume_m3"],
                "total_weight_kg": analysis["total_weight_kg"],
            })

        return {
            "recommendation": recommendation,
            "recommended": rec,
            "vehicle_count": vehicle_count,
            "vehicle_key": vehicle_key,
            "vehicle_id": vehicle_id,
            "vehicle_type": vehicle_type,
            "cargo_groups": cargo_groups,
            "per_vehicle_analysis": per_vehicle,
            "total_cargo_count": sum(g["cargo_count"] for g in per_vehicle),
            "objective_mode": objective_mode,
        }

    # ========== v2.1: 混合车型组合分配 ==========

    @classmethod
    def allocate_mixed(
        cls, cargo_list: List[CargoItem],
        allowed_vehicle_keys: List[str] = None,
        max_vehicles: int = 8,
        objective_mode: str = "balanced",
    ) -> Dict:
        """
        混合车型组合分配 - 允许多种车型混搭使用
        策略：先大车后补位 + 多策略对比选优

        参数:
            cargo_list: 货物清单
            allowed_vehicle_keys: 允许使用的车型列表（默认全部）
            max_vehicles: 最大车辆数上限

        返回:
            {combinations, total_vehicles, recommendation, cargo_groups, ...}
        """
        if not cargo_list:
            return {"error": "货物清单为空", "combinations": [], "total_vehicles": 0}

        all_vehicles = VehicleLibrary.get_all()
        if allowed_vehicle_keys:
            all_vehicles = [v for v in all_vehicles if v["key"] in allowed_vehicle_keys]
        all_vehicles.sort(key=lambda v: v["max_volume_m3"], reverse=True)

        if not all_vehicles:
            return {"error": "无可用车型", "combinations": [], "total_vehicles": 0}

        analysis_result = cls.analyze_cargo(cargo_list)
        total_vol = analysis_result["total_volume_cm3"]
        total_wgt = analysis_result["total_weight_kg"]
        total_vol_m3 = total_vol / 1e6

        # 筛选单车能装下的车型（至少装20%合理，不超过500%避免超大车）
        reasonable_vehicles = [
            v for v in all_vehicles
            if (v["max_volume_m3"] >= total_vol_m3 * 0.2 and
                v["max_weight"] >= total_wgt * 0.2 and
                v["max_volume_m3"] <= total_vol_m3 * 5)  # 避免选过大车型
        ]
        if not reasonable_vehicles:
            reasonable_vehicles = all_vehicles[:4]

        # 策略 A: 大车优先 - 用最大的合理车型
        combo_a = cls._greedy_mixed_allocate(
            cargo_list, reasonable_vehicles[:4], max_vehicles,
            total_vol, total_wgt, prefer_large=True
        )

        # 策略 B: 混合补位 - 最大车 + 中小车
        if len(reasonable_vehicles) >= 2:
            large = reasonable_vehicles[:1]
            medium_small = [v for v in all_vehicles
                            if v["max_volume_m3"] < reasonable_vehicles[0]["max_volume_m3"] * 0.7]
            if medium_small:
                combo_b_vehicles = large + medium_small[:3]
                combo_b = cls._greedy_mixed_allocate(
                    cargo_list, combo_b_vehicles, max_vehicles,
                    total_vol, total_wgt, prefer_large=False
                )
            else:
                combo_b = combo_a
        else:
            combo_b = combo_a

        # 选最优：总车数少优先；车数相同时费用低优先
        def combo_score(combo):
            if combo.get("error") or not combo.get("combinations"):
                return (999, 99999999)
            total_count = sum(c.get("vehicle_count", 0) for c in combo["combinations"])
            # 估算费用：大车贵，以vehicle_count*车型系数估算
            cost_estimate = sum(
                c.get("vehicle_count", 0) * c.get("max_volume_m3", 0)
                for c in combo["combinations"]
            )
            return (total_count, cost_estimate)

        best = combo_a if combo_score(combo_a) <= combo_score(combo_b) else combo_b

        # 生成货物分组
        cargo_groups = cls._cargo_for_mixed_combo(cargo_list, best, objective_mode=objective_mode)

        best["cargo_groups"] = cargo_groups
        best["recommendation"] = " + ".join(
            f"{c.get('vehicle_count', 1)}辆{c['vehicle_type']}"
            for c in best["combinations"]
        )
        best["total_cargo_items"] = len(cargo_list)
        best["total_volume_m3"] = round(total_vol_m3, 3)
        best["total_weight_kg"] = round(total_wgt, 1)
        best["objective_mode"] = objective_mode

        return best

    @classmethod
    def _greedy_mixed_allocate(
        cls, cargo_list: List[CargoItem], vehicles: List[Dict],
        max_vehicles: int, total_vol: float, total_wgt: float,
        prefer_large: bool = True,
    ) -> Dict:
        """
        贪心算法分配混合车型组合
        prefer_large=True: 大车优先装满
        prefer_large=False: 大车+补位混合
        """
        remaining_vol = total_vol
        remaining_wgt = total_wgt

        # 确保车型足够大
        vehicless = [v for v in vehicles
                     if v["max_volume_m3"] * 1e6 >= total_vol * 0.2 / max(1, max_vehicles)]
        if not vehicless:
            vehicless = [vehicles[0]]

        if prefer_large:
            sorted_vehicles = sorted(vehicless, key=lambda v: v["max_volume_m3"], reverse=True)
        else:
            sorted_vehicles = list(vehicless)

        combinations = []
        used_counts = defaultdict(int)
        total_used = 0

        # 逐车型分配
        for i, v_info in enumerate(sorted_vehicles):
            if total_used >= max_vehicles:
                break
            if remaining_vol <= 0 and remaining_wgt <= 0:
                break

            v_vol = v_info["max_volume_m3"] * 1e6 * 0.85
            v_wgt = v_info["max_weight"] * 0.90

            if i == 0 or prefer_large:
                # 首车型满载
                count = max(1, int(remaining_vol / v_vol) + 1,
                            int(remaining_wgt / v_wgt) + 1)
                count = min(count, max_vehicles - total_used)
            else:
                # 补位车型：只装剩余
                if remaining_vol <= 0 and remaining_wgt <= 0:
                    break
                count = 1
                while (count < max_vehicles - total_used and
                       (remaining_vol > v_vol * count * 0.3 or remaining_wgt > v_wgt * count * 0.3)):
                    count += 1
                count = max(1, count)

            if count > 0:
                used_counts[v_info["key"]] = count
                remaining_vol -= v_vol * count
                remaining_wgt -= v_wgt * count
                total_used += count

        for v_info in sorted_vehicles:
            v_key = v_info["key"]
            count = used_counts.get(v_key, 0)
            if count > 0:
                combinations.append({
                    "vehicle_key": v_key,
                    "vehicle_id": v_info["id"],
                    "vehicle_type": v_info["vehicle_type"],
                    "vehicle_count": count,
                    "max_volume_m3": v_info["max_volume_m3"],
                    "max_weight": v_info["max_weight"],
                    "volume_ratio": round(
                        (total_vol / count) / (v_info["max_volume_m3"] * 1e6) * 100, 1
                    ) if count > 0 else 0,
                })

        if not combinations:
            return {"error": "无法分配", "combinations": []}

        return {
            "combinations": combinations,
            "total_vehicle_count": sum(c["vehicle_count"] for c in combinations),
            "strategy": "大车优先" if prefer_large else "大小混合",
        }

    @classmethod
    def _cargo_for_mixed_combo(
        cls, cargo_list: List[CargoItem], combo_result: Dict,
        objective_mode: str = "balanced",
    ) -> List[List[CargoItem]]:
        """
        为混合车型组合生成货物分配组
        按每车预分配容积，贪心分配货物
        """
        combinations = combo_result.get("combinations", [])
        if not combinations:
            return []

        # 计算每种车型的预估可用容积（每辆车）
        vehicle_capacities = []
        for c in combinations:
            count = c.get("vehicle_count", 0)
            vol = c.get("max_volume_m3", 0) * 1e6 * 0.85
            wgt = c.get("max_weight", 0) * 0.9
            v_key = c["vehicle_key"]
            vid = c.get("vehicle_id", "")
            for _ in range(count):
                vehicle_capacities.append({
                    "vehicle_key": v_key,
                    "vehicle_id": vid,
                    "capacity_vol": vol,
                    "capacity_wgt": wgt,
                })

        if not vehicle_capacities:
            return []

        unit_items = cls._expand_to_unit_items(cargo_list)
        if objective_mode == "space_first":
            unit_items.sort(key=lambda item: (-item.volume, -item.weight, -item.destination_seq))
        elif objective_mode == "delivery_first":
            unit_items.sort(key=lambda item: (-item.destination_seq, item.destination, -item.volume))
        elif objective_mode == "damage_first":
            unit_items.sort(key=lambda item: (
                1 if item.category == "易碎品" else 0,
                1 if item.category == "液体" else 0,
                -item.weight,
                -item.volume,
            ))
        else:
            unit_items.sort(
                key=lambda item: (
                    -item.destination_seq,
                    item.destination,
                    item.category,
                    -item.volume,
                    -item.weight,
                )
            )

        # 分配到各车
        num_vehicles = len(vehicle_capacities)
        bins = [[] for _ in range(num_vehicles)]
        bin_vols = [0.0] * num_vehicles
        bin_wgts = [0.0] * num_vehicles

        for item in unit_items:
            item_vol = item.volume
            item_wgt = item.weight

            # 找能装下且利用率最均衡的车
            candidates = []
            for i in range(num_vehicles):
                if (bin_vols[i] + item_vol <= vehicle_capacities[i]["capacity_vol"] and
                    bin_wgts[i] + item_wgt <= vehicle_capacities[i]["capacity_wgt"]):
                    # 得分：当前已装越多越优先（避免散装）
                    same_dest_bonus = item_vol * 0.15 if any(
                        existing.destination == item.destination for existing in bins[i]
                    ) else 0
                    candidates.append((i, bin_vols[i] + same_dest_bonus))

            if candidates:
                candidates.sort(key=lambda x: x[1], reverse=True)
                best_i = candidates[0][0]
                bins[best_i].append(item)
                bin_vols[best_i] += item_vol
                bin_wgts[best_i] += item_wgt
            else:
                # 找最空的车强行装
                min_i = min(range(num_vehicles), key=lambda i: bin_vols[i])
                bins[min_i].append(item)
                bin_vols[min_i] += item_vol
                bin_wgts[min_i] += item_wgt

        return [b for b in bins if b]
