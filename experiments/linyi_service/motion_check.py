"""按 LY-SVC-1.0 原生动作逐具复算齐货和进厢时钟，汇总不含研究键。"""

from collections import defaultdict
from re import fullmatch


def _need(valid, message):
    if not valid:
        raise ValueError(message)


def _nat(value, minimum=0):
    return type(value) is int and value >= minimum


def _index(rows):
    _need(type(rows) is list, "动作清单应为数组")
    result = {}
    for row in rows:
        key = row["id"]
        _need(type(key) is str and key.strip() and key not in result, "作业主体缺失或重复")
        result[key] = row
    return result


def _jobs(ops, bills, params):
    _need(type(ops) is list, "动作记录应为数组")
    jobs, cells = defaultdict(list), []
    for row in ops:
        _need(type(row) is list and len(row) == 6, "动作记录格式错误")
        owner, name, queued, start, end, assets = row
        if owner in bills and name in ("UNLOAD", "SCAN", "REVIEW", "PUT", "EXAM", "REPACK", "HANDOFF"):
            continue  # 独立入库审计负责交料前及移交作业。
        _need(all(_nat(t) for t in (queued, start, end)) and queued <= start < end
              and type(assets) is list, "动作时点或资源清单错误")
        jobs[owner].append(row)
        if name == "CELL":
            cells.append((end, owner))

    # 单 CELL 自接件直到覆膜结束始终由同一具持有。按交接完成顺序推算空托补给。
    refill = set()
    if cells:
        lot = params["magazineN"]
        _need(_nat(lot, 1) and len({t for t, _ in cells}) == len(cells), "空托批量或单工位顺序错误")
        for i, (_, owner) in enumerate(sorted(cells)):
            if i and i % lot == 0:
                refill.add(owner)
    return jobs, refill


def _resources(name, assets, roles):
    specs = roles.split()
    _need(len(assets) == len(specs), f"{name} 资源数量错误")
    for asset, spec in zip(assets, specs):
        role = spec.rstrip("+")
        _need(type(asset) is str and fullmatch(role + r"\.[1-9][0-9]*", asset), f"{name} 资源角色错误")
    return specs


class _Chain:
    """同一主体按原始行序消费动作。角色后的 + 表示该实例保留至下一步。"""

    def __init__(self, rows, queued):
        self.rows = iter(rows)
        self.end = queued
        self.held = {}

    def step(self, name, seconds, roles=""):
        row = next(self.rows, None)
        _need(row is not None and row[1] == name, f"{name} 动作缺失或顺序错误")
        _, _, queued, start, end, assets = row
        _need(queued == self.end and _nat(seconds, 1) and end - start == seconds, f"{name} 排队时点或时长错误")
        specs = _resources(name, assets, roles)
        held = {}
        for asset, spec in zip(assets, specs):
            role = spec.rstrip("+")
            if role in self.held:
                _need(self.held[role] == asset, f"{name} 跨工序资源实例变更")
            if spec.endswith("+"):
                held[role] = asset
        if len(assets) == len(self.held):
            _need(start == queued, f"{name} 无新增资源却等待")
        self.start, self.end, self.held = start, end, held

    def finish(self):
        _need(not self.held and next(self.rows, None) is None, "动作链多余或未闭合")


_AUTO = (
    ("ADMIT", "BELT+"), ("DWS", "BELT+ DWS"), ("FEED", "BELT+"), ("CELL", "BELT CELL+"),
    ("ISSUE", "CELL+ MAG"), ("ASSEMBLE", "CELL+ ARM"), ("RECYCLE", "CELL+ LIFT"),
    ("FILM", "CELL WRAP+"), ("RELEASE", "WRAP PAD+"), ("CART", "PAD AGV+"),
    ("TRANSFER", "AGV+ GANTRY"),
)
_FORM = (
    ("FORM_SETUP", "TABLE+ TECH"), ("FORM_PICK", "TABLE+ RIG"),
    ("FORM_FIX", "TABLE+ TECH"), ("FORM_TRANSFER", "TABLE SHUTTLE"),
)
_BIND = {"TOTE": "LID", "LOOSE": "CARTON", "SKID": "HOIST"}


def _unit(kind, unit, rows, feed, refill, params):
    chain = _Chain(rows, feed)
    times = unit["times"]
    if kind == "NEW":
        bind = _BIND[unit["carrier"]]
        steps = (("GAUGE", "BENCH+ GAUGE HAND"), ("BUILD", "BENCH+ PACKBOT"),
                 ("BIND", "BENCH+ " + bind), ("DOLLY", "BENCH DOLLY"))
    else:
        steps = _AUTO if kind == "AUTO" else _FORM
    for name, roles in steps:
        if name == "ISSUE" and refill:
            chain.step("SUPPLY", params["magazineS"], "CELL+ MAG")
        chain.step(name, times[name], roles)
    ready = chain.end
    if kind == "AUTO":
        # TRANSFER 完成交接即计入齐货，AGV 空返独立结束。
        chain.step("RETURN", times["RETURN"], "AGV")
    chain.finish()
    return ready


def _ready(bills, orders, jobs, refill, params):
    units, ready, count = set(), {}, 0
    for key, bill in bills.items():
        order, kind, cargo = orders[key], bill["kind"], bill["units"]
        feed = jobs.pop(key, [])
        _need(type(cargo) is list and bill["side"] in ("A", "B"), "单元清单或货源错误")
        if kind == "HOLD":
            _need(not cargo and not feed and all(order[k] is None for k in ("ready", "floorOut", "trip", "exit")),
                  "移交票进入作业线或车次")
            continue
        _need(kind in ("AUTO", "FORM", "NEW") and cargo and len(feed) == 1, "作业线或交料次数错误")
        reentry = bill["reentry"]
        move = "REJOIN" if reentry else "FEEDIN"
        end = feed[0][4]
        release = order["zoneOut" if reentry else "inOut"]
        _need(type(reentry) is bool and (kind == "FORM" or reentry == (kind == "NEW"))
              and feed[0][1] == move and _nat(order["reserved"]) and feed[0][2] == order["reserved"]
              and _nat(release) and release == end,
              "交料动作与票面时点不符")
        _resources(move, feed[0][5], "PORTER MOVER")
        completed = []
        for unit in cargo:
            uid = unit["id"]
            _need(type(uid) is str and uid.strip() and uid not in units and uid not in bills, "单元作业主体冲突")
            units.add(uid)
            rows = jobs.pop(uid, [])
            completed.append(_unit(kind, unit, rows, end, uid in refill, params))
            count += len(rows)
        ready[key] = max(completed)
        _need(_nat(order["ready"]) and order["ready"] == ready[key], "整票齐货时间错误")
    return ready, units, count


def _vehicle(trip, rows, bills, orders, ready, loaded, params):
    keys = trip["orders"]
    _need(type(keys) is list and keys and len(keys) == len(set(keys))
          and all(k in ready and k not in loaded for k in keys), "车单重复、缺失或含未齐货票")
    loaded.update(keys)
    mixed = len({bills[k]["side"] for k in keys}) == 2
    stamps = ("close", "call", "ready", "arrive", "check", "back", "exit")
    _need(all(_nat(trip[k]) for k in stamps) and trip["mixed"] is mixed
          and max(ready[k] for k in keys) == trip["ready"] < trip["close"] <= trip["call"],
          "整车货源、齐货或呼叫时点不符")
    cargo = [(k, u) for k in keys for u in bills[k]["units"]]
    positions = trip["placements"]
    _need(trip["units"] == [u["id"] for _, u in cargo] and type(positions) is list
          and len(positions) == len(cargo), "整票单元或进厢次序错误")

    chain = _Chain(rows, trip["call"])
    chain.step("BOOK", params["responseS"])
    chain.step("INBOUND", params["approachS"])
    _need(chain.end == trip["arrive"], "车辆到场时间错误")
    chain.step("CHECKIN", params["checkS"], "GATE PARK+")
    _need(chain.end == trip["check"], "门检完成时间错误")
    chain.step("BACK", params["backS"], "DOCK+ YARD PARK")
    _need(chain.start == trip["back"] and chain.held["DOCK"] == trip["bay"], "倒车时点或月台错误")
    chain.step("PREPARE", params["prepareS"], "DOCK+")
    if mixed:
        chain.step("ACCEPT", 120, "DOCK+ CARRIER INSPECTOR")

    pickup, travel = {}, 0
    for (key, unit), placement in zip(cargo, positions):
        kind, times = bills[key]["kind"], unit["times"]
        hand = {"AUTO": "GANTRY", "FORM": "SHUTTLE", "NEW": "DOLLY"}[kind]
        prefix = "FORM_" if kind == "FORM" else ""
        chain.step("POSITION", times["POSITION"], "DOCK+ FORK+")
        chain.step("PRESENT", times[prefix + "PRESENT"], "DOCK+ FORK+ " + hand)
        pickup[key] = chain.end
        length = unit["mm"][0]
        _need(type(placement) is list and len(placement) == 4 and placement[0] == unit["id"]
              and _nat(placement[1]) and _nat(length, 1), "进厢距离或单元次序错误")
        # 纵向中心离门距离，单元半长及每开始一米均向上取整。
        allowance = 3 * ((placement[1] + (length + 1) // 2 + 999) // 1000)
        base = times[prefix + "LOAD"]
        _need(_nat(base, 1), "进厢基础工时错误")
        chain.step("LOAD", base + allowance, "DOCK+ FORK")
        travel += allowance
    chain.step("SECURE", params["secureS"], "DOCK+ INSPECTOR")
    chain.step("EXIT", params["exitS"], "DOCK YARD GATE")
    chain.finish()
    _need(chain.end == trip["exit"], "整车离场时间错误")
    for key in keys:
        order = orders[key]
        _need(order["trip"] == trip["id"] and _nat(order["floorOut"]) and order["floorOut"] == pickup[key]
              and _nat(order["exit"]) and order["exit"] == chain.end, "逐票交出、车次或离场时间错误")
    return travel


def inspect_motion(bills, raw, params):
    """核对交料后的动作与车次时点。其他模块负责锁覆盖、资源容量、空间和关单分车。"""
    try:
        bills, orders, trips = _index(bills), _index(raw["orders"]), _index(raw["trips"])
        _need(bills and bills.keys() == orders.keys() and trips.keys().isdisjoint(bills), "票车主体不符")
        jobs, refill = _jobs(raw["ops"], bills, params)
        ready, units, unit_ops = _ready(bills, orders, jobs, refill, params)
        _need(units.isdisjoint(trips), "单元与车次主体冲突")
        loaded, travel, trip_ops = set(), 0, 0
        for key, trip in trips.items():
            rows = jobs.pop(key, [])
            travel += _vehicle(trip, rows, bills, orders, ready, loaded, params)
            trip_ops += len(rows)
        _need(not jobs and loaded == ready.keys(), "存在额外动作或未发运的齐货票")
        return dict(ordersN=len(orders), shippedN=len(loaded), unitsN=len(units), tripsN=len(trips),
                    mixedN=sum(t["mixed"] for t in trips.values()), supplyN=len(refill),
                    unitOpsN=unit_ops, tripOpsN=trip_ops, loadTravelS=travel)
    except (KeyError, TypeError, IndexError, AttributeError):
        raise ValueError("动作审计字段缺失或格式错误") from None
