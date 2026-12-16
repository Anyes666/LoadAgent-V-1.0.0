"""Independently account for all PLE events, waits, releases and observation cuts."""
from bisect import bisect_right
from collections import Counter,defaultdict

from .archive import check


def busy_periods(locks,pools):
    events=defaultdict(Counter)
    acquired=defaultdict(set);released=defaultdict(set)
    for owner,resource,start,end in locks:
        role=resource.split('.')[0]
        if role=='STAGE':
            continue
        acquired[(owner,start)].add(resource)
        released[(owner,end)].add(resource)
        events[role][start]+=1
        events[role][end]-=1
    saturated={}
    for key,series in events.items():
        full=[];through=[];n=0
        for t,change in sorted(series.items()):
            if not change:
                continue
            prev=n;n+=change
            check(0<=n<=pools[key],'resource overage')
            if prev==pools[key]:
                through.append(t)
            if n==pools[key]:
                full.append(t)
        check(n==0 and len(full)==len(through),'resource count')
        saturated[key]=(full,through)
    return acquired,released,saturated


def check_queues(ops,locks,pools):
    """At every second a job waits, one of its required roles must have no free instance.

    Simultaneous starts count as busy for that instant. This tests work conservation,
    not the tie-break order of all otherwise equivalent jobs.
    """
    acquired,released,series=busy_periods(locks,pools)
    delayed=wait=0
    for owner,op,queue,start,end,resources in ops:
        take=acquired.pop((owner,start),set())
        give=released.pop((owner,end),set())
        check((take|give).issubset(resources),'non-participant holds a non-stage lease')
        if queue==start:
            continue
        delayed+=1;wait+=start-queue
        roles={asset.split('.')[0] for asset in take}
        t=queue
        while t<start:
            latest=t
            for role in roles:
                begins,ends=series[role]
                idx=bisect_right(begins,t)-1
                if idx>=0:
                    latest=max(latest,ends[idx])
            check(latest>t,'unexplained wait before '+op)
            t=latest
    check(not acquired and not released,'lease boundary between operations')
    return dict(delayedOperations=delayed,operationQueueS=wait)


def snapshot(orders,t,late):
    arrived=[r for r in orders if r['scan']<=t]
    old=lambda key,row:row[key] is not None and row[key]<=t
    left=sum(old('exit',r) for r in arrived)
    return [t,left,len(arrived)-left,
         sum((min(r['exit'],t) if old('exit',r) else t)-r['scan']>late for r in arrived),
         sum(old('handed',r) for r in arrived),sum(not old('inAt',r) for r in arrived),
         sum(old('scanStart',r) for r in arrived),
         sum(old('exit',r) and r['exit']-r['scanStart']>late for r in arrived),
         sum(old('scanStart',r) and not old('handed',r) and not old('exit',r)
             and t-r['scanStart']>late for r in arrived),
         sum(old('reserved',r) and not old('floorOut',r) for r in arrived)]


def clock(raw,ticks,params,flow,pools):
    orders=raw['orders'];days=range(86400,params['horizonS']+1,86400)
    check(raw['cuts']==[snapshot(orders,t,params['deadlineS']) for t in days],'cut ledger')
    expected={0,*days,*(r['scan'] for r in orders)}
    # The replenishment and transfer events fire before new admissions at that instant.
    # Completions of exceptionally long handoffs at the exact event may fall on
    # either side of the recurring event. Reconstruct them from PLE insertion order.
    refs=[]
    for owner,label,queue,start,end,resources in raw['ops']:
        expected.update([start,end])
        refs.append((owner,label,queue,start,end))
    expected.update(tr['close'] for tr in raw['trips'])
    expected.update(tr['call'] for tr in raw['trips'])
    last_decision=max(r['reserved'] if r['reserved'] is not None else r['handed'] for r in orders)
    for step in (params['stockS'],flow['slotsHour']*3600):
        expected.update(range(step,((last_decision-1)//step+1)*step+1,step))
        if last_decision%step==0:
            # All admissions occur after the tick. A HANDOFF at t has a duration much
            # shorter than either replenishment window and was scheduled after the tick.
            check(all(end-start<step for _,label,_,start,end in refs if label=='HANDOFF'),'handoff duration')
            expected.add(last_decision+step)
    check(ticks==sorted(expected) and ticks[-1]==raw['last'] and ticks[-1]<=params['maxS'],'native time reconstruction')
    member=set(ticks)
    check(all(q in member for _,_,q,_,_ in refs) and all(x[0] in member for x in raw['stock'])
          and all(start in member and end in member for _,_,start,end in raw['locks']),'non-event timestamp')
    return dict(ticks=len(ticks),cuts=len(raw['cuts']),last=ticks[-1],
                **check_queues(raw['ops'],raw['locks'],pools))
