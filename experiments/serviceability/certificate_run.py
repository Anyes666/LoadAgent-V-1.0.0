"""Recheck the frozen serviceability witnesses and emit an isolated evidence bundle."""

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
from time import monotonic

from . import independent_certificate as certificate


ROOT = Path(__file__).resolve().parents[2]
BOUNDARY = ROOT / 'artifacts/research-initiative/RUN_20261201_224127_first-round-audit/raw/boundary'
FROZEN_INPUTS = ('witnesses.json', 'outcomes.json', 'single52/replay.json', 'single53/replay.json', 'split53/replay.json')
SIMULATION_INPUTS = ('inputs/orders.json', 'raw/stage-results.json', 'worlds/dock_shared/events.jsonl')
TINY_TRUCK = dict(length_cm=100, width_cm=100, height_cm=100, max_kg=100, max_m3=1)
CAPACITIES = dict(staging=52, dock=4, crew=2, fork=8)


def unit(identity, edge=.3, **attributes):
    return dict(id=identity, l=edge, w=edge, h=edge, kg=10) | attributes


def order(*hus, identity='T1', route='L1'):
    return dict(id=identity, route=route, hus=list(hus))


def box(hid, sequence, *, origin=(35, 35, 0), sides=(30, 30, 30), orientation=0):
    return dict(cargo_id=hid, load_seq=sequence, x=origin[0], y=origin[1], z=origin[2],
                dim_x=sides[0], dim_y=sides[1], dim_z=sides[2], orientation=orientation)


def trip(identity, start, *, count=1, vehicle=None, dock=1, crew=1, cells=(1,), **data):
    load_end = start + 30 + count * 30
    return dict(id=identity, route=f'L{dock}', eligible_routes=[f'L{dock}'], order_ids=[identity],
                vehicle_id=vehicle or identity, cycle=1, called=start - 1800, arrived=start, start=start,
                load_end=load_end, depart=load_end + 600, hu_count=count, largest_order_hu=count,
                resources=dict(dock=[dock], fork=[2 * dock - 1, 2 * dock], crew=[crew], staging=list(cells))) | data


def geometry_cases(boundary):
    frozen = json.loads((boundary / 'witnesses.json').read_text(encoding='utf-8'))
    for witness in frozen:
        count = witness['units']
        # The original generator independently defines identities, measured sizes and mass.
        # Never reconstruct the insured set from placement rows.
        orders = [order(*(unit(f'TEST-{i:02d}', kg=100, can_stack=False, max_top_load_kg=0) for i in range(count)),
                        identity='TEST', route='兰州')]
        truck = dict(length_cm=680, width_cm=245, height_cm=300, max_kg=10000, max_m3=49.98)
        yield dict(id=f'frozen_{count}', orders=orders, truck=truck, placements=witness['placements'],
                   expected='GEOMETRY_CERTIFIED' if count <= 80 else 'CAPACITY_INFEASIBLE',
                   source=f'witnesses.json units={count}')

    for replay_name in ('single52', 'single53', 'split53'):
        replay = json.loads((boundary / replay_name / 'replay.json').read_text(encoding='utf-8'))
        for vehicle in replay['vehicles']:
            placements = [row['placement'] for row in vehicle['loads']]
            loads = {row['physical_id']: row for row in vehicle['loads']}
            orders = []
            for ticket in replay['cargo']:
                if ticket.get('vehicle_id') != vehicle['id']:
                    continue
                hus = []
                for piece in ticket['inbound_pieces']:
                    row = loads[piece['physical_id']]
                    l, w, h = piece['size']
                    hus.append(unit(row['physical_id'], l=l, w=w, h=h, kg=row['unit_weight'],
                                     max_top_load_kg=row['max_top_load_kg'], can_stack=row['can_stack'],
                                     fragile=row['fragile'], unload_seq=row['unload_seq']))
                orders.append(order(*hus, identity=ticket['id'], route=ticket['lane']))
            a, b, c = vehicle['inner_m']
            truck = dict(length_cm=a*100, width_cm=b*100, height_cm=c*100,
                         max_kg=vehicle['max_weight'], max_m3=vehicle['effective_volume'])
            yield dict(id=f'{replay_name}:{vehicle["id"]}', orders=orders, truck=truck, placements=placements,
                       expected='GEOMETRY_CERTIFIED', source=f'{replay_name}/replay.json')

    pair = [order(unit('A'), unit('B'))]
    yield dict(id='provable_pair_nonseparation', orders=[order(unit('A', .6), unit('B', .6))],
               truck=TINY_TRUCK, expected='GEOMETRY_INFEASIBLE_PROVEN', source='constructed')
    yield dict(id='overlap_witness', orders=pair, truck=TINY_TRUCK, placements=[box('A', 1), box('B', 2)],
               expected='INVALID_LAYOUT', source='constructed')
    yield dict(id='missing_whole_order_unit', orders=pair, truck=TINY_TRUCK, placements=[box('A', 1)],
               expected='INVALID_LAYOUT', source='constructed')
    for status in ('CANDIDATE_NOT_COVERED', 'HEURISTIC_NOT_FOUND', 'TIMEOUT', 'NOT_RUN'):
        yield dict(id=status.lower(), orders=pair, truck=TINY_TRUCK, search_status=status,
                   expected=status, source='constructed status input')


def schedule_cases():
    def row(identity, trips, expected, **kwargs):
        return dict(id=identity, trips=trips, capacities=CAPACITIES, expected=expected, source='constructed') | kwargs

    start = 2_000
    relay = trip('H53', start, count=53, cells=(1, 2, 3, 4))
    a = trip('A', start)
    b = trip('B', a['depart'])
    yield row('relay53', [relay], 'SCHEDULE_CERTIFIED', deadline=relay['depart'])
    yield row('whole_ticket53_declared_four', [relay], 'INVALID_SCHEDULE', staging_mode='whole_ticket')
    yield row('whole_ticket53_declared_53', [relay | {'resources': relay['resources'] | {'staging': list(range(1, 54))}}],
              'INVALID_SCHEDULE', staging_mode='whole_ticket')
    yield row('adjacent_same_resources', [a, b], 'SCHEDULE_CERTIFIED')
    yield row('dock_locked_while_sealing', [a, trip('C', a['load_end'], crew=2, cells=(2,))], 'INVALID_SCHEDULE')
    yield row('crew_locked_until_load_end', [a, trip('D', start, dock=2, cells=(2,))], 'INVALID_SCHEDULE')
    yield row('second_shift_continuation', [a], 'SCHEDULE_CERTIFIED', capacities=CAPACITIES | {'crew': [(0, 2), (start+1, 0)]})
    yield row('continuous_shift_failure', [a], 'INVALID_SCHEDULE', capacity_policy='continuous',
              capacities=CAPACITIES | {'crew': [(0, 2), (start+1, 0)]})
    yield row('booking_without_lead', [a | {'called': start - 1799}], 'INVALID_SCHEDULE')
    yield row('vehicle_without_return', [a, b | {'vehicle_id': 'A', 'cycle': 2}], 'INVALID_SCHEDULE')
    yield row('departure_after_cutoff', [a], 'INVALID_SCHEDULE', deadline=a['depart']-1)


def simulation_cases(path):
    stage = json.loads((path / 'raw/stage-results.json').read_text(encoding='utf-8'))
    orders = json.loads((path / 'inputs/orders.json').read_text(encoding='utf-8'))
    miss = stage['packing']['miss']
    witness = miss['witness']
    if miss['selected'] or miss['placements'] or not miss['attempted_hus']:
        raise ValueError('MISSING_FINITE_SEARCH_FAILURE_IN_FROZEN_FIXTURE')
    selection = dict(orders=orders['miss'], truck=witness['truck'], selected_order_ids=witness['order_ids'],
                     source=f'simulation/{path.name}/raw/stage-results.json packing.miss')
    geometry = [selection | dict(id='cross_group_heuristic_miss', search_status='HEURISTIC_NOT_FOUND', expected='HEURISTIC_NOT_FOUND'),
                selection | dict(id='cross_group_witness_three_hu', placements=witness['placements'], expected='GEOMETRY_CERTIFIED')]

    raw = path / 'worlds/dock_shared/events.jsonl'
    events = [json.loads(line) for line in raw.read_text(encoding='utf-8').splitlines()]
    terminal = stage['resources']['dock_terminal']
    trips = []
    for tid, run in terminal['trips'].items():
        trip_events = [event for event in events if event.get('trip_id') == tid]
        plan = []
        for kind, key in (('START_LOADING', 'start'), ('LOADING_COMPLETED', 'load_end'), ('DISPATCH', 'depart')):
            if [event['t'] for event in trip_events if event['kind'] == kind] != [run[key]]:
                raise ValueError(f'INCONSISTENT_RAW_TRIP_TIMES:{tid}:{kind}')
        observed = [event for event in events if event.get('vehicle_id') == run['vehicle_id'] and event.get('cycle') == run['cycle']]
        for kind, key in (('CALLED', 'called'), ('VEHICLE_ARRIVED', 'arrived')):
            if [event['t'] for event in observed if event['kind'] == kind] != [run[key]]:
                raise ValueError(f'INCONSISTENT_RAW_BOOKING_TIMES:{tid}:{kind}')
        resources = {pool: [] for pool in certificate.POOL_NAMES}
        for event in trip_events:
            if event['kind'] == 'RESOURCE_ACQUIRED':
                if event['t'] != run['start']:
                    raise ValueError(f'ACQUIRE_OUT_OF_PHASE:{tid}')
                resources[event['pool']].append(event['unit'])
            if event['kind'] == 'RESOURCE_RELEASED':
                plan.append((event['pool'], event['unit'], event['t']))
        if sorted(plan) != sorted((pool, unit, run['load_end'] if pool in ('crew', 'fork') else run['depart'])
                                  for pool, units in resources.items() for unit in units):
            raise ValueError(f'INCONSISTENT_RAW_RELEASE:{tid}')
        order_ids = json.loads(run['orders_json'])
        ready = {event['order_id']: event['t'] for event in events if event['kind'] == 'ORDER_READY'}
        if any(ready[identity] > run['start'] for identity in order_ids):
            raise ValueError(f'RAW_ORDER_NOT_READY:{tid}')
        trips.append({key: run[key] for key in ('vehicle_id', 'cycle', 'route', 'called', 'arrived', 'start', 'load_end', 'depart', 'hu_count')}
                     | dict(id=tid, resources=resources, order_ids=order_ids, return_at=run['return_due'],
                            eligible_routes=terminal['vehicles'][run['vehicle_id']]['eligible']))
    if len(trips) != 2:
        raise ValueError('EXPECTED_TWO_RAW_TRIPS')
    first, second = sorted(trips, key=lambda t: t['start'])
    if not first['load_end'] <= second['arrived'] < first['depart'] == second['start']:
        raise ValueError('EXPECTED_READY_TRUCK_DURING_PREVIOUS_DOCK_HOLD')
    offset = second['start'] - second['arrived']
    shifted = second | {key: second[key] - offset for key in ('start', 'load_end', 'depart', 'return_at')}
    common = dict(capacities=CAPACITIES | {'crew': [(0, 2), (7*3600, 4), (19*3600, 2)]}, deadline=terminal['end'],
                  dock_by_route={'兰州': 1}, forklifts_by_dock={1: [1, 2]})
    schedule = [common | dict(id='cross_group_observed_dock_interval', trips=[first, second], expected='SCHEDULE_CERTIFIED',
                             source=f'simulation/{path.name}/worlds/dock_shared/events.jsonl'),
                common | dict(id='cross_group_advanced_start_counterfactual', trips=[first, shifted], expected='INVALID_SCHEDULE',
                              source='constructed earlier second start from the same dock events')]
    return geometry, schedule


def file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, data):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def run(destination, boundary, simulation, command):
    started = datetime.now().astimezone().isoformat()
    geometry = list(geometry_cases(boundary))
    schedules = list(schedule_cases())
    if simulation is not None:
        extra_geometry, extra_schedules = simulation_cases(simulation)
        geometry.extend(extra_geometry)
        schedules.extend(extra_schedules)
    destination.mkdir(parents=True, exist_ok=False)
    sources = [Path(__file__), Path(certificate.__file__), ROOT / 'tests/test_serviceability_certificate.py']
    for source in sources:
        archived = destination / 'source' / source.relative_to(ROOT)
        archived.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, archived)
    write_json(destination / 'cases.json', {'geometry': geometry, 'schedule': schedules})
    identity = {
        'version': certificate.VERSION, 'started': started, 'command': command, 'working_directory': str(ROOT),
        'repo_head': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'git_dirty': bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip()),
        'source': {str(p.relative_to(ROOT)): file_sha(p) for p in sources},
        'input': ({str(boundary / name): file_sha(boundary / name) for name in FROZEN_INPUTS}
                  | ({str(simulation / name): file_sha(simulation / name) for name in SIMULATION_INPUTS} if simulation else {})),
        'cases_sha256': file_sha(destination / 'cases.json'),
        'environment': {'python': platform.python_version(), 'os': platform.platform(), 'dependency': 'Python standard library'},
        'budget': {'verification_only': True, 'deterministic': True, 'seeds': None, 'repeat': 1, 'max_hu': 81,
                   'maximum_wall_seconds': 10, 'max_trips_per_schedule_case': 2},
        'field_terms_signed': False,
    }
    write_json(destination / 'run_contract.json', identity)
    results = []
    epoch = monotonic()
    frozen = json.loads((destination / 'cases.json').read_text(encoding='utf-8'))
    for suite, check in (('geometry', certificate.classify_outcome), ('schedule', certificate.check_schedule)):
        for row in frozen[suite]:
            begin = monotonic()
            arguments = {k: v for k, v in row.items() if k not in ('id', 'expected', 'source')}
            observed = (check(**arguments) if begin - epoch <= identity['budget']['maximum_wall_seconds']
                        else dict(status='BUDGET_EXCEEDED', reason='AUDIT_WALL_LIMIT', evidence={}))
            results.append(dict(suite=suite, id=row['id'], source=row['source'], expected=row['expected'],
                                result=observed, elapsed_ms=(monotonic()-begin)*1000))
    elapsed = monotonic() - epoch
    passed = sum(row['result']['status'] == row['expected'] for row in results)
    status = 'SUCCESS' if passed == len(results) and elapsed <= identity['budget']['maximum_wall_seconds'] else 'FAILED'
    write_json(destination / 'raw_results.json', results)
    write_json(destination / 'manifest.json', identity | {
        'status': status, 'end': datetime.now().astimezone().isoformat(), 'elapsed_seconds': elapsed,
        'cases': len(results), 'matched_expected': passed, 'exit_code': 0 if status == 'SUCCESS' else 1,
        'hashes': {name: file_sha(destination / name) for name in ('run_contract.json', 'cases.json', 'raw_results.json')},
    })
    print(f'{status}: {passed}/{len(results)} matched the frozen status expectations in {elapsed:.3f}s')
    return 0 if status == 'SUCCESS' else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--boundary', type=Path, default=BOUNDARY)
    parser.add_argument('--simulation', type=Path)
    arguments = parser.parse_args()
    command = ['python', '-B', '-m', 'experiments.serviceability.certificate_run', '--out', str(arguments.out),
               '--boundary', str(arguments.boundary)]
    if arguments.simulation is not None:
        command.extend(['--simulation', str(arguments.simulation)])
    raise SystemExit(run(arguments.out, arguments.boundary.resolve(), arguments.simulation, command))


if __name__ == '__main__':
    main()
