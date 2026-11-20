"""
AABB 碰撞检测模块
==================
轴对齐包围盒（Axis-Aligned Bounding Box）碰撞判定。
packing.py 和 rule_engine.py 共享此模块，确保碰撞标准一致。
"""

# ── 几何量化容差：刻意保留两个不同数值，服务两类不同问题，不得合并 ──────────────
#
# (1) 可行性口径 GEOMETRY_QUANTIZATION_TOLERANCE_CM —— 问"装箱/规则允许多少物理
#     余量"。被装箱求解器（block_space_packing / packing / bldf）与规则引擎 R003
#     直接依赖，**冻结在 0.01**：改动它会缩小可行域（1e-6 宽的壳层），使既有布局
#     失效、必须重跑。本常量是"重叠判据的**基准量化单位**（可行性口径）"，
#     **并非**全系统唯一口径来源——已知至少两处**未收敛分歧**（均属可行性/验收
#     路径，刻意不在档A′改动）：
#       - src/loadagent/domain/packing/micro_geometry_oracle.py::_overlaps（:34）
#         用**零容差**（第三套重叠谓词；仅被 application/simulation/v2_acceptance.py
#         经 solve_micro_geometry 调用，不在 004 回放路径上）；
#       - src/loadagent/domain/packing/block_space_packing.py::_r006_pair_is_blocked
#         在同一谓词内 **X 轴 1e-9 / Y 轴 aabb_overlap(0.01)** 混合容差（既有，非档A引入）。
#
# (2) 排除口径 GEOMETRY_ARTIFACT_EXCLUSION_TOLERANCE_CM —— 问"如何把显示级量化
#     artifact 排除出'重叠'判定"。仅用于"是否把货件判为重叠/剔除"的排除判据，
#     见下方常量。
GEOMETRY_QUANTIZATION_TOLERANCE_CM: float = 0.01

# 排除侧容差：仅用于几何校验的**排除判据**（决定是否把货件判为重叠/剔除）。
#
# 推导——必须严格大于 1 个量化单位：
#   artifact 的**上确界恰好等于 1 个量化单位**（0.01），且该极值**可达**（不是仅逼近）。
#   机制（2026-09-10 QA 复核更正）：**不是**"两个独立 round(x,2) 坐标之差"，而是
#   "求解器内部**已产生**的亚百分位候选坐标 + 发射层的**单次** round(x,2)"——
#     overlap = e_A - e_B，e_A = round(Y, 2) - Y，e_B = round(Y+dim, 2) - (Y+dim)
#   其中 Y 出自 _candidate_positions 的居中分支 space.x + (space.l - dx) / 2
#   （block_space_packing.py:349/351，对 2dp 输入即产生形如 …xx5 的坐标）。
#   上确界 e_A - e_B ≤ 0.005 - (-0.005) = 0.01，与旧表述的数值结论一致。
#   判定是严格 `>`，若容差取 0.01，则把判定边界**压在 artifact 极值上**，结果由
#   IEEE754 位模式决定——这一方向性结论不因机制更正而改变。
#   位模式说明（2026-09-10 更正）：下述两值**并非**"0.01 的相邻可表示 double"
#   （实测二者相距约 6144 ulp、各自距 0.01 约 5243 ulp），仅用于指认落高侧/低侧：
#     0x3f847ae147ae0000 = 0.009999999999990905  ← 004 的 7 对全部落在此侧
#     0x3f847ae147ae1800 = 0.010000000000001563
#   真正的相邻 double 是 math.nextafter(0.01, 0) = 0.009999999999999998 与
#   nextafter(0.01, 1) = 0.010000000000000002。
#   误报率口径（2026-09-10 更正；三个数各答不同问题，**勿混**）：
#     · 0.0215% = **端到端真值 flush 对**实测触发率（1288/6,000,000，喂真实谓词），
#       因为误报要求两个舍入误差**恰好同时取到** ±0.005 极值；
#     · 8.69%   = aabb_overlap 真实谓词 `v[i] + 0.01 < v[i+1]` 在 int-index 2dp 网格
#       （0–2000cm，200,000 对）上的比例——**给定该对已落在名义 1 单位边界上**；
#     · 11.27%  = 同一网格但改用**非谓词差分形式** `(v[i+1]-v[i]) > 0.01`，属高估。
#   故排除侧容差**必须严格大于 1 个量化单位**才稳健。
#
# ε = 1e-6 的依据：实测浮点噪声量级 ~1.6e-12（坐标量级 ≤ 2000cm），1e-6 留约 6 个
#   数量级裕度；同时盲区只放大 1e-6 cm（物理上 1e-8 m），可忽略。
#
# 与本文件 (1) 刻意取值不同、**不得合并**：可行性侧问"物理余量"（冻结，动它破坏
#   rerun-free），排除侧问"显示级 artifact 排除"。
#
# 反向盲区声明：真实穿透 ≤ 0.010001cm（物理上 ≤ 0.1mm）会被放行。
# 原盲区声明（真实穿透恰好 0.01cm 与 artifact 不可分）依然成立。
GEOMETRY_ARTIFACT_EXCLUSION_TOLERANCE_CM: float = GEOMETRY_QUANTIZATION_TOLERANCE_CM + 1e-6

# ── 发射层坐标精度（**非容差**：管"输出多少位"，不管"判不判重叠"）──────────────────
#
# 求解器内部按全精度计算；仅在向 result_df 发射记录时按本精度收敛。
#
# 为什么必须是 6 而不是 2（004 事故的直接成因）：
#   真值严丝合缝（间隙 0）的相邻货，在 2dp 表示下会呈现 overlap = e_A - e_B，
#   其中 e_A = round(Y,2) - Y、e_B = round(Y+dim,2) - (Y+dim)，上确界 = 0.01（可达）。
#   而两个几何容差恰好也取 0.01 量级 -> 判定边界被压在 artifact 极值上，
#   结果由 IEEE754 位模式决定（004 的 7 对全部落在 0x3f847ae147ae0000 一侧）。
#   降到 6dp 后残差 <= ~2e-7，比 0.01 低 4~5 个数量级，**结构性**消除该假重叠——
#   而不是像"把容差从 0.01 调到 0.010001"那样继续赌浮点边界（档 A 即因此被 QA 证伪）。
#
# 与上面两个常量刻意区分、**不得合并**：
#   · GEOMETRY_QUANTIZATION_TOLERANCE_CM   = 可行性口径，问"物理允许多少余量"（冻结）
#   · GEOMETRY_ARTIFACT_EXCLUSION_TOLERANCE_CM = 排除口径，问"如何排除显示级 artifact"
#   · GEOMETRY_EMISSION_DECIMALS           = 输出精度，问"坐标写几位小数"
#   E2′ 落地后 artifact 残差降至 ~2e-7，排除侧那个 +1e-6 裕度在逻辑上退役；
#   但其收口属独立批次，此处保留不动。
GEOMETRY_EMISSION_DECIMALS: int = 6


def aabb_overlap(
    a_min: float,
    a_max: float,
    b_min: float,
    b_max: float,
    tolerance: float = GEOMETRY_QUANTIZATION_TOLERANCE_CM,
) -> bool:
    """
    单轴重叠判定：区间 [a_min, a_max] 与 [b_min, b_max] 是否有交集。
    刚好接触（a_max == b_min）视为不重叠。
    引入 tolerance 容差（= GEOMETRY_QUANTIZATION_TOLERANCE_CM，默认 0.01cm）避免
    浮点/量化精度误判；该条件在数学上等价于"本轴正重叠 > tolerance"。
    这是**可行性口径**，与可视化排除判据（_positive_overlap，用排除侧容差）在
    数值上刻意略有差异：排除侧容差更大，故"排除侧判重叠" ⊆ "本函数三轴合取判重叠"。
    """
    return a_min + tolerance < b_max and b_min + tolerance < a_max


def boxes_collide(pos_a: dict, dims_a: dict, pos_b: dict, dims_b: dict) -> bool:
    """
    两个轴对齐包围盒是否碰撞。

    参数
    ----
    pos_a, pos_b : dict {"x": float, "y": float, "z": float}
        两个包围盒的起点坐标（左下前角）。
    dims_a, dims_b : dict {"dim_x": float, "dim_y": float, "dim_z": float}
        两个包围盒在 X/Y/Z 轴上的尺寸。

    返回
    ----
    bool  True=碰撞, False=不碰撞（三轴均有重叠才算碰撞）
    """
    for axis in ["x", "y", "z"]:
        a_min = pos_a[axis]
        a_max = pos_a[axis] + dims_a[f"dim_{axis}"]
        b_min = pos_b[axis]
        b_max = pos_b[axis] + dims_b[f"dim_{axis}"]
        if not aabb_overlap(a_min, a_max, b_min, b_max):
            return False
    return True
