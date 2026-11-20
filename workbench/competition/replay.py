"""Map the experiment's recorded placements, departures and resource allocations to the viewer."""
import csv
import json
from datetime import datetime

from workbench.competition.input import CONTRACT, ECONOMIC_RULE, LANES, POLICIES, STANDARD_RULE, require
from workbench.competition.decision_evidence import decision_detail, decision_summary


def json_lines(path):
    with path.open(encoding='utf8') as f:
        for line in f:yield json.loads(line)


def csv_rows(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))


def project(out,plan,orders,base,strategy,key):
    by_order={r['id']:r for r in orders}
    cfg=json.loads((out/'config.json').read_text(encoding='utf8'))
    status=json.loads((out/'run_status.json').read_text(encoding='utf8'))
    require(cfg['strategy_identity']==strategy and status['status']=='COMPLETE','实验结果未完整返回')
    rule=cfg.get('dispatch_rule',STANDARD_RULE)
    reviews={r['decision_id']:r for r in json_lines(out/'financial.jsonl')} if rule==ECONOMIC_RULE else {}
    selections={r['decision']:r for r in json_lines(out/'topups.jsonl')} if rule==ECONOMIC_RULE else {}
    cargo={};units={};events=[];tasks=[];placements=[]
    def add(kind,at,source='SIMULATION_RESULT',**fields):
        eid=f'E{len(events)+1:07}'
        events.append(dict(id=eid,at=at,kind=kind,source_kind=source,**fields))
        return eid
    for c in plan['cargo']:
        o=by_order.get(c['id']);lane=c['lane'];t=int(datetime.fromisoformat(c['arrival']).timestamp())
        row=dict(id=c['id'],order=c['order'],waybill=c['waybill'],lane=lane,quantity=c['quantity'],weight=c['weight'],
                 volume=c['volume'],arrival=t,unloaded_at=t,move_start=t,stored_at=t,zone=0,level=0,
                 slot=[-24,1.2,-16+LANES.index(lane)*10],slot_id='线路集货区',rack_id='集货区',
                 dimension_source=c['dimension_source'],unload_seq=c['unload_seq'],inbound_pieces=[])
        for j,h in enumerate(o['hus'] if o else []):
            slot=[row['slot'][0]+(j%8)*1.25,1.2,row['slot'][2]]
            row['inbound_pieces'].append(dict(physical_id=h['id'],stage=slot,receive=slot,staged_at=t,size=[h['l'],h['w'],h['h']],dimension_source=h['dimension_source'],packaging_kind=h['packaging_kind']))
            units[h['id']]=(h,slot)
        if not o:row['exception_reason']='缺少有效体积'
        cargo[c['id']]=row;add('CARGO_ARRIVAL',t,cargo_id=c['id'])
    trip_rows=csv_rows(out/'trips.csv');trips={}
    require(cfg.get('resource_profile')=='four-dock-relay-v1','缺少月台双叉车记录')
    for r in trip_rows:
        vid=r['vehicle_id']+' · '+r['trip_id']
        spec=cfg['truck_specs'][r['vehicle_type']]
        trips[r['trip_id']]=dict(id=vid,lane=r['route'],type=spec['type'],
            inner_m=[spec[k]/100 for k in ('length_cm','width_cm','height_cm')],
            max_weight=spec['max_kg'],max_volume=spec['rated_m3'],effective_volume=spec['max_m3'],
            trip_weight=float(r['kg']),trip_volume=float(r['m3']),dock=0,arrival=base+int(r['arrived']),dock_start=base+int(r['start']),dock_ready=base+int(r['start']),
            load_start=base+int(r['start']),loaded_at=base+int(r['load_end']) if r['load_end'] else None,
            departure=base+int(r['depart']) if r['depart'] else None,requested_at=base+int(r['called']),loads=[])
    for e in json_lines(out/'events.jsonl'):
        t=base+e['t'];kind=e['kind'];tid=e.get('trip_id');v=trips.get(tid)
        if not v:
            if kind=='RESOURCE_BLOCK' and e.get('reason')=='NO_FEASIBLE_BOOKING_LOAD':
                add(kind,t,route=e['route'],reason='整票试装未找到可行摆位，暂缓叫车')
            continue
        if kind=='RESOURCE_ACQUIRED':
            if e['pool']=='dock':v['dock']=e['unit']
        if kind=='CARGO_PLACED':
            h,slot=units[e['hu_id']];c=cargo[e['order_id']];seq=e['seq'];start=base+e['feed_start'];handoff=base+e['handoff']
            oid=c['id'];pid=h['id'];dock=v['dock'];dock_z=-18+(dock-1)*6
            exchange=[34,1.2,dock_z];target=[42.5,1.35,dock_z]
            f=dict(cargo_id=oid,physical_id=pid,vehicle_id=v['id'])
            add('LOAD',start,**f);eid=add('LOADED',t,**f)
            place={**e['placement'],'record_id':oid,'physical_id':pid}
            placements.append(place)
            v['loads'].append(dict(cargo_id=oid,physical_id=pid,load_seq=seq,start=start,end=t,placement=place,
                event_id=eid,placement_ref=tid+'/'+str(seq),unit_weight=h['kg'],unit_volume=h['l']*h['w']*h['h'],
                source_dimensions=[h['l'],h['w'],h['h']],packaging_kind=h['packaging_kind'],dimension_source=h['dimension_source'],
                unload_seq=h['unload_seq'],can_stack=h['can_stack'],fragile=h['fragile'],max_top_load_kg=h['max_top_load_kg'],transfer_path=[slot,exchange,target]))
            c['vehicle_id']=v['id'];c.setdefault('load_start',start);c.setdefault('pick_start',start);c['loaded_at']=t
            for kind,unit,begin,end,origin,destination in (
                    ('FEED',e['feeder_id'],start,handoff,slot,exchange),
                    ('LOAD_FROM_B2',e['loader_id'],handoff,t,exchange,target)):
                tasks.append(dict(id=kind+'-'+pid,kind=kind,forklift_id=f"FL-{unit:02d}",
                    start=begin,end=end,origin=origin,target=destination,home=exchange,
                    path=[origin,destination],carrying=True,dock=dock,**f))
    for v in trips.values():
        for kind,at in [('CALLED',v['requested_at']),('VEHICLE_ARRIVAL',v['arrival']),('DOCK_READY',v['dock_start']),
                        ('LOADING_COMPLETED',v['loaded_at']),('DEPARTURE',v['departure'])]:
            if at is not None:add(kind,at,vehicle_id=v['id'],route=v['lane'])
    native = {r['decision_id']: r for r in json_lines(out/'native.jsonl')}
    for d in json_lines(out/'decisions.jsonl'):
        action=d['action']
        if action not in ('WAIT','START'):continue
        tid=d.get('trip_id');v=trips.get(tid);fields={'vehicle_id':v['id']} if v else {}
        detail = decision_detail(d, native.get(d['decision_id']))
        if d['decision_id'] in reviews:
            review=reviews[d['decision_id']]
            receipts,quote,wait=(review[k] for k in ('ticket_freight_cents','quote_cents','wait_cents'))
            added=len(selections[d['decision_id']]['final_ids'])-len(selections[d['decision_id']]['base_ids'])
            age=(d['t']-review['oldest_ready'])/3600
            reason={'AGED_SERVICE':'最早入库的一票已等满 20 小时，按时效条件开装。',
                    'ECONOMICS_AND_CAPACITY':'重量或体积已达半车，预计贡献达到 3,000 元，提前开装。',
                    'WAIT':'本批尚未达到经营或时效条件，继续等货。'}[review['reason']]
            detail=dict(record=d['decision_id'],dispatch_rule=rule,trigger=review['reason'],base_order_ids=selections[d['decision_id']]['base_ids'],
                        evaluated_order_ids=selections[d['decision_id']]['final_ids'],ticket_freight_cents=receipts,
                        quote_cents=quote,wait_cents=wait,oldest_hours=age,
                        why=f"{reason} 本次评估 {review['selected']} 票，其中补配 {added} 票。整票运费 {receipts/100:,.2f} 元，{v['type'] if v else '候选车型'}仿真车费 {quote/100:,.2f} 元，已产生车辆等待费 {wait/100:,.2f} 元。")
            if v and action=='START':
                checks=review['rule_results']
                require(len(checks)==14 and {c['rule_id'] for c in checks}=={f'R{i:03}' for i in range(1,15)},'缺少最终车次的规则明细')
                r009=next(c for c in checks if c['rule_id']=='R009')
                v['rule_results']=checks
                v['blocking_pairs']=sum(r['pair_count'] for r in r009['violations'])
                v['dispatch_economics']=dict(trigger=review['reason'],receipt_cents=receipts,transport_cents=quote,
                                             wait_cents=wait,contribution_cents=receipts-quote-wait)
        if detail:
            fields['decision_detail'] = detail
        add(action,base+d['t'],'DECISION',route=d['route'],reason=decision_summary(d),**fields)
    costs=csv_rows(out/'costs.csv')
    cents=sum(int(c['amount_cents']) for c in costs)
    transport=sum(int(c['amount_cents']) for c in costs if c['component']=='TRANSPORT')
    terminal_orders=csv_rows(out/'orders.csv')
    cutoff_shipped=sum(bool(row['depart']) and int(row['depart'])<21*86400 for row in terminal_orders)
    within48=sum(bool(row['depart']) and int(row['depart'])-int(row['ready'])<=48*3600 for row in terminal_orders)
    cap=cfg['vehicles_per_home']
    fleet_limit=None if cap is None else cap*len(cfg['route_ring'])
    booked=status['event_counts'].get('CALLED',0)
    fleet=booked if fleet_limit is None else fleet_limit
    experiment=dict(tariff=cfg['tariff'],truck_specs=cfg['truck_specs'],fleet=fleet,fleet_limit=fleet_limit,fleet_scenario=cfg['scenario'],days=21,docks=cfg['docks'],dock_by_route=cfg['dock_by_route'],forklifts_per_dock=cfg['forklifts_per_dock'],admitted=len(cargo),unit_count=len(units),
                    shipped=status['completed'],pending=len(cargo)-status['completed'],cutoff_pending=len(cargo)-cutoff_shipped,trips=status['trips'],
                    total=cents/100,transport=transport/100,wait=(cents-transport)/100,within48=within48)
    metrics=dict(resource_profile=cfg['resource_profile'],dispatch_rule=rule,orders=len(cargo),shipped=status['completed'],trips=status['trips'],units=len(placements),cost_cents=cents,
                 pending=len(cargo)-status['completed'],fleet=fleet,fleet_limit=fleet_limit,fleet_scenario=cfg['scenario'],order_hash=cfg['order_sha256'])
    if rule==ECONOMIC_RULE:
        dispatched=[v for v in trips.values() if v['departure'] is not None]
        revenue=sum(v['dispatch_economics']['receipt_cents'] for v in dispatched)
        metrics.update(tariff_version=cfg['tariff']['version'],vehicle_types_used={k:sum(v['type']==k for v in dispatched) for k in cfg['truck_specs']},
                       blocking_pairs=sum(v['blocking_pairs'] for v in dispatched),receipt_cents=revenue,contribution_cents=revenue-cents,
                       volume_pct=sum(v['trip_volume']/v['effective_volume'] for v in dispatched)*100/len(dispatched) if dispatched else None,
                       weight_pct=sum(v['trip_weight']/v['max_weight'] for v in dispatched)*100/len(dispatched) if dispatched else None,
                       loss_trips=sum(v['dispatch_economics']['contribution_cents']<0 for v in dispatched))
    require(len(placements)==status['event_counts'].get('CARGO_PLACED',0),'装载位置与事件数不符')
    return dict(key=key,run_id=key,dataset_id=plan['dataset_id'],filename=plan['filename'],source_label='四方向实验仿真',
        scope='FOUR_LANE_EXPERIMENT',start=base,end=base+status['horizon'],zones=1,events=sorted(events,key=lambda e:(e['at'],e['id'])),
        vehicles=list(trips.values()),cargo=list(cargo.values()),tasks=tasks,conflicts=[],
        params=dict(storage_mode='direct',forklifts=cfg['forklifts_day_night'][0],unload_seconds=0,putaway_seconds=0,pick_seconds=cfg['loading_seconds_per_hu']),
        business=dict(status='COMPUTED',geometry_contract=CONTRACT,strategy=POLICIES[strategy][0],strategy_version=strategy,placements=placements,
            experiment=experiment,competition=dict(resource_profile=cfg['resource_profile'],dispatch_rule=rule,version=strategy,metrics=metrics,engine_sha=cfg['engine_sha256'],policy_sha=cfg['policy_sha256'],check='PASS',
                             call_mode=cfg['call_mode'],scenario=cfg['scenario'])))

