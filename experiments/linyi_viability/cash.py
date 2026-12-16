"""离线复核 LY-VIA 导出的逐票、逐车与总账，金额单位为分。

工作台内复用 experiments.linyi_own.verify_cash。离线包中将原版
verify_cash.py 和本文件放在同一目录。核算使用已声明的输入，不读取原始货单。
"""
import hashlib
import importlib.util
import json
from pathlib import Path

if __package__ == "experiments.linyi_viability":
    from experiments.linyi_own import verify_cash as own_cash
else:
    # 隔离模式（-I -S）下也按本文件位置加载依赖。
    _spec = importlib.util.spec_from_file_location("verify_cash", Path(__file__).with_name("verify_cash.py"))
    own_cash = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(own_cash)

DAY = own_cash.DAY
SHIFT = own_cash.SHIFT
TARGET = own_cash.TARGET
TRUCK = own_cash.TRUCK
ORDER_COSTS = own_cash.ORDER_COSTS
TRIP_COSTS = own_cash.TRIP_COSTS
_require = own_cash._require
_match = own_cash._match
_integers = own_cash._integers
_wait = own_cash._wait
_sums = own_cash._sums
_ticket = own_cash._ticket
_carrier = own_cash._carrier

CALL_OFFSETS = {"N0": 100800, "N1": 100800, "N2": 100800,
                "D0": 57600, "D1": 57600, "D2": 57600}


def _owned(t, index, cargo, days, arm):
    where = f"trip {index}"
    _integers(t, ("day", "baseTickets", "baseNet", "baseGross", "originalFee", "originalMargin"), where)
    day = t["day"]
    _require(0 <= day < days and day % 7 == 0 and t["baseTickets"] > 0, where)
    _require(len(cargo) <= (0 if arm.endswith("0") else 1), f"{where}.ids")
    midnight = day * DAY
    deadline = midnight + 2 * DAY
    _match(t, where, ref="H09", baseScanProxy=midnight, baseLimitProxy=deadline)
    call = midnight + CALL_OFFSETS[arm]
    dock = call + 1800 + 45
    finish = dock + 415
    for x in cargo:
        _match(x, where, day=day, trip=index, point=t["stop"], call=call,
               loadStart=finish, exit=t["exit"])
        _require(x["loadEnd"] > finish and not x["late"], where)
        finish = x["loadEnd"]
    service = finish - dock
    _require(finish <= deadline, f"{where}.baseLimitProxy")

    # 经营式和取整规则沿用 LY-OWN-1.0。原货单发也须达到逐车门槛。
    residual = t["baseNet"] - t["originalFee"] - t["originalMargin"]
    _require(residual >= 0, where)
    local = sum(x["net"] for x in cargo)
    a = t["baseNet"] + local - TRUCK
    b = t["originalFee"] + t["originalMargin"] + local - TRUCK
    _require(a - b == residual, where)
    goods = sum(x["paidS"] + sum(x[k] for k in ORDER_COSTS) for x in cargo)
    vehicle_wait = _wait(45, 6000)
    base_wait = t["baseTickets"] * _wait(finish - call)
    stop_wait = _wait(service, 6000)
    extra = goods + vehicle_wait + base_wait + stop_wait + 4 * service
    own_b = b - extra
    solo = t["baseTickets"] * _wait(2260) + vehicle_wait + _wait(415, 6000) + 4 * 415
    _require(min(a, b, own_b, b - local - solo) >= TARGET, f"{where}.threshold")
    _match(t, where, call=call, arrival=call + 1800, gate=call + 1800, dock=dock,
           exit=finish, load=service - 415, fee=TRUCK, residual=residual, baseWait=base_wait,
           vehicleWait=vehicle_wait, dockLabor=2 * service, unloadLabor=2 * service,
           stopWait=stop_wait, localDirect=goods, A=a, B=b, ownB=own_b, extra=extra,
           grossUpper=t["baseGross"] + sum(x["gross"] for x in cargo) - TRUCK,
           passes=True, onTime=True)
    return own_b + 2 * service + sum(x["paidS"] for x in cargo)


def _verify(summary, rows, buses, trips, rate, days, arm):
    _require(type(arm) is str and arm in CALL_OFFSETS, "arm")
    _require(type(days) is int and days > 0 and len(rate) == 2 and
             all(type(k) is int for k in rate) and rate[0] >= 0 and rate[1] > 0, "days or rate")
    _require(len(trips) == (days + 6) // 7, "H09 原批机会次数")
    horizon = days * DAY
    orders = set()
    for i, x in enumerate(rows):
        _ticket(x, i, rate, horizon)
        _require(x["order"] is not None and x["order"] not in orders, "duplicate or absent order")
        orders.add(x["order"])

    seen = set()

    def claim(v):
        cargo = []
        for i in v["ids"]:
            _require(type(i) is int and 0 <= i < len(rows) and i not in seen, "manifest membership")
            seen.add(i)
            cargo.append(rows[i])
        return cargo

    external_cash = sum(_carrier(v, i, claim(v)) for i, v in enumerate(buses))
    ext = len(seen)
    opportunities = set()
    company_cash = 0
    for i, t in enumerate(trips):
        company_cash += _owned(t, i, claim(t), days, arm)
        _require(t["day"] not in opportunities, "H09 原批机会日重复")
        opportunities.add(t["day"])
    _require(len(seen) == len(rows), "missing manifest membership")

    signatures = [[t[k] for k in ("ref", "call", "baseNet", "baseTickets", "fee")] for t in trips]
    fingerprint = hashlib.sha256(json.dumps(signatures, ensure_ascii=False, allow_nan=False,
                                            separators=(",", ":")).encode()).hexdigest()
    owned = len(rows) - ext
    prepared = sum(x["prepared"] for x in rows)
    minimum = min(t["ownB"] for t in trips)
    local = _sums(rows, ("qty", "grams", "cube", "net", "gross", "paidS", *ORDER_COSTS))
    base = _sums(trips, ("baseNet", "baseGross", "baseTickets", "dockLabor", *TRIP_COSTS))
    supply = _sums(buses, ("purchase", "topup", "extra", "requiredPrior", "net"))
    _match(summary, "case", n=len(rows), own=owned, external=ext, prepared=prepared, back=prepared - owned,
           trips=len(trips), mixed=sum(bool(t["ids"]) for t in trips), baseTickets=base["baseTickets"],
           allService=len(rows) + base["baseTickets"], baseBatchHash=fingerprint, passes=len(trips),
           minB=minimum, dispatchRate=1.0, evidence="SIMULATION_ONLY")
    _match(summary["supply"], "supply", tickets=ext, used=len(buses),
           needsPrior=sum(b["requiredPrior"] > 0 for b in buses), **supply)
    _require(local["price"] == supply["purchase"] and
             local["net"] == supply["net"] + sum(x["net"] for x in rows if x["trip"] >= 0),
             "local partition")

    last = max(horizon, max((x["handover"] for x in rows if x["trip"] < 0), default=0),
               max(t["exit"] for t in trips))
    shifts = (last + SHIFT - 1) // SHIFT
    salary = shifts * SHIFT * 29
    labor = local["paidS"] + base["dockLabor"]
    _require(labor <= salary, "origin payroll")
    costs = {k: local[k] for k in ORDER_COSTS}
    costs.update({k: base[k] for k in TRIP_COSTS}, salary=salary, topup=supply["topup"])
    revenue = local["net"] + base["baseNet"]
    cost = sum(costs.values())
    profit = revenue - cost
    residual = profit - (external_cash + company_cash - salary)
    _require(residual == 0, "cash conservation")
    finance = summary["finance"]
    for key, values in (("local", local), ("base", base), ("costs", costs)):
        _require(finance[key].keys() == values.keys(), f"finance.{key} fields")
        _match(finance[key], f"finance.{key}", **values)
    _match(finance, "finance", shifts=shifts, lastLocal=last, directLabor=labor,
           revenue=revenue, cost=cost, profit=profit, grossUpper=local["gross"] + base["baseGross"] - cost,
           directOnly=profit + salary - labor, priorRequired=supply["requiredPrior"],
           ifZeroPrior=profit - supply["requiredPrior"], actualProfit=None, penalty=None)
    return dict(ok=True, n=len(rows), own=owned, external=ext, used=len(buses), trips=len(trips),
                passes=len(trips), minB=minimum, purchase=supply["purchase"], topup=supply["topup"],
                requiredPrior=supply["requiredPrior"], salary=salary, revenue=revenue, cost=cost,
                profit=profit, cashResidual=residual)


def verify_case(summary, rows, buses, trips, rate, days, arm):
    """按组复核同一份已导出的账目，返回旧版审账汇总。差异抛出 ValueError。"""
    try:
        return _verify(summary, rows, buses, trips, rate, days, arm)
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("审账输入结构无效") from exc
