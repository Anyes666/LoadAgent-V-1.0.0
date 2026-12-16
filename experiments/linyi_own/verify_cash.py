"""Portable LY-OWN-1.0 cash check on already exported JSON values.

All amounts are fen. Order amounts, paid person-seconds, packing charges and
the original lot declarations are inputs. This does not certify source data,
physical non-overlap, capacity, actual contracts or the simulation itself.
"""
import hashlib
import json


DAY = 86400
SHIFT = 28800
TARGET = 300000
TRUCK = 823048
ORDER_COSTS = ("transfer", "packing", "preWait", "readyWait", "postWait", "price")
TRIP_COSTS = ("fee", "residual", "baseWait", "vehicleWait", "unloadLabor", "stopWait")


def _require(ok, where):
    if not ok:
        raise ValueError(where)


def _match(record, where, **expected):
    for key, value in expected.items():
        actual = record[key]
        _require(type(actual) is type(value) and actual == value, f"{where}.{key}")


def _integers(record, fields, where):
    for key in fields:
        _require(type(record[key]) is int, f"{where}.{key}")


def _wait(seconds, hourly=200):
    _require(seconds >= 0, "negative wait")
    return (seconds * hourly + 3599) // 3600


def _purchase(book, rate):
    volume, grams, count = book
    _require(all(type(x) is int and x > 0 for x in book) and count == 1, "book")
    # 3.2 cubic metres per tonne. Resolve half-fen ties per ticket, before summing.
    weighted = max(volume, 3200 * grams) * rate[0]
    unit = 3_200_000_000 * rate[1]
    return (2 * weighted + unit) // (2 * unit)


def _sums(records, fields):
    return {key: sum(r[key] for r in records) for key in fields}


def _ticket(x, index, rate, horizon):
    where = f"ticket {index}"
    _integers(x, ("arrival", "unload", "scan", "ready", "call", "exit", "paidS",
                  "packing", "net", "gross", "qty", "grams", "cube", "work", "trip",
                  "loadStart", "loadEnd"), where)
    _require(0 <= x["arrival"] < horizon and
             x["arrival"] <= x["unload"] <= x["scan"] <= x["ready"] <= x["call"] <= x["exit"]
             and min(x["paidS"], x["packing"]) >= 0, where)
    _require(type(x["prepared"]) is bool and (x["prepared"] or not x["packing"]), where)
    limit = x["scan"] + 2 * DAY
    if x["trip"] >= 0:
        start = x["call"]
        _match(x, where, bus=None, pool=None, handover=None, cutoff=None, work=0,
               prepared=True, price=0, transfer=0)
    else:
        _integers(x, ("bus", "pool"), where)
        _require(x["work"] > 0 and min(x["bus"], x["pool"]) >= 0, where)
        start = x["call"] + x["work"]
        cutoff = (start // 14400 + 1) * 14400
        _match(x, where, trip=-1, handover=start, cutoff=cutoff, exit=cutoff + 7200,
               price=_purchase(x["book"], rate), transfer=2000)
    _match(x, where, i=index, day=x["arrival"] // DAY, limit=limit, late=x["exit"] > limit,
           preWait=_wait(x["unload"] - x["arrival"]), readyWait=_wait(x["call"] - x["ready"]),
           postWait=_wait(x["exit"] - start), penalty=None)


def _carrier(b, index, cargo):
    where = f"carrier {index}"
    _integers(b, ("cut", "pool", "fullFee"), where)
    _require(cargo and b["fullFee"] >= 0, where)
    point, channel, tier = b["poolKey"].split("/")
    _require(tier in ("L", "N"), where)
    start = b["cut"] + 415
    for x in cargo:
        _match(x, where, trip=-1, bus=index, pool=b["pool"], point=point, cutoff=b["cut"],
               loadStart=start, loadEnd=start + x["work"])
        _require(channel == (x["risk"] if x["channel"] == "ISO" else x["channel"]), where)
        start += x["work"]
    work = sum(x["work"] for x in cargo)
    load = [sum(x["book"][axis] for x in cargo) for axis in (1, 0)] + [len(cargo), work, 0]
    purchase = sum(x["price"] for x in cargo)
    labor = 90 + 2 * work
    extra = labor + 12000
    paid = max(purchase, extra)
    margin = paid - extra
    _match(b, where, bus=index, load=load, departure=b["cut"] + 7200, labor=labor,
           vehicleWait=12000, extra=extra, purchase=purchase, inc=purchase - extra,
           topup=paid - purchase, requiredPrior=max(0, TARGET - margin),
           minBase=max(0, TARGET + extra - purchase),
           minOther=max(0, TARGET + b["fullFee"] + extra - purchase),
           **_sums(cargo, ("qty", "net", "gross")))
    # Cash from the external orders after the carrier's outlay and retained margin.
    return sum(x["net"] - sum(x[k] for k in ORDER_COSTS if k != "price") for x in cargo) - extra - margin


def _owned(t, index, cargo, days):
    where = f"trip {index}"
    _integers(t, ("day", "baseTickets", "baseNet", "baseGross", "originalFee", "originalMargin"), where)
    _require(0 <= t["day"] < days and t["day"] % 7 == 0 and t["baseTickets"] > 0, where)
    call = t["day"] * DAY + 100800
    dock = call + 1800 + 45
    finish = dock + 415
    for x in cargo:
        _match(x, where, day=t["day"], trip=index, point=t["stop"], call=call,
               loadStart=finish, exit=t["exit"])
        _require(x["loadEnd"] > finish and not x["late"], where)
        finish = x["loadEnd"]
    service = finish - dock
    _require(finish <= t["day"] * DAY + 2 * DAY, where)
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
    # The original lot also has to pass with no attached orders.
    solo = t["baseTickets"] * _wait(2260) + vehicle_wait + _wait(415, 6000) + 4 * 415
    _require(min(a, b, own_b, b - local - solo) >= TARGET, f"{where}.threshold")
    _match(t, where, call=call, arrival=call + 1800, gate=call + 1800, dock=dock,
           exit=finish, load=service - 415, fee=TRUCK, residual=residual, baseWait=base_wait,
           vehicleWait=vehicle_wait, dockLabor=2 * service, unloadLabor=2 * service,
           stopWait=stop_wait, localDirect=goods, A=a, B=b, ownB=own_b, extra=extra,
           grossUpper=t["baseGross"] + sum(x["gross"] for x in cargo) - TRUCK,
           passes=True, onTime=True)
    # The company pays the origin payroll once. Undo the trip screen's origin
    # person-seconds only, keeping the destination unload charge in the result.
    return own_b + 2 * service + sum(x["paidS"] for x in cargo)


def _verify(summary, rows, buses, trips, rate, days):
    _require(type(days) is int and days > 0 and len(rate) == 2 and
             all(type(k) is int for k in rate) and rate[0] >= 0 and rate[1] > 0, "days or rate")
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
    lots = set()
    own_cash = 0
    for i, t in enumerate(trips):
        key = (t["ref"], t["day"])
        _require(t["ref"] is not None and key not in lots, "duplicate or absent base lot")
        lots.add(key)
        own_cash += _owned(t, i, claim(t), days)
    _require(len(seen) == len(rows), "missing manifest membership")

    signatures = [[t[k] for k in ("ref", "call", "baseNet", "baseTickets", "fee")] for t in trips]
    fingerprint = hashlib.sha256(json.dumps(signatures, ensure_ascii=False, allow_nan=False,
                                            separators=(",", ":")).encode()).hexdigest()
    owned = len(rows) - ext
    prepared = sum(x["prepared"] for x in rows)
    minimum = min((t["ownB"] for t in trips), default=None)
    local = _sums(rows, ("qty", "grams", "cube", "net", "gross", "paidS", *ORDER_COSTS))
    base = _sums(trips, ("baseNet", "baseGross", "baseTickets", "dockLabor", *TRIP_COSTS))
    supply = _sums(buses, ("purchase", "topup", "extra", "requiredPrior", "net"))
    _match(summary, "case", n=len(rows), own=owned, external=ext, prepared=prepared, back=prepared - owned,
           trips=len(trips), mixed=sum(bool(t["ids"]) for t in trips), baseTickets=base["baseTickets"],
           allService=len(rows) + base["baseTickets"], baseBatchHash=fingerprint, passes=len(trips),
           minB=minimum, dispatchRate=1.0 if trips else None, evidence="SIMULATION_ONLY")
    _match(summary["supply"], "supply", tickets=ext, used=len(buses),
           needsPrior=sum(b["requiredPrior"] > 0 for b in buses), **supply)
    _require(local["price"] == supply["purchase"] and
             local["net"] == supply["net"] + sum(x["net"] for x in rows if x["trip"] >= 0),
             "local partition")

    last = max(horizon, max((x["handover"] for x in rows if x["trip"] < 0), default=0),
               max((t["exit"] for t in trips), default=0))
    shifts = (last + SHIFT - 1) // SHIFT
    salary = shifts * SHIFT * 29
    labor = local["paidS"] + base["dockLabor"]
    _require(labor <= salary, "origin payroll")
    costs = {k: local[k] for k in ORDER_COSTS}
    costs.update({k: base[k] for k in TRIP_COSTS}, salary=salary, topup=supply["topup"])
    revenue = local["net"] + base["baseNet"]
    cost = sum(costs.values())
    profit = revenue - cost
    residual = profit - (external_cash + own_cash - salary)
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


def verify_case(summary, rows, buses, trips, rate, days):
    """Check one audit case and return only aggregate values. Mismatches raise ValueError."""
    try:
        return _verify(summary, rows, buses, trips, rate, days)
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("invalid audit input structure") from exc
