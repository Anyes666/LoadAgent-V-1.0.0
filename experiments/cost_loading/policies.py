"""Experimental booking, residual-capacity estimation and bounded whole-ticket repair."""
import itertools
import math
import os
import time
from functools import lru_cache

from batch_pack import _boxes, _layout, certify_orders, pack_orders
from constraints import ordered_check
from fleet import QUOTES, TRUCKS, truck_for
from freight_selection import cents, quality, units
from loading_sequence import sequence

FLAGS = os.environ.get('LA_FACTORS','')
MODELS = tuple(TRUCKS)
FORCE = os.environ.get('LA_BRANCH','')
def active(letter):
    return letter in FLAGS

class Reservations:
    def __init__(self):
        self.owner = {}
        self.bookings = {}
        self.closed = set()
    def book(self,key,ids):
        ids=frozenset(ids)
        if key in self.closed: return False
        if key in self.bookings:
            if self.bookings[key]!=ids: raise ValueError('conflicting replay')
            return False
        if not ids or any(i in self.owner for i in ids): raise ValueError('duplicate reservation')
        self.owner.update(dict.fromkeys(ids,key))
        self.bookings[key]=ids
        return True
    def finish(self,key,actual=()):
        if key in self.closed: return ()
        if key not in self.bookings or any(self.owner.get(i,key)!=key for i in actual):
            raise ValueError('vehicle does not own reservation')
        reserved=self.bookings.pop(key)
        for i in reserved: del self.owner[i]
        self.closed.add(key)
        return tuple(sorted(reserved-set(actual)))
    def available(self,rows,key=None):
        return [o for o in rows if o['id'] not in self.owner or self.owner[o['id']]==key]

@lru_cache(maxsize=10000)
def capacity_cover(route,mass_g,vol_l):
    """Exact minimum of the relaxed integer vehicle-count problem, in cents."""
    if not mass_g and not vol_l:return 0
    caps=[(round(t['max_kg']*1000),round(t['max_m3']*1000000)) for t in TRUCKS.values()]
    prices=list(QUOTES[route].values())
    # Volumes are cubic centimetres, weights grams. A homogeneous cover gives an upper bound.
    def count(n,limit):return (max(n,0)+limit-1)//limit
    best=min(q*max(count(mass_g,k),count(vol_l,v)) for (k,v),q in zip(caps,prices))
    def search(j,kg,vol,paid):
        nonlocal best
        if kg<=0 and vol<=0:
            best=min(best,paid);return
        k,v=caps[j];q=prices[j]
        if j==3:
            best=min(best,paid+q*max(count(kg,k),count(vol,v)));return
        for n in range(min(max(count(kg,k),count(vol,v)),(best-paid)//q)+1):
            search(j+1,kg-n*k,vol-n*v,paid+n*q)
    search(0,mass_g,vol_l,0)
    return best

def lower(route,rows):
    return capacity_cover(route,sum(round(o['kg']*1000) for o in rows),
                          sum(round(o['m3']*1000000) for o in rows))

def next_load(world,route,rest):
    if not rest:return 0,[],None
    key=(route,tuple(o['id'] for o in rest))
    if key not in world.look_cache:
        best=None
        for model in MODELS:
            truck=TRUCKS[model]
            ids,plan=pack_orders(rest,truck=truck)
            if not ids:continue
            members=set(ids)
            hu={h['id']:h for o in rest if o['id'] in members for h in o['hus']}
            try:ordered_check(sequence(plan,hu),hu,truck)
            except ValueError:continue
            score=QUOTES[route][model]+lower(route,[o for o in rest if o['id'] not in members])
            item=(score,-len(ids),model,ids)
            if best is None or item<best:best=item
        world.look_cache[key]=(best[0],best[3],best[2]) if best else (None,[],None)
    return world.look_cache[key]

def booking_offers(world,route,offers,rows):
    if not active('A') or len(offers)<2:return offers
    first=min(x[0][:2] for x in offers)
    contenders=[x for x in offers if x[0][:2]==first]
    if len(contenders)<2:return contenders
    from shared_sim import wait_fee, RESP, DOCK_BY_ROUTE
    dock=world.held['dock'].get(DOCK_BY_ROUTE[route])
    available=world.trips[dock]['planned_depart'] if dock else world.t
    ranked=[]
    for old,v,ids,trial in contenders:
        truck=truck_for(v['id'])['type'];q=QUOTES[route][truck];chosen=set(ids)
        rest=[o for o in rows if o['id'] not in chosen]
        arrived=(v['arrived'] if v['status']=='YARD' else v['called']+RESP if v['status']=='CALLED' else world.t+RESP)
        wait=wait_fee(arrived,max(available,arrived,world.t))-wait_fee(arrived,max(arrived,world.t))
        bound=lower(route,rest)
        ranked.append((q+wait+bound,old,(old,v,ids,trial),rest,dict(model=truck,vid=v['id'],status=v['status'],quote=q,incremental_wait=wait,bound=bound)))
    ranked.sort(key=lambda r:(r[0],r[1]))
    options=[]
    for score,rank,offer,rest,info in ranked[:2]:
        estimate,ids,model=next_load(world,route,rest)
        info.update(next_model=model,next_ids=ids,residual_ids=[o['id'] for o in rest],refined_estimate=estimate)
        choicescore=info['quote']+info['incremental_wait']+(estimate if estimate is not None else info['bound'])
        options.append((estimate is None,choicescore,rank,offer,info))
    options.sort(key=lambda r:r[:3])
    alternatives=[r[-1] for r in options]
    market=[o for o in options if o[3][1]['status']=='MARKET']
    eligible_branch=len({o[-1]['model'] for o in market})>=2 and options[0][3][1]['status']=='MARKET'
    if eligible_branch and FORCE==route and route not in world.branch_used:
        options[0],options[1]=options[1],options[0]
    world.pending_offer=(route,alternatives,eligible_branch)
    world.log('factor',dict(kind='A_COMPARE',route=route,ready_ids=[o['id'] for o in rows],lower_candidates=[r[4] for r in ranked],finalists=alternatives,selected=options[0][-1]['vid']))
    return [o[3] for o in options]

def try_layout(rows,v,truck,native):
    plan=_layout(_boxes(rows),truck)
    if plan is None:return 'HEURISTIC_NO_LAYOUT',None
    try:
        plan,_=certify_orders(rows,plan,v['id'],native,truck)
        hu={h['id']:h for o in rows for h in o['hus']}
        plan=sequence(plan,hu);ordered_check(plan,hu,truck)
    except ValueError:return 'VALIDATION_FAILED',None
    return 'FEASIBLE',plan

def footprint(o):
    return sum(h['l']*h['w'] for h in o['hus'])
def repair(world,route,v,decision,base,current,plan,ready,limit,reserve,rejected):
    if not active('B') or not rejected.get('NO_3D_LAYOUT'):return current,plan
    now=world.t; truck=truck_for(v['id']);quote=QUOTES[route][truck['type']]
    protected={min(base,key=lambda i:(ready[i]['ready'],i))}|{i for i in base if now-ready[i]['ready']>=43200}
    curset=set(current)
    remaining=sorted((o for i,o in ready.items() if i not in curset),key=lambda o:(o['ready'],o['id']))
    remove=sorted((ready[i] for i in current if i not in protected),key=lambda o:(-footprint(o),-o['ready'],o['id']))[:6]
    proposals=[]
    for out in remove:
        stays=[ready[i] for i in current if i!=out['id']]
        supports=[h for o in stays for h in o['hus'] if h.get('can_stack') and not h.get('fragile')]
        def geom(o):
            supported=sum(h['l']*h['w'] for h in o['hus'] if any(s['unload_seq']==h['unload_seq'] and s['l']>=h['l'] and s['w']>=h['w'] and s['max_top_load_kg']>=h['kg'] for s in supports))
            return (footprint(o)-supported,-supported,o['ready'],o['id'])
        pool=sorted(remaining,key=geom)[:6]
        for n in (1,2):
            for incoming in itertools.combinations(pool,n):
                ids=tuple(o['id'] for o in incoming)
                rank=(sum(geom(o)[0] for o in incoming)-footprint(out),-len(ids),out['id'],ids)
                proposals.append((rank,out['id'],ids))
    bestids,bestplan=current,plan
    best=quality([ready[i] for i in current],now,truck,quote)
    attempts=[]; rejects={};valid_count=0
    total_cash=sum(cents(o) for o in ready.values())
    for rank,drop,add in sorted(proposals):
        ids=[i for i in current if i!=drop]+list(add)
        rows=[ready[i] for i in ids]
        reject=None
        if units(rows)>limit or sum(o['kg'] for o in rows)>truck['max_kg'] or sum(o['m3'] for o in rows)>truck['max_m3']: reject='PROVEN_CAPACITY'
        elif len(ids)<len(ready) and total_cash-sum(cents(o) for o in rows)<reserve:reject='TAIL_FREIGHT'
        elif quality(rows,now,truck,quote)<=best:reject='NO_SCORE_GAIN'
        if reject:
            rejects[reject]=rejects.get(reject,0)+1;continue
        if len(attempts)==8:break
        start=time.perf_counter_ns()
        state,layout=try_layout(rows,v,truck,world.policy.native_root)
        attempts.append(dict(drop=drop,add=add,state=state,elapsed_ns=time.perf_counter_ns()-start))
        if layout:
            valid_count+=1
            bestids,bestplan,best=ids,layout,quality(rows,now,truck,quote)
    world.log('factor',dict(kind='B_REPAIR',decision=decision,base=base,incumbent=current,final=bestids,protected=sorted(protected),generated=len(proposals),attempts=attempts,rejections=rejects,stop='BUDGET_EXHAUSTED' if len(attempts)==8 else 'CANDIDATES_EXHAUSTED',valid=valid_count))
    return bestids,bestplan
