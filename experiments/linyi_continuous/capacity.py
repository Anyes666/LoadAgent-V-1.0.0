"""用原生输出的作业时间重建仓内和车场资源占用。"""

from collections import Counter, defaultdict
from itertools import groupby
from operator import itemgetter


ZONES = ("IN", "WAIT", "ISO", "FLOOR")
HAND_WINDOW_S = 14_400
STOCK_WINDOW_S = 28_800
GATE_S = 45
DOCK_FIXED_S = 45 + 90 + 240 + 40
DOCK_RESOURCES = ("DOCK", "YARD", "INSPECTOR", "FORK")
KIND_RESOURCES = {"FORM": "SHUTTLE", "NEW": "DOLLY", "AUTO": "AGV"}


def _require(condition, label):
    if not condition:
        raise ValueError(label)


def _natural(value):
    return type(value) is int and value >= 0


def _int_vector(value, size):
    return isinstance(value, (list, tuple)) and len(value) == size and all(map(_natural, value))


def _block(entry, pools, label):
    if entry is None or entry == []:
        return 0, frozenset()
    _require(isinstance(entry, (list, tuple)) and len(entry) == 2, f"{label} 作业段格式无效")
    duration, names = entry
    _require(_natural(duration) and isinstance(names, (list, tuple))
             and all(isinstance(name, str) and name in pools for name in names)
             and (duration > 0 or not names), f"{label} 作业时长或资源名无效")
    return duration, frozenset(names)


def _template(entry, pools, stock, index):
    label = f"templates[{index}]"
    zone, send = entry.get("zone"), entry.get("send")
    _require(zone in ("IN", "WAIT", "ISO") and type(send) is bool, f"{label} 分区或发运标志无效")
    blocks = entry.get("blocks")
    _require(isinstance(blocks, (list, tuple)) and len(blocks) == 4, f"{label} 须含四段作业")
    blocks = [_block(block, pools, f"{label}.blocks[{i}]") for i, block in enumerate(blocks)]
    durations = [block[0] for block in blocks]
    _require(durations[0] > 0 and durations[2] > 0 and (durations[1] > 0) == (zone != "IN")
             and (durations[3] > 0) == send, f"{label} 作业段与分区或发运标志不符")
    scan_offset = entry.get("scanOffset")
    _require(_natural(scan_offset) and scan_offset <= durations[0], f"{label} 扫描偏移超出作业段")
    raw, floor = entry.get("raw"), entry.get("floor")
    _require(_int_vector(raw, 3) and raw[2] == 1 and _int_vector(floor, 3), f"{label} 容量量纲无效")
    demand = entry.get("stock")
    _require(isinstance(demand, dict) and all(name in stock and _natural(n) for name, n in demand.items()),
             f"{label} 装具需求无效")
    if send and entry.get("units") and all("carrier" in u for u in entry["units"]):
        expected = {}
        for u in entry["units"]:
            k = u["carrier"]
            expected[k] = expected.get(k, 0) + (u["last"]-u["first"]+1 if k=="TOTE" else 1)
        _require(expected == demand, f"{label} 装具领用与件序不符")
        _require(floor[2] == 1, f"{label} 备货场须按票预占")
    return zone, send, blocks, scan_offset, raw, floor, demand, entry.get("kind")


def _interval(events, start, end, amount):
    if start < end:
        events.append((start, amount))
        events.append((end, tuple(-n for n in amount)))


def _sweep(name, events, limits):
    """同秒先汇总增减量，再检查前闭后开的并发占用。"""
    levels = [0] * len(limits)
    peak = levels.copy()
    unit_seconds = levels.copy()
    prior_s = 0
    checkpoints = 0
    events.sort(key=itemgetter(0))
    for second, changes in groupby(events, key=itemgetter(0)):
        elapsed = second - prior_s
        for i, level in enumerate(levels):
            unit_seconds[i] += level * elapsed
        for _, amount in changes:
            for i, n in enumerate(amount):
                levels[i] += n
        for i, limit in enumerate(limits):
            level = levels[i]
            if level > limit:
                raise ValueError(f"{name} 容量超限（第 {i + 1} 维，{second} 秒）")
            peak[i] = max(peak[i], level)
        prior_s = second
        checkpoints += 1
    return peak, unit_seconds, checkpoints


def _ticket_events(stream, tickets, templates, zone_events, pool_events):
    _require(len(stream) == len(tickets), "tickets 与 stream 条数不一致")
    hand = defaultdict(lambda: [0, 0, 0])
    stock = Counter()
    shipments = {}
    stages = 0
    previous_arrival = 0
    for i, (arrival, row) in enumerate(zip(stream, tickets)):
        label = f"tickets[{i}]"
        _require(_int_vector(arrival, 2) and arrival[0] >= previous_arrival and arrival[1] < len(templates),
                 f"stream[{i}] 到货顺序或模板索引无效")
        previous_arrival, template_index = arrival
        zone, send, blocks, scan_offset, raw, floor, demand, kind = templates[template_index]
        _require(isinstance(row, (list, tuple)) and len(row) == 9 and all(type(n) is int for n in row),
                 f"{label} 须含九个整数")
        inbound, scan, transfer, handoff, palletize, extra, ready, trip, exit_s = row
        _require(inbound >= previous_arrival and scan == inbound + scan_offset,
                 f"{label} 卸扫审时序无效")
        _require(extra >= 0 and (extra == 0 or "MAG" in blocks[3][1]), f"{label} 补给时长或 MAG 无效")

        previous_end = previous_arrival
        ends = []
        for step, (start, (duration, resources)) in enumerate(zip((inbound, transfer, handoff, palletize), blocks)):
            if duration == 0:
                _require(start == -1, f"{label} 第 {step} 段应为空")
                ends.append(-1)
                continue
            _require(start >= previous_end, f"{label} 第 {step} 段早于上一段结束")
            previous_end = start + duration + (extra if step == 3 else 0)
            ends.append(previous_end)
            stages += 1
            for resource in resources:
                _interval(pool_events[resource], start, previous_end, (1,))

        _interval(zone_events["IN"], inbound, ends[2] if zone == "IN" else ends[1], raw)
        if zone != "IN":
            _interval(zone_events[zone], transfer, ends[2], raw)
        if send:
            _require(ready == ends[3] and trip >= 0 and exit_s >= ready, f"{label} 发运时序无效")
            for name, count in demand.items():
                stock[handoff // STOCK_WINDOW_S, name] += count
            _interval(zone_events["FLOOR"], handoff, exit_s, floor)
            _interval(pool_events["STAGE"], handoff, ready, (1,))
            shipments[i] = trip, ready, exit_s, kind
        else:
            _require(ready == trip == -1 and exit_s == ends[2], f"{label} 外移时序无效")
            usage = hand[handoff // HAND_WINDOW_S]
            for dim, n in enumerate(raw):
                usage[dim] += n
    return hand, stock, shipments, stages


def _trip_events(trips, shipments, pool_events):
    previous_call = 0
    trip_tickets = 0
    for i, row in enumerate(trips):
        label = f"trips[{i}]"
        times = [row.get(name) for name in ("call", "arrive", "gate", "dock", "load", "end")]
        _require(all(map(_natural, times)), f"{label} 时刻或装车时长无效")
        call, arrive, gate, dock, load, end = times
        _require(previous_call <= call <= arrive <= gate and gate + GATE_S <= dock
                 and end == dock + DOCK_FIXED_S + load, f"{label} 车次时序无效")
        previous_call = call
        ids = row.get("ids")
        _require(isinstance(ids, (list, tuple)) and ids, f"{label} 缺少发运票")
        resources = set(DOCK_RESOURCES)
        for index in ids:
            _require(_natural(index) and index in shipments, f"{label} 发运票缺失、重复或无效")
            trip, ready, exit_s, kind = shipments.pop(index)
            _require(trip == i and ready <= call and exit_s == end, f"{label} 发运票关联或时序无效")
            if kind in KIND_RESOURCES:
                resources.add(KIND_RESOURCES[kind])
            trip_tickets += 1
        _interval(pool_events["PARK"], gate, dock, (1,))
        _interval(pool_events["GATE"], gate, gate + GATE_S, (1,))
        for resource in resources:
            _interval(pool_events[resource], dock, end, (1,))
    _require(not shipments, "部分发运票缺少关联车次")
    return trip_tickets


def audit(payload, result):
    """核对全量票和车次。峰值与累计占用保留输入单位，仅返回汇总数据。"""
    pools, limits, stock_limits = payload["pools"], payload["limits"], payload["stock"]
    _require(all(map(_natural, pools.values())) and all(map(_natural, stock_limits.values())),
             "pools 或 stock 容量无效")
    _require(all(_int_vector(limits.get(zone), 3) for zone in (*ZONES, "HAND")), "limits 分区容量无效")
    templates = [_template(entry, pools, stock_limits, i) for i, entry in enumerate(payload["templates"])]

    zone_events = {name: [] for name in ZONES}
    pool_events = defaultdict(list)
    hand, stock, shipments, stages = _ticket_events(payload["stream"], result["tickets"], templates,
                                                    zone_events, pool_events)
    trip_tickets = _trip_events(result["trips"], shipments, pool_events)
    _require(pool_events.keys() <= pools.keys(), "缺少作业资源容量配置")

    hand_peak = [0, 0, 0]
    for window, usage in hand.items():
        for dim, limit in enumerate(limits["HAND"]):
            _require(usage[dim] <= limit, f"HAND 容量超限（第 {dim + 1} 维，第 {window} 个窗口）")
            hand_peak[dim] = max(hand_peak[dim], usage[dim])
    stock_peak = dict.fromkeys(stock_limits, 0)
    for (window, name), volume in stock.items():
        _require(volume <= stock_limits[name], f"stock.{name} 容量超限（第 {window} 个窗口）")
        stock_peak[name] = max(stock_peak[name], volume)

    peaks = dict(pools={}, zones={}, hand=hand_peak, stock=stock_peak)
    utilization = dict(pools={}, zones={})
    checks = dict(tickets=len(result["tickets"]), trips=len(result["trips"]), trip_tickets=trip_tickets,
                  stages=stages, hand_windows=len(hand), stock_item_windows=len(stock),
                  zone_intervals=0, pool_intervals=0, zone_checkpoints=0, pool_checkpoints=0)
    for name, events in zone_events.items():
        volume_or_area, weight, count = limits[name]
        # 第一维使用量乘 6/5。原量为整数，等效上限为 floor(上限 × 5/6)。
        peak, seconds, checkpoints = _sweep(name, events, (volume_or_area * 5 // 6, weight, count))
        peaks["zones"][name], utilization["zones"][name] = peak, seconds
        checks["zone_intervals"] += len(events) // 2
        checks["zone_checkpoints"] += checkpoints
    for name, limit in pools.items():
        events = pool_events.get(name, [])
        peak, seconds, checkpoints = _sweep(name, events, (limit,))
        peaks["pools"][name], utilization["pools"][name] = peak[0], seconds[0]
        checks["pool_intervals"] += len(events) // 2
        checks["pool_checkpoints"] += checkpoints
    return dict(peaks=peaks, utilization_seconds=utilization, checks=checks)
