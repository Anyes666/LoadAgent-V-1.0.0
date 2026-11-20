"""CP-SAT 多日可延时发运模型（M3，周传涵式 28 + 约束 22-26 的精确版）。

把每个订单分配到"到达日或次日"发运并选车，最小化车辆成本（收入=全部发运，固定）。
- deferrable=True：普通货最多延 1 日（可延时发运）；
- deferrable=False：所有货当日必发（即时发运，论文基线）。
"""

from __future__ import annotations

import time

from ortools.sat.python import cp_model

VOL_SCALE = 100
W_SCALE = 10
MONEY_SCALE = 100


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def solve_multiday(
    orders,
    fleet,
    *,
    days=None,
    deferrable=True,
    include_backhaul=False,
    lane=None,
    time_limit_s=20.0,
    max_vehicles_per_type=5,
):
    """orders: list[dict]，含 order_id, arrival_day, max_delay_days, urgent,
    freight_currency, total_volume_m3, total_weight_kg。"""
    if not orders:
        return {
            "status": "EMPTY",
            "benefit": 0.0,
            "cost": 0.0,
            "gap": None,
            "wall_time_s": 0.0,
            "plan": {},
            "deferred_count": 0,
        }
    if days is None:
        days = max(int(o["arrival_day"]) for o in orders)

    vehicles = []
    for d in range(1, days + 1):
        for vt in fleet:
            cost = _f((vt.get("quote") or {}).get("avg"))
            for k in range(max_vehicles_per_type):
                vehicles.append(
                    {
                        "day": d,
                        "vid": f"D{d}-{vt.get('vehicle_type_id')}-{k + 1}",
                        "type": vt.get("vehicle_type"),
                        "type_id": vt.get("vehicle_type_id"),
                        "V": _f(vt.get("volume_m3")),
                        "W": _f(vt.get("max_weight_kg")),
                        "cost": cost,
                    }
                )
    M, N = len(vehicles), len(orders)
    by_day = {d: [k for k in range(M) if vehicles[k]["day"] == d] for d in range(1, days + 1)}
    vol = [int(round(_f(o["total_volume_m3"]) * VOL_SCALE)) for o in orders]
    wgt = [int(round(_f(o["total_weight_kg"]) * W_SCALE)) for o in orders]
    frt = [int(round(_f(o["freight_currency"]) * MONEY_SCALE)) for o in orders]

    model = cp_model.CpModel()
    y = [model.NewBoolVar(f"y_{vehicles[k]['vid']}") for k in range(M)]
    x = {}
    for i, o in enumerate(orders):
        ad = int(o["arrival_day"])
        urgent = bool(o.get("urgent"))
        if urgent or not deferrable:
            window = (ad, ad)
        else:
            window = (ad, min(ad + int(o.get("max_delay_days", 1)), days))
        for d in range(window[0], window[1] + 1):
            for k in by_day[d]:
                x[(i, k)] = model.NewBoolVar(f"x_{i}_{k}")

    for k, v in enumerate(vehicles):
        cap_v = int(round(v["V"] * VOL_SCALE))
        cap_w = int(round(v["W"] * W_SCALE))
        model.Add(sum(x[(i, k)] * vol[i] for i in range(N) if (i, k) in x) <= cap_v * y[k])
        model.Add(sum(x[(i, k)] * wgt[i] for i in range(N) if (i, k) in x) <= cap_w * y[k])
    for i in range(N):
        vars_i = [x[(i, k)] for k in range(M) if (i, k) in x]
        model.Add(sum(vars_i) == 1)
    for (i, k), var in x.items():
        model.Add(var <= y[k])

    revenue = sum(x[(i, k)] * frt[i] for (i, k) in x)
    cost = sum(y[k] * int(round(vehicles[k]["cost"] * MONEY_SCALE)) for k in range(M))
    obj = revenue - cost
    if include_backhaul and lane:
        bh = int(
            round(
                _f(lane.get("backhaul_probability"))
                * _f(lane.get("backhaul_revenue_mean"))
                * MONEY_SCALE
            )
        )
        obj = obj + sum(y[k] * bh for k in range(M))
    model.Maximize(obj)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_s
    solver.parameters.num_workers = 1
    solver.parameters.random_seed = 0
    t0 = time.time()
    status = solver.Solve(model)
    wall = time.time() - t0

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return {
            "status": solver.StatusName(status),
            "benefit": None,
            "cost": None,
            "gap": None,
            "wall_time_s": round(wall, 2),
            "plan": {},
            "deferred_count": None,
        }

    benefit = solver.ObjectiveValue() / MONEY_SCALE
    bound = solver.BestObjectiveBound()
    gap = (bound - solver.ObjectiveValue()) / max(abs(bound), 1) if bound > -1e18 else None

    vid_type = {v["vid"]: v["type"] for v in vehicles}
    vid_type_id = {v["vid"]: v["type_id"] for v in vehicles}
    day_orders = {d: [] for d in range(1, days + 1)}
    day_vehicles = {d: set() for d in range(1, days + 1)}
    deferred = 0
    for i, o in enumerate(orders):
        for k in range(M):
            if (i, k) in x and solver.Value(x[(i, k)]) == 1:
                d = vehicles[k]["day"]
                if d > int(o["arrival_day"]):
                    deferred += 1
                day_orders[d].append(o["order_id"])
                day_vehicles[d].add(vehicles[k]["vid"])
    plan = {}
    for d in range(1, days + 1):
        plan[d] = {
            "order_ids": day_orders[d],
            "vehicle_types": sorted(vid_type[v] for v in day_vehicles[d]),
            "vehicle_type_ids": sorted(vid_type_id[v] for v in day_vehicles[d]),
            "vehicle_count": len(day_vehicles[d]),
        }
    used_cost = sum(vehicles[k]["cost"] for k in range(M) if solver.Value(y[k]) == 1)
    return {
        "status": solver.StatusName(status),
        "benefit": round(benefit, 2),
        "cost": round(used_cost, 2),
        "gap": round(gap, 4) if gap is not None else None,
        "wall_time_s": round(wall, 2),
        "plan": plan,
        "deferred_count": deferred,
    }
