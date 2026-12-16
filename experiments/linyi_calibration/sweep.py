"""按 events.md 从逐票开始时刻独立恢复占用。仅输出匿名汇总。"""
from array import array
from collections import Counter, defaultdict

from .flow import DOCK, ISO, PEOPLE, RESOURCES


def _need(ok, reason):
    if not ok:
        raise ValueError(reason)


def _nat(n):
    return type(n) is int and n >= 0


def _vector(v):
    return isinstance(v, (list, tuple)) and len(v) == 3 and all(map(_nat, v))


def _space(v):
    return ((6*v[0] + 4)//5, v[1], v[2])


class _Pool:
    """用整数低位标记区间端点，同秒先释放(0)后取得(1)。"""

    def __init__(self, limit):
        _need(_nat(limit), "工位或车源容量无效")
        self.limit = limit
        # 单臂有数百万端点，逐类排序时才展开为 Python 整数。
        self.edges = array("Q")
        self.seconds = 0

    def hold(self, start, end):
        self.edges.append(2*start + 1)
        self.edges.append(2*end)
        self.seconds += end-start

    def report(self, name):
        active = peak = 0
        for edge in sorted(self.edges):
            if edge & 1:
                active += 1
                if active > self.limit:
                    raise ValueError(f"{name} 并发超限")
                if active > peak:
                    peak = active
            else:
                active -= 1
                _need(active >= 0, "资源负占用")
        _need(active == 0, "资源未释放")
        return dict(limit=self.limit, peak=peak, seconds=self.seconds)


class _Zone:
    def __init__(self):
        self.edges = []
        self.total = [0]*3
        self.seconds = [0]*3

    def hold(self, start, end, volume):
        _need(start < end, "区域移交时序无效")
        self.edges.append((2*start+1, volume))
        self.edges.append((2*end, volume))
        for d, n in enumerate(volume):
            self.total[d] += n
            self.seconds[d] += n*(end-start)

    def report(self, name, limit):
        self.edges.sort()
        units, peak = [0]*3, [0]*3
        for edge, volume in self.edges:
            sign = 1 if edge & 1 else -1
            for d, n in enumerate(volume):
                units[d] += sign*n
                if not 0 <= units[d] <= limit[d]:
                    raise ValueError(f"{name} 第 {d+1} 维负库存或超限")
                if units[d] > peak[d]:
                    peak[d] = units[d]
        _need(not any(units), "库区未清空")
        return dict(limit=list(limit), peak=peak, total=self.total, seconds=self.seconds)


def _plan(plan, template, arm, pools):
    zone, bulk, jobs = plan["zone"], plan["bulk"], plan["jobs"]
    _need(zone in ("IN", "WAIT", "ISO") and type(bulk) is bool
          and template["hard"] is (zone == "ISO")
          and bulk == (arm["full"] and bool(template["units"]))
          and not (bulk and zone == "ISO"), "分区或整车备货标记异常")
    path = [j["op"] for j in jobs]
    expected = ["UNLOAD", "SCAN", path[2]]
    if zone != "IN":
        expected.extend(("PUT", "EXAM"))
    if bulk:
        expected.extend(("REJOIN", "REPACK", "BUILD", "BIND", "PUTAWAY"))
    _need(path[2] in ("DWS", "REVIEW") and path == expected+["HANDOFF"]
          and jobs[1]["seconds"] == 8, "工序与分区或扫描规则不符")
    steps = []
    for job in jobs:
        op, seconds, roles = job["op"], job["seconds"], job["roles"]
        required = (ISO if zone == "ISO" and op in ISO else RESOURCES)[op].split()
        _need(_nat(seconds) and seconds and sorted(roles) == sorted(required), "作业时长或资源不符")
        steps.append((seconds, [pools[k] for k in roles]))
    raw, floor, book = plan["raw"], plan["floor"], plan["book"]
    _need(_vector(raw) and raw[2] == 1 and _vector(floor) and _vector(book)
          and (floor[2] == book[2] == 1 and floor[1] == book[1] if bulk
               else not any(floor) and raw == book), "库区或预约负荷无效")
    stock = plan["stock"]
    expected = {"TOTE" if template["kind"] == "BUNDLE" else "SKID": len(template["units"])} if bulk else {}
    _need(stock == expected
          and all(k in arm["stock"] and _nat(n) and n for k, n in stock.items()), "领取量无效")
    return steps, zone, _space(raw), _space(floor), tuple(book), stock


def _trips(trips, truck, rules, pools, ticks, members):
    fleet = _Pool(truck["quantity"])
    _need(_nat(truck["response_s"]) and _nat(truck["turn_s"]), "车源时长无效")
    by_token = defaultdict(list)
    for index, trip in enumerate(trips):
        token, call, arrival, gate, dock, load, end = (
            trip[k] for k in ("token", "call", "arrival", "gate", "dock", "load", "exit"))
        _need(all(map(_nat, (token, call, arrival, gate, dock, load, end)))
              and token < fleet.limit and arrival == call+truck["response_s"]
              and arrival <= gate and gate+rules["gate"] <= dock
              and load > 0 and end == dock+rules["dock"]+load, "车次时序或车源无效")
        _need({call, arrival, gate, gate+rules["gate"], dock, end} <= ticks, "原生时钟缺少车辆事件")
        ids = trip["ids"]
        _need(isinstance(ids, list) and ids, "空车次")
        for i in ids:
            _need(_nat(i) and members.pop(i, None) == (index, call, end), "车次归属、叫车或离场不符")
        pools["PARK"].hold(arrival, dock)
        pools["GATE"].hold(gate, gate+rules["gate"])
        for role in rules["dockRoles"]:
            pools[role].hold(dock, end)
        release = end+truck["turn_s"]
        by_token[token].append((call, release))
        fleet.hold(call, release)
    _need(not members, "自营票未随车离场")
    for holds in by_token.values():
        available = 0
        for start, available_at in sorted(holds):
            _need(start >= available, "周转结束前重复用车")
            available = available_at
    return fleet.report("车源")


def _audit(data, arm, result, clock):
    horizon, rules, stream = data["horizon"], data["rules"], data["stream"]
    events, last = result["events"], result["last"]
    _need(_nat(horizon) and horizon and _nat(last) and type(arm["full"]) is bool
          and len(stream) == len(events), "观察窗或逐票行数无效")
    _need(all(_nat(rules[k]) and rules[k] for k in ("window", "station", "gate", "dock", "decision", "stop"))
          and _nat(rules["delay"]) and _nat(rules["deadline"]) and sorted(rules["dockRoles"]) == sorted(DOCK)
          and sorted(rules["roles"]) == sorted(PEOPLE), "资源规则无效")
    _need(max(horizon, last) <= rules["stop"] and clock and clock[0] == 0
          and clock[-1] == max(horizon, last) and all(map(_nat, clock))
          and all(clock[j-1] < clock[j] for j in range(1, len(clock))), "原生时钟范围或顺序异常")
    ticks = set(clock)
    offset = rules.get("offset",0)
    _need(_nat(offset) and offset < rules["decision"] and offset % rules["window"] == 0,
          "评审偏移无效")
    _need(horizon in ticks and (not arm["full"] or
          all(t in ticks for t in range(rules["decision"]+offset, last+1, rules["decision"]))),
          "原生时钟缺少截点或评审轮")
    pools = {k: _Pool(n) for k, n in arm["pools"].items()}
    limits = {k: arm["limits"][k] for k in ("IN", "WAIT", "ISO", "FLOOR", "HAND")}
    _need(all(map(_vector, limits.values())) and all(map(_nat, arm["stock"].values())), "区域或物料容量无效")
    cap = limits.pop("HAND")
    limits["EXTERNAL"] = [n*2 for n in cap]
    zones = {k: _Zone() for k in limits}
    plans = [_plan(plan, template, arm, pools)
             for plan, template in zip(arm["plans"], data["templates"], strict=True)]
    stock = {k: Counter() for k in arm["stock"]}
    hand = defaultdict(lambda: [0]*3)
    members = {}
    previous = latest = on_time = 0
    for i, ((arrival, ref), row) in enumerate(zip(stream, events)):
        _need(_nat(arrival) and previous <= arrival < horizon and arrival in ticks
              and _nat(ref) and ref < len(plans), "到货时刻、顺序或模板索引无效")
        previous = arrival
        steps, zone, raw, floor, book, demand = plans[ref]
        _need(len(row) == len(steps)+5 and all(type(v) is int for v in row), "逐票行字段无效")
        ready, call, end, trip, slot, *starts = row
        finish = arrival
        for j, (duration, resources) in enumerate(steps):
            start = starts[j]
            if j == len(steps)-1:
                _need(finish == ready <= call, "齐货或叫车时序不符")
                if trip != -1:
                    _need(trip >= 0 and demand and start == slot == -1, "自营与外购状态冲突")
                    members[i] = (trip, call, end)
                    finish = end
                    break
                _need(start == call, "外购移交开始不符")
            _need(start >= finish, "提前作业或前序未完成")
            finish = start+duration
            _need(start in ticks and finish in ticks, "原生时钟缺少作业事件")
            for resource in resources:
                resource.hold(start, finish)

        if trip == -1:
            _need(slot == (finish//rules["window"]+1)*rules["window"]
                  and slot in ticks and end == slot+rules["delay"] and end in ticks, "外购预约窗或离场时刻不符")
            usage = hand[slot]
            for d, n in enumerate(book):
                usage[d] += n
                _need(usage[d] <= cap[d], "HAND 预约窗超限")
            zones["EXTERNAL"].hold(finish, end, book)
        latest = max(latest, end)
        on_time += end <= starts[1]+8+rules["deadline"]
        # finish 是本仓释放时刻。外购待班不继续持有仓内区域。
        if demand:
            rejoin = starts[-6]
            pools["STAGE"].hold(rejoin, ready)
            zones["FLOOR"].hold(rejoin, finish, floor)
            for name, n in demand.items():
                stock[name][rejoin//rules["station"]] += n
            finish = rejoin
        if zone == "WAIT":
            zones["WAIT"].hold(starts[3], finish, raw)
            finish = starts[3]
        zones["ISO" if zone == "ISO" else "IN"].hold(starts[0], finish, raw)

    _need(latest == last, "末票离场时刻不符")
    self_orders = len(members)
    fleet = _trips(result["trips"], data["truck"], rules, pools, ticks, members)
    external = zones["EXTERNAL"].total[2]
    _need(external+self_orders == len(events), "离场票数不守恒")
    for key, value in (("own", self_orders), ("external", external), ("onTime", on_time)):
        if key in result:
            _need(_nat(result[key]) and result[key] == value, "原生终态计数不符")
    for k, usage in stock.items():
        limit = arm["stock"][k]
        peak = max(usage.values(), default=0)
        _need(peak <= limit, "物料补给窗超限")
        stock[k] = dict(limit=limit, peak=peak, total=sum(usage.values()), windows=len(usage))
    reservations = dict(limit=list(cap), windows=len(hand), total=zones["EXTERNAL"].total.copy(),
                        peak=[max((v[d] for v in hand.values()), default=0) for d in range(3)])
    return dict(orders=len(events), selfOrders=self_orders, last=last, fleet=fleet, hand=reservations,
                stock=stock, laborSeconds=sum(pools[k].seconds for k in PEOPLE if k in pools),
                pools={k: p.report(k) for k, p in pools.items()},
                zones={k: z.report(k, limits[k]) for k, z in zones.items()})


def audit(data, arm, result, clock):
    """全程复核，异常抛 ValueError。seconds 为单位秒，windows 只数有用量的窗。"""
    try:
        return _audit(data, arm, result, clock)
    except (KeyError, IndexError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("资源复核字段缺失或类型错误") from exc
