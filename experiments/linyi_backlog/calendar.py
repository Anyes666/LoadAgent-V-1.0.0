"""Deterministic audits on frozen cargo. All clocks are local seconds from July 1."""
from collections import Counter
from math import ceil

from experiments.linyi_single_lane.source import DAY, check
from experiments.linyi_single_lane.replay import charges, choice, duration
from experiments.linyi_handling_units.verify import trip_layout


def up(t, step):
    return ((t + step - 1) // step) * step


def make_trip(rows, s, vehicle, ids, positions, call, dock_free, delay):
    v = s["fleet"][-2:][vehicle[0]]
    items = [rows[i] for i in ids]
    arrival = call + v["response_s"]
    dock = max(arrival + s["gate"], dock_free)
    exit_time = dock + duration(items, s)
    return dict(call=call, arrival=arrival, dock=dock, exit=exit_time, free=exit_time+v["turn_s"],
                vehicle=list(vehicle), ids=ids, positions=positions,
                cost=charges(items, v, call, arrival, dock, delay, s))


def load_visible(engine, visible, available, extra):
    """Use exactly the parent's prefix and tie-break, then a single pass over visible bills."""
    counts = {m:engine.prefix(visible, m) for m in sorted({v[0] for v in available})}
    n, m, j = choice([(counts[v], v, k) for v,k in available])
    if not n:
        return None
    chosen = [r["i"] for r in visible[:n]]
    # If a prefix ends because of its projection, longer prefixes need not be monotone.
    # The parent's prefix already checked every possible strict prefix.
    for q in visible[n+1:n+1+extra]:
        if engine.test(tuple(chosen+[q["i"]]), m)[0]:
            chosen.append(q["i"])
    return (m,j), chosen, n


def replay(engine, rows, step, extra, delay):
    s = engine.s
    pending = [q for q in rows if q["i"] not in engine.why]
    free = {(m,j):0 for m,v in enumerate(engine.fleet) for j in range(v["quantity"])}
    dock_free, now = 0, 0
    trips, log = [], []
    while pending:
        now = up(max(now, pending[0]["scan"]+delay, min(free.values())), step)
        check(now <= rows[-1]["scan"] + (len(rows)+2)*DAY*4, "stalled")
        available = [t for t in free if free[t] <= now]
        visible = [q for q in pending if q["scan"]+delay <= now]
        pick = load_visible(engine, visible, available, extra)
        if pick is not None:
            vehicle, chosen, n = pick
            xy = engine.test(tuple(chosen),vehicle[0])[0]
            t = make_trip(rows,s,vehicle,chosen,xy,now,dock_free,delay)
            trips.append(t)
            log.append(dict(visible=len(visible), prefix=n, added=len(chosen)-n, first_left=
                            visible[n]["i"] if n<len(visible) else None))
            free[vehicle], dock_free = t["free"], t["exit"]
            selected = set(chosen)
            pending = [q for q in pending if q["i"] not in selected]
        now += step
    return dict(trips=trips, unresolved=sorted(engine.why), step=step, extra=extra,
                delay=delay, decisions=log, policy="visible")


def fixed(rows, s, source, step):
    """Retrospective earliest times. Keep the exact same manifest and truck in the same order."""
    prev, dock, free = -step, 0, {}
    delay = source["delay"]
    trips = []
    for old in source["trips"]:
        token = tuple(old["vehicle"])
        ready = max(rows[i]["scan"]+delay for i in old["ids"])
        call = up(max(prev+step,free.get(token,0),ready),step)
        t = make_trip(rows,s,token,old["ids"],old["positions"],call,dock,delay)
        check(t["exit"] <= old["exit"], "not nested calendars")
        prev, dock, free[token] = call, t["exit"], t["free"]
        trips.append(t)
    return dict(trips=trips, unresolved=source["unresolved"], step=step, extra=0, delay=delay,
                decisions=[], policy="fixed")


def optimistic(rows, source):
    """Drop cadence, bay and global order. Retain per-truck original sequence and each load."""
    free, bounds = {}, []
    for t in source["trips"]:
        token = tuple(t["vehicle"])
        ready = max(rows[k]["scan"]+1800 for k in t["ids"])
        call = max(free.get(token,0),ready)
        early = call+2260+30*sum(rows[i]["pieces"] for i in t["ids"])
        free[token] = early+172800
        check(early<=t["exit"], "optimistic time")
        timely = sum(early <= rows[i]["scan"]+172800 for i in t["ids"])
        bounds.append(dict(earliest_call=call, earliest_exit=early, at_most_timely=timely))
    return bounds


def intervals(trips):
    cut = sorted({t[key] for t in trips for key in ("call","free")} | {0})
    segments = []
    for a,b in zip(cut,cut[1:]):
        busy = Counter(t["vehicle"][0] for t in trips if t["call"]<=a<t["free"])
        free_types = sum(1<<m for m in (0,1) if busy[m]<2)
        segments.append((a,b,free_types))
    return segments


def split_wait(segments, start, finish, eligible):
    result = [0,0,0]
    for a,b,available in segments:
        overlap = min(b,finish)-max(a,start)
        if overlap>0:
            category = 0 if not available else 2 if available & eligible else 1
            result[category] += overlap
    check(sum(result)==finish-start, "waiting must partition ready to call")
    return result


def validate(rows, record, held, solo):
    """Independently check seconds, units, capacities, whole orders, waiting and fees."""
    free, prev, dock_end = {}, -1, 0
    ids, first_left = [], None
    costs, counts, exposure = Counter(), Counter(), [0,0,0]
    ledger = [dict(i=i,status="held") for i in range(len(rows))]
    trips, step = record["trips"], record["step"]
    check(record["unresolved"]==sorted(held) and record["delay"]==1800, "held and release")
    eligible = set(range(len(rows))) - set(held)
    todo = sorted(eligible)
    spans = intervals(trips)
    final_due = max(q["scan"] for q in rows)+172800
    for z,t in enumerate(trips):
        m,j = token = tuple(t["vehicle"])
        call = t["call"]
        chosen = t["ids"]
        check(m in (0,1) and j in (0,1) and call>prev and call%step==0 and
              call>=free.get(token,0), "call or vehicle")
        check(chosen and chosen==sorted(set(chosen)) and chosen[0]==todo[0] and
              all(i in eligible and rows[i]["scan"]+1800<=call for i in chosen), "membership or readiness")
        if first_left is not None:
            check(first_left == chosen[0], "oldest left behind")
        if record["policy"]=="visible":
            info = record["decisions"][z]
            queue = [i for i in todo if rows[i]["scan"]+1800<=call]
            n = info["prefix"]
            check(0<n<=len(queue)==info["visible"] and chosen[:n]==queue[:n] and
                  info["added"]==len(chosen)-n and set(chosen[n:])<=set(queue[n+1:n+1+record["extra"]]),
                  "visible selection")
            first_left = queue[n] if n<len(queue) else None
            check(first_left==info["first_left"], "first bypass")
            counts["filled_trips"] += int(len(chosen)>n)
            counts["added"] += len(chosen)-n
        t["lifts"] = trip_layout(rows,t)
        work = 415+30*len(t["lifts"])
        dock = max(dock_end,call+1845)
        out = dock+work
        free[token] = out+172800
        check([call+1800,dock,out,free[token]]==[t[x] for x in ("arrival","dock","exit","free")],"turn or dock")
        check(len(t["lifts"])==sum(rows[i]["pieces"] for i in chosen), "lift count")
        bill = dict(transport=(730000,823048)[m],
                    freight_wait=sum((call-rows[i]["scan"]-1800+17)//18 for i in chosen),
                    vehicle_wait=(5*(dock-call-1800)+2)//3,work=work+90)
        check(bill==t["cost"], "billing")
        costs.update(bill)
        counts["long" if m else "short"]+=1
        counts["lifts"]+=len(t["lifts"])
        counts["by_due_trips"]+=int(out<=final_due)
        counts["by_due_tickets"]+=len(chosen)*int(out<=final_due)
        counts["by_end_trips"]+=int(out<27*DAY)
        ids.extend(chosen)
        prev, dock_end = call, out
        for k in chosen:
            r = rows[k]
            age = out-r["scan"]
            times = split_wait(spans,r["scan"]+1800,call,solo[k])
            status = "timely" if age<=172800 else "late"
            ledger[k] = dict(i=k,status=status,trip=z+1,call=call,exit=out,age=age,wait=sum(times),exposure=times)
            exposure = [a+b for a,b in zip(exposure,times)]
            counts[status] += 1
        eligible.difference_update(chosen)
        todo = [i for i in todo if i in eligible]
    if not record["extra"]:
        check(ids==sorted(ids),"strict order")
    check(Counter(ids+list(held))==Counter(range(len(rows))) and not todo,"every ticket once")
    ages = sorted(r["age"] for r in ledger if r["status"]!="held")
    wait = sum(exposure)
    check(0<=18*costs["freight_wait"]-wait<=17*len(ages), "waiting charge")
    result = dict(trips=len(trips), held=len(held), exited=len(ages), charges=costs, total_fen=sum(costs.values()),
                  last_exit=dock_end, wait_s=wait, exposure_s=exposure,
                  p95_age=ages[ceil(len(ages)*.95)-1], max_age=ages[-1],
                  held_or_not_exited_end=len(rows)-sum(x.get("exit",27*DAY)<27*DAY for x in ledger),
                  **{k:counts[k] for k in ("timely","late","short","long","lifts","by_due_trips",
                                         "by_end_trips","by_due_tickets","filled_trips","added")})
    return result,ledger


def paired(ref, alt):
    """Ticket transitions, always within the exact same held set."""
    trans = Counter()
    for a,b in zip(ref,alt,strict=True):
        check(a["i"]==b["i"] and (a["status"]=="held")== (b["status"]=="held"),"different service set")
        trans[a["status"]+"_"+b["status"]] += 1
        if a["status"]!="held":
            trans["earlier"] += int(a["exit"]>b["exit"])
            trans["later"] += int(a["exit"]<b["exit"])
            trans["wait_saved_s"] += a["wait"]-b["wait"]
    return {k:trans[k] for k in ("late_timely","timely_late","late_late","timely_timely","held_held",
                                "earlier","later","wait_saved_s")}


def byday(rows, ledger, held):
    days = []
    last = max(q.get("exit",0) for q in ledger)//DAY
    for day in range(last+1):
        start,end = day*DAY,(day+1)*DAY
        entered = [q for q in rows if start<=q["scan"]<end]
        out = [q for q in ledger if start<=q.get("exit",-1)<end]
        open_ids = [i for i,q in enumerate(rows) if q["scan"]<end and ledger[i].get("exit",end)>=end]
        blocked = len(set(open_ids)&set(held))
        late_open = sum(rows[i]["scan"]+172800<end for i in open_ids)
        check(len(open_ids)==(days[-1]["open_total"] if days else 0)+len(entered)-len(out),"daily balance")
        days.append(dict(day=day+1,inbound=len(entered),departed=len(out),timely=sum(x["status"]=="timely" for x in out),
                         open_total=len(open_ids), blocked=blocked, normal_open=len(open_ids)-blocked,
                         overdue_open=late_open))
    check(days[-1]["open_total"]==len(held),"flush")
    return days
