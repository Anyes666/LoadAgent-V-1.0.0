"""Warehouse-clock and per-trip accounting for calendar V2, independent of 3D solvers.

Amounts are one ORDER / one VEHICLE quote. Geometry proposals are not departures.
All approvals here are simulation-only and cannot authorize physical operations.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256

VERSION = "loadagent-calendar-plan-v2"
POLICY_VERSION = "linyi-warehouse-48h-3000-v1"
STATUSES = {"CONFIRMED", "RECORDED", "SIMULATED", "UNKNOWN"}
ACCEPTED_MONEY = {"CONFIRMED", "RECORDED"}
ORDER_COLUMNS = {
    "起点城市": "origin_city",
    "目的网点": "actual_destination",
    "原订单ID": "parent_order_id",
    "最晚发车时间": "dispatch_deadline_at",
    "订单总运费元": "order_freight_yuan",
    "运费依据": "freight_status",
    "整票重量千克": "order_weight_kg",
    "整票外包装体积立方米": "order_outer_volume_m3",
}
VEHICLE_COLUMNS = {
    "起点城市": "origin_city",
    "目的网点": "actual_destination",
    "车费元_含司机油费高速": "vehicle_cost_yuan",
    "车费依据": "vehicle_cost_status",
}
POLICY = {
    "version": POLICY_VERSION,
    "origin_city": "临沂",
    "max_warehouse_hours": 48,
    "minimum_trip_spread_yuan": 3000,
    "allow_deadline_exception": True,
    "exception_basis": "USER_POLICY_MUST_DISPATCH_BY_48H_WITH_AUDIT",
    "estimated_revenue_can_approve_dispatch": False,
    "scope": "SIMULATION_ONLY_NOT_FIELD_RELEASE",
}


def local_time(value):
    if isinstance(value, datetime):
        result = value
    else:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone(timedelta(hours=8)))
    return result.astimezone(timezone(timedelta(hours=8)))


def cents(value):
    if isinstance(value, bool):
        raise ValueError("金额不能是布尔值")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("金额必须为非负且精确到分的数值") from None
    if not number.is_finite() or number < 0 or number * 100 != (number * 100).to_integral_value():
        raise ValueError("金额必须为非负且精确到分的数值")
    return int(number * 100)


def money_fact(value, status):
    status = str(status or "UNKNOWN").strip().upper()
    if status not in STATUSES:
        raise ValueError("金额依据必须为CONFIRMED、RECORDED、SIMULATED或UNKNOWN")
    if status == "UNKNOWN":
        if value not in (None, ""):
            raise ValueError("有金额时必须明确金额依据，不能标UNKNOWN")
        return {"status": status, "amount_cents": None}
    if value in (None, ""):
        raise ValueError("已标明金额依据，但金额缺失")
    return {"status": status, "amount_cents": cents(value)}


def normalize_business(payload, kind, at):
    """Populate a canonical sub-contract; raw geometry fields remain untouched."""
    p = payload
    if str(p.get("origin_city") or "临沂").strip() not in {"临沂", "山东临沂", "山东省临沂市"}:
        raise ValueError("当前业务规则的起点必须为山东临沂")
    destination = str(p.get("actual_destination") or "").strip()
    if not destination or len(destination) > 100 or any(c in destination for c in "/\\\n\r\x00"):
        raise ValueError("V2必须填写实际目的网点（非省份汇总），且不能包含路径分隔符")
    p["origin_city"], p["actual_destination"] = "临沂", destination
    result = {
        "policy_version": POLICY_VERSION,
        "origin_city": "临沂",
        "actual_destination": destination,
    }
    if kind == "ORDER_ARRIVAL":
        parent = str(p.get("parent_order_id") or p["order_id"])
        if parent != p["order_id"]:
            raise ValueError("一票必须登记一条原单到场；不能用多个分片到场行重复计入原单运费")
        p["parent_order_id"] = parent
        deadline = local_time(p.get("dispatch_deadline_at") or (at + timedelta(hours=48)))
        if not at < deadline <= at + timedelta(hours=48):
            raise ValueError("最晚发车时间必须晚于入库且不超过入库后48小时")
        # An explicitly earlier deadline is accepted; urgent alone never invents a shorter SLA.
        p["warehouse_scan_at"] = at.isoformat()
        p["dispatch_deadline_at"] = deadline.isoformat()
        p["max_delay_days"] = (deadline.date() - at.date()).days
        if p.get("freight_currency") is not None and p.get("order_freight_yuan") is None:
            raise ValueError("V2请用订单总运费与运费依据，不能仅沿用无来源freight_currency")
        fact = money_fact(p.get("order_freight_yuan"), p.get("freight_status"))
        if fact["amount_cents"] is not None:
            p["freight_currency"] = fact["amount_cents"] / 100
        else:
            p.pop("freight_currency", None)
        quantity = p["quantity"]
        units = p.get("cargo_ids")
        if units is None:
            units = [f"{p['order_id']}-{i}" for i in range(1, quantity + 1)]
        if (
            not isinstance(units, list)
            or len(units) != quantity
            or any(not isinstance(x, str) or not x.strip() for x in units)
            or len(set(units)) != quantity
        ):
            raise ValueError("货物单元ID必须与数量一致且唯一")
        p["cargo_ids"] = units
        weights = p.get("allocation_weights")
        if weights is None:
            # One row specifies identical dimensions/weight for each unit. Do not infer
            # these values by dividing a heterogeneous enterprise order automatically.
            weights = [1] * quantity
            basis = "HOMOGENEOUS_INPUT_UNIT_COUNT"
        else:
            basis = "EXPLICIT_UNIT_CONTRIBUTION_WEIGHTS"
        if not isinstance(weights, list) or len(weights) != quantity:
            raise ValueError("分摊权重数量必须与货物单元一致")
        try:
            scores = [Decimal(str(x)) for x in weights]
        except InvalidOperation:
            raise ValueError("分摊权重必须为正数") from None
        if any(isinstance(x, bool) for x in weights) or any(
            not x.is_finite() or x <= 0 for x in scores
        ):
            raise ValueError("分摊权重必须为正数")
        allocation = dict.fromkeys(units)
        if fact["amount_cents"] is not None:
            total = fact["amount_cents"]
            denominator = sum(scores)
            exact = [Decimal(total) * x / denominator for x in scores]
            allocated = [int(x) for x in exact]
            priority = sorted(range(quantity), key=lambda i: (-(exact[i] - allocated[i]), units[i]))
            for i in priority[: total - sum(allocated)]:
                allocated[i] += 1
            allocation = dict(zip(units, allocated))
        for key in ("order_weight_kg", "order_outer_volume_m3"):
            if p.get(key) is not None:
                value = Decimal(str(p[key]))
                if not value.is_finite() or value <= 0:
                    raise ValueError("整票重量/体积必须为正数")
                p[key] = float(value)
        if (
            p.get("order_weight_kg") is not None
            and abs(p["order_weight_kg"] - quantity * p["unit_weight_kg"]) > 0.01
        ):
            raise ValueError("整票重量不等于输入单元重量合计；不能将整票重量再次乘件数")
        result.update(
            parent_order_id=parent,
            warehouse_scan_at=at.isoformat(),
            dispatch_deadline_at=deadline.isoformat(),
            order_freight=fact,
            original_quantity=quantity,
            unit_allocation_cents=allocation,
            allocation_basis=basis,
        )
    else:
        if p["count"] != 1:
            raise ValueError("V2车辆必须一车一行，避免整车报价与车辆实例混淆")
        result.update(
            vehicle_cost=money_fact(p.get("vehicle_cost_yuan"), p.get("vehicle_cost_status"))
        )
        if 'quote_ref' in p:
            if not isinstance(p['quote_ref'], str) or not p['quote_ref'].strip() or len(p['quote_ref']) > 200:
                raise ValueError('vehicle_quote_reference_invalid')
            result['quote_ref'] = p['quote_ref'].strip()
    p["business"] = result
    return destination


def route_id(name):
    return "DEST-" + sha256(name.encode("utf-8")).hexdigest()[:16]


def arrived_orders(rows, now):
    return {
        (r["lane"], r["payload"]["order_id"]): r["payload"]
        for r in rows
        if r["kind"] == "ORDER_ARRIVAL"
        and r.get("accepted_at")
        and local_time(r["accepted_at"]) <= now
        and local_time(r["at"]) <= now
        and r["payload"].get("business")
    }


def unit_ledger(rows, now):
    units = {}
    for (lane, oid), payload in arrived_orders(rows, now).items():
        b = payload["business"]
        for cid, amount in b["unit_allocation_cents"].items():
            key = f"{lane}/{cid}"
            if key in units:
                raise ValueError("duplicate_arrived_cargo_id")
            units[key] = (oid, b, amount)
    return units


def evaluate_vehicle(vehicle, rows, now, settings, *, ledger=None):
    """Per-unit attribution before loading/departure; no synthetic/unknown money approval."""
    info = vehicle.get("business_input") or {}
    result = {
        "policy_version": POLICY_VERSION,
        "actual_destination": info.get("actual_destination"),
        "vehicle_cost_yuan": None,
        "allocated_freight_yuan": None,
        "spread_yuan": None,
        "minimum_spread_yuan": 3000,
        "allowed": False,
        "status": "UNDETERMINED",
        "allocation_rows": [],
        "earliest_deadline_at": None,
        "deadline_state": "UNKNOWN",
        "is_deadline_exception": False,
        "scope": "SIMULATION_ONLY",
    }
    units = unit_ledger(rows, now) if ledger is None else ledger
    income = 0
    deadlines = []
    known = True
    for cid in vehicle.get("cargo_ids", []):
        if cid not in units:
            result["status"] = "CARGO_ATTRIBUTION_MISSING"
            return result
        oid, b, amount = units[cid]
        if b["actual_destination"] != info.get("actual_destination"):
            result["status"] = "DESTINATION_MISMATCH"
            return result
        known = known and b["order_freight"]["status"] in ACCEPTED_MONEY and amount is not None
        if amount is not None:
            income += amount
        deadlines.append(local_time(b["dispatch_deadline_at"]))
        result["allocation_rows"].append(
            {
                "order_id": oid,
                "cargo_id": cid,
                "allocated_cents": amount,
                "freight_status": b["order_freight"]["status"],
                "warehouse_scan_at": b["warehouse_scan_at"],
                "dispatch_deadline_at": b["dispatch_deadline_at"],
                "actual_destination": b["actual_destination"],
                "allocation_basis": b["allocation_basis"],
            }
        )
    if not deadlines:
        result["status"] = "NO_ASSIGNED_CARGO"
        return result
    due = min(deadlines)
    result["earliest_deadline_at"] = due.isoformat()
    result["deadline_state"] = "OVERDUE" if now > due else "DUE" if now == due else "WITHIN_48H"
    cost = info.get("vehicle_cost") or {}
    if cost.get("amount_cents") is not None:
        result["vehicle_cost_yuan"] = cost["amount_cents"] / 100
    result["vehicle_cost_status"] = cost.get("status", "UNKNOWN")
    result["allocated_freight_yuan"] = income / 100 if known else None
    if not known or cost.get("status") not in ACCEPTED_MONEY or cost.get("amount_cents") is None:
        return result
    spread = income - cost["amount_cents"]
    result["spread_yuan"] = spread / 100
    # Latest-start estimate excludes unknown waiting queue; it never changes the deadline.
    remaining = set(vehicle["cargo_ids"]) - set(vehicle.get("loaded_cargo_ids", []))
    load_seconds = sum(
        (vehicle.get("cargo_timing", {}).get(cid) or {}).get(
            "duration_seconds", settings["load_seconds"]
        )
        for cid in remaining
    )
    latest_start = due - timedelta(seconds=load_seconds + settings["departure_seconds"])
    if spread >= 300000:
        result.update(status="NORMAL_THRESHOLD_MET", allowed=True)
    elif now >= latest_start or (vehicle.get("business") or {}).get("is_deadline_exception"):
        result.update(status="DEADLINE_EXCEPTION", allowed=True, is_deadline_exception=True)
    else:
        result["status"] = "BELOW_3000_WAIT"
    return result


def business_facts(snapshot):
    """Read-only facts for UI and export, with future rows excluded from received inventory."""
    policy = snapshot.get("business_policy")
    if not policy:
        return {"enabled": False, "status": "LEGACY_FIXTURE_NOT_NEW_BUSINESS_POLICY"}
    now = local_time(snapshot["server_now"])
    vehicles = (snapshot.get("operations") or {}).get("vehicles", [])
    assigned, departed = {}, {}
    for v in vehicles:
        for cid in v.get("cargo_ids", []):
            assigned[cid] = v["vehicle_id"]
        if v.get("state") == "DISPATCHED":
            for cid in v.get("loaded_cargo_ids", []):
                departed[cid] = v
    orders = []
    for (lane, oid), p in arrived_orders(snapshot.get("rows", []), now).items():
        b = p["business"]
        keys = [f"{lane}/{cid}" for cid in b["unit_allocation_cents"]]
        completed = all(cid in departed for cid in keys)
        last_departure = max(
            (departed[cid]["departed_at"] for cid in keys if cid in departed), default=None
        )
        due = local_time(b["dispatch_deadline_at"])
        if completed:
            state = "DEPARTED_ON_TIME" if local_time(last_departure) <= due else "DEPARTED_LATE"
        else:
            state = (
                "OVERDUE_REMAINDER"
                if now > due
                else "DUE_REMAINDER"
                if now == due
                else "WAITING_WITHIN_48H"
            )
        orders.append(
            {
                "order_id": oid,
                "lane": lane,
                "actual_destination": b["actual_destination"],
                "warehouse_scan_at": b["warehouse_scan_at"],
                "dispatch_deadline_at": b["dispatch_deadline_at"],
                "quantity": b["original_quantity"],
                "departed_quantity": sum(cid in departed for cid in keys),
                "assigned_quantity": sum(cid in assigned for cid in keys),
                "order_freight_yuan": None
                if b["order_freight"]["amount_cents"] is None
                else b["order_freight"]["amount_cents"] / 100,
                "freight_status": b["order_freight"]["status"],
                "deadline_status": state,
                "last_departed_at": last_departure,
                "complete": completed,
            }
        )
    vehicle_facts = []
    for v in vehicles:
        source = v.get("business_input") or {}
        cost = source.get("vehicle_cost") or {}
        waiting = {
            "actual_destination": source.get("actual_destination"),
            "vehicle_cost_yuan": None
            if cost.get("amount_cents") is None
            else cost["amount_cents"] / 100,
            "vehicle_cost_status": cost.get("status", "UNKNOWN"),
            "status": "NO_ASSIGNED_CARGO",
            "allowed": False,
            "minimum_spread_yuan": 3000,
        }
        vehicle_facts.append(
            {
                "vehicle_id": v["vehicle_id"],
                "state": v["state"],
                **deepcopy(v.get("business") or waiting),
            }
        )
    return {
        "enabled": True,
        "policy": deepcopy(policy),
        "orders": orders,
        "vehicles": vehicle_facts,
        "production_release_allowed": False,
    }
