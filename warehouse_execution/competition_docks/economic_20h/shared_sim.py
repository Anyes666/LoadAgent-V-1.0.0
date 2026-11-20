"""Shared event-driven, finite-horizon experiment executor. All times are seconds.
Run one isolated process and a fresh output directory per strategy/scenario.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
import csv
import hashlib
import heapq
import importlib
import itertools
import json
import math
import os
import time
import traceback
from collections import Counter
from pathlib import Path

from pricing_gate import MODE as GATE_MODE, freight_cents, HOURS, TARGET, MARGIN, decision as econ_gate
from freight_selection import top_up
from fleet import QUOTES, TRUCKS, market_terms, truck_for
from batch_pack import certify_orders, pack_orders, refine_front_layout
from constraints import VERSION as LAYOUT_VERSION, Rejected, ordered_check
from loading_sequence import DEFAULT_TRUCK, sequence

ROUTES = ('兰州', '哈尔滨', '沈阳于洪', '长春')
DOCK_BY_ROUTE = {route: n for n, route in enumerate(ROUTES, 1)}
UNLIMITED = 'UNLIMITED_SOCIAL'
FLEET = {'LOW': 2, 'BASE': 4, 'HIGH': 6, UNLIMITED: None}
DAY = 86400
END = 23 * 86400
REVIEW = 300
FREE = 1800
RATE = 12000
TURN = 48 * 3600
RESP = 1800
# A dedicated feeder and loader work in parallel on successive units.
FEED_SEC = 30
HU_SEC = 30
def dock_pair(route):
    dock = DOCK_BY_ROUTE[route]
    return (2*dock - 1, 2*dock)

CLOSE_SEC = 600
STAGING = 52
PUBLIC_LIMIT = 52
BATCH_TICKETS = 12
BATCH_HOURS = 3 * 3600
NEAR_TICKETS = 30
NEAR_HUS = 46
NEAR_AGE = 10 * 3600
TIMELINE_RANK = {'PLACE': 0, 'LOAD_END': 1, 'DEPART': 2, 'RETURN': 3,
                 'ARRIVE': 4, 'OPEN': 5, 'READY': 6, 'CLOCK': 7, 'NATIVE_REVIEW': 8}


def wait_fee(start, end):
    assert end >= start
    return (max(0, end - start - FREE) * RATE + 1800) // 3600


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def csv_table(path, rows, fields):
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


class World:
    def __init__(self, orders, policy, scenario, strategy, out, *, end=END, call_mode="immediate"):
        self.out = Path(out)
        self.call_mode = call_mode
        assert call_mode in ("immediate","batch","near_start")
        self.arrival_history = {r:[] for r in ROUTES}
        self.policy = policy
        self.strategy = strategy
        self.end = end
        self.t = 0
        self.pool = {o['id']:o for o in orders}
        assert len(self.pool) == len(orders)
        self.order_status = {o['id']:'NOT_READY' for o in orders}
        self.order_trip = {}
        self.ready = {r:{} for r in ROUTES}
        self.announced = {r:{} for r in ROUTES}
        self.trial_cache = {}
        self.vehicles = {}
        self.unlimited = scenario == UNLIMITED
        for i, route in enumerate(ROUTES):
            for j in range(FLEET[scenario] or 0):
                vid = f'V{i+1}-{j+1:02}'
                eligible = [route,ROUTES[(i+1)%4]] if j%2 else [route]
                self.vehicles[vid] = dict(id=vid,home=route,eligible=eligible,status='MARKET',cycle=0,
                                          arrived=None,trip_id=None,called=None)
        self.trips = {}
        self.costs = []
        self.queue = []
        self.sequence = itertools.count()
        self.held = {k:{} for k in ('fork','crew','dock','staging')}
        self.prior = {}
        self.reviews = {}
        self.decision_count = 0
        self.alloc_count = 0
        self.interventions = 0
        self.actions = Counter()
        self.writers = {}
        self.last_progress = 0
        self.last_clock = -1
        self.last_block = {}
        self.start_wall = time.monotonic()
        self.comp_id = 0
        self.now_triggers = set()
        self.audit_counts = Counter()
        self.event_cursor = 0
        for name in ('events','decisions','native','competition','midnight','performance','topups','financial'):
            self.writers[name] = (self.out/(name+'.jsonl')).open('x',encoding='utf-8')
        for o in orders:
            assert 0 <= o['open'] <= o['ready'] <= end and o['route'] in ROUTES
            assert o['pieces'] == sum(h['pieces'] for h in o['hus']) and len(o['hus'])>0
            self.push(o['open'],'OPEN',o['id'])
            self.push(o['ready'],'READY',o['id'])
        for t in range(0,end+1,REVIEW):
            self.push(t,'CLOCK','')
        self.push(end,'CLOCK','')

    def log(self, file, obj):
        self.writers[file].write(json.dumps({'t':self.t,**obj},ensure_ascii=False,separators=(',',':'),
                                            allow_nan=False)+'\n')

    def event(self, kind, **fields):
        self.log('events',dict(kind=kind,**fields))
        self.audit_counts[kind] += 1
        self.event_cursor += 1

    def push(self,t,kind,identity):
        assert isinstance(t,int) and t>=self.t
        if t<=self.end:
            heapq.heappush(self.queue,(t,TIMELINE_RANK[kind],next(self.sequence),kind,identity))

    def capacities(self):
        day = 7*3600 <= self.t%DAY < 19*3600
        return {'fork':8,'crew':4 if day else 2,'dock':len(DOCK_BY_ROUTE),'staging':STAGING}

    def free(self, route):
        caps = self.capacities()
        free = {k:max(0,caps[k]-len(used)) for k,used in self.held.items()}
        free['fork'] = sum(unit not in self.held['fork'] for unit in dock_pair(route))
        free['dock'] = int(DOCK_BY_ROUTE[route] not in self.held['dock'])
        return free

    def next_unit(self, pool):
        cap = self.capacities()[pool]
        return next(n for n in range(1,cap+1) if n not in self.held[pool])

    def blocked(self,route,reason,**facts):
        key = (reason, str(facts))
        if self.last_block.get(route)!=key:
            self.event('RESOURCE_BLOCK',route=route,reason=reason,**facts)
            self.last_block[route]=key

    def offers(self,route,vehicles,rows,lead):
        """Compare physically feasible whole-order loads, using only disclosed orders."""
        rows=sorted(rows,key=lambda o:(o['ready'],o['id']))
        members={o['id']:o for o in rows}
        key=tuple(members)
        if self.trial_cache.get(route,(None,))[0]!=key:
            self.trial_cache[route]=(key,{})
        cache=self.trial_cache[route][1]
        results=[]
        for v in vehicles:
            truck=truck_for(v['id'])
            model=truck['type']
            if not econ_gate(rows,route,self.t,truck=truck,lead=lead):
                continue
            if model not in cache:
                ids,trial=pack_orders(rows,truck=truck)
                if ids:
                    units={h['id']:h for oid in ids for h in members[oid]['hus']}
                    try:
                        trial=sequence(trial,units)
                        ordered_check(trial,units,truck)
                    except Rejected:
                        ids,trial=[],[]
                cache[model]=ids,trial
            ids,trial=cache[model]
            if not ids or not econ_gate([members[i] for i in ids],route,self.t,truck=truck,lead=lead):
                continue
            first=members[ids[0]]
            # Protect the oldest serviceable ticket, then move more whole tickets.
            # Reuse equivalent committed supply before tendering a new vehicle.
            rank=(first['ready'],first['id'],-len(ids),v['status']=='MARKET',
                  QUOTES[route][model],v['status']!='YARD',
                  v['arrived'] if v['arrived'] is not None else self.t+RESP,
                  len(v['eligible']),v['cycle'],v['id'])
            results.append((rank,v,ids,trial))
        return sorted(results,key=lambda offer:offer[0])

    def vehicle_calls(self):
        covered=set()
        routes=sorted((r for r in ROUTES if self.ready[r]),key=self.rank)
        for route in routes:
            vehicles=[v for v in self.vehicles.values() if route in v['eligible']
                      and v['id'] not in covered and v['status'] in ('YARD','CALLED','MARKET')]
            if self.unlimited:
                # Compare one fresh offer per model. Only a confirmed booking creates a vehicle.
                serial = len(self.vehicles) + 1
                for slot in range(1, len(TRUCKS) + 1):
                    vid = f'SOC{DOCK_BY_ROUTE[route]}-{slot:02}-{serial:05}'
                    vehicles.append(dict(id=vid,home=route,eligible=[route],status='MARKET',
                                         cycle=0,arrived=None,trip_id=None,called=None))
            if not vehicles:
                continue
            ready=list(self.ready[route].values())
            offers=self.offers(route,vehicles,ready,RESP)
            if not offers:
                if self.t+RESP-min(o['ready'] for o in ready)>=HOURS*3600:
                    self.blocked(route,'NO_FEASIBLE_BOOKING_LOAD')
                continue
            _,v,candidate_ids,trial=offers[0]
            if v['status']!='MARKET':
                covered.add(v['id'])
                continue
            oldest = self.rank(route)[0][0]
            disclosed_count = len(self.ready[route])
            disclosed_hus = sum(len(o['hus']) for o in self.ready[route].values())
            if self.call_mode=='immediate':
                reason = 'IMMEDIATE'
            elif self.call_mode=='near_start' and disclosed_count>=NEAR_TICKETS:
                reason = 'NEAR_TICKET_COUNT'
            elif self.call_mode=='near_start' and disclosed_hus>=NEAR_HUS:
                reason = 'NEAR_HU_COUNT'
            elif self.call_mode=='near_start' and self.t-oldest>=NEAR_AGE:
                reason = 'NEAR_AGE_LIMIT'
            elif self.call_mode=='batch' and disclosed_count>=BATCH_TICKETS:
                reason = 'BATCH_COUNT'
            elif self.call_mode=='batch' and self.t-oldest>=BATCH_HOURS:
                reason = 'OLDEST_WAIT_LIMIT'
            elif self.end-self.t<=BATCH_HOURS:
                reason = 'CUTOFF_SOON'
            else:
                continue
            v.update(status='CALLED',cycle=v['cycle']+1,called=self.t,arrived=None,trip_id=None)
            if self.unlimited:
                self.vehicles[v['id']] = v
            self.event('CALLED',vehicle_id=v['id'],cycle=v['cycle'],demand_route=route,
                       eligible=v['eligible'],scheduled_arrival=self.t+RESP,call_mode=self.call_mode,
                       vehicle_type=truck_for(v['id'])['type'],offered_quote_cents=QUOTES[route][truck_for(v['id'])['type']],
                       booking_order_ids=candidate_ids,booking_placements=trial,call_reason=reason,observed_ready_count=disclosed_count,
                       observed_ready_hus=disclosed_hus,oldest_ready=oldest)
            self.push(self.t+RESP,'ARRIVE',v['id'])
            covered.add(v['id'])

    def rank(self,route):
        return (min((o['ready'],o['id']) for o in self.ready[route].values()),route)

    def visible(self,route,stage):
        actual = []
        forecast = []
        slots = stage
        for o in sorted(self.ready[route].values(),key=lambda x:(x['ready'],x['id'])):
            if len(o['hus']) <= slots:
                actual.append(o)
                slots -= len(o['hus'])
                if len(actual)==PUBLIC_LIMIT:
                    break
        if actual:
            for o in sorted(self.announced[route].values(),key=lambda x:(x['open'],x['id'])):
                # Never expose actual future readiness: use only the opening event and a fixed ETA.
                eta = o['open'] + 120
                if not self.t < eta or len(o['hus'])>slots or len(actual)+len(forecast)>=PUBLIC_LIMIT:
                    continue
                forecast.append({k:o[k] for k in ('id','route','pieces','kg','m3','open','revenue','hus')} | {'ready':eta})
                slots -= len(o['hus'])
        return actual,forecast

    def charge(self,vehicle,trip,cost_kind,from_t,to_t,cents):
        row=dict(vehicle_id=vehicle['id'],cycle=vehicle['cycle'],trip_id=trip or '',
                 component=cost_kind,start=from_t,end=to_t,amount_cents=cents)
        self.costs.append(row)
        self.event('COST_BOOKED',**row)

    def progress(self,status):
        now = time.monotonic()
        if status=='RUNNING' and now-self.last_progress<15:
            return
        self.last_progress=now
        payload=dict(status=status,t=self.t,horizon=self.end,decisions=self.decision_count,
                     accepted=self.alloc_count,departed=sum(s=='DEPARTED' for s in self.order_status.values()),
                     elapsed_seconds=round(now-self.start_wall,3),pid=os.getpid(),
                     intervention_count=self.interventions)
        tmp=self.out/'progress.tmp'
        write_json(tmp,payload)
        try:
            tmp.replace(self.out/'progress.json')
        except PermissionError:
            pass
        for w in self.writers.values():
            w.flush()

    def day_checkpoint(self):
        self.log('midnight',{'orders_by_state':dict(Counter(self.order_status.values())),
            'nondeparted':{r:sorted(self.ready[r]) for r in ROUTES},
            'vehicle_state':{k:dict(v) for k,v in self.vehicles.items()},
            'holds':self.held,'cost_cents_to_date':sum(c['amount_cents'] for c in self.costs)})

    def validate_layout(self,orders,placements,truck):
        units = {h['id']:h for o in orders for h in o['hus']}
        if set(units) != {str(p['cargo_id']) for p in placements} or len(units)!=len(placements):
            raise ValueError('WHOLE_ORDER_HU_SET_MISMATCH')
        if sum(o['kg'] for o in orders)>truck["max_kg"]+1e-6 or sum(o['m3'] for o in orders)>truck["max_m3"]+1e-6:
            raise ValueError('DECLARED_VEHICLE_CAPACITY_EXCEEDED')
        boxes = []
        for p in placements:
            h=units[p['cargo_id']]
            pos=[float(p[k]) for k in ('x','y','z')]
            dim=[float(p[k]) for k in ('dim_x','dim_y','dim_z')]
            if not all(math.isfinite(x) for x in pos+dim):
                raise ValueError('NONFINITE_PLACEMENT')
            # Both native ports use centimetres, with the same HU and inner geometry.
            if max(abs(a-b) for a,b in zip(sorted(dim),sorted(100*h[k] for k in ('l','w','h'))))>.051:
                raise ValueError(f'HU_DIMENSION_CHANGED: {h["id"]} {dim} {[100*h[k] for k in ("l","w","h")]}')
            if any(a<-.051 or a+b>limit+.051 for a,b,limit in zip(pos,dim,(truck[k] for k in ("length_cm","width_cm","height_cm")))):
                raise ValueError('PLACEMENT_OUT_OF_BOUNDS')
            maximum=[a+b for a,b in zip(pos,dim)]
            for old_pos,old_max in boxes:
                if all(min(a,b)-max(c,d)>.051 for a,b,c,d in zip(maximum,old_max,pos,old_pos)):
                    raise ValueError('OVERLAPPING_HUS')
            boxes.append((pos,maximum))
        envelope=sum(math.prod([p[k] for k in ('dim_x','dim_y','dim_z')]) for p in placements)/1e6
        if envelope>truck["max_m3"]+1e-5:
            raise ValueError('HU_ENVELOPE_VOLUME_CAPACITY_EXCEEDED')
        return envelope

    def accept(self,v,decision,route,ids,placements,estimate):
        free=self.free(route)
        orders=[self.ready[route][i] for i in ids]
        truck=truck_for(v["id"])
        envelope=self.validate_layout(orders,placements,truck)
        count=len(placements)
        assert all(free[k]>0 for k in ('fork','crew','dock')) and free['staging']>=1
        self.alloc_count+=1
        tid=f'T{self.alloc_count:05}'
        start=self.t
        expected_load_end=start+FEED_SEC+count*HU_SEC
        planned_depart=expected_load_end+CLOSE_SEC
        assert planned_depart <= self.end, 'START_CANNOT_DEPART_BY_COMMON_SERVICE_DEADLINE'
        trip=dict(trip_id=tid,decision_id=decision,route=route,vehicle_id=v['id'],cycle=v['cycle'],
                  called=v['called'],arrived=v['arrived'],start=start,load_end=None,depart=None,
                  return_due=None,orders_json=json.dumps(ids,ensure_ascii=False),
                  hu_count=count,pieces=sum(o['pieces'] for o in orders),
                  kg=sum(o['kg'] for o in orders),m3=sum(o['m3'] for o in orders),
                  hu_envelope_m3=envelope,vehicle_type=truck["type"],locked_quote_cents=QUOTES[route][truck["type"]],
                  planned_load_end=expected_load_end,planned_depart=planned_depart,
                  predicted_total_yuan=estimate,status='LOADING',placed=0)
        self.trips[tid]=trip
        v.update(status='LOADING',trip_id=tid)
        for o in orders:
            self.order_status[o['id']]='LOADING'
            self.order_trip[o['id']]=tid
            del self.ready[route][o['id']]
        for pool in ('fork','crew','dock','staging'):
            requested = min(4, count, free['staging']) if pool=='staging' else 2 if pool=='fork' else 1
            for index in range(requested):
                if pool=='fork':
                    unit=dock_pair(route)[index]
                elif pool=='dock':
                    unit=DOCK_BY_ROUTE[route]
                else:
                    unit=self.next_unit(pool)
                assert unit not in self.held[pool]
                self.held[pool][unit]=tid
                self.event('RESOURCE_ACQUIRED',trip_id=tid,pool=pool,unit=unit)
        self.event('START_LOADING',trip_id=tid,decision_id=decision,vehicle_id=v['id'],cycle=v['cycle'],
                   route=route,order_ids=ids,hu_count=count,locked_quote_cents=trip['locked_quote_cents'])
        self.charge(v,tid,'VEHICLE_WAIT',v['arrived'],start,wait_fee(v['arrived'],start))
        hu_owners={h['id']:(o['id'],h) for o in orders for h in o['hus']}
        placed = sorted(placements,key=lambda p:(p.get('load_seq',0),p['cargo_id'])) if all('load_seq' in p for p in placements) else placements
        for seq,p in enumerate(placed,1):
            oid,h=hu_owners[p['cargo_id']]
            self.push(start+FEED_SEC+seq*HU_SEC,'PLACE',(tid,oid,h,p,seq))
        self.push(expected_load_end,'LOAD_END',tid)
        self.push(planned_depart,'DEPART',tid)
        return tid

    def release(self,tid,pools):
        for pool in pools:
            for unit,owner in list(self.held[pool].items()):
                if owner==tid:
                    del self.held[pool][unit]
                    self.event('RESOURCE_RELEASED',trip_id=tid,pool=pool,unit=unit)

    def process(self,kind,identity):
        if kind in ('OPEN','READY'):
            o=self.pool[identity]
            route=o['route']
            if kind=='OPEN':
                self.announced[route][identity]=o
                self.event('ORDER_OPEN',order_id=identity,route=route,forecast_at=o['open']+120)
            else:
                assert self.order_status[identity]=='NOT_READY'
                self.announced[route].pop(identity)
                self.ready[route][identity]=o
                self.arrival_history[route].append(self.t)
                self.order_status[identity]='READY'
                self.event('ORDER_READY',order_id=identity,route=route,pieces=o['pieces'])
        elif kind=='ARRIVE':
            v=self.vehicles[identity]
            assert v['status']=='CALLED'
            v.update(status='YARD',arrived=self.t)
            self.event('VEHICLE_ARRIVED',vehicle_id=identity,cycle=v['cycle'],eligible=v['eligible'])
        elif kind=='RETURN':
            v=self.vehicles[identity]
            tid=v['trip_id']
            assert v['status']=='IN_TRANSIT' and self.trips[tid]['return_due']==self.t
            v.update(status='MARKET',trip_id=None,arrived=None)
            self.event('VEHICLE_RETURN',vehicle_id=identity,cycle=v['cycle'],trip_id=tid)
        elif kind=='PLACE':
            tid,oid,h,p,seq=identity
            trip=self.trips[tid]
            assert trip['status']=='LOADING' and self.order_status[oid]=='LOADING'
            trip['placed']+=1
            cells=sorted(cell for cell,owner in self.held['staging'].items() if owner==tid)
            self.event('CARGO_PLACED',stage_cell=cells[(seq-1)%len(cells)],trip_id=tid,vehicle_id=trip['vehicle_id'],order_id=oid,
                       hu_id=h['id'],pieces=h['pieces'],kg=h['kg'],seq=seq,placement=p,
                       feeder_id=dock_pair(trip['route'])[0], loader_id=dock_pair(trip['route'])[1],
                       feed_start=self.t-HU_SEC-FEED_SEC, handoff=self.t-HU_SEC)
        elif kind=='LOAD_END':
            trip=self.trips[identity]
            assert trip['placed']==trip['hu_count']
            trip.update(load_end=self.t,status='LOADED')
            self.release(identity,('fork','crew'))
            self.event('LOADING_COMPLETED',trip_id=identity,vehicle_id=trip['vehicle_id'])
        elif kind=='DEPART':
            trip=self.trips[identity]
            v=self.vehicles[trip['vehicle_id']]
            assert trip['status']=='LOADED' and trip['placed']==trip['hu_count'] and v['trip_id']==identity
            due = None if self.unlimited else self.t + TURN
            trip.update(depart=self.t,return_due=due,status='DEPARTED')
            for oid in json.loads(trip['orders_json']):
                self.order_status[oid]='DEPARTED'
            self.release(identity,('dock','staging'))
            self.event('DISPATCH',trip_id=identity,vehicle_id=v['id'],cycle=v['cycle'],route=trip['route'],
                       order_ids=json.loads(trip['orders_json']),return_due=due)
            self.charge(v,identity,'TRANSPORT',self.t,self.t,trip['locked_quote_cents'])
            v['status']='DISPATCHED' if self.unlimited else 'IN_TRANSIT'
            if due is not None:
                self.push(due,'RETURN',v['id'])
        elif kind=='NATIVE_REVIEW':
            route,token=identity
            if self.reviews.get(route)==token:
                self.now_triggers.add(route)
                del self.reviews[route]

    def public_context(self,route,v,actual):
        oldest = self.rank(route)[0][0]
        observed = self.arrival_history[route]
        queue = dict(ready_count=len(self.ready[route]),visible_ready_count=len(actual),
                     beyond_window_count=len(self.ready[route])-len(actual),
                     oldest_ready=oldest,oldest_wait_seconds=self.t-oldest,
                     arrivals_24h=len(observed)-bisect_right(observed,self.t-DAY),
                     arrivals_48h=len(observed)-bisect_right(observed,self.t-2*DAY))
        eligible=[x for x in self.vehicles.values() if route in x['eligible']]
        counts=Counter(x['status'] for x in eligible)
        arrivals=[x['called']+RESP for x in eligible if x['status']=='CALLED']
        returns=[self.trips[x['trip_id']]['return_due'] for x in eligible if x['status']=='IN_TRANSIT']
        supply=dict(eligible_total=len(eligible),available_yard=counts['YARD'],market=counts['MARKET'],
                    called=counts['CALLED'],loading=counts['LOADING'],in_transit=counts['IN_TRANSIT'],
                    fair_vehicle_share=sum(1/len(x['eligible']) for x in eligible),
                    next_confirmed_return=min(returns,default=None),next_confirmed_arrival=min(arrivals,default=None),
                    eligible_backlogged_routes=sorted((r for r in v['eligible'] if self.ready[r]),key=self.rank),
                    return_seconds=TURN,response_seconds=RESP)
        if self.unlimited:
            supply.update(unlimited_social=True,eligible_total=None,market=None,fair_vehicle_share=None,
                          return_seconds=None,dispatched=counts['DISPATCHED'])
        return queue,supply

    def timed_call(self,method,obs,decision,kind):
        wall=time.perf_counter_ns(); cpu=time.process_time_ns()
        try:
            return method(obs)
        finally:
            self.log('performance',dict(decision_id=decision,call_kind=kind,
                     wall_ns=time.perf_counter_ns()-wall,process_cpu_ns=time.process_time_ns()-cpu,
                     ready_count=len(obs['ready']),forecast_count=len(obs['forecasts'])))

    def decide_route(self,route):
        free=self.free(route)
        # The common service deadline applies to actual departure for both
        # native ports; work completed exactly on the boundary is eligible.
        available_load_seconds = self.end - self.t - CLOSE_SEC - FEED_SEC
        horizon_hus = max(0, available_load_seconds // HU_SEC)
        min_ready_hus = min(len(o['hus']) for o in self.ready[route].values())
        if horizon_hus < min_ready_hus:
            self.blocked(route,'HORIZON_REMAINING',max_hus=horizon_hus,
                         min_ready_hus=min_ready_hus,remaining_seconds=self.end-self.t)
            return False
        if min(free.values())<=0:
            self.blocked(route,'WAREHOUSE_RESOURCE_BUSY',free=free)
            return False
        available=[v for v in self.vehicles.values() if v['status']=='YARD' and route in v['eligible']]
        if not available:
            self.blocked(route,'NO_ELIGIBLE_ARRIVED_VEHICLE')
            return False
        actual,forecast=self.visible(route,min(free['staging'],horizon_hus))
        if not actual:
            self.blocked(route,'STAGING_NO_WHOLE_ORDER_FITS',slots=free['staging'])
            return False
        offers=self.offers(route,available,actual,0)
        if not offers:
            return False
        _,v,_,_=offers[0]
        truck=truck_for(v['id'])
        quote=QUOTES[route][truck['type']]
        # Compare only when public candidate set/resources change, at a native
        # review time, or when the shared clock reaches its half-hour heartbeat.
        actual_ids=[o['id'] for o in actual]
        forecast_ids=[o['id'] for o in forecast]
        queue,supply=self.public_context(route,v,actual)
        key=(v['id'],v['cycle'],tuple(actual_ids),tuple(forecast_ids),self.t//1800,
             tuple(free.items()),queue['ready_count'],queue['arrivals_24h'],queue['arrivals_48h'],
             tuple((k,tuple(val) if isinstance(val,list) else val) for k,val in supply.items()))
        if self.prior.get(route)==key and route not in self.now_triggers:
            return False
        self.now_triggers.discard(route)
        self.reviews.pop(route,None)
        self.last_block.pop(route,None)
        self.prior[route]=key
        contenders=[r for r in v['eligible'] if self.ready[r]]
        self.comp_id+=1
        comp=self.comp_id
        self.log('competition',dict(id=comp,vehicle_id=v['id'],cycle=v['cycle'],
                 considered_route=route,eligible_backlogged_routes=sorted(contenders,key=self.rank),
                 eligible_yard_vehicle_ids=sorted(w['id'] for w in available),available_resources=free,
                 queue=queue,supply=supply,event_cursor=self.event_cursor))
        obs=dict(now=self.t,end=self.end,route=route,ready=actual,forecasts=forecast,
                 vehicle=dict(id=v['id'],arrived=v['arrived'],profile=truck,kg=truck['max_kg'],m3=truck['max_m3'],quote_yuan=quote/100),
                 hu_seconds=HU_SEC,close_seconds=CLOSE_SEC+FEED_SEC,setup_seconds=FEED_SEC,resources=free,queue=queue,supply=supply)
        self.decision_count+=1
        local=f'D{self.decision_count:07}'
        ans=self.timed_call(self.policy.decide,obs,local,'NATURAL')
        raw_action=ans['action']
        self.log('native',dict(decision_id=local,native_id=ans['native_id'],action=raw_action,
                 input_ready_ids=actual_ids,input_forecasts=[(o['id'],o['ready']) for o in forecast],
                 native_evidence=ans.get('native_evidence')))
        original=ans
        intervened=False
        alternative=ans.get('immediate_alternative_order_ids') or []
        if self.strategy=='COST_IMMEDIATE' and raw_action=='WAIT' and alternative:
            second=self.timed_call(self.policy.decide_immediate,obs,local,'IMMEDIATE_COUNTERFACTUAL')
            ok=second['action']=='START' and sorted(second['order_ids'])==sorted(alternative)
            self.log('native',dict(decision_id=local,intervention_probe=True,applied=ok,
                     native_id=second['native_id'],action=second['action'],native_evidence=second.get('native_evidence')))
            if ok:
                ans=second
                self.interventions+=1
                intervened=True
        action=ans['action']
        assert action in ('START','WAIT','NO_PLAN'),ans
        self.actions[action]+=1
        ids=list(ans.get('order_ids') or [])
        tid=''
        if action=='START':
            if not ids or len(set(ids))!=len(ids) or not set(ids)<=set(actual_ids):
                raise ValueError('START_INCLUDES_NONREADY_OR_UNKNOWN_ORDERS')
            ids,physical_plan=top_up(self,route,v,local,ids,ans['placements'],horizon_hus,FEED_SEC,HU_SEC,CLOSE_SEC)
            resolved=[self.ready[route][i] for i in ids]
            gate=econ_gate(resolved,route,self.t,truck=truck,wait_fee=wait_fee(v['arrived'],self.t))
            rule_results=None
            if gate:
                native_root = getattr(self.policy, 'native_root', None) or self.policy.root
                physical_plan, rule_results, layout = refine_front_layout(
                    resolved, physical_plan, v['id'], native_root, trip_key=local,truck=truck)
                if not layout['eligible']:
                    raise ValueError('装载顺序复核失败：'+local+' '+layout['reason'])
                if rule_results is None:
                    _,rule_results=certify_orders(resolved,physical_plan,v['id'],native_root,truck)
                physical_plan = [dict(pos, layout_version=layout['version']) for pos in physical_plan]
            self.log('financial',dict(decision_id=local,route=route,reason=gate or 'WAIT',quote_cents=quote,
                     ticket_freight_cents=sum(freight_cents(o) for o in resolved), wait_cents=wait_fee(v['arrived'],self.t),
                     oldest_ready=min(o['ready'] for o in resolved), selected=len(ids), rule_results=rule_results, placements=physical_plan if gate else []))
            if gate:
                tid=self.accept(v,local,route,ids,physical_plan,ans.get('predicted_total_yuan'))
                admission='ACCEPTED'
            else:
                self.actions['START']-=1
                self.actions['WAIT']+=1
                action='WAIT'; ids=[]; admission='FINANCIAL_REVIEW'
        else:
            admission='NO_ALLOCATION'
            review=ans.get('review_at')
            if review is not None and self.t<int(review)<self.end:
                token=(int(review),local)
                self.reviews[route]=token
                self.push(int(review),'NATIVE_REVIEW',(route,token))
        self.log('decisions',dict(decision_id=local,native_id=ans['native_id'],original_native_id=original['native_id'],
                  route=route,vehicle_id=v['id'],cycle=v['cycle'],competition_id=comp,
                  visible_ready_ids=actual_ids,forecast_ids=forecast_ids,action=action,original_action=raw_action,
                  order_ids=ids,admission=admission,trip_id=tid,predicted_total_yuan=ans.get('predicted_total_yuan'),
                  immediate_alternative_order_ids=alternative,immediate_alternative_cents=original.get('immediate_alternative_cents'),
                  wait_alternative_cents=original.get('wait_alternative_cents'),intervened=intervened))
        return bool(tid)

    def run(self):
        while self.queue:
            self.t=self.queue[0][0]
            kinds=set()
            self.now_triggers.clear()
            while self.queue and self.queue[0][0]==self.t:
                _,_,_,kind,identity=heapq.heappop(self.queue)
                kinds.add(kind)
                self.process(kind,identity)
            trigger=kinds.intersection({'CLOCK','ARRIVE','RETURN','LOAD_END','DEPART'}) or self.now_triggers
            if trigger and self.t<self.end:
                self.vehicle_calls()
                allocated=True
                while allocated:
                    allocated=False
                    routes=sorted((r for r in ROUTES if self.ready[r]),key=self.rank)
                    for route in routes:
                        if self.decide_route(route):
                            allocated=True
                            # First-ready order now changes, recompute arbitration priority.
                            break
                self.vehicle_calls()
                self.progress('RUNNING')
            if self.t%DAY==0:
                self.day_checkpoint()
        assert self.t==self.end
        for v in self.vehicles.values():
            if v['status']=='YARD':
                self.charge(v,None,'VEHICLE_WAIT_AT_CUTOFF',v['arrived'],self.end,wait_fee(v['arrived'],self.end))
        self.event('HORIZON_END',orders_by_state=dict(Counter(self.order_status.values())),
                   active_holds=self.held,vehicle_state={k:v['status'] for k,v in self.vehicles.items()})
        self.day_checkpoint()
        self.export()
        self.progress('COMPLETE')
        return dict(status='COMPLETE',horizon=self.end,pid=os.getpid(),orders=len(self.pool),
                    completed=sum(v=='DEPARTED' for v in self.order_status.values()),trips=len(self.trips),
                    decisions=self.decision_count,actions=dict(self.actions),interventions=self.interventions,
                    event_counts=dict(self.audit_counts),elapsed_seconds=round(time.monotonic()-self.start_wall,3))

    def export(self):
        rows=[]
        for oid,o in self.pool.items():
            trip=self.trips.get(self.order_trip.get(oid),{})
            rows.append({k:o[k] for k in ('id','route','pieces','kg','m3','open','ready')} |
                        dict(status=self.order_status[oid],trip_id=trip.get('trip_id'),
                             vehicle_id=trip.get('vehicle_id'),depart=trip.get('depart')))
        csv_table(self.out/'orders.csv',rows,['id','route','pieces','kg','m3','open','ready','status','trip_id','vehicle_id','depart'])
        csv_table(self.out/'trips.csv',self.trips.values(),['trip_id','decision_id','route','vehicle_id','cycle','called','arrived',
                  'start','load_end','depart','return_due','orders_json','hu_count','pieces','kg','m3','hu_envelope_m3',
                  'vehicle_type','locked_quote_cents','planned_load_end','planned_depart','predicted_total_yuan','status','placed'])
        csv_table(self.out/'costs.csv',self.costs,['vehicle_id','cycle','trip_id','component','start','end','amount_cents'])
        write_json(self.out/'terminal_vehicles.json',self.vehicles)

    def close(self):
        for w in self.writers.values():
            w.close()


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--orders',type=Path,required=True)
    p.add_argument('--native-root',type=Path,required=True)
    p.add_argument('--call-mode',choices=('immediate','batch','near_start'),default='immediate')
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--strategy',choices=('S1','COST','COST_IMMEDIATE'),required=True)
    p.add_argument('--scenario',choices=FLEET,required=True)
    args=p.parse_args()
    if args.scenario == UNLIMITED and args.strategy != 'S1':
        p.error('社会运力不限量适用于四方向经营调度')
    out=args.out.resolve()
    out.mkdir(parents=True,exist_ok=False)
    module='s1_policy' if args.strategy=='S1' else 'cost_policy'
    native=Path(args.native_root).resolve()
    config=dict(engine_sha256=file_hash(__file__),order_sha256=file_hash(args.orders),native_root=str(native),
                strategy=args.strategy,scenario=args.scenario,vehicles_per_home=FLEET[args.scenario],
                strategy_family='optimized',strategy_identity=('S1_BATCH_V2' if args.strategy=='S1' else 'COST_V2_ROLLING_BATCH_V2'),
                batch_pack_sha256=file_hash(Path(__file__).with_name('batch_pack.py')),
                public_order_limit=PUBLIC_LIMIT,call_mode=args.call_mode,booking_geometry='whole-order-trial-v2',
                batch_min_orders=BATCH_TICKETS,batch_max_wait_seconds=BATCH_HOURS,
                near_start_min_orders=NEAR_TICKETS,near_start_min_hus=NEAR_HUS,near_start_age_seconds=NEAR_AGE,
                performance_unit='wall_ns and process_cpu_ns; in-process Python strategy and C extensions',
                horizon_seconds=END,service_deadline_seconds=END,service_semantics='Common inclusive actual departure deadline. New whole-order windows use floor((deadline-now-departure_seconds-feed_seconds)/loading_seconds_per_hu) and the available staging slots.',route_ring=ROUTES,return_seconds=None if args.scenario==UNLIMITED else TURN,response_seconds=RESP,
                day_shift='07:00-19:00',forklifts_day_night=[8,8],forklifts_per_dock=2,feed_seconds=FEED_SEC,resource_profile='four-dock-relay-v1',crew_day_night=[4,2],docks=len(DOCK_BY_ROUTE),dock_by_route=DOCK_BY_ROUTE,
                staging_hu=STAGING,loading_seconds_per_hu=HU_SEC,departure_seconds=CLOSE_SEC,
                tariff=market_terms(),truck_specs=TRUCKS, economic_gate=GATE_MODE, minimum_contribution_cents=MARGIN, target_fill=TARGET, oldest_service_hours=HOURS, free_seconds=FREE,wait_cents_per_hour=RATE,
                public_forecast='open + 120s. Expired ETAs omitted; actuals visible only at arrival.',
                public_window='First up to 52 whole orders which together fit currently free shared staging slots and the number of HUs that can depart by the common service deadline. Actuals first, then announced forecasts.',
                review='5-minute coalesced order notifications; also arrived vehicles, releases, returns, native review, 30-minute heartbeat including 21:00 and midnight',
                shop='Continuous non-preemptive shifts; single dock per loading; staging held until actual departure.',
                call_policy='One potential independent tender per backlogged direction; yard and inbound cover may serve any eligible direction. No route-specific lease until START.',
                allocation='Earliest ready order time, order ID, route. Oldest feasible ticket, whole-ticket count, committed supply, market quote, arrival and stable vehicle identity.',
                transport_accounting='Charge locked quote on actual departure; still-loading quotes are disclosed as commitments separately.',
                simulation_assumptions=True)
    world=None
    if args.scenario == UNLIMITED:
        config['call_policy'] = 'Four continuously available model offers per route. Each accepted booking hires a distinct truck for one outbound trip.'
    try:
        policy_module=importlib.import_module(module)
        config['policy_sha256']=file_hash(policy_module.__file__)
        config.update(dispatch_rule=GATE_MODE, layout_version=LAYOUT_VERSION, trip_hu_search_limit=80, reserved_transfer_bays_per_trip=4,
                      execution_decisions='Native START orders plus certified same-route ready top-ups',
                      public_window='Native rule sees original up-to-52 window; top-up sees actual same-route ready tickets at START',
                      service_semantics='Whole-ticket top-up is bounded by shipment horizon and base-ticket 24h/48h crossings',
                      shop='Continuous paired feeder/loader at each dock, reusable transfer bays held through departure.')
        write_json(out/'config.json',config)
        scratch=out/'scratch'
        scratch.mkdir()
        policy=policy_module.Policy(native,scratch)
        orders=json.loads(args.orders.read_text('utf-8-sig'))
        world=World(orders,policy,args.scenario,args.strategy,out,call_mode=args.call_mode)
        write_json(out/'run_status.json',dict(status='RUNNING',pid=os.getpid()))
        result=world.run()
        write_json(out/'run_status.json',result)
        print(json.dumps(result,ensure_ascii=False))
    except BaseException as exc:
        if world is not None:
            world.export()
            world.progress('FAILED')
        write_json(out/'run_status.json',dict(status='FAILED',error=str(exc),traceback=traceback.format_exc(),
                   simulation_second=world.t if world else None))
        raise
    finally:
        if world is not None:
            world.close()


if __name__=='__main__':
    main()



