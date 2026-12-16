"""Independent LY-WH-1.0 ledger checks. No scheduler, external data or file I/O.

All intervals are half open. Only aggregate counts leave this module. A pass
checks the declared simulation contract, never physical suitability or release.
"""
from bisect import bisect_right
from collections import Counter, defaultdict
from heapq import heappop, heappush
from math import prod
from re import fullmatch


def _need(ok, why):
    if not ok:
        raise ValueError(why)


def _nat(x, minimum=0):
    return type(x) is int and x >= minimum


def _name(x):
    return isinstance(x, str) and x and x.strip() == x


def _array(values, size=None):
    _need(isinstance(values, list) and (size is None or len(values) == size), "数组类型或字段数量")
    return values


def _index(rows):
    by_id = {}
    for row in _array(rows):
        key = row["id"]
        _need(_name(key) and key not in by_id, "编号缺失或重复")
        by_id[key] = row
    return by_id


def _dimensions(values, size):
    _need(all(_nat(x, 1) for x in _array(values, size)), "长宽高应为正整数毫米")
    return values


def _units(ticket):
    units = _array(ticket["units"])
    _need(_nat(ticket["pieces"], 1) and _nat(ticket["weightG"], 1) and _nat(ticket["declaredMm3"], 1),
          "票面件重体积须为正整数")
    flags = _array(ticket.get("flags", []))
    if ticket["kind"] == "HOLD":
        _need(not units and _name(ticket["reason"]), "输入留置票有装载单元或无原因")
        return units
    _need(ticket["kind"] in ("AUTO", "FORM") and units, "输入票类别或单元缺失")
    _need(not flags, "安全标记未拦截")
    routes = ("CONDITIONAL", "PRECISION") if ticket["kind"] == "AUTO" else ("FORM",)
    _need(ticket["route"] in routes, "处理类别与准入路径不符")
    ranges = any("first" in u or "last" in u for u in units)
    cursor = 1
    for u in units:
        _dimensions(u["mm"], 3)
        _need(_name(u["id"]) and _name(u["carrier"]) and u["carrier"] == units[0]["carrier"],
              "单位编号或载具不一致")
        _need(all(_nat(u[x], 1) for x in ("pieces", "netG", "grossG", "declaredMm3"))
              and _nat(u["tareG"]) and u["netG"] + u["tareG"] == u["grossG"], "单元数量或毛重")
        if ranges:
            _need(_nat(u["first"]) and _nat(u["last"]) and u["first"] == cursor
                  and u["last"] == cursor + u["pieces"] - 1, "整票分件范围重复或断档")
            cursor += u["pieces"]
    if ticket["kind"] == "AUTO":
        _need(units[0]["carrier"] == "PALLET", "普通托载具不符")
    else:
        _need(units[0]["carrier"] in ("BAG", "DRUM", "LONG", "PANEL", "COIL", "ODD"), "专具类型不符")
    for field, key in (("pieces", "pieces"), ("netG", "weightG"), ("declaredMm3", "declaredMm3")):
        _need(sum(u[field] for u in units) == ticket[key], "整票件重体积不守恒")
    return units


def _placement(truck, trip, units):
    length, width, height = _dimensions(truck["mm"], 3)
    door_w, door_h = _dimensions(truck["door_mm"], 2)
    gap, end = truck["gapMm"], truck["endMm"]
    _need(length == 9600 and _nat(gap) and _nat(end) and all(_nat(truck[k], 1)
          for k in ("payload_g", "limit_mm3", "maxUnits")), "9.6 米车型参数或净距")
    _need(0 < len(units) <= truck["maxUnits"], "单车单元上限")
    _need(_nat(trip["grossG"]) and sum(u["grossG"] for u in units) == trip["grossG"]
          <= truck["payload_g"], "毛重错误或超出额定载重")
    _need(_nat(trip["outerMm3"]) and sum(prod(u["mm"]) for u in units) == trip["outerMm3"]
          <= truck["limit_mm3"], "体积错误或超出额定容积")
    cursor = length - end
    for u, row in zip(units, _array(trip["placements"], len(units))):
        key, x, y, z = _array(row, 4)
        dx, dy, dz = u["mm"]
        _need(key == u["id"] and _nat(x) and _nat(z) and type(y) in (int, float), "装载身份或坐标类型")
        _need(dy <= min(width, door_w) and dz <= min(height, door_h), "厢体或门洞越界")
        _need(x == cursor - dx and x >= end and y * 2 == width - dy and z == 0,
              "装车顺序、净距或单排单层坐标")
        cursor = x - gap


def _operations(rows, owners, clock):
    groups = defaultdict(list)
    for row in _array(rows):
        owner, step, ready, start, end, resources = _array(row, 6)
        _need(owner in owners and _name(step), "工序主体或名称")
        _need(all(_nat(t) and t in clock for t in (ready, start, end))
              and ready <= start < end, "工序时钟或时段")
        _need(all(_name(k) for k in _array(resources)) and len(resources) == len(set(resources)),
              "工序资源缺名或重复")
        groups[owner].append(row)
    _need(groups.keys() == owners, "缺少作业主体")
    for ops in groups.values():
        ops.sort(key=lambda row: row[3])
    return groups


def _stock(params, rows, orders, tickets, clock):
    cap, period = params["stock"], params["stockS"]
    _need(_nat(period, 1) and all(_name(k) and _nat(v, 1) for k, v in cap.items()), "库存参数")
    expected = {}
    last = 0
    for key, order in orders.items():
        if order["kind"] == "HOLD":
            last = max(last, order["decision"])
        else:
            last = max(last, order["reserved"])
            units = tickets[key]["units"]
            expected[key] = (order["reserved"], units[0]["carrier"], -len(units))
    # A withdrawal makes exactly one future top-up due, irrespective of how
    # many later withdrawals fall in the same period. No zero entries are logged.
    due = dict.fromkeys(cap, 0)
    balance = dict.fromkeys(cap, 0)
    previous = 0
    for row in _array(rows):
        t, k, delta, reported, owner = _array(row, 5)
        _need(_nat(t) and previous <= t and t in clock and k in cap and type(delta) is int
              and delta != 0 and _nat(reported), "库存时序或字段")
        previous = t
        if delta > 0:
            _need(owner == "SUPPLY" and due[k] == t and reported == cap[k], "载具补库时点或数量")
            due[k] = None
        else:
            _need(expected.pop(owner, None) == (t, k, delta), "载具未按整票领用")
            _need(due[k] is None or due[k] > t, "缺少按期补库")
            due[k] = (t // period + 1) * period
        balance[k] += delta
        _need(balance[k] == reported <= cap[k], "库存余额不守恒")
    final_due = ((last + period - 1) // period) * period
    _need(not expected and all(t is None or t > final_due for t in due.values()), "缺少领用或补库")
    return balance


def _admission(params, orders, active, stage, stock):
    """Check each interval after all same-second reservations and releases."""
    changes = defaultdict(list)
    for key, ticket in active.items():
        start, end = orders[key]["decision"], orders[key]["reserved"]
        if start < end:
            kind, count = ticket["units"][0]["carrier"], len(ticket["units"])
            changes[start].append((kind, count, 1))
            changes[end].append((kind, count, -1))
    free = params["stageCount"]
    slots, delivery = Counter(), defaultdict(list)
    for begin, end in stage.values():
        slots[begin] -= 1
        slots[end] += 1
    for t, kind, _, balance, _ in stock:
        delivery[t].append((kind, balance))
    waiting, balances = defaultdict(Counter), Counter()
    for t in sorted(changes.keys() | slots.keys() | delivery.keys()):
        free += slots[t]
        for kind, value in delivery[t]:
            balances[kind] = value
        for kind, count, delta in changes[t]:
            waiting[kind][count] += delta
            if not waiting[kind][count]:
                del waiting[kind][count]
        for kind, counts in waiting.items():
            _need(not counts or min(counts) > min(free, balances[kind]), "有足额载具与存位却未准入")


# Required roles per step. A '+' suffix means the same instance stays leased
# through any wait until the next step. MAG is reacquired between supply and issue.
_ROLES = {
    "SCAN": "RFID", "REVIEW": "REVIEW",
    "ADMIT": "BELT+", "DWS": "BELT+ DWS", "FEED": "BELT+", "CELL": "BELT CELL+",
    "SUPPLY": "CELL+ MAG", "ISSUE": "CELL+ MAG", "ASSEMBLE": "CELL+ ARM",
    "RECYCLE": "CELL+ LIFT", "FILM": "CELL WRAP+", "RELEASE": "WRAP PAD+",
    "CART": "PAD AGV+", "TRANSFER": "AGV+ GANTRY", "RETURN": "AGV",
    "FORM_SETUP": "TABLE+ TECH", "FORM_PICK": "TABLE+ RIG", "FORM_FIX": "TABLE+ TECH",
    "FORM_TRANSFER": "TABLE SHUTTLE",
    "BOOK": "", "INBOUND": "", "CHECKIN": "GATE", "BACK": "DOCK+ YARD", "PREPARE": "DOCK+",
    "POSITION": "DOCK+ FORK+", "PRESENT": "DOCK+ FORK+ GANTRY", "FORM_PRESENT": "DOCK+ FORK+ SHUTTLE",
    "LOAD": "DOCK+ FORK", "FORM_LOAD": "DOCK+ FORK", "SECURE": "DOCK+ INSPECTOR",
    "EXIT": "DOCK YARD GATE",
}


def _blocked(full, needed, begin, end):
    """The union of saturated intervals must explain the entire queue wait."""
    cursor = begin
    while cursor < end:
        extended = cursor
        for role in needed:
            spans = full[role]
            i = bisect_right(spans, (cursor, float("inf"))) - 1
            if i >= 0:
                extended = max(extended, spans[i][1])
        _need(extended > cursor, "作业等待期间有可用资源")
        cursor = extended


def _locks(params, review, rows, groups, stage, clock, allocation):
    counts = {**params["pools"], "REVIEW": review}
    requirements = _ROLES
    if "PARK" in counts:
        # The queue before CHECKIN stays outside. Parking remains leased even
        # if the driver must wait for the last unit before requesting a bay.
        requirements = {**_ROLES, "CHECKIN": "GATE PARK+", "BACK": "DOCK+ YARD PARK"}
    _need(counts.get("STAGE", params["stageCount"]) == params["stageCount"], "存位参数")
    counts["STAGE"] = params["stageCount"]
    _need(all(_name(r) and _nat(n, 1) for r, n in counts.items()), "资源池参数")
    devices = {f"{r}.{i}": (r, i) for r, n in counts.items() for i in range(1, n+1)}
    events, holds, expected, full = defaultdict(list), Counter(), Counter(), defaultdict(list)
    slots = {}
    for row in _array(rows):
        owner, dev, begin, end = _array(row, 4)
        _need(dev in devices and owner in groups and _nat(begin) and _nat(end)
              and begin < end and begin in clock and end in clock, "资源实例、持有人或时段")
        role, number = devices[dev]
        events[role].extend(((begin, 1, number), (end, -1, number)))
        if role == "STAGE":
            _need(owner not in slots and stage.get(owner) == (begin, end), "存位归属或持有期")
            slots[owner] = number
        else:
            holds[owner, dev, begin, end] += 1
    _need(stage.keys() == slots.keys(), "单元缺存位")
    # The negative stock rows give tie order for same-second stage claims.
    assigned = defaultdict(list)
    for key in allocation:
        assigned[stage[key][0]].append(slots[key])
    _need(all(ids == sorted(ids) for ids in assigned.values()), "同秒存位分配顺序")
    peaks = dict.fromkeys(counts, 0)
    for role, edges in events.items():
        # Releases precede allocations at a shared endpoint. Simultaneous
        # allocations may be reported in any order, so sort by instance id.
        free = list(range(1, counts[role]+1))
        occupied = set()
        for at, change, i in sorted(edges):
            if change < 0:
                _need(i in occupied, "重复释放")
                if not free:
                    if full[role] and full[role][-1][1] == saturated:
                        saturated = full[role].pop()[0]
                    full[role].append((saturated, at))
                occupied.remove(i)
                heappush(free, i)
            else:
                _need(i not in occupied, "资源重复占用")
                _need(free and heappop(free) == i, "未按最小空闲号分配")
                occupied.add(i)
                if not free:
                    saturated = at
                peaks[role] = max(peaks[role], len(occupied))
        _need(not occupied, "资源未释放")
    for owner, ops in groups.items():
        leases = {}
        for _, step, ready, begin, end, devices_used in ops:
            roles = {r.rstrip("+"): r.endswith("+") for r in requirements[step].split()}
            actual = {devices[dev][0]: dev for dev in devices_used}
            _need(len(actual) == len(devices_used) and actual.keys() == roles.keys()
                  and leases.keys() <= actual.keys(), f"{step} 资源角色错误")
            _blocked(full, roles.keys() - leases.keys(), ready, begin)
            for role, dev in actual.items():
                previous, since = leases.setdefault(role, (dev, begin))
                _need(previous == dev, f"{step} 跨工序更换设备")
                if not roles[role]:
                    expected[owner, dev, since, end] += 1
                    del leases[role]
        _need(not leases, "工序尾部仍有占用")
    _need(expected == holds, "资源锁与工序不对应或等待持锁中断")
    return peaks


def _chain(ops, names, initial, cargo_ready=0):
    _need([r[1] for r in ops] == names, "工序遗漏、重复或顺序错误")
    for _, step, ready, start, end, _ in ops:
        if step == "BACK":
            initial = max(initial, cargo_ready)
        _need(ready == initial, f"{step} 队列时点与前序不连续")
        if step in ("BOOK", "INBOUND"):
            _need(ready == start, "调车或来车时钟")
        initial = end


def _duration(op, seconds):
    _need(_nat(seconds, 1) and op[4] - op[3] == seconds, f"{op[1]} 工时不符")


def _intake(tickets, orders, scenario, params, clock):
    units, active, held = {}, {}, []
    index = scenario["clock"]
    _need(_nat(index) and index < 3 and all(type(scenario[f]) is bool for f in ("precision", "forms")),
          "情景开关或扫描时点索引")
    seen = set()
    for key, ticket in tickets.items():
        order = orders[key]
        stop = ticket["stop"]
        _need(_name(stop), "候选站点缺失")
        if "lane" in ticket or "stopLanes" in params:
            lane = ticket["lane"]
            _need(_name(lane) and fullmatch(r"L[0-9]{2}", lane) and fullmatch(lane + r"-P[0-9]{2}", stop),
                  "候选站点与线路不符")
            if "stopLanes" in params:
                _need(params["stopLanes"].get(stop) == lane, "候选站点不在指定线路")
                _need("flags" in ticket, "缺少安全标记字段")
        cargo = _units(ticket)
        for u in cargo:
            _need(u["id"] not in seen and u["id"] not in tickets, "单元编号冲突")
            seen.add(u["id"])
        kind, reason = ticket["kind"], ticket["reason"]
        if kind == "AUTO" and ticket["route"] == "PRECISION" and not scenario["precision"]:
            kind, reason = "HOLD", "PRECISION_BLOCK"
        elif kind == "FORM" and not scenario["forms"]:
            kind, reason = "HOLD", "FORM_OFF"
        _need((order["kind"], order["reason"]) == (kind, reason), "分流类别或原因")
        scans = _array(ticket["scans"], 3)
        _need(_nat(scans[index]) and scans[index] < 86400 and order["scan"] == scans[index], "入仓扫描时点")
        fields = ["scan", "screen", "decision"]
        if kind == "HOLD":
            _need(all(order[x] is None for x in ("reserved", "ready", "trip", "exit"))
                  and order["hold"] == order["decision"] and order["holdArea"] in ("HOLD", "OVERFLOW"),
                  "留置票存在发运状态或未登记")
            fields.append("hold")
            held.append((order["hold"], order["holdArea"], ticket["declaredMm3"]))
        else:
            _need(order["hold"] is None and order["holdArea"] is None and _name(order["trip"]),
                  "发运票留置或未关联车次")
            fields.extend(["reserved", "ready", "exit"])
            active[key] = ticket
            units.update((u["id"], u) for u in cargo)
        _need(all(_nat(order[x]) and order[x] in clock for x in fields)
              and [order[x] for x in fields] == sorted(order[x] for x in fields), "逐票时钟或先后关系")
    remaining = params["holdMm3"]
    _need(_nat(remaining), "留置额度")
    # At a tie, successful admissions precede overflow checks. Without a
    # within-second sequence this tests existence of a feasible admission order.
    for _, area, volume in sorted(held):
        _need((volume <= remaining) == (area == "HOLD"), "留置额度分配不符")
        if area == "HOLD":
            remaining -= volume
    return active, units


def _inhouse(orders, active, groups, params):
    issues = []
    for key, order in orders.items():
        ops = groups[key]
        names = ["SCAN"] if order["kind"] == "AUTO" else ["SCAN", "REVIEW"]
        _chain(ops, names, order["scan"])
        _duration(ops[0], params["scanS"])
        if len(ops) == 2:
            _duration(ops[1], params["reviewS"])
        _need(ops[0][4] == order["screen"] and ops[-1][4] == order["decision"], "量检复核时点")
        if key not in active:
            continue
        stored = []
        for unit in active[key]["units"]:
            steps = groups[unit["id"]]
            if order["kind"] == "FORM":
                expected = ["FORM_SETUP", "FORM_PICK", "FORM_FIX", "FORM_TRANSFER"]
            else:
                supply = any(op[1] == "SUPPLY" for op in steps)
                expected = ["ADMIT", "DWS", "FEED", "CELL"] + (["SUPPLY"] if supply else []) + [
                    "ISSUE", "ASSEMBLE", "RECYCLE", "FILM", "RELEASE", "CART", "TRANSFER", "RETURN"]
            _chain(steps, expected, order["reserved"])
            for op in steps:
                step = op[1]
                _duration(op, params["magazineS"] if step == "SUPPLY" else unit["times"][step])
                if step in ("TRANSFER", "FORM_TRANSFER"):
                    stored.append(op[4])
                if step == "ISSUE":
                    issues.append((op[3], supply))
        _need(order["ready"] == max(stored), "全票实际入位时点")
    for i, (_, supplied) in enumerate(sorted(issues)):
        _need(_nat(params["magazineN"], 1) and supplied == (i > 0 and i % params["magazineN"] == 0),
              "空托补给次数或次序")


def _trips(params, trips, orders, active, groups, clock):
    loaded, stage = set(), {}
    wave = params["waveS"]
    _need(_nat(wave, 1) and _nat(params["offers"], 1), "波次参数")
    load_times = None
    if "palletLoadS" in params:
        load_times = _array(params["palletLoadS"], 7)
        _need(all(_nat(t, 1) for t in load_times) and params["truck"]["maxUnits"] <= len(load_times),
              "普通托装车时长表")
    if "endClearanceMm" in params:
        _need(_nat(params["endClearanceMm"]) and params["truck"]["endMm"] == params["endClearanceMm"],
              "两端净距与车型参数不符")
    for key, tr in trips.items():
        fields = ("close", "call", "arrive", "check", "ready", "back", "exit")
        _need(all(_nat(tr[x]) and tr[x] in clock for x in fields), "车次时钟")
        _need(tr["call"] >= tr["close"] and tr["call"] % wave == 0, "用车时点")
        cargo, steps = [], ["BOOK", "INBOUND", "CHECKIN", "BACK", "PREPARE"]
        for ticket in _array(tr["orders"]):
            _need(ticket in active and ticket not in loaded, "车单留置票、未知票或重复票")
            loaded.add(ticket)
            source, order = active[ticket], orders[ticket]
            _need(order["trip"] == key and order["exit"] == tr["exit"], "逐票车次或离仓时间")
            _need(tr["close"] == (order["reserved"] // wave + 1) * wave, "占位波次")
            _need(tr["stop"] == source["stop"] and tr["carrier"] == source["units"][0]["carrier"],
                  "车次站点或载具混用")
            for unit in source["units"]:
                cargo.append((unit, order["reserved"]))
                steps.extend(["POSITION", "FORM_PRESENT", "FORM_LOAD"] if order["kind"] == "FORM"
                             else ["POSITION", "PRESENT", "LOAD"])
        _need(cargo and tr["units"] == [u["id"] for u, _ in cargo], "整票同车单元清单或顺序")
        _placement(params["truck"], tr, [u for u, _ in cargo])
        _need(tr["ready"] == max(orders[t]["ready"] for t in tr["orders"]), "整车齐货时点")
        ops = groups[key]
        _chain(ops, steps + ["SECURE", "EXIT"], tr["call"], tr["ready"])
        for op, name in zip(ops[:5] + ops[-2:], ("response", "approach", "check", "back", "prepare", "secure", "exit")):
            _duration(op, params[name + "S"])
        _need(tr["bay"] in ops[3][5] and tr["bay"].startswith("DOCK."), "车次月台与作业不符")
        _need((tr["arrive"], tr["check"], tr["back"], tr["exit"]) ==
              (ops[1][4], ops[2][4], ops[3][3], ops[-1][4]), "车次作业与汇总不符")
        for i, (unit, reserved) in enumerate(cargo):
            segment = ops[5+3*i:8+3*i]
            for op in segment:
                seconds = (load_times[i] if op[1] == "LOAD" and load_times is not None
                           else unit["times"][op[1]])
                _duration(op, seconds)
            stage[unit["id"]] = (reserved, segment[1][4])
    _need(loaded == active.keys(), "车单遗漏已处理票")
    return stage


def _dispatch(params, trips, active, orders, allocation):
    """Reconstruct next-fit groups from stock withdrawals, then assign offers FIFO.

    All units already passed individual door and envelope checks in _placement.
    Charging one extra gap to both the vehicle budget and each nonempty row
    makes the four remaining limits additive, including multi-unit tickets.
    """
    truck, wave, offers = params["truck"], params["waveS"], params["offers"]
    gap = truck["gapMm"]
    limits = (truck["maxUnits"], truck["mm"][0] - 2*truck["endMm"] + gap,
              truck["payload_g"], truck["limit_mm3"])
    tails, manifests = {}, []
    for key in allocation:
        ticket = active[key]
        units = ticket["units"]
        group = (orders[key]["reserved"] // wave, ticket["stop"], units[0]["carrier"])
        demand = (len(units), sum(u["mm"][0]+gap for u in units),
                  sum(u["grossG"] for u in units), sum(prod(u["mm"]) for u in units))
        index, capacity = tails.get(group, (None, limits))
        if index is None or any(x > limit for x, limit in zip(demand, capacity)):
            index, capacity = len(manifests), limits
            manifests.append([])
        manifests[index].append(key)
        tails[group] = index, tuple(limit-x for x, limit in zip(demand, capacity))
    _need([t["orders"] for t in trips.values()] == manifests, "同波次站点载具组车或票序不符")
    at = remaining = 0
    for tr in trips.values():
        if tr["close"] > at:
            at, remaining = tr["close"], offers
        elif remaining == 0:
            at, remaining = at + wave, offers
        _need(tr["call"] == at, "跨车波次供给或先进先出顺序不符")
        remaining -= 1


def _timeline(params, orders, trips, result, ticks):
    horizon, deadline = params["horizonS"], params["deadlineS"]
    _need(_nat(horizon) and _nat(deadline) and _nat(result["last"]) and result["last"] == max(ticks)
          and _nat(params["maxS"], 1) and result["last"] <= params["maxS"], "清场时钟")
    cuts = _array(result["cuts"], horizon // 86400)
    expected = {o["scan"] for o in orders.values()} | {op[4] for op in result["ops"]}
    for index, row in enumerate(cuts, 1):
        at = index * 86400
        expected.add(at)
        left = overdue = blocked = overflow = 0
        for o in orders.values():
            departed = o["exit"] is not None and o["exit"] <= at
            left += departed
            overdue += (o["exit"] if departed else at) - o["scan"] > deadline
            if o["hold"] is not None and o["hold"] <= at:
                blocked += 1
                overflow += o["holdArea"] == "OVERFLOW"
        _need(all(_nat(v) for v in _array(row, 6)) and
              row == [at, left, len(orders)-left, overdue, blocked, overflow], "日截面与逐票状态不符")
    last = max(o["decision"] if o["reserved"] is None else o["reserved"] for o in orders.values())
    wave, period = params["waveS"], params["stockS"]
    # An already queued periodic callback may fire after allocation is done.
    optional = set()
    for start, interval, limit in ((0, period, last), (wave, wave, max(
            [last] + [tr["call"] for tr in trips.values()]))):
        stop = ((limit + interval - 1) // interval) * interval
        _need(stop // interval <= len(ticks), "周期时刻缺失")
        expected.update(range(start, stop+1, interval))
        if stop == last:
            optional.add(stop + interval)
    _need(expected <= ticks <= expected | optional, "事件时钟缺失或多余")


def verify(payload: dict, scenario: dict, result: dict, clock: list[int]) -> dict:
    """Validate a single scenario and its own event clock. Reject malformed JSON as ValueError."""
    try:
        _need(_array(clock) and all(_nat(t) for t in clock) and clock == sorted(set(clock)),
              "事件时钟未严格递增")
        ticks = set(clock)
        _need(_index(payload["scenarios"])[scenario["id"]] == scenario and result["id"] == scenario["id"],
              "情景与输入不符")
        _need(result["release"] is False and all(payload[k] is False for k in
              ("production", "optimization", "realRelease")), "仿真授权标志错误")
        params = payload["params"]
        tickets = _index(payload["tickets"])
        orders, trips = _index(result["orders"]), _index(result["trips"])
        _need(tickets and tickets.keys() == orders.keys(), "订单遗漏或新增")
        active, units = _intake(tickets, orders, scenario, params, ticks)
        owners = set(orders) | set(trips) | set(units)
        _need(len(owners) == len(orders)+len(trips)+len(units) and "SUPPLY" not in owners, "主体编号冲突")
        groups = _operations(result["ops"], owners, ticks)
        _inhouse(orders, active, groups, params)
        stage = _trips(params, trips, orders, active, groups, ticks)
        balance = _stock(params, result["stock"], orders, tickets, ticks)
        allocation = [key for _, _, delta, _, key in result["stock"] if delta < 0]
        _dispatch(params, trips, active, orders, allocation)
        unit_order = [u["id"] for key in allocation for u in active[key]["units"]]
        peaks = _locks(params, scenario["review"], result["locks"], groups, stage, ticks, unit_order)
        _admission(params, orders, active, stage, result["stock"])
        _timeline(params, orders, trips, result, ticks)
        return dict(status="PASS", orders=len(orders), held=len(orders)-len(active), shipped=len(active),
                    trips=len(trips), units=len(units), ops=len(result["ops"]), locks=len(result["locks"]),
                    capacity_peak=peaks, closing_stock=balance, clock_ticks=len(clock), last_s=clock[-1])
    except (KeyError, IndexError, TypeError, AttributeError, OverflowError):
        raise ValueError("事件契约字段缺失或数据类型不符") from None
