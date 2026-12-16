"""LY-OPS-1.0 入库、异常与责任移交的独立账本校核。只返回匿名汇总。"""

from collections import Counter, defaultdict
from heapq import heappop, heappush
from itertools import groupby
from typing import NamedTuple


_ROLES = {
    "UNLOAD": "RECV PORTER MOVER", "SCAN": "RFID", "REVIEW": "REVIEW",
    "FEEDIN": "PORTER MOVER", "PUT": "PORTER MOVER", "EXAM": "EXPERT",
    "REPACK": "EXPERT PORTER", "REJOIN": "PORTER MOVER", "HANDOFF": "RETURNBAY PORTER MOVER",
}
_ISO = {"PUT": "ISOTECH ISOMOVER", "EXAM": "ISOTECH", "HANDOFF": "RETURNBAY ISOTECH ISOMOVER"}
_HARD = {"LEGACY_RISK", "NAME_MISSING", "PANEL_VEHICLE_MISMATCH", "OIL_CONTAINER_CONTENTS", "ENERGY_STORAGE"}
_GENERIC = {"GENERIC_FORM_TERM", "GENERIC_GOODS_TERM"}
_DAY = 86400


def _need(valid, message):
    if not valid:
        raise ValueError(message)


def _nat(value, minimum=0):
    return type(value) is int and value >= minimum


def _array(values, size=None):
    _need(isinstance(values, list) and (size is None or len(values) == size), "数组类型或长度不符")
    return values


def _index(rows):
    result = {}
    for row in _array(rows):
        key = row["id"]
        _need(isinstance(key, str) and key.strip() and key not in result, "票号缺失或重复")
        result[key] = row
    return result


def _ceil(value, divisor):
    return (value + divisor - 1) // divisor


def _demand(source, ticket, sc, flow):
    for field in ("pieces", "weightG", "declaredMm3", "scans", "flags", "route"):
        _need(ticket[field] == source[field], "分支票与原票不符")
    for field in ("lane", "stop", "hint"):
        _need(ticket.get(field) == source.get(field), "分支票的线路、站点或形态变动")
    pieces, grams, volume = (ticket[k] for k in ("pieces", "weightG", "declaredMm3"))
    _need(all(_nat(x, 1) for x in (pieces, grams, volume)), "票面件重体积须为正整数")
    batch = flow["batch"]
    n = max(_ceil(pieces, batch["pieces"]), _ceil(grams, batch["kg"] * 1000),
            _ceil(volume, batch["m3"] * 10**9))
    _need(_nat(ticket["intakeN"], 1) and ticket["intakeN"] == n, "接货批次数错误")
    _need(all(type(ticket[k]) is bool for k in ("hard", "generic", "reentry")), "风险或回线标志错误")
    signals = set(_array(ticket["signals"]))
    _need(ticket["hard"] == bool(_array(source["flags"]) or signals & _HARD), "风险标记与原始风险或名称阻断不符")
    _need(ticket["generic"] == bool(signals & _GENERIC), "宽泛货名标记不符")
    kind = ticket["kind"]
    units = _array(ticket["units"])
    intercepted = ticket["hard"] or (sc["strict"] and ticket["generic"])
    if intercepted:
        _need(kind == "HOLD", "需拦截票被放行")
    if ticket["reentry"]:
        _need(sc["branch"] in ("return", "strict") and kind == "FORM" and source["kind"] == "HOLD"
              and source["reason"] == "FORM_LIMIT" and source["route"] == "FORM" and not source["units"],
              "不合条件的回线票")
    else:
        _need(intercepted or kind == source["kind"], "缺失回线或原分流异常")
    if kind == "HOLD":
        reason = source["reason"] or ("SIGNAL" if ticket["hard"] else "GENERIC")
        _need(not units and ticket["reason"] == reason, "留置票原因或单元异常")
    else:
        valid = ((kind == "AUTO" and ticket["route"] in ("CONDITIONAL", "PRECISION"))
                 or (kind == "FORM" and ticket["route"] == "FORM"))
        _need(units and valid and ticket["reason"] is None, "可执行票缺单元或路径错误")
    numerator, denominator = _array(flow["ratio"], 2)
    return (_ceil(volume * numerator, denominator), grams, 1)


class _Claim(NamedTuple):
    queued: int
    at: int
    end: int
    demand: tuple


def _capacity(limit, divisor):
    volume, tonnes, orders = _array(limit, 3)
    _need(all(_nat(x, 1) for x in limit), "区域或移交容量参数")
    return (volume * 10**9 // divisor, tonnes * 10**6 // divisor, orders // divisor)


def _replay(claims, capacity, period=0):
    """重放整票 FIFO。普通区域按离区释放，外部确认按整点更新共用配额。"""
    used, peaks = [0, 0, 0], [0, 0, 0]
    releases = []
    previous = -1
    slots = 0
    pending, waits = Counter(), []

    def release(before):
        while releases and releases[0][0] < before:
            _, demand = heappop(releases)
            for j, amount in enumerate(demand):
                used[j] -= amount

    def blocked(claim):
        return any(used[j] + amount > capacity[j] for j, amount in enumerate(claim.demand))

    # 同秒入队的票可任意排列。先按实际取得额度的秒数区分先后。
    # 同秒排队且同秒取得的一组中，只须存在一张票可在此前挡住队首。
    # 两次取得之间仓容只会释放，因此检查取得前一秒即可。
    def by_time(c):
        return c.queued, c.at

    for (queued, at), group in groupby(sorted(claims, key=by_time), key=by_time):
        cohort = list(group)
        _need(queued <= at and previous <= at, "容量队列越序或提前取得")
        if period:
            first = (queued // period + 1) * period
            _need(at % period == 0 and first <= at <= max(first, previous + period), "移交确认窗口错误")
            if previous < at:
                if first <= previous:
                    _need(any(map(blocked, cohort)), "上期移交额度足够却延期")
                used = [0, 0, 0]
                slots += 1
        else:
            release(at)
            if max(previous, queued) < at:
                _need(any(map(blocked, cohort)), "有可用仓容却未取得")
            release(at + 1)
        for claim in cohort:
            _need(claim.end > at and not blocked(claim), "单票或累计容量超限，或占用区间为空")
            for i, amount in enumerate(claim.demand):
                used[i] += amount
                peaks[i] = max(peaks[i], used[i])
            if not period:
                heappush(releases, (claim.end, claim.demand))
                if queued < at:
                    pending[queued] += 1
                    pending[at] -= 1
                    waits.append(at - queued)
        previous = at
    stats = dict(peakMm3=peaks[0], peakG=peaks[1], peakOrders=peaks[2])
    if period:
        return dict(stats, slots=slots)
    release(float("inf"))
    current = peak = 0
    for t in sorted(pending):
        current += pending[t]
        peak = max(peak, current)
    _need(current == 0 and not any(used), "终态区域或队列仍占用")
    return dict(stats, queuedPeak=peak, queuedOrders=len(waits), waitMaxS=max(waits, default=0), waitSumS=sum(waits))


def _resources(result, orders, pools):
    """核对票级工序与实例锁，检查各相同资源组合的队列及等候完整性。"""
    jobs = defaultdict(dict)
    expected, actual = Counter(), Counter()
    additions, starts, ends = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in _array(result["ops"]):
        owner, name, queued, start, end, devices = _array(row, 6)
        if owner not in orders:
            _need(name not in _ROLES, "票级工序主体错误")
            continue
        _need(name in _ROLES and name not in jobs[owner], "票级工序未知或重复")
        _need(all(_nat(t) for t in (queued, start, end)) and queued <= start < end <= result["last"],
              "票级工序时段错误")
        required = _ISO.get(name, _ROLES[name]) if orders[owner]["zone"] == "ISO" else _ROLES[name]
        roles = frozenset(required.split())
        _need(len(_array(devices)) == len(roles) and {d.partition(".")[0] for d in devices} == roles,
              "票级工序资源组合错误")
        for d in devices:
            role, _, index = d.partition(".")
            _need(index.isdecimal() and 1 <= int(index) <= pools[role] and str(int(index)) == index,
                  "资源实例编号越界")
            expected[owner, d, start, end] += 1
        jobs[owner][name] = row
        additions[queued].append(roles)
        starts[start].append((queued, roles, devices))
        ends[end].extend(devices)
    for row in _array(result["locks"]):
        owner, device, begin, end = _array(row, 4)
        if owner in orders or device.partition(".")[0] in pools:
            _need(_nat(begin) and _nat(end), "资源锁时钟错误")
            actual[owner, device, begin, end] += 1
    _need(actual == expected, "票级工序与资源锁不对应")
    active, busy = set(), Counter()
    waiting, peaks = defaultdict(list), dict.fromkeys(pools, 0)
    for at in sorted(ends.keys() | additions.keys() | starts.keys()):
        for device in ends.get(at, []):
            active.remove(device)
            busy[device.partition(".")[0]] -= 1
        for roles in additions.get(at, []):
            heappush(waiting[roles], at)
        for queued, roles, devices in sorted(starts.get(at, []), key=lambda task: task[0]):
            _need(heappop(waiting[roles]) == queued, "相同资源需求的作业越过队首")
            _need(active.isdisjoint(devices), "票级资源实例重复占用")
            active.update(devices)
            busy.update(roles)
            for role in roles:
                peaks[role] = max(peaks[role], busy[role])
        for roles, queue in waiting.items():
            _need(not queue or any(busy[role] == pools[role] for role in roles), "票级作业有可用资源却未启动")
    _need(not active and not any(waiting.values()), "票级作业或资源未清空")
    return jobs, peaks


def _path(ticket, order, ops, demand, params, flow, claims, last):
    """按每票的应有路径消耗恰好一次工序，反推每个仓容区间及队列时点。"""
    def step(name, queued):
        _, _, actual, start, end, _ = ops.pop(name)
        if name in ("SCAN", "REVIEW"):
            duration = params[name.lower() + "S"]
        else:
            weights = _array(flow["times"][name], 4)
            quantities = (1, ticket["intakeN"], ticket["pieces"], len(ticket["units"]))
            duration = sum(a*b for a, b in zip(weights, quantities))
        _need(actual == queued and end - start == duration, f"{name} 排队时点或工时错误")
        return end

    kind, reentry = ticket["kind"], ticket["reentry"]
    _need(order["kind"] == kind and order["reason"] == ticket["reason"] and order["reentry"] is reentry,
          "分流、原因或回线记录不符")
    zone = ("ISO" if ticket["hard"] else "WAIT") if kind == "HOLD" or reentry else None
    _need(order["zone"] == order["holdArea"] == zone, "异常分区错误")
    fields = ("scan", "inAt", "inOut", "scanStart", "screen", "decision", "hold", "zoneAt", "zoneOut",
              "assessed", "queueAt", "reserved", "ready", "exit", "confirm", "handed")
    _need(all(order[k] is None or (_nat(order[k]) and order[k] <= last) for k in fields), "订单时钟类型或越界")
    arrival = _array(ticket["scans"])[0]
    _need(_nat(arrival) and arrival < _DAY and order["scan"] == arrival <= order["inAt"], "到场或接货时刻错误")
    unloaded = step("UNLOAD", order["inAt"])
    _need(ops["SCAN"][3] == order["scanStart"], "实际扫码开始时点错误")
    screen = step("SCAN", unloaded)
    decision = screen if kind == "AUTO" else step("REVIEW", screen)
    _need(screen == order["screen"] and decision == order["decision"], "扫码结束或初审时点错误")
    queue_at = decision
    if zone:
        _need(decision <= order["zoneAt"], "初审前占用异常区")
        put = step("PUT", order["zoneAt"])
        assessed = step("EXAM", put)
        _need(put == order["hold"] == order["inOut"] and assessed == order["assessed"], "异常区入位或复核错误")
        if reentry:
            queue_at = step("REPACK", assessed)
        else:
            _need(order["handed"] == order["zoneOut"] == step("HANDOFF", order["confirm"]), "移交结束或释放错误")
            claims["handoff"].append(_Claim(assessed, order["confirm"], order["handed"], demand))
        claims[zone].append(_Claim(decision, order["zoneAt"], order["zoneOut"], demand))
    else:
        _need(all(order[k] is None for k in ("hold", "zoneAt", "zoneOut", "assessed")), "直入票出现留置记录")
    if kind == "HOLD":
        _need(all(order[k] is None for k in ("queueAt", "reserved", "ready", "trip", "exit")), "移交票混入正常发运")
    else:
        _need(order["confirm"] is order["handed"] is None and order["queueAt"] == queue_at <= order["reserved"],
              "预留时点错误或发运票重复移交")
        fed = step("REJOIN" if reentry else "FEEDIN", order["reserved"])
        _need(fed == order["zoneOut" if reentry else "inOut"] < order["ready"] < order["exit"]
              and isinstance(order["trip"], str) and order["trip"].strip(), "供线释放或发运终态错误")
    _need(not ops, "非预期票级工序")
    claims["IN"].append(_Claim(arrival, order["inAt"], order["inOut"], demand))


def _cuts(result, orders, params):
    rows = _array(result["cuts"], params["horizonS"] // _DAY)
    for day, row in enumerate(rows, 1):
        at = day * _DAY
        left = overdue = handed = upstream = 0
        for order in orders.values():
            departed = order["exit"] is not None and order["exit"] <= at
            left += departed
            overdue += (order["exit"] if departed else at) - order["scan"] > params["deadlineS"]
            handed += order["handed"] is not None and order["handed"] <= at
            upstream += order["inAt"] > at
        _need(all(_nat(v) for v in _array(row, 6)) and row == [at, left, len(orders)-left, overdue, handed, upstream],
              "日截面与票级状态不符")
    return len(rows)


def verify(payload, sc, result):
    """核验单个非 BASE 情景。参数和结果为内存中的 JSON 数据，违约抛 ValueError。"""
    try:
        _need(sc["id"] != "BASE" and sc["id"] == result["id"] and result["release"] is False
              and _nat(sc["clock"]) and sc["clock"] == 0 and sc["strict"] is (sc["id"] == "STRICT")
              and _nat(sc["factor"], 1) and sc["factor"] == (2 if sc["id"] == "TIGHT" else 1),
              "情景或收货参数不符")
        params, flow = payload["params"], payload["design"]["flow"]
        last = result["last"]
        _need(_nat(last) and params["horizonS"] <= last <= params["maxS"] and _nat(flow["slotsHour"], 1)
              and all(_nat(n, 1) for n in (*_array(flow["ratio"], 2), *flow["batch"].values())),
              "清场时钟或移交周期错误")
        source = _index(payload["tickets"])
        tickets = _index(payload["variants"][sc["branch"]])
        orders = _index(result["orders"])
        _need(source and list(source) == list(tickets) and orders.keys() == tickets.keys(), "订单遗漏、新增或分支错序")
        pools = dict(flow["pools"], RFID=params["pools"]["RFID"], REVIEW=sc["review"])
        _need(all(_nat(value, 1) for value in pools.values()), "资源池参数错误")
        jobs, peaks = _resources(result, orders, pools)
        claims = defaultdict(list)
        for key, ticket in tickets.items():
            demand = _demand(source[key], ticket, sc, flow)
            _path(ticket, orders[key], jobs[key], demand, params, flow, claims, last)
        zones = {zone: _replay(claims[zone], _capacity(flow["limits"][zone], 1 if zone == "IN" else sc["factor"]))
                 for zone in ("IN", "WAIT", "ISO")}
        handoff = _replay(claims["handoff"], _capacity(flow["handoff"], 1), flow["slotsHour"] * 3600)
        counts = {k: sum(t[k] for t in tickets.values()) for k in ("hard", "generic", "reentry")}
        handed = len(claims["handoff"])
        return dict(status="PASS", orders=len(orders), shipped=len(orders)-handed, handed=handed,
                    zones=zones, handoff=handoff, capacity_peak=peaks, cuts=_cuts(result, orders, params),
                    last_s=last, **counts)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError):
        raise ValueError("收货或处置契约字段缺失或类型不符") from None
