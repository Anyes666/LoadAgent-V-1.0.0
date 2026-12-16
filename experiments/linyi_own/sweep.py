"""从本仓逐票作业与车次日志独立恢复资源占用。全程用整数秒和半开区间。"""
from array import array
from collections import Counter, defaultdict


DAY = 86400
# 独立核对 D2 工序契约，不能从待审计划自身推断应该占用的资源。
_TEAMS = {
    "UNLOAD": "RECV PORTER MOVER", "SCAN": "RFID", "DWS": "DWS BELT",
    "REVIEW": "REVIEW", "PUT": "PORTER MOVER", "EXAM": "EXPERT",
    "REJOIN": "PORTER MOVER", "REPACK": "EXPERT PORTER", "BUILD": "BENCH PACKBOT",
    "BIND": "BENCH HAND HOIST", "PUTAWAY": "DOLLY MOVER",
    "HANDOFF": "RETURNBAY PORTER MOVER",
}
_ISO = dict(_TEAMS, UNLOAD="RECV ISOMOVER ISOTECH", PUT="ISOMOVER ISOTECH",
            EXAM="ISOTECH", HANDOFF="RETURNBAY ISOTECH ISOMOVER")
_DOCK = "YARD DOCK FORK INSPECTOR CARRIER".split()
_PEOPLE = "REVIEW TECH INSPECTOR PORTER EXPERT ISOTECH HAND CARRIER".split()
_PREP = ["REJOIN", "REPACK", "BUILD", "BIND", "PUTAWAY"]


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _nat(x):
    return type(x) is int and x >= 0


def _vector(v):
    return isinstance(v, (list, tuple)) and len(v) == 3 and all(map(_nat, v))


def _aisles(v):
    return ((6*v[0]+4)//5, v[1], v[2])


class _Pool:
    """低位 0 表示释放，1 表示取得。同秒先释放并允许立即复用。"""

    def __init__(self, limit):
        _check(_nat(limit), "岗位、设备或合同车容量无效")
        self.limit = limit
        self.seconds = 0
        self.edges = array("Q")

    def hold(self, start, end):
        _check(0 <= start < end, "资源占用区间无效")
        self.edges.extend((2*start+1, 2*end))
        self.seconds += end-start

    def report(self, name):
        busy = peak = 0
        for edge in sorted(self.edges):
            busy += 1 if edge & 1 else -1
            if busy < 0 or busy > self.limit:
                raise ValueError(f"{name} 负占用或并发超限")
            if busy > peak:
                peak = busy
        _check(busy == 0, "占用未释放")
        return dict(limit=self.limit, peak=peak, seconds=self.seconds)


class _Zone:
    def __init__(self, limit):
        self.limit = limit
        self.edges = []
        self.total = [0]*3
        self.seconds = [0]*3

    def hold(self, start, end, load):
        _check(0 <= start < end, "库区移交区间无效")
        self.edges.extend(((2*start+1, load), (2*end, load)))
        for d, n in enumerate(load):
            self.total[d] += n
            self.seconds[d] += n*(end-start)

    def report(self, name):
        self.edges.sort()
        active, peak = [0]*3, [0]*3
        for edge, load in self.edges:
            sign = 1 if edge & 1 else -1
            for d, n in enumerate(load):
                active[d] += sign*n
                if not 0 <= active[d] <= self.limit[d]:
                    raise ValueError(f"{name} 第 {d+1} 维负库存或容量超限")
                if active[d] > peak[d]:
                    peak[d] = active[d]
        _check(not any(active), "库区未清空")
        return dict(limit=list(self.limit), peak=peak, total=self.total, seconds=self.seconds)


def _prepare(plan, full, pools, stock):
    zone, bulk, jobs = plan["zone"], plan["bulk"], plan["jobs"]
    _check(zone in ("IN", "WAIT", "ISO") and type(bulk) is bool
           and (not bulk or full and zone != "ISO"), "分区或备货类型无效")
    path = [job["op"] for job in jobs]
    expected = ["UNLOAD", "SCAN", path[2]]
    if zone != "IN":
        expected.extend(("PUT", "EXAM"))
    if bulk:
        expected.extend(_PREP)
    _check(path[2] in ("DWS", "REVIEW") and path == expected+["HANDOFF"]
           and jobs[1]["seconds"] == 8, "工序路径或扫描时长无效")
    teams = _ISO if zone == "ISO" else _TEAMS
    steps = []
    for job in jobs:
        seconds, roles = job["seconds"], job["roles"]
        _check(_nat(seconds) and seconds and sorted(roles) == sorted(teams[job["op"]].split()),
               "工序时长或岗位设备不符")
        steps.append((seconds, tuple(pools[k] for k in roles)))
    raw, floor, book = plan["raw"], plan["floor"], plan["book"]
    _check(_vector(raw) and _vector(floor) and _vector(book) and raw[2] == 1
           and (floor[2] == book[2] == 1 and floor[1] == book[1] if bulk
                else not any(floor) and raw == book), "分区或预约负荷无效")
    demand = plan["stock"]
    _check(isinstance(demand, dict) and len(demand) == int(bulk)
           and all(k in ("LOOSE", "TOTE", "SKID") and k in stock and _nat(n) and n
                   for k, n in demand.items()), "装具领用无效")
    return steps, zone, _aisles(raw), _aisles(floor), tuple(book), demand


def _fleet(trips, truck, rules, pools, members):
    tokens = _Pool(truck["quantity"])
    response, turn = truck["response_s"], truck["turn_s"]
    _check(_nat(response) and _nat(turn), "车源响应或周转时长无效")
    holds = defaultdict(list)
    last = 0
    for index, trip in enumerate(trips):
        token, call, arrival, gate, dock, load, end, free = (
            trip[k] for k in ("token", "call", "arrival", "gate", "dock", "load", "exit", "free"))
        ids = trip["ids"]
        _check(isinstance(ids, list) and all(map(_nat, (token, call, arrival, gate, dock, load, end, free)))
               and token < tokens.limit and arrival == call+response and arrival <= gate
               and gate+rules["gate"] <= dock and end == dock+rules["dock"]+load
               and (load > 0) == bool(ids) and free >= end+turn, "车次时序或合同车令牌无效")
        for i in ids:
            _check(_nat(i) and members.pop(i, None) == (index, call, end), "车次归属、叫车或离场不符")
        # 即使车上只有预装合约货，仍占用所有车辆服务资源。
        pools["PARK"].hold(arrival, dock)
        pools["GATE"].hold(gate, gate+rules["gate"])
        for role in rules["dockRoles"]:
            pools[role].hold(dock, end)
        holds[token].append((call, free))
        tokens.hold(call, free)
        last = max(last, end)
    _check(not members, "存在未随车离场的整车票")
    for intervals in holds.values():
        available = 0
        for call, free in sorted(intervals):
            _check(call >= available, "合同车令牌释放前重复调用")
            available = free
    return last, tokens.report("合同车")


def _audit(model, arm, result):
    horizon, rules, stream = model["horizon"], model["rules"], model["stream"]
    events, trips, last = result["events"], result["trips"], result["last"]
    _check(_nat(horizon) and horizon and _nat(last) and type(arm["full"]) is bool
           and isinstance(trips, list) and (arm["full"] or not trips)
           and len(stream) == len(events), "观察窗、整车策略或事件行数无效")
    _check(all(_nat(rules[k]) and rules[k] for k in ("window", "station", "gate", "dock"))
           and _nat(rules["delay"]) and rules["deadline"] == 2*DAY and _nat(rules["deadline"])
           and sorted(rules["dockRoles"]) == sorted(_DOCK)
           and sorted(rules["roles"]) == sorted(_PEOPLE)
           and _nat(rules["stop"]) and max(last, horizon) <= rules["stop"], "资源或时限规则无效")
    active = set(arm["activeDays"])
    # A named extra consignment is fixed at first admissible declaration.
    picked = set(arm["selected"]) if "selected" in arm else None
    if picked is not None:
        _check(len(picked)==len(arm["selected"]) and all(_nat(i) and i < len(events)
               and stream[i][0]//DAY in active for i in picked), "预约重复或越界")
    _check(all(map(_nat, arm["activeDays"])), "启用日无效")
    pools = {k: _Pool(n) for k, n in arm["pools"].items()}
    limits = {k: arm["limits"][k] for k in ("IN", "WAIT", "ISO", "FLOOR", "HAND")}
    _check(all(map(_vector, limits.values())) and all(map(_nat, arm["stock"].values())),
           "库区容量或装具额度无效")
    cap = limits.pop("HAND")
    limits["EXTERNAL"] = [2*n for n in cap]
    zones = {k: _Zone(v) for k, v in limits.items()}
    stock = {k: Counter() for k in arm["stock"]}
    hand = defaultdict(lambda: [0]*3)
    members, plans = {}, {}
    previous = latest = late = operations = 0
    for i, ((arrival, ref), row) in enumerate(zip(stream, events)):
        _check(_nat(arrival) and previous <= arrival < horizon and _nat(ref), "到货顺序或计划索引无效")
        previous = arrival
        # 跨日排队不改变路径。仅替换作业计划，容量一直使用本组配置。
        enabled = arrival//DAY in active and (picked is None or i in picked)
        key = enabled, ref
        if key not in plans:
            source = arm if enabled else model["scenarios"][0]
            plans[key] = _prepare(source["plans"][ref], enabled and arm["full"], pools, stock)
        steps, zone, raw, floor, book, demand = plans[key]
        _check(len(row) == 5+len(steps) and all(type(x) is int for x in row), "逐票字段无效")
        ready, call, end, trip, slot, *starts = row
        finish = arrival
        for j, (duration, resources) in enumerate(steps):
            start = starts[j]
            if j == len(steps)-1:
                _check(finish == ready <= call, "齐货或叫车时序无效")
                if trip != -1:
                    _check(trip >= 0 and demand and start == slot == -1, "整车与外购路径冲突")
                    members[i] = (trip, call, end)
                    finish = end
                    break
                _check(start == call, "移交与外购叫车时刻不符")
            _check(start >= finish, "提前作业或前序未完成")
            finish = start+duration
            operations += 1
            for resource in resources:
                resource.hold(start, finish)

        if trip == -1:
            _check(slot == (finish//rules["window"]+1)*rules["window"]
                   and end == slot+rules["delay"], "外购预约窗或离场时刻无效")
            usage = hand[slot]
            for d, n in enumerate(book):
                usage[d] += n
                _check(usage[d] <= cap[d], "HAND 预约窗超限")
            zones["EXTERNAL"].hold(finish, end, book)
        latest = max(latest, end)
        late += end > starts[1]+8+rules["deadline"]
        # 从仓内释放点逆推。移交后的外购待班不再占用本仓。
        if demand:
            rejoin = starts[-1-len(_PREP)]
            pools["STAGE"].hold(rejoin, ready)
            zones["FLOOR"].hold(rejoin, finish, floor)
            for name, n in demand.items():
                stock[name][rejoin//rules["station"]] += n
            finish = rejoin
        if zone == "WAIT":
            zones["WAIT"].hold(starts[3], finish, raw)
            finish = starts[3]
        zones["ISO" if zone == "ISO" else "IN"].hold(starts[0], finish, raw)

    own, external = len(members), zones["EXTERNAL"].total[2]
    vehicle_last, fleet = _fleet(trips, model["truck"], rules, pools, members)
    _check(max(latest, vehicle_last) == last, "末票或末车离场时刻不符")
    _check(own+external == len(events), "票量不守恒")
    counts = dict(n=len(events), own=own, external=external, late=late, onTime=len(events)-late)
    for k, n in counts.items():
        if k in result:
            _check(_nat(result[k]) and result[k] == n, "原生终态计数不符")
    supplies = {}
    for k, usage in stock.items():
        peak = max(usage.values(), default=0)
        limit = arm["stock"][k]
        _check(peak <= limit, f"{k} 装具补给窗超限")
        supplies[k] = dict(limit=limit, peak=peak, total=sum(usage.values()), windows=len(usage))
    return dict(**counts, last=last, trips=len(trips), operations=operations,
                roles={k: v.report(k) for k, v in pools.items()},
                zones={k: v.report(k) for k, v in zones.items()}, stock=supplies,
                peakHand=[max((v[d] for v in hand.values()), default=0) for d in range(3)],
                handWindows=len(hand), peakTokens=fleet["peak"], tokenSeconds=fleet["seconds"])


def audit(model, arm, result):
    """异常抛出 ValueError。operations 只计实际启动的逐票工序，peakHand 按预约窗分维取峰值。"""
    try:
        return _audit(model, arm, result)
    except (KeyError, IndexError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("审计字段缺失或类型无效") from exc
