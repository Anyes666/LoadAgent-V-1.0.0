"""C1 independently verifies every transfer, including repeated pieces sharing one final column."""
from collections import Counter, defaultdict
from experiments.linyi_operations import intake_audit
from . import capacity_check, calendar_check, lease_check, motion_check as mc, timeline
from .box_cycles import plan
from .archive import check


def cycle_map(bills,raw,truck):
    """For the capacity auditor one column ends at its last presentation.
    The full unmodified operations and leases are kept for every other check.
    """
    goods={b['id']:b for b in bills}
    groups=defaultdict(list)
    labels=('POSITION','PRESENT','LOAD')
    for i,op in enumerate(raw['ops']):
        if op[1] in labels:
            groups[op[0]].append((i,op))
    nonfinal=set()
    columns={};stats=Counter()
    for v in raw['trips']:
        vid=v['id']
        cargo=[u for k in v['orders'] for u in goods[k]['units']]
        check(v['units']==[u['id'] for u in cargo] and len(cargo)==len(v['placements']),'trip unit sequence')
        steps=iter(groups.pop(vid))
        for u,p in zip(cargo,v['placements'],strict=True):
            uid=u['id']
            check(uid==p[0] and uid not in columns and p[3]==0,'slot identity')
            loose=u['carrier']=='LOOSE'
            height=20 if loose else 0
            parts=plan(u);logs=columns[uid]=[]
            for k,(first,last,z,top) in enumerate(parts):
                actions=[next(steps,None) for _ in range(3)]
                check(all(actions) and [item[1][1] for item in actions]==list(labels),'per-box transfer missing or reordered')
                (i,a),(j,b),(l,c)=actions
                check(a[4]==b[2]<=b[3] and b[4]==c[2]==c[3],'handoff timing')
                check(a[5]==b[5][:2]==c[5] and a[5][0]==v['bay'] and a[5][1].startswith('FORK.'),'support chain')
                if k+1<len(parts):
                    nonfinal.add(j)
                if loose:
                    check(first==last==u['first']+k and b[5][-1].startswith('DOLLY.'),'loose box contact')
                    # Re-derive each stage without using the per-column time.
                    travel=((2*p[1]+u['mm'][0]+1999)//2000)*3
                    check(a[4]-a[3]==8 and b[4]-b[3]==26 and c[4]-c[3]==64+travel,'per-box movement time')
                check(z==height and 0<=z<top and top+u['liftMm']<=min(truck['door_mm'][1],truck['mm'][2]),
                      'vertical interval or support')
                height=top
                logs.append(dict(cycle=k+1,first=first,last=last,z=z,top=top,opRows=[i,j,l]))
                stats.update(cycles=1,looseRuns=int(loose),secondOrHigher=int(k>0),travelAndLoadS=c[4]-c[3])
            check(height+(20 if loose else 0)==u['mm'][2],'column does not close')
            stats.update(columns=1,looseColumns=int(loose))
        check(next(steps,None) is None,'extra vehicle action')
    check(not groups and stats['cycles']==stats['columns']+len(nonfinal),'motion total')
    return columns,stats,dict(raw,ops=[op for i,op in enumerate(raw['ops']) if i not in nonfinal])


def motion(bills,raw,params):
    """Expand only the vehicle-side work list. The upstream cells still build columns."""
    source=mc._index(bills)
    orders=mc._index(raw['orders'])
    trips=mc._index(raw['trips'])
    check(source.keys()==orders.keys() and trips.keys().isdisjoint(source),'motion identifiers')
    jobs,refill=mc._jobs(raw['ops'],source,params)
    ready,units,n=mc._ready(source,orders,jobs,refill,params)
    check(units.isdisjoint(trips),'vehicle/column collision')
    expanded={}
    for key,b in source.items():
        loads=[]
        for u in b['units']:
            if u['carrier']=='LOOSE':
                for ix in range(u['first'],u['last']+1):
                    loads.append(dict(u,id=u['id']+'#'+str(ix),times=dict(u['times'],LOAD=64)))
            else:
                loads.append(u)
        expanded[key]=dict(b,units=loads)
    loaded=set()
    travel=vehicle_ops=0
    for key,v in trips.items():
        rows=jobs.pop(key,[])
        positions={p[0]:p[1:] for p in v['placements']}
        names=[u['id'] for o in v['orders'] for u in expanded[o]['units']]
        view=dict(v,units=names,placements=[[uid,*positions[uid.split('#')[0]]] for uid in names])
        travel+=mc._vehicle(view,rows,expanded,orders,ready,loaded,params)
        vehicle_ops+=len(rows)
    check(not jobs and loaded==ready.keys(),'extra jobs')
    return dict(ordersN=len(orders),shippedN=len(loaded),unitsN=len(units),tripsN=len(trips),
                mixedN=sum(t['mixed'] for t in trips.values()),supplyN=len(refill),
                unitOpsN=n,tripOpsN=vehicle_ops,loadTravelS=travel)


def inspect(engine,sc,raw,ticks):
    bills=engine['variants'][sc['branch']]
    p=engine['params'];wh=engine['warehouse'];flow=engine['flow']
    check(sc['id']==raw['id'] and raw['release'] is False,'scenario')
    check([b['id'] for b in bills]==[b['id'] for b in raw['orders']]
          and all(b['side']==o['side'] for b,o in zip(bills,raw['orders'])),'identities')
    pools={**p['pools'],**flow['pools'],**wh['extraPools']}
    use=lease_check.inspect_leases(raw['ops'],raw['locks'],pools,set(wh['people']),raw['last'])
    times=timeline.clock(raw,ticks,p,flow,pools)
    check(sum(x['queueS'] for x in use['byOp'].values())==times['operationQueueS'],'all jobs queued')
    intake={**flow['pools'],'RFID':pools['RFID'],'REVIEW':pools['REVIEW']}
    receipt=dict(raw,locks=[r for r in raw['locks'] if not r[1].startswith('STAGE.')])
    _,peaks=intake_audit._resources(receipt,{o['id']:o for o in raw['orders']},intake)
    check(all(v==use['roles'][r]['peakService'] for r,v in peaks.items()),'receiving peaks')
    columns,counts,by_column=cycle_map(bills,raw,engine['vehicle'])
    capacity=capacity_check.inspect_capacity(bills,by_column,sc,p,flow,wh)
    table=calendar_check.inspect_calendar(raw['orders'],bills,raw['trips'],sc,engine['vehicle'],wh['calendar'])
    audit=motion(bills,raw,p)
    check(audit['unitsN']==len(columns)==sum(len(b['units']) for b in bills)
          and audit['shippedN']+capacity['handoff']['orders']==len(bills),'coverage')
    check(Counter(r['zone'] for r in raw['orders'])['ISO']==sum(b['hard'] for b in bills),'isolation')
    account=use.pop('byOwner')
    check(set(account)=={b['id'] for b in bills}|set(columns)|set(table),'unknown owner')
    result=dict(cuts=raw['cuts'],clock=times,motion=audit,cycles=dict(counts),leases=use,capacity=capacity,
              geometry=dict(envelopes=len(table),projectionPass=sum(v['centered'] for v in table.values()),
                            actualSafety=None,release=False))
    return result,account,table,columns
