"""用已核对的齐货、扫描和离场时钟重放 B0–B3。独立决定是否叫车，再对账。"""
from bisect import insort
from collections import Counter, defaultdict

from . import loading


def _floor(truck):
    return truck["mm"][0] * truck["mm"][1]


class _Stop:
    """齐货与到货可乱序。只增减有变化的票，按到货序号访问队首。"""

    def __init__(self):
        self.ids = []
        self.area = self.mass = self.cube = 0
        self.cache = {}

    def add(self, i, order):
        insort(self.ids, i)
        self.area += order["area"]
        self.mass += order["mass"]
        self.cube += order["cube"]
        # 只可复用已遇到硬阻断且其之前票序未变的结果。质心回退本身不构成阻断。
        self.cache = {k: pair for k, pair in self.cache.items()
                      if pair[0] is not None and i > pair[0]}

    def take(self, ids, orders):
        del self.ids[:len(ids)]
        self.cache.clear()
        for i in ids:
            self.area -= orders[i]["area"]
            self.mass -= orders[i]["mass"]
            self.cube -= orders[i]["cube"]

    def choose(self, free, models, fleet, fit):
        candidates = []
        for token in free:
            model = models[token]
            if fit[model]:
                truck = fleet[model]
                floor = _floor(truck)
                enough = (self.area <= floor and self.mass <= truck["payload_g"]
                          and self.cube <= truck["limit_mm3"])
                candidates.append((not enough, floor if enough else -floor, token))
        return min(candidates)[2] if candidates else None

    def prefix(self, model, truck, orders):
        if model not in self.cache:
            inspected = None

            def waiting():
                nonlocal inspected
                for i in self.ids:
                    inspected = i
                    yield dict(orders[i], id=str(i))
                inspected = None  # 已读完整队，任何新增票都须重算。

            plan = loading.plan(waiting(), truck)
            if not plan:
                raise ValueError("队首单票适配标志与装载结果冲突")
            self.cache[model] = inspected, plan
        return self.cache[model][1]


def _trigger(arm, t, truck, plan, ids, orders, tickets):
    if arm == "B0":
        return "FIFO"
    if arm == "B1":
        return "TIMED"
    if arm == "B2":
        if (5 * plan["area_mm2"] >= 4 * _floor(truck)
                or 5 * plan["mass_g"] >= 4 * truck["payload_g"]
                or 5 * plan["volume_mm3"] >= 4 * truck["limit_mm3"]):
            return "FULL"
    else:
        net = sum(orders[i]["netFreightFen"] for i in ids)
        if truck["source"] == "SLOT":
            if net > truck["slot_cost_fen"]:
                return "BUY"
        elif net - truck["cost_fen"] >= 300_000:
            return "TARGET"
    if min(tickets[i][1] for i in ids) + 172_800 <= t + 21_600:
        return "URGENT"
    return None


def _events(payload, tickets):
    stream, templates, fleet = payload["stream"], payload["templates"], payload["fleet"]
    if len(stream) != len(tickets):
        raise ValueError("到货与处理票数不符")
    orders, events = [], []
    previous = 0
    for i, (arrival, ref) in enumerate(stream):
        if (type(arrival) is not int or arrival < previous
                or type(ref) is not int or not 0 <= ref < len(templates)):
            raise ValueError("到货顺序或模板引用错误")
        previous = arrival
        order = templates[ref]
        orders.append(order)
        fit, row = order["fit"], tickets[i]
        if len(fit) != len(fleet) or any(x not in (0, 1) for x in fit):
            raise ValueError("单票车辆适配标志错误")
        if len(row) < 9 or any(type(row[k]) is not int for k in (1, 6, 7, 8)):
            raise ValueError("处理时钟或车次索引错误")
        scan, ready, trip = row[1], row[6], row[7]
        if any(fit):
            if not arrival <= scan <= ready:
                raise ValueError("适配票未齐货或扫描、齐货时序错误")
            events.append((ready, i))
        elif ready != -1 or trip != -1:
            raise ValueError("无适配车辆的票进入发运队列")
    return orders, sorted(events)


def _match(trips, tickets, index, t, token, ids, why):
    if index >= len(trips):
        raise ValueError(f"第 {t} 秒应叫车但无记录")
    trip = trips[index]
    if (any(type(trip[k]) is not int for k in ("call", "token", "end"))
            or trip["call"] != t or trip["token"] != token or trip["why"] != why
            or trip["ids"] != ids or any(type(i) is not int for i in trip["ids"])):
        raise ValueError(f"第 {t} 秒第 {index} 车次的叫车时刻、资源、整票前缀或原因不符")
    if trip["end"] < t or any(tickets[i][7] != index or tickets[i][8] != trip["end"] for i in ids):
        raise ValueError(f"第 {index} 车次归属或离场时刻不符")
    return trip["end"]


def _replay(payload, arm_id, result):
    if arm_id not in ("B0", "B1", "B2", "B3"):
        raise ValueError("未知叫车策略")
    period = 43_200 if arm_id == "B1" else 3_600
    fleet = payload["fleet"]
    tickets, trips = result["tickets"], result["trips"]
    orders, events = _events(payload, tickets)
    models = []
    for k, truck in enumerate(fleet):
        if any(type(truck[k]) is not int or truck[k] <= 0 for k in ("quantity", "turn_s")):
            raise ValueError("车源数量或周转时长错误")
        models.extend([k] * truck["quantity"])
    available = [0] * len(models)
    queues, reasons = defaultdict(_Stop), Counter()
    cursor = calls = no_vehicle = held = rounds = 0
    while queues or cursor < len(events):
        # 空队列直接进至下次齐货后的决策点。全部车辆周转时也无需逐站重排。
        if not queues:
            rounds = max(rounds, (events[cursor][0] + period - 1) // period)
        t = rounds * period
        while cursor < len(events) and events[cursor][0] <= t:
            _, i = events[cursor]
            order = orders[i]
            queues[order["stop"]].add(i, order)
            cursor += 1
        free = {n for n, stamp in enumerate(available) if stamp <= t}
        if not free:
            change = min(available)
            if cursor < len(events):
                change = min(change, events[cursor][0])
            next_round = (change + period - 1) // period
            no_vehicle += len(queues) * (next_round - rounds)
            rounds = next_round
            continue
        rounds += 1
        stops = sorted(queues.values(), key=lambda q: q.ids[0])
        for j, queue in enumerate(stops):
            if not free:
                no_vehicle += len(stops) - j
                break
            head = orders[queue.ids[0]]
            token = queue.choose(free, models, fleet, head["fit"])
            if token is None:
                no_vehicle += 1
                continue
            model = models[token]
            truck = fleet[model]
            plan = queue.prefix(model, truck, orders)
            ids = queue.ids[:plan["count"]]
            why = _trigger(arm_id, t, truck, plan, ids, orders, tickets)
            if not why:
                held += 1
                continue
            end = _match(trips, tickets, calls, t, token, ids, why)
            available[token] = end + truck["turn_s"]
            free.remove(token)
            queue.take(ids, orders)
            if not queue.ids:
                del queues[head["stop"]]
            calls += 1
            reasons[why] += 1
    if calls != len(trips):
        raise ValueError("多余叫车记录")
    return dict(arm_id=arm_id, calls=calls, tickets=len(events), reasons=dict(reasons),
                decision_rounds=rounds, station_checks=calls + held + no_vehicle,
                no_vehicle=no_vehicle, held=held)


def verify(payload, arm_id, result):
    """核对至齐货队列清空。按站次计等待和缺车，汇总只含发运票数和决策计数。"""
    try:
        return _replay(payload, arm_id, result)
    except (KeyError, IndexError, TypeError, AssertionError) as exc:
        raise ValueError("叫车复核输入格式或装载数据错误") from exc
