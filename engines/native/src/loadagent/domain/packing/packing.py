"""
LoadAgent 装箱算法模块
======================
支持两种策略：
- "bldf":  Bottom-Left-Deep-Fill 搜索式（新算法，更高利用率）
- "shelf": 三层贪心货架式（原有算法，快速但利用率低）

参考 agent system-集成.py 的 BinPacking3D 实现。
"""

import pandas as pd
import math
from pathlib import Path

from src.loadagent.domain.packing.collision import aabb_overlap
from src.loadagent.domain.packing.input_validation import parse_bool


# ============================================================
# 未装原因枚举
# ============================================================
class UnplacedReason:
    OVERSIZE = "OVERSIZE"
    OVERWEIGHT = "OVERWEIGHT"
    COLLISION = "COLLISION"
    RULE_CONFLICT = "RULE_CONFLICT"
    CAPACITY_INSUFFICIENT = "CAPACITY_INSUFFICIENT"


REASON_CN = {
    UnplacedReason.OVERSIZE: "超尺寸",
    UnplacedReason.OVERWEIGHT: "超重",
    UnplacedReason.COLLISION: "空间碰撞",
    UnplacedReason.RULE_CONFLICT: "规则冲突",
    UnplacedReason.CAPACITY_INSUFFICIENT: "容量不足",
}

REASON_SUGGESTION = {
    UnplacedReason.OVERSIZE: "货物尺寸超过车厢限制，建议换用更大车型或拆分货物",
    UnplacedReason.OVERWEIGHT: "装入后总重超过车辆限载，建议减少货量或换用更大吨位车型",
    UnplacedReason.COLLISION: "与已放置货物空间重叠，建议调整装车顺序或扩大车型",
    UnplacedReason.RULE_CONFLICT: "违反安全约束（如压易碎品/不可堆叠），建议调整排序策略重试",
    UnplacedReason.CAPACITY_INSUFFICIENT: "剩余空间不足以放入此货物，建议换用更大车型或分批运输",
}


def classify_unplaced_reason(reason_text: str) -> str:
    """将未装原因文本分类为标准类别。

    识别来源：
    1. 中文描述（如"超尺寸"、"超重"）
    2. 英文代码（BlockSpace 算法生成的原因码）
    3. 混合描述（如"超重: 已装XXkg + YYkg > 限载ZZkg"）
    """
    if not reason_text:
        return UnplacedReason.CAPACITY_INSUFFICIENT
    r = reason_text.lower()

    # 超尺寸：货物尺寸超过车厢限制
    if any(
        kw in r
        for kw in [
            "超尺寸",
            "oversize",
            "dimension_impossible",
            "no_single_space_fit",
            "尺寸超",
            "过大",
        ]
    ):
        return UnplacedReason.OVERSIZE

    # 超重：装入后总重超过车辆限载
    if any(
        kw in r for kw in ["超重", "overweight", "weight_limit", "weight_reject", "限载", "过重"]
    ):
        return UnplacedReason.OVERWEIGHT

    # 碰撞/空间冲突
    if any(
        kw in r
        for kw in ["碰撞", "冲突", "collision", "overlap", "exhausted_collision", "空间重叠"]
    ):
        return UnplacedReason.COLLISION

    # 规则冲突：不可堆叠、易碎品保护、卸货顺序等
    if any(
        kw in r
        for kw in [
            "不可堆叠",
            "易碎",
            "fragile",
            "protected",
            "floor_only",
            "support_reject",
            "unload_block",
            "r006",
            "卸货",
            "堆叠",
        ]
    ):
        return UnplacedReason.RULE_CONFLICT

    # 容量不足：剩余空间不足
    if any(
        kw in r
        for kw in [
            "容量不足",
            "insufficient",
            "空间不足",
            "algorithm_not_solved",
            "candidate_exhausted",
            "budget_exhausted",
            "invalid_dimensions",
        ]
    ):
        return UnplacedReason.CAPACITY_INSUFFICIENT

    # 默认：容量不足
    return UnplacedReason.CAPACITY_INSUFFICIENT


# ============================================================
# AABB 碰撞检测（内联，避免循环依赖）
# ============================================================
def _boxes_collide_inline(x, y, z, dims, placed_raw):
    for px, py, pz, pd in placed_raw:
        if (
            aabb_overlap(x, x + dims[0], px, px + pd[0])
            and aabb_overlap(y, y + dims[1], py, py + pd[1])
            and aabb_overlap(z, z + dims[2], pz, pz + pd[2])
        ):
            return True
    return False


def _would_stack_on_protected(x, y, z, dims, prot):
    for px, py, pz, pd in prot:
        if (
            aabb_overlap(x, x + dims[0], px, px + pd[0])
            and aabb_overlap(y, y + dims[1], py, py + pd[1])
            and z >= pz + pd[2] - 0.1
        ):
            return True
    return False


def _support_ratio(x, y, z, dims, placed_raw) -> float:
    """计算当前底面的几何支撑率；已放置箱体互不重叠，交叠面积可直接求和。"""
    if z <= 1e-9:
        return 1.0
    area = float(dims[0]) * float(dims[1])
    if area <= 0:
        return 0.0
    supported = 0.0
    for px, py, pz, pd in placed_raw:
        if abs((pz + pd[2]) - z) > 1e-6:
            continue
        overlap_x = max(0.0, min(x + dims[0], px + pd[0]) - max(x, px))
        overlap_y = max(0.0, min(y + dims[1], py + pd[1]) - max(y, py))
        supported += overlap_x * overlap_y
    return min(1.0, supported / area)


def _load_bearing_adequate(cargo_row) -> bool:
    value = cargo_row.get("load_bearing_status", None)
    if value is None or pd.isna(value):
        return True
    return str(value).strip().lower() in {
        "adequate",
        "yes",
        "true",
        "1",
        "ok",
        "sufficient",
        "合格",
        "充足",
    }


# ============================================================
# 尺寸映射
# ============================================================
def _get_dims(cargo_row, orientation: int) -> dict:
    L = cargo_row.get("length_cm", 0)
    W = cargo_row.get("width_cm", 0)
    H = cargo_row.get("height_cm", 0)
    mapping = {
        0: {"dim_x": L, "dim_y": W, "dim_z": H},
        1: {"dim_x": W, "dim_y": L, "dim_z": H},
        2: {"dim_x": L, "dim_y": H, "dim_z": W},
        3: {"dim_x": H, "dim_y": L, "dim_z": W},
        4: {"dim_x": W, "dim_y": H, "dim_z": L},
        5: {"dim_x": H, "dim_y": W, "dim_z": L},
    }
    return mapping.get(orientation, mapping[0])


def _get_all_orientations(cargo_row):
    """获取所有可能的6方向旋转，按底面积降序排列"""
    L = cargo_row.get("length_cm", 0)
    W = cargo_row.get("width_cm", 0)
    H = cargo_row.get("height_cm", 0)
    if not L or not W or not H:
        return [{"dim_x": L, "dim_y": W, "dim_z": H, "orient": 0}]
    can_rotate = parse_bool(cargo_row.get("can_rotate", "yes"), default=True)
    if not can_rotate:
        return [{"dim_x": L, "dim_y": W, "dim_z": H, "orient": 0}]
    # 6种方向
    cands = [
        (L, W, H, 0),
        (W, L, H, 1),
        (L, H, W, 2),
        (H, L, W, 3),
        (W, H, L, 4),
        (H, W, L, 5),
    ]
    # 去重 + 按底面积降序
    seen = set()
    unique = []
    for dx, dy, dz, o in cands:
        key = (dx, dy, dz)
        if key not in seen:
            seen.add(key)
            unique.append((dx, dy, dz, o))
    unique.sort(key=lambda t: t[0] * t[1], reverse=True)
    return [{"dim_x": dx, "dim_y": dy, "dim_z": dz, "orient": o} for dx, dy, dz, o in unique]


# ============================================================
# 策略一：ShelfCursor（保留原有算法）
# ============================================================
class ShelfCursor:
    def __init__(self, Lv, Wv, Hv):
        self.Lv = Lv
        self.Wv = Wv
        self.Hv = Hv
        self.x = 0.0
        self.y = 0.0
        self.z = 0.0
        self.row_max_z = 0.0
        self.shelf_max_x = 0.0
        self.last_failure_reason = ""

    def can_place(self, L, W, H):
        saved = (self.x, self.y, self.z, self.row_max_z, self.shelf_max_x)
        self.last_failure_reason = ""
        try:
            for _ in range(100):
                if self.x + L > self.Lv:
                    if self.shelf_max_x + L > self.Lv:
                        self.last_failure_reason = (
                            f"深度不足: 新货架起点={self.shelf_max_x:.0f}, "
                            f"L={L}, 车厢深度={self.Lv}"
                        )
                        return False
                    self.x = self.shelf_max_x
                    self.y = 0.0
                    self.z = 0.0
                    self.row_max_z = 0.0
                    continue
                if self.y + W > self.Wv:
                    self.y = 0.0
                    self.z = self.row_max_z
                    continue
                if self.z + H > self.Hv:
                    if self.shelf_max_x + L > self.Lv:
                        self.last_failure_reason = (
                            f"高度不足且无法新建货架: z={self.z:.0f}, H={H}, 车厢高度={self.Hv}"
                        )
                        return False
                    self.x = self.shelf_max_x
                    self.y = 0.0
                    self.z = 0.0
                    self.row_max_z = 0.0
                    continue
                return True
            self.last_failure_reason = "空间搜索超过100次状态推进"
            return False
        finally:
            self.x, self.y, self.z, self.row_max_z, self.shelf_max_x = saved

    def advance_to_fit(self, L, W, H):
        for _ in range(100):
            if self.x + L > self.Lv:
                if self.shelf_max_x + L > self.Lv:
                    raise RuntimeError(f"shelf_max_x={self.shelf_max_x} L={L} Lv={self.Lv}")
                self.x = self.shelf_max_x
                self.y = 0.0
                self.z = 0.0
                self.row_max_z = 0.0
                continue
            if self.y + W > self.Wv:
                self.y = 0.0
                self.z = self.row_max_z
                continue
            if self.z + H > self.Hv:
                if self.shelf_max_x + L > self.Lv:
                    raise RuntimeError(f"shelf_max_x={self.shelf_max_x}")
                self.x = self.shelf_max_x
                self.y = 0.0
                self.z = 0.0
                self.row_max_z = 0.0
                continue
            break

    def commit(self, L, W, H):
        self.y += W
        self.row_max_z = max(self.row_max_z, self.z + H)
        self.shelf_max_x = max(self.shelf_max_x, self.x + L)


# ============================================================
# 策略二：BLDF 搜索式装箱（新算法）
# ============================================================
class BLDFPacker:
    """Bottom-Left-Deep-Fill 三维装箱搜索器"""

    def __init__(self, Lv, Wv, Hv, max_weight, step=10.0):
        self.Lv = Lv
        self.Wv = Wv
        self.Hv = Hv
        self.max_weight = max_weight
        self.step = step
        self.placed_raw = []  # [(x,y,z, (dx,dy,dz)), ...]
        self.protected = []  # 易碎/不可堆叠
        self.current_weight = 0.0
        self.load_seq = 0
        self.failure_reasons = set()

    def _can_place(self, x, y, z, dx, dy, dz, cargo_w):
        # 快速边界检查（短路）
        if x + dx > self.Lv:
            self.failure_reasons.add("vehicle_dimension")
            return False
        if y + dy > self.Wv:
            self.failure_reasons.add("vehicle_dimension")
            return False
        if z + dz > self.Hv:
            self.failure_reasons.add("vehicle_dimension")
            return False
        if self.current_weight + cargo_w > self.max_weight:
            self.failure_reasons.add("vehicle_weight")
            return False
        # 碰撞检测：从最后放的开始检查（更新近的货物更可能冲突）
        for i in range(len(self.placed_raw) - 1, -1, -1):
            px, py, pz, pd = self.placed_raw[i]
            if x + dx <= px + 0.01 or px + pd[0] <= x + 0.01:
                continue
            if y + dy <= py + 0.01 or py + pd[1] <= y + 0.01:
                continue
            if z + dz <= pz + 0.01 or pz + pd[2] <= z + 0.01:
                continue
            self.failure_reasons.add("collision")
            return False
        if _would_stack_on_protected(x, y, z, (dx, dy, dz), self.protected):
            self.failure_reasons.add("protected_top_constraint")
            return False
        if _support_ratio(x, y, z, (dx, dy, dz), self.placed_raw) + 1e-9 < 0.80:
            self.failure_reasons.add("insufficient_support")
            return False
        return True

    def _z_candidates(self):
        levels = {0.0}
        for _, _, pz, pd in self.placed_raw:
            levels.add(round(pz + pd[2], 1))
        return sorted(levels)

    def try_place(self, cargo_row, orientations=None):
        self.failure_reasons.clear()
        if orientations is None:
            orientations = _get_all_orientations(cargo_row)
        cargo_w = cargo_row.get("weight_kg", 0)

        best = None  # (x, y, z, dx, dy, dz, orient)
        best_z = float("inf")

        for o in orientations:
            dx, dy, dz = o["dim_x"], o["dim_y"], o["dim_z"]
            if dx <= 0 or dy <= 0 or dz <= 0:
                continue
            if dx > self.Lv or dy > self.Wv or dz > self.Hv:
                continue

            for z in self._z_candidates():
                if z + dz > self.Hv:
                    continue
                if z > best_z:
                    continue

                y = 0.0
                while y + dy <= self.Wv + 0.01:
                    if z > best_z:
                        break
                    x = 0.0
                    while x + dx <= self.Lv + 0.01:
                        if self._can_place(x, y, z, dx, dy, dz, cargo_w):
                            if z < best_z:
                                best_z = z
                                best = (x, y, z, dx, dy, dz, o["orient"])
                            elif z == best_z and (y < best[1] or (y == best[1] and x < best[0])):
                                best = (x, y, z, dx, dy, dz, o["orient"])
                            break  # 找到位置就跳出X循环
                        x += self.step
                    if best and z == best_z and y == best[1]:
                        break
                    y += self.step

        if best is None:
            return None

        x, y, z, dx, dy, dz, orient = best
        self.load_seq += 1

        result = {
            "cargo_id": cargo_row.get("cargo_id", "?"),
            "x": x,
            "y": y,
            "z": z,
            "orientation": orient,
            "load_seq": self.load_seq,
            "dim_x": dx,
            "dim_y": dy,
            "dim_z": dz,
        }
        self.placed_raw.append((x, y, z, (dx, dy, dz)))
        self.current_weight += cargo_w

        fragile = parse_bool(cargo_row.get("fragile", "no"))
        can_stack = parse_bool(cargo_row.get("can_stack", "yes"), default=True)
        if fragile or not can_stack or not _load_bearing_adequate(cargo_row):
            self.protected.append((x, y, z, (dx, dy, dz)))
        return result


# ============================================================
# 主装箱函数
# ============================================================
def pack_cargo(cargo_df, vehicle_row, strategy="bldf", bldf_step=10.0):
    Lv = vehicle_row["inner_length_cm"]
    Wv = vehicle_row["inner_width_cm"]
    Hv = vehicle_row["inner_height_cm"]
    max_w = vehicle_row["max_weight_kg"]
    vid = vehicle_row.get("vehicle_id", "V000")

    if strategy == "shelf":
        return _pack_shelf(cargo_df, Lv, Wv, Hv, max_w, vid)
    else:
        return _pack_bldf(cargo_df, Lv, Wv, Hv, max_w, vid, bldf_step)


def _pack_bldf(cargo_df, Lv, Wv, Hv, max_w, vid, step=10.0):
    packer = BLDFPacker(Lv, Wv, Hv, max_w, step)
    placed = []
    unplaced = []

    # 预计算所有货物的旋转方向（避免每个货物在 try_place 内重复计算）
    orient_cache = {}
    for _, cargo in cargo_df.iterrows():
        orient_cache[cargo["cargo_id"]] = _get_all_orientations(cargo)

    for _, cargo in cargo_df.iterrows():
        cid = cargo["cargo_id"]
        w = cargo.get("weight_kg", 0)

        # 预检：超重
        if packer.current_weight + w > max_w:
            unplaced.append(
                {
                    "cargo_id": cid,
                    "unplaced_reason": f"超重: 已装{packer.current_weight}kg + {w}kg > 限载{max_w}kg",
                    "reason_code": UnplacedReason.OVERWEIGHT,
                }
            )
            continue

        result = packer.try_place(cargo, orientations=orient_cache.get(cid))
        if result:
            result["vehicle_id"] = vid
            placed.append(result)
        else:
            # 确定失败原因
            L = cargo.get("length_cm", 0)
            W = cargo.get("width_cm", 0)
            H = cargo.get("height_cm", 0)
            allowed_orientations = orient_cache.get(cid, [])
            fits_allowed_orientation = any(
                orientation["dim_x"] <= Lv
                and orientation["dim_y"] <= Wv
                and orientation["dim_z"] <= Hv
                for orientation in allowed_orientations
            )
            if not fits_allowed_orientation:
                code = UnplacedReason.OVERSIZE
                reason = f"超尺寸: 允许的方向均无法放入{Lv}x{Wv}x{Hv}cm车厢"
            elif "protected_top_constraint" in packer.failure_reasons:
                code = UnplacedReason.RULE_CONFLICT
                reason = "不可堆叠约束: 可用位置位于易碎或不可堆叠货物上方"
            elif "insufficient_support" in packer.failure_reasons:
                code = UnplacedReason.RULE_CONFLICT
                reason = "支撑面积不足: 离地候选位置的几何支撑率低于80%"
            else:
                code = UnplacedReason.CAPACITY_INSUFFICIENT
                reason = f"容量不足: 剩余空间无法容纳{L}x{W}x{H}cm"
            unplaced.append(
                {
                    "cargo_id": cid,
                    "unplaced_reason": reason,
                    "reason_code": code,
                }
            )

    # 构建结果 DataFrame
    if placed:
        result_df = pd.DataFrame(
            placed,
            columns=[
                "vehicle_id",
                "cargo_id",
                "x",
                "y",
                "z",
                "orientation",
                "load_seq",
                "dim_x",
                "dim_y",
                "dim_z",
            ],
        )
    else:
        result_df = pd.DataFrame(
            columns=[
                "vehicle_id",
                "cargo_id",
                "x",
                "y",
                "z",
                "orientation",
                "load_seq",
                "dim_x",
                "dim_y",
                "dim_z",
            ]
        )
    if unplaced:
        unplaced_df = pd.DataFrame(
            unplaced,
            columns=[
                "cargo_id",
                "unplaced_reason",
                "reason_code",
            ],
        )
    else:
        unplaced_df = pd.DataFrame(columns=["cargo_id", "unplaced_reason", "reason_code"])
    return result_df, unplaced_df


def _pack_shelf(cargo_df, Lv, Wv, Hv, max_w, vid):
    cursor = ShelfCursor(Lv, Wv, Hv)
    total_weight = 0.0
    load_seq_counter = 0
    placed = []
    placed_raw = []
    protected_items = []
    unplaced = []

    for _, cargo in cargo_df.iterrows():
        cid = cargo["cargo_id"]
        w = cargo.get("weight_kg", 0)
        can_rotate = parse_bool(cargo.get("can_rotate", "yes"), default=True)
        fragile = parse_bool(cargo.get("fragile", "no"))
        can_stack = parse_bool(cargo.get("can_stack", "yes"), default=True)
        load_bearing_adequate = _load_bearing_adequate(cargo)
        orientations = [0, 1] if can_rotate else [0]

        if total_weight + w > max_w:
            unplaced.append(
                {
                    "cargo_id": cid,
                    "unplaced_reason": f"超重: 已装{total_weight}kg+{w}kg > {max_w}kg",
                    "reason_code": UnplacedReason.OVERWEIGHT,
                }
            )
            continue

        fail_reasons = []
        placed_this = False

        for orient in orientations:
            dims = _get_dims(cargo, orient)
            L, W, H = dims["dim_x"], dims["dim_y"], dims["dim_z"]

            oversize = []
            if L > Lv:
                oversize.append(f"长{L}cm>{Lv}cm")
            if W > Wv:
                oversize.append(f"宽{W}cm>{Wv}cm")
            if H > Hv:
                oversize.append(f"高{H}cm>{Hv}cm")
            if oversize:
                fail_reasons.append(f"超尺寸({orient}): " + "; ".join(oversize))
                continue

            if not cursor.can_place(L, W, H):
                fail_reasons.append(cursor.last_failure_reason or "当前货架布局无法容纳该货物")
                continue

            cursor.advance_to_fit(L, W, H)

            if _boxes_collide_inline(cursor.x, cursor.y, cursor.z, (L, W, H), placed_raw):
                fail_reasons.append(f"空间冲突({cursor.x:.0f},{cursor.y:.0f},{cursor.z:.0f})")
                continue

            if _would_stack_on_protected(cursor.x, cursor.y, cursor.z, (L, W, H), protected_items):
                fail_reasons.append("不可堆叠约束")
                continue

            if _support_ratio(cursor.x, cursor.y, cursor.z, (L, W, H), placed_raw) + 1e-9 < 0.80:
                fail_reasons.append("支撑面积不足: 离地候选位置的几何支撑率低于80%")
                continue

            load_seq_counter += 1
            placed.append(
                {
                    "vehicle_id": vid,
                    "cargo_id": cid,
                    "x": cursor.x,
                    "y": cursor.y,
                    "z": cursor.z,
                    "orientation": orient,
                    "load_seq": load_seq_counter,
                    "dim_x": L,
                    "dim_y": W,
                    "dim_z": H,
                }
            )
            placed_raw.append((cursor.x, cursor.y, cursor.z, (L, W, H)))
            if fragile or not can_stack or not load_bearing_adequate:
                protected_items.append((cursor.x, cursor.y, cursor.z, (L, W, H)))
            total_weight += w
            cursor.commit(L, W, H)
            placed_this = True
            break

        if not placed_this:
            if fail_reasons:
                r = fail_reasons[0]
                if "超尺寸" in r:
                    code = UnplacedReason.OVERSIZE
                elif "不可堆叠" in r or "支撑面积" in r:
                    code = UnplacedReason.RULE_CONFLICT
                elif "碰撞" in r or "冲突" in r:
                    code = UnplacedReason.COLLISION
                elif "超重" in r:
                    code = UnplacedReason.OVERWEIGHT
                else:
                    code = UnplacedReason.CAPACITY_INSUFFICIENT
            else:
                r = "未知原因"
                code = UnplacedReason.CAPACITY_INSUFFICIENT
            unplaced.append({"cargo_id": cid, "unplaced_reason": r, "reason_code": code})

    result_df = (
        pd.DataFrame(
            placed,
            columns=[
                "vehicle_id",
                "cargo_id",
                "x",
                "y",
                "z",
                "orientation",
                "load_seq",
                "dim_x",
                "dim_y",
                "dim_z",
            ],
        )
        if placed
        else pd.DataFrame(
            columns=[
                "vehicle_id",
                "cargo_id",
                "x",
                "y",
                "z",
                "orientation",
                "load_seq",
                "dim_x",
                "dim_y",
                "dim_z",
            ]
        )
    )
    unplaced_df = (
        pd.DataFrame(
            unplaced,
            columns=[
                "cargo_id",
                "unplaced_reason",
                "reason_code",
            ],
        )
        if unplaced
        else pd.DataFrame(columns=["cargo_id", "unplaced_reason", "reason_code"])
    )
    return result_df, unplaced_df


# ============================================================
# 结果打印
# ============================================================
def print_pack_result(result_df, unplaced_df, vehicle_row):
    Lv = vehicle_row["inner_length_cm"]
    Wv = vehicle_row["inner_width_cm"]
    Hv = vehicle_row["inner_height_cm"]

    print(f"\n{'=' * 60}")
    print(f"  装箱结果 — 车辆 {vehicle_row.get('vehicle_id', '?')} ({Lv}x{Wv}x{Hv}cm)")
    print(f"{'=' * 60}")

    if len(result_df) > 0:
        vol_used = sum(r["dim_x"] * r["dim_y"] * r["dim_z"] for _, r in result_df.iterrows())
        vol_total = Lv * Wv * Hv
        count = len(result_df)
        print(f"  已装：{count} 件")
        print(
            f"  体积利用率：{vol_used / vol_total * 100:.1f}%  ({vol_used / 1e6:.2f}/{vol_total / 1e6:.2f} m3)"
        )

        print(f"\n  {'货物':<6} {'x':<8} {'y':<8} {'z':<8} {'方向':<6} {'装车序':<6} {'占用(cm)'}")
        print(f"  {'-' * 55}")
        for _, r in result_df.iterrows():
            orient_label = f"旋转{r['orientation']}" if r["orientation"] != 0 else "默认"
            print(
                f"  {r['cargo_id']:<6} {r['x']:<8.0f} {r['y']:<8.0f} {r['z']:<8.0f} "
                f"{orient_label:<6} {r['load_seq']:<6} ({r['dim_x']:.0f}x{r['dim_y']:.0f}x{r['dim_z']:.0f})"
            )

    if len(unplaced_df) > 0:
        print(f"\n  未装：{len(unplaced_df)} 件")
        for _, r in unplaced_df.iterrows():
            print(f"    {r['cargo_id']}: {r['unplaced_reason']}")

    print(f"{'=' * 60}\n")


# ============================================================
# 测试
# ============================================================
if __name__ == "__main__":
    vehicle = {
        "vehicle_id": "V960",
        "inner_length_cm": 960,
        "inner_width_cm": 240,
        "inner_height_cm": 260,
        "max_weight_kg": 18000,
    }

    cargo = pd.DataFrame(
        {
            "cargo_id": ["C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08", "C09", "C10"],
            "length_cm": [80, 70, 90, 60, 100, 75, 85, 65, 95, 55],
            "width_cm": [50, 45, 55, 40, 60, 50, 50, 45, 55, 40],
            "height_cm": [40, 35, 45, 30, 50, 40, 45, 35, 50, 30],
            "weight_kg": [300, 200, 400, 150, 500, 250, 350, 180, 80, 120],
            "fragile": ["no", "yes", "no", "no", "no", "yes", "no", "no", "yes", "yes"],
            "can_rotate": ["yes", "yes", "yes", "yes", "yes", "yes", "yes", "yes", "yes", "yes"],
        }
    )

    import sys, os

    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from src.loadagent.domain.packing.sorting import sort_cargo

    sorted_cargo = sort_cargo(cargo, "default")

    print("=" * 60)
    print("  BLDF 算法 vs Shelf 算法 对比测试")
    print("=" * 60)

    print("\n--- BLDF 算法 ---")
    r1, u1 = pack_cargo(sorted_cargo, vehicle, strategy="bldf")
    print_pack_result(r1, u1, vehicle)

    print("\n--- Shelf 算法 ---")
    r2, u2 = pack_cargo(sorted_cargo, vehicle, strategy="shelf")
    print_pack_result(r2, u2, vehicle)
