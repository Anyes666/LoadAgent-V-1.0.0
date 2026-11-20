"""确定性车辆成本与回程收益核算（陈星式 3-8~3-13 + 周传涵式 7-9）。

车辆成本双轨：
- quote（报价直读为主）：按"车型 × 线路"报价表读取平均/最低/最高报价。
- model（论文成本模型，校验/回退）：
    C = 人工 + 油耗 + 高速 + 维护保险
    人工   = 司机费率(元/km) × 距离
    油耗   = (满载油耗 + 空载油耗)/100 × 距离 × 油价
    高速   = 高速费率(元/km) × 距离
    维护保险 = 年维护保险费 / 365

回程期望收益（周传涵式 7-9）：E(R) = 回程概率 g × 回程固定收益 R，按线路绑定。

复算说明（论文内部舍入不一致，实现前已留档）：
- 论文报"人工 333.33 元"，与其自述"司机 0.97 元/km"（0.97×345=334.65）不一致；
- 论文报 9.6m 车总成本 2183.31，但按四项加总 333.33+172.50+1595.28+82.19=2183.30。
本模块按论文给出的**费率参数**重算，单测用 pytest.approx(..., abs=0.05) 容差。
"""

from __future__ import annotations


def _f(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _r2(value: float) -> float:
    return round(value + 0.0, 2)


def model_vehicle_cost(vehicle: dict, lane: dict, cost_params: dict | None = None) -> dict:
    """论文 4 项成本模型（按费率重算）。

    vehicle: dict（含 vehicle_type；cost_params 可内联或经 cost_params 传入）
    lane: dict（含 distance_km）
    cost_params: {driver_rate_yuan_km, fuel_full_l100km, fuel_empty_l100km,
                  fuel_price_yuan_l, road_rate_yuan_km, annual_maintenance_yuan}
    """
    params = cost_params or vehicle.get("cost_params") or {}
    d = _f(lane.get("distance_km"))
    salary = _f(params.get("driver_rate_yuan_km")) * d
    fuel = (
        ((_f(params.get("fuel_full_l100km")) + _f(params.get("fuel_empty_l100km"))) / 100.0)
        * d
        * _f(params.get("fuel_price_yuan_l"))
    )
    road = _f(params.get("road_rate_yuan_km")) * d
    maintenance = _f(params.get("annual_maintenance_yuan")) / 365.0
    total = salary + fuel + road + maintenance
    return {
        "salary_yuan": _r2(salary),
        "fuel_yuan": _r2(fuel),
        "road_yuan": _r2(road),
        "maintenance_yuan": _r2(maintenance),
        "total_yuan": _r2(total),
    }


def quote_vehicle_cost(vehicle: dict, lane: dict, quote_table: dict | None = None) -> dict:
    """按车型×线路报价表读成本。quote_table[(vehicle_type, lane_id)] = {avg,min,max,source}。

    最低/最高报价缺失时返回 None（而非 0），避免误读为 0 元报价。
    """
    key = (vehicle.get("vehicle_type"), lane.get("lane_id"))
    entry = (quote_table or {}).get(key)
    if entry is None:
        # 回退：报价表缺失时用内联 quote 字段
        entry = vehicle.get("quote") or {}

    def _opt(value):
        return _r2(_f(value)) if value is not None else None

    return {
        "quote_avg_yuan": _r2(_f(entry.get("avg"))),
        "quote_min_yuan": _opt(entry.get("min")),
        "quote_max_yuan": _opt(entry.get("max")),
        "quote_source": entry.get("source", ""),
    }


def vehicle_cost(
    vehicle: dict,
    lane: dict,
    *,
    mode: str = "quote",
    quote_table: dict | None = None,
    cost_params: dict | None = None,
) -> dict:
    """统一入口：mode="quote" 读报价；mode="model" 算成本模型。返回含 cost_yuan。"""
    if mode == "model":
        model = model_vehicle_cost(vehicle, lane, cost_params)
        return {**model, "cost_yuan": model["total_yuan"], "cost_mode": "model"}
    quote = quote_vehicle_cost(vehicle, lane, quote_table)
    return {**quote, "cost_yuan": quote["quote_avg_yuan"], "cost_mode": "quote"}


def backhaul_expected(lane: dict, *, enabled: bool = True) -> float:
    """回程期望收益 E(R) = g × R。未启用或缺参时返回 0（等价现状）。"""
    if not enabled:
        return 0.0
    return _r2(_f(lane.get("backhaul_probability")) * _f(lane.get("backhaul_revenue_mean")))


def reconcile_quote_vs_model(quote_avg: float, model_total: float) -> dict:
    """报价与模型成本对账（两套可对账的校验结果）。"""
    quote_avg = _f(quote_avg)
    model_total = _f(model_total)
    diff = quote_avg - model_total
    rel = (diff / model_total) if model_total else 0.0
    return {
        "quote_avg_yuan": _r2(quote_avg),
        "model_total_yuan": _r2(model_total),
        "abs_diff_yuan": _r2(diff),
        "rel_diff": _r2(rel),
    }
