"""逐批最小化单票最大推迟。装载判定由调用者提供，不读取排程或业务数据。"""

from functools import lru_cache


MAX_DELAY_S = 14_400


def solve(case, scans, days, clock, reference, classify, target, same_slot, certified):
    """在车次不超过 target 时返回最小推迟及一条见证路径，无解返回 None。

    same_slot 只禁止推到后班，仍可提前。certified 只接纳已证实可装的组，
    否则也接纳未知组。总等待只对返回路径计数，不参与优化。

    每层用车数相同。给定剩余队列和下一空班，后续选择与历史无关，
    前缀最大推迟越小越好。全量响应、进场及作业时间严格小于班距，
    同一车单改到最早可用班不会拖累后车，也不会增加本车任何票的推迟。
    """
    tickets = tuple(range(1, len(scans) + 1))
    if set(case.ledger) != set(tickets) or len(reference) != len(scans):
        raise ValueError("ledger 票号或 reference 长度与 scans 不一致")
    step, ready, due, each = (clock[k] for k in ("step", "ready", "due", "each"))
    overhead = (clock["response"], clock["gate"], clock["work"])
    boxes = {i: case.ledger[i][0] for i in tickets}
    values = (target, case.count, days, step, ready, due, each, *overhead, *scans, *reference)
    if any(type(x) is not int or x < 0 for x in values):
        raise ValueError("target、车额、天数、时钟、scans 和 reference 须为非负整数")
    if any(type(v) is not int or v <= 0 for v in boxes.values()):
        raise ValueError("ledger 每票箱数须为正整数")
    fixed = sum(overhead)
    if fixed + each * sum(boxes.values()) >= step:
        raise ValueError("全量响应、进场与作业时间须严格小于 step")
    due = min(due, 48 * 3600)
    waits = [b - a for a, b in zip(scans, reference)]
    if list(scans) != sorted(scans) or any(w < 0 or w > due for w in waits):
        raise ValueError("scans 应按票号非递减，reference 应满足原等待期限")
    if not tickets:
        return dict(delta_s=0, trips=0, total_wait_s=0, loads=[])

    peak = max(waits)
    horizon = len(range(0, days * 86400 + due, step))
    release = {i: (scans[i - 1] + ready + step - 1) // step for i in tickets}
    limits = {}
    for i, a, b in zip(tickets, scans, reference):
        # peak 已受原期限约束，班末按整数秒计算。
        limits[i] = min(a + peak, b + MAX_DELAY_S)
        if same_slot:
            limits[i] = min(limits[i], (b // step + 1) * step - 1)

    @lru_cache(None)
    def choices(queue):
        moves = []
        for size in range(1, len(queue) + 1):
            # 取满时只有整队一种车单。否则在前 size+1 票中留下一个非队首票。
            row = queue[:size + 1]
            possible = False
            omissions = range(size, 0, -1) if size < len(queue) else (size,)
            for j in omissions:
                group = row[:j] + row[j + 1:]
                lag = fixed + each * sum(boxes[i] for i in group)
                first = release[group[-1]]
                last = min(horizon - 1, (min(limits[i] for i in group) - lag) // step)
                if first > last:
                    continue
                possible = True
                status = classify(group)
                if type(status) is not int or status not in (-1, 0, 1):
                    raise ValueError("classify 必须返回 -1、0 或 1")
                if status == -1 or (certified and status == 0):
                    continue
                rest = row[j:j + 1] + queue[size + 1:]
                base = min(reference[i - 1] for i in group)
                moves.append((group, rest, first, last, lag, base))
            # 更大车单删末票仍满足队列规则，时间窗只会放宽。缺证不触发截断。
            if not possible:
                break
        return moves

    best = None
    live = {(tickets, 0): (0, ())}
    for _ in range(min(case.count, target, len(tickets))):
        following = {}
        for (queue, free), (delta, path) in live.items():
            for group, rest, first, last, lag, base in choices(queue):
                slot = max(free, first)
                if slot > last:
                    continue
                exit_s = slot * step + lag
                extra = max(delta, exit_s - base)
                if best is not None and extra >= best[0]:
                    continue
                key = rest, slot + 1
                if key in following and extra >= following[key][0]:
                    continue
                label = extra, path + ((slot, group, exit_s),)
                if rest:
                    following[key] = label
                else:
                    best = label
        live = following
        if not live or (best is not None and best[0] == 0):
            break
    if best is None:
        return None
    delta, path = best
    loads = [dict(slot=k, tickets=list(group)) for k, group, _ in path]
    wait = sum(len(group) * t for _, group, t in path) - sum(scans)
    return dict(delta_s=delta, trips=len(loads), total_wait_s=wait, loads=loads)
