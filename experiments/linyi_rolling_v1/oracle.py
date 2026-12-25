"""小例全信息对照。每种口径独立枚举，禁止在线决策器调用。"""
from collections import Counter
from itertools import combinations
from math import prod
from time import perf_counter_ns
from typing import NamedTuple

from experiments.linyi_floor_check.policy import minimum_area
from experiments.linyi_loading_check import checker
from experiments.linyi_public_fifo.inputs import DAY, Case, Order, require
from experiments.linyi_public_fifo.verify import check_layout


class _State(NamedTuple):
    slot: int
    left: tuple  # 包含未来票，仅通过 ready 和 pending 向规则暴露
    budget: int
    free: int
    waited: int | None


class _Action(NamedTuple):
    name: str
    sent: tuple = ()
    exit: int | None = None


def _groups(ready, physical):
    """独立按定义枚举，天然按票数降序、票号元组升序排列。"""
    for size in range(len(ready), 0, -1):
        if physical:
            yield from combinations(ready, size)
        else:
            for tail in combinations(ready[1:size+1], size-1):
                yield (ready[0], *tail)


def _bounds(case, jobs, ticks, c):
    truck = case.vehicle

    def trips(ids):
        totals = [sum(case.ledger[i][j] for i in ids) for j in (1, 2)]
        totals.append(minimum_area([jobs[i] for i in ids], case.kinds, truck))
        caps = truck.payload100, prod(truck[:3]), prod(truck[:2])
        return [(n+cap-1)//cap for n, cap in zip(totals, caps)]

    windows, empty = {}, []
    for i, job in jobs.items():
        duration = c["response"] + c["gate"] + c["work"] + c["each"]*case.ledger[i][0]
        valid = [k for k, t in enumerate(ticks)
                 if job.scan+c["ready"] <= t and t+duration <= job.scan+c["due"]]
        if valid:
            windows[i] = (valid[0], valid[-1])
        else:
            empty.append(i)

    # 任一冲突区间均可收紧到其中票的最早首班、最晚末班，票集不变。
    conflicts = []
    for start in sorted({a for a, _ in windows.values()}):
        for end in sorted({b for _, b in windows.values() if b >= start}):
            ids = [i for i, (a, b) in windows.items() if start <= a and b <= end]
            need = max(trips(ids))
            limit = min(case.count, end-start+1)
            if need > limit:
                conflicts.append(dict(start=start, end=end, orders=ids, need=need, limit=limit))
    mass, volume, floor = trips(jobs)
    return dict(trips=max(mass, volume, floor), mass=mass, volume=volume, floor=floor,
                windows=[[i, *span] for i, span in windows.items()], empty_windows=empty,
                conflicts=conflicts)


def _enumerate(case, jobs, ticks, c, mode, bounds):
    begin = perf_counter_ns()
    physical = mode == "physical"
    geometry, values, counts = {}, {}, Counter()

    def dock(free, now):
        return max(free, now+c["response"]+c["gate"])

    def finish(group, start):
        exit_time = start+c["work"]+c["each"]*sum(case.ledger[i][0] for i in group)
        if any(exit_time > jobs[i].scan+c["due"] for i in group):
            return None
        if group not in geometry:
            result = checker.check([jobs[i] for i in group], case.kinds, case.vehicle)
            result.contract()
            if result.verdict == "PLACED":
                check_layout(case, group, result.layout)
            geometry[group] = result
        return exit_time if geometry[group].verdict == "PLACED" else None

    def actions(state):
        k, left, budget, free, waited = state
        now = ticks[k]
        ready = tuple(i for i in left if jobs[i].scan+c["ready"] <= now)
        pending = tuple(i for i in left if jobs[i].scan <= now < jobs[i].scan+c["ready"]
                        <= now+c["step"])
        info = dict(slot=k, ready=list(ready), pending=list(pending), budget=budget,
                    waited=waited, s0=[], s1=[], u=[])
        if not ready or not budget:
            return info, [_Action("EMPTY" if not ready else "NO_BUDGET")]
        offered = []
        start = dock(free, now)
        for group in _groups(ready, physical):
            if offered and not physical and len(group) < len(offered[0].sent):
                break
            exit_time = finish(group, start)
            if exit_time is not None:
                offered.append(_Action("SEND", group, exit_time))
                if mode == "restricted" and len(offered) == 2:
                    break
        if physical:
            return info, [*offered, _Action("IDLE")]
        if not offered:
            return info, [_Action("BLOCKED")]
        anchor = offered[0].sent
        info["s0"] = list(anchor)
        if len(offered) > 1:
            info["s1"] = list(offered[1].sent)
        if pending and waited != ready[0]:
            next_start = dock(free, now+c["step"])
            for group in _groups(ready+pending, False):
                if set(anchor).issubset(group) and not set(pending).isdisjoint(group):
                    if finish(group, next_start) is not None:
                        info["u"] = list(group)
                        offered.append(_Action("WAIT"))
                        break
        return info, offered

    def advance(s, action):
        k = s.slot+1
        left = tuple(i for i in s.left if i not in action.sent)
        free = action.exit if action.sent else s.free
        # 对任何后续班次，已经不影响作业开始的释放时刻等价于 0。
        if k < len(ticks) and free <= dock(0, ticks[k]):
            free = 0
        # 受限清单必带队首，离场后该票永不再入队。
        waited = None if action.sent else s.waited
        if action.name == "WAIT":
            waited = s.left[0]
        return _State(k, left, s.budget-int(bool(action.sent)), free, waited)

    def score(s, action):
        after = advance(s, action)
        tail = value(after)
        if tail is None or not action.sent:
            return tail
        waits = [action.exit-jobs[i].scan for i in action.sent]
        return (1+tail[0], sum(waits)+tail[1], max(max(waits), tail[2]))

    def value(s):
        if s in values:
            return values[s]
        if not s.left:
            best = (0, 0, 0)
            counts["complete"] += 1
        elif s.slot == len(ticks) or not s.budget:
            best = None
            counts["horizon" if s.slot == len(ticks) else "no_budget"] += 1
        else:
            _, offered = actions(s)
            counts.update(a.name for a in offered)
            best = min((v for a in offered if (v := score(s, a)) is not None), default=None)
        values[s] = best
        return best

    root = _State(0, tuple(jobs), case.count, 0, None)
    best = value(root)
    trace = []
    state = root
    if best is not None:
        peak = 0
        while state.left:
            info, offered = actions(state)
            alternatives = []
            for a in offered:
                v = score(state, a)
                # 已发最长等待可能抹平多个后续解的差异。保留所有并列最优动作。
                adjusted = None if v is None else [v[0], v[1], max(peak, v[2])]
                alternatives.append(dict(action=a.name, sent=list(a.sent), score=adjusted))
            target = min(a["score"] for a in alternatives if a["score"] is not None)
            ties = [j for j, a in enumerate(alternatives) if a["score"] == target]
            chosen = offered[ties[0]]
            if chosen.sent:
                peak = max(peak, *(chosen.exit-jobs[i].scan for i in chosen.sent))
            state = advance(state, chosen)
            trace.append(dict(**info, action=chosen.name, sent=list(chosen.sent), exit=chosen.exit,
                              left=list(state.left), alternatives=alternatives, optimal_indices=ties))

    unknown = [list(group) for group, r in geometry.items() if r.verdict == "UNRESOLVED"]
    status = "OPTIMAL" if best is not None else "INFEASIBLE"
    if physical and unknown:
        status = "UNKNOWN"
    if best is not None:
        require(best[0] >= bounds["trips"] and not bounds["empty_windows"] and not bounds["conflicts"],
                "先知排程与必要下界冲突")
    proof = dict(scope="PHYSICAL" if physical else "CHECKER_ADMITTED_"+mode.upper(),
                 unresolved=unknown, counts=dict(counts), states=len(values),
                 state_columns=["slot", "left", "budget", "dock_free_normalized", "waited", "value"],
                 table=[[*s, v] for s, v in values.items()],
                 manifests=[dict(orders=list(group), verdict=r.verdict, reason=r.reason,
                                 method=r.method, solver=r.solver, layout=r.layout)
                            for group, r in geometry.items()])
    return dict(status=status, score=list(best) if status == "OPTIMAL" else None,
                upper_bound=list(best) if best is not None else None, trace=trace,
                lower_bound=bounds["trips"], bounds=bounds, proof=proof, ns=perf_counter_ns()-begin)


def solve(case: Case, scans, days, clock):
    """登记日后再观察 due 秒。三元组单位为趟、票秒、秒。轨迹止于清空。

    physical 未定时 trace 仅为有证上界对应的可行轨迹。其余两种仅对冻结
    验装器放行的动作求最优，INFEASIBLE 也只适用于各自的动作集合。
    """
    scans = tuple(scans)
    require(len(scans) <= 6 and type(days) is int and days >= 0, "先知仅限六票以内，登记天数须为非负整数")
    require(all(type(t) is int and 0 <= t < days*DAY for t in scans) and scans == tuple(sorted(scans)),
            "登记秒须按顺序落在登记日内")
    require(type(case.count) is int and case.count >= 0, "车辆名额须为非负整数")
    require(all(type(clock[k]) is int and clock[k] >= 0 for k in
                ("ready", "due", "step", "response", "gate", "work", "each"))
            and clock["step"] > 0, "时钟参数无效")
    ids = range(1, len(scans)+1)
    require(set(case.customers) == set(case.ledger) == set(ids), "票号须从 1 连续编号并与登记、账本一一对应")
    jobs = {i: Order(i, scans[i-1], case.customers[i]) for i in ids}
    for i, job in jobs.items():
        q = job.demand
        totals = (sum(q.values()), sum(case.kinds[k].mass100*n for k, n in q.items()),
                  sum(prod(case.kinds[k][:3])*n for k, n in q.items()))
        require(q and tuple(case.ledger[i]) == totals, f"第 {i} 票账本与箱件不符")
    ticks = range(0, days*DAY+clock["due"], clock["step"])
    bounds = _bounds(case, jobs, ticks, clock)
    results = {mode: _enumerate(case, jobs, ticks, clock, mode, bounds)
               for mode in ("physical", "expanded", "restricted")}
    for outer, inner in (("physical", "expanded"), ("expanded", "restricted")):
        a, b = results[outer], results[inner]
        if b["score"] is not None:
            require(a["upper_bound"] is not None and a["upper_bound"] <= b["score"],
                    f"先知动作嵌套异常 {outer}/{inner}")
    return results
