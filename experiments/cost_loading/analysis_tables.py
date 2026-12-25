"""Independent ledger and physical-capacity reconstruction with paired factorial contrasts."""
import csv
import itertools
import json
import math
import statistics
from collections import Counter,defaultdict
from decimal import Decimal as D,ROUND_HALF_UP
from fractions import Fraction
from pathlib import Path
from checks import lines,table
from run import GROUPS,SOURCES,read,save,digest

def write_table(p,rows,fields=None):
    p.parent.mkdir(parents=True,exist_ok=True)
    fields=fields or list(rows[0])
    with p.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fields);w.writeheader();w.writerows(rows)
def percentile(xs,p):
    ys=sorted(xs);i=(len(ys)-1)*p;n=int(i)
    return ys[n]+(ys[min(n+1,len(ys)-1)]-ys[n])*(i-n)
def fee(seconds):
    return int((D(max(0,seconds-1800))*12000/3600).quantize(D(1),rounding=ROUND_HALF_UP))
def reconstruct(run,work,ds):
    world=work/'world';cfg=read(world/'config.json'); trips=table(world/'trips.csv'); source=read(run/'inputs'/(ds+'.json'))
    orders={o['id']:o for o in source}; assigned={}; routes=defaultdict(list); trace=[]; waits=Counter()
    specs=cfg['truck_specs'];quotes=cfg['tariff']['quotes_cents']
    check=read(work/'check.json'); assert check['status']=='PASS'
    masses={o['id']:sum(D(str(h['kg'])) for h in o['hus']) for o in source}
    volumes={o['id']:sum(D(str(h['l']))*D(str(h['w']))*D(str(h['h'])) for h in o['hus']) for o in source}
    for t in trips:
        members=json.loads(t['orders_json']); route=t['route'];truck=t['vehicle_type'];vid=t['vehicle_id']
        assert len(members)==len(set(members)) and not (set(assigned)&set(members))
        vol=sum(volumes[i] for i in members); mass=sum(masses[i] for i in members)
        assert abs(vol-D(t['hu_envelope_m3']))<D('.000001') and quotes[route][truck]==int(t['locked_quote_cents'])
        depart=int(t['depart']); waits_long=[depart-orders[i]['ready'] for i in members]
        for i in members:assigned[i]=(t['trip_id'],depart,vid,truck,route)
        sec=int(t['start'])-int(t['arrived'])
        waits[vid]=fee(sec)
        item=dict(trip=t['trip_id'],route=route,model=truck,orders=len(members),load_m3=vol,capacity_m3=D(str(specs[truck]['max_m3'])),mass_kg=mass,capacity_kg=specs[truck]['max_kg'],volume_pct=float(100*vol/D(str(specs[truck]['max_m3']))),travel_cents=quotes[route][truck],wait_cents=fee(sec),vehicle_wait_sec=sec,start=int(t['start']),depart=depart,max_order_wait_h=max(waits_long)/3600)
        trace.append(item);routes[route].append(item)
    arrived={};end=cfg['horizon_seconds']; resource=Counter();busy={}
    for e in lines(world/'events.jsonl'):
        if e['kind']=='VEHICLE_ARRIVED':arrived[e['vehicle_id']]=e['t']
        if e['kind'] in ('RESOURCE_ACQUIRED','RESOURCE_RELEASED'):
            key=e['pool'],e['unit']
            if e['kind']=='RESOURCE_ACQUIRED':
                assert key not in busy;busy[key]=e['t'],e['trip_id']
            else:
                start,tid=busy.pop(key);assert tid==e['trip_id'];resource[e['pool']]+=e['t']-start
    assert not busy
    extra=Counter();extra_time=Counter()
    for vid,t0 in arrived.items():
        if vid not in waits:
            terminal=read(world/'terminal_vehicles.json')[vid]
            assert terminal['status']=='YARD'
            route=terminal['home'];extra[route]+=fee(end-t0);extra_time[route]+=end-t0
    led=Counter()
    for r in table(world/'costs.csv'):led[r['component']]+=int(r['amount_cents'])
    travel=sum(x['travel_cents'] for x in trace)
    waiting=sum(waits.values())+sum(extra.values())
    assert travel==led['TRANSPORT'] and waiting==led['VEHICLE_WAIT']+led['VEHICLE_WAIT_AT_CUTOFF']
    rr=[]
    for route in sorted({o['route'] for o in source}):
        ts=routes[route];ids=[i for i,o in orders.items() if o['route']==route]
        times=[(assigned[i][1]-orders[i]['ready'])/3600 for i in ids if i in assigned]
        costs=sum(r['travel_cents']+r['wait_cents'] for r in ts)+extra[route]
        rr.append(dict(route=route,trips=len(ts),orders=len(ids),shipped=len(times),in48=sum(h<=48 for h in times),transport_cents=sum(r['travel_cents'] for r in ts),wait_cents=costs-sum(r['travel_cents'] for r in ts),volume_pct=float(100*sum(r['load_m3'] for r in ts)/sum(r['capacity_m3'] for r in ts)) if ts else None,p90_h=percentile(times,.9) if times else None,max_h=max(times,default=None),day21_pending=sum(orders[i]['ready']<=21*86400 and (i not in assigned or assigned[i][1]>21*86400) for i in ids),terminal_pending=len(ids)-len(times),vehicle_wait_h=(sum(r['vehicle_wait_sec'] for r in ts)+extra_time[route])/3600))
    secs=[assigned[i][1]-orders[i]['ready'] for i in assigned]
    totalvol=sum(t['load_m3'] for t in trace); cap=sum(t['capacity_m3'] for t in trace)
    stats=dict(orders=len(orders),shipped=len(assigned),trips=len(trace),transport_cents=travel,waiting_cents=waiting,cost_cents=travel+waiting,cargo_m3=str(totalvol),capacity_m3=str(cap),volume_pct=float(100*totalvol/cap),weight_pct=float(100*sum(t['mass_kg'] for t in trace)/sum(t['capacity_kg'] for t in trace)),trip_volume_mean_pct=statistics.mean(t['volume_pct'] for t in trace),trip_volume_p10_pct=percentile([t['volume_pct'] for t in trace],.1),in48=sum(s<=172800 for s in secs),p90_h=percentile(secs,.9)/3600,max_h=max(secs)/3600,day21_pending=sum(r['day21_pending'] for r in rr),terminal_pending=len(orders)-len(assigned),vehicle_wait_h=sum(r['vehicle_wait_h'] for r in rr),fork_h=resource['fork']/3600,crew_h=resource['crew']/3600,dock_h=resource['dock']/3600,staging_h=resource['staging']/3600,models=dict(Counter(t['model'] for t in trace)))
    return stats,rr,trace,assigned

def effects(summary):
    result=[]
    for metric in ('cost_cents','volume_pct','trips','median_seconds'):
        for k in (1,2,3):
            for terms in itertools.combinations('ABC',k):
                effect=0;complete=True
                for g in GROUPS:
                    if g not in summary or not summary[g]['G1'] or not summary[g]['reproducible']:
                        complete=False;break
                    sign=math.prod(1 if x in g else -1 for x in terms)
                    effect+=sign*summary[g][metric]/2**(3-k)
                result.append(dict(metric='cost_yuan' if metric=='cost_cents' else metric,factors=''.join(terms),effect=(effect/100 if metric=='cost_cents' else effect) if complete else '',available=complete))
    return result

def details(run,g,work,base_paths,assign,rows,order_ref):
    factor=work/'world/factor.jsonl'
    bookings=[];swaps=[];leases=[];trips=[]
    actual_by_dec={r['decision_id']:r['trip_id'] for r in table(work/'world/trips.csv')}
    bytrip=defaultdict(set)
    for i,a in assign.items():bytrip[a[0]].add(i)
    for r in rows:
        trip=r['trip'];counts=Counter(base_paths[i][0] for i in bytrip[trip])
        share,match=counts.most_common(1)[0][1],counts.most_common(1)[0][0]
        trips.append(dict(group=g,**r,baseline_overlap_trip=match,overlap_orders=share,baseline_trips_with_members='|'.join(sorted(counts))))
    if factor.exists():
        for e in lines(factor):
            if e['kind']=='A_BOOK':
                pick=next(a for a in e['alternatives'] if a['vid']==e['vid'])
                residual=set(pick['residual_ids']); future_trips={assign[i][0] for i in residual if i in assign}
                pure=all(bytrip[tid]<=residual for tid in future_trips) and residual<=assign.keys()
                # Waiting charges can include unassigned terminal vehicles. Only trip-attributable costs here.
                predicted=pick['refined_estimate'] if pick['refined_estimate'] is not None else pick['bound']
                actual=sum(r['travel_cents']+r['wait_cents'] for r in rows if r['trip'] in future_trips) if pure else None
                bookings.append(dict(group=g,t=e['t'],route=e['route'],vehicle=e['vid'],residual_orders=len(residual),lower_cents=pick['bound'],estimate_cents=predicted,actual_attributable_cents=actual,error_cents=predicted-actual if pure else None,attribution='exclusive' if pure else 'mixed / unidentifiable'))
            elif e['kind']=='B_REPAIR' and e['decision'] in actual_by_dec:
                for i in sorted(set(e['incumbent'])-set(e['final'])):
                    swaps.append(dict(group=g,order=i,ready=order_ref[i]['ready'],decision=e['decision'],swap_time=e['t'],intended_trip=actual_by_dec[e['decision']],final_trip=assign[i][0],final_depart=assign[i][1],baseline_depart=base_paths[i][1],extra_wait_vs_control_sec=assign[i][1]-base_paths[i][1]))
            elif e['kind'].startswith('C_'):
                leases.append(dict(group=g,time=e['t'],event=e['kind'],vehicle=e['vehicle'],reserved=len(e.get('ids',[])),released=len(e.get('released',[])),confirmed=len(e.get('actual',[]))))
    count=Counter(r['order'] for r in swaps)
    for r in swaps:r['swap_count']=count[r['order']]
    return trips,bookings,swaps,leases

def report_all(run):
    tables=run/'tables';tables.mkdir(exist_ok=True)
    base,_,_,base_paths=reconstruct(run,run/'baseline/21d','21d')
    source={o['id']:o for o in read(run/'inputs/21d.json')}
    output={}; routes=[];low=[];perf=[];trace=[];bookings=[];swaps=[];leases=[];failed=[]
    for g in GROUPS:
        members=[run/'factorial'/str(n)/g for n in (1,2,3)]
        if any(not (w/'timing.json').exists() or read(w/'timing.json')['status']!='PASS' for w in members):
            failed.append(g);continue
        data,rr,rows,assigned=reconstruct(run,members[0],'21d')
        for xx in rr:routes.append(dict(group=g,**xx))
        for xx in sorted(rows,key=lambda t:(t['volume_pct'],t['trip']))[:math.ceil(len(rows)/10)]:low.append(dict(group=g,**xx))
        results=details(run,g,members[0],base_paths,assigned,rows,source)
        for target,result in zip((trace,bookings,swaps,leases),results):target.extend(result)
        times=[]
        for i,m in enumerate(members,1):
            t=read(m/'timing.json');times.append(t['seconds']);perf.append(dict(group=g,repeat=i,seconds=t['seconds'],**t['components']))
        stable=all(len({digest(w/'world'/f) for w in members})==1 for f in ('orders.csv','trips.csv','costs.csv','events.jsonl','decisions.jsonl','financial.jsonl'))
        ratio=statistics.median(times)/statistics.median(read(run/'factorial'/str(i)/'control/timing.json')['seconds'] for i in (1,2,3))
        g1=data['orders']==data['in48']==data['shipped']==4002
        g2=data['cost_cents']<base['cost_cents'] and D(data['cargo_m3'])*D(base['capacity_m3'])>D(base['cargo_m3'])*D(data['capacity_m3'])
        data.update(group=g,median_seconds=statistics.median(times),time_ratio=ratio,reproducible=stable,G1=g1,G2=g2,G3=stable and ratio<=2,admitted=g!='control' and g1 and g2 and stable and ratio<=2)
        output[g]=data
    assert 'control' in output and all(output['control'][k]==base[k] for k in base)
    write_table(tables/'eight-group-comparison.csv',list(output.values()));write_table(tables/'route-analysis.csv',routes);write_table(tables/'lowest-decile.csv',low);write_table(tables/'runtime.csv',perf);write_table(tables/'trip-crosswalk.csv',trace);write_table(tables/'factorial-effects.csv',effects(output))
    write_table(tables/'lookahead-estimates.csv',bookings,['group','t','route','vehicle','residual_orders','lower_cents','estimate_cents','actual_attributable_cents','error_cents','attribution'])
    write_table(tables/'swapped-orders.csv',swaps,['group','order','ready','decision','swap_time','intended_trip','final_trip','final_depart','baseline_depart','extra_wait_vs_control_sec','swap_count'])
    write_table(tables/'booking-events.csv',leases,['group','time','event','vehicle','reserved','released','confirmed'])
    save(run/'summary.json',dict(groups=output,failed=failed,admitted=[g for g,v in output.items() if v['admitted']]))
    from reporting import publish
    publish(run,output,base,failed)

