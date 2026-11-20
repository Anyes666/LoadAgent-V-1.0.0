"""确定性运费计价引擎（陈星《考虑运营效益的商贸物流专线配载优化研究》式 3-2~3-7）。

货物五分类计价：
- 散货  ：按件（p_q · q）
- 重货  ：按重量（p_w(区间) · 总吨数）
- 轻货  ：按体积（p_v(区间) · 总体积）
- 轻重货：取 max(重量计价, 体积计价)
- 加急  ：基础运费 × (1 + 加急费率)，论文 n=10%

货物类型判定（陈星 §3.3，容重比阈值与周传涵一致）：
- 散货：① 单个单元(重量<20kg 或 体积<1m³) 且 数量<10；或 ② 总重<20kg 或 总体积<1m³
- 整货：容重比 r = 总体积(m³)/总重(t)：<1.5 重货；>4 轻货；1.5~4 轻重货

缺省运价表为论文 LY-BJ/LY-DZ 口径（模拟参数，待真实报价替换）。
"""

from __future__ import annotations

# 货物类型常量
CARGO_TYPE_BULK = "散货"
CARGO_TYPE_HEAVY = "重货"
CARGO_TYPE_LIGHT = "轻货"
CARGO_TYPE_MIXED = "轻重货"

# 容重比阈值（m³/t），两篇论文一致
DENSITY_HEAVY_THRESHOLD = 1.5
DENSITY_LIGHT_THRESHOLD = 4.0

# 散货判定阈值（陈星 §3.3）
BULK_UNIT_WEIGHT_KG = 20.0
BULK_UNIT_VOLUME_M3 = 1.0
BULK_UNIT_COUNT = 10

# 缺省运价表：论文 LY-BJ（周传涵表 6-6）+ LY-DZ（陈星表 3-2）口径一致
DEFAULT_RATE_TABLE = {
    "bulk_per_piece_yuan": 8.0,
    "heavy_rate_by_total_kg": [
        (20, 232.0),
        (80, 218.0),
        (300, 187.0),
        (500, 182.0),
        (800, 172.0),
        (3000, 156.0),
        (None, 130.0),
    ],
    "light_rate_by_total_m3": [
        (5.0, 52.0),
        (None, 47.0),
    ],
    "urgent_surcharge_ratio": 0.10,
}


def _to_float(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _tier_rate(total: float, tiers: list) -> float:
    """按区间递减价目取单价：tiers 为 [(上限, 单价), ...]，上限 None 表示其余。"""
    for limit, rate in tiers:
        if limit is None or total <= limit:
            return rate
    return tiers[-1][1]


def classify_cargo_type(
    *,
    unit_weight_kg: float,
    unit_volume_m3: float,
    quantity: int,
    total_weight_kg: float | None = None,
    total_volume_m3: float | None = None,
) -> str:
    """判定货物类型（散货/重货/轻货/轻重货）。

    total_weight_kg / total_volume_m3 缺省时按 unit × quantity 计算。
    """
    tw = _to_float(total_weight_kg, _to_float(unit_weight_kg) * int(quantity or 0))
    tv = _to_float(total_volume_m3, _to_float(unit_volume_m3) * int(quantity or 0))
    uw = _to_float(unit_weight_kg)
    uv = _to_float(unit_volume_m3)
    qty = int(quantity or 0)

    # 散货判定（满足其一）
    cond_a = (uw < BULK_UNIT_WEIGHT_KG or uv < BULK_UNIT_VOLUME_M3) and qty < BULK_UNIT_COUNT
    cond_b = tw < BULK_UNIT_WEIGHT_KG or tv < BULK_UNIT_VOLUME_M3
    if cond_a or cond_b:
        return CARGO_TYPE_BULK

    # 整货：按容重比 r = m³ / t
    ton = tw / 1000.0
    if ton <= 0:
        return CARGO_TYPE_HEAVY
    ratio = tv / ton
    if ratio < DENSITY_HEAVY_THRESHOLD:
        return CARGO_TYPE_HEAVY
    if ratio > DENSITY_LIGHT_THRESHOLD:
        return CARGO_TYPE_LIGHT
    return CARGO_TYPE_MIXED


def _round2(value: float) -> float:
    return round(value + 0.0, 2)


def price_order(order: dict, rate_table: dict | None = None) -> dict:
    """计算单个订单运费。

    order 字段：
    - unit_weight_kg / unit_volume_m3 / quantity：单件重量(kg)/体积(m³)/件数
    - urgent：bool 或 'yes'/'加急' 等，是否加急
    - freight_currency：可选，直接给定的订单运费（元）；缺省则按计价引擎推导
    - total_weight_kg / total_volume_m3：可选覆盖（缺省按 unit × quantity）

    返回 {category, basis, pp, p, urgent_surcharge_yuan}，金额保留两位小数。
    """
    table = rate_table or DEFAULT_RATE_TABLE
    urgent = bool(order.get("urgent")) or str(order.get("urgent", "")).strip().lower() in (
        "yes",
        "true",
        "1",
        "加急",
    )
    qty = int(order.get("quantity") or 0)
    uw = _to_float(order.get("unit_weight_kg"))
    uv = _to_float(order.get("unit_volume_m3"))
    tw = _to_float(order.get("total_weight_kg"), uw * qty)
    tv = _to_float(order.get("total_volume_m3"), uv * qty)

    direct = order.get("freight_currency")
    if direct not in (None, ""):
        # 订单自带运费：视为最终运费（含加急与否由数据方定价），不再叠加加急费
        pp = _to_float(direct)
        category = classify_cargo_type(
            unit_weight_kg=uw,
            unit_volume_m3=uv,
            quantity=qty,
            total_weight_kg=tw,
            total_volume_m3=tv,
        )
        return {
            "category": category,
            "basis": "direct",
            "pp": _round2(pp),
            "p": _round2(pp),
            "urgent_surcharge_yuan": 0.0,
        }

    category = classify_cargo_type(
        unit_weight_kg=uw,
        unit_volume_m3=uv,
        quantity=qty,
        total_weight_kg=tw,
        total_volume_m3=tv,
    )
    if category == CARGO_TYPE_BULK:
        pp = table.get("bulk_per_piece_yuan", 0.0) * qty
        basis = "per_piece"
    elif category == CARGO_TYPE_HEAVY:
        rate = _tier_rate(tw, table["heavy_rate_by_total_kg"])
        pp = rate * (tw / 1000.0)
        basis = "per_weight"
    elif category == CARGO_TYPE_LIGHT:
        rate = _tier_rate(tv, table["light_rate_by_total_m3"])
        pp = rate * tv
        basis = "per_volume"
    else:  # 轻重货
        w_rate = _tier_rate(tw, table["heavy_rate_by_total_kg"])
        v_rate = _tier_rate(tv, table["light_rate_by_total_m3"])
        pp = max(w_rate * (tw / 1000.0), v_rate * tv)
        basis = "max_weight_volume"

    surcharge = pp * table.get("urgent_surcharge_ratio", 0.0) if urgent else 0.0
    p = pp + surcharge
    return {
        "category": category,
        "basis": basis,
        "pp": _round2(pp),
        "p": _round2(p),
        "urgent_surcharge_yuan": _round2(surcharge),
    }
