"""
LoadAgent 货物排序模块
======================
装箱算法第一步：对货物排序。排序策略直接影响装载效果。
"""

import pandas as pd

from src.loadagent.domain.packing.input_validation import parse_bool


# ── 辅助：向量化计算体积（比 apply(axis=1) 快 10-50 倍） ──
def _add_volume_column(df: pd.DataFrame) -> pd.DataFrame:
    """向量化计算体积列（cm³），替代逐行 _calc_volume apply 调用。"""
    cols = ["length_cm", "width_cm", "height_cm"]
    for c in cols:
        if c not in df.columns:
            df[c] = 0.0
    df["volume_cm3"] = (
        pd.to_numeric(df["length_cm"], errors="coerce").fillna(0)
        * pd.to_numeric(df["width_cm"], errors="coerce").fillna(0)
        * pd.to_numeric(df["height_cm"], errors="coerce").fillna(0)
    )
    return df


def _get_unload_seq(df: pd.DataFrame) -> str:
    """获取卸货顺序列的列名：优先 unload_seq，否则 destination_seq，否则用默认值。"""
    if "unload_seq" in df.columns:
        return "unload_seq"
    if "destination_seq" in df.columns:
        df["_seq_temp"] = pd.to_numeric(df["destination_seq"], errors="coerce").fillna(0)
        return "_seq_temp"
    # 都不存在：创建全 0 列
    df["_seq_temp"] = 0
    return "_seq_temp"


def _cleanup_seq_col(result: pd.DataFrame) -> pd.DataFrame:
    """清理排序过程中创建的临时 seq 列。"""
    for col in ["_seq_temp", "_fragile_sort", "_is_fragile"]:
        if col in result.columns:
            result = result.drop(columns=[col])
    return result


# ═══════════════════════════════════════════════════════════
# 策略 1：default — 后送先装 + 重货优先 + 大件优先 + 易碎置后
# ═══════════════════════════════════════════════════════════
def sort_default(df: pd.DataFrame) -> pd.DataFrame:
    """
    默认排序策略（推荐用于贪心装箱）。

    排序优先级（从高到低）：
    1. unload_seq/destination_seq 降序 —— 后卸的货先装（放车厢深处），实现「后送先装」
    2. fragile 升序   —— 易碎品在同组内后装（放顶层），避免被压
    3. weight_kg 降序 —— 重的先装（放底层），降低重心
    4. volume 降序    —— 体积大的先装（更容易利用连续空间，减少碎片）

    返回
    ----
    pd.DataFrame  排序后的货物表（新增 volume_cm3, sort_order 两列）。
    """
    result = df.copy()
    # 向量化计算体积列
    result = _add_volume_column(result)
    # fragile 转为排序用的数值：no=0 先装, yes=1 后装
    result["_fragile_sort"] = result["fragile"].map(lambda value: int(parse_bool(value)))

    seq_col = _get_unload_seq(result)
    result = result.sort_values(
        by=[seq_col, "_fragile_sort", "weight_kg", "volume_cm3"],
        ascending=[False, True, False, False],  # seq降序 fragile升序(no先) 重降序 体降序
    ).reset_index(drop=True)

    result["sort_order"] = range(1, len(result) + 1)
    result = _cleanup_seq_col(result)
    return result


# ═══════════════════════════════════════════════════════════
# 策略 2：heavy_first — 纯重量优先（忽略卸货顺序）
# ═══════════════════════════════════════════════════════════
def sort_heavy_first(df: pd.DataFrame) -> pd.DataFrame:
    """
    纯重量优先策略：最重的先装，不考虑卸货顺序。
    适用于单目的地或无卸货顺序约束的场景。
    """
    result = df.copy()
    result = _add_volume_column(result)
    result = result.sort_values(
        by=["weight_kg", "volume_cm3"],
        ascending=[False, False],
    ).reset_index(drop=True)
    result["sort_order"] = range(1, len(result) + 1)
    return result


# ═══════════════════════════════════════════════════════════
# 策略 3：volume_first — 体积优先
# ═══════════════════════════════════════════════════════════
def sort_volume_first(df: pd.DataFrame) -> pd.DataFrame:
    """
    体积优先策略：最大的先装，适合轻泡货为主的场景。
    """
    result = df.copy()
    result = _add_volume_column(result)
    seq_col = _get_unload_seq(result)
    result = result.sort_values(
        by=[seq_col, "volume_cm3", "weight_kg"],
        ascending=[False, False, False],
    ).reset_index(drop=True)
    result["sort_order"] = range(1, len(result) + 1)
    result = _cleanup_seq_col(result)
    return result


# ═══════════════════════════════════════════════════════════
# 策略 4：fragile_last — 易碎品最后装（确保在顶层）
# ═══════════════════════════════════════════════════════════
def sort_fragile_last(df: pd.DataFrame) -> pd.DataFrame:
    """
    易碎品在同一卸货顺序组内后装策略。
    每个卸货顺序组内先装非易碎品（按重量降序），再装易碎品（按重量降序）。
    该策略不改变卸货顺序，因此不保证易碎品在全车最上层。
    """
    result = df.copy()
    result = _add_volume_column(result)
    result["_is_fragile"] = result["fragile"].map(lambda value: int(parse_bool(value)))

    seq_col = _get_unload_seq(result)
    result = result.sort_values(
        by=[seq_col, "_is_fragile", "weight_kg", "volume_cm3"],
        ascending=[False, True, False, False],
    ).reset_index(drop=True)

    result["sort_order"] = range(1, len(result) + 1)
    result = _cleanup_seq_col(result)
    return result


# ═══════════════════════════════════════════════════════════
# 策略 5：density_balance — 容重比平衡排序（陈星论文核心）
# ═══════════════════════════════════════════════════════════
def sort_density_balance(df: pd.DataFrame, vehicle_row: dict = None) -> pd.DataFrame:
    """
    容重比平衡排序策略。
    来源：陈星《考虑运营效益的商贸物流专线配载优化研究》

    核心思想：计算每件货物的容重比（体积/重量），按与车厢理论容重比的
    差值 |δ| 升序排列——差值越小越优先装车，使体积和重量同时趋近最优。
    """
    result = df.copy()
    result = _add_volume_column(result)

    # 计算容重比（m³/t），避免除零
    weight_tons = (
        pd.to_numeric(result["weight_kg"], errors="coerce").fillna(0).div(1000).clip(lower=0.01)
    )
    result["_density"] = result["volume_cm3"].div(1e6).div(weight_tons)

    # 目标容重比：优先用传入的车厢参数，否则用默认值
    if vehicle_row is not None:
        v_vol = (
            vehicle_row.get("inner_length_cm", 960)
            * vehicle_row.get("inner_width_cm", 240)
            * vehicle_row.get("inner_height_cm", 250)
        )
        v_w = vehicle_row.get("max_weight_kg", 14000)
        target_density = (v_vol / 1e6) / max(v_w / 1000, 0.01)
    else:
        target_density = 4.0  # 默认：轻重货临界值（陈星论文阈值）

    # 差值越小越优先
    result["_delta"] = abs(result["_density"] - target_density)

    seq_col = _get_unload_seq(result)
    result = result.sort_values(
        by=[seq_col, "_delta", "weight_kg"],
        ascending=[False, True, False],
    ).reset_index(drop=True)

    result["sort_order"] = range(1, len(result) + 1)
    result = result.drop(columns=["_density", "_delta"])
    result = _cleanup_seq_col(result)
    return result


# ═══════════════════════════════════════════════════════════
# 统一入口
# ═══════════════════════════════════════════════════════════


# ═══════════════════════════════════════════════════════════
# 策略 6：conflict_priority — 冲突优先级链排序
# ═══════════════════════════════════════════════════════════
def sort_conflict_priority(df: pd.DataFrame, vehicle_row: dict = None) -> pd.DataFrame:
    """
    冲突优先级链排序（参考新版 agent system-集成.py 的 ConflictResolver）。
    当多种规则对同一货物给出不同排序建议时，按优先级链裁决：

    优先级（越靠前越先装）：
    1. 非危险品优先于危险品（危险品最后装，放车厢外侧）
    2. 非易碎品优先于易碎品（易碎品后装，放上层）
    3. 后卸目的地优先装（unload_seq 降序）
    4. 密度大（重货）优先装（降低重心）
    5. 非液体优先于液体（液体后装，直立放置）
    6. 体积大优先装（减少空间碎片）
    7. 装载优先级高（priority 数值大）优先装

    与新版 ConflictResolver 的差异：
    - 使用 pandas 排序键实现，避免 cmp_to_key 在大数据量下过慢。
    - 危险品/易碎品/液体通过 category 字段识别；
      若数据仍用 fragile 字段，fragile=yes 等效于 category="易碎品"。
    """
    result = df.copy()
    result = _add_volume_column(result)

    def _category(row):
        cat = str(row.get("category", "")).strip()
        if cat:
            return cat
        return "易碎品" if parse_bool(row.get("fragile", "no")) else "普通货物"

    result["_category"] = result.apply(_category, axis=1)
    result["_is_hazardous"] = (result["_category"] == "危险品").astype(int)
    result["_is_fragile"] = (result["_category"] == "易碎品").astype(int)
    result["_is_liquid"] = (result["_category"] == "液体").astype(int)

    # 密度：kg / cm³，避免除零
    result["_density"] = result.apply(
        lambda r: float(r["weight_kg"]) / max(float(r["volume_cm3"]), 1.0),
        axis=1,
    )
    if "priority" in result.columns:
        result["_priority"] = pd.to_numeric(result["priority"], errors="coerce").fillna(2)
    else:
        result["_priority"] = 2
    if "unload_seq" in result.columns:
        result["_unload_seq"] = pd.to_numeric(result["unload_seq"], errors="coerce").fillna(0)
    else:
        result["_unload_seq"] = 0

    result = result.sort_values(
        by=[
            "_is_hazardous",  # 升序：非危险品 0 在前，危险品 1 在后
            "_is_fragile",  # 升序：非易碎品 0 在前，易碎品 1 在后
            "_unload_seq",  # 降序：后卸的 seq 大在前
            "_is_liquid",  # 升序：非液体 0 在前，液体 1 在后
            "_density",  # 降序：密度大在前
            "volume_cm3",  # 降序：体积大在前
            "_priority",  # 降序：priority 大在前
        ],
        ascending=[True, True, False, True, False, False, False],
    ).reset_index(drop=True)

    result["sort_order"] = range(1, len(result) + 1)
    result = result.drop(
        columns=[
            "_category",
            "_is_hazardous",
            "_is_fragile",
            "_is_liquid",
            "_density",
            "_priority",
            "_unload_seq",
        ],
        errors="ignore",
    )
    return result


def sort_destination_lifo(df: pd.DataFrame, vehicle_row: dict = None) -> pd.DataFrame:
    """Sort for block-space packing: early unload first, then heavy/large."""
    result = df.copy()
    result = _add_volume_column(result)
    seq_col = _get_unload_seq(result)
    if "fragile" in result.columns:
        result["_fragile_sort"] = result["fragile"].apply(lambda value: int(parse_bool(value)))
    else:
        result["_fragile_sort"] = 0
    result = result.sort_values(
        by=[seq_col, "_fragile_sort", "weight_kg", "volume_cm3"],
        ascending=[True, True, False, False],
    ).reset_index(drop=True)
    result["sort_order"] = range(1, len(result) + 1)
    result = _cleanup_seq_col(result)
    return result


def sort_protected_layers(df: pd.DataFrame, vehicle_row: dict = None) -> pd.DataFrame:
    """Order cargo for a protected-top staged pass.

    The staged solver needs a bounded middle layer so that protected cargo can
    be placed before ordinary cargo consumes the upper band.  The marker is
    intentionally internal and is removed by the solver before reporting.
    """
    del vehicle_row
    result = df.copy()
    if "cargo_class" not in result.columns:
        result["cargo_class"] = "M"
    if "category" not in result.columns:
        result["category"] = ""
    cargo_class = result["cargo_class"].astype(str)
    protected_count = int(cargo_class.isin({"N", "S"}).sum())
    middle = result.loc[cargo_class.eq("M")].copy()
    middle["_height"] = pd.to_numeric(middle.get("height_cm"), errors="coerce").fillna(0.0)
    middle = middle.sort_values(
        ["_height", "weight_kg", "cargo_id"],
        ascending=[False, False, True],
        kind="mergesort",
    )
    middle_ids = set(middle.head(protected_count)["cargo_id"].astype(str))
    cargo_ids = result["cargo_id"].astype(str)
    result["_protected_layer_role"] = "rest"
    result.loc[cargo_class.eq("F"), "_protected_layer_role"] = "floor"
    result.loc[cargo_ids.isin(middle_ids), "_protected_layer_role"] = "middle"
    result.loc[cargo_class.isin({"N", "S"}), "_protected_layer_role"] = "protected"
    result.loc[cargo_ids.isin(middle_ids), "category"] = "__protected_middle__"
    role_rank = {"floor": 0, "middle": 1, "protected": 2, "rest": 3}
    result["_protected_layer_rank"] = result["_protected_layer_role"].map(role_rank)
    result["_protected_height"] = pd.to_numeric(result.get("height_cm"), errors="coerce").fillna(
        0.0
    )
    result.loc[result["_protected_layer_role"].eq("middle"), "_protected_height"] *= -1
    result = result.sort_values(
        ["_protected_layer_rank", "_protected_height", "cargo_id"],
        ascending=[True, True, True],
        kind="mergesort",
    ).reset_index(drop=True)
    result["sort_order"] = range(1, len(result) + 1)
    return result.drop(
        columns=["_height", "_protected_layer_role", "_protected_layer_rank", "_protected_height"],
        errors="ignore",
    )


def sort_protected_layers_full_middle(df: pd.DataFrame, vehicle_row: dict = None) -> pd.DataFrame:
    """Use every ordinary M-class item in the bounded middle pass.

    Large batches often contain repeated M-class cartons. Leaving the repeated
    cartons for the final pass fragments the remaining spaces after protected
    cargo is placed. F/N/S ordering and the solver's hard safety checks remain
    unchanged; this strategy only broadens the deterministic middle-pass set.
    """
    result = sort_protected_layers(df, vehicle_row=vehicle_row)
    cargo_class = result["cargo_class"].astype(str)
    result.loc[cargo_class.eq("M"), "category"] = "__protected_middle__"
    return result


STRATEGIES = {
    "default": sort_default,
    "heavy_first": sort_heavy_first,
    "volume_first": sort_volume_first,
    "fragile_last": sort_fragile_last,
    "density_balance": sort_density_balance,
    "destination_lifo": sort_destination_lifo,
    "protected_layers": sort_protected_layers,
    "protected_layers_full_middle": sort_protected_layers_full_middle,
    "conflict_priority": sort_conflict_priority,
}


def sort_cargo(
    df: pd.DataFrame, strategy: str = "default", vehicle_row: dict = None
) -> pd.DataFrame:
    """
    货物排序统一入口。

    参数
    ----
    df : pd.DataFrame
        货物表。
    strategy : str
        排序策略名称：
        - "default"         后送先装 + 重货优先（推荐）
        - "heavy_first"     纯重量优先
        - "volume_first"    体积优先
        - "fragile_last"    易碎品强制最后装
        - "conflict_priority" 冲突优先级链（参考新版 agent 集成，需 category/liquid 字段）
    vehicle_row : dict or None
        车辆参数（仅 density_balance 策略使用）。含 inner_length_cm/inner_width_cm/
        inner_height_cm/max_weight_kg。None 时使用默认容重比 4.0。

    返回
    ----
    pd.DataFrame  排序后的货物表，新增 volume_cm3 和 sort_order 列。
    """
    if strategy not in STRATEGIES:
        raise ValueError(f"未知排序策略：'{strategy}'。可选：{list(STRATEGIES.keys())}")
    fn = STRATEGIES[strategy]
    if strategy in ("density_balance", "conflict_priority"):
        return fn(df, vehicle_row=vehicle_row)
    return fn(df)


def explain_order(df: pd.DataFrame) -> None:
    """
    解释排序结果：打印每件货物的排序原因。
    """
    print(
        f"\n{'货物':<6} {'卸货站':<6} {'seq':<4} {'易碎':<5} {'重量kg':<8} {'体积m3':<10} {'排序号':<6} {'为什么排这里'}"
    )
    print(f"{'─' * 80}")

    dest_names = {
        1: "济南",
        2: "徐州",
        3: "南京",
        4: "上海",
        5: "石家庄",
        6: "郑州",
        7: "武汉",
        8: "太原",
        9: "西安",
    }

    for _, row in df.iterrows():
        cid = row.get("cargo_id", "?")
        seq = int(row.get("unload_seq", 0))
        dest = dest_names.get(seq, f"站{seq}")
        fragile = "是" if parse_bool(row.get("fragile", "no")) else "否"
        w = row.get("weight_kg", 0)
        v = row.get("volume_cm3", 0) / 1_000_000  # cm3 → m3
        order = row.get("sort_order", "?")

        # 生成排序原因
        reasons = []
        reasons.append(f"seq={seq}({dest})")
        if fragile == "是":
            reasons.append("易碎品置后")
        reasons.append(f"{w}kg")
        reasons.append(f"{v:.3f}m3")

        print(
            f"  {cid:<6} {dest:<6} {seq:<4} {fragile:<5} {w:<8} {v:<10.3f} {order:<6} {' -> '.join(reasons)}"
        )


# ═══════════════════════════════════════════════════════════
# 测试
# ═══════════════════════════════════════════════════════════
if __name__ == "__main__":
    # 构造 10 件混合货物：3 个卸货站，重/轻/易碎混合
    test_cargo = pd.DataFrame(
        {
            "cargo_id": ["C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08", "C09", "C10"],
            "length_cm": [80, 70, 90, 60, 100, 75, 85, 65, 95, 55],
            "width_cm": [50, 45, 55, 40, 60, 50, 50, 45, 55, 40],
            "height_cm": [40, 35, 45, 30, 50, 40, 45, 35, 50, 30],
            "weight_kg": [300, 200, 400, 150, 500, 250, 350, 180, 80, 120],
            "fragile": ["no", "yes", "no", "no", "no", "yes", "no", "no", "yes", "yes"],
            "unload_seq": [3, 1, 3, 2, 3, 2, 1, 1, 2, 1],
            #               上海  济南   上海  南京  上海  南京  济南  济南  南京   济南
        }
    )

    print("=" * 80)
    print("  LoadAgent 货物排序 — 第18周测试")
    print("=" * 80)
    print("\n  原始货物 (10件，3个卸货站)：")
    print(f"  济南(seq=1): C02 C07 C08 C10")
    print(f"  南京(seq=2): C04 C06 C09(易碎)")
    print(f"  上海(seq=3): C01 C03 C05")
    print(f"  其中易碎: C02 C06 C09 C10")

    # ── 测试 1：default 策略 ──
    print("\n\n>>> 策略 1：default（后送先装 + 重货优先 + 大件优先 + 易碎置后）")
    sorted1 = sort_cargo(test_cargo, "default")
    explain_order(sorted1)

    print("\n  排序逻辑验证：")
    print(
        "  ① 是否按 unload_seq 降序？",
        "是" if sorted1["unload_seq"].is_monotonic_decreasing else "否",
    )
    # 同 seq 内 fragile 先 no 后 yes
    for seq_val in sorted1["unload_seq"].unique():
        subset = sorted1[sorted1["unload_seq"] == seq_val]
        fragile_vals = subset["fragile"].tolist()
        no_count = sum(1 for f in fragile_vals if f == "no")
        yes_count = sum(1 for f in fragile_vals if f == "yes")
        print(f"  seq={seq_val}: {len(subset)}件, fragile=no先({no_count}件)→yes后({yes_count}件)")

    # ── 测试 2：fragile_last 策略 ──
    print("\n\n>>> 策略 2：fragile_last（易碎品强制最后装）")
    sorted2 = sort_cargo(test_cargo, "fragile_last")
    explain_order(sorted2)

    # ── 测试 3：heavy_first 策略 ──
    print("\n\n>>> 策略 3：heavy_first（纯重量优先）")
    sorted3 = sort_cargo(test_cargo, "heavy_first")
    explain_order(sorted3)

    # ── 测试 4：策略切换 ──
    print("\n\n>>> 测试 4：策略切换")
    all_strategies = ["default", "heavy_first", "volume_first", "fragile_last"]
    for s in all_strategies:
        result = sort_cargo(test_cargo, s)
        # 取前 3 件
        top3 = result.head(3)["cargo_id"].tolist()
        print(f"  {s:<15} 前3件: {top3}")

    print(f"\n{'=' * 80}")
    print("  测试完成")
    print(f"{'=' * 80}")
