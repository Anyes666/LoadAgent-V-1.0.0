"""Bind both frozen three-box replay arms to source orders and audit strict counterexamples."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import csv
from datetime import datetime
import json
from pathlib import Path
import platform
import shutil
import subprocess
from time import monotonic

from .certificate_run import ROOT, TINY_TRUCK, box, file_sha, order, trip, unit, write_json
from .dispatch_manifest import UNITS, VERSION, check_dispatch_manifest
from .independent_certificate import POOL_NAMES, check_schedule


BATCH = ROOT / 'artifacts/research-initiative/RUN_20261201_231000_serviceability'
PAIR = BATCH / 'simulation/miss-economics-01'
RED_TEAM = BATCH / 'reviewer/challenge-01/findings.json'
WORLD_INPUTS = ('config.json', 'events.jsonl', 'orders.csv', 'trips.csv', 'terminal_vehicles.json')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def unique_index(rows, key):
    result = {key(row): row for row in rows}
    if len(result) != len(rows):
        raise ValueError('DUPLICATE_SOURCE_ROWS')
    return result


def bind_event(event, required):
    if any(event.get(key) != value for key, value in required.items()):
        raise ValueError(f'WORLD_EVENT_JOIN_MISMATCH:{event.get("kind")}')


def world_capacities(config):
    def seconds(hhmm):
        hour, minute = map(int, hhmm.split(':'))
        return (hour * 60 + minute) * 60

    begin, end = map(seconds, config['day_shift'].split('-'))
    if not 0 < begin < end < 86400:
        raise ValueError('UNSUPPORTED_SHIFT_PROFILE')
    horizon = config['service_deadline_seconds']
    capacities = dict(staging=config['staging_hu'], dock=config['docks'])
    for name, field in (('crew', 'crew_day_night'), ('fork', 'forklifts_day_night')):
        day, night = config[field]
        capacities[name] = [(0, night)] + [entry for base in range(0, horizon + 1, 86400)
                                           for entry in ((base + begin, day), (base + end, night))]
    return capacities


def adapt_world(world, orders):
    """Cross-check source order, trip, vehicle, and execution rows for a complete frozen world."""
    config = read_json(world / 'config.json')
    by_order = unique_index(orders, lambda row: row['id'])
    recorded_orders = unique_index(read_csv(world / 'orders.csv'), lambda row: row['id'])
    recorded_trips = unique_index(read_csv(world / 'trips.csv'), lambda row: row['trip_id'])
    units = {hu['id']: (row['id'], hu) for row in orders for hu in row['hus']}
    terminal = read_json(world / 'terminal_vehicles.json')
    events = [json.loads(line) for line in (world / 'events.jsonl').read_text(encoding='utf-8-sig').splitlines()]
    ready = unique_index([e for e in events if e['kind'] == 'ORDER_READY'], lambda e: e['order_id'])
    called = unique_index([e for e in events if e['kind'] == 'CALLED'], lambda e: (e['vehicle_id'], e['cycle']))
    arrived = unique_index([e for e in events if e['kind'] == 'VEHICLE_ARRIVED'], lambda e: (e['vehicle_id'], e['cycle']))
    returned = unique_index([e for e in events if e['kind'] == 'VEHICLE_RETURN'], lambda e: (e['vehicle_id'], e['cycle']))
    if recorded_orders.keys() != by_order.keys() or ready.keys() != by_order.keys():
        raise ValueError('UNBOUND_SOURCE_ORDER_COHORT')
    joins = {(t['vehicle_id'], int(t['cycle'])) for t in recorded_trips.values()}
    if called.keys() != joins or arrived.keys() != joins:
        raise ValueError('UNBOUND_VEHICLE_COMMITMENTS')
    grouped = defaultdict(list)
    for event in events:
        if event['kind'] in ('START_LOADING', 'LOADING_COMPLETED', 'DISPATCH', 'RESOURCE_ACQUIRED', 'RESOURCE_RELEASED', 'CARGO_PLACED'):
            grouped[event['trip_id']].append(event)
    if grouped.keys() != recorded_trips.keys():
        raise ValueError('UNBOUND_TRIP_EVENTS')
    for oid, row in by_order.items():
        bind_event(ready[oid], dict(t=row['ready'], route=row['route'], pieces=row['pieces']))
        recorded = recorded_orders[oid]
        bind_event(recorded, dict(ready=str(row['ready']), route=row['route'], status='DEPARTED'))

    trips, vehicles = [], {}
    for tid, row in recorded_trips.items():
        profile = terminal[row['vehicle_id']]
        temporal = {name: int(row[name]) for name in ('cycle', 'called', 'arrived', 'start', 'load_end', 'depart', 'hu_count')}
        trip_id = row['vehicle_id'], temporal['cycle']
        ids = json.loads(row['orders_json'])
        bind_event(row, dict(status='DEPARTED', placed=row['hu_count']))
        start, finish, depart = (temporal[field] for field in ('start', 'load_end', 'depart'))
        bind_event(called[trip_id], dict(t=temporal['called'], vehicle_type=row['vehicle_type'], eligible=profile['eligible']))
        bind_event(arrived[trip_id], dict(t=temporal['arrived'], eligible=profile['eligible']))
        if config['return_seconds'] is None:
            bind_event(profile, dict(id=row['vehicle_id'], status='DISPATCHED', trip_id=tid, **{
                key: temporal[key] for key in ('cycle', 'called', 'arrived')}))
        for oid in ids:
            bind_event(recorded_orders[oid], dict(trip_id=tid, vehicle_id=row['vehicle_id'], depart=row['depart']))
        checkpoints = {
            'START_LOADING': dict(t=start, cycle=temporal['cycle'], route=row['route'], order_ids=ids, hu_count=temporal['hu_count']),
            'LOADING_COMPLETED': dict(t=finish),
            'DISPATCH': dict(t=depart, cycle=temporal['cycle'], route=row['route'], order_ids=ids,
                             return_due=int(row['return_due']) if row['return_due'] else None),
        }
        for kind, fields in checkpoints.items():
            matches = [event for event in grouped[tid] if event['kind'] == kind]
            if len(matches) != 1:
                raise ValueError(f'NONUNIQUE_TRIP_CHECKPOINT:{kind}:{tid}')
            bind_event(matches[0], dict(vehicle_id=row['vehicle_id'], **fields))

        resources = {pool: [] for pool in POOL_NAMES}
        releases = Counter()
        placements = []
        for event in grouped[tid]:
            if event['kind'] == 'RESOURCE_ACQUIRED':
                bind_event(event, dict(t=start))
                resources[event['pool']].append(event['unit'])
            elif event['kind'] == 'RESOURCE_RELEASED':
                releases[event['pool'], event['unit'], event['t']] += 1
        expected_releases = Counter((pool, value, finish if pool in ('fork', 'crew') else depart)
                                    for pool, values in resources.items() for value in values)
        if releases != expected_releases:
            raise ValueError(f'RELEASE_JOIN_MISMATCH:{tid}')
        for event in grouped[tid]:
            if event['kind'] != 'CARGO_PLACED':
                continue
            hid = event['hu_id']
            oid, hu = units[hid]
            ordinal = event['seq']
            bind_event(event, dict(vehicle_id=row['vehicle_id'], order_id=oid, kg=hu['kg'], pieces=hu['pieces'],
                                   t=start + config['feed_seconds'] + ordinal * config['loading_seconds_per_hu']))
            bind_event(event['placement'], dict(cargo_id=hid, vehicle_id=row['vehicle_id'], load_seq=ordinal))
            if oid not in ids or event['stage_cell'] not in resources['staging'] or {
                    event['feeder_id'], event['loader_id']} != set(resources['fork']):
                raise ValueError(f'UNBOUND_LOADING_STEP:{tid}:{hid}')
            placements.append(event['placement'])
        vehicle = dict(eligible_routes=profile['eligible'], truck=config['truck_specs'][row['vehicle_type']])
        if vehicles.setdefault(row['vehicle_id'], vehicle) != vehicle:
            raise ValueError('CHANGED_VEHICLE_PROFILE')
        # Reuse requires an observed return, even if a planned return existed.
        return_event = returned.get(trip_id)
        if return_event is not None:
            bind_event(return_event, dict(t=checkpoints['DISPATCH']['return_due'], trip_id=tid))
        trips.append(dict(id=tid, vehicle_id=row['vehicle_id'], route=row['route'], order_ids=ids, resources=resources,
                          placements=placements, return_at=return_event['t'] if return_event else None, **temporal))
    actual_order_links = {(oid, t['id']) for t in trips for oid in t['order_ids']}
    if actual_order_links != {(oid, row['trip_id']) for oid, row in recorded_orders.items()}:
        raise ValueError('INCOMPLETE_ORDER_TRIP_LINKAGE')

    dock_pairs = {dock: list(range((dock - 1)*config['forklifts_per_dock'] + 1, dock*config['forklifts_per_dock'] + 1))
                  for dock in config['dock_by_route'].values()}
    return dict(orders=orders, trips=trips, vehicles=vehicles, capacities=world_capacities(config),
                expected_order_ids=sorted(by_order), deadline=config['service_deadline_seconds'], units=UNITS,
                dock_by_route=config['dock_by_route'], forklifts_by_dock=dock_pairs, booking_lead_s=config['response_seconds'],
                setup_s=config['feed_seconds'], unit_load_s=config['loading_seconds_per_hu'], close_s=config['departure_seconds'])


def reviewer_cases(red_team):
    gap = read_json(red_team)['certificate_gaps']
    original = gap['schedule_input']
    a, b = gap['source_orders_for_counterexample']
    assert (a['hu_count'], b['hu_count']) == (53, 1)
    handling = dict(fragile=False, can_stack=False, max_top_load_kg=0, unload_seq=1, category='general', shape='box')
    def source(raw):
        count = raw['hu_count']
        return order(*(unit(f'{raw["id"]}-{i}', **handling) for i in range(count)), identity=raw['id']) | {
            'ready': raw['ready'], 'kg': count * 10, 'm3': count * .027,
        }

    frame = dict(orders=[source(a), source(b)], trips=[original | {'placements': []}],
                 vehicles={'V': dict(truck=TINY_TRUCK, eligible_routes=['L1'])},
                 capacities=dict(dock=1, fork=2, crew=1, staging=52),
                 expected_order_ids=['A', 'B'], deadline=10_000, units=UNITS,
                 dock_by_route={'L1': 1}, forklifts_by_dock={1: [1, 2]})

    def altered(**fields):
        return deepcopy(frame) | fields

    centered = order(unit('H', l=.6, **handling), identity='A') | {'ready': 1999, 'kg': 10, 'm3': .054}
    one = trip('T', 2000, vehicle='V', order_ids=['A'], placements=[box('H', 1, origin=(5, 35, 0), sides=(60, 30, 30))])
    tight = altered(orders=[centered], trips=[one], expected_order_ids=['A'])
    return [
        ('reviewer_unready', frame, 'INVALID_MANIFEST', 'ORDER_NOT_READY_AT_START'),
        ('reviewer_omission', altered(orders=[source(a | {'ready': 1999}), source(b)]), 'INVALID_MANIFEST', 'MISSING_REQUIRED_ORDERS'),
        ('reviewer_falsified_staging', altered(orders=[source(a | {'ready': 1999}), source(b)],
                                              trips=[original | {'placements': [], 'largest_order_hu': 1}], staging_mode='whole_ticket'),
         'INVALID_MANIFEST', 'LARGEST_ORDER_HU_MISMATCH'),
        ('reviewer_empty_trip_orders', altered(trips=[original | {'placements': [], 'order_ids': []}]),
         'INVALID_MANIFEST', 'EMPTY_OR_DUPLICATE_TRIP_ORDERS'),
        ('reviewer_wrong_vehicle_route', tight | {'vehicles': {'V': {'truck': TINY_TRUCK, 'eligible_routes': ['L2']}}},
         'INVALID_MANIFEST', 'VEHICLE_ROUTE_NOT_ELIGIBLE'),
        ('reviewer_declared_volume', tight | {'orders': [centered | {'m3': 2}]},
         'INVALID_MANIFEST', 'DECLARED_VEHICLE_CAPACITY_EXCEEDED'),
        ('reviewer_tolerance_negative', tight | {'trips': [one | {'placements': [gap['geometry_tolerance']['input']]}]},
         'MEASUREMENT_INDETERMINATE', 'TRIP_GEOMETRY_NOT_CERTIFIED'),
    ]


def experiment_cases(pair, red_team):
    orders = read_json(pair / 'orders.json')
    if len(orders) != 2 or {row['id']: len(row['hus']) for row in orders} != {'MISS': 3, 'CTRL': 1}:
        raise ValueError('UNEXPECTED_PAIRED_ORDER_COHORT')
    variants = {arm: adapt_world(pair / arm, orders) for arm in ('normal', 'certificate')}
    cases = [(f'world_{arm}', manifest, 'DEPARTURE_MANIFEST_CERTIFIED', 'GIVEN_SCOPE_COVERED')
             for arm, manifest in variants.items()]
    candidate = variants['certificate']
    ctrl = next(trip for trip in candidate['trips'] if trip['order_ids'] == ['CTRL'])
    miss = next(trip for trip in candidate['trips'] if trip['order_ids'] == ['MISS'])
    cases += [
        ('drop_control', candidate | {'trips': [miss]}, 'INVALID_MANIFEST', 'MISSING_REQUIRED_ORDERS'),
        ('duplicate_order', candidate | {'trips': [ctrl, miss, miss | {'id': 'FORGED'}]}, 'INVALID_MANIFEST', 'ORDER_ASSIGNED_TWICE'),
        ('missing_layout_unit', candidate | {'trips': [ctrl, miss | {'placements': miss['placements'][:-1]}]},
         'INVALID_MANIFEST', 'TRIP_GEOMETRY_NOT_CERTIFIED'),
        ('claim_smaller_load', candidate | {'trips': [ctrl, miss | {'hu_count': 2}]}, 'INVALID_MANIFEST', 'TRIP_HU_COUNT_MISMATCH'),
        ('missing_source', candidate | {'orders': None}, 'INCOMPLETE_MANIFEST', 'MISSING_MANIFEST_SOURCE'),
        ('unknown_units', candidate | {'units': 'unspecified'}, 'INVALID_MANIFEST', 'UNSUPPORTED_UNIT_CONTRACT'),
        ('late_for_earlier_ticket_due', candidate | {'orders': [row | {'latest_departure': miss['depart'] - 1}
                                                               if row['id'] == 'MISS' else row for row in orders]},
         'INVALID_MANIFEST', 'ORDER_DEPARTURE_DEADLINE'),
    ]
    return cases + reviewer_cases(red_team)


def run(out, pair, red_team):
    cases = experiment_cases(pair, red_team)
    out.mkdir(parents=True, exist_ok=False)
    files = [Path(__file__), Path(__file__).with_name('dispatch_manifest.py'), Path(__file__).with_name('independent_certificate.py'),
             Path(__file__).with_name('certificate_run.py'), ROOT / 'tests/test_serviceability_manifest.py']
    upstream = [pair / 'orders.json', red_team] + [pair / arm / name for arm in ('normal', 'certificate') for name in WORLD_INPUTS]
    for path in files:
        archived = out / 'source' / path.relative_to(ROOT)
        archived.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, archived)
    write_json(out / 'cases.json', cases)
    contract = dict(version=VERSION, environment=dict(python=platform.python_version(), os=platform.platform()),
                    git_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                    git_dirty=True, input={str(p): file_sha(p) for p in upstream},
                    source={str(p.relative_to(ROOT)): file_sha(p) for p in files}, cases_sha256=file_sha(out / 'cases.json'),
                    command=['python', '-B', '-m', 'experiments.serviceability.manifest_run', '--out', str(out),
                             '--pair', str(pair), '--red-team', str(red_team)], wall_budget_s=10, repetitions=1, seeds=None,
                    started=datetime.now().astimezone().isoformat(), evidence_scope='frozen synthetic departure, not signed field dispatch')
    write_json(out / 'run_contract.json', contract)
    started = monotonic()
    result = []
    for identity, manifest, status, reason in read_json(out / 'cases.json'):
        actual = (check_dispatch_manifest(**manifest) if monotonic() - started < contract['wall_budget_s']
                  else dict(status='BUDGET_EXCEEDED', reason='AUDIT_WALL_LIMIT'))
        local = None
        if identity in ('reviewer_unready', 'reviewer_omission', 'reviewer_falsified_staging', 'reviewer_empty_trip_orders'):
            local = check_schedule(manifest['trips'], manifest['capacities'], staging_mode=manifest.get('staging_mode', 'relay'))
        result.append(dict(id=identity, expected=[status, reason], result=actual, local_result=local))
    elapsed = monotonic() - started
    write_json(out / 'raw_results.json', result)
    passed = sum(row['expected'] == [row['result']['status'], row['result']['reason']] for row in result)
    success = passed == len(result) and elapsed <= contract['wall_budget_s']
    write_json(out / 'manifest.json', contract | {'status': 'SUCCESS' if success else 'FAILED', 'cases': len(result),
               'matched_expected': passed, 'elapsed_seconds': elapsed, 'finished': datetime.now().astimezone().isoformat(),
               'hashes': {name: file_sha(out / name) for name in ('run_contract.json', 'cases.json', 'raw_results.json')}})
    print(f'{"SUCCESS" if success else "FAILED"}: {passed}/{len(result)} in {elapsed:.3f}s')
    return 0 if success else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--pair', type=Path, default=PAIR)
    parser.add_argument('--red-team', type=Path, default=RED_TEAM)
    args = parser.parse_args()
    raise SystemExit(run(args.out.resolve(), args.pair.resolve(), args.red_team.resolve()))


if __name__ == '__main__':
    main()
