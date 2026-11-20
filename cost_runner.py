"""Translate frozen inputs into native inventory commands; never choose a load plan."""
from pathlib import Path
from datetime import datetime, timedelta
from copy import deepcopy
import json, hashlib
from dispatch_safety import cost_vehicle_issues, validate_cost_recommendation
from dispatch_inputs import cargo_size, check_loaded_capacity, vehicle_capacity, vehicle_capacity_issues
from cost_input import (FEEDBACK_EVENT_LIMIT, INITIAL_EVENT_LIMIT, SCENARIO, TRIP_FEEDBACK_OVERHEAD,
                        cost_geometry, initial_event_count, pooling_policy)

VEHICLE_TERMS = ('quote_cents','quote_ref','payee','charge_start_kind','charge_start_at','window_start','window_end')

def run(payload, output, source):
    from src.loadagent.application.inventory import InventoryApplication
    from src.loadagent.domain.cost_decision import at
    plan, cfg = payload['plan'], payload['config']['cost']
    issues = cost_vehicle_issues(plan) + vehicle_capacity_issues(plan)
    if issues:
        raise ValueError('；'.join(i['message'] for i in issues))
    expected_lane = plan['cargo'][0]['lane']
    vehicle_lanes = {v['id']:v['lane'] for v in plan['vehicles']}
    app = InventoryApplication(output/'native'); app.store.initialize()
    stamp = cfg['start_at']; counter = 0
    def state(): return app.store.snapshot()
    def command(kind, body, when=stamp):
        nonlocal counter
        counter += 1
        return app.command(kind=kind,payload=body,occurred_at=when,event_id=f'INIT-{counter}',expected_revision=state()['revision'])
    policy = pooling_policy(cfg['pooling_policy'])
    command('SET_RESEARCH_POOLING_POLICY',{'matrix':policy,'mode':'SIMULATION','study_id':SCENARIO,'actor':'SHOWCASE_OPERATOR','at':stamp})
    groups = {}
    for c in plan['cargo']: groups.setdefault(c['order'],[]).append(c)
    units = {}; events = []; forecasts = []
    def enqueue(kind, body, when):
        events.append({'id':f'INPUT-{len(events)+1}', 'at':when,'sequence':len(events), 'kind':'INVENTORY','payload':{'kind':kind,'payload':body}})
    for oid, cargos in groups.items():
        o = cfg['orders'][oid]; lines = []
        for c in cargos: lines.append({'line_id':c['id'],'sku':c['id'],'quantity':c['quantity']})
        command('CREATE_ORDER',{'order_id':oid,'owner':o['owner'],'customer_id':o['customer_id'],
            'destination':o['province_id'],'destination_id':o['destination_id'],'province_id':o['province_id'],
            'lane':cargos[0]['lane'],'unload_seq':o['unload_seq'],'allow_cross_lot':False,
            'identity_source':cfg['evidence_ref'],'assumption_status':'ASSUMED' if cfg['evidence_kind']=='SCENARIO_DESIGN' else 'CONFIRMED',
            'service_deadline':o['deadline'],'lines':lines})
        forecast = []
        for c in cargos:
            geometry = cost_geometry(c)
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
        'forecasts':forecasts,'profile':cfg['profile'],'vehicles':vehicles,'operations':cfg['operations']}
    # The loop accepts an immutable event queue. Generate allocation identifiers
    # using the original domain transition on a copied state, never a new rule.
    from src.loadagent.domain.inventory import apply
    shadow = deepcopy(state())
    for e in sorted(events,key=lambda x:(at(x['at']),x['sequence'],x['id'])):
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
    if len(events)>INITIAL_EVENT_LIMIT or len(events)!=initial_event_count(len(units),len(groups),len(vehicles)):
        raise ValueError(f'COST转换后初始事件数量不符或超限：{len(events)} 条，上限 {INITIAL_EVENT_LIMIT}')
    app.cost_loop_start(loop_id=payload['run_id'],request=request,events=events,observed_at=stamp,
        evidence_ref=cfg['evidence_ref'],mode='SIMULATION',event_id='LOOP-START',expected_revision=state()['revision'])
    evidence = []; turns = 0; terminal = None
    while turns < 1024:
        turns += 1
        tick = app.cost_loop_advance(until=cfg['horizon_end'],event_id=f'ADVANCE-{turns}',expected_revision=state()['revision'])
        terminal = tick
        if tick['status'] != 'AWAITING_ACCEPTANCE':
            break
        d = state()['cost_decisions'][tick['decision_id']]
        evidence.append({'decision_id':tick['decision_id'],'advice':deepcopy(d)})
        try:
            selected = validate_cost_recommendation(d, vehicle_lanes, expected_lane)
            for trip in selected['trips']:
                vid = trip['vehicle_id']
                if len(trip['placements'])+TRIP_FEEDBACK_OVERHEAD > FEEDBACK_EVENT_LIMIT:
                    raise ValueError(f'车辆 {vid} 的执行反馈超过 {FEEDBACK_EVENT_LIMIT} 条预算')
                check_loaded_capacity(vid, capacities[vid], (units[p['cargo_id']]['size'] for p in trip['placements']))
        except ValueError:
            (output/'rejected_advice.json').write_text(json.dumps(evidence[-1],ensure_ascii=False),encoding='utf8')
            raise
        sid = 'SHIP-'+str(turns)
        receipt = app.cost_accept(decision_id=tick['decision_id'],candidate_id=d['economic_winner'],shipment_id=sid,
            actor='SHOWCASE_START_AUTHORIZATION',at=tick['at'],event_id=f'ACCEPT-{turns}',expected_revision=state()['revision'])
        if selected['action'] == 'WAIT': continue
        shipment = state()['shipments'][sid]; trip = shipment['projected_trip']; feedback = []
        def event(kind,when,**extra):
            feedback.append({'id':f'{sid}-F{len(feedback)}','kind':kind,'at':when,'visible_at':when,
                'source_ref':'SIMULATION_SHOWCASE_EXPLICIT_OPERATIONS','trip_id':trip['trip_id'],'vehicle_id':trip['vehicle_id'],**extra})
        event('HANDLING_STARTED',trip['start_at'])
        for i,p in enumerate(sorted(trip['placements'],key=lambda p:p['load_seq']),1):
            when=(at(trip['start_at'])+timedelta(seconds=i*cfg['operations']['load_seconds_per_hu'])).isoformat()
            event('CARGO_PLACED',when,order_id=units[p['cargo_id']]['order_id'],cargo_id=p['cargo_id'])
        event('LOADING_COMPLETED',trip['end_at']); event('VEHICLE_DEPARTED',trip['departure_at'])
        # Releases the native task reservation only; no physical return is inferred.
        event('VEHICLE_RELEASED',trip['departure_at'])
        if len(feedback)>FEEDBACK_EVENT_LIMIT:
            raise ValueError(f'COST执行反馈 {len(feedback)} 条超过 {FEEDBACK_EVENT_LIMIT} 条预算')
        app.cost_execution_schedule(shipment_id=sid,events=feedback,evidence_ref='SIMULATION_SHOWCASE_EXPLICIT_OPERATIONS',
            event_id=f'SCHEDULE-{turns}',expected_revision=state()['revision'])
    final = state()
    hashes={p:hashlib.sha256((source/p).read_bytes()).hexdigest() for p in [
        'src/loadagent/application/dispatch/cost_arrangements.py','src/loadagent/application/dispatch/inventory_cost_runtime.py',
        'src/loadagent/application/simulation/inventory_cost_loop.py','src/loadagent/domain/packing/block_space_packing.py']}
    (output/'native_evidence.json').write_text(json.dumps({'decisions':evidence,'terminal':terminal,'state':final},ensure_ascii=False,default=str),encoding='utf8')
    placements=[]; groups_out={}; actions=[]; vehicles_out=[]; cents=[]
    for sid, shipment in final['shipments'].items():
        trip=shipment['projected_trip']; vid=trip['vehicle_id']; ref='COST-'+sid; rawplacements=deepcopy(trip['placements'])
        groups_out[ref]=[{'lane':plan['cargo'][0]['lane'],'result_records':rawplacements}]
        loads=[]
        actual_events = shipment['cost_record']['actual_events']
        times = {e['kind']:e['at'] for e in actual_events}
        placed = {e['cargo_id']:e['at'] for e in actual_events if e['kind']=='CARGO_PLACED'}
        for p in sorted(rawplacements,key=lambda p:p['load_seq']):
            unit=units[p['cargo_id']]
            placement={**p,'record_id':unit['cargo']['id'],'physical_id':unit['physical_id'],'ref':ref};placements.append(placement)
            if p['cargo_id'] not in placed:
                continue
            end=at(placed[p['cargo_id']])
            start=end-timedelta(seconds=cfg['operations']['load_seconds_per_hu'])
            sequence=len(actions)+1
            actions.append({'kind':'CARGO_LOADED','vehicle_id':unit['cargo']['lane']+'/'+vid,'cargo_id':unit['physical_id'],
                'started_at':start.isoformat(),'at':end.isoformat(),'load_seq':p['load_seq'],'sequence':sequence,'source':'COST_NATIVE_PLANNED_REPLAY'})
            loads.append({'cargo_id':unit['cargo']['id'],'physical_id':unit['physical_id'],'start':start.timestamp(),'end':end.timestamp(),
                'load_seq':p['load_seq'],'placement_ref':ref,'placement':placement,'source_sequence':sequence})
        departure = times.get('VEHICLE_DEPARTED') if shipment['status']=='DEPARTED' else None
        vehicles_out.append({'id':vid,'loads':loads,
            'load_start':at(times['HANDLING_STARTED']).timestamp() if 'HANDLING_STARTED' in times else None,
            'loaded_at':at(times['LOADING_COMPLETED']).timestamp() if 'LOADING_COMPLETED' in times else None,
            'departure':at(departure).timestamp() if departure else None,
            'departure_basis':{'service':'COST_NATIVE','timing':'显式仿真作业反馈','original_at':departure}})
        cents.append(shipment['cost_record']['actual'].get('payable_cents'))
    native_status=(terminal or {}).get('status','UNKNOWN')
    if not placements:
        ds=list(final.get('cost_decisions',{}).values()); native_status=ds[-1]['status'] if ds else native_status
    return {'status':'COMPUTED','strategy':'COST_NATIVE','actual_strategy':'COST_NATIVE','source_hashes':hashes,
        'vehicles':vehicles_out,'placements':placements,'geometry_versions':groups_out,'actions':actions,
        'native_status':native_status,
        'decisions':evidence,'costs':{'actual_payable_cents':sum(cents) if cents and all(c is not None for c in cents) else None},
        'native_directory':str(output/'native'),'terminal':terminal,'input_orders':len(groups),'input_physical_units':len(units)}
