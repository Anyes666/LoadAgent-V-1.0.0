"""Translate frozen inputs into native inventory commands; never choose a load plan."""
from pathlib import Path
from datetime import datetime, timedelta
from cost_equipment import EquipmentConflict, inbound_schedule, schedule
from copy import deepcopy
import json, hashlib
from dispatch_safety import cost_vehicle_issues, validate_cost_recommendation
from dispatch_inputs import cargo_size, check_loaded_capacity, vehicle_capacity, vehicle_capacity_issues
from cost_input import (FEEDBACK_EVENT_LIMIT, SCENARIO, TRIP_FEEDBACK_OVERHEAD,
                        configured_cargo, cost_geometry, initial_event_count, pooling_policy)

VEHICLE_TERMS = ('quote_cents','quote_ref','payee','charge_start_kind','charge_start_at','window_start','window_end')

def run(payload, output, source, *, cost_advisor):
    from src.loadagent.application.inventory import InventoryApplication
    from src.loadagent.domain.cost_decision import at
    plan, cfg = payload['plan'], deepcopy(payload['config']['cost'])
    from workbench.cost_v2.coordinator import coordinate
    from workbench.cost_v2.event_intake import EventIntake
    order_lanes={c['order']:c['lane'] for c in plan['cargo']}
    dynamic_staging=bool(cfg.get('site_profile'))
    search_limits=cfg['profile']['limits']
    lanes=set(order_lanes.values())
    rolling=(dynamic_staging or len(lanes)>1 or any(v['lane'] not in lanes for v in plan['vehicles']) or
             len(order_lanes)>search_limits['orders'] or
             len(plan['vehicles'])>search_limits['vehicles'])
    issues = cost_vehicle_issues(plan,multi_lane=rolling) + vehicle_capacity_issues(plan,independent_volume_limit=True)
    if issues:
        raise ValueError('；'.join(i['message'] for i in issues))
    expected_lane = None if rolling else plan['cargo'][0]['lane']
    vehicle_lanes = {v['id']:v['lane'] for v in plan['vehicles']}
    lane_attempts = {} if dynamic_staging else None
    def advisor(snapshot, request, **services):
        if rolling:
            advice=coordinate(snapshot,request,cost_advisor,lane_attempts=lane_attempts,
                              project_equipment=project_equipment,**services)
            if staging:
                staging.observe_advice(request,advice)
            return advice
        return cost_advisor(snapshot, request, project_equipment=project_equipment, **services)

    from src.loadagent.domain.packing.layout_refinement import BALANCE_BOTH_POLICY, BALANCE_POLICY

    balance_policy=BALANCE_BOTH_POLICY if (cfg.get('site_profile') or {}).get('lateral_balance') else BALANCE_POLICY
    app = InventoryApplication(output/'native', cost_advisor=advisor, layout_refinement=balance_policy)
    if dynamic_staging:
        from src.loadagent.infrastructure.persistence.inventory import SimulationInventoryStore

        app.store = SimulationInventoryStore(output/'native')
        app.store.begin_simulation()
    else:
        app.store.initialize()
    stamp = cfg['start_at']; counter = 0
    def state(): return app.store.raw_snapshot() if dynamic_staging else app.store.snapshot()
    def command(kind, body, when=stamp):
        nonlocal counter
        counter += 1
        return app.command(kind=kind,payload=body,occurred_at=when,event_id=f'INIT-{counter}',expected_revision=state()['revision'])
    policy = pooling_policy(cfg['pooling_policy'])
    command('SET_RESEARCH_POOLING_POLICY',{'matrix':policy,'mode':'SIMULATION','study_id':SCENARIO,'actor':'SHOWCASE_OPERATOR','at':stamp})
    groups = {}
    for c in plan['cargo']: groups.setdefault(c['order'],[]).append(c)
    units = {}; events = []; forecasts = []; seed_orders=[]
    def enqueue(kind, body, when):
        events.append({'id':f'INPUT-{len(events)+1}', 'at':when,'sequence':len(events), 'kind':'INVENTORY','payload':{'kind':kind,'payload':body}})
    for oid, cargos in groups.items():
        o = cfg['orders'][oid]; lines = []
        for c in cargos: lines.append({'line_id':c['id'],'sku':c['id'],'quantity':c['quantity']})
        order_body={'order_id':oid,'owner':o['owner'],'customer_id':o['customer_id'],
            'destination':o['province_id'],'destination_id':o['destination_id'],'province_id':o['province_id'],
            'lane':cargos[0]['lane'],'unload_seq':o['unload_seq'],'allow_cross_lot':False,
            'identity_source':cfg['evidence_ref'],'assumption_status':'ASSUMED' if cfg['evidence_kind']=='SCENARIO_DESIGN' else 'CONFIRMED',
            'service_deadline':o['deadline'],'lines':lines}
        if dynamic_staging:seed_orders.append(order_body)
        else:command('CREATE_ORDER',order_body)
        forecast = []
        for c in cargos:
            geometry = cost_geometry(configured_cargo(c,cfg))
            size = cargo_size(c)
            # Each original physical unit remains an independent HU/Placement.
            for index in range(1,c['quantity']+1):
                uid = c['id']+'-U'+str(index); pid = c['lane']+'/'+c['order']+'-'+c['id']+'-'+str(index)
                units[uid] = {'cargo':c,'physical_id':pid,'geometry':geometry,'order_id':oid,'size':size}
                if o.get('quality_released') is not True or o.get('packaging_verified') is not True:raise ValueError('质量与包装确认缺失')
                enqueue('RECEIVE',{'hu_id':'IN-'+uid,'quality':'RELEASED','location':'RECEIVING','received_at':c['arrival'],
                    'contents':[{'stock_id':'ST-'+uid,'owner':o['owner'],'sku':c['id'],'lot':'LOT-'+c['id'],
                        'base_unit':'BOX','source_ref':cfg['evidence_ref'],'quantity':1}]},c['arrival'])
                forecast.append({'hu_id':uid,'geometry':geometry})
        # Reserve after every piece of the order has arrived. Explicit readiness
        # commands are queued by the adapter at their configured time below.
        arrival = max(c['arrival'] for c in cargos)
        enqueue('RESERVE',{'order_id':oid},arrival)
        forecasts.append({'order_id':oid,'visible_at':stamp,'arrival_at':min(c['arrival'] for c in cargos),
            'ready_at':o['ready_at'],'basis_ref':cfg['evidence_ref'],'cargo':forecast})
    for i in range(0,len(seed_orders),512):
        app.store.execute(kind='COST_LOOP_SEED_ORDERS',payload={'orders':seed_orders[i:i+512]},
                          occurred_at=stamp,event_id=f'INIT-ORDERS-{i}',expected_revision=state()['revision'])
    equipment = cfg['operations'].get('equipment_schedule')
    warehouse = payload['config']['warehouse']
    if dynamic_staging:
        from workbench.cost_v2.rolling_staging import RollingStaging
        staging=RollingStaging(units,cfg,warehouse)
        app.rolling_staging=staging
        inbound={'pieces':staging.pieces,'tasks':staging.tasks,'events':staging.events,'busy':[]}
    else:
        staging=None
        inbound=inbound_schedule(units,cfg,warehouse) if equipment else None
    if inbound:
        for row in inbound['pieces'].values():
            order=cfg['orders'][row['order_id']]
            ready=max(at(order['ready_at']).timestamp(),row['staged_at'])
            order['ready_at']=datetime.fromtimestamp(ready,tz=at(stamp).tzinfo).isoformat()
        for forecast in forecasts:
            forecast['ready_at']=cfg['orders'][forecast['order_id']]['ready_at']
    vehicles = []
    capacities = {}
    for v in plan['vehicles']:
        cv = cfg['vehicles'][v['id']]
        cap = capacities[v['id']] = vehicle_capacity(plan, v)
        length, width, height = (d*100 for d in cap['inner_m'])
        terms = {key:cv[key] for key in VEHICLE_TERMS if key in cv}
        vehicles.append({'vehicle_id':v['id'],'lane':v['lane'],'inner_length_cm':length,'inner_width_cm':width,
            'inner_height_cm':height,'max_weight_kg':cap['max_weight_kg'],'capacity_evidence':cap,**terms,
            'expected_arrival_at':v['arrival'],'forecast_visible_at':stamp})
        enqueue('VEHICLE_ARRIVED',{'vehicle_id':v['id'],'arrived_at':v['arrival'],'source_ref':cfg['evidence_ref']},v['arrival'])
    # Native PICK_CONFIRMED needs the reservation allocation ID. Complete the
    # existing inventory command chain at readiness boundaries before asking COST.
    # No future arrival is inserted into the native inventory.
    request = {'scenario_id':SCENARIO,'observed_at':stamp,'horizon_end':cfg['horizon_end'],
        'order_ids':list(groups),'deadlines':{o:cfg['orders'][o]['deadline'] for o in groups},
        'forecasts':[] if staging else forecasts,'profile':cfg['profile'],'vehicles':vehicles,'operations':cfg['operations']}
    if staging:request['rolling_staging']=True
    if rolling:request['multi_lane_rolling']=True
    # The loop accepts an immutable event queue. Generate allocation identifiers
    # using the original domain transition on a copied state, never a new rule.
    from src.loadagent.domain.inventory import apply
    shadow = deepcopy(state()) if not staging else None
    for e in sorted(events,key=lambda x:(at(x['at']),x['sequence'],x['id'])) if not staging else ():
        if e['payload']['kind'] in ('RECEIVE','RESERVE'):
            shadow,_ = apply(shadow,e['payload']['kind'],e['payload']['payload'])
            if e['payload']['kind']=='RESERVE':
                oid=e['payload']['payload']['order_id'];o=cfg['orders'][oid]
                for allocation in shadow['orders'][oid]['allocations']:
                    uid=allocation['stock_id'][3:]
                    for kind,body in [
                        ('PICK_CONFIRMED',{'order_id':oid,'allocation_id':allocation['id'],'pick_id':'PK-'+uid,'actual_quantity':1,'short_quantity':0,'reason':'','picked_hu_id':'P-'+uid,'location':'PICK'}),
                        ('PACK_CONFIRMED',{'order_id':oid,'picked_hu_ids':['P-'+uid],'outbound_hu_id':uid,'packaging_verified':o['packaging_verified'],'quality_verified':o['quality_released'],'inspection_ref':o['fulfillment_evidence'],'geometry':units[uid]['geometry']}),
                        ('HU_ARRIVED_OUTBOUND',{'hu_id':uid,'movement_ref':cfg['evidence_ref']})]:
                        enqueue(kind,body,o['ready_at'])
    expected_events=initial_event_count(len(units),len(groups),len(vehicles))-(3*len(units) if staging else 0)
    if len(events)!=expected_events:
        raise ValueError('COST转换后的事件数量与订单、件数及车辆不一致')
    app.event_intake=EventIntake(output/'input-events.sqlite3',events=events)
    request['event_intake']=app.event_intake.manifest
    app.cost_loop_start(loop_id=payload['run_id'],request=request,events=[],observed_at=stamp,
        evidence_ref=cfg['evidence_ref'],mode='SIMULATION',event_id='LOOP-START',expected_revision=state()['revision'])
    evidence = []; turns = 0; terminal = None
    slots = {uid: row['stage'] for uid,row in inbound['pieces'].items()} if inbound else {}
    schedules = {}
    dock_free = float('-inf')
    docks=cfg['operations'].get('working_docks')
    dock_calendar={dock:dock_free for dock in docks or ()}
    feeder_calendar=shared_calendar=dock_free
    piece_calendar=(cfg.get('site_profile') or {}).get('piece_calendar')
    def stamp_at(seconds):
        return datetime.fromtimestamp(seconds,tz=at(stamp).tzinfo).isoformat()
    def projection(trip,decision):
        manual_bookings=[(t['start'],t['end']) for e in schedules.values() for t in e.get('manual_tasks',[])]
        if staging:
            positions={p['cargo_id']:staging.pieces[p['cargo_id']]['stage'] for p in trip['placements']}
            start=at(trip['start_at']).timestamp()
            busy=[(start,staging.inbound_until)] if start<staging.inbound_until else []
        else:
            positions=slots
            busy=inbound['busy']
        if not docks:
            return schedule(trip,units,positions,cfg,warehouse,dock_free,decision,busy,manual_bookings=manual_bookings)
        start=at(trip['start_at']).timestamp()
        free_docks=[dock for dock in docks if dock_calendar[dock]<=start]
        if not free_docks:
            raise EquipmentConflict('DOCK_UNAVAILABLE',next_release=stamp_at(min(dock_calendar.values())))
        booked_corridor=None
        if piece_calendar:
            for schedule_row in schedules.values():
                if schedule_row['feeder_free']>start:
                    busy.extend((t['start'],t['end']) for t in schedule_row['tasks']
                                if t['forklift_id']=='FL-01' and t['end']>start)
            booked_corridor=sorted((a,b) for row in schedules.values() for a,b in row['corridor'] if b>start)
            busy.sort()
        elif start<feeder_calendar:
            busy=[(start,max(feeder_calendar,staging.inbound_until))]
        candidates=[]
        errors=[]
        for dock in free_docks:
            try:
                candidates.append(schedule(trip,units,positions,cfg,warehouse,dock_calendar[dock],
                                           decision,busy,dock=dock,shared_free=shared_calendar,
                                           shared_bookings=booked_corridor,manual_bookings=manual_bookings))
            except EquipmentConflict as exc:
                errors.append(exc)
        if not candidates:
            raise errors[0]
        return min(candidates,key=lambda row:(row['departure'],row['dock']))

    def projection_evidence(execution):
        times={k:stamp_at(execution[k]) for k in ('handling','complete','departure')}
        if cfg['operations'].get('manual_assist'):
            times.update(manual_seconds=execution['manual_seconds'],manual_cost_cents=execution['manual_cost_cents'])
        if docks:
            times['dock']=execution['dock']
        return times

    def project_equipment(trip):
        return projection_evidence(projection(trip,'EVALUATION'))

    while turns < 1024:
        turns += 1
        tick = app.cost_loop_advance(until=cfg['horizon_end'],event_id=f'ADVANCE-{turns}',expected_revision=state()['revision'])
        terminal = tick
        if tick['status']=='BOUNDARY_BUDGET_REACHED':
            continue
        if tick['status'] != 'AWAITING_ACCEPTANCE':
            break
        d = state()['cost_decisions'][tick['decision_id']]
        evidence.append({'decision_id':tick['decision_id'],'advice':deepcopy(d)})
        try:
            selected = validate_cost_recommendation(d, vehicle_lanes, expected_lane)
            for trip in selected['trips']:
                if any(order_lanes[oid]!=trip['lane'] for oid in trip['order_ids']):
                    raise ValueError('候选订单与专线不符')
                vid = trip['vehicle_id']
                if len(trip['placements'])+TRIP_FEEDBACK_OVERHEAD > FEEDBACK_EVENT_LIMIT:
                    raise ValueError(f'车辆 {vid} 的执行反馈超过 {FEEDBACK_EVENT_LIMIT} 条预算')
                check_loaded_capacity(vid, capacities[vid], (units[p['cargo_id']]['size'] for p in trip['placements']))
            execution = None
            if equipment is not None and selected['action']=='START':
                # Native acceptance commits only the first trip of a rolling plan.
                trip=selected['trips'][0]
                execution=projection(trip,tick['decision_id'])
                rechecked=projection_evidence(execution)
                if rechecked!=trip['equipment_projection']:
                    raise ValueError('EQUIPMENT_PROJECTION_DRIFT')
        except ValueError as e:
            (output/'rejected_advice.json').write_text(json.dumps({**evidence[-1],'rejection_reason':str(e)},ensure_ascii=False),encoding='utf8')
            raise
        sid = 'SHIP-'+str(turns)
        receipt = app.cost_accept(decision_id=tick['decision_id'],candidate_id=d['economic_winner'],shipment_id=sid,
            actor='SHOWCASE_START_AUTHORIZATION',at=tick['at'],event_id=f'ACCEPT-{turns}',expected_revision=state()['revision'])
        if selected['action'] == 'WAIT': continue
        shipment = state()['shipments'][sid]; trip = shipment['projected_trip']; feedback = []
        def event(kind,when,**extra):
            feedback.append({'id':f'{sid}-F{len(feedback)}','kind':kind,'at':when,'visible_at':when,
                'source_ref':'SIMULATION_SHOWCASE_EXPLICIT_OPERATIONS','trip_id':trip['trip_id'],'vehicle_id':trip['vehicle_id'],**extra})
        if execution is not None:
            schedules[sid]=execution
            if docks:
                dock_calendar[execution['dock']]=execution['departure']
                feeder_calendar=execution['feeder_free']
                shared_calendar=execution['shared_free']
            else:
                dock_free=execution['departure']
            if staging:staging.commit(execution)
        event('HANDLING_STARTED',stamp_at(execution['handling']) if execution else trip['start_at'])
        for i,p in enumerate(sorted(trip['placements'],key=lambda p:p['load_seq']),1):
            when=(at(trip['start_at'])+timedelta(seconds=i*cfg['operations']['load_seconds_per_hu'])).isoformat()
            if execution:
                when=stamp_at(execution['pieces'][p['cargo_id']]['placed'])
            event('CARGO_PLACED',when,order_id=units[p['cargo_id']]['order_id'],cargo_id=p['cargo_id'])
        departure=stamp_at(execution['departure']) if execution else trip['departure_at']
        event('LOADING_COMPLETED',stamp_at(execution['complete']) if execution else trip['end_at'])
        event('VEHICLE_DEPARTED',departure)
        # Releases the native task reservation only; no physical return is inferred.
        event('VEHICLE_RELEASED',departure)
        if len(feedback)>FEEDBACK_EVENT_LIMIT:
            raise ValueError(f'COST执行反馈 {len(feedback)} 条超过 {FEEDBACK_EVENT_LIMIT} 条预算')
        app.cost_execution_schedule(shipment_id=sid,events=feedback,evidence_ref='SIMULATION_SHOWCASE_EXPLICIT_OPERATIONS',
            event_id=f'SCHEDULE-{turns}',expected_revision=state()['revision'])
    if staging:
        app.store.finish_simulation()
    final = state()
    if staging and terminal and terminal['status']=='AT_HORIZON':
        terminal['pending_reasons']={oid:staging.waiting_reason(oid) for oid in terminal.get('pending_order_ids',[])}
        staging.events.append(dict(kind='SHIFT_ENDED',at=at(terminal['at']).timestamp()))
    hashes={p:hashlib.sha256((source/p).read_bytes()).hexdigest() for p in [
        'src/loadagent/application/dispatch/cost_arrangements.py','src/loadagent/application/dispatch/inventory_cost_runtime.py',
        'src/loadagent/application/simulation/inventory_cost_loop.py','src/loadagent/domain/packing/block_space_packing.py']}
    (output/'native_evidence.json').write_text(json.dumps({'decisions':evidence,'terminal':terminal,'state':final},ensure_ascii=False,default=str),encoding='utf8')
    placements=[]; groups_out={}; actions=[]; vehicles_out=[]; cents=[]
    for sid, shipment in final['shipments'].items():
        trip=shipment['projected_trip']; vid=trip['vehicle_id']; ref='COST-'+sid; rawplacements=deepcopy(trip['placements'])
        groups_out[ref]=[{'lane':trip['lane'],'result_records':rawplacements}]
        loads=[]
        execution=schedules.get(sid)
        actual_events = shipment['cost_record']['actual_events']
        times = {e['kind']:e['at'] for e in actual_events}
        placed = {e['cargo_id']:e['at'] for e in actual_events if e['kind']=='CARGO_PLACED'}
        for p in sorted(rawplacements,key=lambda p:p['load_seq']):
            unit=units[p['cargo_id']]
            placement={**p,'record_id':unit['cargo']['id'],'physical_id':unit['physical_id'],'ref':ref};placements.append(placement)
            if p['cargo_id'] not in placed:
                continue
            end=at(placed[p['cargo_id']])
            movement=execution['pieces'][p['cargo_id']] if execution else None
            start=at(stamp_at(movement['load_start'])) if movement else end-timedelta(seconds=cfg['operations']['load_seconds_per_hu'])
            sequence=len(actions)+1
            actions.append({'kind':'CARGO_LOADED','vehicle_id':unit['cargo']['lane']+'/'+vid,'cargo_id':unit['physical_id'],
                'started_at':start.isoformat(),'at':end.isoformat(),'load_seq':p['load_seq'],'sequence':sequence,'source':'COST_V2_PLANNED_REPLAY'})
            loads.append({'cargo_id':unit['cargo']['id'],'physical_id':unit['physical_id'],'start':start.timestamp(),'end':end.timestamp(),
                'load_seq':p['load_seq'],'placement_ref':ref,'placement':placement,'source_sequence':sequence,
                **({'b2_from':movement['b2_from'],'b2_until':movement['b2_until'],'b2_position':movement['b2_position'],
                    **({'transfer_path':movement['transfer_path']} if 'transfer_path' in movement else {})} if movement else {})})
        departure = times.get('VEHICLE_DEPARTED') if shipment['status']=='DEPARTED' else None
        vehicles_out.append({'id':vid,'loads':loads,
            **({'dock':execution['dock'],'dock_start':execution['dock_start'],'dock_ready':execution['dock_ready']} if execution else {}),
            'load_start':at(times['HANDLING_STARTED']).timestamp() if 'HANDLING_STARTED' in times else None,
            'loaded_at':at(times['LOADING_COMPLETED']).timestamp() if 'LOADING_COMPLETED' in times else None,
            'departure':at(departure).timestamp() if departure else None,
            'departure_basis':{'service':'COST_V2','timing':'显式仿真作业反馈','original_at':departure}})
        cents.append(shipment['cost_record']['actual'].get('payable_cents'))
    native_status=(terminal or {}).get('status','UNKNOWN')
    if not placements:
        ds=list(final.get('cost_decisions',{}).values()); native_status=ds[-1]['status'] if ds else native_status
    return {'status':'COMPUTED','strategy':'COST_V2','actual_strategy':'COST_V2','source_hashes':hashes,
        'vehicles':vehicles_out,'placements':placements,'geometry_versions':groups_out,'actions':actions,
        'native_status':native_status,
        'decisions':evidence,'costs':{'actual_payable_cents':sum(cents) if cents and all(c is not None for c in cents) else None},
        **({'equipment_execution':{'basis':equipment['basis'],'parameters':equipment,'rolling_staging':bool(staging),'staging_capacity':staging.capacity if staging else None,
            'inbound_pieces':list(inbound['pieces'].values()),
            'tasks':inbound['tasks']+[task for item in schedules.values() for task in item['tasks']],
            'events':sorted(inbound['events']+[event for item in schedules.values() for event in item['events']],key=lambda event:event['at'])}} if equipment else {}),
        'loading_unit_contract':plan.get('contract') if plan.get('packaging_snapshot') else None,
        'coordinate_contract':'cm-min-corner-x-length-y-width-z-height-v1',
        'unit_input_evidence':[{**u['geometry'],'cargo_id':uid,'order_id':u['order_id'],'physical_id':u['physical_id']} for uid,u in units.items()] if plan.get('packaging_snapshot') else [],
        'manual_execution':{'mode':'SIMULATION','parameters':cfg['operations'].get('manual_assist'),'tasks':[t for e in schedules.values() for t in e.get('manual_tasks',[])],'seconds':sum(e.get('manual_seconds',0) for e in schedules.values()),'cost_cents':sum(e.get('manual_cost_cents',0) for e in schedules.values())},
        'native_directory':str(output/'native'),'terminal':terminal,'input_orders':len(groups),'input_physical_units':len(units)}
