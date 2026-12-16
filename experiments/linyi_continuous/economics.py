"""LY-SVC-1.0 口径下的连续到货场景核算，金额用整数分。"""

from collections import Counter


HOUR_S = 3600
GROSS_TARGET_FEN = 300_000
LABOR_FEN_PER_HOUR = 3_600
INTAKE_FIELDS = ("intake_people_s", "prep_people_s")
DISPATCH_PATHS = ("ORDINARY", "SPECIAL")
SHIPPED = ("CARRIER_DISPATCH", "EXTERNAL_SLOT_DISPATCH")
COST_FIELDS = (
    "transport", "external_slot", "intake_labor", "preparation_labor", "load_unload_labor",
    "vehicle_check_labor", "packing", "freight_wait", "vehicle_wait", "external_handover",
)


def policy():
    """36 元/人时与毛利目标沿用契约，其他费率仅为固定工程情景。"""
    return {
        "service_contract": "LY-SVC-1.0",
        "gross_target_fen": GROSS_TARGET_FEN,
        "labor_fen_per_person_hour": LABOR_FEN_PER_HOUR,
        "loading_workers": 1,
        "vehicle_check_person_s": 90,
        "freight_wait_fen_per_ticket_hour": 200,
        "vehicle_wait_fen_per_truck_hour": 6_000,
        "packing_fen_per_unit": {"PALLET": 3_500, "SKID": 3_500, "TOTE": 500, "LOOSE": 300, "SPECIAL": 2_000},
        "handover_fen_per_ticket": 2_000,
        "actual_fen": dict.fromkeys((*COST_FIELDS, "penalty", "profit", "revenue")),
        "cost_basis": {
            "intake_labor": "已投入收货人秒，含接货及收货阶段卸货",
            "preparation_labor": "已投入制备人秒，含站内装具准备",
            "load_unload_labor": "装车段按一人折算，目的地下卸费用未知",
            "vehicle_check_labor": "每辆发运车计固定验车人秒",
            "packing": "已齐货按装具数量计工程预算，回收冲减及未齐货的部分耗用未知",
            "freight_wait": "货物齐备至叫车的占位时间，每票向上取整至分",
            "vehicle_wait": "到车至靠台，每车向上取整至分",
            "external_handover": "完成责任移交另列外部处理预算，原票外转费未另入账",
            "transport": "情景整车报价，实际报价及与等待、装卸费用的重叠未知",
            "external_slot": "情景购位报价，仅核算购位方",
            "penalty": "P 为一张迟发票的假设罚金，U 为已越期限未正常发运的假设罚金",
        },
    }


def _nonnegative(value, field):
    if type(value) is not int or value < 0:
        raise ValueError(f"{field} 须为非负整数")
    return value


def _prorate(seconds, hourly_fen):
    return (seconds * hourly_fen + HOUR_S - 1) // HOUR_S


def _costs(rows):
    return {field: sum(r["costs_fen"][field] for r in rows) for field in COST_FIELDS}


def _recorded_freight(order):
    return (
        _nonnegative(order["netFreightFen"], "netFreightFen"),
        _nonnegative(order["freightFen"], "freightFen"),
    )


def _packing(order, rates):
    counts = Counter()
    for unit in order["units"]:
        carrier = unit["carrier"]
        if carrier == "TOTE":
            first = _nonnegative(unit["first"], "TOTE.first")
            last = _nonnegative(unit["last"], "TOTE.last")
            if last < first:
                raise ValueError("周转箱末件序号早于首件序号")
            counts[carrier] += last - first + 1
        else:
            if carrier not in rates and order["path"] == "SPECIAL":
                carrier = "SPECIAL"
            if carrier not in rates:
                raise ValueError(f"缺少普通搬运载具 {carrier} 的包装预算")
            counts[carrier] += 1
    return dict(counts), sum(count * rates[carrier] for carrier, count in counts.items())


def _order_row(order, disposition, pricing, *, for_quote=False, as_of_s=None):
    costs = dict.fromkeys(COST_FIELDS, 0)
    missing = []
    for field, category in zip(INTAKE_FIELDS, ("intake_labor", "preparation_labor")):
        seconds = order.get(field)
        if seconds is None:
            missing.append(field)
        else:
            costs[category] = _prorate(_nonnegative(seconds, field), pricing["labor_fen_per_person_hour"])

    packing_units = {}
    departed = disposition in SHIPPED
    if departed or order.get("ready_s") is not None:
        packing_units, costs["packing"] = _packing(order, pricing["packing_fen_per_unit"])
    elif order.get("prep_people_s"):
        missing.append("packing_before_ready")
    if disposition == "HANDOVER":
        costs["external_handover"] = pricing["handover_fen_per_ticket"]
    wait = order.get("wait_s") if departed and not for_quote else None
    if departed and not for_quote:
        if wait is None:
            missing.append("wait_s")
        else:
            costs["freight_wait"] = _prorate(
                _nonnegative(wait, "订单 wait_s"), pricing["freight_wait_fen_per_ticket_hour"])

    late_s = None
    if not for_quote:
        end = order.get("exit_s") if departed else order.get("handed_s")
        if end is None and not departed:
            end = as_of_s
        deadline = order.get("deadline_s")
        if end is not None and deadline is not None:
            late_s = max(0, _nonnegative(end, "核算时点") - _nonnegative(deadline, "deadline_s"))

    net, declared = _recorded_freight(order)
    return {
        "id": order["id"], "trip": None if for_quote else order.get("trip"),
        "path": order["path"], "disposition": disposition,
        "registered_net_freight_fen": net, "registered_declared_total_fen": declared,
        "net_freight_proxy_fen": net if departed else 0,
        "declared_total_proxy_fen": declared if departed else 0,
        "costs_fen": costs, "packing_units": packing_units, "overdue_s": late_s,
        "intake_people_s": order.get("intake_people_s"), "prep_people_s": order.get("prep_people_s"),
        "freight_wait_s": wait,
        "missing_inputs": missing,
    }


def _penalty(rows):
    return {
        "actual_fen": None,
        "p_coefficient": sum(r["disposition"] in SHIPPED and (r["overdue_s"] or 0) > 0 for r in rows),
        "u_coefficient": sum(r["disposition"] not in SHIPPED and (r["overdue_s"] or 0) > 0 for r in rows),
        "unknown_timing_count": sum(r["overdue_s"] is None for r in rows),
        "formula": "contribution_fen - p_coefficient * P - u_coefficient * U",
    }


def _totals(rows, costs):
    net = sum(row["net_freight_proxy_fen"] for row in rows)
    total = sum(row["declared_total_proxy_fen"] for row in rows)
    listed = sum(costs.values())
    return {
        "net_freight_proxy_fen": net, "declared_total_proxy_fen": total,
        "costs_fen": costs, "listed_cost_fen": listed, "contribution_fen": net - listed,
        "declared_contribution_fen": total - listed,
        "contribution_positive": net > listed, "penalty_sensitivity": _penalty(rows),
    }


def _disposition(truck):
    source = truck["source"]
    if source == "SLOT":
        return "EXTERNAL_SLOT_DISPATCH"
    if source in ("CONTRACT", "HIRED"):
        return "CARRIER_DISPATCH"
    raise ValueError(f"未知车辆来源 {source}")


def _trip_totals(rows, truck, plan, pricing, *, wait_s=None):
    external = _disposition(truck) == "EXTERNAL_SLOT_DISPATCH"
    costs = _costs(rows)
    if external:
        costs["external_slot"] = _nonnegative(truck["slot_cost_fen"], "slot_cost_fen")
    else:
        costs["transport"] = _nonnegative(truck["cost_fen"], "cost_fen")
    costs["load_unload_labor"] = _prorate(
        _nonnegative(plan["load_s"], "load_s") * pricing["loading_workers"], pricing["labor_fen_per_person_hour"])
    costs["vehicle_check_labor"] = _prorate(pricing["vehicle_check_person_s"], pricing["labor_fen_per_person_hour"])
    if wait_s is not None:
        costs["vehicle_wait"] = _prorate(_nonnegative(wait_s, "车次 wait_s"), pricing["vehicle_wait_fen_per_truck_hour"])
    result = _totals(rows, costs)
    net, declared = result["net_freight_proxy_fen"], result["declared_total_proxy_fen"]
    gross = None if external else net - costs["transport"]
    result.update(
        source=truck["source"], gross_fen=gross,
        declared_gross_fen=None if external else declared - costs["transport"],
        gross_target_fen=None if external else pricing["gross_target_fen"],
        gross_target_met=None if external else gross >= pricing["gross_target_fen"],
        declared_gross_target_met=None if external else declared - costs["transport"] >= pricing["gross_target_fen"],
        buyer_freight_balance_fen=net - costs["external_slot"] if external else None,
        buyer_declared_balance_fen=declared - costs["external_slot"] if external else None,
        loading_s=plan["load_s"], vehicle_wait_s=wait_s,
        actual_carrier_gross_fen=None,
    )
    return result


def quote(orders, truck, plan):
    """以候选清单定价，决策字段仅取票收入代理及整车费或购位费。"""
    pricing = policy()
    disposition = _disposition(truck)
    rows = []
    seen = set()
    for order in orders:
        if order["path"] not in DISPATCH_PATHS or order["id"] in seen:
            raise ValueError("候选清单须为可发运路径且票号唯一")
        seen.add(order["id"])
        rows.append(_order_row(order, disposition, pricing, for_quote=True))
    if not rows:
        raise ValueError("候选车次不可为空")
    result = _trip_totals(rows, truck, plan, pricing)
    result["missing_inputs"] = sorted({f for r in rows for f in r["missing_inputs"]} | {"freight_wait", "vehicle_wait"})
    return result


def ledger(orders, trips, *, as_of_s=None):
    """以实际模拟离场清单入账，按票和车保留已列成本及未知项。"""
    if as_of_s is not None:
        _nonnegative(as_of_s, "as_of_s")
    pricing = policy()
    index = {}
    for order in orders:
        key = order["id"]
        if key in index:
            raise ValueError("经营台账订单票号重复")
        index[key] = order

    trip_rows, order_rows = {}, {}
    for trip in trips:
        trip_id, truck, plan = trip["id"], trip["truck"], trip["plan"]
        if trip_id is None or trip_id in trip_rows or not trip["orders"] or trip["exit_s"] is None:
            raise ValueError("经营台账车次须唯一，且有票和离场时点")
        disposition = _disposition(truck)
        rows = []
        for key in trip["orders"]:
            order = index.get(key)
            if (key in order_rows or order is None or order.get("trip") != trip_id
                    or order.get("exit_s") != trip["exit_s"] or order.get("handed_s") is not None
                    or order["path"] not in DISPATCH_PATHS):
                raise ValueError("经营台账车次和订单的离场归属不一致")
            row = _order_row(order, disposition, pricing)
            order_rows[key] = row
            rows.append(row)
        wait_s = trip.get("wait_s")
        result = _trip_totals(rows, truck, plan, pricing, wait_s=wait_s)
        result.update(id=trip_id, orders=list(trip["orders"]), missing_inputs=["wait_s"] if wait_s is None else [])
        trip_rows[trip_id] = result

    non_departed = []
    for key, order in index.items():
        if key in order_rows:
            continue
        if order.get("exit_s") is not None or order.get("trip") is not None:
            raise ValueError("经营台账缺少离场订单对应的车次")
        if order.get("handed_s") is not None:
            disposition = "HANDOVER"
        elif order["path"] == "BLOCKED":
            disposition = "ISOLATED"
        else:
            disposition = "NOT_DISPATCHED"
        row = _order_row(order, disposition, pricing, as_of_s=as_of_s)
        order_rows[key] = row
        non_departed.append(row)

    rows = list(order_rows.values())
    result = _totals(rows, _costs([*trip_rows.values(), *non_departed]))
    counts = Counter(row["disposition"] for row in rows)
    counts.update(total=len(rows), dispatched=sum(counts[s] for s in SHIPPED), trips=len(trip_rows))
    result.update(
        policy=pricing, counts=dict(counts), orders=list(order_rows.values()), trips=list(trip_rows.values()),
        registered_net_freight_fen=sum(row["registered_net_freight_fen"] for row in rows),
        registered_declared_total_fen=sum(row["registered_declared_total_fen"] for row in rows),
        not_dispatched_costs_fen=_costs(non_departed),
        missing_order_counts=dict(Counter(field for row in rows for field in row["missing_inputs"])),
        missing_trip_counts=dict(Counter(field for row in trip_rows.values() for field in row["missing_inputs"])),
    )
    return result
