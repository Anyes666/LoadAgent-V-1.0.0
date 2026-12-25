"""独立的逐班次动态规划。只接收票组判定，不读取排程或调用验装。"""


def solve(case, scans, days, clock, deadlines, classify):
    """返回乐观、持证两种口径的最小 (车次, 总等待秒数)，无解项为 None。

    每层是一个班次，键是按原序保留的所有未发票号。全量作业时间小于
    班距，因此同层同键的未来选择完全相同。车次少的前缀留有更多车额，
    车次相同则等待少的占优。跨层的等待选择由显式空班转移保留。
    """
    n = len(scans)
    tickets = tuple(range(1, n + 1))
    if set(case.ledger) != set(tickets) or len(deadlines) != n:
        raise ValueError("ledger 票号或 deadlines 长度与 scans 不一致")
    if list(scans) != sorted(scans):
        raise ValueError("scans 必须按票号非递减")
    step, due, ready, each = (clock[k] for k in ("step", "due", "ready", "each"))
    overhead = (clock["response"], clock["gate"], clock["work"])
    boxes = {i: case.ledger[i][0] for i in tickets}
    values = (days, case.count, step, due, ready, each, *overhead, *boxes.values())
    if any(type(x) is not int or x < 0 for x in values):
        raise ValueError("天数、车额、时钟参数和箱数必须为非负整数")
    if any(type(x) is not int for x in (*scans, *deadlines)):
        raise ValueError("scans 与 deadlines 必须为整数秒")
    fixed = sum(overhead)
    if fixed + each * sum(boxes.values()) >= step:
        raise ValueError("全量作业时间必须严格小于班距 step")
    if not n:
        return (0, 0), (0, 0)
    slots = range(0, days * 86400 + due, step)
    release = {i: scans[i - 1] + ready for i in tickets}
    limit = {i: min(deadlines[i - 1], scans[i - 1] + due) for i in tickets}
    latest = {i: limit[i] - fixed - each * boxes[i] for i in tickets}
    if not case.count or any((release[i] + step - 1) // step * step > latest[i] for i in tickets):
        return None, None

    def loads(queue):
        # 取 m 票时，依次尝试从前 m+1 票中留下一个非队首票。
        # m 等于剩余票数时，唯一的切点落在队尾之后，表示全部装走。
        for m in range(1, len(queue) + 1):
            row = queue[:m + 1]
            tail = queue[m + 1:]
            possible = False
            for j in range(1 if m < len(queue) else m, m + 1):
                group = row[:j] + row[j + 1:]
                duration = fixed + each * sum(boxes[i] for i in group)
                first = (release[group[-1]] + step - 1) // step * step
                last = min(limit[i] for i in group) - duration
                if first > last or first >= slots.stop:
                    continue
                status = classify(group)
                if type(status) is not int or status not in (-1, 0, 1):
                    raise ValueError("classify 必须返回 -1、0 或 1")
                if status == -1:
                    continue
                possible = True
                after = row[j:j + 1] + tail
                offset = m * duration - sum(scans[i - 1] for i in group)
                yield after, first, last, m, offset, status
            # 较大合法组删掉末票仍合法。删票不会缩短可用时间窗，
            # 严格不可装也向超集传递。未知组保留，不能用缺证截断。
            if not possible:
                break

    choices = {}

    def optimum(required):
        live = {tickets: (0, 0)}
        best = None
        for t in slots:
            if not live:
                break
            following = {}
            for queue, score in live.items():
                used, waited = score
                if best is not None and used >= best[0]:
                    continue
                last = min(latest[i] for i in queue)
                if t > last:
                    continue
                if t + step <= last:
                    if queue not in following or score < following[queue]:
                        following[queue] = score
                if queue not in choices:
                    choices[queue] = tuple(loads(queue))
                for after, start, end, size, offset, status in choices[queue]:
                    if status < required or not start <= t <= end:
                        continue
                    candidate = used + 1, waited + size * t + offset
                    if not after:
                        if best is None or candidate < best:
                            best = candidate
                    elif candidate[0] < case.count and (best is None or candidate[0] < best[0]):
                        if after not in following or candidate < following[after]:
                            following[after] = candidate
            live = following
        return best

    lower = optimum(0)
    return lower, optimum(1) if lower is not None else None
