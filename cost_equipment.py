"""Single-dock, two-device execution schedule for accepted COST placements."""
from datetime import datetime
from math import ceil, isfinite

DEFAULT_EQUIPMENT = {
    'basis': 'SCENARIO_DESIGN', 'feeder_mps': 1.2, 'loader_mps': 0.8,
    'pick_seconds': 5, 'handoff_seconds': 4, 'place_seconds': 6,
    'dock_setup_seconds': 12, 'departure_check_seconds': 20, 'b2_capacity': 1,
}
DOCK_Z = -18
DOOR_X = 42.5


def validate_equipment(config, warehouse):
    if not isinstance(config, dict) or config.keys() != DEFAULT_EQUIPMENT.keys():
        raise ValueError('设备排程参数不完整')
    if config['basis'] != 'SCENARIO_DESIGN' or warehouse['storage_mode'] != 'direct' or warehouse['forklifts'] not in (2,3):
        raise ValueError('首版设备排程须使用合成节拍、直发暂存及两至三台设备')
    for key in ('feeder_mps', 'loader_mps'):
        value = config[key]
        if type(value) not in (int, float) or not isfinite(value) or not .05 <= value <= 5:
            raise ValueError(key + ' 须为 0.05–5 m/s')
    for key in ('pick_seconds','handoff_seconds','place_seconds','dock_setup_seconds','departure_check_seconds'):
        if type(config[key]) is not int or not 1 <= config[key] <= 3600:
            raise ValueError(key + ' 须为 1–3600 整数秒')
    if type(config['b2_capacity']) is not int or not 1 <= config['b2_capacity'] <= 2:
        raise ValueError('B2 须为 1–2 个缓存位')


def stage_slot(index):
    return [32 + (index // 3) * 2, 1.2, DOCK_Z + ((index % 3) - 1) * 1.8]


def epoch(value):
    return datetime.fromisoformat(value).timestamp()


def route(a, b):
    return [a, [a[0], a[1], b[2]], b]


def path_length(points):
    return sum(sum(abs(x-y) for x,y in zip(a,b)) for a,b in zip(points,points[1:]))


def duration(points, speed):
    return max(1, ceil(path_length(points)/speed))


FEEDER_HOME = [30, 1.2, DOCK_Z+4]
LOADER_STOP = 39.75


# Site layout: a north-facing access aisle for each row and a shared spine.
# Points describe the load contact position, so moves out of a bay reverse
# until the forklift is clear of adjacent cargo.
STAGING_LAYOUT = 'three-access-aisles-v1'
STAGING_ROWS = (-21, -9, 3)
STAGING_FIRST_X = 24
STAGING_LAST_X = -24
STAGING_SLOT_LIMIT = 52
STAGING_AISLE_OFFSET = 5.5
RECEIVING_BAY = [30, 1.2, 15]


def aisle_positions(max_footprint):
    pitch = max(2.6, max_footprint + .4)
    if max_footprint > 3.5:
        raise ValueError('本站点暂存通道仅支持平面单边不超过 3.5 米的货物')
    columns = int((STAGING_FIRST_X - STAGING_LAST_X) / pitch) + 1
    return [[STAGING_FIRST_X - column * pitch, 1.2, z]
            for column in range(columns) for z in STAGING_ROWS][:STAGING_SLOT_LIMIT]


def stage_access(slot):
    x, y, z = slot
    aisle = z + STAGING_AISLE_OFFSET
    return [[FEEDER_HOME[0], y, aisle], [x, y, aisle], slot]


def clean_path(points):
    return [point for index, point in enumerate(points) if not index or point != points[index-1]]


def receiving_positions(index,cell):
    col,row=index%3,index//3
    return [26-row*cell,1.2,DOCK_Z+7+col*cell], [34-row*cell,1.2,DOCK_Z-1-col*cell]


def fits_layout(receive,stage):
    return min(receive[0],stage[0])>=-37 and receive[2]<=23 and stage[2]>=-23


def layout_issues(plan):
    from dispatch_inputs import cargo_size
    count=sum(c['quantity'] for c in plan['cargo'])
    cell=max(1.8,max(max(cargo_size(c)[0][:2]) for c in plan['cargo'])+.2)
    invalid=sum(not fits_layout(*receiving_positions(i,cell)) for i in range(count))
    return [{'code':'STAGING_LAYOUT_CAPACITY','message':f'当前固定收货／暂存布局有 {invalid:,}/{count:,} 件货位越界，需启用滚动货位分配。'}] if invalid else []


def inbound_schedule(units, cfg, warehouse):
    """Plan physical receiving work independently of the dispatch winner."""
    equipment = cfg['operations']['equipment_schedule']
    tasks, events, pieces, busy = [], [], {}, []
    free = float('-inf')
    ordered = sorted(units.items(), key=lambda x: (epoch(x[1]['cargo']['arrival']), x[1]['cargo']['row'], x[0]))
    cell=max(1.8,max(max(x['size'][0][:2]) for x in units.values())+.2)
    for i,(uid,u) in enumerate(ordered):
        c=u['cargo']
        receive,stage=receiving_positions(i,cell)
        if not fits_layout(receive,stage):
            raise ValueError('收货/集货货位不足，请缩小此隔离场景')
        fields=dict(physical_id=u['physical_id'],cargo_id=c['id'],order_id=u['order_id'])
        paths=[('RECEIVE_APPROACH',[FEEDER_HOME,receive],False),
               ('RECEIVE_PICK',[receive,receive],False),
               ('RECEIVE_TO_STAGE',[receive,stage],True),
               ('RECEIVE_SETDOWN',[stage,stage],True),
               ('RECEIVE_RETURN',[stage,FEEDER_HOME],False)]
        ready=epoch(c['arrival'])+warehouse['unload_seconds']
        start=clock=max(free,ready)
        for kind,path,carrying in paths:
            seconds=equipment['pick_seconds'] if kind=='RECEIVE_PICK' else equipment['handoff_seconds'] if kind=='RECEIVE_SETDOWN' else duration(path,equipment['feeder_mps'])
            tasks.append(dict(id=f'INBOUND-{len(tasks)+1:04}',kind=kind,forklift_id='FL-01',
                path=path,origin=path[0],target=path[-1],home=path[0],start=clock,end=clock+seconds,
                carrying=carrying,provenance='DERIVED_MOTION',**fields))
            if kind=='RECEIVE_TO_STAGE':events.append(dict(kind=kind,at=clock,**fields))
            clock+=seconds
            if kind=='RECEIVE_SETDOWN':
                events.append(dict(kind='PIECE_STAGED',at=clock,**fields))
                pieces[uid]=dict(**fields,receive=receive,stage=stage,staged_at=clock,size=list(u['size'][0]))
        busy.append((start,clock))
        free=clock
    return dict(tasks=tasks,events=events,pieces=pieces,busy=busy)


class EquipmentConflict(ValueError):
    def __init__(self, code, **detail):
        self.code = code
        self.detail = detail
        super().__init__(code)


def _overlapping_interval(intervals, start, end):
    return next(((a,b) for a,b in intervals if a<end and start<b), None)


def schedule(trip, units, slots, cfg, warehouse, dock_free, decision_id, feeder_busy=(), *,
             dock=1, shared_free=None, shared_bookings=None, manual_bookings=()):
    """Build a complete schedule before reserving anything."""
    terms = cfg['operations']
    equipment = terms['equipment_schedule']
    vehicle = cfg['vehicles'][trip['vehicle_id']]
    begin = max(epoch(trip['start_at']), dock_free)
    dock_ready = begin + equipment['dock_setup_seconds']
    dual=shared_free is not None
    dock_z=DOCK_Z+(dock-1)*6
    loader_id='FL-03' if dock!=1 else 'FL-02'
    feeder_home, loader_home = FEEDER_HOME, [39,1.2,dock_z]
    feeder_free = loader_free = begin
    b2_free = [begin] * equipment['b2_capacity']
    handoff = []
    corridor = []
    piece_calendar = shared_bookings is not None
    aisle_layout = (cfg.get('site_profile') or {}).get('staging_layout') == STAGING_LAYOUT
    tasks, events, pieces = [], [], {}
    manual=terms.get('manual_assist');manual_tasks=[]
    def reserve_manual(earliest,length,kind,**fields):
        start=earliest
        for a,b in sorted([*manual_bookings,*[(t['start'],t['end']) for t in manual_tasks]]):
            if start+length<=a:break
            if start<b:start=b
        manual_tasks.append(dict(resource_id='ASSISTANT-01',kind=kind,start=start,end=start+length,mode='SIMULATION',vehicle_id=trip['vehicle_id'],dock=dock,**fields))
        return start,start+length
    trip_info = {'vehicle_id':trip['vehicle_id'], 'decision_id':decision_id, 'dock':dock}

    def event(kind, stamp, **fields):
        events.append(dict(kind=kind, at=stamp, **trip_info, **fields))

    def reserve_handoff(earliest, length):
        start = earliest
        for a,b in sorted(handoff):
            if start + length <= a:
                break
            if start < b:
                start = b
        handoff.append((start,start+length))
        return start

    def task(kind, device, path, start, end, carrying, fields, reverse_legs=None):
        tasks.append(dict(id=f'{decision_id}-OP{len(tasks)+1:04}', kind=kind, forklift_id=device,
                          path=path, origin=path[0], target=path[-1], home=path[0],
                          start=start,end=end,carrying=carrying,provenance='DERIVED_MOTION',
                          **({'reverse_legs':reverse_legs} if reverse_legs is not None else {}), **fields))

    event('DOCK_APPROACH', begin)
    event('DOCK_READY', dock_ready)
    for p in sorted(trip['placements'],key=lambda row:row['load_seq']):
        unit=units[p['cargo_id']]
        cargo=unit['cargo']
        if manual and unit['size'][1]>manual['forklift_max_kg']:raise EquipmentConflict('FORKLIFT_OVERWEIGHT',unit=cargo['id'],gross_kg=unit['size'][1])
        fields=dict(trip_info,physical_id=unit['physical_id'],cargo_id=cargo['id'],
                    order_id=unit['order_id'],load_seq=p['load_seq'])
        slot=min(range(len(b2_free)),key=lambda i:(b2_free[i],i))
        b2=[38,1.2,DOCK_Z+2.4+slot*1.8]
        origin=slots[p['cargo_id']]
        ready=max(epoch(cfg['orders'][unit['order_id']]['ready_at']),epoch(cargo['arrival'])+warehouse['unload_seconds'])
        feed_start=max(begin,ready,feeder_free,b2_free[slot])
        if not piece_calendar and feed_start>max(begin,ready):
            event('EQUIPMENT_WAIT',max(begin,ready),until=feed_start,
                  reason='B2_FULL' if b2_free[slot]>max(begin,ready,feeder_free) else 'FEEDER_BUSY',
                  **{k:v for k,v in fields.items() if k not in trip_info})
        if aisle_layout:
            access=stage_access(origin)
            cross=[feeder_home[0], b2[1], b2[2]]
            to_cargo=clean_path([feeder_home,*access])
            to_b2=clean_path([*reversed(access),cross,b2])
            feeder_return=clean_path([b2,cross,feeder_home])
        else:
            to_cargo=route(feeder_home,origin)
            to_b2=route(origin,b2)
            feeder_return=route(b2,feeder_home)
        approach_time=duration(to_cargo,equipment['feeder_mps'])+equipment['pick_seconds']
        if dual:
            # The feeder can approach the gate on its own side while the
            # preceding loader clears B2. Only the short gate-to-B2 leg
            # requires the shared corridor.
            gate=[33,b2[1],b2[2]]
            prefix=clean_path([*to_b2[:-1],gate])
            prefix_seconds=duration(prefix,equipment['feeder_mps'])
            to_b2=[gate,b2]
        else:
            prefix_seconds=0
        outbound_seconds=duration(to_b2,equipment['feeder_mps'])
        return_seconds=duration(feeder_return,equipment['feeder_mps'])
        shared_return=ceil(return_seconds*path_length([b2,gate])/path_length(feeder_return)) if dual else return_seconds
        loader_approach=route(loader_home,b2)
        approach_seconds=duration(loader_approach,equipment['loader_mps'])
        # The dock-side loader hands off to a low-profile in-trailer transfer.
        # Its body and mast remain behind the dock safety line.
        target=[LOADER_STOP,1.2,dock_z]
        branch=[b2[0],b2[1],-9] if dual and dock!=1 else [b2[0],b2[1],dock_z]
        into_truck=clean_path([b2,branch,[b2[0],b2[1],dock_z],target])
        retract=[target,loader_home]
        cargo_path=[*into_truck[:-1],[DOOR_X+(p['dim_x']/2)/100,1.35,dock_z],
                    [DOOR_X+(p['x']+p['dim_x']/2)/100,1.35+(p['z']/100),dock_z]]
        if (cfg.get('site_profile') or {}).get('lateral_balance'):
            # Align and lift at the doorway before advancing over the stack.
            # A diagonal ascent can pass through boxes already on the floor.
            width=trip['vehicle']['inner_width_cm']/100
            cargo_z=dock_z+width/2-(p['y']+p['dim_y']/2)/100
            entry_x,entry_y,_=cargo_path[-2]
            place_x,place_y,_=cargo_path[-1]
            cargo_path=clean_path([*cargo_path[:-1],[entry_x,entry_y,cargo_z],
                                   [entry_x,place_y,cargo_z],[place_x,place_y,cargo_z]])
        insert_seconds=max(duration(into_truck,equipment['loader_mps']),duration(cargo_path,equipment['loader_mps']))
        retract_seconds=duration(retract,equipment['loader_mps'])
        cross_length=outbound_seconds+equipment['handoff_seconds']+shared_return
        total_feed_return=outbound_seconds+equipment['handoff_seconds']+return_seconds
        if dual:
            insert_length=path_length(into_truck)
            exit_length=path_length([b2,branch])
            exit_seconds=ceil(insert_seconds*exit_length/insert_length) if dock!=1 else insert_seconds
        # A committed booking can be bypassed only if the complete pickup and
        # handoff fit in a gap. A candidate never moves a committed booking.
        if piece_calendar:
            lead=approach_time+prefix_seconds
            first_feed=max(begin,ready,feeder_free)
            feed_start=max(first_feed, max(dock_ready,loader_free)-lead-cross_length)
            queue_reason='LOADER_BUSY'
            while True:
                cross_start=feed_start+lead
                loader_at=max(cross_start+cross_length,dock_ready,loader_free)
                corridor_end=loader_at+approach_seconds+equipment['handoff_seconds']+exit_seconds
                busy=_overlapping_interval(feeder_busy,feed_start,cross_start+total_feed_return)
                if busy:
                    feed_start=busy[1]
                    queue_reason='FEEDER_BUSY'
                    continue
                busy=_overlapping_interval([*shared_bookings,*corridor],cross_start,corridor_end)
                if busy:
                    feed_start=max(feed_start,busy[1]-lead)
                    queue_reason='HANDOFF_BUSY'
                    continue
                break
            if feed_start>first_feed:
                event('EQUIPMENT_WAIT',first_feed,until=feed_start,reason=queue_reason,
                      **{k:v for k,v in fields.items() if k not in trip_info})
            picked=feed_start+approach_time
            gate_arrival=picked+prefix_seconds
        else:
            while True:
                picked=feed_start+approach_time
                gate_arrival=picked+prefix_seconds
                cross_start=reserve_handoff(max(gate_arrival,shared_free) if dual else picked,cross_length)
                collision=_overlapping_interval(feeder_busy,feed_start,cross_start+total_feed_return)
                if collision is None: break
                handoff.remove((cross_start,cross_start+cross_length))
                feed_start=collision[1]
        reached=picked-equipment['pick_seconds']
        reached_b2=cross_start+outbound_seconds
        drop=reached_b2+equipment['handoff_seconds']
        feeder_free=drop+return_seconds
        if cross_start>gate_arrival:
            event('EQUIPMENT_WAIT',gate_arrival,until=cross_start,reason='HANDOFF_BUSY',
                  physical_id=unit['physical_id'],cargo_id=cargo['id'])
        task('FEED_APPROACH','FL-01',to_cargo,feed_start,reached,False,fields)
        task('FEED_PICK','FL-01',[origin,origin],reached,picked,False,fields)
        if dual:
            task('FEED_TO_CORRIDOR','FL-01',prefix,picked,gate_arrival,True,fields,[0])
        if cross_start>gate_arrival:
            point=to_b2[0]
            task('FEED_WAIT','FL-01',[point,point],gate_arrival,cross_start,True,fields)
        task('FEED_TO_B2','FL-01',to_b2,cross_start,reached_b2,True,fields,
             [0] if aisle_layout and not dual else None)
        task('FEED_HANDOFF','FL-01',[b2,b2],reached_b2,drop,True,fields)
        task('FEED_RETURN','FL-01',feeder_return,drop,feeder_free,False,fields,[0] if aisle_layout else None)
        earliest=max(loader_free,dock_ready,drop)
        if piece_calendar:
            approach=loader_at
        elif dual:
            approach=reserve_handoff(earliest,approach_seconds+equipment['handoff_seconds']+exit_seconds)
        else:
            approach=reserve_handoff(earliest,approach_seconds+equipment['handoff_seconds']+
                                     insert_seconds+equipment['place_seconds']+retract_seconds)
        if approach>earliest:
            event('EQUIPMENT_WAIT',earliest,until=approach,reason='HANDOFF_BUSY',
                  physical_id=unit['physical_id'],cargo_id=cargo['id'])
        arrival_at_b2=approach+approach_seconds
        load_start=arrival_at_b2+equipment['handoff_seconds']
        b2_free[slot]=load_start
        if dual:
            shared_free=load_start+exit_seconds
            corridor.append((cross_start,shared_free))
        insert_done=load_start+insert_seconds
        placed=insert_done+equipment['place_seconds']
        loader_free=placed+retract_seconds
        task('LOADER_APPROACH',loader_id,loader_approach,approach,arrival_at_b2,False,fields)
        task('LOADER_HANDOFF',loader_id,[b2,b2],arrival_at_b2,load_start,False,fields)
        task('LOAD_FROM_B2',loader_id,into_truck,load_start,insert_done,True,fields,
             [0] if dual and dock!=1 else None)
        task('LOAD_PLACE',loader_id,[target,target],insert_done,placed,True,fields)
        task('LOADER_RETURN',loader_id,retract,placed,loader_free,False,fields)
        if manual:
            cleared=loader_free
            review_start,review_end=reserve_manual(cleared,manual['unit_review_seconds'],'MANUAL_UNIT_REVIEW',unit_id=cargo['id'])
            event('MANUAL_REVIEW_WAIT',cleared,until=review_start,cargo_id=cargo['id'])
            event('MANUAL_REVIEW_STARTED',review_start,until=review_end,cargo_id=cargo['id'])
            event('MANUAL_REVIEW_COMPLETED',review_end,cargo_id=cargo['id'])
            loader_free=review_end
        piece_fields={k:v for k,v in fields.items() if k not in trip_info}
        if dual:
            event('SHARED_CORRIDOR_ACQUIRED',cross_start,**piece_fields)
            event('SHARED_CORRIDOR_RELEASED',shared_free,**piece_fields)
        event('FEED_PICKED',picked,**piece_fields)
        event('B2_DROPPED',drop,b2_slot=slot+1,**piece_fields)
        event('B2_PICKED',load_start,b2_slot=slot+1,**piece_fields)
        event('PIECE_PLACED',placed,**piece_fields)
        pieces[p['cargo_id']]=dict(load_start=load_start,placed=placed,b2_from=drop,b2_until=load_start,b2_position=b2,
            **({'transfer_path':cargo_path} if dual else {}))
    handling=min(row['load_start'] for row in pieces.values())
    complete=loader_free
    if manual:
        secured_from,secured_until=reserve_manual(max(complete,feeder_free),manual['securing_seconds'],'MANUAL_VEHICLE_SECURING')
        event('MANUAL_SECURING_STARTED',secured_from,until=secured_until)
        event('MANUAL_SECURING_COMPLETED',secured_until)
        departure=secured_until+equipment['departure_check_seconds']
        event('READY_TO_DEPART',departure)
    else:departure=max(complete+equipment['departure_check_seconds'],feeder_free)
    cutoff=min(epoch(cfg['horizon_end']),epoch(vehicle['window_end']),
               *(epoch(cfg['orders'][units[p['cargo_id']]['order_id']]['deadline']) for p in trip['placements']))
    if departure>cutoff:
        raise EquipmentConflict('EQUIPMENT_DEADLINE', departure=departure, cutoff=cutoff, late_seconds=departure-cutoff)
    lane=units[trip['placements'][0]['cargo_id']]['cargo']['lane']
    calendar=terms['resource_profile']
    pools={p['id']:p for p in calendar['pools']}
    windows=[terms['resource_windows'][lane]]+[pools[r['pool_id']]['windows'] for r in calendar['requirements'][lane]]
    if any(not any(epoch(w['start'])<=begin and departure<=epoch(w['end']) for w in group) for group in windows):
        raise EquipmentConflict('EQUIPMENT_RESOURCE_WINDOW', start=begin, departure=departure)
    event('DOCK_DEPARTURE_CHECK',secured_until if manual else complete,until=departure)
    event('DOCK_DEPARTED',departure)
    return dict(manual_tasks=manual_tasks,manual_seconds=sum(t['end']-t['start'] for t in manual_tasks),manual_cost_cents=ceil(sum(t['end']-t['start'] for t in manual_tasks)*(manual or {}).get('rate_cents_per_hour',0)/3600),dock=dock,shared_free=shared_free,feeder_free=feeder_free,corridor=corridor,dock_start=begin,dock_ready=dock_ready,handling=handling,complete=complete,departure=departure,
                tasks=tasks,events=sorted(events,key=lambda e:e['at']),pieces=pieces)
