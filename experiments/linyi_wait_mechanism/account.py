"""Auditable accounting of archived G0/G1 windows and one-occasion replays.
Positive trip savings = immediate minus wait. Added seconds = wait minus immediate.
"""
from collections import Counter
from fractions import Fraction
from itertools import product

from experiments.linyi_public_fifo.inputs import require


def waits(events):
    return [e["slot"] for e in events if e["action"] == "WAIT"]


def sent(events):
    """Reconstruct dispatch slot, relative exit and number of boxes per actual shipment."""
    dispatch = {}
    for e in events:
        if e["sent"]:
            require(e["action"]=="SEND" and e["sent"] == e["certified"], "released manifest")
        for i in e["sent"]:
            require(i not in dispatch, "released twice")
            dispatch[i] = (e["slot"],e["exit"],len(e["layout"]))
    return dispatch


def calls(events):
    return [e["slot"] for e in events if e["sent"]]


def all_or_none(left, right, service=True):
    x,y = set(left),set(right)
    return x == y and (not service or x == set(range(1,61)))


def difference(immediate, held, clock, service=True):
    """Count time only for a complete pair or an explicitly closed same-ticket window."""
    left,right = sent(immediate),sent(held)
    ca,cb = calls(immediate),calls(held)
    comparable = all_or_none(left, right, service)
    row = dict(matched=comparable,immediate_trips=len(ca),held_trips=len(cb),
               immediate_only=sorted(set(ca)-set(cb)),held_only=sorted(set(cb)-set(ca)),
               sent_only_by_immediate=sorted(set(left)-set(right)),sent_only_by_held=sorted(set(right)-set(left)))
    if not comparable:
        return dict(row,saved=None,extra=None)
    n_early = n_late = n_4h = late_max = slots = work = delta = 0
    for i,(sa,ta,na) in left.items():
        sb,tb,nb = right[i]
        shift = (sb-sa)*clock["step"]
        processing = (nb-na)*clock["each"]
        require(tb-ta == shift+processing, "unaccounted dock or work delay")
        slots += shift
        work += processing
        delta += tb-ta
        n_early += int(tb<ta)
        n_late += int(tb>ta)
        n_4h += int(tb-ta>=clock["step"])
        late_max = max(late_max,tb-ta)
    require(slots + work == delta, "interval wait sum")
    return dict(row,tickets=len(left),saved=len(ca)-len(cb),extra=delta,slot_extra=slots,handling_extra=work,
                earlier=n_early,equal=len(left)-n_early-n_late,later=n_late,later_step=n_4h,longest_shift=late_max)


def window_account(immediate, held, clock):
    """Half-open intervals. Identical order coverage is checked before any time comparison."""
    require(len(immediate)==len(held) and not waits(immediate), "G0 comparison required")
    require(clock["response"]+clock["gate"]+clock["work"]+400*clock["each"] < clock["step"],
            "requires nonbinding dock")
    ts = waits(held)
    windows = {}
    base = ts[0] if ts else len(held)
    require(all((a["action"],a["sent"])==(b["action"],b["sent"])
                for a,b in zip(immediate[:base],held[:base])), "unequal prelude")
    for cut, stop in zip(ts,ts[1:]+[len(held)]):
        x,y = immediate[cut],held[cut]
        require(sent(immediate[:cut]).keys() == sent(held[:cut]).keys(), "unequal delivered sets")
        require(x["sent"] and x["sent"]==y["certified"] and x["budget"]>0 and y["budget"]>0, "not same load")
        require(all(x[f]==y[f] for f in ("slot","head","ready","pending")), "different visible queues")
        sub = difference(immediate[cut:stop],held[cut:stop],clock,service=False)
        rejoin = next((j for j in range(cut+1,stop) if
                       sent(immediate[cut:j+1]).keys()==sent(held[cut:j+1]).keys()), None)
        quiet = False
        split_again = margin = None
        if rejoin is not None:
            # The tickets can match while remaining vehicle counts still differ.
            quiet = all(not e["pending"] for e in immediate[cut+1:rejoin+1])
            margin = len(calls(immediate[:rejoin+1]))-len(calls(held[:rejoin+1]))
            split_again = next((j for j in range(rejoin+1,stop)
                                if immediate[j]["sent"]!=held[j]["sent"]),None)
        windows[cut] = dict(sub,stop=stop,rejoin=rejoin,no_new_pending=quiet,
                            budget_gap_at_rejoin=margin,first_resplit=split_again,
                            vehicle_advantage=y["budget"]-x["budget"],
                            extra_slot_causes=[immediate[i]["action"] for i in sub["held_only"]])
    batch = difference(immediate,held,clock)
    if batch["matched"]:
        require(all(w["matched"] for w in windows.values()), "window does not close")
        require(all(batch[k]==sum(w[k]for w in windows.values()) for k in
                    ("saved","extra","slot_extra","handling_extra","earlier","later","later_step")),
                "window and batch disagree")
    return windows


def compare_cut(original, alternative, cut, clock):
    """Compare to the original G1; no other intervention is inherited."""
    require(original[cut]["action"]=="WAIT" and original[cut]["certified"]==alternative[cut]["sent"],"not paired")
    row = difference(alternative,original,clock)
    old,new = set(waits(original)),set(waits(alternative))
    require(cut in old-new and all(t>=cut for t in old^new),"changed prehistory")
    row.update(new_waits=sorted(new-old),removed_later=sorted(old-new-{cut}),
               retained_later=sorted(t for t in old&new if t>cut))
    reunited = next((j for j in range(cut+1,len(original))
                     if sent(original[:j+1]).keys()==sent(alternative[:j+1]).keys()),None)
    row["rejoin"] = reunited
    if not row["matched"]:
        row["outcome"] = "service"
    elif row["saved"] > 0:
        row["outcome"] = "fewer"
    elif row["saved"] < 0:
        row["outcome"] = "more"
    else:
        row["outcome"] = "same_slower" if row["extra"]>0 else "same_faster" if row["extra"]<0 else "same_time"
    return row


def known_signals(visible, certified, forecast, pending, floor, capacity=1500):
    """The five predeclared measurements. Only the two lists already checked at this call enter."""
    seen,now,plan,soon = map(set,(visible,certified,forecast,pending))
    require(len(visible)==len(seen) and len(certified)==len(now) and len(forecast)==len(plan)
            and now and now<plan<=seen and soon<=seen and not (now&soon) and plan&soon, "visibility")
    a,b = floor(tuple(certified)),floor(tuple(forecast))
    require(0<a<=b<=capacity,"invalid area")
    return dict(headroom=capacity-a,predicted_floor=b,growth=b-a,extra_tickets=len(plan)-len(now),
                clears_visible=int(plan==seen))


def pairs(rows, signal, same_slot=False, weighted=True):
    """Concordance across different files. Half credit for ties. No fitting or thresholds."""
    require(len({r['key'][-1]for r in rows})<=1,"separate registration profiles")
    counts = Counter(r["key"][:-1] for r in rows)
    yes = [r for r in rows if r["saved"]>0]
    no = [r for r in rows if r["saved"]<=0]
    weights = [Fraction(0)]*3
    raw = Counter()
    for x,y in product(yes,no):
        fx,fy = x["key"][:-1],y["key"][:-1]
        if fx==fy or (same_slot and x["cut"]!=y["cut"]):
            continue
        i = 0 if x[signal]>y[signal] else 1 if x[signal]==y[signal] else 2
        raw[i] += 1
        weights[i] += Fraction(1,counts[fx]*counts[fy]) if weighted else 1
    den = sum(weights)
    score = (weights[0]+weights[1]/2)/den if den else None
    return dict(score=round(float(score),8)if den else None,
                better_than_half=score>Fraction(1,2)if den else None,
                comparable=sum(raw.values()),order=[raw[i]for i in range(3)],n=len(rows),
                positive=len(yes),nonpositive=len(no),files=len(counts))


def profile_check(rows, signal):
    direct = pairs(rows,signal,weighted=False)
    eq = pairs(rows,signal)
    matched = pairs(rows,signal,same_slot=True)
    left = {f:pairs([r for r in rows if r["key"][:-1]!=f],signal,same_slot=True)["score"]
            for f in sorted({r["key"][:-1] for r in rows})}
    valid = [v for v in left.values()if v is not None]
    return dict(simple=direct,weighted=eq,matched=matched,drop_file=left,
                drop_range=[min(valid),max(valid)] if valid else None,
                drop_ok=bool(left)and len(valid)==len(left)and min(valid)>=0.5)


def screen(rows, signal):
    data = {}
    for profile in "AB":
        use = [r for r in rows if r['key'][-1]==profile]
        clean = [r for r in use if not r["unknown_pair"]]
        main = profile_check(use,signal)
        robust = profile_check(clean,signal)
        nonreverse = all(robust[k]['score'] is not None and robust[k]['score']>=0.5 for k in ('weighted','matched'))
        ok = bool(main['weighted']['better_than_half'] and main['matched']['better_than_half']and
                  main['drop_ok']and nonreverse)
        data[profile] = dict(main=main,clean=robust,passed=ok)
    return dict(profiles=data,passed=all(z['passed']for z in data.values()))
