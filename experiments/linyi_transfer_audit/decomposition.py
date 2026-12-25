"""Post hoc decomposition of observed ticket waiting differences. No reruns.

The constant part of loading cancels between two complete schedules. A change
of loading time is NOT simulated. All inputs are derived from sealed traces.
"""
from collections import Counter, defaultdict
from bisect import bisect_left
from fractions import Fraction
from math import isclose

STEP = 14400
PER_BOX = 30
FIXED = 2260


def _check(condition, label):
    if not condition:
        raise ValueError(label)


def manifest(trace):
    result = {}
    for e in trace["timeline"]:
        if not e["sent"]:
            continue
        _check(e["exit"] == STEP * e["slot"] + FIXED + PER_BOX * e["boxes"], "clock identity")
        for i in e["sent"]:
            _check(i not in result, "duplicate departure")
            result[i] = (e["slot"], e["boxes"], e["exit"])
    return result


def earliest_fixed_list(trace):
    """How much earlier the same loads could leave with order held fixed.

    Assumes one lane, common preparation lag, scan-sorted numbering and
    release duration strictly below a slot. Readiness is exogenous. The only
    inputs needed are counts already recorded at the decision clock.
    """
    _check(trace["full"], "partial route")
    loads = manifest(trace)
    _check(set(loads)==set(range(1,len(loads)+1)), "nonconsecutive numbering")
    ready=[]
    sent=0
    previous=-1
    advanced=shift=0
    for k, e in enumerate(trace["timeline"]):
        _check(e["slot"]==k and e["ready"]>=0, "slot or ready count")
        limit=sent+e["ready"]
        _check((not ready or ready[-1]<=limit) and limit<=len(loads), "readiness")
        ready.append(limit)
        if not e["sent"]:
            continue
        _check(0<e["exit"]-k*STEP<STEP, "dock overlap")
        first=max(previous+1,bisect_left(ready,max(e["sent"])))
        _check(first<=k, "dispatched before ready")
        advanced+=int(k>first)
        shift+=(k-first)*len(e["sent"])
        sent+=len(e["sent"])
        previous=first
    return advanced,shift*STEP


def row(left, right):
    _check(left["full"] and right["full"], "incomplete")
    x, y = manifest(left), manifest(right)
    _check(set(x) == set(y) and x, "different cargo")
    slots = boxes = 0
    delay = {}
    for i in x:
        slots += x[i][0] - y[i][0]
        boxes += x[i][1] - y[i][1]
        delay[i] = y[i][2] - x[i][2]
    actual = left["ticket_seconds"] - right["ticket_seconds"]
    _check(slots * STEP + boxes * PER_BOX == actual == -sum(delay.values()), "wrong difference")
    worst = max(delay.values())
    ticket = min(i for i in x if delay[i] == worst) if worst > 0 else None
    return dict(n=len(x), total=actual, slots=slots * STEP, boxes=boxes * PER_BOX,
                earlier=sum(d < 0 for d in delay.values()), later=sum(d > 0 for d in delay.values()),
                moved_forward=sum(x[i][0] > y[i][0] for i in x),
                moved_back=sum(x[i][0] < y[i][0] for i in x),
                max_lag=max(0, worst), lag_ticket=ticket, from_slot=x[ticket][0] if ticket else None,
                to_slot=y[ticket][0] if ticket else None)


def per_file(rows, field):
    if not rows:
        return None
    groups = defaultdict(list)
    for k, d in rows.items():
        groups[k[:-1]].append(Fraction(d[field], d["n"]))
    return sum(sum(values)/len(values) for values in groups.values())/len(groups)


def summarize(rows, reference):
    _check(len(rows) == reference["n"], "different paired scope")
    summary = {v: per_file(rows,v) for v in ("total","slots","boxes")}
    if rows:
        _check(summary["total"] == summary["slots"] + summary["boxes"], "file mean")
        _check(isclose(summary["total"],reference["mean_s"],abs_tol=1e-9), "reported mean")
    else:
        _check(reference["mean_s"] is None, "empty scope")
    sums = Counter()
    for r in rows.values():
        for field in ("n","earlier","later","moved_forward","moved_back"):
            sums[field] += r[field]
    _check(sums["earlier"] == reference["moves"]["earlier"] and sums["later"] == reference["moves"]["later"],
           "ticket counts")
    item = max(rows, key=lambda k: rows[k]["max_lag"],default=None)
    worst = rows[item]["max_lag"] if item else None
    _check(worst == (reference["moves"]["max_postponement_s"] if item else None), "worst")
    return dict(**{k: float(v) if v is not None else None for k,v in summary.items()},
                forward=sums["moved_forward"], back=sums["moved_back"], max_lag=worst,
                worst_case=item if worst else None, ticket=rows[item]["lag_ticket"] if worst else None)


def split(level, records, report):
    short, detail, fixed = [], [], []
    for k,r in records.items():
        for a,m in r["methods"].items():
            if m["full"]:
                n,seconds=earliest_fixed_list(m)
                fixed.append({"箱型数":level,"批次":k,"方法":a,"原车次":m["trips"],
                              "固定逐车清单和顺序可提前车次":n,"可少等合计票秒":seconds})
    for comparison, ref in report["all"].items():
        if comparison in ("four","five"):
            continue
        a,b = comparison.split("_")
        paired = {}
        for k,r in records.items():
            x,y = r["methods"][a], r["methods"][b]
            if not (x["full"] and y["full"]):
                continue
            d = paired[k] = row(x,y)
            _check(d["n"]==60, "study ticket count")
            detail.append({"箱型数":level, "比较":comparison, "批次":k, "提前班次的票数":d["moved_forward"],
                "推后班次的票数":d["moved_back"], "班次差合计票秒":d["slots"], "同车箱量差合计票秒":d["boxes"],
                "少等合计票秒":d["total"], "最大延后秒":d["max_lag"], "延后最多的票序":d["lag_ticket"],
                "原班次":d["from_slot"], "改后班次":d["to_slot"]})
        total = summarize(paired,ref)
        short.append({"箱型数":level,"比较":comparison,"共同发完":len(paired),"票数":60*len(paired),
              "按货单等权每票少等秒":total["total"],"来自班次变化秒":total["slots"],"来自同车箱量变化秒":total["boxes"],
              "提前班次的票数":total["forward"],"推后班次的票数":total["back"],
              "最大延后秒":total["max_lag"], "对应批次":total["worst_case"], "公开票序":total["ticket"]})
    return short, detail, fixed
