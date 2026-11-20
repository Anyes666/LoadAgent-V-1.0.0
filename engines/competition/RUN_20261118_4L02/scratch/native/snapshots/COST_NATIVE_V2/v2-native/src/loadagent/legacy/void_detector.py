# -*- coding: utf-8 -*-
"""
空腔检测器 (Void Detector)
==========================
基于高度图识别车厢内的剩余空腔，为后续填充小件货物提供候选位置

核心思路:
1. 扫描高度图，识别低洼区域
2. 合并相邻的低洼格子形成连续空腔
3. 计算每个空腔的边界框(x, y, z, length, width, height)
4. 按空腔体积降序排序，优先填充大空腔

算法复杂度: O(rows * cols) ≈ O(192 * 48) = O(9216) ≈ 常数级
"""

from typing import List, Tuple, Optional
from dataclasses import dataclass
import math


@dataclass
class Void:
    """空腔数据结构"""
    x: float          # 起始x坐标 (cm)
    y: float          # 起始y坐标 (cm)
    z: float          # 起始z坐标 (cm)
    length: float     # 长度 (cm)
    width: float      # 宽度 (cm)
    height: float     # 可用高度 (cm)
    volume: float     # 体积 (cm³)
    grid_cells: int   # 占据的网格数

    def __repr__(self):
        return (f"Void(pos=({self.x:.1f},{self.y:.1f},{self.z:.1f}), "
                f"size={self.length:.1f}x{self.width:.1f}x{self.height:.1f}, "
                f"vol={self.volume/1e6:.3f}m^3)")


class VoidDetector:
    """
    空腔检测器

    工作原理:
    1. 基于高度图扫描，识别高度相同或相近的连续区域
    2. 使用洪水填充算法(Flood Fill)合并相邻格子
    3. 计算每个空腔的最小边界框
    4. 过滤掉过小的空腔(体积<min_volume)
    """

    def __init__(self, min_void_volume: float = 10000.0):
        """
        Args:
            min_void_volume: 最小空腔体积(cm³)，默认10L
                            小于此体积的空腔将被忽略
        """
        self.min_void_volume = min_void_volume

    def detect_voids(self, height_map, vehicle_height: float,
                    existing_placements: List = None) -> List[Void]:
        """
        检测车厢内的剩余空腔

        Args:
            height_map: HeightMap对象，包含当前装载状态
            vehicle_height: 车厢高度(cm)
            existing_placements: 已放置的货物列表(可选，用于精确计算)

        Returns:
            空腔列表，按体积降序排列
        """
        # 🆕 保存车辆高度供_compute_void_bbox使用
        self.vehicle_height = vehicle_height

        voids = []

        # 步骤1: 扫描高度图，按高度分层
        height_layers = self._group_by_height(height_map)

        # 步骤2: 对每个高度层识别连续空腔
        for base_z, cells in height_layers.items():
            # 计算该层的可用高度
            available_height = vehicle_height - base_z

            if available_height < 20.0:  # 小于20cm高度忽略
                continue

            # 使用洪水填充算法识别连续区域
            regions = self._flood_fill_regions(cells, height_map)

            # 步骤3: 为每个区域计算边界框
            for region_cells in regions:
                void = self._compute_void_bbox(
                    region_cells,
                    base_z,
                    available_height,
                    height_map
                )

                if void and void.volume >= self.min_void_volume:
                    voids.append(void)

        # 步骤4: 按体积降序排序
        voids.sort(key=lambda v: v.volume, reverse=True)

        return voids

    def _group_by_height(self, height_map) -> dict:
        """
        将高度图按高度分层

        Returns:
            {height: [(col, row), ...], ...}
        """
        layers = {}
        resolution = height_map.res

        for col in range(height_map.cols):
            for row in range(height_map.rows):
                h = height_map.grid[col][row]

                # 按5cm精度分组
                h_rounded = round(h / resolution) * resolution

                if h_rounded not in layers:
                    layers[h_rounded] = []

                layers[h_rounded].append((col, row))

        return layers

    def _flood_fill_regions(self, cells: List[Tuple[int, int]],
                           height_map) -> List[List[Tuple[int, int]]]:
        """
        使用洪水填充算法识别连续区域

        Args:
            cells: 候选格子列表 [(col, row), ...]

        Returns:
            区域列表 [[(col, row), ...], ...]
        """
        cell_set = set(cells)
        visited = set()
        regions = []

        for start_cell in cells:
            if start_cell in visited:
                continue

            # 开始洪水填充
            region = []
            queue = [start_cell]
            visited.add(start_cell)

            while queue:
                col, row = queue.pop(0)
                region.append((col, row))

                # 检查4个邻居(上下左右)
                neighbors = [
                    (col - 1, row),
                    (col + 1, row),
                    (col, row - 1),
                    (col, row + 1),
                ]

                for nc, nr in neighbors:
                    if (nc, nr) in cell_set and (nc, nr) not in visited:
                        queue.append((nc, nr))
                        visited.add((nc, nr))

            if len(region) >= 4:  # 至少4个格子才算有效区域
                regions.append(region)

        return regions

    def _compute_void_bbox(self, cells: List[Tuple[int, int]],
                          base_z: float, available_height: float,
                          height_map) -> Optional[Void]:
        """
        计算空腔的最小边界框

        Args:
            cells: 格子列表 [(col, row), ...]
            base_z: 基准高度
            available_height: 可用高度
            height_map: 高度图对象

        Returns:
            Void对象或None
        """
        if not cells:
            return None

        resolution = height_map.res

        # 找到边界
        cols = [c for c, r in cells]
        rows = [r for c, r in cells]

        min_col = min(cols)
        max_col = max(cols)
        min_row = min(rows)
        max_row = max(rows)

        # 转换为实际坐标(cm)
        x = min_col * resolution
        y = min_row * resolution
        z = base_z

        length = (max_col - min_col + 1) * resolution
        width = (max_row - min_row + 1) * resolution

        # 🆕 关键改进: 查询实际地面高度，计算可用高度
        actual_ground = height_map.region_max(min_col, min_row,
                                             max_col - min_col + 1,
                                             max_row - min_row + 1)

        # 计算从实际地面到车顶的可用高度
        usable_height = self.vehicle_height - actual_ground

        # 🆕 过滤可用高度<30cm的空腔（至少要能放30cm高的货物）
        if usable_height < 30.0:
            return None

        # 使用实际可用高度
        height = usable_height

        # 验证尺寸合理性
        if length < 10.0 or width < 10.0:
            return None

        volume = length * width * height

        return Void(
            x=x,
            y=y,
            z=actual_ground,  # 🆕 使用实际地面高度
            length=length,
            width=width,
            height=height,
            volume=volume,
            grid_cells=len(cells)
        )

    def filter_overlapping_voids(self, voids: List[Void]) -> List[Void]:
        """
        过滤重叠的空腔，保留体积最大的

        当两个空腔在3D空间中重叠时，只保留体积较大的那个
        """
        if len(voids) <= 1:
            return voids

        # 按体积降序排序
        sorted_voids = sorted(voids, key=lambda v: v.volume, reverse=True)

        filtered = []
        for void in sorted_voids:
            # 检查是否与已选中的空腔重叠
            overlaps = False
            for selected in filtered:
                if self._voids_overlap(void, selected):
                    overlaps = True
                    break

            if not overlaps:
                filtered.append(void)

        return filtered

    def _voids_overlap(self, v1: Void, v2: Void) -> bool:
        """检查两个空腔是否在3D空间重叠(AABB算法)"""
        # x轴重叠检查
        if v1.x + v1.length <= v2.x or v2.x + v2.length <= v1.x:
            return False

        # y轴重叠检查
        if v1.y + v1.width <= v2.y or v2.y + v2.width <= v1.y:
            return False

        # z轴重叠检查
        if v1.z + v1.height <= v2.z or v2.z + v2.height <= v1.z:
            return False

        return True


# ============================================================
# 测试代码
# ============================================================

if __name__ == "__main__":
    # 简单测试
    import sys
    from pathlib import Path
    PROJECT_ROOT = Path(__file__).resolve().parents[3]
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

    from src.optimizer import HeightMap

    # 创建一个9.6米货车的高度图
    hmap = HeightMap(length=960, width=240, resolution=5.0)

    # 模拟放置一些货物
    # 底部放置一个大货物: 400x200x100
    hmap.set_region(0, 0, 400, 200, 100)

    # 旁边放置一个小货物: 100x200x150
    hmap.set_region(400, 0, 100, 200, 150)

    print("高度图状态:")
    print(f"  分辨率: {hmap.res}cm")
    print(f"  网格: {hmap.cols} x {hmap.rows}")
    print(f"  最大高度: {hmap._max_h}cm")

    # 检测空腔
    detector = VoidDetector(min_void_volume=10000)
    voids = detector.detect_voids(hmap, vehicle_height=260)

    print(f"\n检测到 {len(voids)} 个空腔:")
    for i, void in enumerate(voids, 1):
        print(f"  {i}. {void}")

    # 过滤重叠空腔
    filtered_voids = detector.filter_overlapping_voids(voids)
    print(f"\n过滤后剩余 {len(filtered_voids)} 个空腔:")
    for i, void in enumerate(filtered_voids, 1):
        print(f"  {i}. {void}")
