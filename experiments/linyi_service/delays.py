"""Explain waits along a realized path. Exposure seconds are not causal treatment effects."""
from bisect import bisect_right
from collections import Counter,defaultdict
from .archive import check
from .cargo import div_up


def admission(raw,bills,wh,sc,params):
    q={o['id']:o for o in raw['orders'] if o['reserved'] is not None}
    units={b['id']:b['units'] for b in bills if b['units']}
    caps=wh['floorLimits'];f=sc['factor'];fac,den=wh['floorFactor']
    limits=[caps[0]*10**6//f,caps[1]*10**6//f,caps[2]//f]
    ceiling=params['pools']['STAGE']
    state=defaultdict(Counter);dims={}
    for t,k,delta,remaining,owner in raw['stock']:
        state[t][k]+=delta
    for key,r in q.items():
        items=units[key]
        family=items[0]['carrier']
        demand=sum(u['pieces'] if family=='TOTE' else 1 for u in items)
        floor=div_up(sum(u['mm'][0]*u['mm'][1] for u in items)*fac,den)
        mass=sum(u['grossG'] for u in items)
        dims[key]=family,demand,(floor,mass,1)
        for t,sign in ((r['reserved'],1),(r['floorOut'],-1)):
            for k,v in (('area',floor),('mass',mass),('tickets',1)):
                state[t][k]+=v*sign
        state[r['reserved']]['cells']+=1
        state[r['ready']]['cells']-=1
    moments=sorted(state)
    after={};current=Counter()
    for s in moments:
        current.update(state[s])
        after[s]=current.copy()
    cells=Counter();jobs={};by_family=defaultdict(Counter)
    for key,r in q.items():
        family,demand,space=dims[key]
        begin,end=r['queueAt'],r['reserved']
        wait=Counter()
        j=bisect_right(moments,begin)-1
        while begin<end:
            s=moments[j]
            stop=min(end,moments[j+1])
            value=after[s]
            short=value[family]<demand
            busy=value['cells']>=ceiling
            full=any(value[k]+need>cap for k,need,cap in zip(('area','mass','tickets'),space,limits))
            why='+'.join(label for label,cond in [('STOCK',short),('STAGE',busy),('FLOOR',full)] if cond)
            check(why and stop>begin,'unexplained whole-order queue')
            wait[why]+=stop-begin
            j+=1;begin=stop
        check(sum(wait.values())==end-r['queueAt'],'admission interval')
        cells.update(wait)
        jobs[key]=dict(wait)
        fam=by_family[family]
        fam['bills']+=1;fam['waitS']+=sum(wait.values());fam['waitingBills']+=int(bool(wait))
        fam['stockAloneS']+=wait['STOCK'];fam['withStockS']+=sum(v for k,v in wait.items() if 'STOCK' in k)
    return dict(bills=len(q),queued=sum(bool(v) for v in jobs.values()),waitS=sum(cells.values()),
                intersections=dict(cells),byFamily=dict(by_family)),jobs


def outside(raw,bills,flow):
    """Attribute the entire FIFO queue at each second to the first pending order's binding axes."""
    records=raw['orders']
    factor,den=flow['ratio']
    space={b['id']:(div_up(b['declaredMm3']*factor,den),b['weightG'],1) for b in bills}
    cap=[x*y for x,y in zip(flow['limits']['IN'],(10**9,10**6,1))]
    timeline=defaultdict(lambda:[0,0,0]);join=defaultdict(list)
    for r in records:
        join[r['scan']].append(r)
        for tick,sgn in [(r['inAt'],1),(r['inOut'],-1)]:
            for j,amt in enumerate(space[r['id']]):
                timeline[tick][j]+=sgn*amt
    stamps=sorted(timeline.keys()|join.keys())
    counts=Counter();first=Counter();peak=0;peakAt=None;used=[0]*3;queue=[]
    busyS=0
    for start,end in zip(stamps,stamps[1:]):
        used=[x+y for x,y in zip(used,timeline[start])]
        queue.extend(join[start])
        queue=[r for r in queue if start<r['inAt']]
        if len(queue)>peak:
            peak=len(queue);peakAt=start
        if not queue:
            continue
        busyS+=end-start
        why='+'.join(label for label,h,x,lim in zip(('VOLUME','MASS','SLOTS'),used,space[queue[0]['id']],cap)
                     if h+x>lim)
        check(bool(why),'unexplained intake block')
        first[why]+=end-start
        counts[why]+=(end-start)*len(queue)
    check(sum(counts.values())==sum(o['inAt']-o['scan'] for o in records),'intake queue seconds')
    return dict(waitingS=sum(counts.values()),nonemptyS=busyS,headBlockedS=first,queueOrderS=counts,
                peakOrders=peak,firstPeakS=peakAt)
