# -*- coding: utf-8 -*-
"""
系统 Agent 主控层
=================
智能配载 Agent 主控系统，负责协调数据管理、规则引擎、优化算法和方案生成。
v2.0: 支持自动分配车型、多车方案、分层可视化、PDF导出。
"""

import copy
import uuid
from typing import List, Dict, Optional, Tuple
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache

from .models import CargoItem, Vehicle, VehicleLibrary, LoadingPlan
from .rules import RuleEngine, VolumeEstimator
from .optimizer import LoadingOptimizer
from .auto_allocator import AutoAllocator
from .visualization import LayerVisualizer, PDFReportGenerator
from .cost_calculator import CostCalculator


class LoadingAgent:
    """
    智能配载 Agent 主控系统 v2.1
    - 数据导入（支持多种格式、非标准货物估方）
    - 装载规则管理
    - 3D装箱优化
    - 自动车型分配（多车拆分，混合车型组合）
    - 分层可视化
    - PDF报告导出
    - 运输费用计算
    """

    def __init__(self):
        self.rule_engine = RuleEngine()
        self.vehicles: Dict[str, Vehicle] = {}
        self.cargo_lists: Dict[str, List[CargoItem]] = {}
        self.plans: Dict[str, LoadingPlan] = {}
        # v2.0: 多车方案存储
        self.multi_plans: Dict[str, List[LoadingPlan]] = {}
        self.allocation_results: Dict[str, Dict] = {}
        # v2.1: 混合分配结果
        self.mixed_allocations: Dict[str, Dict] = {}
        # v2.1: 费用方案缓存
        self.cost_results: Dict[str, Dict] = {}
        self.current_plan: Optional[LoadingPlan] = None
        self._init_demo_data()

    def _init_demo_data(self):
        """初始化演示数据"""
        for key, v in VehicleLibrary.PRESET_VEHICLES.items():
            self.vehicles[v.id] = copy.deepcopy(v)

        default_truck = Vehicle(
            id="VH_001", plate="京A12345", vehicle_type="9.6米厢式货车",
            length=960, width=240, height=260, max_weight=18000,
        )
        self.vehicles[default_truck.id] = default_truck

        destinations = ["北京朝阳", "北京海淀", "北京丰台"]
        self.cargo_lists["CARGO_001"] = [
            CargoItem(id="C001", name="家电-冰箱A", length=80, width=65, height=180,
                      weight=75, quantity=4, destination=destinations[2], destination_seq=3,
                      category="重型货物"),
            CargoItem(id="C002", name="家电-洗衣机", length=60, width=60, height=85,
                      weight=35, quantity=6, destination=destinations[2], destination_seq=3,
                      category="重型货物"),
            CargoItem(id="C003", name="家电-电视机55寸", length=130, width=15, height=80,
                      weight=18, quantity=8, destination=destinations[1], destination_seq=2,
                      category="易碎品"),
            CargoItem(id="C004", name="家电-微波炉", length=50, width=40, height=30,
                      weight=12, quantity=10, destination=destinations[1], destination_seq=2,
                      category="普通货物"),
            CargoItem(id="C005", name="家具-办公椅", length=65, width=65, height=120,
                      weight=15, quantity=8, destination=destinations[0], destination_seq=1,
                      category="普通货物"),
            CargoItem(id="C006", name="家具-办公桌板", length=140, width=80, height=5,
                      weight=20, quantity=10, destination=destinations[0], destination_seq=1,
                      category="普通货物"),
            CargoItem(id="C007", name="建材-瓷砖(箱)", length=60, width=40, height=35,
                      weight=28, quantity=12, destination=destinations[2], destination_seq=3,
                      category="重型货物", is_rotatable=True),
            CargoItem(id="C008", name="食品-饮料(箱)", length=40, width=30, height=25,
                      weight=8, quantity=20, destination=destinations[1], destination_seq=2,
                      category="液体"),
            CargoItem(id="C009", name="日用品-纸品(箱)", length=45, width=35, height=50,
                      weight=6, quantity=15, destination=destinations[0], destination_seq=1,
                      category="普通货物", is_stackable=True),
            CargoItem(id="C010", name="电子-电脑主机(箱)", length=50, width=30, height=45,
                      weight=10, quantity=12, destination=destinations[1], destination_seq=2,
                      category="易碎品"),
        ]

        self.cargo_lists["CARGO_NONSTD"] = [
            CargoItem(id="N001", name="化工-油桶(圆柱)", length=60, width=60, height=90,
                      weight=180, quantity=4, destination=destinations[2], destination_seq=3,
                      category="液体", shape="圆柱体", is_rotatable=False),
            CargoItem(id="N002", name="建材-水泥袋(软袋)", length=70, width=45, height=25,
                      weight=50, quantity=10, destination=destinations[1], destination_seq=2,
                      category="重型货物", shape="软袋", is_stackable=True),
            CargoItem(id="N003", name="钢材-钢管(长条)", length=300, width=8, height=8,
                      weight=25, quantity=8, destination=destinations[2], destination_seq=3,
                      category="重型货物", shape="长条状"),
            CargoItem(id="N004", name="机械-异形零件", length=85, width=65, height=55,
                      weight=120, quantity=2, destination=destinations[1], destination_seq=2,
                      category="重型货物", shape="不规则形状", is_rotatable=False),
        ]

    # ========== 数据导入 ==========

    def import_cargo_data(self, data: List[Dict]) -> List[CargoItem]:
        """导入货物数据（支持标准长方体和非标准形状）"""
        items = []
        for d in data:
            shape = d.get("shape", "标准长方体")
            if shape != "标准长方体":
                estimate = VolumeEstimator.estimate(d)
                length = estimate["effective_length"]
                width = estimate["effective_width"]
                height = estimate["effective_height"]
            else:
                length = float(d.get("length", 0))
                width = float(d.get("width", 0))
                height = float(d.get("height", 0))

            item = CargoItem(
                id=d.get("id", f"C_{uuid.uuid4().hex[:6]}"),
                name=d.get("name", "未命名"),
                length=length, width=width, height=height,
                weight=float(d.get("weight", 0)),
                quantity=int(d.get("quantity", 1)),
                destination=d.get("destination", "默认"),
                destination_seq=int(d.get("destination_seq", 0)),
                category=d.get("category", "普通货物"),
                is_stackable=d.get("is_stackable", True),
                max_stack_weight=float(d.get("max_stack_weight", 9999)),
                is_rotatable=d.get("is_rotatable", shape != "不规则形状"),
                priority=int(d.get("priority", 2)),
                shape=shape,
                remark=d.get("remark", ""),
            )
            items.append(item)
        return items

    def import_vehicle_data(self, data: Dict) -> Vehicle:
        """导入车辆数据"""
        vehicle = Vehicle(
            id=data.get("id", f"VH_{uuid.uuid4().hex[:4]}"),
            plate=data.get("plate", ""),
            vehicle_type=data.get("vehicle_type", "厢式货车"),
            length=float(data.get("length", 960)),
            width=float(data.get("width", 240)),
            height=float(data.get("height", 260)),
            max_weight=float(data.get("max_weight", 18000)),
            axle_weight_limit=float(data.get("axle_weight_limit", 10000)),
            floor_height=float(data.get("floor_height", 120)),
        )
        self.vehicles[vehicle.id] = vehicle
        return vehicle

    # ========== 单方案生成 ==========

    def generate_plan(self, vehicle_id: str, cargo_items: List[CargoItem],
                      use_main_algorithm: bool = False,
                      objective_mode: str = "balanced") -> LoadingPlan:
        """
        生成单辆车的装载方案。

        参数:
            vehicle_id: 车辆 ID
            cargo_items: 货物列表
            use_main_algorithm: True=使用旧 src 适配器（兼容备用），
                               False=使用 agent_system 自带优化器（默认主流程）
        """
        if vehicle_id not in self.vehicles:
            raise ValueError(f"车辆 {vehicle_id} 不存在")

        vehicle = self.vehicles[vehicle_id]

        if use_main_algorithm:
            # 使用主项目 src/packing.py + src/rule_engine.py 算法
            from .adapter import build_loading_plan_from_main
            plan = build_loading_plan_from_main(cargo_items, vehicle)
        else:
            # 原版：使用 agent_system 自带 LoadingOptimizer
            optimizer = LoadingOptimizer(vehicle, self.rule_engine, objective_mode=objective_mode)
            plan = optimizer.optimize(cargo_items)

        self.plans[plan.plan_id] = plan
        self.current_plan = plan
        return plan

    # ========== v2.0: 自动分配 + 多车方案 ==========

    def auto_allocate(self, cargo_items: List[CargoItem],
                      force_vehicle_key: Optional[str] = None,
                      objective_mode: str = "balanced") -> Dict:
        """
        自动分析货物并分配车型和车辆数量
        返回包含推荐和多车拆分的完整分配方案
        """
        result = AutoAllocator.allocate(cargo_items, force_vehicle_key, objective_mode=objective_mode)
        alloc_id = f"ALLOC_{uuid.uuid4().hex[:6].upper()}"
        self.allocation_results[alloc_id] = result
        result["allocation_id"] = alloc_id
        return result

    def generate_multi_plans(self, allocation_result: Dict) -> Dict:
        """
        根据自动分配结果生成多车装载方案
        每辆车独立生成方案和3D可视化数据（并行）
        """
        cargo_groups = allocation_result.get("cargo_groups", [])
        vehicle_id = allocation_result.get("vehicle_id")
        vehicle_key = allocation_result.get("vehicle_key")
        objective_mode = allocation_result.get("objective_mode", "balanced")

        if not cargo_groups or not vehicle_id:
            return {"plans": [], "error": "分配方案不完整"}

        # 确保车型在车辆库中注册（循环外统一处理）
        if vehicle_id not in self.vehicles:
            vehicle = VehicleLibrary.get_vehicle(vehicle_key)
            if vehicle:
                self.vehicles[vehicle.id] = vehicle

        multi_plan_id = f"MP_{uuid.uuid4().hex[:8].upper()}"
        plans = []

        # 过滤有效货物组并记录原始索引
        valid_groups = [(i, g) for i, g in enumerate(cargo_groups) if g]
        num_valid = len(valid_groups)
        viz_data_list = [None] * num_valid  # 预分配保持顺序
        plan_data_list = [None] * num_valid

        if num_valid == 1:
            # 单组时直接处理（避免线程开销）
            for idx, (orig_i, group) in enumerate(valid_groups):
                plan, viz_entry = self._process_single_vehicle(
                    vehicle_id, group, orig_i + 1, "", objective_mode
                )
                plan_data_list[idx] = plan
                viz_data_list[idx] = viz_entry
        else:
            # 并行处理多辆车
            with ThreadPoolExecutor(max_workers=min(num_valid, 4)) as executor:
                futures = {}
                for idx, (orig_i, group) in enumerate(valid_groups):
                    future = executor.submit(
                        self._process_single_vehicle, vehicle_id, group, orig_i + 1, "", objective_mode
                    )
                    futures[future] = idx

                for future in as_completed(futures):
                    idx = futures[future]
                    plan, viz_entry = future.result()
                    plan_data_list[idx] = plan
                    viz_data_list[idx] = viz_entry

        plans = [p for p in plan_data_list if p is not None]
        self._append_overflow_plans(
            plans,
            viz_data_list,
            vehicle_id,
            allocation_result.get("vehicle_type", ""),
            objective_mode=objective_mode,
        )

        self.multi_plans[multi_plan_id] = plans
        allocation_result["multi_plan_id"] = multi_plan_id

        return {
            "multi_plan_id": multi_plan_id,
            "vehicle_count": len(plans),
            "plans": [v for v in viz_data_list if v is not None],
            "allocation": {
                "vehicle_type": allocation_result.get("vehicle_type", ""),
                "vehicle_key": allocation_result.get("vehicle_key", ""),
                "per_vehicle_analysis": allocation_result.get("per_vehicle_analysis", []),
            },
        }

    def _process_single_vehicle(self, vehicle_id: str, group: list,
                                 vehicle_index: int, vehicle_type: str = "",
                                 objective_mode: str = "balanced"):
        """单辆车方案生成（供并行调用）"""
        plan = self.generate_plan(vehicle_id, group, objective_mode=objective_mode)
        layer_data = LayerVisualizer.compute_layers(plan.vehicle, plan.placed_items)
        viz = self.get_3d_visualization_data(plan, include_layers=False)
        # 用已计算的 layer_data 直接注入，避免重复计算
        viz["layers"] = layer_data["layers"]
        viz["layer_count"] = layer_data["layer_count"]
        viz["layer_height"] = layer_data["layer_height"]
        for item in viz["items"]:
            z_mid = item["z"] + item["height"] / 2
            layer_h = layer_data["layer_height"]
            li = min(int(z_mid / layer_h), layer_data["layer_count"] - 1)
            item["layer_index"] = li
            item["layer_name"] = layer_data["layers"][li]["name"]

        viz_entry = {
            "plan_id": plan.plan_id,
            "vehicle_index": vehicle_index,
            "vehicle_type": vehicle_type,
            "summary": self.get_plan_summary(plan),
            "visualization": viz,
            "layers": layer_data,
            "risks": [
                {"level": r.level, "code": r.code, "message": r.message, "suggestion": r.suggestion}
                for r in plan.risks
            ],
            "load_sequence": [
                {"seq": p.sequence_order, "name": p.cargo_name,
                 "destination": p.destination, "weight": p.weight,
                 "x": p.x, "y": p.y, "z": p.z}
                for p in (plan.load_sequence or [])
            ],
            "unplaced": [
                {"id": u.id, "name": u.name, "reason": "空间不足"}
                for u in plan.unplaced_items
            ],
        }
        return plan, viz_entry

    def _clear_transferred_unplaced(self, plan: LoadingPlan) -> None:
        """未装货物转入下一辆车后，清理当前车的重复未装提示。"""
        plan.unplaced_items = []
        plan.risks = [r for r in plan.risks if r.code != "RISK_UNPLACED"]

    def _append_overflow_plans(
        self,
        plans: List[LoadingPlan],
        viz_data_list: List[Dict],
        vehicle_id: str,
        vehicle_type: str = "",
        max_extra_vehicles: int = 8,
        objective_mode: str = "balanced",
    ) -> None:
        """
        把几何装箱后仍未装的货物转入后续车辆。

        车辆推荐阶段只按总体积/重量估算，可能低估几何摆放需要的车辆数。
        这里用确定性装箱结果做二次分车，优先减少未装货物。
        """
        overflow_items = []
        for plan in plans:
            if plan.unplaced_items:
                overflow_items.extend(plan.unplaced_items)
                self._clear_transferred_unplaced(plan)

        extra_count = 0
        while overflow_items and extra_count < max_extra_vehicles:
            vehicle_index = len(plans) + 1
            extra_plan, extra_viz = self._process_single_vehicle(
                vehicle_id, overflow_items, vehicle_index, vehicle_type, objective_mode
            )
            plans.append(extra_plan)
            viz_data_list.append(extra_viz)
            extra_count += 1

            next_overflow = list(extra_plan.unplaced_items)
            if not next_overflow:
                break
            if len(next_overflow) == len(overflow_items):
                # 没有任何进展，保留最后一辆车的未装提示，避免死循环。
                break
            self._clear_transferred_unplaced(extra_plan)
            overflow_items = next_overflow

    # ========== 方案摘要 ==========

    def get_plan_summary(self, plan: LoadingPlan) -> Dict:
        """获取方案摘要"""
        dest_stats = defaultdict(lambda: {"count": 0, "weight": 0.0})
        for p in plan.placed_items:
            dest_stats[p.destination]["count"] += 1
            dest_stats[p.destination]["weight"] += p.weight

        return {
            "plan_id": plan.plan_id,
            "vehicle_type": plan.vehicle.vehicle_type,
            "vehicle_plate": plan.vehicle.plate,
            "total_items_placed": len(plan.placed_items),
            "total_items_unplaced": len(plan.unplaced_items),
            "total_weight": round(plan.total_weight, 1),
            "max_weight": plan.vehicle.max_weight,
            "weight_utilization": plan.weight_utilization,
            "volume_utilization": plan.volume_utilization,
            "risk_count": {
                "DANGER": sum(1 for r in plan.risks if r.level == "DANGER"),
                "WARNING": sum(1 for r in plan.risks if r.level == "WARNING"),
                "SAFE": sum(1 for r in plan.risks if r.level == "SAFE"),
            },
            "destinations": {
                dest: {"count": s["count"], "weight": round(s["weight"], 1)}
                for dest, s in dest_stats.items()
            },
            "create_time": plan.create_time,
        }

    # ========== v2.0: 分层3D可视化数据 ==========

    def get_3d_visualization_data(self, plan: LoadingPlan, include_layers: bool = False) -> Dict:
        """生成3D可视化数据（可选含分层信息）"""
        items_data = []
        dest_colors = {}
        color_palette = [
            0x4CAF50, 0x2196F3, 0xFF9800, 0xE91E63, 0x9C27B0,
            0x00BCD4, 0xCDDC39, 0x795548, 0x607D8B, 0xF44336,
        ]

        for p in plan.placed_items:
            if p.destination not in dest_colors:
                idx = len(dest_colors) % len(color_palette)
                dest_colors[p.destination] = color_palette[idx]

            items_data.append({
                "id": p.cargo_id,
                "name": p.cargo_name,
                "x": round(p.x, 1),
                "y": round(p.y, 1),
                "z": round(p.z, 1),
                "length": round(p.length, 1),
                "width": round(p.width, 1),
                "height": round(p.height, 1),
                "weight": p.weight,
                "destination": p.destination,
                "category": p.category,
                "color": dest_colors[p.destination],
                "sequence": p.sequence_order,
            })

        result = {
            "vehicle": {
                "length": plan.vehicle.length,
                "width": plan.vehicle.width,
                "height": plan.vehicle.height,
            },
            "items": items_data,
            "destinations": list(dest_colors.keys()),
            "destination_colors": {d: c for d, c in dest_colors.items()},
            "stats": {
                "total_items": len(plan.placed_items),
                "total_weight": round(plan.total_weight, 1),
                "volume_utilization": plan.volume_utilization,
                "weight_utilization": plan.weight_utilization,
            },
        }

        if include_layers:
            layer_data = LayerVisualizer.compute_layers(plan.vehicle, plan.placed_items)
            # 为每个item添加layer_index
            for item in items_data:
                z_mid = item["z"] + item["height"] / 2
                layer_h = layer_data["layer_height"]
                item["layer_index"] = min(int(z_mid / layer_h), layer_data["layer_count"] - 1)
                item["layer_name"] = layer_data["layers"][item["layer_index"]]["name"]
            result["layers"] = layer_data["layers"]
            result["layer_count"] = layer_data["layer_count"]
            result["layer_height"] = layer_data["layer_height"]

        return result

    # ========== v2.0: 分层摘要 ==========

    def get_layer_summary(self, plan: LoadingPlan, num_layers: int = 4) -> Dict:
        """获取装载方案的分层摘要"""
        return LayerVisualizer.get_layer_summary(plan, num_layers)

    # ========== v2.1: 混合车型组合分配 ==========

    def auto_allocate_mixed(self, cargo_items: List[CargoItem],
                            allowed_vehicle_keys: List[str] = None,
                            objective_mode: str = "balanced") -> Dict:
        """
        混合车型组合智能分配 - 多种车型搭配使用
        返回推荐组合方案，含货物拆分、费用估算
        """
        result = AutoAllocator.allocate_mixed(
            cargo_items, allowed_vehicle_keys=allowed_vehicle_keys,
            objective_mode=objective_mode,
        )
        alloc_id = f"MIX_{uuid.uuid4().hex[:6].upper()}"
        self.mixed_allocations[alloc_id] = result
        result["allocation_id"] = alloc_id
        return result

    def generate_mixed_multi_plans(self, mixed_result: Dict) -> Dict:
        """
        根据混合分配结果生成多车装载方案（每车可能不同车型）
        并行处理每辆车的方案生成
        """
        cargo_groups = mixed_result.get("cargo_groups", [])
        combinations = mixed_result.get("combinations", [])
        objective_mode = mixed_result.get("objective_mode", "balanced")

        if not cargo_groups:
            return {"plans": [], "error": "分配方案无货物分组"}

        # 为每组货物关联车型信息
        vehicle_assignments = []
        for c in combinations:
            count = c.get("vehicle_count", 0)
            for _ in range(count):
                vehicle_assignments.append({
                    "vehicle_key": c["vehicle_key"],
                    "vehicle_id": c.get("vehicle_id", ""),
                    "vehicle_type": c["vehicle_type"],
                })

        last_v = vehicle_assignments[-1] if vehicle_assignments else {
            "vehicle_key": "9.6米货车", "vehicle_id": "VL_9M6",
            "vehicle_type": "9.6米厢式货车",
        }

        # 确保车型已注册（批量预加载）
        vehicle_keys_to_load = set()
        for i, group in enumerate(cargo_groups):
            if not group:
                continue
            v_info = vehicle_assignments[i] if i < len(vehicle_assignments) else last_v
            vehicle_keys_to_load.add(v_info["vehicle_key"])

        for vk in vehicle_keys_to_load:
            vehicle = VehicleLibrary.get_vehicle(vk)
            if vehicle:
                self.vehicles[vehicle.id] = vehicle

        multi_plan_id = f"MPM_{uuid.uuid4().hex[:8].upper()}"
        plans = []

        # 过滤有效货物组并记录原始索引
        valid_groups = []
        for i, group in enumerate(cargo_groups):
            if not group:
                continue
            v_info = vehicle_assignments[i] if i < len(vehicle_assignments) else last_v
            vehicle = VehicleLibrary.get_vehicle(v_info["vehicle_key"])
            if not vehicle:
                continue
            valid_groups.append((i, group, v_info, vehicle.id))

        num_valid = len(valid_groups)
        viz_data_list = [None] * num_valid
        plan_data_list = [None] * num_valid

        if num_valid == 1:
            for idx, (orig_i, group, v_info, vid) in enumerate(valid_groups):
                plan, viz_entry = self._process_single_vehicle(
                    vid, group, orig_i + 1, v_info["vehicle_type"], objective_mode
                )
                plan_data_list[idx] = plan
                viz_data_list[idx] = viz_entry
        else:
            # 并行处理
            with ThreadPoolExecutor(max_workers=min(num_valid, 4)) as executor:
                futures = {}
                for idx, (orig_i, group, v_info, vid) in enumerate(valid_groups):
                    future = executor.submit(
                        self._process_single_vehicle, vid, group,
                        orig_i + 1, v_info["vehicle_type"], objective_mode
                    )
                    futures[future] = idx

                for future in as_completed(futures):
                    idx = futures[future]
                    plan, viz_entry = future.result()
                    plan_data_list[idx] = plan
                    viz_data_list[idx] = viz_entry

        plans = [p for p in plan_data_list if p is not None]
        if valid_groups:
            last_vehicle = valid_groups[-1][3]
            last_vehicle_type = valid_groups[-1][2]["vehicle_type"]
            self._append_overflow_plans(
                plans,
                viz_data_list,
                last_vehicle,
                last_vehicle_type,
                objective_mode=objective_mode,
            )

        self.multi_plans[multi_plan_id] = plans
        mixed_result["multi_plan_id"] = multi_plan_id

        return {
            "multi_plan_id": multi_plan_id,
            "vehicle_count": len(plans),
            "plans": [v for v in viz_data_list if v is not None],
            "allocation": {
                "combinations": combinations,
                "recommendation": mixed_result.get("recommendation", ""),
                "strategy": mixed_result.get("strategy", ""),
            },
        }

    # ========== v2.1: 费用计算 ==========

    def calculate_plan_cost(self, plan: LoadingPlan, distance_km: float = 0,
                            is_round_trip: bool = False) -> Dict:
        """计算单个方案费用"""
        return CostCalculator.calculate_plan_cost(plan, distance_km, is_round_trip)

    def calculate_multi_cost(self, multi_plan_id: str, distance_km: float = 0,
                             is_round_trip: bool = False) -> Dict:
        """计算多车方案总费用"""
        if multi_plan_id not in self.multi_plans:
            return {"error": "多车方案不存在"}

        plans = self.multi_plans[multi_plan_id]
        cost = CostCalculator.calculate_multi_plan_cost(plans, distance_km, is_round_trip)

        # 缓存结果
        cost_id = f"COST_{uuid.uuid4().hex[:6].upper()}"
        self.cost_results[cost_id] = cost
        cost["cost_id"] = cost_id

        return cost

    def compare_costs(self, cargo_items: List[CargoItem], distance_km: float = 300) -> Dict:
        """
        比较不同车型方案的费用
        返回最优推荐及所有候选方案
        """
        candidates = CostCalculator.compare_vehicle_options(cargo_items, distance_km)
        best = candidates[0] if candidates else None

        return {
            "distance_km": distance_km,
            "best_option": best,
            "all_options": candidates,
            "rate_table": CostCalculator.get_all_rates(),
        }

    def generate_full_cost_report(self, cargo_items: List[CargoItem],
                                   distance_km: float = 0,
                                   is_round_trip: bool = False) -> Dict:
        """
        生成完整费用报告（含方案+费用+比较）
        """
        from .models import VehicleLibrary

        if distance_km <= 0:
            distance_km = 300

        # 1. 费用比较
        comparison = self.compare_costs(cargo_items, distance_km)

        # 2. 获取推荐车型并生成方案
        best_option = comparison.get("best_option")
        if best_option:
            vehicle_key = best_option["vehicle_key"]
            alloc = self.auto_allocate(cargo_items, force_vehicle_key=vehicle_key)
            multi_result = self.generate_multi_plans(alloc)
            multi_plan_id = multi_result.get("multi_plan_id")
            multi_cost = self.calculate_multi_cost(multi_plan_id, distance_km, is_round_trip) if multi_plan_id else {}
        else:
            # fallback
            alloc = self.auto_allocate(cargo_items)
            multi_result = self.generate_multi_plans(alloc)
            multi_plan_id = multi_result.get("multi_plan_id")
            multi_cost = self.calculate_multi_cost(multi_plan_id, distance_km, is_round_trip) if multi_plan_id else {}

        return {
            "distance_km": distance_km,
            "is_round_trip": is_round_trip,
            "cost_comparison": comparison,
            "recommended_plan": multi_result,
            "cost_detail": multi_cost,
            "note": "费用为平台估算参考价，实际费用以运输服务商报价为准。",
        }

    # ========== v2.0: PDF报告导出 ==========

    def generate_pdf_report(self, plan: LoadingPlan, layer_count: int = 4) -> Dict:
        """生成PDF报告数据"""
        layer_data = LayerVisualizer.compute_layers(
            plan.vehicle, plan.placed_items, num_layers=layer_count
        )
        report_html = PDFReportGenerator.generate_report_html(plan, layer_data)
        report_json = PDFReportGenerator.generate_report_json(plan, layer_data)

        return {
            "plan_id": plan.plan_id,
            "html": report_html,
            "json": report_json,
            "layers": layer_data,
        }

    def generate_pdf_file(self, plan: LoadingPlan, layer_count: int = 4,
                          output_dir: str = None, filename: str = None) -> str:
        """生成PDF文件并保存到磁盘，返回文件路径"""
        layer_data = LayerVisualizer.compute_layers(
            plan.vehicle, plan.placed_items, num_layers=layer_count
        )
        return PDFReportGenerator.generate_pdf_file(
            plan, layer_data, output_dir=output_dir, filename=filename
        )
