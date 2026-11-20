"""Project actual physical-unit events onto the six-page workbench contract."""
from collections import defaultdict
from datetime import datetime
from math import prod

from cost_social_fleet import bundle, duration_cost
from .seven_baseline import VERSION, DAY, check, wait_fee
from .seven_resources import Site


def project(plan, rows, trace, frozen, origin):
    origin=int(datetime.fromisoformat(origin).timestamp())
    site=Site.load()
    cargo={};vehicles=[];tasks=[];events=[];placements=[];orders={o['id']:o for o in rows}
    costs=bundle()['contract']
    def event(kind,second,source='SIMULATION_RESULT',**fields):
        eid=f'E{len(events)+1:07}'
        events.append(dict(id=eid,kind=kind,at=origin+second,source_kind=source,**fields))
        return eid
    for r in plan['cargo']:
        o=orders[r['id']];stamp=origin+o['ready']
        admission=trace['admitted_at'].get(o['id'])
        cargo[o['id']]=dict(id=o['id'],order=o['id'],waybill=r.get('waybill'),lane=o['route'],quantity=o['pieces'],
            weight=o['kg'],volume=o['m3'],exception_reason=o['exception'],arrival=stamp,unloaded_at=stamp,move_start=stamp,
            stored_at=origin+(admission if admission is not None else 10*DAY),slot=[-36,1.2,0],slot_id='集货位',rack_id='集货区',
            zone=0,level=0,inbound_pieces=[],dimension_source='仿真装载单元尺寸')
        event('CARGO_ARRIVAL',o['ready'],cargo_id=o['id'])
        if o['exception']:event('MANUAL_REVIEW_WAIT',o['ready'],cargo_id=o['id'],reason={'WEIGHT':'平均单件重量超限','VOLUME':'平均单件体积超限','WEIGHT_VOLUME':'平均单件重量和体积超限'}[o['exception']])
    for d in trace['decisions']:
        if d['decision']=='WAIT':event('WAIT',d['at'],'DECISION',route=d['lane'],reason='预计集货收益大于新增搬运和暂存压力')
    for tr in trace['trips']:
        a=tr.get('actual')
        if not a:continue
        truck=tr['vehicle'];id_=tr['id'];common={'vehicle_id':id_,'route':tr['lane']}
        event('CALLED',tr['request'],'DECISION',reason='整票试装通过，已锁定车型、设备和月台',**common)
        event('VEHICLE_ARRIVAL',a['arrival'],**common)
        event('DOCK_READY',a['docked'],**common)
        event('START',a['start'],'DECISION',reason='开始执行已预约装序',**common)
        event('LOADING_COMPLETED',a['loaded'],**common);event('DEPARTURE',a['depart'],**common)
        fees={'transport':tr['quote_cents'],'wait':wait_fee(a['arrival'],a['start']),
              'forklift':duration_cost(a['busy'],costs['forklift_rate_cents_per_hour']),'labor':0}
        event('COST_BOOKED',max(a['depart'],max(t['end'] for t in a['tasks'])),reason=f"运输、等待、设备和人工共 {sum(fees.values())/100:.2f} 元",**common)
        landed={u:(pick,end,start,drop) for u,pick,end,start,drop in a['landed']}
        loads=[]
        for task in a['tasks']:
            path=task['path'];kind=task['kind']
            tasks.append(dict(id=f'A{len(tasks)+1:06}',forklift_id=task['device'],cargo_id=task['order'] or '',
                origin=path[0],target=path[-1],home=path[0],path=path,kind=kind,start=origin+task['start'],
                end=origin+task['end'],reverse_legs=list(range(len(path)-1)) if kind=='RETURN' else None,carrying=kind in ('FEED','LOAD'),physical_id=task['unit'],vehicle_id=id_,dock=a['dock']))
        load_paths={t['unit']:t['path'] for t in a['tasks'] if t['kind']=='LOAD'}
        for p in tr['places']:
            uid=p['unit'];order=p['order'];row=cargo[order];slot=site.slots[tr['slots'][uid]]
            pick,feed,start,drop=landed[uid];seq=p['seq'];dims=[p[k] for k in 'lwh']
            row['vehicle_id']=id_;row['slot']=slot;row['pick_start']=min(origin+pick,row.get('pick_start',float('inf')))
            row['load_start']=min(origin+start,row.get('load_start',float('inf')));row['loaded_at']=max(origin+drop,row.get('loaded_at',0))
            row['inbound_pieces'].append(dict(physical_id=uid,stage=slot,receive=slot,staged_at=row['stored_at'],size=dims))
            fields=dict(cargo_id=order,physical_id=uid,load_seq=seq,**common)
            event('FEED_PICKED',pick,**fields);event('B2_DROPPED',feed,**fields);event('LOAD',start,**fields);eid=event('LOADED',drop,**fields)
            raw=dict(record_id=order,physical_id=uid,vehicle_id=id_,orientation=0,
                     **{k:100*p[k] for k in 'xyz'},**{'dim_'+k:100*p[d] for k,d in zip('xyz','lwh')})
            placements.append(raw)
            loads.append(dict(cargo_id=order,physical_id=uid,load_seq=seq,placement=raw,event_id=eid,
                placement_ref=f'{id_}/{seq}',source_dimensions=dims,unit_weight=p['kg'],unit_volume=prod(dims),
                start=origin+start,end=origin+drop,b2_from=origin+feed,b2_until=origin+start,b2_position=site.handoff[a['dock']],transfer_path=load_paths[uid]))
        vehicles.append(dict(id=id_,lane=tr['lane'],type=truck['label'],inner_m=truck['inner_m'],max_weight=truck['max_weight_kg'],
            max_volume=truck['volume_m3'],dock=a['dock'],arrival=origin+a['arrival'],dock_start=origin+a['docked'],
            dock_ready=origin+a['start'],load_start=origin+a['start'],loaded_at=origin+a['loaded'],departure=origin+a['depart'],
            trip_weight=sum(orders[o]['kg'] for o in tr['orders']),trip_volume=sum(orders[o]['m3'] for o in tr['orders']),
            requested_at=origin+tr['request'],appointment=origin+tr['appointment'],estimated_cost_cents=tr['estimated_cost_cents'],
            booking_id=tr['booking_id'],settlement=fees,loads=loads))
    m=trace['metrics']
    check(sum(sum(v['settlement'].values()) for v in vehicles)==m['known_cost_cents'],'回放结算不一致')
    return dict(scope=VERSION,filename=plan['filename'],source_label='七月台候选仿真',version=VERSION,
        start=origin,end=origin+9*DAY,zones=1,events=sorted(events,key=lambda x:(x['at'],x['id'])),
        tasks=tasks,cargo=list(cargo.values()),vehicles=vehicles,conflicts=[],
        params=dict(storage_mode='direct',forklifts=frozen['fleet'],unload_seconds=5,putaway_seconds=5,pick_seconds=5),
        business=dict(status='COMPUTED',strategy=VERSION,strategy_version='1.1',placements=placements,
                      seven=dict(metrics=m,resource_config={**frozen,'entry_model':'straight-entry-v2'},exceptions=trace['exceptions'],
                                 unknown_costs=['货物等待','设备待命和购置','异常处置'],scope='机械作业仿真')))

