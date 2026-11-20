"""Deterministic on-demand simulation over frozen handling units (metres/kg)."""
from collections import defaultdict
from datetime import datetime, timezone
from heapq import heappop, heappush
from itertools import count

from cost_social_fleet import bundle, TZ
from dynamic_booking import STEPS

DIMENSIONS = {'V1':(6.8,2.45,2.6),'V2':(9.6,2.45,2.7),'V3':(13.75,2.45,2.8),'V4':(17.5,2.45,2.8)}
SITE = {'docks':[1,7],'forklift_max_kg':2000,'staging_slots':2,'yard_slots':2,'shared_feeders':1,
        'shared_handlers':1,'feed_seconds_per_hu':15,'load_seconds_per_hu':30,'secure_seconds':60,
        'consolidation_review_seconds':14400,'geometry':'UPRIGHT_FLOOR_ONLY','mode':'SIMULATION'}


def iso(epoch):
    return datetime.fromtimestamp(epoch,timezone.utc).astimezone(TZ).isoformat()


def fit(orders, vehicle):
    length,width,height = DIMENSIONS[vehicle['id']]
    units = [(row['id'],unit) for row in orders for unit in row['hus']]
    if sum(unit['kg'] for _,unit in units)>vehicle['max_weight_kg']:
        return None
    depth = across = band = 0
    places = []
    for order,unit in sorted(units,key=lambda pair:(-pair[1]['l'],-pair[1]['w'],pair[1]['id'])):
        if across+unit['w']>width:
            depth,across,band = depth+band,0,0
        if min(unit[k] for k in ('l','w','h','kg'))<=0 or unit['h']>height or unit['w']>width or depth+unit['l']>length:
            return None
        places.append(dict(order_id=order,unit_id=unit['id'],xyz_m=[depth,across,0],size_m=[unit[k] for k in ('l','w','h')],kg=unit['kg'],pieces=unit['pieces']))
        across += unit['w']; band=max(band,unit['l'])
    return places


def simulate(ledger, task, rows, origin, cutoff, end, *, site):
    if site != SITE:
        raise ValueError('本版本仅验证双月台测试配置；不可用其他仓库配置冒名运行')
    catalog=bundle()['catalog']['vehicles']; queue=[]; serial=count(); pending=defaultdict(list); occupied=defaultdict(list); held={}; trips={}; decisions=[]; rejected={}
    def push(at,kind,data):
        heappush(queue,(at,next(serial),kind,data))
    for row in rows:
        push(origin+row['ready'],'INTAKE',row)
    def windows(dock, now, size, appointment):
        feed=SITE['feed_seconds_per_hu']; load=SITE['load_seconds_per_hu']; loader='FL-'+('02' if dock==1 else '03')
        start=max(appointment,now+feed)
        while True:
            finish=start+size*load; depart=finish+SITE['secure_seconds']
            spans=[('DOCK-'+str(dock),start,depart),('HANDLER',finish,depart)]
            for index in range(size):
                pickup=start+index*load
                spans.extend([('FL-01',pickup-feed,pickup),('STAGE-'+str(dock),pickup-feed,pickup),
                              (loader,pickup,pickup+load)])
            shift=max((stop-begin for res,begin,until in spans for booked,stop in occupied[res]
                       if booked<until and begin<stop),default=0)
            if not shift:return start,finish,depart,spans
            start+=shift
    while queue:
        at,_,kind,data=heappop(queue)
        if at>end:break
        if kind=='STEP':
            trip,step,spans=data
            ledger.advance(task,trip,step,iso(at),[[resource,iso(start),iso(stop)] for resource,start,stop in spans]);continue
        if kind=='INTAKE':
            lane=data['route']
            if data['hu_rule']!='ACCEPTED' or any(unit['kg']>SITE['forklift_max_kg'] for unit in data['hus']):
                rejected[data['id']]=data['hu_rule'] if data['hu_rule']!='ACCEPTED' else 'FORKLIFT_OVER_LIMIT';continue
            pending[lane].append(data)
        else:lane=data
        while eligible:=sorted((row for row in pending[lane] if origin+row['ready']<=at),key=lambda row:(row['ready'],row['id'])):
            batch=[]
            for row in eligible:
                if fit(batch+[row],catalog[-1]) is None:break
                batch.append(row)
            if not batch:
                rejected[eligible[0]['id']]='NO_FEASIBLE_FLOOR_LAYOUT';pending[lane].remove(eligible[0]);continue
            options=[]; checks={}; deadline=origin+batch[0]['ready']+48*3600
            for vehicle in catalog:
                places=fit(batch,vehicle);checks[vehicle['id']]=bool(places)
                if not places:continue
                for dock in SITE['docks']:
                    early=at+1800; start,finish,depart,spans=windows(dock,at,len(places),early)
                    for appointment in sorted({early,start}):
                        if appointment<start:
                            yard=next((f'YARD-{slot}' for slot in range(SITE['yard_slots']) if not any(begin<start and appointment<stop for begin,stop in occupied[f'YARD-{slot}'])),None)
                            if yard is None:continue
                        wait=max(0,start-appointment-1800);quote=round(vehicle['freight']*100);cost=quote+round(wait*12000/3600)
                        delays=[max(0,depart-origin-row['ready']-172800) for row in batch]
                        candidate=(sum(delay>0 for delay in delays),sum(delays),cost,depart,start-appointment,vehicle['id'],dock)
                        itinerary=spans+([(yard,appointment,start)] if appointment<start else [])
                        options.append((candidate,appointment,start,finish,depart,itinerary,places,quote))
            best,appointment,start,finish,depart,spans,places,quote=min(options,key=lambda item:item[0]); selected,dock=best[-2:]
            next_review=min(origin+batch[0]['ready']+SITE['consolidation_review_seconds'],deadline-(depart-at))
            wait=next_review>at and len(batch)==len(eligible) and len(places)<8 and depart+(next_review-at)<=end
            decision=dict(at=iso(at),lane=lane,orders=[row['id'] for row in batch],geometry_checks=checks,
                          candidates=[dict(vehicle=option[0][-2],dock=option[0][-1],appointment=iso(option[1]),late=option[0][0],delay_seconds=option[0][1],cost_cents=option[0][2]) for option in options],
                          wait_review=iso(next_review) if next_review>at else None,action='WAIT' if wait else 'BOOK')
            decisions.append(decision)
            if wait:
                if held.get(lane)!=next_review:push(next_review,'REVIEW',lane);held[lane]=next_review
                break
            req=dict(lane=lane,vehicle_type=selected,requested_at=iso(at),appointment=iso(appointment),quote_cents=quote,
                     order_units={row['id']:[unit['id'] for unit in row['hus']] for row in batch},windows=[[res,iso(begin),iso(stop)] for res,begin,stop in spans])
            trip=ledger.reserve(task,str(len(trips)+1),req);decision['trip']=trip
            for res,begin,stop in spans:occupied[res].append((begin,stop))
            for row in batch:pending[lane].remove(row)
            trips[trip]=dict(request=req,placements=places,dock=dock,projected_departure=iso(depart))
            recorded=set()
            for step,moment in zip(STEPS[1:],(at,appointment,start,start,finish,depart)):
                completed=[span for span in spans if span[2]<=moment and span not in recorded]
                recorded.update(completed);push(moment,'STEP',(trip,step,completed))
    def reconcile(moment):
        departure={order:when for order,when in ledger.db.execute("SELECT o.order_id,e.at FROM ownership o JOIN event e USING(task,trip) WHERE o.task=? AND e.name='DEPARTED' AND e.at<=?",(task,moment))}
        return {row['id']:('ON_TIME' if departure[row['id']]<=origin+row['ready']+172800 else 'LATE') if row['id'] in departure else rejected.get(row['id'],'PENDING') for row in rows if origin+row['ready']<=moment}
    return dict(site=dict(site),decisions=decisions,trips=trips,cutoff=reconcile(cutoff),terminal=reconcile(end))
