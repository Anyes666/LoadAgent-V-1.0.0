"""Second implementation of D1 queue admission for verification only.
Vehicle contents are checked by terminal.rebuild. Here the accepted IDs serve only as
routing labels at the daily inspection. Start times do not drive the verifier.
"""
from collections import Counter, defaultdict, deque
from .archive import check
from .flow import space

PRIORITY=("HANDOFF","PUTAWAY","BIND","BUILD","REPACK","REJOIN","EXAM",
          "PUT","DWS","REVIEW","SCAN","UNLOAD")

def replay(data,arm,res,ticks):
    incoming=data["stream"]
    a=arm["plans"]
    stats=Counter()
    crews=arm["pools"].copy()
    caps=arm["limits"]
    stock=arm["stock"].copy()
    free={k:list(v) for k,v in caps.items() if k!="HAND"}
    start,period,slot=data["rules"]["offset"],data["rules"]["decision"],data["rules"]["window"]
    station=data["rules"]["station"]
    next_booking=defaultdict(lambda:caps["HAND"].copy())
    set_ticks=set(ticks)
    check(start>0 and period==86400 and all(i in set_ticks for i in range(0,ticks[-1]+1,slot)),"D1 pulses")
    raw=[space(t["raw"]) for t in a]
    floor=[space(t["floor"]) for t in a]
    plans=[a[j] for _,j in incoming]
    ev=res["events"]
    queues={op:{} for op in PRIORITY}
    index=[]
    for t in a:
        key=t["zone"],t["bulk"]
        index.append([queues[job["op"]].setdefault(key,deque()) for job in t["jobs"]])
    at=[0]*len(incoming)
    def join(i):
        index[incoming[i][1]][at[i]].append((now,i))
    def adjust(name,load,sign):
        box=free[name]
        for dim in range(3):
            box[dim]+=sign*load[dim]
    def fits(room,x):
        return room[0]>=x[0] and room[1]>=x[1] and room[2]>=x[2]
    completions=defaultdict(list)
    pending=defaultdict(list)
    cursor=0
    released=defaultdict(list)
    direct=set()
    for trip in res["trips"]:
        released[trip["exit"]].extend(trip["ids"])
        direct.update(trip["ids"])
    check(not set(data["rules"]["dockRoles"]) & {x for p in a for j in p["jobs"] for x in j["roles"]},
          "separate dock resource model")
    # Head ordering follows append order within one queue, then (join second, order) across heads.
    def start_job(i,op):
        nonlocal next_slot_change
        j=incoming[i][1]
        plan=plans[i]
        job=plan["jobs"][at[i]]
        check(op==job["op"],"operation")
        roles=job["roles"]
        for key in roles:
            if crews[key]<=0:
                return False
        due=now+job["seconds"]
        zone=plan["zone"]
        if op=="HANDOFF":
            wave=(due//slot+1)*slot
            room=next_booking[wave]
            if not fits(room,plan["book"]):
                next_slot_change=min(next_slot_change,wave-job["seconds"])
                stats["blockedAtBooking"]+=1
                return False
            check(ev[i][4]==wave and ev[i][1]==now,"unmatched booking")
            for k in range(3):
                room[k]-=plan["book"][k]
        elif op=="UNLOAD":
            loc="ISO" if zone=="ISO" else "IN"
            if not fits(free[loc],raw[j]):
                return False
            adjust(loc,raw[j],-1)
        elif op=="PUT" and zone=="WAIT":
            if not fits(free[zone],raw[j]):
                return False
            adjust(zone,raw[j],-1)
            adjust("IN",raw[j],1)
        elif op=="REJOIN":
            (container,n),=plan["stock"].items()
            if stock[container]<n or not crews["STAGE"] or not fits(free["FLOOR"],floor[j]):
                return False
            stock[container]-=n
            crews["STAGE"]-=1
            adjust("FLOOR",floor[j],-1)
            adjust(zone,raw[j],1)
        check(ev[i][5+at[i]]==now,"D1 admission differs at "+op)
        for role in roles:
            crews[role]-=1
        completions[due].append(i)
        stats[op]+=1
        return True
    # The event order is reconstructed from the previous accepted starts, never sorted by PLE due rows.
    for ix,now in enumerate(ticks):
        next_slot_change=ticks[-1]+period
        if now%station==0:
            stock=arm["stock"].copy()
        for i in released.pop(now,()):
            adjust("FLOOR",floor[incoming[i][1]],1)
        for i in completions.pop(now,()):
            p=plans[i]
            j=incoming[i][1]
            job=p["jobs"][at[i]]
            for r in job["roles"]:
                crews[r]+=1
            at[i]+=1
            if job["op"]=="HANDOFF":
                if p["bulk"]:
                    adjust("FLOOR",floor[j],1)
                else:
                    adjust(p["zone"],raw[j],1)
                continue
            if at[i]==len(p["jobs"])-1:
                check(now==ev[i][0],"ready")
                if p["bulk"]:
                    crews["STAGE"]+=1
                    appointment=(incoming[i][0]//period+1)*period+start
                    if now<=appointment:
                        pending[appointment].append(i)
                        continue
            join(i)
        while cursor<len(incoming) and incoming[cursor][0]==now:
            join(cursor)
            cursor+=1
        if arm["full"] and now>=period and now%period==start:
            stats["reviews"]+=1
            groups=defaultdict(list)
            for i in sorted(pending.pop(now,())):
                b=arm["templates"][incoming[i][1]]
                groups[b["lane" if arm["corridor"] else "stop"]].append(i)
            if not groups:
                stats["emptyReviews"]+=1
            for group in groups.values():
                for i in group:
                    if i not in direct:
                        join(i)
                    else:
                        check(ev[i][1]==now,"direct review")
                        stats["direct"]+=1
        for op in PRIORITY:
            q=queues[op].values()
            while True:
                candidates=sorted((x[0],x) for x in q if x)
                if not candidates:
                    break
                for rank,((joined,i),head) in enumerate(candidates):
                    if start_job(i,op):
                        head.popleft()
                        stats["bypassBlocked"]+=int(rank>0)
                        stats["positiveWait"]+=int(now>joined)
                        break
                else:
                    break
        if ix+1<len(ticks):
            check(ticks[ix+1]<=next_slot_change,"missed booking wake")
    check(cursor==len(ev) and not pending and not completions and not released and crews==arm["pools"]
          and all(not q for qgroup in queues.values() for q in qgroup.values())
          and all(free[k]==caps[k] for k in free),"queue did not clear")
    actual=sum(sum(val>=0 for val in r[5:]) for r in ev)
    check(stats["UNLOAD"]==len(ev) and stats["direct"]+stats["HANDOFF"]==len(ev)
          and sum(stats[k] for k in PRIORITY)==actual,"admissions")
    return dict(startTimes=actual,arrivals=cursor,direct=stats["direct"],rounds=stats["reviews"],
        empty=stats["emptyReviews"],positiveWait=stats["positiveWait"],jobs={k:stats[k] for k in PRIORITY},
        passedOlderBlocked=stats["bypassBlocked"],saturatedBookings=stats["blockedAtBooking"])
