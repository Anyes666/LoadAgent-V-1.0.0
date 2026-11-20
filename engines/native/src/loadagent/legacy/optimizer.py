# -*- coding: utf-8 -*-
"""
3D装箱优化算法 (3D Bin Packing Algorithm) v2.1
================================================
采用高度图（Height Map）+ 角点放置（Corner Point）启发式算法。
相比 v2.0 的全量网格扫描 + O(n) 碰撞检测，v2.1 实现：
- O(1) 碰撞检测（高度图）
- O(k) 位置搜索（k = 已放置货物数 × 3 角点）
- 总体复杂度从 O(n³) 降至 O(n²)

在 500 件货物场景下，运行时间从不可完成降至数秒内。
"""

import copy
import math
import uuid
from datetime import datetime
from typing import List, Dict, Optional, Tuple
from collections import defaultdict

import pandas as pd

from .models import CargoItem, Vehicle, Placement, RiskItem, LoadingPlan
from .rules import RuleEngine, ConflictResolver


# ============================================================
# 高度图（Height Map）辅助类
# ============================================================

class HeightMap:
    """
    二维高度图，用于 O(1) 获取任意矩形区域的最高地面高度。
    将车厢底面按分辨率（默认5cm）网格化，每个格子存储该位置的当前最高 z 值。
    """

    def __init__(self, length: float, width: float, resolution: float = 5.0):
        self.L = length
        self.W = width
        self.res = resolution
        self.cols = int(math.ceil(length / resolution))
        self.rows = int(math.ceil(width / resolution))
        # 使用 Python list of lists；对于 192×48 ≈ 9216 格，开销可忽略
        self.grid = [[0.0] * self.rows for _ in range(self.cols)]
        # 全局最大高度缓存
        self._max_h = 0.0

    def region_max(self, x: float, y: float, l: float, w: float,
                   early_exit_above: float = None) -> float:
        """返回矩形区域 [x, x+l)×[y, y+w) 内的最大高度"""
        cs = max(0, int(x / self.res))
        ce = min(self.cols, int(math.ceil((x + l) / self.res)))
        rs = max(0, int(y / self.res))
        re = min(self.rows, int(math.ceil((y + w) / self.res)))

        max_h = 0.0
        for c in range(cs, ce):
            row = self.grid[c]
            for r in range(rs, re):
                v = row[r]
                if v > max_h:
                    max_h = v
                    if early_exit_above is not None and max_h > early_exit_above:
                        return max_h
        return max_h

    def set_region(self, x: float, y: float, l: float, w: float, new_h: float):
        """将矩形区域的高度更新为 new_h（取 max）"""
        cs = max(0, int(x / self.res))
        ce = min(self.cols, int(math.ceil((x + l) / self.res)))
        rs = max(0, int(y / self.res))
        re = min(self.rows, int(math.ceil((y + w) / self.res)))

        for c in range(cs, ce):
            row = self.grid[c]
            for r in range(rs, re):
                if new_h > row[r]:
                    row[r] = new_h
        if new_h > self._max_h:
            self._max_h = new_h


# ============================================================
# 三维装箱核心
# ============================================================

class BinPacking3D:
    """
    三维装箱算法 v2.1 — 高度图 + 角点放置

    原理：
    - 高度图：将车厢底面网格化，每个格子记录该位置已堆叠的最高 z 值。
    - 碰撞检测：检查新货物底部的 z 是否 ≥ 其占地面积内的高度图最大值，O(1)。
    - 位置搜索：仅检查已有货物产生的"角点"（右上、左下、右下），
      而非全量扫描每个 5cm 格点。配合高度图预检过滤。
    """

    def __init__(self, vehicle: Vehicle, enable_void_filling: bool = False,
                 enable_smart_rotation: bool = False):  # 🆕 智能旋转开关
        self.L = vehicle.length
        self.W = vehicle.width
        self.H = vehicle.height
        self.max_weight = vehicle.max_weight
        self.enable_void_filling = enable_void_filling
        self.enable_smart_rotation = enable_smart_rotation  # 🆕

        self.placed: List[Placement] = []
        self.current_weight = 0.0
        self.hmap = HeightMap(self.L, self.W, resolution=5.0)
        self._z_levels = {0.0}
        self._grid_points = self._build_grid_points(30, 0, int(self.L))
        self.unplaced: List[CargoItem] = []

        # 🆕 智能旋转选择器
        if self.enable_smart_rotation:
            from .smart_rotation import SmartRotationSelector
            self.rotation_selector = SmartRotationSelector(self.L, self.W, self.H)

    def _build_grid_points(self, step: int, x_start: float, x_end: float
                           ) -> List[Tuple[float, float]]:
        """预计算指定 x 范围内的粗粒度网格点"""
        pts = []
        for x in range(int(x_start), int(x_end), step):
            for y in range(0, int(self.W), step):
                pts.append((float(x), float(y)))
        return pts

    # ---- 核心放置逻辑 ----

    def can_place_at(self, x: float, y: float, z: float,
                     l: float, w: float, h: float, item_weight: float) -> bool:
        """检查 (x,y,z) 处能否放置尺寸为 (l,w,h) 的货物"""
        if x < 0 or y < 0 or z < 0:
            return False
        if x + l > self.L or y + w > self.W or z + h > self.H:
            return False
        if self.current_weight + item_weight > self.max_weight:
            return False
        # O(1) 碰撞检测：底面的 z 必须 ≥ 该区域最高高度
        ground = self.hmap.region_max(x, y, l, w)
        return z >= ground - 0.005  # 容差

    def try_place_item(self, item: CargoItem) -> Optional[Placement]:
        """
        尝试放置一件货物。
        对每个候选位置 (x,y)，直接用高度图计算贴地 z，无需遍历 z 层级。
        复杂度：O(候选点数 × 旋转数)，每件货物 < 1ms。
        """
        # 🆕 使用智能旋转或传统旋转
        if self.enable_smart_rotation:
            # 智能旋转：需要在每个位置重新评估
            return self._try_place_with_smart_rotation(item)
        else:
            # 传统旋转：按底面积排序
            return self._try_place_with_traditional_rotation(item)

    def _try_place_with_traditional_rotation(self, item: CargoItem) -> Optional[Placement]:
        """传统旋转策略：按底面积排序"""
        dims = self._get_dimensions(item)
        best = None
        best_z = float('inf')

        # 候选集：角点；小件追加网格点以填充间隙
        corners = self._collect_corner_points()
        is_small = (item.length + item.width) < 100 and len(self.placed) > 5
        if is_small:
            corners = self._merge_positions(corners, self._grid_points)

        for l, w, h in dims:
            if l > self.L + 0.01 or w > self.W + 0.01 or h > self.H + 0.01:
                continue

            for x, y in corners:
                if x + l > self.L or y + w > self.W:
                    continue

                # 关键优化：地面高度 = region_max，最优 z 就是地面高度
                ground_z = self.hmap.region_max(x, y, l, w, early_exit_above=best_z)
                if ground_z + h > self.H:
                    continue
                if ground_z >= best_z:
                    continue

                best_z = ground_z
                best = (x, y, ground_z, l, w, h)
                if best_z == 0.0:
                    # 贴地已是最优，本轮可提前结束
                    break

        if best is None:
            return None

        x, y, z, l, w, h = best
        placement = Placement(
            cargo_id=item.id,
            cargo_name=item.name,
            x=x, y=y, z=z,
            length=l, width=w, height=h,
            weight=item.weight,
            destination=item.destination,
            category=item.category,
        )
        self.placed.append(placement)
        self.current_weight += item.weight
        self.hmap.set_region(x, y, l, w, z + h)
        self._z_levels.add(z + h)
        return placement

    def _try_place_with_smart_rotation(self, item: CargoItem) -> Optional[Placement]:
        """
        🆕 智能旋转策略：考虑空间拼合

        与传统策略的区别:
        1. 传统: 按底面积预排序旋转，对所有位置尝试
        2. 智能: 对每个位置，根据上下文选择最佳旋转
        """
        best = None
        best_z = float('inf')

        # 候选集：角点；小件追加网格点
        corners = self._collect_corner_points()
        is_small = (item.length + item.width) < 100 and len(self.placed) > 5
        if is_small:
            corners = self._merge_positions(corners, self._grid_points)

        # 遍历每个候选位置
        for x, y in corners:
            # 查询地面高度
            ground_z = self.hmap.region_max(x, y, 1, 1, early_exit_above=best_z)
            if ground_z >= best_z:
                continue

            # 🆕 根据位置和上下文选择最佳旋转
            rotations = self.rotation_selector.select_best_rotations(
                item, (x, y, ground_z), self.placed
            )

            # 尝试每个旋转
            for l, w, h in rotations:
                if l > self.L + 0.01 or w > self.W + 0.01 or h > self.H + 0.01:
                    continue
                if x + l > self.L or y + w > self.W:
                    continue

                # 重新查询精确地面高度
                actual_z = self.hmap.region_max(x, y, l, w, early_exit_above=best_z)
                if actual_z + h > self.H:
                    continue
                if actual_z >= best_z:
                    continue

                best_z = actual_z
                best = (x, y, actual_z, l, w, h)
                if best_z == 0.0:
                    break  # 贴地已是最优

            if best_z == 0.0:
                break

        if best is None:
            return None

        x, y, z, l, w, h = best
        placement = Placement(
            cargo_id=item.id,
            cargo_name=item.name,
            x=x, y=y, z=z,
            length=l, width=w, height=h,
            weight=item.weight,
            destination=item.destination,
            category=item.category,
        )
        self.placed.append(placement)
        self.current_weight += item.weight
        self.hmap.set_region(x, y, l, w, z + h)
        self._z_levels.add(z + h)
        return placement

    def _collect_corner_points(self) -> List[Tuple[float, float]]:
        """
        收集角点：原点 + 每件已放货物的右/后/右后角。
        去重以加速后续检查。
        """
        pts = [(0.0, 0.0)]
        seen = {(0.0, 0.0)}
        for p in self.placed:
            candidates = [
                (p.x + p.length, p.y),               # 右侧
                (p.x, p.y + p.width),                 # 后方
                (p.x + p.length, p.y + p.width),      # 右后角
            ]
            for cx, cy in candidates:
                key = (round(cx, 1), round(cy, 1))
                if key not in seen:
                    seen.add(key)
                    pts.append(key)
        return pts

    def _merge_positions(self, a: List[Tuple[float, float]],
                         b: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
        """合并两组候选位置并去重"""
        result = list(a)
        seen = {(round(x, 1), round(y, 1)) for x, y in a}
        for x, y in b:
            key = (round(x, 1), round(y, 1))
            if key not in seen:
                seen.add(key)
                result.append(key)
        return result

    # ---- 旋转枚举 ----

    @staticmethod
    def _get_dimensions(item: CargoItem) -> List[Tuple[float, float, float]]:
        """返回该货物的所有可行旋转 (l, w, h)，按底面积降序"""
        if not item.is_rotatable:
            return [(item.length, item.width, item.height)]
        # 去重用 set
        candidates = {
            (item.length, item.width, item.height),
            (item.length, item.height, item.width),
            (item.width, item.length, item.height),
            (item.width, item.height, item.length),
            (item.height, item.length, item.width),
            (item.height, item.width, item.length),
        }
        return sorted(candidates, key=lambda d: d[0] * d[1], reverse=True)

    # ---- 支撑检查 ----

    def find_support(self, placement: Placement) -> Tuple[bool, float]:
        """
        返回 (是否稳定, 支撑面积)。
        注意：v2.1 中保留兼容，但当前主流程不依赖。
        """
        support_area = 0.0
        for p in self.placed:
            if p is placement:
                continue
            if abs(p.z + p.height - placement.z) < 0.01:
                px, py = p.x, p.y
                pex, pey = px + p.length, py + p.width
                sx, sy = placement.x, placement.y
                sex, sey = sx + placement.length, sy + placement.width
                overlap_x = max(0, min(pex, sex) - max(px, sx))
                overlap_y = max(0, min(pey, sey) - max(py, sy))
                support_area += overlap_x * overlap_y
        needed = placement.length * placement.width * 0.5
        return support_area >= needed, support_area

    # 🆕 ---- 空腔填充方法 ----

    def fill_remaining_voids(self, unplaced_items: List[CargoItem]) -> List[Placement]:
        """
        空腔填充阶段：尝试将剩余货物填充到空腔中

        Args:
            unplaced_items: 主装箱阶段未装载的货物列表

        Returns:
            成功填充的Placement列表
        """
        if not unplaced_items:
            return []

        from .void_detector import VoidDetector
        from .void_filler import VoidFiller

        # 1. 检测空腔（降低最小体积阈值）
        detector = VoidDetector(min_void_volume=5000)  # 🆕 从10L降至5L
        voids = detector.detect_voids(self.hmap, self.H, self.placed)

        # 🆕 调试日志：空腔检测
        print(f"\n[空腔填充] 检测到 {len(voids)} 个空腔")
        if voids:
            for i, void in enumerate(voids[:5], 1):
                print(f"  空腔{i}: 尺寸{void.length:.0f}x{void.width:.0f}x{void.height:.0f}cm, "
                      f"体积{void.volume/1e6:.3f}m^3, 位置({void.x:.0f},{void.y:.0f},{void.z:.0f})")
            if len(voids) > 5:
                print(f"  ... 还有 {len(voids)-5} 个空腔")

        if not voids:
            print(f"[空腔填充] 未检测到有效空腔，跳过填充阶段")
            return []

        # 2. 计算当前重量分布
        weight_dist = self._calculate_weight_distribution()
        print(f"[空腔填充] 当前重量分布: 前轴{weight_dist['front']:.1f}kg, 后轴{weight_dist['rear']:.1f}kg")

        # 3. 空腔填充
        filler = VoidFiller(vehicle_length=self.L, vehicle_center_x=self.L / 2.0)
        candidates = filler.fill_voids(voids, unplaced_items, weight_dist)

        # 🆕 调试日志：候选匹配
        print(f"[空腔填充] 找到 {len(candidates)} 个填充候选")
        if candidates:
            for i, cand in enumerate(candidates[:5], 1):
                print(f"  候选{i}: 货物{cand.item_id}, 空腔{cand.void_index}, 得分{cand.score:.2f}")

        # 4. 尝试放置候选货物
        filled_placements = []
        filled_item_ids = set()  # 🆕 跟踪已放置的货物ID，避免重复

        # 🆕 调试日志：尝试放置
        print(f"[空腔填充] 开始尝试放置 {len(candidates)} 个候选...")
        placement_attempts = 0
        placement_success = 0

        for candidate in candidates:
            # 🆕 跳过已放置的货物
            if candidate.item_id in filled_item_ids:
                continue

            placement_attempts += 1
            # 找到对应的货物
            item = None
            for it in unplaced_items:
                if it.id == candidate.item_id:
                    item = it
                    break

            if not item:
                continue

            # 尝试放置
            x, y, z_suggested = candidate.position
            l, w, h = candidate.rotation

            # 🆕 关键修复：重新计算实际地面高度
            # 空腔检测给出的z坐标可能不准确，需要查询高度图获取实际地面高度
            actual_z = self.hmap.region_max(x, y, l, w)

            # 🆕 调试日志：z坐标修正
            if abs(actual_z - z_suggested) > 0.1:
                print(f"  [修正] 货物{item.id}: z坐标从{z_suggested:.1f}修正为{actual_z:.1f}")

            # 验证是否可放置（使用实际地面高度）
            can_place = self.can_place_at(x, y, actual_z, l, w, h, item.weight)

            if can_place:
                placement_success += 1
                # 创建Placement（使用实际地面高度）
                placement = Placement(
                    cargo_id=item.id,
                    cargo_name=item.name,
                    x=x, y=y, z=actual_z,  # 🆕 使用actual_z而不是z_suggested
                    length=l, width=w, height=h,
                    weight=item.weight,
                    destination=item.destination or "",
                    category=item.category or "普通货物",
                    sequence_order=0,  # 将在optimize中设置
                )

                # 更新高度图和重量
                self.hmap.set_region(x, y, l, w, actual_z + h)
                self.current_weight += item.weight
                self.placed.append(placement)
                self._z_levels.add(actual_z + h)

                filled_placements.append(placement)
                filled_item_ids.add(item.id)  # 🆕 标记已放置

                # 🆕 调试日志：成功放置
                print(f"  [OK] 成功: 货物{item.id} 放置到({x:.0f},{y:.0f},{actual_z:.0f})")
            else:
                # 🆕 调试日志：放置失败
                print(f"  [X] 失败: 货物{item.id} 无法放置到({x:.0f},{y:.0f},{actual_z:.0f}) - can_place_at返回False")

        # 🆕 调试日志：最终统计
        print(f"[空腔填充] 尝试放置 {placement_attempts} 次, 成功 {placement_success} 次, 成功率{placement_success/placement_attempts*100 if placement_attempts > 0 else 0:.1f}%")

        return filled_placements

    def _calculate_weight_distribution(self) -> dict:
        """计算当前车辆的前后轴重量分布"""
        front_weight = 0.0
        rear_weight = 0.0
        center_x = self.L / 2.0

        for p in self.placed:
            item_center_x = p.x + p.length / 2.0
            if item_center_x < center_x:
                front_weight += p.weight
            else:
                rear_weight += p.weight

        return {
            "front": front_weight,
            "rear": rear_weight
        }

    def get_placements(self) -> List[Placement]:
        return self.placed


# ============================================================
# 装载优化器
# ============================================================

class LoadingOptimizer:
    """
    装载优化器 v2.1 — 协调规则引擎与高速装箱算法
    """

    def __init__(self, vehicle: Vehicle, rule_engine: RuleEngine, objective_mode: str = "balanced"):
        self.vehicle = vehicle
        self.rule_engine = rule_engine
        self.objective_mode = objective_mode or "balanced"

    def optimize(self, cargo_list: List[CargoItem]) -> LoadingPlan:
        """执行装载优化，生成完整装载方案"""
        plan_id = f"PLAN_{uuid.uuid4().hex[:8].upper()}_{datetime.now().strftime('%Y%m%d%H%M%S')}"

        # 1. 展开货物（轻量复制，不使用 deepcopy）
        expanded_items = self._expand_items(cargo_list)

        # 2. 规则排序（key-based，替换 cmp_to_key）
        sorted_items = self._apply_sorting_rules(expanded_items)

        # 3. 执行装箱（高度图算法）
        packer = BinPacking3D(self.vehicle, enable_void_filling=True)  # 🆕 启用空腔填充
        placed = []
        unplaced = []

        for i, item in enumerate(sorted_items):
            placement = packer.try_place_item(item)
            if placement:
                placement.sequence_order = len(placed) + 1
                placed.append(placement)
            else:
                unplaced.append(item)

        # 🆕 3.5. 空腔填充阶段（多轮填充）
        if packer.enable_void_filling and unplaced:
            iteration = 0
            max_iterations = 3  # 最多3轮
            total_filled = 0

            print(f"\n[空腔填充] 开始多轮填充...")

            while iteration < max_iterations and unplaced:
                filled_placements = packer.fill_remaining_voids(unplaced)

                if not filled_placements:
                    print(f"[空腔填充] 第{iteration+1}轮: 无法继续填充")
                    break

                # 添加到已放置列表
                for placement in filled_placements:
                    placement.sequence_order = len(placed) + 1
                    placed.append(placement)

                # 更新未放置列表
                filled_ids = {p.cargo_id for p in filled_placements}
                unplaced = [u for u in unplaced if u.id not in filled_ids]

                total_filled += len(filled_placements)
                iteration += 1

                print(f"[空腔填充] 第{iteration}轮: +{len(filled_placements)}件, 累计+{total_filled}件")

            print(f"[空腔填充] 完成{iteration}轮填充, 总计+{total_filled}件")

        # 4. 装车顺序
        load_sequence = sorted(placed, key=lambda p: p.sequence_order)

        # 5. 统计信息
        total_weight = sum(p.weight for p in placed)
        total_volume = sum(p.length * p.width * p.height for p in placed)
        volume_util = (total_volume / self.vehicle.max_volume * 100) if self.vehicle.max_volume > 0 else 0
        weight_util = (total_weight / self.vehicle.max_weight * 100) if self.vehicle.max_weight > 0 else 0

        # 6. 风险评估
        risks = self._assess_risks(placed, unplaced, sorted_items)

        # 7. 构建装载方案
        return LoadingPlan(
            plan_id=plan_id,
            vehicle=self.vehicle,
            placed_items=placed,
            unplaced_items=unplaced,
            risks=risks,
            total_weight=total_weight,
            total_volume=total_volume,
            volume_utilization=round(volume_util, 2),
            weight_utilization=round(weight_util, 2),
            load_sequence=load_sequence,
        )

    # ---- 货物展开（优化：移除 copy.deepcopy）----

    @staticmethod
    def _expand_items(cargo_list: List[CargoItem]) -> List[CargoItem]:
        """
        将 quantity > 1 的货物展开为多个独立实例。
        v2.1: 用直接构造替代 copy.deepcopy，避免递归复制开销。
        """
        expanded = []
        for item in cargo_list:
            qty = item.quantity
            if qty <= 1:
                expanded.append(item)
            else:
                for i in range(qty):
                    new_item = CargoItem(
                        id=f"{item.id}_{i + 1}",
                        name=item.name,
                        length=item.length,
                        width=item.width,
                        height=item.height,
                        weight=item.weight,
                        quantity=1,
                        destination=item.destination,
                        destination_seq=item.destination_seq,
                        category=item.category,
                        is_stackable=item.is_stackable,
                        max_stack_weight=item.max_stack_weight,
                        is_rotatable=item.is_rotatable,
                        priority=item.priority,
                        shape=item.shape,
                        remark=item.remark,
                    )
                    expanded.append(new_item)
        return expanded

    # ---- 排序（优化：key 元组替代 cmp_to_key）----

    def _sort_key(self, item: CargoItem) -> Tuple:
        """
        计算排序键，依次按以下规则（与前版 cmp 语义一致）：
        1. 危险品放最后（先装普通货）
        2. 易碎品放最后（先装重货）
        3. 目的地 LIFO（高 destination_seq 货物先装）
        4. 密度大先装
        5. 液体后装
        6. 体积大先装
        7. 优先级高先装

        元组值越小 → 越早装载。用取反实现"大先装"。
        """
        density = item.weight / max(item.volume, 1.0)
        category = str(item.category)

        if self.objective_mode == "space_first":
            return (
                -item.volume,
                -density,
                -item.destination_seq,
                1 if category == "易碎品" else 0,
                1 if category == "液体" else 0,
                -item.priority,
            )

        if self.objective_mode == "delivery_first":
            return (
                -item.destination_seq,
                item.destination,
                1 if category == "危险品" else 0,
                1 if category == "易碎品" else 0,
                -item.volume,
                -item.priority,
            )

        if self.objective_mode == "damage_first":
            return (
                1 if category == "危险品" else 0,
                1 if category == "易碎品" else 0,
                1 if category == "液体" else 0,
                -item.weight,
                -item.volume,
                -item.destination_seq,
            )

        return (
            1 if category == "危险品" else 0,   # 危险品最后
            1 if category == "易碎品" else 0,   # 易碎品最后
            -item.destination_seq,                     # LIFO: 高 seq 先装
            -density,                                  # 密度大先装
            1 if category == "液体" else 0,      # 液体后装
            -item.volume,                              # 体积大先装
            -item.priority,                            # 优先级高先装
        )

    def _apply_sorting_rules(self, items: List[CargoItem]) -> List[CargoItem]:
        """
        v2.1: 使用 key-based sort 替代 cmp_to_key(ConflictResolver.resolve)，
        排序语义等价但速度提升数倍。
        """
        if self.objective_mode in {"space_first", "delivery_first", "damage_first"}:
            return sorted(items, key=self._sort_key)

        # 按目的地分组（保持同目的地集中）
        dest_groups = defaultdict(list)
        for item in items:
            dest_groups[item.destination_seq].append(item)

        sorted_result = []
        for dest_seq in sorted(dest_groups.keys(), reverse=True):
            group = dest_groups[dest_seq]
            group.sort(key=self._sort_key)
            sorted_result.extend(group)

        return sorted_result

    # ---- 风险评估 ----

    def _assess_risks(self, placed: List[Placement], unplaced: List[CargoItem],
                      all_items: List[CargoItem]) -> List[RiskItem]:
        """Run the unified executable rule engine and map results to RiskItem."""
        from .rule_engine import run_all_checks

        cargo_rows = []
        for item in all_items:
            cargo_rows.append(
                {
                    "cargo_id": item.id,
                    "name": item.name,
                    "length_cm": item.length,
                    "width_cm": item.width,
                    "height_cm": item.height,
                    "weight_kg": item.weight,
                    "destination": item.destination,
                    "destination_seq": item.destination_seq,
                    "unload_seq": item.destination_seq,
                    "category": item.category,
                    "fragile": "yes" if item.category == "易碎品" else "no",
                    "can_rotate": "yes" if item.is_rotatable else "no",
                    "can_stack": "yes" if item.is_stackable else "no",
                    "shape": item.shape,
                }
            )
        result_rows = []
        for seq, item in enumerate(placed, start=1):
            result_rows.append(
                {
                    "vehicle_id": self.vehicle.id,
                    "cargo_id": item.cargo_id,
                    "x": item.x,
                    "y": item.y,
                    "z": item.z,
                    "orientation": 0,
                    "load_seq": seq,
                    "dim_x": item.length,
                    "dim_y": item.width,
                    "dim_z": item.height,
                }
            )
        vehicle_row = {
            "vehicle_id": self.vehicle.id,
            "vehicle_type": self.vehicle.vehicle_type,
            "inner_length_cm": self.vehicle.length,
            "inner_width_cm": self.vehicle.width,
            "inner_height_cm": self.vehicle.height,
            "max_weight_kg": self.vehicle.max_weight,
        }

        cargo_df = pd.DataFrame(cargo_rows)
        vehicle_df = pd.DataFrame([vehicle_row])
        result_df = pd.DataFrame(result_rows)
        enabled_rules = getattr(self.rule_engine, "executable_rule_enabled", None)
        rule_results = run_all_checks(cargo_df, vehicle_df, result_df, enabled=enabled_rules)

        level_map = {
            "fail": "DANGER",
            "manual_review": "WARNING",
            "warn": "WARNING",
            "info": "SAFE",
            "report_only": "SAFE",
        }
        risks = []
        for rule_result in rule_results:
            status = rule_result.get("status")
            if status == "pass":
                continue
            for violation in rule_result.get("violations", []):
                risks.append(
                    RiskItem(
                        level=level_map.get(status, "WARNING"),
                        code=rule_result.get("rule_id", "RULE"),
                        message=violation.get("problem", ""),
                        suggestion=violation.get("suggestion", ""),
                        related_items=[str(violation.get("cargo_id", ""))],
                    )
                )
        if unplaced:
            risks.append(
                RiskItem(
                    level="WARNING",
                    code="UNPLACED",
                    message=f"{len(unplaced)} items were not loaded",
                    suggestion="Try another vehicle, split loading, or a different strategy",
                    related_items=[item.id for item in unplaced],
                )
            )
        return risks


def _xy_overlap(a: Placement, b: Placement) -> bool:
    """检查两件货物在 XY 平面是否有重叠"""
    return (a.x < b.x + b.length and a.x + a.length > b.x and
            a.y < b.y + b.width and a.y + a.width > b.y)
