"""Mechanism, counterfactual and input-prefix checks on the development sample."""
import copy
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from run import ART,GROUPS,NATIVE,read,save,execute
from stages import verified

def lines(path):
    with path.open(encoding='utf-8-sig') as f:
        for line in f:yield json.loads(line)
def table(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def cents_for(work):
    return sum(int(r['amount_cents']) for r in table(work/'world/costs.csv'))
def order_rows(run):return read(run/'inputs/3d.json')
def prefix_hash(work,name,time):
    h=hashlib.sha256();n=0
    for row in lines(work/'world'/name):
        if row['t']>=time:break
        h.update(json.dumps(row,sort_keys=True,ensure_ascii=False).encode());n+=1
    return n,h.hexdigest()
def diagnostic_source(run):
    engine=str(run/'trial_engine')
    if engine not in sys.path:sys.path.insert(0,engine)
def reservations_unit(run):
    diagnostic_source(run)
    from factor_policy import Reservations
    book=Reservations(); owner=('truck1',1); other=('truck2',1)
    assert book.book(owner,['a','b']) and not book.book(owner,['b','a'])
    try:book.book(other,['b','c'])
    except ValueError:pass
    else:raise AssertionError('overlapping reservation accepted')
    assert 'c' not in book.owner and other not in book.bookings
    assert book.book(other,['c'])
    assert book.finish(owner,['a'])==('b',) and not book.finish(owner,['a'])
    assert not book.book(owner,['a','b'])
    assert book.finish(other)==('c',) and not book.owner
    # Both cancellation and simulated expiry invoke the same idempotent release primitive.
    for key in [('cancel',1),('expire',1)]:
        book.book(key,['b']);assert book.finish(key)==('b',) and not book.finish(key)
def historical_witnesses(run):
    diagnostic_source(run)
    from batch_pack import certify_orders
    from constraints import ordered_check
    from fleet import TRUCKS
    old=next((ART/'four-lane-dispatch-diagnosis').glob('RUN_20261119_204553_e89a'))
    orders={o['id']:o for o in order_rows(run)}
    trips={r['trip_id']:r for r in table(run/'baseline/3d/world/trips.csv')}
    result=[]
    for name in ('smaller-trucks','certificate-witnesses'):
        for key,record in read(old/(name+'.json')).items():
            if name=='certificate-witnesses' and '_add_' not in key:continue
            tid=key.split('_')[0]; trip=trips[tid]; members=json.loads(trip['orders_json'])
            if '_add_' in key:members.append(key.split('_add_')[1])
            rows=[orders[i] for i in members]; model=record.get('model',trip['vehicle_type'])
            vid='SOC1-%02d-00001'%(list(TRUCKS).index(model)+1)
            p=record['placements'];hu={h['id']:h for o in rows for h in o['hus']}
            ordered_check(p,hu,TRUCKS[model]);certify_orders(rows,p,vid,NATIVE,TRUCKS[model])
            result.append(dict(trip=tid,test=key,model=model,orders=members,status='PASS'))
    assert len(result)==7
    return result
def mutation_checks(run):
    orders=order_rows(run)
    cut=sorted(o['open'] for o in orders)[len(orders)//2]
    future=copy.deepcopy(orders)
    for o in future:
        if o['open']>=cut:o.update(open=o['open']+997,ready=o['ready']+997)
    path=run/'development/changed-suffix.json';save(path,future);data={}
    for g in GROUPS:
        dest='development/prefix/'+g
        verified(run,dest,'3d',g,inputs=path)
        before=run/('baseline/3d' if g=='control' else 'development/'+g)
        pairs={f:[prefix_hash(before,f,cut),prefix_hash(run/dest,f,cut)] for f in ('events.jsonl','decisions.jsonl')}
        assert all(a==b and a[0]>0 for a,b in pairs.values()),(g,pairs)
        data[g]=pairs
    return dict(cut=cut,changed_orders=sum(o['open']>=cut for o in orders),groups=data)
def synthetic(run):
    order=order_rows(run)[0]; h=order['hus'][0]
    source=[]
    for i in range(91):
        row=copy.deepcopy(order); unit=copy.deepcopy(h)
        unit.update(id=f'FIX-{i}-U',l=1.2,w=1.0,h=2.15,kg=320,pieces=1,can_stack=False,fragile=False,max_top_load_kg=0,unload_seq=1)
        row.update(id=f'FIX-{i:03}',route='长春' if i==90 else '兰州',open=0,ready=0,kg=320,pieces=1,m3=1.2*2.15,revenue=2000,hus=[unit])
        source.append(row)
    # A later arrival triggers another decision during the first vehicle's journey.
    source[-2].update(open=310,ready=310)
    p=run/'development/nonstack-parallel-tail.json';save(p,source)
    dest='development/boundary/ABC';verified(run,dest,'3d','ABC',inputs=p)
    root=run/dest;check=read(root/'check.json')
    assert check['within_48h']==len(source)
    vehicle={}; overlaps=0
    for e in lines(root/'world/events.jsonl'):
        if e['kind']=='CALLED':
            ids=set(e['booking_order_ids'])
            for route,held in vehicle.values():
                if e['demand_route']==route:
                    overlaps+=1
                    assert not held&ids
            vehicle[e['vehicle_id']]=(e['demand_route'],ids)
        if e['kind']=='START_LOADING':vehicle.pop(e['vehicle_id'])
    assert overlaps>0,'no concurrent same-line commitments'
    return dict(orders=len(source),parallel=overlaps,within48=check['within_48h'])
def branches(run):
    base=run/'development/A'
    selected={e['route']:e for e in lines(base/'world/factor.jsonl') if e['kind']=='A_BOOK' and e['first_branch']}
    result=[]
    for lane,e in sorted(selected.items()):
        dest='development/branches/'+lane
        verified(run,dest,'3d','A',force=lane)
        other=next(r for r in lines(run/dest/'world/factor.jsonl') if r['kind']=='A_BOOK' and r['first_branch'] and r['route']==lane)
        assert (e['t'],e['ready_ids'],e['alternatives'])==(other['t'],other['ready_ids'],other['alternatives']) and e['vid']!=other['vid']
        def prediction(vid):
            item=next(a for a in e['alternatives'] if a['vid']==vid)
            return item['quote']+item['incremental_wait']+(item['refined_estimate'] if item['refined_estimate'] is not None else item['bound'])
        actual=cents_for(run/dest)-cents_for(base)
        predicted=prediction(other['vid'])-prediction(e['vid'])
        result.append(dict(route=lane,t=e['t'],observed=e['vid'],alternative=other['vid'],predicted_alternative_minus_original_cents=predicted,realized_alternative_minus_original_cents=actual,delta_error_cents=predicted-actual,conditional_regret_cents=max(0,-actual)))
    return dict(evaluated=result,no_eligible_branch=sorted({'兰州','长春','哈尔滨','沈阳于洪'}-selected.keys()))
def diagnostics(run):
    out=run/'development'
    reservations_unit(run)
    save(out/'historical-witnesses.json',historical_witnesses(run))
    save(out/'branch-results.json',branches(run))
    save(out/'boundary-results.json',synthetic(run))
    save(out/'prefix-results.json',mutation_checks(run))
    save(out/'checks.json',dict(status='PASS',atomic_conflict=True,idempotence=True,expiry_release=True,cancel_release=True,historical_witnesses=7,prefix_groups=8))
