"""Finite direct-staging calendar for COST_V2 site runs."""
from collections import defaultdict
from datetime import datetime, timezone
from heapq import heapify, heappop, heappush

from cost_equipment import (FEEDER_HOME, RECEIVING_BAY, STAGING_LAYOUT, aisle_positions,
                            clean_path, duration, epoch, fits_layout, receiving_positions, stage_access)


class RollingStaging:
    def __init__(self, units, cfg, warehouse):
        self.units=units
        self.cfg=cfg
        self.equipment=cfg['operations']['equipment_schedule']
        self.horizon=epoch(cfg['horizon_end'])
        self.free=-float('inf')
        self.inbound_until=self.free
        self.current=None
        self.last_review=None
        self.next_retry=None
        self.retry_count=0
        self.positions={}
        self.waiting=defaultdict(list)
        self.releases=[]
        self.pieces={}
        self.tasks=[]
        self.events=[]
        self.groups=defaultdict(list)
        footprint=max(max(u['size'][0][:2]) for u in units.values())
        self.aisle_layout=(cfg.get('site_profile') or {}).get('staging_layout')==STAGING_LAYOUT
        if self.aisle_layout:
            self.positions=dict(enumerate((RECEIVING_BAY, slot) for slot in aisle_positions(footprint)))
        else:
            cell=max(1.8,footprint+.2)
            for i in range(3*(int(63/cell)+1)):
                pair=receiving_positions(i,cell)
                if fits_layout(*pair):
                    self.positions[i]=pair
        self.available=list(self.positions)
        heapify(self.available)
        self.assigned={}
        self.skipped={}
        self.ready_at={}
        for uid,u in units.items():
            self.groups[u['order_id']].append(uid)
        for oid,uids in self.groups.items():
            ready=max(epoch(units[i]['cargo']['arrival'])+warehouse['unload_seconds'] for i in uids)
            ready=max(ready,epoch(cfg['orders'][oid]['ready_at']))
            self.ready_at[oid]=ready
            if oid in cfg.get('manual_hold_orders',{}):
                self.skipped[oid]='MANUAL_HANDLING_REQUIRED'
            elif len(uids)>len(self.available):
                self.skipped[oid]='ORDER_EXCEEDS_STAGING_CAPACITY'
            else:
                heappush(self.waiting[len(uids)],(ready,oid))
        self.capacity=len(self.available)

    def next_entry(self):
        heads=[(queue[0],size) for size,queue in self.waiting.items() if queue]
        if not heads:
            return None
        head,needed=min(heads)
        free=len(self.available)
        if needed<=free:
            return head,needed
        # Once committed releases can admit the head, protect that capacity.
        if free+len(self.releases)>=needed:
            free-=max(0,needed-len(self.releases))
        return min(((entry,size) for entry,size in heads if size<=free),default=None)

    def process(self, now, state):
        completed=[]
        while self.releases and self.releases[0][0]<=now:
            stamp,slot,uid=heappop(self.releases)
            assert self.assigned.pop(uid)==slot
            heappush(self.available,slot)
            self.events.append(dict(kind='STAGING_RELEASED',at=stamp,**self.fields(uid)))
        if self.current and self.current[0]<=now:
            stamp,oid=self.current
            self.current=None
            completed.append(oid)
        if self.current or now<self.free:
            return completed
        entry=self.next_entry()
        if entry is None:
            return completed
        (ready,oid),size=entry
        if ready>now:
            return completed
        if state['orders'][oid]['status']!='RESERVED':
            raise ValueError('ROLLING_STAGING_REQUIRES_RESERVED_ORDER')
        selected=sorted(self.available)[:len(self.groups[oid])]
        work=[]
        clock=now
        for uid,slot in zip(self.groups[oid],selected):
            receive,stage=self.positions[slot]
            if self.aisle_layout:
                access=stage_access(stage)
                to_stage=clean_path([receive,*access])
                back=clean_path([*reversed(access),FEEDER_HOME])
                reverse=[0]
            else:
                to_stage=[receive,stage]
                back=[stage,FEEDER_HOME]
                reverse=None
            for kind,path,carrying,reverse_legs in (
                ('RECEIVE_APPROACH',[FEEDER_HOME,receive],False,None),
                ('RECEIVE_PICK',[receive,receive],False,None),
                ('RECEIVE_TO_STAGE',to_stage,True,reverse),
                ('RECEIVE_SETDOWN',[stage,stage],True,None),
                ('RECEIVE_RETURN',back,False,reverse)):
                seconds={'RECEIVE_PICK':self.equipment['pick_seconds'],
                         'RECEIVE_SETDOWN':self.equipment['handoff_seconds']}.get(kind)
                if seconds is None:seconds=duration(path,self.equipment['feeder_mps'])
                work.append((uid,kind,path,carrying,clock,clock+seconds,reverse_legs))
                clock+=seconds
        if clock>self.horizon:
            return completed
        heappop(self.waiting[size])
        for uid,slot in zip(self.groups[oid],selected):
            assert heappop(self.available)==slot
            self.assigned[uid]=slot
            self.events.append(dict(kind='STAGING_RESERVED',at=now,slot=slot,**self.fields(uid)))
        for uid,kind,path,carrying,start,end,reverse_legs in work:
            fields=self.fields(uid)
            self.tasks.append(dict(id=f'ROLL-IN-{len(self.tasks)+1:06}',kind=kind,forklift_id='FL-01',
                path=path,origin=path[0],target=path[-1],home=path[0],start=start,end=end,
                carrying=carrying,provenance='DERIVED_MOTION',
                **({'reverse_legs':reverse_legs} if reverse_legs is not None else {}), **fields))
            if kind=='RECEIVE_SETDOWN':
                receive,stage=self.positions[self.assigned[uid]]
                self.pieces[uid]=dict(**fields,receive=receive,stage=stage,staged_at=end,size=list(self.units[uid]['size'][0]))
                self.events.append(dict(kind='PIECE_STAGED',at=end,**fields))
        self.current=(clock,oid)
        self.inbound_until=self.free=clock
        return completed

    def fields(self,uid):
        u=self.units[uid]
        return dict(physical_id=u['physical_id'],cargo_id=u['cargo']['id'],order_id=u['order_id'])

    def next_time(self,now):
        times=[]
        if self.next_retry is not None and self.next_retry>now:
            times.append(self.next_retry)
        if self.current and self.current[0]>now:
            times.append(self.current[0])
        if self.releases:
            times.append(self.releases[0][0])
        if entry:=self.next_entry():
            t=max(self.free,entry[0][0])
            if t>now:times.append(t)
        return min(times,default=None)

    def commit(self,execution):
        by_physical={self.units[uid]['physical_id']:uid for uid in self.assigned}
        for task in execution['tasks']:
            if task['forklift_id']!='FL-01':continue
            self.free=max(self.free,task['end'])
            if task['kind']=='FEED_PICK':
                uid=by_physical[task['physical_id']]
                heappush(self.releases,(task['end'],self.assigned[uid],uid))

    def waiting_reason(self,oid):
        if oid in self.skipped:return self.skipped[oid]
        if any(uid in self.assigned for uid in self.groups[oid]):
            return 'STAGED_AWAITING_DISPATCH'
        if len(self.groups[oid])>len(self.available):
            return 'STAGING_CAPACITY_INSUFFICIENT'
        if self.next_entry() is None:
            return 'STAGING_CAPACITY_RESERVED_FOR_EARLIER_ORDER'
        return 'INBOUND_FEEDER_OR_WAREHOUSE_TIME'
    def __call__(self, now, state):
        commands=[]
        for oid in self.process(now.timestamp(),state):
            contract=self.cfg['orders'][oid]
            for allocation in state['orders'][oid]['allocations']:
                uid=allocation['stock_id'][3:]
                commands.extend([
                    {'kind':'PICK_CONFIRMED','payload':{'order_id':oid,'allocation_id':allocation['id'],
                        'pick_id':'PK-'+uid,'actual_quantity':1,'short_quantity':0,'reason':'',
                        'picked_hu_id':'P-'+uid,'location':'PICK'}},
                    {'kind':'PACK_CONFIRMED','payload':{'order_id':oid,'picked_hu_ids':['P-'+uid],
                        'outbound_hu_id':uid,'packaging_verified':contract['packaging_verified'],
                        'quality_verified':contract['quality_released'],'inspection_ref':contract['fulfillment_evidence'],
                        'geometry':self.units[uid]['geometry']}},
                    {'kind':'HU_ARRIVED_OUTBOUND','payload':{'hu_id':uid,'movement_ref':self.cfg['evidence_ref']}},
                ])
        return commands

    def scoped_request(self,request,state):
        ready=state['cost_loop']['intake']['ready_hus']
        fact=state.get('vehicle_facts',{})
        orders=[oid for oid in request['order_ids'] if state['orders'][oid]['status']=='RESERVED' and
                all(uid in ready for uid in self.groups[oid])]
        forecasts=[]
        now=state['cost_loop']['at']
        if self.current:
            completion,oid=self.current
            peers=[order for order in orders if state['orders'][order]['lane']==state['orders'][oid]['lane']
                   and state['orders'][order]['destination']==state['orders'][oid]['destination']]
            if peers and 0<completion-epoch(now)<=request['profile']['general_review_seconds']:
                units=self.groups[oid]
                forecasts.append({'order_id':oid,'visible_at':now,
                    'arrival_at':min((self.units[uid]['cargo']['arrival'] for uid in units),key=epoch),
                    'ready_at':datetime.fromtimestamp(completion,timezone.utc).isoformat(),
                    'basis_ref':'COMMITTED_INBOUND_STAGING',
                    'cargo':[{'hu_id':uid,'geometry':self.units[uid]['geometry']} for uid in units]})
                orders.append(oid)
        return {**request,'order_ids':orders,'deadlines':{o:request['deadlines'][o] for o in orders},
                'vehicles':[v for v in request['vehicles'] if v['vehicle_id'] in fact],'forecasts':forecasts}

    def should_review(self,now,state,timer_due):
        locked=[s for s in state['shipments'].values() if s['status']=='LOCKED']
        if len(locked)>=len(self.cfg['operations'].get('working_docks') or (1,)):
            return False
        req=self.scoped_request(state['cost_loop']['request'],state)
        used={vid for s in state['shipments'].values() for vid in s['vehicle_ids']}
        lanes={v['lane'] for v in req['vehicles'] if v['vehicle_id'] not in used and epoch(v['window_end'])>now.timestamp()}
        forecast_ids={item['order_id'] for item in req['forecasts']}
        eligible=frozenset(oid for oid in req['order_ids'] if oid not in forecast_ids and state['orders'][oid]['lane'] in lanes and
                           epoch(req['deadlines'][oid])>now.timestamp())
        if not eligible:
            return False
        fingerprint=(eligible,frozenset(v['vehicle_id'] for v in req['vehicles'] if v['vehicle_id'] not in used),
                     len(locked),frozenset(forecast_ids))
        if fingerprint==self.last_review:
            retry_due=self.next_retry is not None and self.next_retry<=now.timestamp()
            if not timer_due and not retry_due:
                return False
            self.retry_count+=int(retry_due)
        else:
            self.retry_count=0
        self.next_retry=None
        self.last_review=fingerprint
        return True

    def observe_advice(self,request,advice):
        timed_out={'SEARCH_TIMEOUT','COORDINATOR_BUDGET_EXHAUSTED'}
        if (self.retry_count<2 and not advice.get('recommendation') and
                any(row['status'] in timed_out for row in advice['coordination']['lane_windows'])):
            review=epoch(request['observed_at'])+request['profile']['general_review_seconds']
            if review<self.horizon:
                self.next_retry=review
