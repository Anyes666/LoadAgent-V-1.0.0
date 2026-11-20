"""LoadAgent BLDF 3D 装箱求解器
=========================
参考 agent system-集成.py 中的 BinPacking3D，将其工程化落地到现有
pandas + AlgorithmSolver 架构。支持 6 种旋转方向，使用 Bottom-Left-Deep-Fill
启发式算法，作为 LocalSolver 之外的本地算法选项。
"""

from __future__ import annotations

import time
import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

import pandas as pd

from src.loadagent.domain.packing.collision import (
    GEOMETRY_EMISSION_DECIMALS,
    boxes_collide,
)
from src.loadagent.domain.packing.sorting import sort_cargo


# ═══════════════════════════════════════════════════════════
# 1. 内部数据模型（与新版 agent 集成对齐）
# ═══════════════════════════════════════════════════════════
@dataclass
class _CargoItem:
    id: str
    name: str
    length: float
    width: float
    height: float
    weight: float
    category: str
    destination: str
    destination_seq: int
    is_rotatable: bool = True
    is_stackable: bool = True
    priority: int = 2
    load_bearing_adequate: bool = True

    @property
    def volume(self) -> float:
        return self.length * self.width * self.height


@dataclass
class _Placement:
    cargo_id: str
    cargo_name: str
    x: float
    y: float
    z: float
    length: float  # 放置时的长度（X 方向）
    width: float  # 放置时的宽度（Y 方向）
    height: float  # 放置时的高度（Z 方向）
    weight: float
    destination: str
    category: str
    orientation: int = 0  # 0=原始, 1=长宽互换, 2-5=其他旋转
    supports_load: bool = True


# ═══════════════════════════════════════════════════════════
# 2. 6 种旋转方向生成
# ═══════════════════════════════════════════════════════════
def _get_orientations(item: _CargoItem) -> List[Tuple[float, float, float, int]]:
    """
    返回货物可能的 (长, 宽, 高, orientation_code) 列表。
    orientation_code 仅用于记录，实际尺寸由返回三元组决定。
    """
    l, w, h = item.length, item.width, item.height
    candidates = [(l, w, h, 0)]
    if item.is_rotatable:
        # 6 种排列，去重
        seen = {(l, w, h)}
        for dims in [(w, l, h, 1), (l, h, w, 2), (h, l, w, 3), (w, h, l, 4), (h, w, l, 5)]:
            key = (dims[0], dims[1], dims[2])
            if key not in seen:
                seen.add(key)
                candidates.append(dims)
    # 按底面积降序，优先大面朝下
    candidates.sort(key=lambda d: d[0] * d[1], reverse=True)
    return candidates


# ═══════════════════════════════════════════════════════════
# 3. BLDF 装箱算法
# ═══════════════════════════════════════════════════════════
class _BinPacking3D:
    """Bottom-Left-Deep-Fill 三维装箱算法。"""

    # 堆码稳定性约束（与 block_space_packing 对齐，影子测试验证）
    MAX_STACK_ASPECT_RATIO = 3.0  # 单垛高度 / 底面最小宽
    LATERAL_NEIGHBOR_HEIGHT_RATIO = 0.6  # 邻居高度需 >= 堆顶的 60% 才算侧向支撑

    def __init__(self, length: float, width: float, height: float, max_weight: float):
        self.L = length
        self.W = width
        self.H = height
        self.max_weight = max_weight
        self.current_weight = 0.0
        self.placed: List[_Placement] = []
        self.time_budget_exhausted = False

    def _has_lateral_neighbor(self, x, y, z, l, w, h) -> bool:
        """四侧是否有 Z 区间重叠且高度 >= 堆顶*0.6 的相邻货物。"""
        stack_top = z + h
        threshold = stack_top * self.LATERAL_NEIGHBOR_HEIGHT_RATIO
        for p in self.placed:
            if p.z + p.height < threshold:
                continue
            z_overlap = max(0.0, min(stack_top, p.z + p.height) - max(z, p.z))
            if z_overlap <= 0:
                continue
            x_touch = abs(x - (p.x + p.length)) < 0.1 or abs(x + l - p.x) < 0.1
            y_touch = abs(y - (p.y + p.width)) < 0.1 or abs(y + w - p.y) < 0.1
            if x_touch or y_touch:
                oy = max(0.0, min(y + w, p.y + p.width) - max(y, p.y))
                ox = max(0.0, min(x + l, p.x + p.length) - max(x, p.x))
                if (x_touch and oy > 0.1) or (y_touch and ox > 0.1):
                    return True
        return False

    def _lateral_contact_area(self, x, y, z, l, w, h) -> float:
        """候选件四侧与车厢壁/已放置货物的接触面积（cm²）。"""
        contact = 0.0
        if x <= 0.001:
            contact += w * h
        if x + l >= self.L - 0.001:
            contact += w * h
        if y <= 0.001:
            contact += l * h
        if y + w >= self.W - 0.001:
            contact += l * h
        top = z + h
        for p in self.placed:
            z_overlap = max(0.0, min(top, p.z + p.height) - max(z, p.z))
            if z_overlap <= 0:
                continue
            if abs(x - (p.x + p.length)) < 0.1 or abs(x + l - p.x) < 0.1:
                oy = max(0.0, min(y + w, p.y + p.width) - max(y, p.y))
                contact += oy * z_overlap
            if abs(y - (p.y + p.width)) < 0.1 or abs(y + w - p.y) < 0.1:
                ox = max(0.0, min(x + l, p.x + p.length) - max(x, p.x))
                contact += ox * z_overlap
        return contact

    def can_place(self, x, y, z, l, w, h, weight) -> bool:
        """检查是否可放置。"""
        if x < 0 or y < 0 or z < 0:
            return False
        if x + l > self.L or y + w > self.W or z + h > self.H:
            return False
        if self.current_weight + weight > self.max_weight:
            return False
        # 碰撞检测
        pos_a = {"x": x, "y": y, "z": z}
        dims_a = {"dim_x": l, "dim_y": w, "dim_z": h}
        for p in self.placed:
            pos_b = {"x": p.x, "y": p.y, "z": p.z}
            dims_b = {"dim_x": p.length, "dim_y": p.width, "dim_z": p.height}
            if boxes_collide(pos_a, dims_a, pos_b, dims_b):
                return False
        if z > 1e-9:
            support_area = 0.0
            for p in self.placed:
                if not p.supports_load or abs((p.z + p.height) - z) > 1e-6:
                    continue
                overlap_x = max(0.0, min(x + l, p.x + p.length) - max(x, p.x))
                overlap_y = max(0.0, min(y + w, p.y + p.width) - max(y, p.y))
                support_area += overlap_x * overlap_y
            if support_area + 1e-9 < 0.80 * l * w:
                return False
            # 单垛高宽比：非底层、高宽比 > 上限且无侧向邻居 → 拒绝（防孤岛高塔）
            base_min = min(l, w)
            if base_min > 0 and (z + h) / base_min > self.MAX_STACK_ASPECT_RATIO:
                if not self._has_lateral_neighbor(x, y, z, l, w, h):
                    return False
        return True

    def _z_positions(self) -> List[float]:
        """生成候选 Z 位置（从已放置货物顶面）"""
        levels = {0.0}
        for p in self.placed:
            levels.add(p.z + p.height)
        return sorted(levels)

    def try_place(self, item: _CargoItem, deadline: float | None = None) -> Optional[_Placement]:
        """尝试放置单件货物，返回最佳位置（最低 Z 优先）。

        优化说明：使用 10cm 步长（与 packing.py BLDFPacker 对齐），
        相比 5cm 步长可减少约 75% 的扫描次数，装箱质量影响极小。
        """
        orientations = _get_orientations(item)
        best_place = None
        best_z = float("inf")
        best_lateral = -1.0
        step = 10  # 10cm 步长，与 packing.py BLDFPacker 对齐

        for l, w, h, orient_code in orientations:
            if deadline is not None and time.monotonic() >= deadline:
                self.time_budget_exhausted = True
                return None
            # 快速剪枝：任一维度超过车厢直接跳过
            if l > self.L or w > self.W or h > self.H:
                continue
            # 提前计算 X/Y 上限，避免循环内重复计算
            x_limit = int(self.L - l) + 1
            y_limit = int(self.W - w) + 1
            for z in self._z_positions():
                if z + h > self.H or z > best_z:
                    continue
                for y in range(0, y_limit, step):
                    if deadline is not None and time.monotonic() >= deadline:
                        self.time_budget_exhausted = True
                        return None
                    if z > best_z:
                        break
                    for x in range(0, x_limit, step):
                        if self.can_place(float(x), float(y), float(z), l, w, h, item.weight):
                            # 最低 Z 优先；Z 相同时侧向接触面积大者优先（稳定性）
                            lateral = self._lateral_contact_area(
                                float(x), float(y), float(z), l, w, h
                            )
                            if (z, -lateral) < (best_z, -best_lateral):
                                best_z = z
                                best_lateral = lateral
                                best_place = (float(x), float(y), float(z), l, w, h, orient_code)
        if best_place is None:
            return None
        x, y, z, l, w, h, orient_code = best_place
        placement = _Placement(
            cargo_id=item.id,
            cargo_name=item.name,
            x=x,
            y=y,
            z=z,
            length=l,
            width=w,
            height=h,
            weight=item.weight,
            destination=item.destination,
            category=item.category,
            orientation=orient_code,
            supports_load=item.is_stackable and item.load_bearing_adequate,
        )
        self.placed.append(placement)
        self.current_weight += item.weight
        return placement


# ═══════════════════════════════════════════════════════════
# 4. DataFrame 与内部模型转换
# ═══════════════════════════════════════════════════════════
def _cargo_row_to_item(row) -> _CargoItem:
    """将 DataFrame 行转换为内部 CargoItem。"""

    def _bool(v):
        return str(v).strip().lower() in {"yes", "true", "1", "y"}

    raw_load_bearing = row.get("load_bearing_status", None)
    load_bearing_adequate = (
        True
        if raw_load_bearing is None or pd.isna(raw_load_bearing)
        else str(raw_load_bearing).strip().lower()
        in {"adequate", "yes", "true", "1", "ok", "sufficient", "合格", "充足"}
    )

    return _CargoItem(
        id=str(row.get("cargo_id", "")),
        name=str(row.get("cargo_id", "")),
        length=float(row.get("length_cm", 0) or 0),
        width=float(row.get("width_cm", 0) or 0),
        height=float(row.get("height_cm", 0) or 0),
        weight=float(row.get("weight_kg", 0) or 0),
        category=str(row.get("category", "普通货物")),
        destination=str(row.get("destination", "默认")),
        destination_seq=int(row.get("unload_seq", 0) or 0),
        is_rotatable=_bool(row.get("can_rotate", "yes")),
        is_stackable=_bool(row.get("can_stack", "yes")),
        priority=int(row.get("priority", 2) or 2),
        load_bearing_adequate=load_bearing_adequate,
    )


# ═══════════════════════════════════════════════════════════
# 5. BLDF Solver 适配 AlgorithmSolver 接口
# ═══════════════════════════════════════════════════════════
class BLDFSolver:
    """
    Bottom-Left-Deep-Fill 本地求解器。
    与 LocalSolver 输出格式一致，可直接被 AlgorithmAdapter 使用。
    """

    def solve(
        self,
        cargo_df: pd.DataFrame,
        vehicle_row: dict,
        config: dict = None,
    ) -> dict:
        """
        求解单辆车的装箱问题。

        返回
        ----
        dict {
            "status": "ok" | "partial" | "failed",
            "result": [ 装车结果记录 ],
            "unplaced": [ 未装货物记录 ],
            "metrics": {...},
            "message": "",
        }
        每个 result 记录包含：
        vehicle_id, cargo_id, x, y, z, orientation, dim_x, dim_y, dim_z, load_seq
        """
        t0 = time.time()
        config = config or {}
        raw_budget = config.get("time_budget_seconds")
        if raw_budget is not None and (
            isinstance(raw_budget, bool)
            or not isinstance(raw_budget, (int, float))
            or not math.isfinite(float(raw_budget))
            or float(raw_budget) <= 0
        ):
            return {
                "status": "failed",
                "result": [],
                "unplaced": [],
                "metrics": {"solver": "bldf_local", "item_count_placed": 0},
                "message": "invalid_time_budget",
                "time_budget_exhausted": False,
            }
        deadline = None if raw_budget is None else time.monotonic() + float(raw_budget)

        # 先排序（默认使用 conflict_priority，可配置）
        sort_strategy = config.get("sorting_strategy", "conflict_priority")
        try:
            sorted_df = sort_cargo(cargo_df, strategy=sort_strategy, vehicle_row=vehicle_row)
        except ValueError:
            sorted_df = sort_cargo(cargo_df, strategy="default", vehicle_row=vehicle_row)

        # 转换车辆参数
        Lv = float(vehicle_row.get("inner_length_cm", 1))
        Wv = float(vehicle_row.get("inner_width_cm", 1))
        Hv = float(vehicle_row.get("inner_height_cm", 1))
        max_weight = float(vehicle_row.get("max_weight_kg", 999999))
        vid = str(vehicle_row.get("vehicle_id", "V000"))

        bin_packer = _BinPacking3D(Lv, Wv, Hv, max_weight)
        items = [_cargo_row_to_item(row) for _, row in sorted_df.iterrows()]

        placed = []
        unplaced = []
        timed_out_ids: set[str] = set()
        time_budget_exhausted = False
        for item_index, item in enumerate(items):
            if deadline is not None and time.monotonic() >= deadline:
                time_budget_exhausted = True
                pending = items[item_index:]
                unplaced.extend(pending)
                timed_out_ids.update(pending_item.id for pending_item in pending)
                break
            placement = bin_packer.try_place(item, deadline=deadline)
            if bin_packer.time_budget_exhausted:
                time_budget_exhausted = True
                pending = items[item_index:]
                unplaced.extend(pending)
                timed_out_ids.update(pending_item.id for pending_item in pending)
                break
            if placement:
                placed.append(placement)
            else:
                unplaced.append(item)

        # 转换为标准结果记录
        result_records = []
        for i, p in enumerate(placed, start=1):
            result_records.append(
                {
                    "vehicle_id": vid,
                    "cargo_id": p.cargo_id,
                    "x": round(p.x, GEOMETRY_EMISSION_DECIMALS),
                    "y": round(p.y, GEOMETRY_EMISSION_DECIMALS),
                    "z": round(p.z, GEOMETRY_EMISSION_DECIMALS),
                    "orientation": p.orientation,
                    "dim_x": p.length,
                    "dim_y": p.width,
                    "dim_z": p.height,
                    "load_seq": i,
                }
            )

        unplaced_records = [
            {
                "cargo_id": u.id,
                "unplaced_reason": (
                    "time_budget_exhausted" if u.id in timed_out_ids else "空间或重量限制无法放置"
                ),
            }
            for u in unplaced
        ]

        vol_total = Lv * Wv * Hv
        vol_used = sum(p.length * p.width * p.height for p in placed)
        vol_util = round(vol_used / vol_total, 4) if vol_total > 0 else 0.0

        elapsed_ms = round((time.time() - t0) * 1000)
        response = {
            "status": "partial" if time_budget_exhausted or unplaced_records else "ok",
            "result": result_records,
            "unplaced": unplaced_records,
            "metrics": {
                "volume_utilization": vol_util,
                "item_count_placed": len(placed),
                "item_count_total": len(placed) + len(unplaced),
                "elapsed_ms": elapsed_ms,
                "solver": "bldf_local",
            },
            "message": "",
        }
        if time_budget_exhausted:
            response["metrics"]["time_budget_exhausted"] = True
            response.update(
                {
                    "warnings": ["time_budget_exhausted"],
                    "time_budget_exhausted": True,
                    "result_is_incumbent": False,
                    "completed_post_check": False,
                    "safe_incumbent_found": False,
                    "unchecked_incumbents_returned": 0,
                }
            )
        return response


# ═══════════════════════════════════════════════════════════
# 6. 自测
# ═══════════════════════════════════════════════════════════
if __name__ == "__main__":
    import sys

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, r"d:\AAAAA_Training Program\Agent system")

    print("=" * 60)
    print("  BLDFSolver 自测")
    print("=" * 60)

    cargo = pd.DataFrame(
        {
            "cargo_id": ["T01", "T02", "T03", "T04"],
            "length_cm": [80, 70, 60, 50],
            "width_cm": [50, 45, 40, 35],
            "height_cm": [40, 35, 30, 25],
            "weight_kg": [300, 200, 150, 100],
            "fragile": ["no", "yes", "no", "no"],
            "can_rotate": ["yes", "yes", "yes", "yes"],
            "can_stack": ["yes", "no", "yes", "yes"],
            "unload_seq": [1, 1, 1, 1],
        }
    )
    vehicle = {
        "vehicle_id": "V960",
        "inner_length_cm": 960,
        "inner_width_cm": 240,
        "inner_height_cm": 250,
        "max_weight_kg": 14000,
    }

    solver = BLDFSolver()
    r = solver.solve(cargo, vehicle)
    print(f"status={r['status']}")
    print(f"placed={r['metrics']['item_count_placed']} / {r['metrics']['item_count_total']}")
    print(f"volume_util={r['metrics']['volume_utilization']:.4f}")
    print(f"elapsed={r['metrics']['elapsed_ms']}ms")
    for rec in r["result"]:
        print(
            f"  {rec['cargo_id']}: x={rec['x']} y={rec['y']} z={rec['z']} "
            f"dim={rec['dim_x']}x{rec['dim_y']}x{rec['dim_z']} orient={rec['orientation']}"
        )
