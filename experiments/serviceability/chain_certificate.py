"""Audit the single frozen three-trip Lanzhou substitution without replaying dispatch."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter

from .dispatch_manifest import UNITS, check_dispatch_manifest, reported_geometry
from .independent_certificate import POOL_NAMES, check_schedule
from .manifest_run import ROOT, read_csv, read_json, unique_index, world_capacities


ARCHIVE = ROOT/'artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock'
WORLD = ARCHIVE/'factorial/1/C/world'
ENGINE = ARCHIVE/'trial_engine'
R02 = ROOT/'artifacts/research-initiative/RUN_20261201_231000_serviceability'
WITNESS = R02/'simulation/booking-challenge-01/original-39-selected-before-comparison.json'
SAMPLE = R02/'raw/booking-commitment-trace-v2/results.json'
LANE = '兰州'
HASH_SEED = 'R02-BOOKING-SCREEN-v1|'
DAY = 86_400
VERSION = 'lanzhou-three-trip-chain-certificate-v1'


def sha(value):
    return hashlib.sha256(value).hexdigest()


def token(identity):
    return sha((HASH_SEED + identity).encode())


def save(path, value):
    with path.open('x', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')


def ds(value):
    return Decimal(str(value))


def fee(config, arrived, start):
    return (max(0, start-arrived-config['free_seconds'])*config['wait_cents_per_hour']+1800)//3600


def fare(config, model, route=LANE):
    return config['tariff']['quotes_cents'][route][model]


def hu_count(rows):
    return sum(len(row['hus']) for row in rows)


def economics(config, rows, model, t, *, lead=0, wait=0):
    profile = config['truck_specs'][model]
    revenue = sum(int(ds(row['revenue'])*100) for row in rows)
    oldest = min((row['ready'] for row in rows), default=None)
    age = t + lead - oldest if oldest is not None else None
    ratio = max(sum(ds(r['kg']) for r in rows)/ds(profile['max_kg']),
                sum(ds(r['m3']) for r in rows)/ds(profile['max_m3']))
    contribution = revenue - fare(config, model) - wait
    gate = ('AGED_SERVICE' if age is not None and age >= config['oldest_service_hours']*3600
            else 'ECONOMICS_AND_CAPACITY' if rows and ratio >= ds(config['target_fill'])
            and contribution >= config['minimum_contribution_cents'] else 'WAIT')
    return dict(gate=gate, oldest_age_s=age, model=model, max_declared_fill=float(ratio), revenue_cents=revenue,
                quote_cents=fare(config, model), wait_cents=wait, contribution_cents=contribution)


def native_batch(rows, truck, t):
    age = t-min(row['ready'] for row in rows)
    weight_frac = sum(ds(row['kg']) for row in rows)/ds(truck['max_kg'])
    cuboids = sum(ds(h['l'])*ds(h['w'])*ds(h['h']) for row in rows for h in row['hus'])
    active = [k for k, value in dict(TICKET_BATCH=len(rows)>=24, HU_BATCH=hu_count(rows)>=36,
              CAPACITY_BATCH=max(weight_frac, cuboids/ds(truck['max_m3']))>=ds(.8), MAX_DWELL=age>=43200).items() if value]
    return active


def trace_ready(events, orders, models, source_ids, called_to_trip, changed_calls, changed_starts, config, end):
    # Only replay membership and booking ownership. Archived unrelated decisions remain fixed.
    want = {'ORDER_READY', 'CALLED', 'START_LOADING'}
    old = [e for e in events if e['kind'] in want]
    changed = {e['trip_id'] for e in changed_starts.values()}
    merged = []
    for i, event in enumerate(old):
        replacement = event
        if event['kind']=='START_LOADING' and event['trip_id'] in changed:
            replacement = changed_starts[event['trip_id']]
        elif event['kind']=='CALLED':
            key = event['vehicle_id'], event['cycle']
            if key in changed_calls:
                replacement = changed_calls[key]
        merged.append((replacement['t'], i, replacement))
    ready, owner, held = set(), {}, {}
    results = {}
    for now, _, event in sorted(merged):
        if now > end:
            break
        kind = event['kind']
        if kind == 'ORDER_READY':
            oid = event['order_id']
            assert orders[oid]['ready'] == now and oid not in ready, oid
            ready.add(oid)
            continue
        trip = called_to_trip[event['vehicle_id'], event['cycle']]
        if kind == 'CALLED':
            ids = event['booking_order_ids']
            route = event['demand_route']
            exposed = [orders[oid] for oid in ready if orders[oid]['route']==route and oid not in owner]
            ids_legal = set(ids) <= {o['id'] for o in exposed}
            if not ids_legal:
                raise ValueError(f'UNAVAILABLE_OR_ALREADY_RESERVED_AT_BOOKING:{trip}')
            owner.update(dict.fromkeys(ids, trip))
            held[trip] = set(ids)
            if trip in changed:
                pick = [orders[oid] for oid in ids]
                oldest = min(o['ready'] for o in exposed)
                with_supply = (len(exposed)>=config['near_start_min_orders'] or hu_count(exposed)>=config['near_start_min_hus']
                               or now-oldest>=config['near_start_age_seconds'] or config['service_deadline_seconds']-now<=config['batch_max_wait_seconds'])
                gate = economics(config, pick, models[trip], now, lead=config['response_seconds'])
                pool_gate = economics(config, exposed, models[trip], now, lead=config['response_seconds'])
                results[trip] = dict(t=now, reserved_tickets=len(ids), held_ids=ids, published_tickets=len(exposed),
                    published_hus=hu_count(exposed), earliest_wait_at_call_s=now-oldest,
                    near_start_trigger=with_supply, booking_gate=gate, public_pool_gate=pool_gate,
                    can_originate_fixed_call=with_supply and gate['gate']!='WAIT' and pool_gate['gate']!='WAIT')
        else:
            ids = event['order_ids']
            if not set(ids) <= ready or any(owner.get(oid, trip)!=trip for oid in ids):
                raise ValueError(f'NOT_READY_OR_FOREIGN_TICKET_HOLD_AT_START:{trip}')
            ready.difference_update(ids)
            for oid in held.pop(trip):
                del owner[oid]
    assert set(results)==changed and not set(owner).intersection(source_ids), 'Unresolved target reservations'
    return results


def numeric_certificate(rows, poses, truck, vehicle, native_root):
    from batch_pack import certify_orders
    from constraints import ordered_check
    unit = {h['id']:h for o in rows for h in o['hus']}
    raw = [p | {'load_seq':i, 'vehicle_id':vehicle}
           for i,p in enumerate(sorted(poses,key=lambda p:p['load_seq']),1)]
    ordered_check(raw, unit, truck)
    _, rules = certify_orders(rows, raw, vehicle, native_root, truck)
    normalized = []
    residuals = []
    for row in raw:
        true = unit[row['cargo_id']]
        coords = {key:str(ds(row[key]).quantize(ds('0.0000001'))) for key in ('x','y','z')}
        dims = {f'dim_{a}':str(ds(true[k])*100) for a,k in zip('xyz','lwh')}
        residuals += [abs(ds(post)-ds(row[key])) for key,post in (coords | dims).items()]
        normalized.append(row | coords | dims)
    assert max(residuals) <= ds('0.0000001'), 'Archived decimal normalization exceeded 1 nm'
    dual = reported_geometry(rows, normalized, truck)
    assert dual['status']=='GEOMETRY_CERTIFIED', dual
    return dict(native_ordered='PASS', rules=Counter(r['status'] for r in rules), raw=raw, normalized=normalized,
                max_decimal_adjustment_cm=str(max(residuals)), independent=dual)


def recorded_resource(trip, events, config):
    tid = trip['trip_id']
    member = list(events[tid])
    t = {key:int(trip[key]) for key in ('cycle','called','arrived','start','load_end','depart','hu_count')}
    resources = {key: [] for key in POOL_NAMES}
    releases = Counter()
    for e in member:
        if e['kind']=='RESOURCE_ACQUIRED':
            assert e['t']==t['start']
            resources[e['pool']].append(e['unit'])
        if e['kind']=='RESOURCE_RELEASED':
            releases[e['pool'],e['unit'],e['t']] += 1
    expected = Counter((pool, key, t['load_end'] if pool in ('fork','crew') else t['depart'])
                       for pool, keys in resources.items() for key in keys)
    assert expected==releases and all(resources.values()), tid
    return dict(id=tid, vehicle_id=trip['vehicle_id'], route=trip['route'], eligible_routes=[trip['route']],
                order_ids=json.loads(trip['orders_json']), resources=resources, **t)


def run(out):
    started = perf_counter()
    out.mkdir(parents=True,exist_ok=False)
    sources = [Path(__file__), WITNESS, SAMPLE, WORLD.parent/'orders.json', WORLD.parent/'check.json',
               *[WORLD/name for name in ('config.json','orders.csv','trips.csv','costs.csv','events.jsonl', 'terminal_vehicles.json')],
               *[ENGINE/name for name in ('batch_pack.py','loading_sequence.py','constraints.py','fleet.py','pricing_gate.py')],
               Path(__file__).with_name('dispatch_manifest.py'), Path(__file__).with_name('independent_certificate.py'),
               Path(__file__).with_name('manifest_run.py')]
    contract = dict(version=VERSION, maximum_trip_layout_reconstruction_calls=1, fixed_calls=True,
                    frozen_outside_trips=True, start_at_earliest_gate_of_same_committed_car=True,
                    source={p.relative_to(ROOT).as_posix():sha(p.read_bytes()) for p in sources},
                    command=[sys.executable,'-B','-m','experiments.serviceability.chain_certificate','--out',str(out)],
                    git_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
                    git_dirty=True, evidence='same frozen contract, external preservation of any call lost to booking eligibility')
    for file in (p for p in sources if p.suffix=='.py'):
        dest=out/'source'/file.relative_to(ROOT); dest.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(file,dest)
    save(out/'design-freeze.json',contract)
    sys.path.insert(0,str(ENGINE))
    from batch_pack import pack_orders
    from loading_sequence import sequence

    try:
        result = examine(pack_orders, sequence)
        for key in ('results','order-endpoints','layouts','resource-inputs','manifest-v2-input'):
            save(out/f'{key}.json',result[key])
        contract.update(status='SUCCESS',exit_code=0)
        print(json.dumps(result['results'],ensure_ascii=False))
    except BaseException as exc:
        contract.update(status='FAILED',exit_code=1,error=f'{type(exc).__name__}: {exc}')
        raise
    finally:
        save(out/'manifest.json',contract | {'elapsed_s':perf_counter()-started,'artifacts':{
            p.relative_to(out).as_posix():sha(p.read_bytes()) for p in out.rglob('*') if p.is_file()}})


def examine(pack_orders, sequence):
    config=read_json(WORLD/'config.json')
    assert config['experiment_factors']=='C' and config['scenario']=='UNLIMITED_SOCIAL' and config['return_seconds'] is None
    assert read_json(WORLD.parent/'check.json')['status']=='PASS'
    assert sha((ENGINE/'batch_pack.py').read_bytes())==config['batch_pack_sha256']
    assert sha((WORLD.parent/'orders.json').read_bytes())==config['order_sha256']
    orders=unique_index(read_json(WORLD.parent/'orders.json'),lambda o:o['id'])
    by_order=unique_index(read_csv(WORLD/'orders.csv'),lambda o:o['id'])
    trips=unique_index(read_csv(WORLD/'trips.csv'),lambda t:t['trip_id'])
    fleet=read_json(WORLD/'terminal_vehicles.json')
    events=[json.loads(line) for line in (WORLD/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    calls=unique_index([e for e in events if e['kind']=='CALLED'],lambda e:(e['vehicle_id'],e['cycle']))
    starts=unique_index([e for e in events if e['kind']=='START_LOADING'],lambda e:e['trip_id'])
    grouped=defaultdict(list)
    for e in events:
        if e.get('trip_id'):
            grouped[e['trip_id']].append(e)
    called_to_trip={(t['vehicle_id'],int(t['cycle'])):t['trip_id'] for t in trips.values()}
    assert calls.keys()==called_to_trip.keys()
    target=min((t for t in trips.values() if t['route']==LANE),key=lambda t:token(t['trip_id']))
    first=target['trip_id']
    booking=calls[target['vehicle_id'],int(target['cycle'])]
    evidence=read_json(WITNESS)
    assert sha(WITNESS.read_bytes())==read_json(SAMPLE)['sources_sha256'][WITNESS.name]
    digest=str(token(first))
    assert digest and evidence['identity']=='兰州/1/13.75米'
    hashes={p['cargo_id'] for p in evidence['redacted_positions']}
    exposed=booking['booking_order_ids']
    assert len(exposed)==39 and all(orders[i]['ready']<=booking['t'] and orders[i]['open']<=booking['t'] for i in exposed)
    selected=[oid for oid in exposed if any(token(h['id']) in hashes for h in orders[oid]['hus'])]
    decoded={token(h['id']):h['id'] for oid in selected for h in orders[oid]['hus']}
    assert set(decoded)==hashes and len(selected)==36 and len(decoded)==45
    moved=set(selected)-set(json.loads(target['orders_json']))
    from_other=Counter(by_order[oid]['trip_id'] for oid in moved)
    assert sorted(from_other.values())==[1,12]
    chain=[first,*sorted(from_other,key=lambda tid:int(trips[tid]['start']))]
    old={tid:recorded_resource(trips[tid],grouped,config) for tid in chain}
    obligation={oid for t in old.values() for oid in t['order_ids']}
    assert len(obligation)==sum(len(t['order_ids']) for t in old.values())==59
    assignment={tid:selected if tid==first else [oid for oid in old[tid]['order_ids'] if oid not in moved] for tid in chain}
    assert sorted(oid for ids in assignment.values() for oid in ids)==sorted(obligation)
    alt_vehicle=target['vehicle_id'].split('-'); alt_vehicle[1]='03'; alt_vehicle='-'.join(alt_vehicle)
    assert alt_vehicle not in fleet
    models={tid:'13.75米' if tid==first else trips[tid]['vehicle_type'] for tid in chain}
    new, audit, vehicles, layout_rows, changed_calls, changed_starts = {}, {}, {}, {}, {}, {}
    orig_fees=read_csv(WORLD/'costs.csv')
    original=Counter()
    for tid in chain:
        trip=old[tid]
        assert fleet[trip['vehicle_id']]['eligible']==[LANE] and fleet[trip['vehicle_id']]['trip_id']==tid
        original_members=[orders[oid] for oid in trip['order_ids']]
        for row in original_members:
            assert int(by_order[row['id']]['ready'])==row['ready'] and by_order[row['id']]['status']=='DEPARTED'
            assert int(by_order[row['id']]['depart'])==trip['depart'] and by_order[row['id']]['trip_id']==tid
        assert trip['called']+config['response_seconds']==trip['arrived']==trip['start']
        assert trip['load_end']==trip['start']+config['feed_seconds']+trip['hu_count']*config['loading_seconds_per_hu']
        assert trip['depart']==trip['load_end']+config['departure_seconds']
        quote=fare(config,trips[tid]['vehicle_type'])
        booked=calls[trip['vehicle_id'],trip['cycle']]
        assert booked['offered_quote_cents']==int(trips[tid]['locked_quote_cents'])==quote
        recorded=Counter((r['component'],int(r['amount_cents'])) for r in orig_fees if r['trip_id']==tid)
        assert recorded==Counter({('TRANSPORT',quote):1,('VEHICLE_WAIT',fee(config,trip['arrived'],trip['start'])):1})
        original['TRANSPORT']+=quote; original['VEHICLE_WAIT']+=fee(config,trip['arrived'],trip['start'])

        model=models[tid]; profile=config['truck_specs'][model]
        rows=[orders[oid] for oid in assignment[tid]]
        unit={h['id']:h for row in rows for h in row['hus']}
        vehicle=alt_vehicle if tid==first else trip['vehicle_id']
        poses=([p|{'cargo_id':decoded[p['cargo_id']]} for p in evidence['redacted_positions']] if tid==first
               else [e['placement'] for e in grouped[tid] if e['kind']=='CARGO_PLACED' and e['hu_id'] in unit])
        approach='frozen_r02_coordinates' if tid==first else 'delete_moved_from_original'
        rejected=None
        try:
            checked=numeric_certificate(rows,poses,profile,vehicle,Path(config['native_root']))
        except ValueError as exc:
            assert tid==chain[1], exc
            rejected=str(exc)
            ids, positions=pack_orders(rows,truck=profile)
            assert set(ids)==set(assignment[tid])
            checked=numeric_certificate(rows,sequence(positions,unit),profile,vehicle,Path(config['native_root']))
            approach='single_same_membership_constructor_after_deletion_reject'
        layout_rows[tid]=dict(approach=approach,deleted_placement_reject=rejected, **checked)
        exact_start=economics(config,rows,model,trip['start'])
        when=max(trip['start'],min(row['ready'] for row in rows)+config['oldest_service_hours']*3600) if exact_start['gate']=='WAIT' else trip['start']
        wait=fee(config,trip['arrived'],when)
        gated=economics(config,rows,model,when,wait=wait)
        assert gated['gate']!='WAIT' and native_batch(rows,profile,when)
        load_end=when+config['feed_seconds']+len(unit)*config['loading_seconds_per_hu']
        depart=load_end+config['departure_seconds']
        new[tid]=trip | dict(vehicle_id=vehicle,order_ids=assignment[tid],hu_count=len(unit),start=when,
                             load_end=load_end,depart=depart,placements=checked['normalized'])
        vehicles[vehicle]=dict(eligible_routes=[LANE],truck=profile)
        booked_ids=assignment[tid] if tid==first else [oid for oid in booked['booking_order_ids'] if oid not in moved]
        changed_calls[trip['vehicle_id'],trip['cycle']]=booked | {'booking_order_ids':booked_ids}
        changed_starts[tid]=starts[tid] | {'t':when,'order_ids':assignment[tid]}
        audit[tid]=dict(model_original=trips[tid]['vehicle_type'],model_alternate=model,
                        original_tickets=len(trip['order_ids']),alternate_tickets=len(rows),
                        original_hus=trip['hu_count'],alternate_hus=len(unit), called=trip['called'],arrived=trip['arrived'],
                        original_start=trip['start'], alternate_start=when,original_depart=trip['depart'],alternate_depart=depart,
                        original_start_membership_gate=exact_start,changed_start_finance=gated,
                        raw_start_triggers=native_batch(rows,profile,when),quote_original_cents=quote,
                        quote_alternate_cents=fare(config,model),changed_wait_cents=wait)
    begin=min(row['called'] for row in new.values()); end=max(row['depart'] for row in new.values())
    ownership=trace_ready(events,orders,models,obligation,called_to_trip,changed_calls,changed_starts,config,end)
    for tid in chain: audit[tid]['booking']=ownership[tid]
    comparison_source=[dict(orders[oid],latest_departure=orders[oid]['ready']+DAY) for oid in sorted(obligation)]
    dock=config['dock_by_route']; forks={d:[2*d-1,2*d] for d in dock.values()}
    assumptions=dict(capacities=world_capacities(config),dock_by_route=dock,forklifts_by_dock=forks,
                     booking_lead_s=config['response_seconds'],setup_s=config['feed_seconds'],
                     unit_load_s=config['loading_seconds_per_hu'],close_s=config['departure_seconds'],
                     deadline=config['service_deadline_seconds'])
    bound=dict(orders=comparison_source,trips=list(new.values()),vehicles=vehicles,units=UNITS,
               expected_order_ids=sorted(obligation),**assumptions)
    manifest=check_dispatch_manifest(**bound)
    assert manifest['status']=='DEPARTURE_MANIFEST_CERTIFIED', manifest
    external=[recorded_resource(t,grouped,config) for t in trips.values() if t['trip_id'] not in new
              and int(t['depart'])>=begin and int(t['called'])<=end]
    resources=check_schedule([*new.values(), *external],**assumptions)
    assert resources['status']=='SCHEDULE_CERTIFIED', resources
    endpoints=[]
    for tid, revised in new.items():
        for oid in revised['order_ids']:
            row=orders[oid]; departed=int(by_order[oid]['depart']); now=revised['depart']
            endpoints.append(dict(id=oid,assigned_to=tid,ready=row['ready'],original_dep=departed,alternate_dep=now,
                                  delta_s=now-departed,within24_original=departed-row['ready']<=DAY,
                                  within24_alternate=now-row['ready']<=DAY))
    alt_transport=sum(t['quote_alternate_cents'] for t in audit.values())
    alt_wait=sum(t['changed_wait_cents'] for t in audit.values())
    old_total=sum(original.values()); changed=alt_transport+alt_wait
    strict=check_dispatch_manifest(**(bound | {'orders':[row|{'latest_departure':int(by_order[row['id']]['depart'])} for row in comparison_source]}))
    earlier=Counter('late' if e['delta_s']>0 else 'early' if e['delta_s']<0 else 'equal' for e in endpoints)
    result=dict(chain=audit, strict_verdict=strict, manifest_24h=manifest, source_counts=dict(required=len(obligation),
                 old_24h=sum(e['within24_original'] for e in endpoints),new_24h=sum(e['within24_alternate'] for e in endpoints),
                 old_max_wait_s=max(e['original_dep']-e['ready'] for e in endpoints),new_max_wait_s=max(e['alternate_dep']-e['ready'] for e in endpoints),
                 departures=dict(earlier), largest_late_s=max(e['delta_s'] for e in endpoints)),
                 first_lower_bound_delay_s=new[first]['depart']-old[first]['depart'],
                 booking_all_original_calls_reproducible=all(r['can_originate_fixed_call'] for r in ownership.values()),
                 non_chain_trip_holds_count=len(external),non_chain_trips=[r['id'] for r in external],
                 time_window_s=[begin,end],cash=dict(original=dict(original),original_total_cents=old_total,
                 alternate_transport_cents=alt_transport,alternate_wait_cents=alt_wait,alternate_total_cents=changed,
                 route_quote_delta_cents=original['TRANSPORT']-alt_transport,conditional_saving_cents=old_total-changed),
                 conditional_fixed_plan_only=True, real_world_shipments_claimed=False)
    return {'results':result,'order-endpoints':endpoints,'layouts':layout_rows,
            'resource-inputs':dict(trips=[*new.values(),*external],assumptions=assumptions,verdict=resources),
            'manifest-v2-input':bound}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    run(args.out.resolve())


if __name__=='__main__':
    main()
