
"""Deterministic bounded search for a single frozen COST-V2 COMPAT decision."""
from dataclasses import dataclass
from datetime import timedelta
from itertools import combinations
from copy import deepcopy
from time import monotonic

from src.loadagent.application.dispatch.cost_arrangements import summarize_rule_admission
from src.loadagent.application.realtime.calendar_resources import next_operation_resource_start
from src.loadagent.domain.business_contract import evaluate_inventory_pooling, verify_pooling_evidence
from src.loadagent.domain.cost_decision import at, liability_for_trip
from src.loadagent.domain.inventory import InventoryError, digest, require

from .compat_input import prepare, vehicle_volume_cm3


@dataclass(frozen=True)
class Node:
    pending: tuple
    vehicles: tuple
    cursor: object
    trips: tuple = ()
    path: tuple = ()
    cents: int = 0
    wait: float = 0

    def rank(self):
        return len(self.pending), self.cents, len(self.trips), self.wait, self.cursor, self.path

    def key(self):
        return self.pending, self.vehicles, self.cursor, self.path


def groups_for(pending, data):
    anchor = min(pending, key=lambda i: (data[i]['deadline'], data[i]['ready'], i))
    groups = []
    for size in range(min(4,len(pending)),0,-1):
        options = sorted(combinations(pending,size),key=lambda g:(anchor not in g,
            max(data[i]['ready'] for i in g), min(data[i]['deadline'] for i in g),g))
        groups.extend(options[:4])
    return groups


def optimize(snapshot, request, *, verify_layout, geometry_time_budget_seconds, beam_width=32,
             clock=monotonic, project_equipment=None, wall_deadline=None, geometry_cache=None):
    started = clock()
    common, data = prepare(snapshot, request)
    if data is None:
        return common
    req, now, horizon, profile, limits, pending, order_data, vehicles, lane, operations, settings, reserved_until = data
    rolling = bool(req.get('rolling_staging'))
    deadline = min(started + limits['seconds'], wall_deadline if wall_deadline is not None else float('inf'))
    if type(geometry_time_budget_seconds) not in (int, float) or geometry_time_budget_seconds <= 0:
        raise ValueError('COST_V2_GEOMETRY_BUDGET_REQUIRED')
    order_ids = tuple(pending)
    vehicles = sorted(vehicles, key=lambda v: (v['quote_cents'] is None, v['quote_cents'] or 0, v['vehicle_id']))
    by_vehicle = {v['vehicle_id']: v for v in vehicles}
    vehicle_volume = {vid:vehicle_volume_cm3(v) for vid,v in by_vehicle.items()}
    stats = {'states':0, 'candidate_count':0, 'geometry_attempts':0, 'geometry_timeouts':0,
             'geometry_cache_hits':0, 'beam_discarded':0, 'duplicate_states':0}
    reasons, gaps, seen = {'GROUP_CAP'}, {}, set()
    permissions, layouts = {}, {}
    if geometry_cache is not None:
        geometry_cache.setdefault('entries', {})
        geometry_cache.setdefault('max_entries', 64)
        for name in ('local_hits', 'cross_decision_hits', 'misses', 'evictions'):
            geometry_cache.setdefault(name, 0)
    equipment_conflicts = []
    unknown_cost = False
    best = None
    best_start = best_wait = None

    def reject(reason):
        gaps[reason] = gaps.get(reason, 0) + 1

    def stop():
        if clock() >= deadline:
            reasons.add('WALL_TIME')
        if stats['states'] >= limits['states']:
            reasons.add('STATE_CAP')
        if stats['candidate_count'] >= limits['candidates']:
            reasons.add('CANDIDATE_CAP')
        return bool(reasons & {'WALL_TIME', 'STATE_CAP', 'CANDIDATE_CAP'})

    def transitions(node):
        nonlocal unknown_cost
        groups = groups_for(node.pending, order_data)
        if rolling:
            actual = [oid for oid in node.pending if order_data[oid]['actual']]
            if not actual:
                return
            anchor = min(actual,key=lambda i:(order_data[i]['deadline'],order_data[i]['ready'],i))
            seed = (anchor,)
            groups = [seed, *(group for group in groups if group != seed and
                              any(order_data[i]['actual'] for i in group))]
        for group in groups:
            if stop():
                return
            if group not in permissions:
                permissions[group] = evaluate_inventory_pooling(snapshot, group, evaluated_at=now.isoformat(),
                                                               scenario_id=req['scenario_id'])
            permission = permissions[group]
            if permission['decision'] != 'ALLOW' or not permission['search_scope_allowed']:
                reject('POOL_'+permission['decision'] if permission['decision'] != 'ALLOW' else 'POOL_OUTSIDE_SCOPE')
                if permission['decision'] == 'UNKNOWN':
                    reasons.add('POOL_UNKNOWN')
                continue
            nodes = {row['order_id']:row['destination_id'] for row in permission['evaluated_orders']}
            cargo = [{**c,'destination':nodes[i],'actual_destination':nodes[i]} for i in group for c in order_data[i]['cargo']]
            load = len(cargo) * operations['load_seconds_per_hu']
            post = operations['departure_seconds']
            seconds = timedelta(seconds=load+post)
            ready = max(order_data[i]['ready'] for i in group)
            weight = sum(c['weight_kg'] for c in cargo)
            volume = sum(c['length_cm']*c['width_cm']*c['height_cm'] for c in cargo)
            for vid in node.vehicles:
                if stop():
                    return
                v = by_vehicle[vid]
                cap = vehicle_volume[vid]
                if weight > v['max_weight_kg']+1e-6 or volume > cap+1e-6:
                    reject('VEHICLE_CAPACITY')
                    continue
                actual = bool(v.get('arrived_at'))
                arrival = at(v.get('arrived_at') or v['expected_arrival_at'])
                if actual:
                    require(arrival <= now, 'FUTURE_VEHICLE_FACT')
                elif at(v['forecast_visible_at']) > now or arrival < now:
                    reject('VEHICLE_FORECAST_NOT_VISIBLE')
                    reasons.add('VISIBILITY_UNKNOWN')
                    continue
                begin = max(node.cursor, ready, arrival, at(v['window_start']), reserved_until)
                cutoff = min(horizon, at(v['window_end']), *(order_data[i]['deadline'] for i in group))
                starts = {begin}
                if not node.trips and not rolling:
                    starts.update(max(begin, now+timedelta(minutes=m)) for m in profile['wait_horizons_minutes'])
                visited_starts = set()
                for option in sorted(starts):
                    if stop():
                        return
                    stats['states'] += 1
                    if option + seconds > cutoff:
                        reject('SERVICE_OR_WINDOW_CUTOFF')
                        continue
                    start = next_operation_resource_start({'settings':settings,'vehicles':[]},lane,option,load,post)
                    if start is None or start + seconds > cutoff:
                        reject('RESOURCE_OR_DEADLINE')
                        continue
                    if start in visited_starts:
                        continue
                    visited_starts.add(start)
                    proof = verify_pooling_evidence(snapshot, group, permission, evaluated_at=start.isoformat(),
                                                    scenario_id=req['scenario_id'])
                    if not proof['valid']:
                        reject(proof.get('reason') or 'POOL_POLICY_AT_START')
                        continue
                    key = (group,vid)
                    geometry = layouts.get(key)
                    cache_key = None
                    if geometry is not None and geometry_cache is not None:
                        geometry_cache['local_hits'] += 1
                    if geometry is None and geometry_cache is not None:
                        # Full cargo and vehicle inputs make this proof key conservative.
                        # The cache is run-local, so layout policy and native identity are fixed.
                        cache_key = digest([group, vid, cargo, v])
                        cached = geometry_cache['entries'].get(cache_key)
                        if cached is not None:
                            geometry = deepcopy(cached)
                            layouts[key] = geometry
                            geometry_cache['cross_decision_hits'] += 1
                    if geometry is None:
                        if geometry_cache is not None:
                            geometry_cache['misses'] += 1
                        remaining = deadline-clock()
                        if remaining <= 0:
                            reasons.add('WALL_TIME')
                            return
                        stats['geometry_attempts'] += 1
                        try:
                            solved = verify_layout({'order_ids':list(group),'cargo':cargo}, [v],
                                geometry_time_budget_seconds=min(geometry_time_budget_seconds,remaining))
                            require(not solved['result'].get('time_budget_exhausted'), 'GEOMETRY_SEARCH_TIMEOUT')
                        except InventoryError as exc:
                            reject(exc.code)
                            reasons.add('GEOMETRY_UNPROVEN')
                            stats['geometry_timeouts'] += int(exc.code == 'GEOMETRY_SEARCH_TIMEOUT')
                            continue
                        geometry = {'placements':solved['placements'],'checks':solved['checks'],
                                    'solver_status':solved['result']['status'],
                                    'rule_admission':summarize_rule_admission(solved['checks'])}
                        if geometry['rule_admission']['admission_level'] not in ('CLEAR','WARN_ONLY'):
                            reject('GEOMETRY_RULE_ADMISSION')
                            reasons.add('GEOMETRY_UNPROVEN')
                            continue
                        refinement = solved['result'].get('metrics', {}).get('layout_refinement')
                        if refinement and refinement.get('policy'):
                            geometry['layout_refinement'] = {
                                k: refinement[k] for k in ('policy','status','reason') if k in refinement
                            }
                            if refinement.get('translations'):
                                geometry['layout_refinement']['translations'] = [
                                    {**row,'vehicle_id':solved['vehicle_alias'][row['vehicle_id']]}
                                    for row in refinement['translations']
                                ]
                        layouts[key] = geometry
                        if geometry_cache is not None:
                            entries = geometry_cache['entries']
                            entries[cache_key] = deepcopy(geometry)
                            while len(entries) > geometry_cache['max_entries']:
                                entries.pop(next(iter(entries)))
                                geometry_cache['evictions'] += 1
                    else:
                        stats['geometry_cache_hits'] += 1
                    if clock() >= deadline:
                        reasons.add('WALL_TIME')
                        return
                    end, depart = start+timedelta(seconds=load), start+seconds
                    rest = tuple(i for i in node.pending if i not in group)
                    path = node.path+((start.isoformat(),vid,group),)
                    tid = 'V2-'+digest([snapshot['revision'], path])[:20]+'/T'+str(len(path))
                    charge = arrival if v['charge_start_kind']=='VEHICLE_ARRIVED' else (
                        start if v['charge_start_kind']=='VEHICLE_COMMITTED' else at(v['charge_start_at']))
                    trip = {'trip_id':tid,'order_ids':list(group),'orders':{i:[c['cargo_id'] for c in order_data[i]['cargo']] for i in group},
                        'hu_ids':[c['cargo_id'] for c in cargo],'vehicle_id':vid,'vehicle':v,'lane':lane,
                        'destinations':sorted(set(nodes.values())),'quote_cents':v['quote_cents'],'quote_ref':v['quote_ref'],
                        'payee':v['payee'],'arrival_at':arrival.isoformat(),'charge_start_at':charge.isoformat(),
                        'commit_at':start.isoformat(),'ready_at':{i:order_data[i]['ready'].isoformat() for i in group},
                        'cargo_arrival_at':{i:order_data[i]['arrival'].isoformat() for i in group},
                        'all_actual':actual and all(order_data[i]['actual'] for i in group),
                        'start_at':start.isoformat(),'end_at':end.isoformat(),'departure_at':depart.isoformat(),
                        'latest_start_at':(cutoff-seconds).isoformat(),'resource_interval':[start.isoformat(),depart.isoformat()],
                        'resource_settings':settings,'service_status':'ON_TIME','remaining_order_ids':list(rest),
                        'permission_evaluation':permission,**geometry}
                    pricing_trip = trip
                    if project_equipment is not None:
                        try:
                            projected = project_equipment(trip)
                        except ValueError as exc:
                            if not hasattr(exc,'code') or not hasattr(exc,'detail'):
                                raise
                            reject(exc.code)
                            if len(equipment_conflicts)<64:
                                equipment_conflicts.append({'code':exc.code,'vehicle':vid,'orders':list(group),
                                                            'start_at':start.isoformat(),**exc.detail})
                            continue
                        trip.update(equipment_projection=projected,end_at=projected['complete'],
                                    departure_at=projected['departure'],
                                    resource_interval=[start.isoformat(),projected['departure']])
                        if dock:=projected.get('dock'):
                            base=settings['resource_profile']
                            default_dock=operations['working_docks'][0]
                            if dock not in operations['working_docks']:
                                raise ValueError('UNKNOWN_WORKING_DOCK')
                            requirements=[{**row,'pool_id':row['pool_id'].removesuffix(f'-D{default_dock}')+f'-D{dock}'}
                                          for row in base['requirements'][lane]]
                            trip['resource_settings']={**settings,'resource_profile':{
                                **base,'requirements':{**base['requirements'],lane:requirements}}}
                        if 'manual_cost_cents' in projected:trip.update(manual_cost_cents=projected['manual_cost_cents'],manual_seconds=projected['manual_seconds'])
                        depart=at(projected['departure'])
                        pricing_trip={**trip,'start_at':projected['handling']}
                    ledger = liability_for_trip(pricing_trip,profile,scenario_id=req['scenario_id'],
                        deadline_map={i:req['deadlines'][i] for i in group},observed_at=now.isoformat(),horizon_end=horizon.isoformat())
                    if ledger['increment_cents'] is None:
                        unknown_cost = True
                        reject('INCOMPLETE_COST')
                        continue
                    if clock() >= deadline:
                        reasons.add('WALL_TIME')
                        return
                    trip['cost_record'] = ledger
                    yield Node(rest,tuple(i for i in node.vehicles if i!=vid),depart,node.trips+(trip,),
                               path,node.cents+ledger['increment_cents'],node.wait+(at(pricing_trip['start_at'])-arrival).total_seconds())

    layer = [Node(order_ids,tuple(by_vehicle),now)]
    while layer and not stop():
        next_layer = []
        for node in layer:
            for child in transitions(node):
                key = child.key()
                if key in seen:
                    stats['duplicate_states'] += 1
                    continue
                seen.add(key)
                if rolling:
                    stats['candidate_count'] += 1
                    trip = child.trips[0]
                    if trip['all_actual'] and at(trip['start_at'])==now:
                        if best_start is None or child.rank()<best_start.rank():
                            best_start=child
                    elif best_wait is None or child.rank()<best_wait.rank():
                        best_wait=child
                elif not child.pending:
                    stats['candidate_count'] += 1
                    if best is None or (child.cents,len(child.trips),child.wait,child.path) < (
                            best.cents,len(best.trips),best.wait,best.path):
                        best = child
                elif len(child.pending)<=4*len(child.vehicles):
                    next_layer.append(child)
            if stop():
                break
        next_layer.sort(key=Node.rank)
        if len(next_layer)>beam_width:
            reasons.add('BEAM_WIDTH')
            stats['beam_discarded'] += len(next_layer)-beam_width
        layer = next_layer[:beam_width]

    if rolling:
        best=best_start or best_wait
        if best_start is not None and best_wait is not None:
            start_trip,wait_trip=best_start.trips[0],best_wait.trips[0]
            def volume_pct(trip):
                cm3=sum(c['length_cm']*c['width_cm']*c['height_cm']
                        for oid in trip['order_ids'] for c in order_data[oid]['cargo'])
                return 100*cm3/vehicle_volume[trip['vehicle_id']]

            delay=(at(wait_trip['start_at'])-now).total_seconds()
            departure=at(start_trip['departure_at'])
            fallback_cutoff=min(horizon,at(start_trip['vehicle']['window_end']),
                                *(order_data[i]['deadline'] for i in start_trip['order_ids']))
            starts=len(start_trip['order_ids'])
            waits=len(wait_trip['order_ids'])
            start_fill,wait_fill=volume_pct(start_trip),volume_pct(wait_trip)
            first_opportunity=max(at(start_trip['arrival_at']),*(order_data[i]['ready'] for i in start_trip['order_ids']))
            take_wait=(not wait_trip['all_actual'] and set(start_trip['order_ids'])<=set(wait_trip['order_ids'])
                       and waits>starts and 0<delay<=profile['general_review_seconds']
                       and at(wait_trip['start_at'])<=first_opportunity+timedelta(seconds=profile['general_review_seconds'])
                       and departure+timedelta(seconds=delay)<=fallback_cutoff
                       and wait_fill>=start_fill
                       and best_wait.cents*starts<=best_start.cents*waits)
            comparison={'start_orders':start_trip['order_ids'],'wait_orders':wait_trip['order_ids'],
                        'start_cents':best_start.cents,'wait_cents':best_wait.cents,'delay_seconds':delay,
                        'start_volume_pct':round(start_fill,3),'wait_volume_pct':round(wait_fill,3),
                        'selected':'WAIT_FOR_STAGING' if take_wait else 'START'}
            if take_wait:
                best=best_wait
            common['short_wait_comparison']=comparison
    common.update(search={**stats,'beam_width':beam_width,'seconds':clock()-started,'truncated':bool(reasons),
                           'truncation_reasons':sorted(reasons),'budget_limits':dict(limits),
                           'geometry_time_budget_seconds':geometry_time_budget_seconds},
                  rejection_counts=gaps,equipment_conflicts=equipment_conflicts,optimizer='COST_V2_BEAM')
    if unknown_cost and (not rolling or best is None):
        return {**common,'status':'INCOMPLETE_COST'}
    if best is None:
        status = 'SEARCH_TIMEOUT' if 'WALL_TIME' in reasons else ('SEARCH_UNKNOWN' if reasons else 'NO_FEASIBLE_ARRANGEMENT')
        return {**common,'status':status}
    first = best.trips[0]
    start = at(first['start_at'])
    action = 'START' if start==now and first['all_actual'] else 'WAIT'
    review = min(start,at(first['latest_start_at']),now+timedelta(seconds=profile['general_review_seconds']))
    if action=='WAIT' and review<=now:
        return {**common,'status':'SEARCH_UNKNOWN'}
    service_set=list(first['order_ids']) if rolling else list(order_ids)
    if rolling:
        common.update(service_set=service_set,deferred_orders=list(best.pending))
    wait_reason=('COST_V2_WAIT_FOR_STAGING' if rolling and not first['all_actual']
                 else 'COST_V2_COMPAT_CONDITIONAL_PLAN')
    winner = {'id':'V2-'+digest(best.path)[:20],'trips':list(best.trips),'status':'FEASIBLE',
              'increment_cents':best.cents,'service_set':service_set,'action':action,
              'remaining_orders':list(best.pending),'predicted_vehicle_wait_seconds':best.wait,
              'wait':{'wait_reason':wait_reason,'wait_objects':first['order_ids'],
                      'review_at':review.isoformat(),'latest_start_at':first['latest_start_at']}}
    return {**common,'status':'ADVICE_READY','economic_winner':winner['id'],'recommendation':winner,
            'candidates':[winner],'solution_status':'FEASIBLE_BOUNDED' if reasons else 'FEASIBLE'}

