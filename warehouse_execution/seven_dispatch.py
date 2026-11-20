"""Causal dispatch simulation for a shared seven-door calendar."""
from collections import Counter, defaultdict, deque
from heapq import heappop, heappush
from itertools import count
from math import ceil,dist,prod
from statistics import median

from cost_social_fleet import duration_cost, bundle
from .seven_baseline import DAY,SLA,check,status,vehicles,wait_fee
from .seven_resources import ResourceModel,Site
from cost_equipment import DEFAULT_EQUIPMENT as EQ
from .seven_packing import pack,verify


def simulate(rows, *, mode, fleet, days=7, window=30, multiplier=1., tolerance=.05,
             late=0, fault=None, trace=False, ledger=None):
    check(mode in ('baseline','joint'),'未知对照组')
    site=Site.load();catalog=vehicles();end=(days+2)*DAY;cutoff=days*DAY
    planned=ResourceModel(site,fleet,window,multiplier)
    actual=ResourceModel(site,fleet,window,multiplier,fault)
    rows=[o for o in rows if o['ready']<cutoff]
    rates=bundle()['contract'];groups=defaultdict(list);incoming=deque();slots={};freed=set(range(len(site.slots)))
    route_names=sorted({o['route'] for o in rows});by_id={o['id']:o for o in rows}
    events=[];serial=count(); reviews={};times=defaultdict(list);exception={o['id']:o['exception'] for o in rows if o['exception']}
    trips=[]; decisions=[];placed_at={};max_queue=0;admitted_at={};owner={}
    def event(t,kind,data):
        heappush(events,(t,{'DROP':0,'PICK':1,'PREP':2,'READY':3,'REVIEW':4}[kind],next(serial),kind,data))
    def review(lane,t):
        if t>end or reviews.get(lane,t+1)<=t:return
        reviews[lane]=t;event(t,'REVIEW',lane)
    for o in rows:event(o['ready'],'READY',o)
    def admit(t):
        # Frozen units wait at receiving until a complete order can be assigned distinct bays.
        for _ in range(len(incoming)):
            o=incoming.popleft()
            if len(freed)<len(o['hus']):
                incoming.append(o);continue
            prefer=(route_names.index(o['route'])*2)%7
            idx=sorted(freed,key=lambda i:(abs(i//8-prefer),i))[:len(o['hus'])]
            for h,s in zip(o['hus'],idx):
                slots[h['id']]=s;freed.remove(s)
            admitted_at[o['id']]=t
            groups[o['route']].append(o);review(o['route'],t)
    def costs(v,win):
        return (round(v['freight']*100)+wait_fee(win['arrival'],win['start'])
                +duration_cost(win['busy'],rates['forklift_rate_cents_per_hour']))
    def unit_work(o):
        dock=1+(2*route_names.index(o['route']))%7
        hand=site.handoff[dock]
        work=0.
        for h in o['hus']:
            slot=site.slots[slots[h['id']]]
            travel=abs(hand[0]-slot[0])+abs(hand[2]-slot[2])+4.5
            load_distance=dist(hand,site.doors[dock])+catalog[0]['inner_m'][0]/2+h['h']/2
            work+=2*travel/EQ['feeder_mps']+2*load_distance/EQ['loader_mps']+2*EQ['pick_seconds']+EQ['handoff_seconds']+EQ['place_seconds']
        return work*multiplier

    def choose(lane,at,allow_wait=True):
        ready=sorted(groups[lane],key=lambda o:(o['ready'],o['id']))
        if not ready:return
        n=sum(len(o['hus']) for o in ready);old=ready[0]['ready']
        pressure=(len(freed)<12 or bool(incoming)) and (len(ready)>=4 or n>=12)
        # Consolidation is reviewed on order/slot arrivals and at an explicit deadline.
        if allow_wait and not pressure:
            if mode=='joint':
                past=[x for x in times[lane] if at-DAY<=x[0]<=at]
                exposure=max(3600,min(DAY,at));rate=sum(x[1] for x in past)/exposure if past else 0
                # Compare now to waiting for a larger certified trip. No future IDs or dimensions are exposed.
                delay=min(4*3600,max(0,old+4*3600-at))
                expected=min(max(0,30-n),rate*delay)
                avoid=min(1,expected/max(1,30))*catalog[0]['freight']
                current_due=old+SLA-at
                extra_work=expected*sum(unit_work(o) for o in ready)/n
                approx_busy_cost=duration_cost(extra_work,rates['forklift_rate_cents_per_hour'])/100
                # Congestion consumes scarce staging positions even within the SLA.
                holding_cost=(len(slots)/len(site.slots))*len(ready)*delay/3600*8
                wait_gain=avoid-approx_busy_cost-holding_cost
                if n<30 and delay and current_due>delay+7200 and wait_gain>0:
                    if trace:decisions.append(dict(at=at,lane=lane,decision='WAIT',review_at=at+min(delay,window*60),
                            expected_extra=expected,avoided_quote_yuan=avoid,handling_yuan=approx_busy_cost,
                            staging_pressure_proxy_yuan=holding_cost))
                    review(lane,at+min(delay,window*60));return
        orders_by_size=sorted(ready,key=lambda o:(len(o['hus']),-o['m3'],o['ready'],o['id']))
        orders_by_bulk=sorted(ready,key=lambda o:(-o['m3'],o['ready'],o['id']))
        candidates={};geom={}
        def fit(batch,v):
            k=(v['id'],tuple(o['id'] for o in batch))
            if k not in geom:geom[k]=pack(batch,v,tolerance)
            return geom[k]
        # Use each vehicle's capacity to form candidates. Equal visible demand is priced with the residual.
        for sort in ([ready] if mode=='baseline' else [ready,[ready[0]]+[o for o in orders_by_size if o!=ready[0]],
                                                                  [ready[0]]+[o for o in orders_by_bulk if o!=ready[0]]]):
            for v in ([catalog[-1]] if mode=='baseline' else catalog):
                batch=[]
                for o in sort:
                    if fit(batch+[o],v):batch.append(o)
                    elif mode=='baseline':break
                if batch:candidates[tuple(sorted(o['id'] for o in batch))]=batch
        if not candidates:
            # No certified single order: free the slots, retain the terminal reason.
            o=ready[0];exception[o['id']]='NO_CERTIFIED_LAYOUT'
            for h in o['hus']:freed.add(slots.pop(h['id']))
            groups[lane].remove(o);admit(at);review(lane,at);return
        work=sum(unit_work(o) for q in groups.values() for o in q)
        planned.resize(at,work,old+SLA-at<7200)
        doors=sorted(site.doors,key=lambda d:(abs(d-1-2*route_names.index(lane)),d))
        best=None;nb_options=0;earliest_count=0;later_count=0
        for ids,batch in candidates.items():
            residual=[o for o in ready if o['id'] not in ids]
            if residual:
                # Exact additional vehicles on this common residual using earliest-ready whole-ticket packing.
                remaining=list(residual);res_cost=0
                while remaining:
                    fits=[]
                    for v in catalog:
                        carry=[]
                        for o in remaining:
                            if fit(carry+[o],v):carry.append(o)
                        if carry:fits.append((v['freight']/len(carry),v['freight'],len(carry),carry))
                    if not fits:res_cost=float('inf');break
                    _,price,_,carry=min(fits,key=lambda x:x[:3]);res_cost+=round(price*100)
                    chosen={o['id'] for o in carry};remaining=[o for o in remaining if o['id'] not in chosen]
            else:res_cost=0
            for v in catalog:
                pos=fit(batch,v)
                if not pos:continue
                for dock in doors:
                    soon=at+1800
                    win=planned.proposal(dock,soon,soon,pos,slots,just_in_time=True)
                    if win is None:continue
                    # For this service slot compare both feasible appointment times; later arrival saves yard/wait.
                    delay=[max(0,win['depart']-o['ready']-SLA) for o in batch]
                    if win['depart']>end:continue
                    if soon<win['docked']:
                        yard=next((f'YARD-{k}' for k in (1,2) if planned.calendar.gap([f'YARD-{k}'],soon,win['docked']-soon)==soon),None)
                        alternatives=[win]
                        if yard:
                            alternatives.append({**win,'arrival':soon,'spans':win['spans']+[(yard,soon,win['docked'])]})
                        later_count+=1;earliest_count+=bool(yard)
                        win=min(alternatives,key=lambda a:(costs(v,a),a['start']-a['arrival']))
                    else:earliest_count+=1
                    nb_options+=1
                    total=costs(v,win)+res_cost
                    space=sum(p['l']*p['w']*p['h'] for p in pos)/v['geometric_m3']
                    rank=(sum(d>0 for d in delay),sum(delay),total,-space,win['depart'],dock,v['id'])
                    if best is None or rank<best[0]:best=(rank,batch,v,pos,win)
        if best is None:return
        rank,batch,v,pos,win=best
        if mode=='baseline' and len(batch)==len(ready) and len(pos)<8:
            next_review=min(old+14400,old+SLA-(win['depart']-at))
            if next_review>at and win['depart']+next_review-at<=end:
                review(lane,next_review);return
        verify(batch,v,pos)
        tid=f'T{len(trips)+1:05}'
        snapshot={p['unit']:slots[p['unit']] for p in pos}
        booking_id=ledger.book(tid,lane,v,batch,pos,win,at,costs(v,win)) if ledger else None
        planned.calendar.put(win['spans'])
        for o in batch:
            check(o['id'] not in owner,'重复锁单');owner[o['id']]=tid;groups[lane].remove(o)
        tr=dict(id=tid,booking_id=booking_id,vehicle=v,orders=[o['id'] for o in batch],places=pos,slots=snapshot,
                lane=lane,request=at,appointment=win['arrival'],quote_cents=round(v['freight']*100),estimated_cost_cents=costs(v,win),plan=win,active=planned.active)
        trips.append(tr)
        if trace:decisions.append(dict(at=at,lane=lane,decision='BOOK',trip=tid,candidates=len(candidates),resource_options=nb_options,early_options=earliest_count,later_options=later_count,rank=list(rank)))
        event(max(at+1800,min(s for name,s,e in win['spans'] if name.startswith('FL-'))),'PREP',tr)
        if groups[lane]:review(lane,at)
    while events:
        at,_,_,kind,data=heappop(events)
        if at>end:break
        if kind=='READY':
            if data['exception']:continue
            times[data['route']].append((at,len(data['hus'])))
            incoming.append(data);admit(at)
            max_queue=max(max_queue,len(incoming))
        elif kind=='REVIEW':
            if reviews.get(data)!=at:continue
            del reviews[data];choose(data,at)
        elif kind=='PREP':
            actual.active=max(2,min(fleet,data['active']))
            gate_at=data['appointment']+late
            win=actual.proposal(data['plan']['dock'],gate_at,at,data['places'],data['slots'],detail=trace)
            if win is None:
                # Gate queue precedes physical check-in; count this delay explicitly.
                win=actual.proposal(data['plan']['dock'],gate_at,at,data['places'],data['slots'],detail=trace,just_in_time=True)
            check(win is not None,'已约车次无可执行月台')
            actual.calendar.put(win['spans']);data['actual']=win;data['gate_at']=gate_at
            if win['spans']!=data['plan']['spans']:
                planned.calendar.block_known(win['spans'])
            for unit,pick,_,_,drop in win['landed']:
                event(pick,'PICK',unit);event(drop,'DROP',unit)
        elif kind=='PICK':
            freed.add(slots.pop(data));admit(at)
        elif kind=='DROP':
            check(data not in placed_at,'重复放置');placed_at[data]=at
    depart={o:r['actual']['depart'] for r in trips if r.get('actual') and r['actual']['depart']<=end for o in r['orders']}
    def counts(t,subset):
        return dict(Counter(status(o['ready'],depart.get(o['id']),t) for o in subset if o['ready']<cutoff and o['ready']<=t))
    done=[r for r in trips if r.get('actual') and r['actual']['depart']<=end]
    sums=Counter()
    for r in done:
        v=r['vehicle'];win=r['actual'];ps=r['places']
        if ledger:ledger.close_trip(r,rates)
        sums.update(dict(transport=round(v['freight']*100),wait=wait_fee(win['arrival'],win['start']),
              forklift=duration_cost(win['busy'],rates['forklift_rate_cents_per_hour']),labor=0,
              device_seconds=win['busy'],empty_motion_seconds=win['empty_seconds'],vehicle_wait_seconds=win['start']-win['arrival'],gate_wait_seconds=win['arrival']-r['gate_at'],
              mass=sum(p['kg'] for p in ps),volume=sum(prod(p[k] for k in 'lwh') for p in ps),
              capacity_m3=v['geometric_m3'],capacity_kg=v['max_weight_kg']))
    regular=[o for o in rows if not o['exception']]
    sums['standby_seconds']=fleet*end-sums['device_seconds']-(max(0,min(end,fault[2])-max(0,fault[1])) if fault else 0)
    metrics=dict(orders=len(rows),rules=mode,trips=len(done),at_cutoff=counts(cutoff,rows),terminal=counts(end,rows),
                 regular=counts(end,regular),last_two_days=counts(end,[o for o in rows if o['ready']>=(days-2)*DAY]),
                 exception_reasons=dict(Counter(exception.values())),receiving_queue_peak=max_queue,
                 delay_seconds=sum(max(0,t-by_id[k]['ready']-SLA) for k,t in depart.items()),
                 cargo_wait_seconds=sum(t-by_id[k]['ready'] for k,t in depart.items()),
                 known_cost_cents=sum(sums[k] for k in ('transport','wait','forklift','labor')),totals=dict(sums),
                 volume_pct=100*sums['volume']/sums['capacity_m3'] if done else None,
                 weight_pct=100*sums['mass']/sums['capacity_kg'] if done else None)
    return dict(metrics=metrics,trips=trips if trace else [],decisions=decisions,departures=depart,exceptions=exception,
                admitted_at=admitted_at if trace else {},resources=dict(actual.calendar.booked) if trace else {},transitions=planned.transitions)
