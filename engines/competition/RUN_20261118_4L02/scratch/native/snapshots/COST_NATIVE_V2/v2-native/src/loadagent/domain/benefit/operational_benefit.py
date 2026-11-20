"""运营效益汇总（确定性）。

汇总一批发运单的收入 / 成本 / 回程收益 / 效益与双资源利用率、车货容重差。
决策打分由动态决策引擎逐候选内联计算，本模块只做最终汇总（供报告与对照用）。
"""

from __future__ import annotations


def _f(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def evaluate(dispatches: list[dict], *, include_backhaul: bool = False) -> dict:
    """dispatches: list[dict]，每项含 revenue/cost/backhaul_revenue(可选)/
    volume_utilization/weight_utilization/density_gap(可选)。"""
    n = len(dispatches)
    revenue = sum(_f(d.get("revenue")) for d in dispatches)
    cost = sum(_f(d.get("cost")) for d in dispatches)
    backhaul = sum(_f(d.get("backhaul_revenue")) for d in dispatches) if include_backhaul else 0.0
    benefit = revenue + backhaul - cost

    vu = [_f(d.get("volume_utilization")) for d in dispatches]
    wu = [_f(d.get("weight_utilization")) for d in dispatches]
    dg = [_f(d.get("density_gap")) for d in dispatches if d.get("density_gap") is not None]

    def _avg(xs):
        return round(sum(xs) / len(xs), 4) if xs else 0.0

    return {
        "dispatch_count": n,
        "revenue": round(revenue, 2),
        "vehicle_cost": round(cost, 2),
        "backhaul_revenue": round(backhaul, 2),
        "benefit": round(benefit, 2),
        "forced_dispatch_count": sum(bool(d.get("forced")) for d in dispatches),
        "negative_benefit_dispatch_count": sum(
            _f(d.get("benefit")) < 0 for d in dispatches if d.get("benefit") is not None
        ),
        "forced_negative_benefit_total": round(
            sum(
                _f(d["benefit"])
                for d in dispatches
                if d.get("forced") and d.get("benefit") is not None and _f(d["benefit"]) < 0
            ),
            2,
        ),
        "avg_volume_utilization": _avg(vu),
        "avg_weight_utilization": _avg(wu),
        "avg_density_gap": _avg(dg),
    }
