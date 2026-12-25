"""Replay two frozen synthetic orders with an anonymous small-batch fallback."""

import argparse
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from importlib.metadata import version
from itertools import product
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from time import perf_counter
from unittest.mock import patch

from .booking_challenge import (
    DETERMINISTIC_SECONDS, HASH_SEED, WALL_SECONDS, floor_search, sha,
)
from .cohort import ENGINE, ROOT, TRUCKS
from .dispatch_manifest import check_dispatch_manifest, reported_geometry
from .manifest_run import BATCH, adapt_world, read_csv, read_json
from .stage_probe import NATIVE, iso_now

import shared_sim
import s1_policy
from batch_pack import pack_orders
from constraints import Rejected, ordered_check


PAIR_ORDERS = BATCH / 'simulation/miss-economics-01/orders.json'
PERTURBATIONS = BATCH / 'raw/cohort/results.json'
VERSION = 'serviceability-anonymous-floor-repair-v1'
MAX_ARM_WALL_S = 45
ANONYMOUS_LANE = 'ANONYMOUS'


def json_file(path, value):
    with path.open('x', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')


def ds(value):
    return Decimal(str(value))


def eligible(orders, truck, kwargs):
    units = [hu for order in orders for hu in order['hus']]
    if not 2 <= len(units) <= min(kwargs.get('max_hus', 52), 3, truck.get('trip_hu_limit', 80)):
        return 'HU_RANGE'
    if truck.get('reserved_x_cm') or truck.get('front_clearance_cm', 0):
        return 'UNSUPPORTED_BODY_PROFILE'
    if any(h.get('shape', 'box') != 'box' or h.get('category', 'general') != 'general'
           or h.get('load_after') or any(h.get('cg_offset_cm', (0, 0, 0))) for h in units):
        return 'UNSUPPORTED_FLOOR_CONTRACT'
    bounds = tuple(ds(truck[k])/100 for k in ('length_cm', 'width_cm', 'height_cm'))
    sides = [tuple(ds(h[k]) for k in ('l', 'w', 'h')) for h in units]
    if any(not all(0 < item <= bound for item, bound in zip(shape, bounds)) for shape in sides):
        return 'FIXED_ORIENTATION_OR_DIMENSION'
    mass = sum(ds(h['kg']) for h in units)
    declared = sum(ds(order['m3']) for order in orders)
    envelope = sum(l*w*h for l, w, h in sides)
    mass_limit = ds(kwargs.get('max_kg') if kwargs.get('max_kg') is not None else truck['max_kg'])
    volume_limit = ds(kwargs.get('max_m3') if kwargs.get('max_m3') is not None else truck['max_m3'])
    if max(mass, sum(ds(o['kg']) for o in orders)) > mass_limit or max(declared, envelope) > volume_limit:
        return 'SCALAR_CAPACITY'
    return 'ELIGIBLE'


def anonymous_problem(batch, truck):
    candidates, decode = [], {}
    dimensions = ('l', 'w', 'h', 'kg', 'pieces', 'fragile', 'can_stack', 'max_top_load_kg', 'unload_seq', 'category', 'shape')
    for oi, order in enumerate(batch):
        group = []
        for hi, hu in enumerate(order['hus']):
            surrogate = f'hu-{oi}-{hi}'
            decode[sha((HASH_SEED + surrogate).encode())] = hu['id']
            group.append({key: hu[key] for key in dimensions if key in hu} | {'id': surrogate})
        candidates.append(dict(id=f'ord-{oi}', route=ANONYMOUS_LANE, hus=group,
                               kg=order['kg'], m3=order['m3'], pieces=order['pieces']))
    body = {key: truck[key] for key in ('length_cm', 'width_cm', 'height_cm', 'max_kg', 'max_m3')}
    if 'trip_hu_limit' in truck:
        body['trip_hu_limit'] = truck['trip_hu_limit']
    return candidates, body, decode


def timed_repair(batch, truck):
    anonymous, body, decode = anonymous_problem(batch, truck)
    start = perf_counter()
    proof = floor_search(anonymous, body)
    timing = re.search(r'^deterministic_time:\s*(\S+)', proof.get('solver_response', ''), re.M)
    deterministic = float(timing[1]) if timing else None
    wall = proof.get('solver_seconds')
    reached = (wall is not None and wall >= WALL_SECONDS * .99
               or deterministic is not None and deterministic >= DETERMINISTIC_SECONDS * .99)
    audit = dict(solver=proof, configured_wall_s=WALL_SECONDS, configured_deterministic_s=DETERMINISTIC_SECONDS,
                 solver_observed_deterministic_s=deterministic, wall_or_deterministic_limit_near=reached,
                 budget_status=('LIMIT_NEAR' if reached else 'UNKNOWN_TERMINATION' if proof['status'] == 'UNKNOWN' else 'NOT_OBSERVED'),
                 original_layout=[], dual_certificate=None)
    if proof['certified']:
        poses = [p | {'cargo_id': decode[p['cargo_id']]} for p in proof['positions']]
        audit['original_layout'] = poses
        universe = {h['id']: h for o in batch for h in o['hus']}
        try:
            native = dict(status='PASS', steps=ordered_check(poses, universe, truck, details=True))
        except Rejected as exc:
            native = dict(status='REJECT', reason=str(exc))
        independent = reported_geometry(batch, poses, truck)
        audit['dual_certificate'] = dict(ordered=native, independent=independent)
    verified = audit['dual_certificate']
    audit['accepted'] = bool(verified and verified['ordered']['status'] == 'PASS' and
                             verified['independent']['status'] == 'GEOMETRY_CERTIFIED')
    audit['elapsed_seconds'] = perf_counter()-start
    return audit


def instrument(original, arm, stage, calls):
    def observed(batch, **kwargs):
        batch = list(batch)
        started = perf_counter()
        original_ids, original_poses = original(batch, **kwargs)
        baseline_wall = perf_counter() - started
        gate = 'ORIGINAL_HAS_RESULT' if original_ids or original_poses else eligible(batch, kwargs['truck'], kwargs)
        repair = timed_repair(batch, kwargs['truck']) if gate == 'ELIGIBLE' and arm == 'blind' else None
        applied = repair is not None and repair['accepted']
        selected = [o['id'] for o in batch] if applied else original_ids
        poses = deepcopy(repair['original_layout']) if applied else original_poses
        calls.append(dict(stage=stage, vehicle=kwargs['truck']['type'], count=sum(len(o['hus']) for o in batch),
                          baseline_ids=original_ids, baseline_placements=len(original_poses), baseline_wall_s=baseline_wall,
                          eligibility=gate, repair=repair, applied=applied, selected=selected))
        return selected, poses

    return observed


def world_arm(arm, source, out):
    calls = []
    args = ['shared_sim.py', '--orders', str(source), '--native-root', str(NATIVE), '--scenario', shared_sim.UNLIMITED,
            '--call-mode', 'near_start', '--strategy', 'S1', '--out', str(out)]
    try:
        with patch.object(sys, 'argv', args), patch.object(shared_sim, 'pack_orders', instrument(shared_sim.pack_orders, arm, 'offer', calls)), \
             patch.object(s1_policy, 'pack_orders', instrument(s1_policy.pack_orders, arm, 'native_initial', calls)):
            shared_sim.main()
    finally:
        if out.is_dir():
            json_file(out / 'pack_calls.json', calls)


def call_summary(calls):
    repairs = [row['repair'] for row in calls if row['repair'] is not None]
    return dict(original_calls=len(calls), calls_by_stage=dict(Counter(row['stage'] for row in calls)),
                original_wall_s=sum(row['baseline_wall_s'] for row in calls),
                eligible_original_empty=sum(row['eligibility'] == 'ELIGIBLE' for row in calls),
                cp_calls=len(repairs), applied=sum(row['applied'] for row in calls),
                solver_statuses=dict(Counter(row['solver']['status'] for row in repairs)),
                solver_wall_s=sum(row['solver'].get('solver_seconds', 0) for row in repairs),
                full_repair_wall_s=sum(row['elapsed_seconds'] for row in repairs),
                limits_near=sum(row['wall_or_deterministic_limit_near'] for row in repairs),
                unknown_termination=sum(row['budget_status'] == 'UNKNOWN_TERMINATION' for row in repairs))


def readback(world, orders):
    manifest = adapt_world(world, orders)
    result = check_dispatch_manifest(**manifest)
    config = read_json(world / 'config.json')
    prices = config['tariff']['quotes_cents']
    fees = read_csv(world / 'costs.csv')
    ledger = Counter()
    events = [json.loads(line) for line in (world / 'events.jsonl').read_text(encoding='utf-8').splitlines()]
    for row in fees:
        ledger[row['component']] += int(row['amount_cents'])
    by_trip = {}
    trip_ids = {t['id'] for t in manifest['trips']}
    if len(trip_ids) != 2 or set(row['trip_id'] for row in fees) != trip_ids:
        raise ValueError('UNEXPECTED_TRIP_OR_UNATTRIBUTED_FEE')
    for trip in manifest['trips']:
        tid = trip['id']
        truck = manifest['vehicles'][trip['vehicle_id']]['truck']['type']
        quote = prices[trip['route']][truck]
        waited = max(0, trip['start'] - trip['arrived'] - config['free_seconds'])
        expected_wait = (waited * config['wait_cents_per_hour'] + 1800) // 3600
        entries = Counter((row['component'], int(row['start']), int(row['end']), int(row['amount_cents']))
                          for row in fees if row['trip_id'] == tid)
        event_fees = Counter((row['component'], row['start'], row['end'], row['amount_cents'])
                             for row in events if row['kind'] == 'COST_BOOKED' and row['trip_id'] == tid)
        expected_fees = Counter({('VEHICLE_WAIT', trip['arrived'], trip['start'], expected_wait): 1,
                                 ('TRANSPORT', trip['depart'], trip['depart'], quote): 1})
        if entries != expected_fees or event_fees != expected_fees:
            raise ValueError(f'LEDGER_JOIN_FAILED:{tid}')
        by_trip[tid] = dict(model=truck, route=trip['route'], quote_cents=quote, wait_cents=expected_wait,
                            **{k: trip[k] for k in ('order_ids', 'called', 'arrived', 'start', 'load_end', 'depart', 'hu_count')})
    calls = read_json(world / 'pack_calls.json')
    status = read_json(world / 'run_status.json')
    if (result['status'] != 'DEPARTURE_MANIFEST_CERTIFIED' or status['status'] != 'COMPLETE'
            or status['horizon'] != manifest['deadline'] or status['completed'] != len(orders)):
        raise ValueError(f'INCOMPLETE_ARM:{result}:{status}')
    by_order = {oid: by_trip[tid] for oid, tid in result['evidence']['assigned_orders'].items()}
    return dict(manifest=manifest, verdict=result, trips=by_trip, order_departures={oid: row['depart'] for oid, row in by_order.items()},
                cash_cents=sum(ledger.values()), components_cents=dict(ledger), call_summary=call_summary(calls), quotes_cents=prices)


def static_trials(frozen):
    grid = list(product((-5, 0, 5), (40, 50, 60)))
    variants = frozen['three_box_perturbations']
    if [(v['length_delta_cm'], v['height_cm']) for v in variants] != grid:
        raise ValueError('FROZEN_PERTURBATION_GRID_MISMATCH')
    logs, inputs = [], []
    truck = TRUCKS['6.8米']
    probe = instrument(pack_orders, 'blind', 'static', logs)
    for variant in variants:
        batch = variant['research_orders']
        probe(batch, truck=truck)
        delta, height = variant['length_delta_cm'], variant['height_cm']
        logs[-1].update(length_delta_cm=delta, height_cm=height)
        inputs.append(dict(length_delta_cm=delta, height_cm=height, batch=batch, truck=truck))
    return inputs, logs


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    orders = read_json(PAIR_ORDERS)
    if sorted(len(row['hus']) for row in orders) != [1, 3] or len({o['route'] for o in orders}) != 2:
        raise ValueError('UNEXPECTED_FROZEN_PAIRED_COHORT')
    fixture = out / 'orders.json'
    shutil.copyfile(PAIR_ORDERS, fixture)
    dependencies = [Path(__file__), Path(__file__).with_name('booking_challenge.py'), Path(__file__).with_name('cohort.py'),
                    Path(__file__).with_name('stage_probe.py'), Path(__file__).with_name('dispatch_manifest.py'),
                    Path(__file__).with_name('independent_certificate.py'), Path(__file__).with_name('manifest_run.py'),
                    Path(__file__).with_name('certificate_run.py'), *sorted(ENGINE.glob('*.py'))]
    for path in dependencies:
        target = out / 'source' / path.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    contract = dict(version=VERSION, source={p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in dependencies},
                    inputs={p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in (PAIR_ORDERS, PERTURBATIONS)},
                    start=iso_now(), git_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                    git_dirty=bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip()),
                    python=sys.version.split()[0], ortools=version('ortools'), cp_workers=1, random_seed=0,
                    wall_s_per_solve=WALL_SECONDS, det_s_per_solve=DETERMINISTIC_SECONDS, outer_wall_s_per_arm=MAX_ARM_WALL_S,
                    original='identical unmodified pack_orders on every call in both arms',
                    trigger='original empty, eligible fixed direction all-floor 2–3 units, bounded by the current call capacities',
                    budget='the treatment alone has one extra CP-SAT solve per eligible empty original call',
                    selection_history='known example and nine frozen adversarial variants, not a holdout',
                    command=[sys.executable, '-B', '-m', 'experiments.serviceability.blind_repair', '--out', str(out)])
    json_file(out / 'design-freeze.json', contract)
    try:
        measured = {}
        for arm in ('normal', 'blind'):
            argv = [sys.executable, '-B', '-m', 'experiments.serviceability.blind_repair', '--arm', arm,
                    '--orders', str(fixture), '--out', str(out / arm)]
            with (out / f'{arm}-console.log').open('wb') as stream:
                subprocess.run(argv, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT, timeout=MAX_ARM_WALL_S, check=True)
            measured[arm] = readback(out / arm, orders)
        base, alternative = measured['normal'], measured['blind']
        if (base['manifest']['deadline'] != alternative['manifest']['deadline'] or base['quotes_cents'] != alternative['quotes_cents']
                or base['call_summary']['cp_calls']):
            raise ValueError('WORLD_CONTRACT_MISMATCH')
        desired_routes = {o['route'] for o in orders}
        floor = sum(min(base['quotes_cents'][route].values()) for route in desired_routes)
        if min(base['cash_cents'], alternative['cash_cents']) < floor:
            raise ValueError('CASH_BELOW_ANALYTICAL_LOWER_BOUND')
        static_inputs, static = static_trials(read_json(PERTURBATIONS))
        json_file(out / 'static-inputs.json', static_inputs)
        json_file(out / 'static-results.json', static)
        comparison = dict(arms=measured, delta_cents=base['cash_cents']-alternative['cash_cents'],
                          exact_order_departures_equal=base['order_departures'] == alternative['order_departures'],
                          fixed_tariff_nonnegative_wait_lower_bound_cents=floor,
                          blind_improvement_room_cents=alternative['cash_cents']-floor, static=call_summary(static))
        json_file(out / 'comparison.json', comparison)
        contract.update(status='SUCCESS', exit_code=0)
        print(json.dumps({k: v for k, v in comparison.items() if k != 'arms'}, ensure_ascii=False))
    except BaseException as exc:
        contract.update(status='FAILED', exit_code=1, error=f'{type(exc).__name__}: {exc}')
        raise
    finally:
        contract.update(end=iso_now(), artifacts={p.relative_to(out).as_posix(): sha(p.read_bytes())
                                                 for p in sorted(out.rglob('*')) if p.is_file()})
        json_file(out / 'manifest.json', contract)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--arm', choices=('normal', 'blind'))
    parser.add_argument('--orders', type=Path)
    options = parser.parse_args()
    if options.arm:
        world_arm(options.arm, options.orders.resolve(), options.out.resolve())
    else:
        run(options.out.resolve())


if __name__ == '__main__':
    main()
