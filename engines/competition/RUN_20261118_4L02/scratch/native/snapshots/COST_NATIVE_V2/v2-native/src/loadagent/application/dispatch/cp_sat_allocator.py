"""OR-Tools CP-SAT 选货+选车分配器（M1）。

把"选哪些订单、用哪几辆车"建成 0-1 选择模型：
  目标  max Σ freight_i·x_i − Σ cost_j·y_j  （+ 可选回程 g·R·y_j）
  约束  每车容积 Σ vol_i·x_ij ≤ V_j·y_j；每车载重 Σ w_i·x_ij ≤ W_j·y_j；
        每订单至多一车；加急必装；ship_all=True 时全部必装。

边界：只做 2D 容量口径（容积+载重），坐标仍由 BlockSpace 出——两层分解。
系数按整数缩放（体积×100、重量×10、金额×100）避免浮点精度噪声。
"""

from __future__ import annotations

import time

from ortools.sat.python import cp_model

VOL_SCALE = 100  # m³ → 0.01 精度
W_SCALE = 10  # kg → 0.1 精度
MONEY_SCALE = 100  # 元 → 0.01 精度


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def solve_allocation(
    orders,
    fleet,
    *,
    ship_all=True,
    include_backhaul=False,
    lane=None,
    time_limit_s=10.0,
    max_vehicles_per_type=6,
    required_order_ids=None,
    single_vehicle=False,
    density_weight=0.0,
    cuts=None,
    capacity_discount=0.0,
):
    """返回 {status, benefit, cost, revenue, vehicle_assignments, used_vehicle_types,
    used_vehicle_type_ids, selected_order_ids, dropped_order_ids, gap, wall_time_s,
    utilizations}。

    required_order_ids: 必须装车的订单 id 列表（优先级/时效强制）。
    single_vehicle: True 时强制只用一辆车（Σ y == 1）。
    """
    # 车辆实例
    vehicles = []
    for vt in fleet:
        cost = _f((vt.get("quote") or {}).get("avg"))
        for k in range(max_vehicles_per_type):
            vehicles.append(
                {
                    "vehicle_id": f"{vt.get('vehicle_type_id')}-{k + 1}",
                    "vehicle_type": vt.get("vehicle_type"),
                    "vehicle_type_id": vt.get("vehicle_type_id"),
                    "volume_m3": _f(vt.get("volume_m3")),
                    "max_weight_kg": _f(vt.get("max_weight_kg")),
                    "cost": cost,
                }
            )
    V, N = len(vehicles), len(orders)
    if N == 0:
        return {
            "status": "EMPTY",
            "benefit": 0.0,
            "gap": None,
            "wall_time_s": 0.0,
            "vehicle_assignments": {},
            "selected_order_ids": [],
            "dropped_order_ids": [],
            "used_vehicle_types": [],
            "used_vehicle_type_ids": [],
            "cost": 0.0,
            "utilizations": [],
        }

    model = cp_model.CpModel()
    y = [model.NewBoolVar(f"y_{vehicles[j]['vehicle_id']}") for j in range(V)]
    x = {}
    for i in range(N):
        for j in range(V):
            x[(i, j)] = model.NewBoolVar(f"x_{i}_{j}")

    vol = [int(round(_f(o["total_volume_m3"]) * VOL_SCALE)) for o in orders]
    wgt = [int(round(_f(o["total_weight_kg"]) * W_SCALE)) for o in orders]
    frt = [int(round(_f(o["freight_currency"]) * MONEY_SCALE)) for o in orders]
    required = set(required_order_ids or [])

    for j, v in enumerate(vehicles):
        if capacity_discount:
            cap_v = int(round(v["volume_m3"] * (1 - capacity_discount) * VOL_SCALE))
            cap_w = int(round(v["max_weight_kg"] * (1 - capacity_discount) * W_SCALE))
        else:
            cap_v = int(round(v["volume_m3"] * VOL_SCALE))
            cap_w = int(round(v["max_weight_kg"] * W_SCALE))
        model.Add(sum(x[(i, j)] * vol[i] for i in range(N)) <= cap_v * y[j])
        model.Add(sum(x[(i, j)] * wgt[i] for i in range(N)) <= cap_w * y[j])
        for i in range(N):
            model.Add(x[(i, j)] <= y[j])

    for i, o in enumerate(orders):
        s = sum(x[(i, j)] for j in range(V))
        model.Add(s <= 1)
        must = ship_all or (o["order_id"] in required) or ((not ship_all) and bool(o.get("urgent")))
        if must:
            model.Add(s == 1)

    if single_vehicle:
        model.Add(sum(y[j] for j in range(V)) == 1)

    # 3D 割平面：禁止"这批订单同装一辆同型车"（BlockSpace 判不可行的组合）
    if cuts:
        idx = {o["order_id"]: i for i, o in enumerate(orders)}
        by_type = {}
        for j, v in enumerate(vehicles):
            by_type.setdefault(v["vehicle_type_id"], []).append(j)
        for order_set, vt_id in cuts:
            ii = [idx[o] for o in order_set if o in idx]
            if len(ii) < 2:
                continue
            for j in by_type.get(vt_id, []):
                model.Add(sum(x[(i, j)] for i in ii) <= len(ii) - 1)

    revenue = sum(x[(i, j)] * frt[i] for i in range(N) for j in range(V))
    cost = sum(y[j] * int(round(vehicles[j]["cost"] * MONEY_SCALE)) for j in range(V))
    obj = revenue - cost
    if include_backhaul and lane:
        backhaul = int(
            round(
                _f(lane.get("backhaul_probability"))
                * _f(lane.get("backhaul_revenue_mean"))
                * MONEY_SCALE
            )
        )
        obj = obj + sum(y[j] * backhaul for j in range(V))
    # M2：车货容重差惩罚（次级目标，density_weight 元 / 每 m³/t 容重差）
    if density_weight:
        order_ratio = [vol[i] / VOL_SCALE / max(wgt[i] / W_SCALE / 1000.0, 1e-9) for i in range(N)]
        veh_ratio = [
            vehicles[j]["volume_m3"] / max(vehicles[j]["max_weight_kg"] / 1000.0, 1e-9)
            for j in range(V)
        ]
        obj = obj - sum(
            x[(i, j)]
            * int(round(density_weight * abs(order_ratio[i] - veh_ratio[j]) * MONEY_SCALE))
            for i in range(N)
            for j in range(V)
        )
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
            "gap": None,
            "wall_time_s": round(wall, 2),
            "vehicle_assignments": {},
            "selected_order_ids": [],
            "dropped_order_ids": [],
            "used_vehicle_types": [],
            "used_vehicle_type_ids": [],
            "cost": None,
            "utilizations": [],
        }

    benefit = solver.ObjectiveValue() / MONEY_SCALE
    bound = solver.BestObjectiveBound()
    gap = (bound - solver.ObjectiveValue()) / max(abs(bound), 1) if bound > -1e18 else None

    assign = {}
    selected = set()
    loaded_v = [0] * V
    loaded_w = [0] * V
    gap_sum = 0.0
    gap_cnt = 0
    for i in range(N):
        ratio_i = vol[i] / VOL_SCALE / max(wgt[i] / W_SCALE / 1000.0, 1e-9)
        for j in range(V):
            if solver.Value(x[(i, j)]) == 1:
                assign.setdefault(vehicles[j]["vehicle_id"], []).append(orders[i]["order_id"])
                selected.add(orders[i]["order_id"])
                loaded_v[j] += vol[i] / VOL_SCALE
                loaded_w[j] += wgt[i] / W_SCALE
                ratio_j = vehicles[j]["volume_m3"] / max(
                    vehicles[j]["max_weight_kg"] / 1000.0, 1e-9
                )
                gap_sum += abs(ratio_i - ratio_j)
                gap_cnt += 1
    used = [vehicles[j] for j in range(V) if solver.Value(y[j]) == 1]
    utilizations = []
    for j in range(V):
        if solver.Value(y[j]) == 1:
            v = vehicles[j]
            utilizations.append(
                {
                    "vehicle_type": v["vehicle_type"],
                    "volume_utilization": round(loaded_v[j] / v["volume_m3"], 4),
                    "weight_utilization": round(loaded_w[j] / v["max_weight_kg"], 4),
                }
            )
    return {
        "status": solver.StatusName(status),
        "benefit": round(benefit, 2),
        "cost": round(sum(v["cost"] for v in used), 2),
        "gap": round(gap, 4) if gap is not None else None,
        "wall_time_s": round(wall, 2),
        "vehicle_assignments": assign,
        "selected_order_ids": sorted(selected),
        "dropped_order_ids": sorted(o["order_id"] for o in orders if o["order_id"] not in selected),
        "used_vehicle_count": len(used),
        "used_vehicle_types": sorted(v["vehicle_type"] for v in used),
        "used_vehicle_type_ids": [v["vehicle_type_id"] for v in used],
        "utilizations": utilizations,
        "avg_density_gap": round(gap_sum / gap_cnt, 4) if gap_cnt else None,
    }
