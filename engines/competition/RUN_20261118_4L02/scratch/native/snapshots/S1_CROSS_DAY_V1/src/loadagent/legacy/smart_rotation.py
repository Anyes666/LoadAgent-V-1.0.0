# -*- coding: utf-8 -*-
"""
智能旋转选择器
=============
为货物选择最优旋转方向，考虑空间拼合、高度利用等因素

核心思想:
- 不仅看底面积，还要考虑与已放置货物的空间拼合
- 考虑车辆剩余高度
- 考虑稳定性（低重心）
"""

from typing import List, Tuple, Optional, Dict
from dataclasses import dataclass


@dataclass
class RotationScore:
    """旋转评分结果"""
    rotation: Tuple[float, float, float]  # (length, width, height)
    total_score: float
    base_area_score: float
    spatial_fit_score: float
    height_util_score: float
    stability_score: float


class SmartRotationSelector:
    """智能旋转选择器"""

    def __init__(self, vehicle_length: float, vehicle_width: float, vehicle_height: float):
        """
        Args:
            vehicle_length: 车辆长度(cm)
            vehicle_width: 车辆宽度(cm)
            vehicle_height: 车辆高度(cm)
        """
        self.vehicle_length = vehicle_length
        self.vehicle_width = vehicle_width
        self.vehicle_height = vehicle_height

    def select_best_rotations(self, item, position: Tuple[float, float, float],
                              placed_items: List = None) -> List[Tuple[float, float, float]]:
        """
        为货物选择最佳旋转顺序

        Args:
            item: CargoItem对象
            position: 候选位置 (x, y, z)
            placed_items: 已放置货物列表

        Returns:
            按得分排序的旋转列表
        """
        # 1. 获取所有可行旋转
        rotations = self._get_all_rotations(item)

        # 2. 为每个旋转计算得分
        scored_rotations = []
        for rotation in rotations:
            score_obj = self._score_rotation(rotation, position, placed_items or [])
            scored_rotations.append((rotation, score_obj.total_score))

        # 3. 按得分降序排序
        scored_rotations.sort(key=lambda x: x[1], reverse=True)

        return [rot for rot, score in scored_rotations]

    def _get_all_rotations(self, item) -> List[Tuple[float, float, float]]:
        """获取货物的所有可行旋转"""
        l, w, h = item.length, item.width, item.height

        if not item.is_rotatable:
            return [(l, w, h)]

        # 6种旋转
        rotations = [
            (l, w, h), (l, h, w),
            (w, l, h), (w, h, l),
            (h, l, w), (h, w, l)
        ]

        # 去重（正方体等情况）
        unique_rotations = []
        seen = set()
        for rot in rotations:
            key = tuple(sorted(rot))
            if key not in seen:
                seen.add(key)
                unique_rotations.append(rot)

        return unique_rotations

    def _score_rotation(self, rotation: Tuple[float, float, float],
                       position: Tuple[float, float, float],
                       placed_items: List) -> RotationScore:
        """
        计算旋转得分

        评分因素:
        1. 底面积利用率 (30%) - 大底面积优先
        2. 空间拼合度 (30%) - 与相邻货物匹配
        3. 高度利用率 (20%) - 接近车辆高度
        4. 稳定性 (20%) - 低重心优先
        """
        l, w, h = rotation
        x, y, z = position

        # 1. 底面积得分
        base_area = l * w
        total_surface = 2 * (l * w + w * h + h * l)
        base_area_score = (base_area / total_surface) if total_surface > 0 else 0

        # 2. 空间拼合得分（暂时禁用，过于复杂）
        # spatial_fit_score = self._calculate_spatial_fit(
        #     rotation, position, placed_items
        # )
        spatial_fit_score = 0.0  # 🆕 暂时禁用

        # 3. 高度利用得分
        height_ratio = (z + h) / self.vehicle_height
        height_util_score = min(height_ratio, 1.0)

        # 4. 稳定性得分（低重心）
        perimeter = l + w
        stability_score = 1.0 - (h / (perimeter + h)) if (perimeter + h) > 0 else 0

        # 综合得分（🆕 调整权重：底面积提升至60%）
        total_score = (
            0.60 * base_area_score +       # 🆕 从0.30提升至0.60
            0.25 * height_util_score +     # 🆕 从0.20提升至0.25
            0.15 * stability_score         # 🆕 从0.20降至0.15
            # 移除spatial_fit_score
        )

        return RotationScore(
            rotation=rotation,
            total_score=total_score,
            base_area_score=base_area_score,
            spatial_fit_score=spatial_fit_score,
            height_util_score=height_util_score,
            stability_score=stability_score
        )

    def _calculate_spatial_fit(self, rotation: Tuple[float, float, float],
                               position: Tuple[float, float, float],
                               placed_items: List) -> float:
        """
        计算与已放置货物的空间拼合度

        思路:
        - 查找相邻货物（共享边界的货物）
        - 计算接触面积
        - 接触面积越大，拼合度越高
        """
        if not placed_items:
            return 1.0  # 第一个货物，满分

        l, w, h = rotation
        x, y, z = position

        # 查找相邻货物
        neighbors = self._find_neighbors(x, y, z, l, w, h, placed_items)

        if not neighbors:
            return 0.5  # 无相邻货物，中等得分

        # 计算总接触面积
        total_contact = 0.0

        for neighbor in neighbors:
            contact = self._calculate_contact_area(
                (x, y, z, l, w, h),
                (neighbor.x, neighbor.y, neighbor.z,
                 neighbor.length, neighbor.width, neighbor.height)
            )
            total_contact += contact

        # 归一化：接触面积 / 最大可能接触面积
        max_possible_contact = 2 * (l * w + w * h + h * l)
        fit_score = total_contact / max_possible_contact if max_possible_contact > 0 else 0

        return min(fit_score, 1.0)

    def _find_neighbors(self, x: float, y: float, z: float,
                       l: float, w: float, h: float,
                       placed_items: List) -> List:
        """
        查找相邻货物（共享边界的货物）

        相邻定义:
        - 至少一个面相接触（距离<1cm容差）
        """
        neighbors = []
        tolerance = 1.0  # 1cm容差

        for item in placed_items:
            # 检查是否相邻
            x2, y2, z2 = item.x, item.y, item.z
            l2, w2, h2 = item.length, item.width, item.height

            # X方向相邻
            if (abs(x + l - x2) < tolerance or abs(x - (x2 + l2)) < tolerance):
                # Y和Z方向有重叠
                if self._ranges_overlap(y, y + w, y2, y2 + w2) and \
                   self._ranges_overlap(z, z + h, z2, z2 + h2):
                    neighbors.append(item)
                    continue

            # Y方向相邻
            if (abs(y + w - y2) < tolerance or abs(y - (y2 + w2)) < tolerance):
                # X和Z方向有重叠
                if self._ranges_overlap(x, x + l, x2, x2 + l2) and \
                   self._ranges_overlap(z, z + h, z2, z2 + h2):
                    neighbors.append(item)
                    continue

            # Z方向相邻
            if (abs(z + h - z2) < tolerance or abs(z - (z2 + h2)) < tolerance):
                # X和Y方向有重叠
                if self._ranges_overlap(x, x + l, x2, x2 + l2) and \
                   self._ranges_overlap(y, y + w, y2, y2 + w2):
                    neighbors.append(item)

        return neighbors

    def _ranges_overlap(self, a1: float, a2: float, b1: float, b2: float) -> bool:
        """判断两个范围是否有重叠"""
        return max(a1, b1) < min(a2, b2)

    def _calculate_contact_area(self, box1: Tuple, box2: Tuple) -> float:
        """
        计算两个长方体的接触面积

        Args:
            box1: (x, y, z, length, width, height)
            box2: (x, y, z, length, width, height)

        Returns:
            接触面积(cm²)
        """
        x1, y1, z1, l1, w1, h1 = box1
        x2, y2, z2, l2, w2, h2 = box2

        tolerance = 1.0

        # X方向相邻（YZ平面接触）
        if abs(x1 + l1 - x2) < tolerance or abs(x1 - (x2 + l2)) < tolerance:
            overlap_y = max(0, min(y1 + w1, y2 + w2) - max(y1, y2))
            overlap_z = max(0, min(z1 + h1, z2 + h2) - max(z1, z2))
            return overlap_y * overlap_z

        # Y方向相邻（XZ平面接触）
        if abs(y1 + w1 - y2) < tolerance or abs(y1 - (y2 + w2)) < tolerance:
            overlap_x = max(0, min(x1 + l1, x2 + l2) - max(x1, x2))
            overlap_z = max(0, min(z1 + h1, z2 + h2) - max(z1, z2))
            return overlap_x * overlap_z

        # Z方向相邻（XY平面接触）
        if abs(z1 + h1 - z2) < tolerance or abs(z1 - (z2 + h2)) < tolerance:
            overlap_x = max(0, min(x1 + l1, x2 + l2) - max(x1, x2))
            overlap_y = max(0, min(y1 + w1, y2 + w2) - max(y1, y2))
            return overlap_x * overlap_y

        return 0.0


# 测试代码
if __name__ == "__main__":
    print("="*80)
    print("智能旋转选择器测试")
    print("="*80)

    # 创建选择器
    selector = SmartRotationSelector(
        vehicle_length=420,
        vehicle_width=200,
        vehicle_height=200
    )

    # 测试货物
    class TestItem:
        def __init__(self, l, w, h, rotatable=True):
            self.length = l
            self.width = w
            self.height = h
            self.is_rotatable = rotatable

    item = TestItem(100, 80, 60)

    # 测试位置
    position = (0, 0, 0)

    # 选择最佳旋转
    rotations = selector.select_best_rotations(item, position, [])

    print(f"\n货物: {item.length}x{item.width}x{item.height}cm")
    print(f"位置: {position}")
    print(f"\n旋转顺序（按得分排序）:")

    for i, rot in enumerate(rotations, 1):
        score_obj = selector._score_rotation(rot, position, [])
        print(f"\n{i}. {rot[0]:.0f}x{rot[1]:.0f}x{rot[2]:.0f}cm")
        print(f"   总得分: {score_obj.total_score:.3f}")
        print(f"   - 底面积: {score_obj.base_area_score:.3f}")
        print(f"   - 空间拼合: {score_obj.spatial_fit_score:.3f}")
        print(f"   - 高度利用: {score_obj.height_util_score:.3f}")
        print(f"   - 稳定性: {score_obj.stability_score:.3f}")

    print(f"\n[OK] 智能旋转选择器测试完成")
