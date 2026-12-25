"""Construct shifted arrivals after a common observed history. No order is removed."""
from experiments.linyi_public_fifo.inputs import DAY,require
from experiments.linyi_public_fifo.verify import check_layout

def schedule(scans,day_count,c,k,event):
    step,prep=c["step"],c["ready"]
    observed=sum(a<=k*step for a in scans)
    seen_count=event["ready"]+event["pending"]
    require(0<event["ready"]<seen_count<=observed and event["action"]=="WAIT","bad observation")
    require(event["ready"]<len(event["forecast"])<=seen_count,"permit too small")
    suffix=len(scans)-observed
    n=int(seen_count>len(event["forecast"]))
    if n>suffix:
        return None
    prefix=list(scans[:observed])
    first=(k+1+n)*step
    if n:
        prefix.append(first-prep)
    rem=suffix-n
    final=prefix+[first+(step-prep)*i//rem for i in range(1,rem+1)]
    if final[-1]>=DAY*day_count:
        return None
    require(len(final)==len(scans) and sorted(final)==final and
            [x for x in final if x<=k*step]==list(scans[:observed]),"observed prefix changed")
    return final,k+1+n

def interval_bound(s,c,rows,k):
    # Relax all geometric and workload constraints. Each ticket still needs a vehicle
    # inside its inclusive range of slots. Stab intervals in earliest-end order.
    limits=sorted((row["slot"],(s[i-1]+c["ready"]+c["step"]-1)//c["step"])
                  for row in rows if row["slot"]>k for i in row["sent"])
    picked=[k]
    for b,a in limits:
        require(a<=b,"unready")
        if picked[-1]<a:
            picked.append(b)
    return len(picked)

def forced(s,c,events,k,end):
    step=c["step"]
    departed={i for e in events[:k+1] for i in e["sent"]}
    locks=[]
    for slot in range(k+1,end+1):
        e=events[slot]
        hard=[i for i in e["sent"] if s[i-1]+c["ready"]>(slot-1)*step]
        if not hard:
            return "NO_FORCED_TRUCK",locks
        locks.append(hard)
        departed.update(e["sent"])
    ready={i for i,a in enumerate(s,1) if a+c["ready"]<=end*step}
    if ready!=departed:
        return "NO_RESET",locks
    for e in events[end+1:]:
        if not e["sent"]:
            if any(i not in departed and a+c["ready"]<=e["slot"]*step for i,a in enumerate(s,1)):
                return "TAIL_WAIT",locks
        departed.update(e["sent"])
    return ("CERTIFIED" if len(departed)==len(s) else "UNFINISHED"),locks

def compare(case,s,c,events,original,k,end,metrics):
    require(len(events)==len(original),"calendar")
    joint=("slot","sent","action","exit","head","certified","forecast","ready","pending","budget")
    for t in range(k+1):
        require(all(events[t].get(x)==original[t].get(x) for x in joint),"different history or action")
    pending=list(range(1,len(s)+1))
    count=0
    for t,row in enumerate(events):
        group=row["sent"]
        if not group:
            continue
        require(group==sorted(set(group)) and group[0]==pending[0] and set(group)<=set(pending[:len(group)+1]),"queue")
        check_layout(case,group,row["layout"])
        boxes=sum(case.ledger[i][0] for i in group)
        count+=1
        tick=c["step"]*t
        exit_at=tick+c["gate"]+c["response"]+c["work"]+boxes*c["each"]
        require(exit_at==row["exit"]<tick+c["step"] and c["each"]>0 and len(row["layout"])==boxes,"actual time")
        for i in group:
            require(s[i-1]+c["ready"]<=tick and exit_at<=s[i-1]+c["due"],"unready or late")
            pending.remove(i)
    require(count==metrics["trips"]<=case.count and len(pending)==metrics["waits"].count(None),"quota")
    cert,witness=forced(s,c,events,k,end)
    n=sum(bool(e["sent"]) for e in events[k+1:])
    independent=interval_bound(s,c,events,k)
    return dict(status=cert,release_through=end,locked_tickets=witness,
                prefix_equal=True,unsent=len(pending),trips=count,quota=case.count,
                after_wait=n,min_if_launch=n+1 if cert=="CERTIFIED" else None,
                interval_only=independent,unknown=metrics["unknown"],fallback=metrics["fallback"])
