"""LY-SVC-1.0 仓容、工位、库存和移交窗口复核。只输出汇总。"""

from collections import defaultdict

from experiments.linyi_operations.intake_audit import (
    _Claim, _array, _capacity, _ceil, _index, _nat, _need, _path, _replay,
)


_VOLUME = ["mm3", "g", "orders"]
_FLOOR = ["mm2", "g", "orders"]


def _events(raw, orders):
    jobs, presents = defaultdict(dict), defaultdict(list)
    sequence = {}
    for seq, item in enumerate(_array(raw["ops"])):
        owner, op, queued, start, end, _ = _array(item, 6)
        if owner not in orders and op != "PRESENT":
            _need(op not in ("HANDOFF", "EXAM", "FORM_PRESENT"), "复核、移交或交接主体错误")
            continue
        _need(all(_nat(t) for t in (queued, start, end)) and queued <= start < end <= raw["last"],
              "票级或交接作业时段错误")
        if op == "PRESENT":
            _need(owner not in orders, "装车交接主体错误")
            presents[owner].append((start, end))
        else:
            _need(op not in jobs[owner], "票级作业重复")
            jobs[owner][op] = item
            sequence[owner, op] = seq
    return jobs, sequence, presents


def _floor_release(raw, orders, units, presents):
    # 每车交接严格串行，按车单中的具序配对。整票仅在末具签出时释放。
    ends = {}
    remaining = units.copy()
    for trip, row in _index(raw["trips"]).items():
        loads = _array(row["units"])
        steps = presents.pop(trip, [])
        _need(loads and len(loads) == len(steps), "单车交接次数不符")
        previous = 0
        for uid, (start, end) in zip(loads, steps):
            key = remaining.pop(uid, None)
            _need(key is not None and orders[key]["trip"] == trip, "交接具重复或归属错误")
            _need(previous <= start and orders[key]["ready"] <= start < end < orders[key]["exit"],
                  "交接作业越序或超出就绪至离场区间")
            previous = ends[key] = end
    _need(not remaining and not presents, "缺失交接具或存在额外交接作业")
    for key, order in orders.items():
        _need(order["floorOut"] == ends.get(key) and (key not in ends or _nat(order["floorOut"])),
              "备货场释放与末具交接不符")


def _stage(locks, orders, admitted, count):
    expected = set(admitted)
    slots = defaultdict(list)
    devices = {f"STAGE.{i + 1}" for i in range(count)}
    for item in _array(locks):
        key, device, start, end = _array(item, 4)
        if device.partition(".")[0] != "STAGE":
            continue
        _need(device in devices and key in expected, "工位编号、主体或重复占用错误")
        expected.remove(key)
        _need(_nat(start) and _nat(end) and start == orders[key]["reserved"] and end == orders[key]["ready"],
              "工位必须占用至整票就绪")
        slots[device].append((start, end))
    _need(not expected, "缺少整票工位锁")
    for intervals in slots.values():
        previous = 0
        for start, end in sorted(intervals):
            _need(previous <= start < end, "同一工位重复占用")
            previous = end


def _demand(bill, units):
    cargo = bill["units"]
    family = cargo[0]["carrier"]
    area = grams = pieces = 0
    for unit in cargo:
        uid = unit["id"]
        _need(isinstance(uid, str) and uid.strip() and uid not in units and unit["carrier"] == family,
              "单元标识或载具族不符")
        units[uid] = bill["id"]
        length, width, height = _array(unit["mm"], 3)
        _need(all(_nat(n, 1) for n in (length, width, height, unit["grossG"], unit["pieces"])),
              "单元外廓、重量或件数错误")
        area += length * width
        grams += unit["grossG"]
        pieces += unit["pieces"]
    _need(pieces == bill["pieces"] and grams >= bill["weightG"], "整票件数或含具总重错误")
    return family, pieces if family == "TOTE" else len(cargo), (_ceil(area * 6, 5), grams, 1)


def _admission(raw, orders, requests, stock, count, floor_limit):
    """按原始完成回调顺序重建排队，预留一次同时消耗工位、库存和场地。"""
    arrivals, ready, releases = defaultdict(list), defaultdict(int), defaultdict(list)
    refill = {0}
    for key, (_, _, demand, seq) in requests.items():
        row = orders[key]
        arrivals[row["queueAt"]].append((seq, key))
        ready[row["ready"]] += 1
        releases[row["floorOut"]].append(demand)
        # 整点先补再领，最后一笔领用也须在下一周期补齐。空补库无流水。
        refill.add((row["reserved"] // 28800 + 1) * 28800)
    _need(max(refill) <= raw["last"], "末笔补库前提前清场")
    records = iter(_array(raw["stock"]))
    totals = {k: dict(capacity=n, supplied=0, withdrawn=0, remaining=0) for k, n in stock.items()}

    def change(at, family, amount, owner):
        record = next(records, None)
        item = totals[family]
        item["remaining"] += amount
        _need(record == [at, family, amount, item["remaining"], owner]
              and all(type(record[i]) is int for i in (0, 2, 3)), "载具补入、领用顺序、数量或余额错误")
        if amount > 0:
            item["supplied"] += amount
        else:
            item["withdrawn"] -= amount

    waiting = []
    stage = peak = used_s = previous = 0
    floor = [0, 0, 0]
    for at in sorted(refill | arrivals.keys() | ready.keys() | releases.keys()):
        used_s += stage * (at - previous)
        previous = at
        stage -= ready[at]
        for demand in releases[at]:
            for j, amount in enumerate(demand):
                floor[j] -= amount
        if at in refill:
            for family, maximum in stock.items():
                missing = maximum - totals[family]["remaining"]
                if missing:
                    change(at, family, missing, "SUPPLY")
        waiting.extend(key for _, key in sorted(arrivals[at]))
        blocked = []
        for key in waiting:
            family, size, demand, _ = requests[key]
            if (stage == count or size > totals[family]["remaining"]
                    or any(floor[j] + amount > floor_limit[j] for j, amount in enumerate(demand))):
                blocked.append(key)
                continue
            _need(orders[key]["reserved"] == at, "整票预留时刻与可用工位、库存、备货场不符")
            change(at, family, -size, key)
            stage += 1
            for j, amount in enumerate(demand):
                floor[j] += amount
        waiting = blocked
        peak = max(peak, stage)
    exhausted = object()
    _need(not waiting and not stage and not any(floor) and next(records, exhausted) is exhausted
          and all(v["remaining"] == v["capacity"] for v in totals.values()), "工位、场地或库存账未闭合")
    return totals, dict(capacity=count, peak=peak, usedS=used_s, utilization=used_s / (count * raw["last"]))


def _zone(claims, limit, last, axes):
    # 同秒净变动对应左闭右开区间。各轴峰值可能出现在不同秒。
    changes = defaultdict(lambda: [0, 0, 0])
    for claim in claims:
        for j, amount in enumerate(claim.demand):
            changes[claim.at][j] += amount
            changes[claim.end][j] -= amount
    used, peak, integral = [0] * 3, [0] * 3, [0] * 3
    previous = 0
    for at in sorted(changes):
        for j, delta in enumerate(changes[at]):
            integral[j] += used[j] * (at - previous)
            used[j] += delta
            _need(0 <= used[j] <= limit[j], "仓容超限或提前释放")
            peak[j] = max(peak[j], used[j])
        previous = at
    _need(not any(used), "清场后仓容未释放")
    return dict(axes=list(axes), capacity=list(limit), peak=peak, usedS=integral,
                utilization=[v / (n * last) for v, n in zip(integral, limit)])


def _handoff(claims, limit):
    check = _replay(claims, limit, 14400)
    windows = defaultdict(lambda: [0, 0, 0])
    for claim in claims:
        for j, amount in enumerate(claim.demand):
            windows[claim.at][j] += amount
    return dict(periodS=14400, axes=list(_VOLUME), capacity=list(limit), slots=check["slots"],
                orders=len(claims), peak=[check[k] for k in ("peakMm3", "peakG", "peakOrders")],
                windows=[[at, *windows[at]] for at in sorted(windows)])


def inspect_capacity(bills, raw, sc, params, flow, warehouse):
    """复核完整一次原生清场。usedS 是各轴数量乘秒，utilization 的分母为容量乘 lastS。"""
    try:
        tickets, orders = _index(bills), _index(raw["orders"])
        last, factor = raw["last"], sc["factor"]
        _need(tickets and tickets.keys() == orders.keys() and _nat(last, 1), "票集合或清场时钟错误")
        _need(_nat(factor, 1) and factor in (1, 2) and flow["slotsHour"] == 4 and params["stockS"] == 28800
              and flow["ratio"] == warehouse["floorFactor"] == [6, 5], "容量或补给参数错误")
        limits = {zone: _capacity(flow["limits"][zone], 1) for zone in ("IN", "WAIT", "ISO")}
        area, tonnes, n = _array(warehouse["floorLimits"], 3)
        floor = (area * 10**6 // factor, tonnes * 10**6 // factor, n // factor)
        _need(all(_nat(v, 1) for v in (area, tonnes, n, *floor)), "备货场额度错误")
        _need(params["stock"].keys().isdisjoint(warehouse["supplier"]), "库存载具重复定义")
        stock = {**params["stock"], **warehouse["supplier"]}
        count = params["pools"]["STAGE"]
        _need(_nat(count, 1) and count == params["stageCount"] and stock
              and all(_nat(v, 1) for v in stock.values()), "工位或库存参数错误")

        jobs, sequence, presents = _events(raw, orders)
        claims, requests, units = defaultdict(list), {}, {}
        for key, b in tickets.items():
            row = orders[key]
            _need(all(_nat(b[k], 1) for k in ("pieces", "weightG", "declaredMm3", "intakeN"))
                  and type(b["hard"]) is bool and type(b["reentry"]) is bool, "票面数量或分流标记错误")
            cargo = _array(b["units"])
            _need(b["kind"] in ("AUTO", "FORM", "NEW", "HOLD") and (not cargo) == (b["kind"] == "HOLD")
                  and (not b["hard"] or not cargo) and (b["kind"] != "NEW" or b["reentry"])
                  and (not b["reentry"] or b["kind"] in ("NEW", "FORM")), "隔离、移交或回线票分流不符")
            demand = (_ceil(b["declaredMm3"] * 6, 5), b["weightG"], 1)
            _path(b, row, jobs[key], demand, params, flow, claims, last)
            if cargo:
                op = "REPACK" if b["reentry"] else ("SCAN" if b["kind"] == "AUTO" else "REVIEW")
                family, size, load = _demand(b, units)
                _need(family in stock and key != "SUPPLY", "未知载具或非法领用主体")
                requests[key] = family, size, load, sequence[key, op]
                claims["FLOOR"].append(_Claim(row["queueAt"], row["reserved"], row["floorOut"], load))
        _floor_release(raw, orders, units, presents)
        _stage(raw["locks"], orders, requests, count)
        zones = {}
        for zone, limit in limits.items():
            queue = _replay(claims[zone], limit)
            if zone == "IN":
                outside = dict(peakOrders=queue["queuedPeak"], queuedOrders=queue["queuedOrders"],
                               waitMaxS=queue["waitMaxS"], waitSumS=queue["waitSumS"])
            zones[zone] = _zone(claims[zone], limit, last, _VOLUME)
        zones["FLOOR"] = _zone(claims["FLOOR"], floor, last, _FLOOR)
        handoff = _handoff(claims["handoff"], _capacity(flow["handoff"], 1))
        inventory, stage = _admission(raw, orders, requests, stock, count, floor)
        return dict(status="PASS", lastS=last, zones=zones, outside=outside, stage=stage,
                    stock=inventory, handoff=handoff)
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError):
        raise ValueError("仓容或移交记录字段缺失或格式错误") from None
