# -*- coding: utf-8 -*-
"""
空腔填充器 (Void Filler)
========================
为识别出的空腔匹配最合适的货物并放置

核心策略:
1. 尺寸匹配: 货物尺寸需要适配空腔尺寸
2. 重量平衡: 考虑车辆重心分布
3. 目的地匹配: 优先填充相近目的地的货物
4. 安全性: 确保满足所有安全规则

评分函数:
score = 0.4 * size_fit_score + 0.3 * weight_balance_score + 0.3 * destination_score
"""

from typing import List, Tuple, Optional
from dataclasses import dataclass
import math


@dataclass
class FillingCandidate:
    """填充候选"""
    item_id: str
    void_index: int
    rotation: Tuple[float, float, float]  # (length, width, height)
    position: Tuple[float, float, float]  # (x, y, z)
    score: float

    def __repr__(self):
        return (f"Candidate(item={self.item_id}, void={self.void_index}, "
                f"score={self.score:.2f}, pos=({self.position[0]:.1f},"
                f"{self.position[1]:.1f},{self.position[2]:.1f}))")


class VoidFiller:
    """
    空腔填充器

    工作流程:
    1. 遍历所有空腔(按体积降序)
    2. 对每个空腔,从剩余货物中寻找最佳匹配
    3. 考虑货物的所有可行旋转
    4. 计算匹配得分(尺寸+重量+目的地)
    5. 选择得分最高的货物放置
    """

    def __init__(self, vehicle_length: float, vehicle_center_x: float = None):
        """
        Args:
            vehicle_length: 车厢长度(cm)
            vehicle_center_x: 车厢中心x坐标(cm),用于重量平衡计算
        """
        self.vehicle_length = vehicle_length
        self.vehicle_center_x = vehicle_center_x or (vehicle_length / 2.0)

    def fill_voids(self, voids: List, remaining_items: List,
                  current_weight_distribution: dict = None,
                  max_candidates_per_void: int = 5) -> List[FillingCandidate]:  # 🆕 新增参数
        """
        为空腔填充货物

        Args:
            voids: 空腔列表
            remaining_items: 剩余待装载货物
            current_weight_distribution: 当前重量分布 {"front": kg, "rear": kg}
            max_candidates_per_void: 每个空腔尝试的最大货物数（默认5个）

        Returns:
            填充候选列表
        """
        if not voids or not remaining_items:
            return []

        candidates = []

        # 遍历每个空腔
        for void_idx, void in enumerate(voids):
            # 🆕 为该空腔找到前N个最佳匹配货物（而不是只有1个）
            top_matches = self._find_top_n_matches(
                void,
                void_idx,
                remaining_items,
                current_weight_distribution,
                n=max_candidates_per_void
            )

            candidates.extend(top_matches)

        # 按得分降序排序
        candidates.sort(key=lambda c: c.score, reverse=True)

        return candidates

    def _find_top_n_matches(self, void, void_idx: int, items: List,
                           weight_dist: dict = None, n: int = 5) -> List[FillingCandidate]:
        """
        🆕 为单个空腔找到前N个最佳匹配货物

        Args:
            void: Void对象
            void_idx: 空腔索引
            items: 候选货物列表
            weight_dist: 当前重量分布
            n: 返回前N个候选（默认5个）

        Returns:
            前N个最佳FillingCandidate列表
        """
        all_candidates = []

        for item in items:
            # 尝试该货物的所有旋转
            rotations = self._get_rotations(item)

            for rotation in rotations:
                l, w, h = rotation

                # 尺寸检查
                if l > void.length or w > void.width or h > void.height:
                    continue

                # 计算匹配得分
                score = self._calculate_match_score(
                    item, rotation, void, weight_dist
                )

                all_candidates.append(FillingCandidate(
                    item_id=item.id,
                    void_index=void_idx,
                    rotation=rotation,
                    position=(void.x, void.y, void.z),
                    score=score
                ))

        # 按得分降序排序，返回前N个
        all_candidates.sort(key=lambda c: c.score, reverse=True)
        return all_candidates[:n]

    def _find_best_match(self, void, void_idx: int, items: List,
                        weight_dist: dict = None) -> Optional[FillingCandidate]:
        """
        为单个空腔找到最佳匹配货物

        Args:
            void: Void对象
            void_idx: 空腔索引
            items: 候选货物列表
            weight_dist: 当前重量分布

        Returns:
            最佳FillingCandidate或None
        """
        best_candidate = None
        best_score = -1.0

        for item in items:
            # 尝试该货物的所有旋转
            rotations = self._get_rotations(item)

            for rotation in rotations:
                l, w, h = rotation

                # 尺寸检查
                if l > void.length or w > void.width or h > void.height:
                    continue

                # 计算匹配得分
                score = self._calculate_match_score(
                    item, rotation, void, weight_dist
                )

                if score > best_score:
                    best_score = score
                    best_candidate = FillingCandidate(
                        item_id=item.id,
                        void_index=void_idx,
                        rotation=rotation,
                        position=(void.x, void.y, void.z),
                        score=score
                    )

        return best_candidate

    def _get_rotations(self, item) -> List[Tuple[float, float, float]]:
        """
        获取货物的所有可行旋转

        Args:
            item: CargoItem对象

        Returns:
            [(length, width, height), ...]
        """
        l, w, h = item.length, item.width, item.height

        if not item.is_rotatable:
            return [(l, w, h)]

        # 生成所有6种旋转(3个轴的排列)
        all_rotations = [
            (l, w, h),
            (l, h, w),
            (w, l, h),
            (w, h, l),
            (h, l, w),
            (h, w, l),
        ]

        # 去重(避免正方体/长方体的重复旋转)
        unique = []
        seen = set()
        for rot in all_rotations:
            key = tuple(sorted(rot))
            if key not in seen:
                seen.add(key)
                unique.append(rot)

        # 按底面积降序排序(大底面积优先)
        unique.sort(key=lambda r: r[0] * r[1], reverse=True)

        return unique

    def _calculate_match_score(self, item, rotation: Tuple[float, float, float],
                               void, weight_dist: dict = None) -> float:
        """
        计算货物与空腔的匹配得分

        得分组成:
        - 40%: 尺寸适配度 (体积利用率)
        - 30%: 重量平衡度 (前后轴均衡)
        - 30%: 目的地匹配度 (同层相近目的地)

        Args:
            item: 货物对象
            rotation: 旋转后尺寸 (l, w, h)
            void: 空腔对象
            weight_dist: 当前重量分布

        Returns:
            得分 [0.0, 1.0]
        """
        l, w, h = rotation

        # 1. 尺寸适配度 (0-1)
        item_volume = l * w * h
        void_volume = void.volume
        size_fit = item_volume / void_volume if void_volume > 0 else 0.0
        size_fit = min(size_fit, 1.0)  # 限制在[0, 1]

        # 2. 重量平衡度 (0-1)
        weight_balance = self._calculate_weight_balance_score(
            item, void, weight_dist
        )

        # 3. 目的地匹配度 (0-1)
        # 简化版: 假设同一层的货物目的地相近
        # TODO: 可以根据实际目的地序号计算
        destination_score = 0.5  # 默认中等得分

        # 综合得分
        score = (
            0.4 * size_fit +
            0.3 * weight_balance +
            0.3 * destination_score
        )

        return score

    def _calculate_weight_balance_score(self, item, void,
                                        weight_dist: dict = None) -> float:
        """
        计算重量平衡得分

        理想的前后轴重量比例: 40:60 ~ 45:55
        将货物放置在void位置后,计算对前后轴比例的影响

        Args:
            item: 货物对象
            void: 空腔对象
            weight_dist: 当前重量分布 {"front": kg, "rear": kg}

        Returns:
            平衡得分 [0.0, 1.0]
        """
        if weight_dist is None:
            return 0.5  # 无重量信息时返回中性得分

        # 计算货物中心位置
        item_center_x = void.x + void.length / 2.0

        # 判断货物在前半部分还是后半部分
        front_weight = weight_dist.get("front", 0)
        rear_weight = weight_dist.get("rear", 0)
        total_weight = front_weight + rear_weight

        if total_weight < 1e-6:
            return 1.0  # 空车,任何位置都可以

        # 当前前轴比例
        current_front_ratio = front_weight / total_weight

        # 模拟放置后的前轴比例
        if item_center_x < self.vehicle_center_x:
            # 货物在前半部分
            new_front_weight = front_weight + item.weight
            new_rear_weight = rear_weight
        else:
            # 货物在后半部分
            new_front_weight = front_weight
            new_rear_weight = rear_weight + item.weight

        new_total = new_front_weight + new_rear_weight
        new_front_ratio = new_front_weight / new_total

        # 理想前轴比例: 0.42 (42%)
        ideal_ratio = 0.42

        # 计算偏离度
        current_deviation = abs(current_front_ratio - ideal_ratio)
        new_deviation = abs(new_front_ratio - ideal_ratio)

        # 如果新的偏离度更小,得分更高
        if new_deviation < current_deviation:
            score = 1.0 - new_deviation  # 改善了平衡
        else:
            score = 0.5 - (new_deviation - current_deviation)  # 恶化了平衡

        return max(0.0, min(score, 1.0))  # 限制在[0, 1]


# ============================================================
# 测试代码
# ============================================================

if __name__ == "__main__":
    import sys
    from pathlib import Path
    PROJECT_ROOT = Path(__file__).resolve().parents[3]
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

    from src.models import CargoItem
    from src.void_detector import Void

    print("空腔填充器测试\n")

    # 创建测试空腔
    voids = [
        Void(x=500, y=0, z=0, length=400, width=200, height=260,
             volume=400*200*260, grid_cells=100),
        Void(x=0, y=200, z=0, length=500, width=40, height=260,
             volume=500*40*260, grid_cells=50),
    ]

    print(f"测试空腔数量: {len(voids)}")
    for i, void in enumerate(voids, 1):
        print(f"  {i}. 尺寸: {void.length:.0f}x{void.width:.0f}x{void.height:.0f}cm, "
              f"体积: {void.volume/1e6:.2f}m^3")

    # 创建测试货物
    items = [
        CargoItem(id="T001", name="小件1", length=80, width=60, height=50,
                  weight=25, destination="北京", destination_seq=1),
        CargoItem(id="T002", name="小件2", length=100, width=80, height=60,
                  weight=35, destination="天津", destination_seq=2),
        CargoItem(id="T003", name="长条件", length=200, width=30, height=40,
                  weight=20, destination="北京", destination_seq=1),
    ]

    print(f"\n测试货物数量: {len(items)}")
    for i, item in enumerate(items, 1):
        print(f"  {i}. {item.id}: {item.length:.0f}x{item.width:.0f}x{item.height:.0f}cm, "
              f"{item.weight:.0f}kg")

    # 创建填充器
    filler = VoidFiller(vehicle_length=960)

    # 填充空腔
    weight_dist = {"front": 500, "rear": 800}  # 模拟当前重量分布
    candidates = filler.fill_voids(voids, items, weight_dist)

    print(f"\n找到 {len(candidates)} 个填充候选:")
    for i, cand in enumerate(candidates, 1):
        print(f"  {i}. {cand}")

    print("\n[OK] 空腔填充器测试完成")
