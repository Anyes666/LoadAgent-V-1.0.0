"""LY-OPS-1.0 非 BASE 整票准入复核。只读原生账本，仅输出匿名汇总。"""
from collections import defaultdict, deque
from heapq import heappop, heappush


def _need(ok, why):
    if not ok:
        raise ValueError(why)


def _nat(n, minimum=0):
    return type(n) is int and n >= minimum


def _array(rows, length=None):
    _need(isinstance(rows, list) and (length is None or len(rows) == length), "准入账本数组格式")
    return rows


def _index(rows):
    table = {}
    for row in _array(rows):
        key = row["id"]
        _need(isinstance(key, str) and key.strip() and key not in table and key != "SUPPLY", "主体编号错误")
        table[key] = row
    return table


def _requests(tickets, orders, cap, slots, last):
    requests, units, triggers = {}, {}, {}
    for key, ticket in tickets.items():
        order = orders[key]
        kind, reentry, cargo = ticket["kind"], ticket["reentry"], _array(ticket["units"])
        _need(order["kind"] == kind and type(reentry) is bool and order["reentry"] is reentry, "准入路径不符")
        queued, reserved = order["queueAt"], order["reserved"]
        if kind == "HOLD":
            _need(not cargo and not reentry and queued is reserved is None, "留置票参与预留")
            continue
        _need(kind in ("AUTO", "FORM") and cargo and (not reentry or kind == "FORM"), "可运票类别或单元错误")
        _need(_nat(queued) and _nat(reserved) and queued <= reserved < last, "排队或预留时点错误")
        carrier = cargo[0]["carrier"]
        _need(carrier in cap and (carrier == "PALLET") == (kind == "AUTO")
              and len(cargo) <= min(cap[carrier], slots), "整票载具或存位需求错误")
        for i, unit in enumerate(cargo, 1):
            uid = unit["id"]
            _need(uid == f"{key}.{i}" and uid not in tickets and unit["carrier"] == carrier, "同票单元或载具错误")
            units[uid] = key
        requests[key] = (carrier, len(cargo))
        triggers[key] = "REPACK" if reentry else ("SCAN" if kind == "AUTO" else "REVIEW")
    return requests, units, triggers


def _events(result, orders, units, triggers):
    # Job.start 写入 ops 后立即登记结束回调。同秒结束时按登记顺序执行，
    # 故按 (完成秒, 原始行号) 排队，包括 REVIEW 与 REPACK 同秒完成的情况。
    arrivals, presents = defaultdict(list), defaultdict(list)
    previous = 0
    for seq, row in enumerate(_array(result["ops"])):
        owner, step, _, start, end, _ = _array(row, 6)
        _need(_nat(start, previous) and _nat(end, start + 1) and end <= result["last"], "原始作业时序错误")
        previous = start
        if owner in triggers and triggers[owner] == step:
            _need(orders[owner]["queueAt"] == end, "准入排队与前序作业结束不符")
            arrivals[end].append((seq, owner))
        elif step in ("PRESENT", "FORM_PRESENT"):
            presents[owner].append((step, end))
    joined = [key for group in arrivals.values() for _, key in group]
    _need(len(joined) == len(triggers) and set(joined) == triggers.keys(), "缺失或重复的入队作业")

    # 车辆逐单元交接完成才释放该单元的暂存位，不能用装车完毕或整车离场代替。
    ends = {}
    for vehicle, trip in _index(result["trips"]).items():
        loads = _array(trip["units"])
        steps = presents.pop(vehicle, [])
        _need(loads and len(loads) == len(steps), "车辆交接作业数错误")
        for uid, (name, end) in zip(loads, steps):
            order = orders[units[uid]]
            expected = "PRESENT" if order["kind"] == "AUTO" else "FORM_PRESENT"
            _need(uid not in ends and order["trip"] == vehicle and name == expected, "交接单元重复或归属错误")
            ends[uid] = end
    _need(not presents and ends.keys() == units.keys(), "单元交接记录不完整")

    leases, releases = {}, defaultdict(list)
    for row in _array(result["locks"]):
        uid, device, start, end = _array(row, 4)
        if device.partition(".")[0] != "STAGE":
            continue
        _need(uid in units and uid not in leases and _nat(start) and _nat(end, start + 1)
              and start == orders[units[uid]]["reserved"] and end == ends[uid], "存位归属或占用区间不符")
        leases[uid] = device
        releases[end].append(device)
    _need(leases.keys() == units.keys(), "缺少存位锁")
    return arrivals, releases, leases


def _replay(result, tickets, orders, requests, arrivals, releases, leases, cap, slots, period):
    # 每次领用都会触发严格晚于它的下一周期补满。即便最后一票在整点领用，
    # 该秒 restock 也先于 admit。其余空补给周期不改变状态且没有库存行。
    refill = {0} | {(orders[k]["reserved"] // period + 1) * period for k in requests}
    _need(max(refill) <= result["last"], "清场早于最后应补库时点")
    stock = iter(_array(result["stock"]))
    balance = dict.fromkeys(cap, 0)

    def check_row(at, carrier, delta, owner, reason):
        row = next(stock, None)
        balance[carrier] += delta
        _need(isinstance(row, list) and row == [at, carrier, delta, balance[carrier], owner]
              and all(type(row[i]) is int for i in (0, 2, 3)), reason)

    free = list(range(1, slots + 1))
    waiting = defaultdict(deque)
    peak = stage_peak = previous = supplied = 0
    blocked = dict(stageOnly=0, stockOnly=0, both=0)
    for at in sorted(refill | arrivals.keys() | releases.keys()):
        # 每个半开区间内，按上次准入结束后的余额把等待票秒互斥分摊。
        for (family, size), queue in waiting.items():
            stage, stockout = size > len(free), size > balance[family]
            _need(stage or stockout, "可整票预留却仍等待")
            reason = "both" if stage and stockout else ("stageOnly" if stage else "stockOnly")
            blocked[reason] += (at - previous) * len(queue)
        previous = at
        for device in releases.get(at, ()):
            heappush(free, int(device.split(".")[1]))
        if at in refill:
            for family, limit in cap.items():
                missing = limit - balance[family]
                if missing:
                    check_row(at, family, missing, "SUPPLY", "载具补库缺失、错序或余额错误")
                    supplied += 1
        for seq, key in arrivals.get(at, ()):
            waiting[requests[key]].append((at, seq, key))

        # 同族同件数的可行性相同，只比较各组队首。每次领用只会减少可用量。
        while True:
            first = min((q[0] for (f, n), q in waiting.items() if n <= min(len(free), balance[f])),
                        default=None)
            if first is None:
                break
            key = first[2]
            family, size = requests[key]
            _need(orders[key]["reserved"] == at, "整票预留未按最早可行时点或排队顺序")
            check_row(at, family, -size, key, "整票领用顺序、数量或余额错误")
            queue = waiting[family, size]
            queue.popleft()
            if not queue:
                del waiting[family, size]
            for unit in tickets[key]["units"]:
                _need(leases[unit["id"]] == f"STAGE.{heappop(free)}", "存位未按最小空闲号分配")
        peak = max(peak, sum(map(len, waiting.values())))
        stage_peak = max(stage_peak, slots - len(free))
    exhausted = object()
    _need(not waiting and len(free) == slots and balance == cap and next(stock, exhausted) is exhausted,
          "准入未清空或多余库存记录")
    waits = [orders[key]["reserved"] - orders[key]["queueAt"] for key in requests]
    _need(sum(waits) == sum(blocked.values()), "等待票秒不守恒")
    return dict(status="PASS", orders=len(orders), shipped=len(requests), units=len(leases),
                queuedOrders=sum(t > 0 for t in waits), queuedPeak=peak, waitSumS=sum(waits),
                waitMaxS=max(waits, default=0), blockedOrderSeconds=blocked, stagePeak=stage_peak,
                closingStock=balance, supplyRows=supplied, lastSupplyS=max(refill))


def verify(payload, sc, result):
    """检查单个非 BASE 情景的原始 JSON 数组，违约抛 ValueError。"""
    try:
        _need(sc["id"] != "BASE" and result["id"] == sc["id"] and result["release"] is False,
              "非预期准入情景或放行标志")
        params, last = payload["params"], result["last"]
        cap, slots, period = params["stock"], params["stageCount"], params["stockS"]
        _need(_nat(last) and last <= params["maxS"] and _nat(slots, 1) and slots == params["pools"]["STAGE"]
              and _nat(period, 1) and cap and all(isinstance(k, str) and k.strip() and _nat(n, 1)
                                                for k, n in cap.items()), "存位、库存参数或清场时刻错误")
        tickets = _index(payload["variants"][sc["branch"]])
        orders = _index(result["orders"])
        _need(tickets and list(_index(payload["tickets"])) == list(tickets) and tickets.keys() == orders.keys(),
              "准入票表缺失、新增或分支错序")
        requests, units, triggers = _requests(tickets, orders, cap, slots, last)
        arrivals, releases, leases = _events(result, orders, units, triggers)
        return _replay(result, tickets, orders, requests, arrivals, releases, leases, cap, slots, period)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError):
        raise ValueError("准入字段缺失或类型错误") from None
