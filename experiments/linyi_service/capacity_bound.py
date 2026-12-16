"""Necessary conditions only. No departure, selection, replenishment or stock change is performed."""
from collections import defaultdict
from .archive import check


def minimum_rejections(amounts,capacity):
    """If even the largest k demands cannot cover the deficit, more than k bills must miss it."""
    check(type(capacity) is int and capacity>=0 and all(type(m) is int and m>0 for m in amounts),'stock counts')
    deficit=sum(amounts)-capacity
    if deficit<=0:
        return 0
    for n,q in enumerate(sorted(amounts,reverse=True),1):
        deficit-=q
        if deficit<=0:
            return n
    raise ValueError('stock shortfall')


def prefixes(demands,cap,interval):
    """No credit for the shipment arriving exactly at close. Each cycle replenishes at most cap."""
    check(cap>0 and interval>0 and demands and min(x[0] for x in demands)>=0,'supply schedule')
    rows=[]
    for close in sorted({t for t,q in demands}):
        sizes=[q for t,q in demands if t<=close]
        lots=(close+interval-1)//interval
        upper=lots*cap
        rows.append(dict(close=close,closingBills=len(sizes),demand=sum(sizes),lots=lots,supplyCeiling=upper,
                         shortfall=max(0,sum(sizes)-upper),missAtLeast=minimum_rejections(sizes,upper)))
    return dict(cap=cap,demand=sum(q for t,q in demands),bills=len(demands),
                maxNecessaryMiss=max(r['missAtLeast'] for r in rows),rows=rows)


def min_service(units,p):
    """Earliest exit after closing, ignoring other cargo, gate queues, and all travel inside the truck."""
    fixed=sum(p[k] for k in ('responseS','approachS','checkS','backS','prepareS','secureS','exitS'))
    for u in units:
        t=u['times'];prefix='FORM_' if 'FORM_LOAD' in t else ''
        cycles=u['pieces'] if u['carrier']=='LOOSE' else 1
        load=64 if u['carrier']=='LOOSE' else t[prefix+'LOAD']
        fixed+=cycles*(t['POSITION']+t[prefix+'PRESENT']+load)
    return fixed


def bound(arm,p,warehouse):
    day=24*3600;due=48*3600
    clock=arm['closeS'];step=p['stockS']
    result={}
    stocks={**p['stock'],**warehouse['supplier']}
    sent=[o for o in arm['orders'] if o['exit'] is not None]
    allpieces={b['id']:[arm['units'][u] for u in b['unitIds']] for b in sent}
    for label in ('A','S'):
        by=defaultdict(list);real=defaultdict(int)
        ready_late=next_late=minimum_late=0
        for bill in sent:
            units=allpieces[bill['id']]
            group=units[0]['carrier']
            check(all(u['carrier']==group for u in units),'multi-stock ticket')
            deadline=bill['scan' if label=='A' else 'scanStart']+due
            shortest=min_service(units,p)
            close=max(0,(deadline-shortest)//clock*clock)
            first=(bill['ready']//clock+1)*clock
            check(first+shortest<=bill['exit'],'impossible exit before earliest completion')
            ready_late+=bill['ready']>deadline
            next_late+=first>deadline
            minimum_late+=first+shortest>deadline
            count=bill['pieces'] if group=='TOTE' else len(units)
            by[group].append((close,count))
            if bill['exit']>deadline:
                real[group]+=1
            else:
                check(bill['reserved']<close,'receipt deadline')
        groups={}
        for k,sizes in sorted(by.items()):
            row=prefixes(sizes,stocks[k],step)
            check(row['maxNecessaryMiss']<=real[k],'infeasible lower bound')
            groups[k]=dict(row,observedLate=real[k])
        check(ready_late<=next_late<=minimum_late<=sum(real.values()),'time lower bounds')
        result[label]=dict(groups=groups,observedLate=sum(real.values()),
            conditionedOnReady=dict(readyBeyond=ready_late,firstCloseBeyond=next_late,
                earliestExitBeyond=minimum_late,atMostOnTime=len(sent)-minimum_late,
                notExplainedByBound=sum(real.values())-minimum_late),
            missLowerBound=sum(r['maxNecessaryMiss'] for r in groups.values()))
    horizon=3*day
    close=(horizon-1)//clock*clock
    batches=(close+step-1)//step
    d={}
    for k,g in result['A']['groups'].items():
        d[k]=dict(demand=g['demand'],supplyCeiling=batches*stocks[k],shortfall=max(0,g['demand']-batches*stocks[k]),
                  cyclesNeeded=(g['demand']+stocks[k]-1)//stocks[k],
                  earliestLastSupplyS=(g['demand']-1)//stocks[k]*step)
    result['dayWindow']=dict(latestClose=close,possibleCycles=batches,groups=d)
    return result
