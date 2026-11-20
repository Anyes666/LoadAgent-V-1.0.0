"""
LoadAgent 规则引擎
==================
每条规则一个独立函数，统一接口。

**输入输出契约（替换此模块时须保持一致）：**

输入三个 DataFrame：
  cargo_df   — 货物表（列：cargo_id, length_cm, width_cm, height_cm,
               weight_kg, fragile, can_rotate, can_stack, unload_seq）
  vehicle_df — 车辆表（列：vehicle_id, inner_length_cm, inner_width_cm,
               inner_height_cm, max_weight_kg）
  result_df  — 装车结果表（列：vehicle_id, cargo_id, x, y, z,
               orientation, load_seq, dim_x, dim_y, dim_z）

每个规则函数输出 dict：
  {"rule_id": "R001", "status": "pass"|"warn"|"fail"|"info"|"report_only"|"manual_review",
   "violations": [{"vehicle_id":..., "cargo_id":..., "problem":..., "suggestion":...}]}

统一运行入口 run_all_checks(cargo_df, vehicle_df, result_df, enabled=None)
  → 返回 list[dict]，每个元素是上述 dict。

规则编号 & 含义：
  R001 check_overweight    — 车辆超重（hard）
  R002 check_oversize      — 货物超尺寸（hard）
  R003 check_collision     — 空间碰撞，AABB算法（hard）
  R004 check_no_rotate     — 不可倒置（hard）
  R005 check_fragile_stack — 易碎品禁压（hard）
  R006 check_unload_block        — 倒箱风险/后送先装（hard）
  R007 check_heavy_bottom        — 重货底置（info，提示性记录）
  R008 check_center_of_gravity   — 重心约束（warning，翁新月+郑毅）
  R009 check_rehandling_count    — 倒箱次数统计（report_only，翁新月）
  R010 check_full_support        — 完全支撑检查（info，翁新月）
  R011 check_loading_rate_threshold — 装载率门槛（report_only，陈星）
  R012 check_liquid_upright      — 液体货物直立检查（hard，依赖 category 字段）
  R013 check_hazardous_isolation — 危险品隔离检查（hard，依赖 category 字段）
  R014 check_nonstandard_secure  — 非标准货物固定提示（info，依赖 category 或 shape 字段）

说明：若货物数据未提供 category/shape，R012–R014 无法识别对应货物类型，
应视为不适用，不能作为液体、危险品或非标准货物已经通过安全验证的证据。

依赖：仅 pandas + Python 标准库。碰撞检测使用 AABB 算法，不依赖外部库。
"""

from bisect import bisect_left, bisect_right
from decimal import Decimal
import inspect
import math
import weakref

import pandas as pd
from src.loadagent.domain.packing.collision import aabb_overlap, boxes_collide
from src.loadagent.domain.packing.input_validation import parse_bool


def audit_rule_results(results, expected_ids=None):
    """Validate proof coverage, independently of whether the rules passed."""
    expected = set(expected_ids or (f"R{i:03}" for i in range(1, 15)))
    statuses = {"pass", "fail", "warn", "info", "report_only", "manual_review"}
    seen, duplicates, invalid = set(), set(), []
    failures, reviews = [], []
    rows = results if isinstance(results, list) else []
    if not isinstance(results, list):
        invalid.append("result_list_required")
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            invalid.append(f"row_{index}_invalid")
            continue
        rid, status = row.get("rule_id"), row.get("status")
        if not isinstance(rid, str) or rid not in expected:
            invalid.append(f"row_{index}_unexpected_rule")
            continue
        if rid in seen:
            duplicates.add(rid)
        seen.add(rid)
        if not isinstance(status, str) or status not in statuses:
            invalid.append(f"{rid}_invalid_status")
        elif status == "fail":
            failures.append(rid)
        elif status in {"warn", "manual_review"}:
            reviews.append(rid)
    missing = sorted(expected - seen)
    return {
        "complete": not (missing or duplicates or invalid),
        "missing_rules": missing,
        "duplicate_rules": sorted(duplicates),
        "invalid_results": invalid,
        "failed_rules": failures,
        "review_rules": reviews,
    }


# ── 缓存：避免 _get_cargo_info / _get_vehicle_info 每次全表扫描 ──
# DataFrame不可哈希；id键必须同时核对弱引用身份，直接规则调用也不能读到
# 另一DataFrame回收前留下的索引。统一入口仍清空索引，处理同对象的内容更新。
_CARGO_CACHE: dict = {}
_VEHICLE_CACHE: dict = {}
_CARGO_CACHE_OWNERS: dict = {}
_VEHICLE_CACHE_OWNERS: dict = {}


def _frame_index(frame, column, cache, owners):
    key = id(frame)
    owner = owners.get(key)
    if owner is None or owner() is not frame or key not in cache:
        cache[key] = {value: row for value, row in frame.set_index(column).iterrows()}

        def discard(reference):
            if owners.get(key) is reference:
                owners.pop(key, None)
                cache.pop(key, None)

        owners[key] = weakref.ref(frame, discard)
    return cache[key]


# ── 规则注册表 ──
RULES_REGISTRY = {}


def register_rule(rule_id: str):
    """
    装饰器：将规则函数注册到全局规则表。
    用法：@register_rule("R001")
          def check_overweight(...): ...
    """

    def decorator(func):
        RULES_REGISTRY[rule_id] = func
        return func

    return decorator


# ── 统一返回结构 ──
def _make_result(rule_id: str, status: str, violations: list) -> dict:
    return {"rule_id": rule_id, "status": status, "violations": violations, "source": "local"}


def _fail(rule_id: str, violations: list) -> dict:
    return _make_result(rule_id, "fail", violations)


def _warn(rule_id: str, violations: list) -> dict:
    return _make_result(rule_id, "warn", violations)


def _info(rule_id: str, violations: list) -> dict:
    """V2 新增：提示级别 — 不阻断，不在风险区高亮，仅在日志中记录。"""
    return _make_result(rule_id, "info", violations)


def _report_only(rule_id: str, violations: list) -> dict:
    """V2 新增：仅记录级别 — 仅输出到 CSV 报告的 report_notes 区域，不参与 UI 状态判定。"""
    return _make_result(rule_id, "report_only", violations)


def _manual_review(rule_id: str, violations: list) -> dict:
    """V2 新增：人工复核级别 — 标记需要人工判断的边界情况，不自动判 fail/warn。"""
    return _make_result(rule_id, "manual_review", violations)


def _pass(rule_id: str) -> dict:
    return _make_result(rule_id, "pass", [])


# ── 辅助：原始货物尺寸与已放置结果尺寸 ──
ORIENT_MAP = {
    # orientation -> (dim_x_key, dim_y_key, dim_z_key)
    "lwh": ("length_cm", "width_cm", "height_cm"),
    "lhw": ("length_cm", "height_cm", "width_cm"),
    "wlh": ("width_cm", "length_cm", "height_cm"),
    "whl": ("width_cm", "height_cm", "length_cm"),
    "hlw": ("height_cm", "length_cm", "width_cm"),
    "hwl": ("height_cm", "width_cm", "length_cm"),
}


def _get_placed_dims(cargo_row, orientation) -> dict:
    """
    兼容旧结果：根据姿态元数据从原始货物字段推导尺寸。

    新 Solver 结果后检不得调用本函数，应通过 _get_result_dims 直接读取
    dim_x/dim_y/dim_z。这里只保留给缺少结果尺寸的历史数据使用。
    """
    names = ("lwh", "wlh", "lhw", "hlw", "whl", "hwl")
    if isinstance(orientation, str):
        orient_str = orientation.strip().lower()
        if orient_str in names:
            orient_int = names.index(orient_str)
        else:
            try:
                orient_int = int(orient_str)
            except ValueError:
                orient_int = 0
    else:
        try:
            orient_int = int(orientation)
        except (TypeError, ValueError):
            orient_int = 0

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
    return mapping.get(orient_int, mapping[0])


def _get_result_dims(result_row, cargo_row=None) -> dict:
    """读取 Solver 已放置结果的实际占用尺寸，旧结果缺字段时才兼容推导。"""
    keys = ("dim_x", "dim_y", "dim_z")
    if all(key in result_row and pd.notna(result_row.get(key)) for key in keys):
        return {key: result_row.get(key) for key in keys}
    if cargo_row is None:
        return {key: 0 for key in keys}
    return _get_placed_dims(cargo_row, result_row.get("orientation", 0))


def _get_cargo_info(cargo_df, cargo_id):
    """
    从 cargo_df 中查找 cargo_id 对应行，返回 Series 或 None。
    首次O(n)建立索引，之后O(1)；命中时校验弱引用仍指向同一DataFrame。
    """
    return _frame_index(cargo_df, "cargo_id", _CARGO_CACHE, _CARGO_CACHE_OWNERS).get(cargo_id)


def _get_vehicle_info(vehicle_df, vehicle_id):
    """Read the index only when it belongs to this exact live DataFrame."""
    return _frame_index(vehicle_df, "vehicle_id", _VEHICLE_CACHE, _VEHICLE_CACHE_OWNERS).get(
        vehicle_id
    )


def _prepared_placements(cargo_df, group):
    """Prepare immutable box bounds once for spatial rule checks."""
    prepared = []
    for _, row in group.iterrows():
        cargo = _get_cargo_info(cargo_df, row["cargo_id"])
        if cargo is None:
            continue
        dims = _get_result_dims(row, cargo)
        prepared.append(
            {
                "row": row,
                "cargo": cargo,
                "dims": dims,
                "x0": float(row["x"]),
                "x1": float(row["x"]) + float(dims["dim_x"]),
                "y0": float(row["y"]),
                "y1": float(row["y"]) + float(dims["dim_y"]),
                "z0": float(row["z"]),
                "z1": float(row["z"]) + float(dims["dim_z"]),
            }
        )
    return prepared


def _rectangle_union_area(rectangles) -> float:
    """Return the exact union area of axis-aligned XY rectangles."""
    rectangles = [
        tuple(map(float, rectangle))
        for rectangle in rectangles
        if rectangle[2] > rectangle[0] and rectangle[3] > rectangle[1]
    ]
    xs = sorted({value for rectangle in rectangles for value in (rectangle[0], rectangle[2])})
    area = 0.0
    for x0, x1 in zip(xs, xs[1:]):
        intervals = sorted((y0, y1) for rx0, y0, rx1, y1 in rectangles if rx0 < x1 and rx1 > x0)
        covered_y = 0.0
        if intervals:
            start, end = intervals[0]
            for next_start, next_end in intervals[1:]:
                if next_start > end:
                    covered_y += end - start
                    start, end = next_start, next_end
                else:
                    end = max(end, next_end)
            covered_y += end - start
        area += (x1 - x0) * covered_y
    return area


def _result_data_integrity_failure(cargo_df, vehicle_df, result_df):
    """装载结果无法追溯到输入货物或车辆时，返回阻断结果。"""
    violations = []
    for required, frame, label in (
        ("cargo_id", cargo_df, "货物"),
        ("vehicle_id", vehicle_df, "车辆"),
    ):
        if required not in frame.columns:
            violations.append(
                {
                    "vehicle_id": None,
                    "cargo_id": None,
                    "problem": f"输入{label}表缺少 {required} 列，无法验证装载结果。",
                    "suggestion": "修复输入数据后重新生成方案。",
                }
            )

    if "cargo_id" not in result_df.columns or "vehicle_id" not in result_df.columns:
        violations.append(
            {
                "vehicle_id": None,
                "cargo_id": None,
                "problem": "装载结果缺少 cargo_id 或 vehicle_id，无法执行安全校验。",
                "suggestion": "修复求解器输出后重新生成方案。",
            }
        )
        return _fail("DATA_INTEGRITY", violations)

    cargo_ids = set(cargo_df["cargo_id"]) if "cargo_id" in cargo_df.columns else set()
    vehicle_ids = set(vehicle_df["vehicle_id"]) if "vehicle_id" in vehicle_df.columns else set()
    for _, row in result_df.drop_duplicates(subset=["cargo_id", "vehicle_id"]).iterrows():
        cargo_id = row["cargo_id"]
        vehicle_id = row["vehicle_id"]
        if pd.isna(cargo_id) or cargo_id not in cargo_ids:
            violations.append(
                {
                    "vehicle_id": vehicle_id,
                    "cargo_id": cargo_id,
                    "problem": f"装载结果中的 cargo_id={cargo_id!r} 不存在于货物表。",
                    "suggestion": "修复货物编号或重新生成装载结果；未知货物不能跳过安全校验。",
                }
            )
        if pd.isna(vehicle_id) or vehicle_id not in vehicle_ids:
            violations.append(
                {
                    "vehicle_id": vehicle_id,
                    "cargo_id": cargo_id,
                    "problem": f"装载结果中的 vehicle_id={vehicle_id!r} 不存在于车辆表。",
                    "suggestion": "修复车辆编号或重新生成装载结果；未知车辆不能跳过安全校验。",
                }
            )
    return _fail("DATA_INTEGRITY", violations) if violations else None


def _iter_xy_overlap_boxes(prepared):
    """Yield all and only strict XY-overlap pairs using an X sweep line."""
    ordered = sorted(prepared, key=lambda box: (box["x0"], box["x1"], str(box["row"]["cargo_id"])))
    active = []
    for current in ordered:
        active = [box for box in active if box["x1"] > current["x0"] + 1e-9]
        for other in active:
            if aabb_overlap(other["y0"], other["y1"], current["y0"], current["y1"]):
                yield other, current
        active.append(current)


# ═══════════════════════════════════════════════════════════
# R001  车辆超重
# ═══════════════════════════════════════════════════════════
@register_rule("R001")
def check_overweight(cargo_df, vehicle_df, result_df):
    """
    检查每辆车的已装货物总重量是否超过该车 max_weight_kg。
    """
    violations = []

    for vid in result_df["vehicle_id"].unique():
        vinfo = _get_vehicle_info(vehicle_df, vid)
        if vinfo is None:
            continue

        max_w = Decimal(str(vinfo["max_weight_kg"]))
        car_groups = result_df[result_df["vehicle_id"] == vid]

        total_w = Decimal("0")
        for _, row in car_groups.iterrows():
            cinfo = _get_cargo_info(cargo_df, row["cargo_id"])
            if cinfo is not None:
                total_w += Decimal(str(cinfo["weight_kg"]))

        if total_w > max_w:
            violations.append(
                {
                    "vehicle_id": vid,
                    "cargo_id": "ALL",
                    "problem": (
                        f"车辆 {vid} 已装总重 {total_w}kg，"
                        f"超过限载 {max_w}kg（超出 {total_w - max_w}kg）"
                    ),
                    "suggestion": f"请减少 {total_w - max_w}kg 货物，或换用更大吨位车型",
                }
            )

    return _fail("R001", violations) if violations else _pass("R001")


# ═══════════════════════════════════════════════════════════
# R002  货物超尺寸
# ═══════════════════════════════════════════════════════════
@register_rule("R002")
def check_oversize(cargo_df, vehicle_df, result_df):
    """
    检查每件货物在放置方向下的三维尺寸是否超过车辆内尺寸。
    如果 can_rotate=yes 则允许旋转（orientation 可变），
    如果 can_rotate=no 则必须保持 height_cm 朝上。
    """
    violations = []

    for _, rrow in result_df.iterrows():
        vid = rrow["vehicle_id"]
        cid = rrow["cargo_id"]

        vinfo = _get_vehicle_info(vehicle_df, vid)
        cinfo = _get_cargo_info(cargo_df, cid)
        if vinfo is None or cinfo is None:
            continue

        dims = _get_result_dims(rrow, cinfo)
        raw_geometry = {
            "x": rrow.get("x"),
            "y": rrow.get("y"),
            "z": rrow.get("z"),
            "dim_x": dims.get("dim_x"),
            "dim_y": dims.get("dim_y"),
            "dim_z": dims.get("dim_z"),
        }
        try:
            geometry = {key: float(value) for key, value in raw_geometry.items()}
        except (TypeError, ValueError):
            geometry = {}
        if (
            len(geometry) != len(raw_geometry)
            or not all(math.isfinite(value) for value in geometry.values())
            or any(geometry[key] < 0 for key in ("x", "y", "z"))
            or any(geometry[key] <= 0 for key in ("dim_x", "dim_y", "dim_z"))
        ):
            violations.append(
                {
                    "vehicle_id": vid,
                    "cargo_id": cid,
                    "problem": f"货物 {cid} 的放置坐标或尺寸不是有效有限数值",
                    "suggestion": "拒绝该放置结果并重新执行确定性求解与几何校验",
                }
            )
            continue
        dims = {key: geometry[key] for key in ("dim_x", "dim_y", "dim_z")}
        checks = [
            (dims["dim_x"], vinfo["inner_length_cm"], "长"),
            (dims["dim_y"], vinfo["inner_width_cm"], "宽"),
            (dims["dim_z"], vinfo["inner_height_cm"], "高"),
        ]

        for cargo_dim, veh_max, dim_cn in checks:
            if cargo_dim > veh_max:
                violations.append(
                    {
                        "vehicle_id": vid,
                        "cargo_id": cid,
                        "problem": (
                            f"货物 {cid} 的{dim_cn}度 {cargo_dim}cm "
                            f"> 车辆 {vid} 内{dim_cn} {veh_max}cm"
                        ),
                        "suggestion": (
                            f"超出 {cargo_dim - veh_max}cm。"
                            + (
                                "可尝试旋转货物换方向。"
                                if parse_bool(cinfo.get("can_rotate"))
                                else "can_rotate=no，无法旋转。请换更大车型或拆分货物。"
                            )
                        ),
                    }
                )

        for end, limit, axis in (
            (geometry["x"] + geometry["dim_x"], float(vinfo["inner_length_cm"]), "X"),
            (geometry["y"] + geometry["dim_y"], float(vinfo["inner_width_cm"]), "Y"),
            (geometry["z"] + geometry["dim_z"], float(vinfo["inner_height_cm"]), "Z"),
        ):
            if end > limit + 1e-9:
                violations.append(
                    {
                        "vehicle_id": vid,
                        "cargo_id": cid,
                        "problem": (
                            f"货物 {cid} 的 {axis} 方向放置边界 {end:.2f}cm "
                            f"超过车辆内边界 {limit:.2f}cm"
                        ),
                        "suggestion": "拒绝越界坐标并重新执行确定性求解",
                    }
                )

    return _fail("R002", violations) if violations else _pass("R002")


# ═══════════════════════════════════════════════════════════
# R003  空间碰撞检测（AABB 算法）
# ═══════════════════════════════════════════════════════════
# 使用 src/collision.py 提供的 aabb_overlap 和 boxes_collide


@register_rule("R003")
def check_collision(cargo_df, vehicle_df, result_df):
    """
    检测同一车辆内任意两件货物是否存在空间重叠。
    使用 AABB（轴对齐包围盒）算法。
    """
    violations = []
    # 按车辆分组
    for vid in result_df["vehicle_id"].unique():
        group = result_df[result_df["vehicle_id"] == vid].reset_index(drop=True)
        for box_a, box_b in _iter_xy_overlap_boxes(_prepared_placements(cargo_df, group)):
            row_a, row_b = box_a["row"], box_b["row"]
            if boxes_collide(
                {"x": box_a["x0"], "y": box_a["y0"], "z": box_a["z0"]},
                box_a["dims"],
                {"x": box_b["x0"], "y": box_b["y0"], "z": box_b["z0"]},
                box_b["dims"],
            ):
                violations.append(
                    {
                        "vehicle_id": vid,
                        "cargo_id": f"{row_a['cargo_id']} & {row_b['cargo_id']}",
                        "problem": (
                            f"货物 {row_a['cargo_id']} 与 {row_b['cargo_id']} "
                            f"在车辆 {vid} 中空间重叠"
                        ),
                        "suggestion": "请调整其中一件货物的坐标 (x,y,z) 或方向 (orientation)",
                    }
                )

    return _fail("R003", violations) if violations else _pass("R003")


# ═══════════════════════════════════════════════════════════
# R004  不可倒置
# ═══════════════════════════════════════════════════════════
@register_rule("R004")
def check_no_rotate(cargo_df, vehicle_df, result_df):
    """
    检查 can_rotate=no 的货物是否被错误旋转。
    必须是 orientation="lwh"（原始高度朝上），其他 orientation 都违规。
    """
    violations = []

    for _, rrow in result_df.iterrows():
        cid = rrow["cargo_id"]
        cinfo = _get_cargo_info(cargo_df, cid)
        if cinfo is None:
            continue

        if not parse_bool(cinfo.get("can_rotate"), default=True):
            orient = rrow.get("orientation", 0)
            # 兼容 int 和 str 两种 orientation 表示
            orient_str = str(orient).strip().lower()
            # orientation=0 (int) 等价于 "lwh", orientation=1 等价于 "wlh"
            is_default = orient_str in ("0", "lwh")
            if not is_default:
                violations.append(
                    {
                        "vehicle_id": rrow["vehicle_id"],
                        "cargo_id": cid,
                        "problem": (
                            f"货物 {cid} 标记为不可倒置（can_rotate=no），"
                            f"但被旋转为 orientation={orient}"
                        ),
                        "suggestion": "请将 orientation 改回 0（默认方向，高度朝上）",
                    }
                )

    return _fail("R004", violations) if violations else _pass("R004")


# ═══════════════════════════════════════════════════════════
# R005  易碎品是否被压
# ═══════════════════════════════════════════════════════════
@register_rule("R005")
def check_fragile_stack(cargo_df, vehicle_df, result_df):
    """
    检查 fragile=yes 或 can_stack=no 的货物上方是否有其他货物。
    上方 = 另一货物的 z_min >= 本货物的 z_max。
    """
    violations = []

    for _, rrow in result_df.iterrows():
        cid = rrow["cargo_id"]
        cinfo = _get_cargo_info(cargo_df, cid)
        if cinfo is None:
            continue

        is_fragile = parse_bool(cinfo.get("fragile", "no"))
        is_non_stackable = not parse_bool(cinfo.get("can_stack", "yes"), default=True)
        if not (is_fragile or is_non_stackable):
            continue

        # 计算本货物的包围盒
        my_dims = _get_result_dims(rrow, cinfo)
        my_z_min = rrow["z"]
        my_z_max = rrow["z"] + my_dims["dim_z"]

        # 找同车其他货物，看是否在本货物正上方（同一车辆+XY有交集+Z在本货上方）
        same_veh = result_df[
            (result_df["vehicle_id"] == rrow["vehicle_id"]) & (result_df["cargo_id"] != cid)
        ]
        for _, other_row in same_veh.iterrows():
            oinfo = _get_cargo_info(cargo_df, other_row["cargo_id"])
            if oinfo is None:
                continue

            o_dims = _get_result_dims(other_row, oinfo)
            o_z_min = other_row["z"]

            # XY 面有交集 + other 的底部 >= 我顶部 → 在我上方
            xy_overlap = aabb_overlap(
                rrow["x"],
                rrow["x"] + my_dims["dim_x"],
                other_row["x"],
                other_row["x"] + o_dims["dim_x"],
            ) and aabb_overlap(
                rrow["y"],
                rrow["y"] + my_dims["dim_y"],
                other_row["y"],
                other_row["y"] + o_dims["dim_y"],
            )
            above = o_z_min >= my_z_max - 0.1  # 0.1cm容差，避免浮点精度误判

            if xy_overlap and above:
                protected_name = "易碎品" if is_fragile else "不可堆叠货物"
                violations.append(
                    {
                        "vehicle_id": rrow["vehicle_id"],
                        "cargo_id": cid,
                        "problem": (
                            f"{protected_name} {cid} 上方有货物 {other_row['cargo_id']} "
                            f"（{cid} 顶部在 z={my_z_max}，{other_row['cargo_id']} 底部在 z={o_z_min}）"
                        ),
                        "suggestion": f"请将 {other_row['cargo_id']} 移至其他位置，或把 {cid} 放到车厢最上层",
                    }
                )

    return _fail("R005", violations) if violations else _pass("R005")


# ── 公共：倒箱货物对遍历生成器（R006/R009 共享，避免重复 O(n²)） ──
def _unload_data_gaps(cargo_df, result_df):
    """Validate the sequence for the actual cargo on each vehicle."""
    import math
    gaps = []
    for vid, group in result_df.groupby("vehicle_id", sort=False):
        rows = [_get_cargo_info(cargo_df, cid) for cid in group["cargo_id"]]
        bad = "unload_seq" not in cargo_df.columns
        destinations = {}
        for row in rows:
            if row is None:
                bad = True
                continue
            raw = row.get("unload_seq")
            try:
                seq = float(raw)
                valid = not isinstance(raw, bool) and math.isfinite(seq) and seq >= 0 and seq.is_integer()
            except (ValueError, TypeError):
                valid = False
            if not valid:
                bad = True
                continue
            for column in ("actual_destination", "destination", "目的网点"):
                value = row.get(column)
                if value is not None and pd.notna(value) and str(value).strip():
                    destinations.setdefault(seq, set()).add(str(value).strip())
                    break
        if any(len(values) > 1 for values in destinations.values()):
            bad = True
        if bad:
            gaps.append({"vehicle_id": vid, "cargo_id": ",".join(map(str, group["cargo_id"])),
                         "reason_code": "UNLOAD_SEQUENCE_UNVERIFIED",
                         "problem": "卸序缺失、无效或不同目的网点共用未区分的站序",
                         "suggestion": "补齐真实卸序与站点映射后重新执行全部规则"})
    return gaps


def _iter_unload_pairs(cargo_df, result_df):
    """Yield each directed obstructed cargo pair once, independently of XY collision filtering."""
    from src.loadagent.domain.rules.unload_geometry import unload_block_reason
    for vid, group in result_df.groupby("vehicle_id", sort=False):
        boxes = _prepared_placements(cargo_df, group)
        for box in boxes:
            box["unload_bounds"] = tuple(box[key] for key in ("x0", "x1", "y0", "y1", "z0", "z1"))
            box["unload_sequence"] = float(box["cargo"]["unload_seq"])
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                sa, sb = a["unload_sequence"], b["unload_sequence"]
                if sa == sb:
                    continue
                early, late = (a, b) if sa < sb else (b, a)
                reason = unload_block_reason(early["unload_bounds"], late["unload_bounds"])
                if reason:
                    yield vid, early["row"], late["row"], min(sa, sb), max(sa, sb), reason


@register_rule("R006")
def check_unload_block(cargo_df, vehicle_df, result_df):
    """Reject rear-door obstruction and later-stop cargo above earlier-stop cargo.

    Rear door is X=0. Missing/ambiguous sequence requires review. General
    lateral manoeuvring and mechanical reachability are outside this pair model.
    """
    gaps = _unload_data_gaps(cargo_df, result_df)
    if gaps:
        return _manual_review("R006", gaps)
    violations = []
    for vid, early, late, se, sl, reason in _iter_unload_pairs(cargo_df, result_df):
        pair = [str(early["cargo_id"]), str(late["cargo_id"])]
        obstruction = "门口遮挡" if reason == "DOOR_BLOCK" else "上方晚卸货物妨碍取出"
        violations.append({"vehicle_id": vid, "cargo_id": " & ".join(pair),
                           "cargo_ids": pair, "reason_code": reason,
                           "problem": f"先卸货 {pair[0]}（站序{se:g}）被后卸货 {pair[1]}（站序{sl:g}）阻挡：{obstruction}",
                           "suggestion": "不得在现场直接交换货物或改动坐标。请触发确定性局部重规划，按后送先装约束生成新版本，重新执行全部规则；新版本通过前保持人工复核。"})
    return _fail("R006", violations) if violations else _pass("R006")


# ═══════════════════════════════════════════════════════════
# R007  重货底置
# ═══════════════════════════════════════════════════════════
@register_rule("R007")
def check_heavy_bottom(cargo_df, vehicle_df, result_df, heavy_threshold: float = 200):
    """
    检查重货（> heavy_threshold kg）是否放置在车厢底层。

    判定逻辑：
    - 重货 z > 0（不在底层）→ 找正下方接触的货物
    - 如果下方货物重量 < 本件重量 → 产出提示记录
    - 如果下方货物 fragile=yes → 仍产出提示记录；阻断状态由 R005 负责

    参数
    ----
    heavy_threshold : float
        单件超过此重量（kg）视为"重货"，默认 200kg。
    """
    violations = []

    for _, rrow in result_df.iterrows():
        cid = rrow["cargo_id"]
        cinfo = _get_cargo_info(cargo_df, cid)
        if cinfo is None:
            continue

        w = cinfo.get("weight_kg", 0)
        if w < heavy_threshold:
            continue  # 不是重货，跳过

        # 检查是否在底层（z == 0 或非常接近 0）
        z = rrow.get("z", 0)
        if z <= 0:
            continue  # 已在底层，合规

        # 找正下方接触的货物：同车辆 + XY 有交集 + 下方货物的 z_max 大致等于本货物的 z
        my_dims = _get_result_dims(rrow, cinfo)
        same_veh = result_df[
            (result_df["vehicle_id"] == rrow["vehicle_id"]) & (result_df["cargo_id"] != cid)
        ]
        below_items = []
        for _, o_row in same_veh.iterrows():
            o_info = _get_cargo_info(cargo_df, o_row["cargo_id"])
            if o_info is None:
                continue
            o_dims = _get_result_dims(o_row, o_info)
            o_z_max = o_row["z"] + o_dims["dim_z"]

            # XY 重叠
            xy_overlap = aabb_overlap(
                rrow["x"], rrow["x"] + my_dims["dim_x"], o_row["x"], o_row["x"] + o_dims["dim_x"]
            ) and aabb_overlap(
                rrow["y"], rrow["y"] + my_dims["dim_y"], o_row["y"], o_row["y"] + o_dims["dim_y"]
            )
            # 下方货物顶部 ≈ 本货物底部（允许 1cm 误差）
            z_contact = abs(o_z_max - z) <= 1

            if xy_overlap and z_contact:
                below_items.append((o_row, o_info, o_dims))

        if not below_items:
            # 重货悬空（下方无支撑）→ 这是结构问题
            violations.append(
                {
                    "vehicle_id": rrow["vehicle_id"],
                    "cargo_id": cid,
                    "problem": (f"重货 {cid}（{w}kg）在 z={z} 处悬空，下方无支撑货物"),
                    "suggestion": "重货必须放置在有支撑的底层或下方有足够承重的货物。请检查装车顺序",
                }
            )
            continue

        for o_row, o_info, o_dims in below_items:
            below_w = o_info.get("weight_kg", 0)
            is_fragile = parse_bool(o_info.get("fragile"))

            if is_fragile:
                violations.append(
                    {
                        "vehicle_id": rrow["vehicle_id"],
                        "cargo_id": cid,
                        "problem": (
                            f"重货 {cid}（{w}kg）压在易碎品 {o_row['cargo_id']}（{below_w}kg）上方。"
                            f"z={z} 处，下方易碎品顶部在 z={o_row['z'] + o_dims['dim_z']}"
                        ),
                        "suggestion": (
                            "重货禁止压易碎品；不得在现场直接交换货物或改动坐标。"
                            "请触发确定性局部重规划，将易碎品置于安全顶层，"
                            "并重新执行全部规则；新版本通过前保持人工复核。"
                        ),
                    }
                )
            elif below_w < w:
                violations.append(
                    {
                        "vehicle_id": rrow["vehicle_id"],
                        "cargo_id": cid,
                        "problem": (
                            f"重货 {cid}（{w}kg）位于非底层（z={z}），"
                            f"下方为 {o_row['cargo_id']}（{below_w}kg < {w}kg）"
                        ),
                        "suggestion": (
                            "重货建议放置底层以降低重心；不得在现场直接交换货物或改动坐标。"
                            "请触发确定性局部重规划，并重新执行全部规则；"
                            "新版本通过前保持人工复核。"
                        ),
                    }
                )

    return _info("R007", violations) if violations else _pass("R007")


# ═══════════════════════════════════════════════════════════
# R008  水平重心约束（X/Y）
# ═══════════════════════════════════════════════════════════
@register_rule("R008")
def check_center_of_gravity(
    cargo_df, vehicle_df, result_df, cg_x_range=(0.3, 0.7), cg_y_range=(0.2, 0.8)
):
    """
    检查每辆车货物在 X/Y 水平面的加权重心是否在配置范围内。
    本规则不评估竖向重心、车辆轴荷或动态稳定性。

    参数
    ----
    cg_x_range : tuple   X方向重心安全比例（默认车厢30%~70%）
    cg_y_range : tuple   Y方向重心安全比例（默认车厢20%~80%）
    """
    violations = []

    for vid in result_df["vehicle_id"].unique():
        group = result_df[result_df["vehicle_id"] == vid]
        vinfo = vehicle_df[vehicle_df["vehicle_id"] == vid]
        if len(vinfo) == 0:
            continue
        vinfo = vinfo.iloc[0]
        Lv = vinfo["inner_length_cm"]
        Wv = vinfo["inner_width_cm"]
        total_weight = 0.0
        weighted_x = 0.0
        weighted_y = 0.0

        for _, row in group.iterrows():
            cinfo = _get_cargo_info(cargo_df, row["cargo_id"])
            if cinfo is None:
                continue
            w = float(cinfo.get("weight_kg", 0))
            dims = _get_result_dims(row, cinfo)
            cx = row["x"] + dims["dim_x"] / 2
            cy = row["y"] + dims["dim_y"] / 2
            total_weight += w
            weighted_x += w * cx
            weighted_y += w * cy

        if total_weight == 0:
            continue

        cg_x = weighted_x / total_weight
        cg_y = weighted_y / total_weight
        x_lo, x_hi = Lv * cg_x_range[0], Lv * cg_x_range[1]
        y_lo, y_hi = Wv * cg_y_range[0], Wv * cg_y_range[1]

        if cg_x < x_lo or cg_x > x_hi:
            violations.append(
                {
                    "vehicle_id": vid,
                    "cargo_id": "ALL",
                    "axis": "X",
                    "problem": (
                        f"车辆 {vid} 装车后 X 方向重心 {cg_x:.0f}cm，"
                        f"偏离安全范围（{x_lo:.0f}~{x_hi:.0f}cm）"
                    ),
                    "suggestion": (
                        "货物重心距后门的位置超出配置区间。请重新核对前后分布"
                    ),
                }
            )

        if cg_y < y_lo or cg_y > y_hi:
            side = "左" if cg_y < y_lo else "右"
            violations.append(
                {
                    "vehicle_id": vid,
                    "cargo_id": "ALL",
                    "axis": "Y",
                    "problem": (
                        f"车辆 {vid} 装车后 Y 方向重心 {cg_y:.0f}cm，"
                        f"偏离安全范围（{y_lo:.0f}~{y_hi:.0f}cm），偏{side}"
                    ),
                    "suggestion": "重心偏载可能导致侧翻风险。请调整货物左右分布，使重心居中",
                }
            )

    return _warn("R008", violations) if violations else _pass("R008")


# ═══════════════════════════════════════════════════════════
# R009  倒箱次数统计（翁新月论文倒箱成本模型）
# ═══════════════════════════════════════════════════════════
@register_rule("R009")
def check_rehandling_count(cargo_df, vehicle_df, result_df):
    """Report unique obstructed pairs, not measured rehandling actions or minutes."""
    gaps = _unload_data_gaps(cargo_df, result_df)
    if gaps:
        return _manual_review("R009", gaps)
    pairs = {}
    for vid, early, late, _, _, reason in _iter_unload_pairs(cargo_df, result_df):
        key = (str(early["cargo_id"]), str(late["cargo_id"]))
        pairs.setdefault(vid, {})[key] = reason
    violations = []
    for vid, items in pairs.items():
        records = [{"earlier_cargo_id": e, "later_cargo_id": l, "reason_code": reason}
                   for (e, l), reason in sorted(items.items())]
        violations.append({"vehicle_id": vid, "cargo_id": f"{len(items)} 对",
                           "pair_count": len(items), "blocking_pairs": records,
                           "problem": f"车辆 {vid} 存在 {len(items)} 对卸货遮挡风险货物。涉及：" + ", ".join(e + "&" + l for e, l in sorted(items)),
                           "suggestion": "此数值为遮挡风险货物对数；实际倒箱动作与耗时按作业记录采集。"})
    return _report_only("R009", violations) if violations else _pass("R009")


# ═══════════════════════════════════════════════════════════
# R010  支撑面积检查
# ═══════════════════════════════════════════════════════════
@register_rule("R010")
def check_full_support(cargo_df, vehicle_df, result_df):
    """
    检查每件离地货物的底部 XY 面是否至少有 80% 几何支撑。
    这是几何支撑检查，不替代承载能力证明。
    """
    violations = []

    for vid in result_df["vehicle_id"].unique():
        group = result_df[result_df["vehicle_id"] == vid]
        prepared = _prepared_placements(cargo_df, group)
        by_top = sorted(prepared, key=lambda box: box["z1"])
        top_values = [box["z1"] for box in by_top]

        for box in prepared:
            row = box["row"]
            cid = row["cargo_id"]
            z = box["z0"]
            if z <= 0:
                continue  # 在地板上，天然完全支撑

            candidates = by_top[bisect_left(top_values, z - 1) : bisect_right(top_values, z + 1)]
            support_rectangles = []
            for support in candidates:
                if support["row"]["cargo_id"] == cid:
                    continue
                x0 = max(box["x0"], support["x0"])
                y0 = max(box["y0"], support["y0"])
                x1 = min(box["x1"], support["x1"])
                y1 = min(box["y1"], support["y1"])
                if x1 > x0 and y1 > y0:
                    support_rectangles.append((x0, y0, x1, y1))

            base_area = max(0.0, (box["x1"] - box["x0"]) * (box["y1"] - box["y0"]))
            support_ratio = (
                _rectangle_union_area(support_rectangles) / base_area if base_area > 0 else 0.0
            )
            if support_ratio + 1e-9 < 0.80:
                violations.append(
                    {
                        "vehicle_id": vid,
                        "cargo_id": cid,
                        "problem": (
                            f"货物 {cid} 在 z={z:.0f}cm 处的几何支撑率仅为 "
                            f"{support_ratio:.2%}，低于 80%"
                        ),
                        "suggestion": "请重新排布，使离地货物底面至少有 80% 有效几何支撑",
                    }
                )

    return _info("R010", violations) if violations else _pass("R010")


# ═══════════════════════════════════════════════════════════
# R011  装载率门槛提醒（陈星论文发车规则）
# ═══════════════════════════════════════════════════════════
@register_rule("R011")
def check_loading_rate_threshold(cargo_df, vehicle_df, result_df, threshold=0.80):
    """
    检查单车装载率是否达到 80% 发车门槛。
    来源：陈星论文装载率≥80%方可发车规则
    """
    violations = []

    for vid in result_df["vehicle_id"].unique():
        group = result_df[result_df["vehicle_id"] == vid]
        vinfo = vehicle_df[vehicle_df["vehicle_id"] == vid]
        if len(vinfo) == 0:
            continue
        vinfo = vinfo.iloc[0]
        vehicle_vol = vinfo["inner_length_cm"] * vinfo["inner_width_cm"] * vinfo["inner_height_cm"]

        vol_used = sum(row["dim_x"] * row["dim_y"] * row["dim_z"] for _, row in group.iterrows())
        rate = vol_used / vehicle_vol if vehicle_vol > 0 else 0

        if rate < threshold:
            violations.append(
                {
                    "vehicle_id": vid,
                    "cargo_id": "ALL",
                    "problem": (
                        f"车辆 {vid} 装载率 {rate * 100:.1f}%，低于 {threshold * 100:.0f}% 发车门槛"
                    ),
                    "suggestion": (
                        f"建议换用更小车型以降低空间浪费，或与后续订单拼车以提高装载率。"
                        f"当前空余 {vehicle_vol - vol_used:.0f} cm³（{(1 - rate) * 100:.0f}%）"
                    ),
                }
            )

    return _report_only("R011", violations) if violations else _pass("R011")


# ═══════════════════════════════════════════════════════════
# R012  液体货物直立检查
# ═══════════════════════════════════════════════════════════
@register_rule("R012")
def check_liquid_upright(cargo_df, vehicle_df, result_df):
    """
    检查液体货物（category="液体"）是否被倒置或侧放。
    液体必须 orientation=0（高度朝上），不可旋转。
    若数据未定义 category，则本规则要求人工复核，不能记为通过。
    """
    # This rule is also a public direct-call seam, so it must not trust a
    # stale id-based cache left by an earlier rule-engine invocation.
    _CARGO_CACHE.pop(id(cargo_df), None)
    _VEHICLE_CACHE.pop(id(vehicle_df), None)
    violations = []
    if "category" not in cargo_df.columns:
        return _manual_review(
            "R012",
            [
                {
                    "vehicle_id": None,
                    "cargo_id": None,
                    "problem": "缺少 category，无法判断货物是否为液体",
                    "suggestion": "补充受控 category 分类后重新计算",
                }
            ],
        )

    for _, rrow in result_df.iterrows():
        cid = rrow["cargo_id"]
        cinfo = _get_cargo_info(cargo_df, cid)
        if cinfo is None:
            continue

        category = str(cinfo.get("category", "")).strip().lower()
        if category not in {"液体", "liquid"}:
            continue

        orient = rrow.get("orientation", 0)
        orient_str = str(orient).strip().lower()
        is_upright = orient_str in ("0", "lwh")
        if not is_upright:
            violations.append(
                {
                    "vehicle_id": rrow["vehicle_id"],
                    "cargo_id": cid,
                    "problem": (
                        f"液体货物 {cid} 未保持直立（orientation={orient}），液体必须高度朝上放置"
                    ),
                    "suggestion": f"请将 {cid} 的 orientation 改回 0（高度朝上）",
                }
            )

    return _fail("R012", violations) if violations else _pass("R012")


# ═══════════════════════════════════════════════════════════
# R013  危险品隔离检查
# ═══════════════════════════════════════════════════════════
@register_rule("R013")
def check_hazardous_isolation(cargo_df, vehicle_df, result_df):
    """
    检查危险品（category="危险品"）是否与其他货物保持安全距离。
    安全距离：同一车辆内，危险品与其他非危险品货物的 XY 平面最近距离 ≥ 20cm。
    若数据未定义 category，则本规则要求人工复核，不能记为通过。
    """
    violations = []
    if "category" not in cargo_df.columns:
        return _manual_review(
            "R013",
            [
                {
                    "vehicle_id": None,
                    "cargo_id": None,
                    "problem": "缺少 category，无法判断货物是否为危险品",
                    "suggestion": "补充受控 category 分类后重新计算",
                }
            ],
        )

    min_gap_cm = 20.0

    for vid in result_df["vehicle_id"].unique():
        group = result_df[result_df["vehicle_id"] == vid].reset_index(drop=True)
        hazardous_indices = []
        other_indices = []
        for i, row in group.iterrows():
            cinfo = _get_cargo_info(cargo_df, row["cargo_id"])
            if cinfo is None:
                continue
            if str(cinfo.get("category", "")).strip().lower() in {"危险品", "hazardous"}:
                hazardous_indices.append(i)
            else:
                other_indices.append(i)

        for hi in hazardous_indices:
            h_row = group.iloc[hi]
            h_cinfo = _get_cargo_info(cargo_df, h_row["cargo_id"])
            h_dims = _get_result_dims(h_row, h_cinfo)
            h_xmin, h_ymin = h_row["x"], h_row["y"]
            h_xmax = h_xmin + h_dims["dim_x"]
            h_ymax = h_ymin + h_dims["dim_y"]

            for oi in other_indices:
                o_row = group.iloc[oi]
                o_cinfo = _get_cargo_info(cargo_df, o_row["cargo_id"])
                o_dims = _get_result_dims(o_row, o_cinfo)
                o_xmin, o_ymin = o_row["x"], o_row["y"]
                o_xmax = o_xmin + o_dims["dim_x"]
                o_ymax = o_ymin + o_dims["dim_y"]

                # 计算 XY 平面最近距离
                dx = max(0, max(h_xmin - o_xmax, o_xmin - h_xmax))
                dy = max(0, max(h_ymin - o_ymax, o_ymin - h_ymax))
                gap = (dx * dx + dy * dy) ** 0.5

                if gap < min_gap_cm:
                    violations.append(
                        {
                            "vehicle_id": vid,
                            "cargo_id": h_row["cargo_id"],
                            "problem": (
                                f"危险品 {h_row['cargo_id']} 与 {o_row['cargo_id']} "
                                f"间距仅 {gap:.0f}cm（要求 ≥ {min_gap_cm}cm）"
                            ),
                            "suggestion": f"请将 {h_row['cargo_id']} 移至车厢外侧通风位置，保持安全距离",
                        }
                    )

    return _fail("R013", violations) if violations else _pass("R013")


# ═══════════════════════════════════════════════════════════
# R014  非标准货物固定检查（圆柱体/球体/不规则等）
# ═══════════════════════════════════════════════════════════
@register_rule("R014")
def check_nonstandard_secure(cargo_df, vehicle_df, result_df):
    """
    检查非标准形状货物是否需要额外固定措施。
    圆柱体、球体、不规则形状、长条状、锥形 → warning 提示固定。
    若数据未定义 category 或 shape，则本规则要求人工复核，不能记为通过。
    """
    violations = []
    # The new upright-cylinder contract is a computable geometry constraint,
    # distinct from the existing advisory to check real securing equipment.
    from src.loadagent.domain.cargo_geometry import is_cylinder

    invalid_cylinders = []
    for _, placement in result_df.iterrows():
        cargo = _get_cargo_info(cargo_df, placement["cargo_id"])
        if cargo is None or not is_cylinder(cargo.get("shape")):
            continue
        if float(placement["z"]) > 0.001:
            invalid_cylinders.append(
                {
                    "vehicle_id": placement["vehicle_id"],
                    "cargo_id": placement["cargo_id"],
                    "problem": "圆柱首版仅允许竖直落地，不得放在其他货物上",
                }
            )
        for _, other in result_df.iterrows():
            if (
                other["vehicle_id"] != placement["vehicle_id"]
                or other["cargo_id"] == placement["cargo_id"]
            ):
                continue
            if (
                all(
                    float(placement[k]) + float(placement[d]) > float(other[k]) + 0.001
                    and float(other[k]) + float(other[d]) > float(placement[k]) + 0.001
                    for k, d in (("x", "dim_x"), ("y", "dim_y"))
                )
                and float(other["z"]) >= float(placement["z"]) + float(placement["dim_z"]) - 0.001
            ):
                invalid_cylinders.append(
                    {
                        "vehicle_id": placement["vehicle_id"],
                        "cargo_id": placement["cargo_id"],
                        "problem": "圆柱首版禁止承托上方货物",
                    }
                )
    if invalid_cylinders:
        return _fail("R014", invalid_cylinders)
    missing = [name for name in ("category", "shape") if name not in cargo_df.columns]
    if missing:
        return _manual_review(
            "R014",
            [
                {
                    "vehicle_id": None,
                    "cargo_id": None,
                    "problem": "缺少 " + "、".join(missing) + "，无法判断非标准货物固定要求",
                    "suggestion": "补充受控货物分类与形状后重新计算",
                }
            ],
        )

    # 通过 category 或额外 shape 字段识别非标准形状
    for _, rrow in result_df.iterrows():
        cid = rrow["cargo_id"]
        cinfo = _get_cargo_info(cargo_df, cid)
        if cinfo is None:
            continue
        category = str(cinfo.get("category", "")).strip().lower()
        shape = str(cinfo.get("shape", "")).strip().lower()
        nonstandard_values = {
            "圆柱体",
            "球体",
            "不规则形状",
            "长条状",
            "锥形",
            "cylinder",
            "cylindrical",
            "sphere",
            "spherical",
            "irregular",
            "long",
            "elongated",
            "cone",
            "conical",
        }
        is_nonstandard = category in nonstandard_values
        is_nonstandard_shape = shape in nonstandard_values

        if is_nonstandard or is_nonstandard_shape:
            violations.append(
                {
                    "vehicle_id": rrow["vehicle_id"],
                    "cargo_id": cid,
                    "problem": (
                        f"非标准货物 {cid}（category={category}, shape={shape}）需确认固定措施"
                    ),
                    "suggestion": (
                        "建议底部加防滑垫/楔块固定，间隙用气囊或泡沫填充，"
                        "顶部不可堆放重物，多件并用绑带捆扎"
                    ),
                }
            )

    return _info("R014", violations) if violations else _pass("R014")


# ═══════════════════════════════════════════════════════════
# 统一运行器
# ═══════════════════════════════════════════════════════════
def run_all_checks(cargo_df, vehicle_df, result_df, enabled=None, **kwargs):
    """
    运行所有启用的规则检查，返回汇总结果。

    参数
    ----
    enabled : list or None
        要运行的 rule_id 列表，None 表示全部运行。
        例如：["R001", "R003", "R005"]
    **kwargs
        传递给各规则函数的额外参数（如 heavy_threshold=200）
    """
    if enabled is None:
        enabled = list(RULES_REGISTRY.keys())

    # F4 修复：入口清缓存，防止基于 id(DataFrame) 的索引跨调用残留。
    # 即便同进程长流程多次调用 run_all_checks，每次都从干净状态重建索引，
    # 避免任何边界情况下读到过期缓存。
    _CARGO_CACHE.clear()
    _VEHICLE_CACHE.clear()
    _CARGO_CACHE_OWNERS.clear()
    _VEHICLE_CACHE_OWNERS.clear()

    integrity_failure = _result_data_integrity_failure(cargo_df, vehicle_df, result_df)
    if integrity_failure is not None:
        return [integrity_failure]

    results = []
    for rid in enabled:
        if rid in RULES_REGISTRY:
            fn = RULES_REGISTRY[rid]
            # 只传递该函数接受的 kwargs（如 heavy_threshold 仅对 check_heavy_bottom 有效）
            sig = inspect.signature(fn)
            filtered = {k: v for k, v in kwargs.items() if k in sig.parameters}
            results.append(fn(cargo_df, vehicle_df, result_df, **filtered))
    return results


def print_rule_results(results: list) -> None:
    """美观打印规则检查结果（支持五级分层）。"""
    total_fail = sum(1 for r in results if r["status"] == "fail")
    total_warn = sum(1 for r in results if r["status"] == "warn")
    total_info = sum(1 for r in results if r["status"] == "info")
    total_report = sum(1 for r in results if r["status"] == "report_only")
    total_review = sum(1 for r in results if r["status"] == "manual_review")
    total_pass = sum(1 for r in results if r["status"] == "pass")

    print(f"\n{'=' * 60}")
    print(
        f"  规则引擎报告  |  fail: {total_fail}  warn: {total_warn}  info: {total_info}"
        f"  report: {total_report}  review: {total_review}  pass: {total_pass}"
    )
    print(f"{'=' * 60}")

    status_icons = {
        "pass": "[PASS]",
        "warn": "[WARN]",
        "fail": "[FAIL]",
        "info": "[INFO]",
        "report_only": "[REPT]",
        "manual_review": "[REVW]",
    }
    for r in results:
        icon = status_icons.get(r["status"], "[???]")
        source = r.get("source", "?")
        print(f"\n  {icon} {r['rule_id']} [{source}]: {len(r['violations'])} 条违规")
        for v in r["violations"][:3]:
            print(f"        {v['cargo_id']}: {v['problem'][:80]}...")
        if len(r["violations"]) > 3:
            print(f"        ... 还有 {len(r['violations']) - 3} 条")
    print(f"\n{'=' * 60}\n")


def merge_rule_results(local_results: list, external_results: list) -> list:
    """
    合并本地与外部的规则检查结果（支持五级分层）。
    冲突策略：同一 rule_id，取更严重的结果。
    严重度排序：fail(5) > manual_review(4) > warn(3) > info(2) > report_only(1) > pass(0)
    """
    severity_order = {
        "pass": 0,
        "report_only": 1,
        "info": 2,
        "warn": 3,
        "manual_review": 4,
        "fail": 5,
    }
    merged = {}
    for r in local_results + external_results:
        rid = r["rule_id"]
        if rid not in merged:
            merged[rid] = {
                "rule_id": r["rule_id"],
                "status": r["status"],
                "violations": [dict(v) for v in r.get("violations", [])],
                "source": r.get("source", "?"),
            }
        else:
            existing = merged[rid]
            if severity_order.get(r["status"], 0) > severity_order.get(existing["status"], 0):
                merged[rid]["status"] = r["status"]
                merged[rid]["violations"] = [dict(v) for v in r.get("violations", [])]
                merged[rid]["source"] = r.get("source", "?")
            else:
                merged[rid]["violations"] = existing["violations"] + [
                    dict(v) for v in r.get("violations", [])
                ]
            merged[rid]["source"] = f"{existing['source']}+{r.get('source', '?')}"
    return list(merged.values())


# ═══════════════════════════════════════════════════════════
# 单元测试
# ═══════════════════════════════════════════════════════════
if __name__ == "__main__":
    # ── 构造测试数据 ──
    cargo = pd.DataFrame(
        {
            "cargo_id": ["C001", "C002", "C003", "C004"],
            "length_cm": [40, 55, 110, 80],
            "width_cm": [30, 40, 38, 60],
            "height_cm": [25, 30, 28, 40],
            "weight_kg": [30, 8, 350, 200],
            "fragile": ["no", "yes", "no", "no"],
            "can_rotate": ["yes", "yes", "yes", "no"],
            "can_stack": ["yes", "no", "yes", "yes"],
            "unload_seq": [1, 1, 2, 2],
        }
    )

    vehicles = pd.DataFrame(
        {
            "vehicle_id": ["V001"],
            "inner_length_cm": [200],
            "inner_width_cm": [100],
            "inner_height_cm": [100],
            "max_weight_kg": [500],
        }
    )

    # 装车结果：坐标 (x,y,z) + orientation
    # 人为制造一些违规场景
    result = pd.DataFrame(
        {
            "vehicle_id": ["V001", "V001", "V001", "V001"],
            "cargo_id": ["C001", "C002", "C003", "C004"],
            "x": [0, 40, 0, 40],  # C001 和 C003 的 x 区间重叠（碰撞）
            "y": [0, 0, 40, 0],  # C002 和 C004 的 y 重叠！
            "z": [0, 25, 0, 55],  # C002 高 30→z[25,55]; C004 底在 z=55，刚好压在 C002 顶上
            "orientation": ["lwh", "lwh", "wlh", "lwh"],  # C003 旋转，C004 can_rotate=no 未旋转
            "load_seq": [1, 2, 3, 4],
            "risk_tags": ["", "", "", ""],
        }
    )

    print("=" * 60)
    print("  LoadAgent 规则引擎 — 单元测试")
    print("=" * 60)
    print("\n  测试场景设计：")
    print("  - C001+C003: x坐标有交集（碰撞）")
    print("  - C002(易碎): 上方被 C004 压住（C004 底 z=55 = C002 顶 z=55）")
    print("  - C003: 旋转了(wlh)但 can_rotate=yes，不触发 R004")
    print("  - C004: can_rotate=no 保持 lwh，不触发 R004")
    print("  - C001(seq=1)在 x=0 门口，C003(seq=2)在 x=0 深处→倒箱")

    results = run_all_checks(cargo, vehicles, result)
    print_rule_results(results)

    # ── 单独测试每个函数的边界情况 ──
    print("\n" + "=" * 60)
    print("  边界情况测试")
    print("=" * 60)

    # 测试 R001 边界：刚好不超重
    cargo_ok = cargo.copy()
    veh_ok = pd.DataFrame(
        {
            "vehicle_id": ["V001"],
            "inner_length_cm": [999],
            "inner_width_cm": [999],
            "inner_height_cm": [999],
            "max_weight_kg": [588],  # 30+8+350+200=588 刚好等于总重
        }
    )
    r = check_overweight(cargo_ok, veh_ok, result)
    print(f"  R001 刚好不超重 (588 <= 588): {r['status']}")

    # 测试 R003 边界：刚好不重叠（相邻放置）
    result_no_collision = pd.DataFrame(
        {
            "vehicle_id": ["V001", "V001"],
            "cargo_id": ["C001", "C003"],
            "x": [0, 40],  # C001 宽 30，x范围 [0,30]; C003 在 x=40，范围 [40,78] → 不重叠!
            "y": [0, 0],
            "z": [0, 0],
            "orientation": ["lwh", "lwh"],
            "load_seq": [1, 2],
            "risk_tags": ["", ""],
        }
    )
    r = check_collision(cargo, vehicles, result_no_collision)
    print(f"  R003 相邻不重叠: {r['status']}")

    # 测试 R003 边界：刚好重叠
    result_overlap = pd.DataFrame(
        {
            "vehicle_id": ["V001", "V001"],
            "cargo_id": ["C001", "C003"],
            "x": [0, 39],  # C001 x范围[0,30], C003 x范围[39,67] → 不重叠
            "y": [0, 0],
            "z": [0, 0],
            "orientation": ["lwh", "lwh"],
            "load_seq": [1, 2],
            "risk_tags": ["", ""],
        }
    )
    r = check_collision(cargo, vehicles, result_overlap)
    print(f"  R003 x=0/39（间隙 9cm，不重叠）: {r['status']}")

    # 测试 R005 边界：易碎品被正上方货物压住
    result_stacked = pd.DataFrame(
        {
            "vehicle_id": ["V001", "V001"],
            "cargo_id": ["C002", "C004"],
            "x": [0, 0],
            "y": [0, 0],  # XY 完全重叠！
            "z": [0, 30],  # C002 高 30→z[0,30]; C004 底部在 z=30，刚好压在 C002 顶上
            "orientation": ["lwh", "lwh"],
            "load_seq": [1, 2],
            "risk_tags": ["", ""],
        }
    )
    r = check_fragile_stack(cargo, vehicles, result_stacked)
    print(f"  R005 易碎品被压 (C004 在 C002 正上方): {r['status']} ({len(r['violations'])} 条)")

    # 测试 R006 边界：无倒箱风险
    result_no_block = pd.DataFrame(
        {
            "vehicle_id": ["V001", "V001"],
            "cargo_id": ["C001", "C003"],
            "x": [100, 0],  # C001(seq=1先卸)在x=100深处, C003(seq=2后卸)在x=0门口 → 倒箱!
            "y": [0, 0],
            "z": [0, 0],
            "orientation": ["lwh", "lwh"],
            "load_seq": [1, 2],
            "risk_tags": ["", ""],
        }
    )
    r = check_unload_block(cargo, vehicles, result_no_block)
    print(f"  R006 倒箱 (先卸在深处): {r['status']} ({len(r['violations'])} 条)")

    print("\n测试完成。")
