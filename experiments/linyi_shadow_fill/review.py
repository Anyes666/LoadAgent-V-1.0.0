"""逐班重建 P/F 的履约和补位。只消费已审计的 R、T 前缀和有序验装证据。"""
from itertools import combinations
from math import prod

from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_loading_check.checker import Result
from experiments.linyi_loading_check.integration import audit_result
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_signal.review import _OFFSET, _totals


def _ranked(case, ready, owed, mode, start, each, deadline, target):
    """每个 m 只从队首后 m 票中选 m-1 票。所有候选含队首，故期限相同。"""
    truck = case.vehicle
    volume = prod(truck[:3])
    protected, others = [], []
    for m in range(1, len(ready) + 1):
        possible = False
        for rest in combinations(ready[1:m+1], m-1):
            group = (ready[0], *rest)
            boxes, mass, cube = map(sum, zip(*(case.ledger[i] for i in group)))
            end = start + boxes * each
            if end > deadline or mass > truck.payload100 or cube > volume:
                continue
            possible = True
            covered = len(owed.intersection(group))
            if covered == len(owed) and end <= target:
                protected.append((m if mode == "P" else -m, boxes, group, end))
            elif covered:
                others.append((-covered, -m, boxes, group, end))
        # 多一票的候选删掉最后一票，必为本轮候选，三项上界均不会变差。
        if not possible:
            break
    for *_, group, end in sorted(protected):
        yield "COVER", group, end
    for *_, group, end in sorted(others):
        yield "RECOVER", group, end


def _positions(layout):
    require(type(layout) is list and all(type(p) in (list, tuple) and len(p) == 9 for p in layout),
            "layout 坐标格式异常")
    return [list(p) for p in layout]


def _subset(layout, group):
    kept = [p for p in _positions(layout) if p[0] in group]
    supports = {(p[3], p[4]) for p in kept if p[5] == 0}
    for p in kept:
        if (p[3], p[4]) not in supports:
            p[5] = 0
    return kept


def _certificate(case, group, record, budget):
    require(type(record) is dict and record.keys() == {"tickets", "ns", "result"}
            and _same_record(record["tickets"], list(group)) and type(record["result"]) is dict
            and type(record["ns"]) is int and record["ns"] >= 0, "queries 顺序、格式或计时错误")
    result = Result(**record["result"])
    audit_result(case, group, result, budget)
    if result.method == "CP_SAT" and budget.deterministic_limit:
        require(result.solver.keys() == {"status", "branches", "conflicts", "deterministic"},
                "solver 字段异常")
    return result


def _suffix(case, mode, budget, cap, base, row, remaining, ready, owed, start, clock, scans):
    queries = row["queries"]
    require(type(queries) is list and len(queries) <= cap, "queries 超限或格式异常")
    expected = dict(slot=base["slot"], budget=remaining, owed=sorted(owed), sent=[], exit=None,
                    layout=[], fallback=None, unknown=0)
    used = 0
    if not base["sent"]:
        expected["why"] = "IDLE"
    elif not owed:
        expected["why"] = "PAID"
    elif not remaining:
        expected["why"] = "NO_TRUCK"
    else:
        expected["why"] = "BLOCKED"
        require(owed.issubset(ready), "欠发票尚未齐货")
        deadline = scans[ready[0]-1] + clock["due"]
        options = _ranked(case, ready, owed, mode, start, clock["each"], deadline, base["exit"])
        for why, group, end in options:
            if set(group).issubset(base["sent"]):
                layout = _subset(base["layout"], group)
            elif used == cap:
                expected["fallback"] = "CAP"
                continue
            else:
                result = _certificate(case, group, queries[used], budget)
                used += 1
                expected["unknown"] += int(result.verdict == "UNRESOLVED")
                if result.verdict != "PLACED":
                    continue
                layout = result.layout
            expected.update(why=why, sent=list(group), exit=end, layout=layout)
            break
    require(used == len(queries), "queries 有多余验装记录")
    require(row.keys() == expected.keys() | {"queries"}, "后缀事件字段异常")
    for key, value in expected.items():
        actual = _positions(row[key]) if key == "layout" else row[key]
        require(_same_record(actual, value), f"后缀事件 {key} 不符")
    return expected


def validate(case, scans, days, clock, mode, rows, budget, cap, reference, once):
    """R 和 T 已分别通过上游复核。T 只读到首次 ADVANCE，后续不消费 T 的任何记录。"""
    require(mode in ("P", "F") and type(cap) is int and 0 <= cap <= 128, "mode 或 cap 无效")
    require(type(days) is int and days > 0 and type(case.count) is int and case.count >= 0,
            "天数或车额无效")
    require(all(type(clock.get(k)) is int and clock[k] >= 0 for k in
                ("ready", "due", "step", "response", "gate", "work", "each"))
            and 0 < clock["ready"] <= clock["step"] and clock["due"] > 0, "时钟无效")
    scans = list(scans)
    ids = range(1, len(scans)+1)
    ticks = range(0, days*DAY + clock["due"], clock["step"])
    require(len(reference) == len(ticks) and len(scans) < _OFFSET
            and case.customers.keys() == case.ledger.keys() == set(ids)
            and all(type(i) is int for i in (*case.customers, *case.ledger)), "日历或票号不完整")
    require(all(type(t) is int and 0 <= t < days*DAY and t <= ticks[-1] for t in scans)
            and scans == sorted(scans), "登记顺序或时间无效")
    registered, waits, control = {}, {}, set()
    trips = free = unknown = fallback = 0
    advanced = False
    k = 0
    try:
        prefix, suffix = iter(once), iter(rows)
        for k, tick in enumerate(ticks):
            while len(registered) < len(scans) and scans[len(registered)] <= tick:
                i = len(registered) + 1
                _totals(case, i)
                registered[i] = scans[i-1]
            ready = tuple(i for i, t in registered.items() if i not in waits and t+clock["ready"] <= tick)
            start = max(free, tick + clock["response"] + clock["gate"]) + clock["work"]
            base = reference[k]
            require(_same_record(base["slot"], k) and type(base["sent"]) is list
                    and all(type(i) is int and i in registered and registered[i]+clock["ready"] <= tick
                            and i not in control for i in base["sent"]), "R 班次或发货记录异常")
            control.update(base["sent"])
            row = next(suffix if advanced else prefix, None)
            require(type(row) is dict and _same_record(row["slot"], k), "班次缺失或错序")
            if advanced:
                row = _suffix(case, mode, budget, cap, base, row, case.count-trips, ready,
                              control.difference(waits), start, clock, scans)
            else:
                advanced = row["why"] == "ADVANCE"
                require((not base["sent"] and row["sent"]) if advanced else
                        _same_record(row["sent"], base["sent"]), "T 前缀与 R 不符")
            require(type(row["unknown"]) is int and row["unknown"] >= 0, "unknown 计数无效")
            unknown += row["unknown"]
            fallback += int(row["fallback"] == "CAP")
            sent = row["sent"]
            if sent:
                require(trips < case.count and type(sent) is list and all(type(i) is int for i in sent)
                        and sent == sorted(set(sent)) and sent[0] == ready[0]
                        and set(sent).issubset(ready[:len(sent)+1]), "车额、齐货或跳票异常")
                check_layout(case, sent, row["layout"])
                free = start + clock["each"] * sum(case.ledger[i][0] for i in sent)
                require(_same_record(row["exit"], free)
                        and all(free <= registered[i]+clock["due"] for i in sent), "离场时间或期限异常")
                trips += 1
                waits.update({i: free-registered[i] for i in sent})
        require(advanced and not any(True for _ in suffix), "缺少 ADVANCE 或后缀多余")
        require(clock["response"] + clock["gate"] + clock["work"]
                + clock["each"] * sum(case.ledger[i][0] for i in ids) < clock["step"], "月台跨班")
    except (KeyError, TypeError, IndexError, AttributeError, ValueError) as exc:
        raise ValueError(f"复核 {mode} 第 {k} 班失败，{exc}") from exc
    return dict(trips=trips, waits=[waits.get(i) for i in ids], late=0, unknown=unknown, fallback=fallback)
