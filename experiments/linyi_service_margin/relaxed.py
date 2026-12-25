"""单专线整票离线松弛。只给出各自模型的最优排程，不提供几何验装证书。

volume 只限重量和体积。area 还要求单箱装得进车，并核同型至多两层
所需的最低占地。flat 用每箱落地面积，只能给单层装载模型作下界。
"""
from itertools import chain


def _integers(values, field, minimum=0):
    if any(type(x) is not int or x < minimum for x in values):
        raise ValueError(f"{field} 必须是至少为 {minimum} 的整数")


def prepare(case, clock):
    """固化一份公开货单和时钟参数。缓存只包含与登记、期限无关的容量信息。"""
    return _Prepared(case, clock)


class _Prepared:
    def __init__(self, case, clock):
        self.n = len(case.ledger)
        tickets = range(1, self.n + 1)
        if set(tickets) != set(case.ledger) or set(case.customers) != set(case.ledger):
            raise ValueError("ledger 与 customers 票号必须一致且从 1 连续递增")
        self.quota = case.count
        self.step, self.due, self.ready, self.each = (
            clock[k] for k in ("step", "due", "ready", "each"))
        base = (clock["response"], clock["gate"], clock["work"])
        _integers((self.quota, self.due, self.ready, self.each, *base), "车额与时钟")
        self.fixed = sum(base)
        _integers(case.vehicle, "vehicle", 1)
        length, width, height, self.payload = case.vehicle
        self.floor = length * width
        self.volume = self.floor * height
        self.size_ok = True
        self.orders = [None]
        for ticket in tickets:
            pieces = mass = volume = flat = 0
            types = []
            for kind, count in case.customers[ticket].items():
                a, b, h, weight, _, bearing = case.kinds[kind]
                _integers((a, b, h, weight, count), f"票 {ticket} 的箱型及数量", 1)
                _integers((bearing,), f"箱型 {kind} 的承压")
                if h > height or min(a, b) > min(length, width) or max(a, b) > max(length, width):
                    self.size_ok = False
                pieces += count
                mass += count * weight
                volume += a * b * h * count
                flat += a * b * count
                # 同型上下箱的易碎标记相同。重量放大 100，单位面积承压放大 10^7。
                layers = 2 if 2 * h <= height and weight * 100000 <= bearing * a * b else 1
                types.append((kind, count, a * b, layers))
            if not pieces or tuple(case.ledger[ticket]) != (pieces, mass, volume):
                raise ValueError(f"ledger 第 {ticket} 票与箱数、重量、体积不符")
            self.orders.append((pieces, mass, volume, flat, types))
        if type(self.step) is not int or self.fixed + self.each * sum(
                self.orders[i][0] for i in tickets) >= self.step:
            raise ValueError("全量作业时间必须严格小于班距 step")
        self._rows = {}

    def _options(self, head, first, mode):
        """队列为 head 及 first..n。固定留下的票 skip，随后只需逐票追加。

        每行保存从 [head, first..skip-1] 起、再加 0、1、… 票的作业秒数。
        skip=n+1 表示全部发走。加票时各用量不减，故只存可行的连续一段。
        """
        key = head, first, mode
        if key in self._rows:
            return self._rows[key]
        rows = []
        for skip in range(first, self.n + 2):
            times = []
            counts = {}
            boxes = mass = volume = area = 0
            line = chain((head,), range(first, skip), range(skip + 1, self.n + 1))
            for size, ticket in enumerate(line, 1):
                pieces, weight, cube, footprint, types = self.orders[ticket]
                boxes += pieces
                mass += weight
                volume += cube
                if mass > self.payload or volume > self.volume:
                    break
                if mode == "flat":
                    area += footprint
                elif mode == "area":
                    for kind, count, base, layers in types:
                        old = counts.get(kind, 0)
                        counts[kind] = new = old + count
                        # 对同型总数取整，跨票也能共享一列。
                        area += base * ((new + layers - 1) // layers - (old + layers - 1) // layers)
                if area > self.floor:
                    break
                if size >= skip - first + 1:
                    times.append(self.fixed + self.each * boxes)
            if not times:
                # 当前行的最小票组已经超限，此后各行都包含它。
                break
            rows.append((skip, times))
        self._rows[key] = rows
        return rows

    def solve(self, scans, days, deadlines, mode):
        """返回最少车、继而最小总等待的完整车单。原车额内不可行时返回 None。"""
        if mode not in ("volume", "area", "flat"):
            raise ValueError("mode 必须是 volume、area 或 flat")
        n, step = self.n, self.step
        _integers((days,), "days")
        if len(scans) != n or len(deadlines) != n:
            raise ValueError("scans 与 deadlines 长度必须等于票数")
        if any(type(t) is not int for t in (*scans, *deadlines)) or list(scans) != sorted(scans):
            raise ValueError("scans 必须按票号非递减，scans 与 deadlines 必须为整数秒")
        if not n:
            return dict(trips=0, total_wait_s=0, loads=[])
        if not self.quota or (mode != "volume" and not self.size_ok):
            return None
        horizon = (days * 86400 + self.due - 1) // step
        release = [0] + [(s + self.ready + step - 1) // step for s in scans]
        limits = [0] + [min(s + self.due, d) for s, d in zip(scans, deadlines)]

        # 已发 s 票时，剩下前 s+1 票中唯一一票 head，及连续后缀 s+2..n。
        # 依次按已发票数、队首、下个空班保存 (车次, 离场秒数之和, 回溯链)。
        # 同一队列下，更早有车可用且字典序不差，便能复现另一前缀的全部未来。
        states = [{} for _ in range(n + 1)]
        states[0][1] = {0: (0, 0, None)}
        bound = self.quota
        for sent in range(n):
            first = sent + 2
            for head, labels in states[sent].items():
                live = []
                for free, label in sorted(labels.items()):
                    if label[0] < bound and (not live or label[:2] < live[-1][1][:2]):
                        live.append((free, label))
                if not live:
                    continue
                prefix_limit = limits[head]
                for skip, times in self._options(head, first, mode):
                    last = head if skip == first else skip - 1
                    prefix_limit = min(prefix_limit, limits[last])
                    deadline = prefix_limit
                    for extra, lag in enumerate(times):
                        if extra:
                            last = skip + extra
                            deadline = min(deadline, limits[last])
                        # 固定票组划分时，提前一班不会占用下一班或增加任何等待。
                        latest = min(horizon - 1, (deadline - lag) // step)
                        if max(live[0][0], release[last]) > latest:
                            break
                        after = skip - 1 + extra
                        dest = states[after].setdefault(skip, {})
                        for free, (used, exits, trace) in live:
                            slot = max(free, release[last])
                            if slot > latest:
                                break
                            if used + 1 + (after < n) > bound:
                                continue
                            score = used + 1, exits + (after - sent) * (slot * step + lag)
                            prev = dest.get(slot + 1)
                            if prev is None or score < prev[:2]:
                                link = trace, slot, head, first, skip, extra
                                dest[slot + 1] = (*score, link)
                                if after == n:
                                    bound = score[0]
            states[sent].clear()

        complete = states[n].get(n + 1)
        if not complete:
            return None
        trips, exits, trace = min(complete.values(), key=lambda x: x[:2])
        loads = []
        while trace:
            trace, slot, head, first, skip, extra = trace
            tickets = [head, *range(first, skip), *range(skip + 1, skip + extra + 1)]
            loads.append(dict(slot=slot, tickets=tickets))
        return dict(trips=trips, total_wait_s=exits - sum(scans), loads=loads[::-1])
