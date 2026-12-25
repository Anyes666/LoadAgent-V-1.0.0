"""Isolated scalar-capacity FIFO baseline. No LoadAgent imports, 3D, network or LLM.
All quantities use Decimal; integer-second virtual clock. Output is simulation-only.
"""
from __future__ import annotations
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_CEILING
import heapq
import json

VERSION='S01_FIFO_CAPACITY_V1'
SECOND_VERSION='S01_OLDEST_ANCHORED_DOMINANT_FILL_V1'
D=Decimal

def decimal(value):
    if value is None or value=='':return None
    x=D(str(value))
    if not x.is_finite():raise ValueError('nonfinite quantity')
    return x

def stamp(value):
    t=datetime.fromisoformat(value)
    if t.tzinfo is None:raise ValueError('timezone required')
    return t

def iso(t):return t.isoformat()

def serial(x):
    if isinstance(x,D):return str(x)
    if isinstance(x,datetime):return iso(x)
    if isinstance(x,dict):return {k:serial(v) for k,v in x.items()}
    if isinstance(x,(list,tuple)):return [serial(v) for v in x]
    return x

def validate(config,rows):
    if config.get('simulation_allowed') is not True:raise ValueError('simulation not approved')
    if config.get('physical_execution_allowed') or config.get('deployment_allowed'):raise ValueError('physical/deployment prohibited')
    if config['economics']['real_dispatch_allowed']:raise ValueError('real dispatch prohibited')
    if config['technical_policy']['split_allowed']:raise ValueError('split unsupported')
    if config['fleet']['return_and_reuse'] or config['fleet']['automatic_addition']:raise ValueError('finite fleet required')
    if not all(x['approved'] for x in config['approvals']):raise ValueError('scope approvals missing')
    start=stamp(config['clock']['start']);stop=stamp(config['clock']['stop'])
    if start>=stop:raise ValueError('invalid window')
    if config['technical_policy']['timer_minutes']<=0:raise ValueError('invalid timer')
    if config['operation']['workcells']<1:raise ValueError('invalid workcells')
    for key in ['payload_kg','volume_m3']:
        if decimal(config['fleet'][key])<=0:raise ValueError('invalid capacity')
    for key in ['setup_min','confirmation_min']:
        if decimal(config['operation'][key])<0:raise ValueError('negative service')
    for key in ['weight_rate_kg_min','volume_rate_m3_min','duration_multiplier']:
        if decimal(config['operation'][key])<=0:raise ValueError('invalid service rate')
    if not 0<decimal(config['technical_policy']['utilization_threshold'])<=1:raise ValueError('invalid utilization')
    if config['technical_policy']['max_wait_hours']<0:raise ValueError('negative waiting')
    if len({x['order_id'] for x in rows})!=len(rows):raise ValueError('duplicate order ID')
    if sum(w['count'] for w in config['fleet']['arrival_waves'])!=config['fleet']['count']:raise ValueError('wave count mismatch')
    for w in config['fleet']['arrival_waves']:
        if w['count']<0 or int(w['count'])!=w['count']:raise ValueError('bad wave count')
        if not start<=stamp(w['at'])<stop:raise ValueError('wave outside observation')
    for r in rows:
        if not start<=stamp(r['arrival_at'])<stamp(config['clock']['new_input_end_exclusive']):raise ValueError('input outside window')
        if stamp(r['deadline_at'])!=stamp(r['arrival_at'])+timedelta(hours=config['clock']['deadline_hours']):raise ValueError('deadline mismatch')
        if r['candidate']:
            for key in ['quantity','weight_kg','volume_m3']:
                val=decimal(r[key])
                if val is None or val<=0:raise ValueError('invalid candidate quantity')
            if decimal(r['quantity'])!=decimal(r['quantity']).to_integral_value():raise ValueError('fractional count')
            if not r['destination_id']:raise ValueError('missing destination')

def simulate(config,rows,strategy=VERSION):
    if strategy not in (VERSION, SECOND_VERSION):raise ValueError('unknown strategy')
    validate(config,rows)
    config=deepcopy(config)
    start=stamp(config['clock']['start']);stop=stamp(config['clock']['stop'])
    capw=decimal(config['fleet']['payload_kg']);capv=decimal(config['fleet']['volume_m3'])
    threshold=decimal(config['technical_policy']['utilization_threshold'])
    wait_seconds=int(config['technical_policy']['max_wait_hours']*3600)
    orders={}
    for x in sorted(rows,key=lambda r:r['order_id']):
        r=dict(x)
        for k in ['quantity','weight_kg','volume_m3']:r[k]=decimal(r.get(k))
        r.update(state='NOT_ARRIVED',arrival_at=stamp(r['arrival_at']),deadline_at=stamp(r['deadline_at']),
                 task_id=None,reserved_at=None,loading_at=None,departed_at=None,overdue=False,exception_reason=None)
        orders[r['order_id']]=r
    vehicles={};tasks={};events=[];checkpoints=[];queue=[];workcells={f'CELL-{i:02d}':None for i in range(1,config['operation']['workcells']+1)}
    heap=[];event_no=0
    priorities={'COMPLETE':0,'ORDER_ARRIVAL':1,'VEHICLE_ARRIVAL':2,'DEADLINE':3,'TIMER':4,'STOP':9}
    def schedule(t,kind,key=''):
        nonlocal event_no
        if t<=stop:
            event_no+=1;heapq.heappush(heap,(t,priorities[kind],kind,str(key),event_no))
    def log(t,kind,entity='',**payload):
        events.append({'seq':len(events)+1,'at':iso(t),'kind':kind,'entity_id':entity,'payload':serial(payload)})
    def transition(t,order,new,**fields):
        old=order['state'];order['state']=new;order.update(fields)
        log(t,'ORDER_STATE',order['order_id'],previous=old,state=new,**fields)
    for r in orders.values():
        schedule(r['arrival_at'],'ORDER_ARRIVAL',r['order_id'])
        if r['candidate']:schedule(r['deadline_at']+timedelta(seconds=1),'DEADLINE',r['order_id'])
    number=0
    for wave in config['fleet']['arrival_waves']:
        for _ in range(wave['count']):
            number+=1;vid=f'SIM-V{number:03d}';t=stamp(wave['at'])+timedelta(minutes=config['fleet']['jitter_minutes'])
            if not start<=t<stop:raise ValueError('jitter outside observation')
            vehicles[vid]={'vehicle_id':vid,'arrival_at':t,'state':'NOT_ARRIVED','task_id':None,'reserved_at':None,'loading_at':None,'departed_at':None}
            schedule(t,'VEHICLE_ARRIVAL',vid)
    t=start
    while t<=stop:schedule(t,'TIMER');t+=timedelta(minutes=config['technical_policy']['timer_minutes'])
    schedule(stop,'STOP')
    def totals(group):
        return {k:sum((x[k] for x in group if x[k] is not None),D(0)) for k in ['quantity','weight_kg','volume_m3']}
    original=totals(list(orders.values()))
    def checkpoint(now):
        state_count=Counter(r['state'] for r in orders.values())
        vehicle_count=Counter(r['state'] for r in vehicles.values())
        assert sum(state_count.values())==len(orders)
        assert sum(vehicle_count.values())==len(vehicles)
        active=[tid for tid in workcells.values() if tid]
        assert len(active)==len(set(active))<=len(workcells)
        assert len(queue)==len(set(queue))
        for tid in active:assert tasks[tid]['state']=='LOADING'
        for tid in queue:assert tasks[tid]['state']=='RESERVED'
        for row in orders.values():
            if row['state']!='NOT_ARRIVED':assert row['arrival_at']<=now
        checkpoints.append({'at':iso(now),'last_seq':len(events),'order_states':dict(state_count),'vehicle_states':dict(vehicle_count),'active_workcells':len(active),'queued_tasks':len(queue)})
    def commit(now):
        available=sorted(k for k,v in vehicles.items() if v['state']=='AVAILABLE')
        while available:
            groups=defaultdict(list)
            for order in orders.values():
                if order['state']=='WAITING':groups[order['destination_id']].append(order)
            options=[]
            for dest,group in groups.items():
                group.sort(key=lambda r:(r['arrival_at'],r['order_id']))
                chosen=[];w=D(0);v=D(0)
                if strategy==VERSION:
                    for r in group:
                        if w+r['weight_kg']>capw or v+r['volume_m3']>capv:break
                        chosen.append(r);w+=r['weight_kg'];v+=r['volume_m3']
                else:
                    # Protect oldest cargo from starvation, then greedily fill scalar budgets.
                    anchor=group[0]
                    chosen=[anchor];w=anchor['weight_kg'];v=anchor['volume_m3']
                    rest=sorted(group[1:],key=lambda r:(
                        -max(r['weight_kg']/capw,r['volume_m3']/capv),
                        r['deadline_at'],r['arrival_at'],r['order_id']))
                    for r in rest:
                        if w+r['weight_kg']>capw or v+r['volume_m3']>capv:continue
                        chosen.append(r);w+=r['weight_kg'];v+=r['volume_m3']
                if not chosen:continue
                utilization=max(w/capw,v/capv)
                age=int((now-chosen[0]['arrival_at']).total_seconds())
                if utilization>=threshold or age>=wait_seconds:
                    options.append((chosen[0]['arrival_at'],dest,chosen,w,v,utilization,age))
            if not options:break
            _,dest,chosen,w,v,utilization,age=min(options,key=lambda x:(x[0],x[1]))
            vid=available.pop(0);tid=f'TASK-{len(tasks)+1:04d}'
            task={'task_id':tid,'vehicle_id':vid,'destination_id':dest,'order_ids':[r['order_id'] for r in chosen],
                  'quantity':sum((r['quantity'] for r in chosen),D(0)),'weight_kg':w,'volume_m3':v,
                  'weight_utilization':w/capw,'volume_utilization':v/capv,'committed_at':now,
                  'earliest_deadline':min(r['deadline_at'] for r in chosen),'loading_at':None,'departed_at':None,
                  'scheduled_departure_at':None,'workcell_id':None,'duration_seconds':None,'state':'RESERVED',
                  'trigger':('UTILIZATION' if utilization>=threshold else 'WAIT_AGE'),
                  'economic_approval':'NOT_EVALUATED','geometry_status':'NOT_EVALUATED','physical_execution':False}
            tasks[tid]=task;queue.append(tid)
            vehicles[vid].update(state='RESERVED',task_id=tid,reserved_at=now)
            log(now,'TASK_COMMITTED',tid,**{k:task[k] for k in ['vehicle_id','destination_id','order_ids','weight_kg','volume_m3','quantity','trigger','economic_approval','geometry_status']})
            log(now,'VEHICLE_STATE',vid,previous='AVAILABLE',state='RESERVED',task_id=tid)
            for r in chosen:
                assert r['state']=='WAITING' and r['task_id'] is None
                transition(now,r,'RESERVED',task_id=tid,reserved_at=now)
    def begin_work(now):
        for cell in sorted(workcells):
            if workcells[cell] is not None or not queue:continue
            tid=min(queue,key=lambda k:(tasks[k]['earliest_deadline'],tasks[k]['committed_at'],k));queue.remove(tid);task=tasks[tid]
            op=config['operation']
            minutes=(decimal(op['setup_min'])+max(task['weight_kg']/decimal(op['weight_rate_kg_min']),task['volume_m3']/decimal(op['volume_rate_m3_min']))+decimal(op['confirmation_min']))*decimal(op['duration_multiplier'])
            seconds=int((minutes*60).to_integral_value(rounding=ROUND_CEILING))
            if seconds<=0:raise ValueError('nonpositive duration')
            end=now+timedelta(seconds=seconds)
            task.update(state='LOADING',loading_at=now,workcell_id=cell,duration_seconds=seconds,scheduled_departure_at=end)
            workcells[cell]=tid;vehicles[task['vehicle_id']].update(state='LOADING',loading_at=now)
            log(now,'TASK_STARTED',tid,workcell_id=cell,duration_seconds=seconds,scheduled_departure_at=end)
            log(now,'VEHICLE_STATE',task['vehicle_id'],previous='RESERVED',state='LOADING',task_id=tid)
            for oid in task['order_ids']:transition(now,orders[oid],'LOADING',loading_at=now)
            schedule(end,'COMPLETE',tid)
    def complete(now,tid):
        task=tasks[tid];cell=task['workcell_id'];vid=task['vehicle_id']
        assert task['state']=='LOADING' and workcells[cell]==tid
        task.update(state='DEPARTED',departed_at=now);workcells[cell]=None
        vehicles[vid].update(state='DEPARTED',departed_at=now)
        log(now,'TASK_DEPARTED',tid,vehicle_id=vid,workcell_id=cell,economic_approval='NOT_EVALUATED',geometry_status='NOT_EVALUATED')
        log(now,'VEHICLE_STATE',vid,previous='LOADING',state='DEPARTED',task_id=tid)
        for oid in task['order_ids']:transition(now,orders[oid],'DEPARTED',departed_at=now)
    log(start,'RUN_STARTED',strategy=strategy,simulation_only=True,economic_approval='NOT_EVALUATED')
    while heap:
        now=heap[0][0];batch=[]
        while heap and heap[0][0]==now:batch.append(heapq.heappop(heap))
        changed=False
        for _,_,kind,key,_ in batch:
            if kind=='COMPLETE':complete(now,key);changed=True
            elif kind=='ORDER_ARRIVAL':
                r=orders[key]
                if not r['candidate']:transition(now,r,'INPUT_PENDING',exception_reason=r.get('review_reasons') or 'INPUT_FIELDS_PENDING')
                elif r['weight_kg']>capw or r['volume_m3']>capv:transition(now,r,'TERMINAL_EXCEPTION',exception_reason='INDIVISIBLE_ORDER_OVER_CAPACITY')
                else:transition(now,r,'WAITING')
                changed=True
            elif kind=='VEHICLE_ARRIVAL':
                vehicles[key]['state']='AVAILABLE';log(now,'VEHICLE_STATE',key,previous='NOT_ARRIVED',state='AVAILABLE');changed=True
            elif kind=='DEADLINE':
                r=orders[key]
                if r['state']!='DEPARTED' or r['departed_at']>r['deadline_at']:
                    r['overdue']=True;log(now,'DEADLINE_EXCEEDED',key,deadline_at=r['deadline_at'],state=r['state']);changed=True
        old_events=len(events)
        if now<stop:commit(now);begin_work(now)
        if changed or len(events)!=old_events or now==stop:checkpoint(now)
    log(stop,'RUN_STOPPED',orders=len(orders),tasks=len(tasks),simulation_only=True)
    assert totals(list(orders.values()))==original
    for r in orders.values():
        if r['state']=='WAITING':r['unfinished_reason']='NO_AVAILABLE_VEHICLE' if not any(v['state']=='AVAILABLE' for v in vehicles.values()) else 'DISPATCH_TRIGGER_NOT_MET'
        elif r['state']=='RESERVED':r['unfinished_reason']='WORKCELL_QUEUE_AT_STOP'
        elif r['state']=='LOADING':r['unfinished_reason']='SERVICE_NOT_FINISHED_AT_STOP'
        else:r['unfinished_reason']=r.get('exception_reason')
        r['right_censored']=bool(r['candidate'] and r['state'] not in ['DEPARTED','TERMINAL_EXCEPTION'])
        r['departure_within_deadline']=None if not r['candidate'] else bool(r['departed_at'] and r['departed_at']<=r['deadline_at'])
    return {'strategy':strategy,'start':start,'stop':stop,'orders':list(orders.values()),'vehicles':list(vehicles.values()),'tasks':list(tasks.values()),'events':events,'checkpoints':checkpoints,'original_known_totals':original}