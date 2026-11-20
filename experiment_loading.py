"""Vehicle-trip view of a reproduced four-lane experiment, in the native HU coordinate system."""
from math import prod
from datetime import datetime, timezone, timedelta

ORIENTATIONS = ('长×宽×高','宽×长×高','长×高×宽','高×长×宽','宽×高×长','高×宽×长')

def is_4l02_archive(model):
    return ((model or {}).get('scope') == 'FOUR_LANE_EXPERIMENT'
            and model.get('key') in ('RUN-4L02-S1', 'RUN-4L02-COST'))


def recorded_trip_view(model):
    """Read the two original 4L02 archives using their frozen single-model contract."""
    if not is_4l02_archive(model):
        return model
    cargo = {row['id']: row for row in model['cargo']}
    pieces = {row['id']: {p['physical_id']: p for p in row.get('inbound_pieces', [])}
              for row in model['cargo']}
    loaded_events = {(e.get('vehicle_id'), e.get('physical_id')): e['id']
                     for e in model['events'] if e['kind'] == 'LOADED'}
    trips = []
    for trip in model['vehicles']:
        loads = []
        members = {}
        for load in trip['loads']:
            cid, pid = load['cargo_id'], load['physical_id']
            members.setdefault(cid, set()).add(pid)
            loads.append({'source_dimensions': pieces[cid].get(pid, {}).get('size'),
                          'event_id': loaded_events.get((trip['id'], pid)), **load})
        complete = all(ids == pieces[cid].keys() for cid, ids in members.items())
        # Order weights and volumes can only be added for wholly represented records.
        totals = {field: sum(cargo[cid][field] for cid in members)
                  if complete and all(cargo[cid].get(field) is not None for cid in members) else None
                  for field in ('weight', 'volume')}
        prior = {'max_weight': 33000, 'max_volume': 101} if trip['type'] == '13.75米' else {
            'max_weight': None, 'max_volume': None}
        trips.append({**prior, 'trip_weight': totals['weight'], 'trip_volume': totals['volume'],
                      **trip, 'loads': loads})
    return {**model, 'vehicles': trips}


def is_experiment(model):
    return (model or {}).get('scope') == 'FOUR_LANE_EXPERIMENT' and (
        bool(model['business'].get('experiment')) or is_4l02_archive(model))

def vehicle_sources(plan, model):
    return model['vehicles'] if is_experiment(model) or (model or {}).get('scope')=='SOCIAL_SEVEN_V11' else plan['vehicles']

def trip_detail(dataset, key, trip, plan, model):
    by_id = {c['id']:c for c in plan['cargo']}
    vehicle = trip['id']
    facts = model['business']
    from workbench.competition.input import DIMENSIONED_CONTRACTS
    explicit=facts.get('geometry_contract') in DIMENSIONED_CONTRACTS
    legacy_geometry=not explicit and model.get('scope') in ('FOUR_LANE_EXPERIMENT','SOCIAL_SEVEN_V11')
    rows = []
    for l in trip['loads']:
        p = l['placement']
        c = by_id[l['cargo_id']]
        x,y,z = (p[a]/100 for a in ('x','y','z'))
        dx,dy,dz = (p[a]/100 for a in ('dim_x','dim_y','dim_z'))
        eid = l['event_id']
        rows.append(dict(id=key+'/'+l['placement_ref'],id_basis='原车次及装序',physical_id=l['physical_id'],
            cargo_id=c['id'],order_id=c['order'],waybill=c['waybill'],destination=c['province'],lane=c['lane'],quantity=c['quantity'],
            record_weight=c['weight'],record_volume=c['volume'],weight=l.get('unit_weight'),
            volume=prod(l['source_dimensions']) if l.get('source_dimensions') else None,
            source_dimensions=l['source_dimensions'],packaging_kind=l.get('packaging_kind'),dimension_source=l.get('dimension_source','synthetic'),unload_seq=l.get('unload_seq'),
            can_stack=l.get('can_stack'),fragile=l.get('fragile'),max_top_load_kg=l.get('max_top_load_kg'),load_seq=l['load_seq'],
            position_m=[x,y,z],size_m=[dx,dy,dz],scene_center_m=[x+dx/2,z+dz/2,y+dy/2],scene_size_m=[dx,dz,dy],
            orientation=ORIENTATIONS[p['orientation']],start=l['start'],end=l['end'],placement_ref=l['placement_ref'],
            source_vehicle_id=p['vehicle_id'],target=dict(dataset_id=dataset,key=key,event_id=eid,event_time=l['end'],
                entity_type='cargo',entity_id=c['id'],zone=0,source_type='SIMULATION_RESULT') if eid else None))
    dims=trip['inner_m']; cursor=model.get('cursor',model['start'])
    capacity = trip.get('max_volume',101)
    return dict(schema='showcase-vehicle-loading-v1',dataset_id=dataset,key=key,vehicle_id=vehicle,strategy=facts['strategy'],
        source_label=plan['source_label'],mode=('sequence' if legacy_geometry else 'spatial') if rows else 'empty',
        issues=['历史货形来自仿真推算，缺少逐单元原始尺寸，仅显示装载顺序。'] if legacy_geometry else [],
        rule_results=trip.get('rule_results'),blocking_pairs=trip.get('blocking_pairs'),coordinate_contract='厘米最小角 / X长Y宽Z高',
        vehicle=dict(id=vehicle,type=trip['type'],lane=trip['lane'],inner_m=dims,outer_length_m=None,max_weight=trip.get('max_weight',33000),
            max_volume=capacity,declared_max_volume=capacity,geometry_volume=prod(dims),effective_volume=min(capacity,prod(dims)) if capacity is not None else None,
            arrival=datetime.fromtimestamp(trip['arrival'],timezone(timedelta(hours=8))).isoformat(),load_start=trip['load_start'],
            loaded_at=trip['loaded_at'],departure=trip['departure']),cursor=cursor,placements=rows,
        statistics=dict(records=len({p['cargo_id'] for p in rows}),orders=len({p['order_id'] for p in rows}),placements=len(rows),
            planned_units=len(rows),completed_simulation_units=sum(p['end']<=cursor for p in rows),
            weight=trip['trip_weight'],volume=trip['trip_volume'],dimension_source='逐单元外廓尺寸来自订单明细' if explicit else '历史计划重量/体积 · 装载单元尺寸为仿真值' if is_4l02_archive(model) else '企业申报重量/体积 · 装载单元尺寸为仿真值'))

