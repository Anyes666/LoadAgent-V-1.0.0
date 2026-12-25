"""Isolate the archived C reservation mechanism on the six R07 continuations."""

import argparse
import ast
from collections import Counter
from datetime import datetime, timezone
import difflib
import hashlib
import json
from pathlib import Path
import runpy
import sys
import time
import traceback


ROOT = Path(__file__).resolve().parents[2]
RESEARCH = ROOT / 'artifacts/research-initiative'
R07 = RESEARCH / 'RUN_20261202_000830_hidden-suffix/simulation'
R08 = RESEARCH / 'RUN_20261202_001600_reservation-ablation'
ARCHIVE = ROOT / 'artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock'
ENGINE = ROOT / 'warehouse_execution/competition_docks/economic_20h'
HARNESS = Path(__file__).with_name('hidden_suffix.py')
FROZEN = R08 / 'frozen'
OUT = R08 / 'simulation/six-c-01'
FUTURES = ('F0', 'F1', 'F2')
ARMS = ('normal', 'first_cheapest')
OLD_FILES = ('config.json', 'costs.csv', 'orders.csv', 'trips.csv', 'events.jsonl',
             'first-action.json', 'first-public-prefix.json', 'public-quotation.jsonl',
             'terminal_vehicles.json', 'departure-certificate.json', 'run_status.json',
             'native.jsonl', 'topups.jsonl', 'financial.jsonl')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def write(path, item):
    with path.open('x', encoding='utf-8', newline='\n') as output:
        json.dump(item, output, ensure_ascii=False, indent=2, allow_nan=False)
        output.write('\n')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def utc():
    return datetime.now(timezone.utc).isoformat()


def replace(text, old, new):
    require(text.count(old) == 1, f'non-unique source anchor: {old}')
    return text.replace(old, new, 1)


def source(path):
    return path.read_text(encoding='utf-8')


def checked_input():
    inputs = R07 / 'frozen-inputs'
    manifest = read(inputs / 'input-manifest.json')
    design = inputs / 'design-freeze.json'
    require(sha(design) == manifest['design_sha256'], 'R07 design differs')
    require(tuple(manifest['worlds']) == FUTURES and manifest['cutoff_s'] == 172800,
            'R07 input grid differs')
    for name, item in manifest['worlds'].items():
        require(item['name'] == f'{name}.json' and sha(inputs / item['name']) == item['sha256'], name)
    prior_sources = {ROOT / name: value for name, value in read(design)['source_sha256'].items()}
    require(all(sha(p) == v for p, v in prior_sources.items()), 'R07 effective sources differ')
    return prior_sources, inputs, manifest


def c_sources():
    trial_root = ARCHIVE / 'trial_engine'
    # These are the archived active C blocks; A's offer hook and B's repair are omitted.
    additions = {
        'shared_sim.py': (
            ('class World:\n', 'from reservation_only import Reservations\n\n\nclass World:\n', ()),
            ('        self.start_wall = time.monotonic()\n',
             "        self.reservations = Reservations()\n"
             "        self.writers['factor'] = (self.out/'factor.jsonl').open('x',encoding='utf-8')\n",
             ("self.reservations = factor.Reservations()",
              "self.writers['factor'] = (self.out/'factor.jsonl').open('x',encoding='utf-8')")),
            ('            ready=list(self.ready[route].values())\n',
             "            ready=self.reservations.available(ready)\n"
             "            vehicles=[v for v in vehicles if v['status']=='MARKET']\n"
             "            if not ready or not vehicles:continue\n",
             ("ready=self.reservations.available(ready)",
              "vehicles=[v for v in vehicles if v['status']=='MARKET']",
              "if not ready or not vehicles:continue")),
            ("            self.event('CALLED',vehicle_id=v['id'],cycle=v['cycle'],demand_route=route,\n",
             "            self.reservations.book((v['id'],v['cycle']),candidate_ids)\n"
             "            self.log('factor',dict(kind='C_BOOK',vehicle=v['id'],cycle=v['cycle'],ids=candidate_ids))\n",
             ("self.reservations.book((v['id'],v['cycle']),candidate_ids)",
              "self.log('factor',dict(kind='C_BOOK',vehicle=v['id'],cycle=v['cycle'],ids=candidate_ids))")),
            ("        v.update(status='LOADING',trip_id=tid)\n",
             "        released=self.reservations.finish((v['id'],v['cycle']),ids)\n"
             "        self.log('factor',dict(kind='C_CONFIRM',vehicle=v['id'],cycle=v['cycle'],actual=ids,released=released,trip=tid))\n",
             ("released=self.reservations.finish((v['id'],v['cycle']),ids)",
              "self.log('factor',dict(kind='C_CONFIRM',vehicle=v['id'],cycle=v['cycle'],actual=ids,released=released,trip=tid))")),
            ('        obs=dict(now=self.t,end=self.end,route=route,ready=actual,forecasts=forecast,\n',
             "                 reserved_elsewhere=[o['id'] for o in actual if self.reservations.owner.get(o['id'],(v['id'],v['cycle']))!=(v['id'],v['cycle'])],\n",
             ("reserved_elsewhere=[o['id'] for o in actual if self.reservations.owner.get(o['id'],(v['id'],v['cycle']))!=(v['id'],v['cycle'])],",)),
        ),
        'freight_selection.py': (
            ('    ready=world.ready[route]\n',
             "    ready={o['id']:o for o in world.reservations.available(ready.values(),(v['id'],v['cycle']))}\n",
             ("ready={o['id']:o for o in world.reservations.available(ready.values(),(v['id'],v['cycle']))}",)),
        ),
    }
    replacements = {
        'shared_sim.py': ((
            '            oldest = self.rank(route)[0][0]\n'
            '            disclosed_count = len(self.ready[route])\n'
            "            disclosed_hus = sum(len(o['hus']) for o in self.ready[route].values())\n",
            "            oldest=min(o['ready'] for o in ready)\n"
            '            disclosed_count=len(ready)\n'
            "            disclosed_hus=sum(len(o['hus']) for o in ready)\n"),),
        's1_policy.py': ((
            '        rows = sorted(obs["ready"], key=lambda order: (order["ready"], order["id"]))\n',
            '        rows = sorted((o for o in obs["ready"] if o["id"] not in obs.get("reserved_elsewhere", ())), key=lambda order: (order["ready"], order["id"]))\n'),),
    }
    data = {}
    for base in sorted(ENGINE.glob('*.py')):
        require(sha(base) == sha(ARCHIVE / 'base_engine' / base.name), f'base engine differs: {base.name}')
        if base.name not in additions and base.name not in replacements:
            data[base.name] = base.read_bytes()
            continue
        prior = source(trial_root / base.name)
        text = source(base)
        for anchor, inserted, archived in additions.get(base.name, ()):
            require(all(line in prior for line in archived), f'missing archived C anchor: {base.name}')
            if anchor == 'class World:\n':
                text = replace(text, anchor, inserted)
            elif "self.event('CALLED'" in anchor or "v.update(status='LOADING'" in anchor:
                text = replace(text, anchor, inserted + anchor)
            else:
                text = replace(text, anchor, anchor + inserted)
        for old, new in replacements.get(base.name, ()):
            require(new in prior, f'missing archived replacement: {base.name}')
            text = replace(text, old, new)
        newline = '\r\n' if b'\r\n' in base.read_bytes() else '\n'
        data[base.name] = text.replace('\n', newline).encode('utf-8')
    factor = source(trial_root / 'factor_policy.py')
    classes = [node for node in ast.parse(factor).body if isinstance(node, ast.ClassDef) and node.name == 'Reservations']
    require(len(classes) == 1, 'archive must contain one Reservations class')
    data['reservation_only.py'] = (ast.get_source_segment(factor, classes[0]) + '\n').encode('utf-8')
    return data


def c_harness():
    text = replace(source(HARNESS), 'ENGINE = ROOT / "warehouse_execution/competition_docks/economic_20h"',
                   'ENGINE = EFFECTIVE_ENGINE')
    return replace(text, '    assert not hasattr(w,"reservations")\n', '    assert hasattr(w,"reservations")\n')


def freeze():
    prior_sources, inputs, manifest = checked_input()
    data = c_sources()
    prior = [*prior_sources, *inputs.glob('*.json'), HARNESS, Path(__file__).resolve(),
             R07 / 'verify_terminal_ledger.py', R07 / 'six-01/terminal-ledger-verification.json',
             R08 / 'reviewer/preregister.md', ROOT / 'experiments/cost_loading/prepare.py',
             *(ARCHIVE / 'base_engine' / p.name for p in ENGINE.glob('*.py')),
             *(ARCHIVE / 'trial_engine' / n for n in ('shared_sim.py', 's1_policy.py', 'freight_selection.py', 'factor_policy.py')),
             *(R07 / 'six-01' / f / arm / file for f in FUTURES for arm in ARMS for file in OLD_FILES),
             *(R07 / 'six-01' / f / (arm + '-summary.json') for f in FUTURES for arm in ARMS)]
    required = {p.relative_to(ROOT).as_posix(): sha(p) for p in prior}
    FROZEN.mkdir(parents=True, exist_ok=False)
    target = FROZEN / 'engine'
    target.mkdir()
    diffs = []
    for name, raw in data.items():
        effective = target / name
        effective.write_bytes(raw)
        compile(raw, str(effective), 'exec')
        base = ENGINE / name
        diffs.extend(difflib.unified_diff(source(base).splitlines(keepends=True) if base.exists() else [],
                     source(effective).splitlines(keepends=True), f'BASE/{name}', f'C_ONLY/{name}'))
    harness = FROZEN / 'hidden_suffix_c.py'
    harness.write_text(c_harness(), encoding='utf-8', newline='\n')
    compile(source(harness), str(harness), 'exec')
    diffs.extend(difflib.unified_diff(source(HARNESS).splitlines(keepends=True),
                 source(harness).splitlines(keepends=True), 'R07/hidden_suffix.py', 'R08/hidden_suffix_c.py'))
    patch = FROZEN / 'effective.patch'
    patch.write_text(''.join(diffs), encoding='utf-8', newline='\n')
    design = dict(frozen_utc=utc(), maximum_new_worlds=6, closed_old_worlds=6, cutoff_s=manifest['cutoff_s'],
                  input_identity={f: manifest['worlds'][f] for f in FUTURES},
                  source_and_old_evidence_sha256=required,
                  effective_sha256={p.relative_to(ROOT).as_posix(): sha(p) for p in (*target.glob('*.py'), harness, patch)},
                  invocation='python -B -m experiments.serviceability.reservation_ablation --run',
                  approval='reviewer/release.json with FIRST_EXECUTION_APPROVED and exact design_sha256',
                  environment='Python default project environment; simulation is one fresh process with no retries',
                  difference='Archived C only in three original modules and class extraction. R07 harness import path and active C guard only.')
    write(FROZEN / 'design.json', design)
    print(sha(FROZEN / 'design.json'))


def raw_arm(path, summary, evidence, independent, order_path, enabled):
    rows = evidence['rows']
    events = rows(path / 'events.jsonl')
    calls = [e for e in events if e['kind'] == 'CALLED']
    starts = [e for e in events if e['kind'] == 'START_LOADING']
    first = read(path / 'first-action.json')
    timeline = rows(path / 'public-quotation.jsonl')
    trips = rows(path / 'trips.csv')
    menus = []
    for c in calls:
        matching = [r for r in timeline if r['phase'] == 'reservation' and r['t'] == c['t'] and r['menu']
                    and r['route'] == c['demand_route']
                    and r['menu'][r['selected_index']]['stage'] == 'MARKET'
                    and r['menu'][r['selected_index']]['vehicle_id'] == c['vehicle_id']
                    and r['menu'][r['selected_index']]['ticket_ids'] == c['booking_order_ids']
                    and r['menu'][r['selected_index']]['quote_cents'] == c['offered_quote_cents']]
        require(len(matching) == 1, f'call menu evidence count {path.name}/{c["vehicle_id"]}: {len(matching)}')
        menus.append(dict(t=c['t'], vehicle=c['vehicle_id'], model=c['vehicle_type'],
                          tickets=c['booking_order_ids'], quote_cents=c['offered_quote_cents'],
                          ready_ids=[o['id'] for o in matching[0]['ready']], selected_index=matching[0]['selected_index'],
                          menu=[{k: a[k] for k in ('vehicle_id', 'model', 'ticket_ids', 'quote_cents', 'stage')}
                                for a in matching[0]['menu']]))
    factor = rows(path / 'factor.jsonl') if enabled else []
    open_bookings = {}
    owner = {}
    if enabled:
        by_call = {(c['vehicle_id'], c['cycle']): c for c in calls}
        by_trip = {(t['vehicle_id'], int(t['cycle'])): t for t in trips}
        seen_books, seen_confirms = set(), set()
        for item in factor:
            key = (item['vehicle'], item['cycle'])
            if item['kind'] == 'C_BOOK':
                call = by_call[key]
                ids = set(item['ids'])
                require(key not in seen_books and not ids.intersection(owner)
                        and item['ids'] == call['booking_order_ids'] and item['t'] == call['t'], 'C_BOOK conflict')
                seen_books.add(key)
                open_bookings[key] = ids
                owner.update(dict.fromkeys(ids, key))
            else:
                require(item['kind'] == 'C_CONFIRM' and key not in seen_confirms, 'C_CONFIRM conflict')
                trip = by_trip[key]
                ids = set(item['actual'])
                booked = open_bookings.pop(key)
                require(all(owner.get(oid, key) == key for oid in ids)
                        and item['actual'] == json.loads(trip['orders_json'])
                        and item['t'] == int(trip['start']) and item['trip'] == trip['trip_id']
                        and set(item['released']) == booked - ids, 'C_CONFIRM assignment or release differs')
                seen_confirms.add(key)
                for oid in booked:
                    del owner[oid]
        require(seen_books == set(by_call) and seen_confirms == set(by_trip), 'C bookings or confirmations missing')
    terminal = summary['terminal']
    if independent is None:
        full = read(path / 'departure-certificate.json')
        unresolved = set(terminal['active_vehicle_states'])
        independent = dict(cash_cents=summary['cash_cents'], cash_components=summary['fees'],
                           departed_tickets={k: o['departing_s'] for k, o in summary['order_outcomes'].items()},
                           effective_terminal_vehicles=[dict(vehicle=c['vehicle_id'], model=c['vehicle_type'],
                               called=c['t'], terminal_status=terminal['active_vehicle_states'][c['vehicle_id']],
                               undispatched_offer_cents=c['offered_quote_cents']) for c in calls if c['vehicle_id'] in unresolved],
                           completion_manifest='INDEPENDENT_AUDIT_INCOMPLETE',
                           strict_full_world_certificate=full['status'], strict_full_world_reason=full['reason'],
                           settled=False)
    require(summary['cash_cents'] == independent['cash_cents'], 'independent cash disagrees')
    require(independent['departed_tickets'] == {oid: o['departing_s'] for oid, o in summary['order_outcomes'].items()},
            'independent ticket times disagree')
    require(sum(v['undispatched_offer_cents'] for v in independent['effective_terminal_vehicles'])
            == terminal['unpaid_locked_quote_cents'], 'independent terminal locked quote disagrees')
    return dict(factor_c=enabled, cash_cents=independent['cash_cents'], cash_components=independent['cash_components'],
                settled=independent['settled'], terminal=terminal, outstanding=independent['effective_terminal_vehicles'],
                within_24h=summary['within_24h'], within_48h=summary['within_48h'], order_outcomes=summary['order_outcomes'],
                calls=menus, later_calls=menus[1:], same_second_extra_calls=sum(c['t'] == first['t'] for c in calls[1:]),
                first_start_event=starts[0] if starts else None, tours=summary['tours'], reservations=factor,
                open_reservations=[dict(vehicle=key[0], cycle=key[1], tickets=sorted(ids))
                                   for key, ids in open_bookings.items()],
                initial_menu=first['pre_action_snapshot']['menu'], initial_choice=first['selected_menu_entry'],
                prefix_sha256=first['public_prefix_sha256'], snapshot_sha256=first['snapshot_sha256'],
                certification=dict(departures=independent['completion_manifest'], world=independent['strict_full_world_certificate'],
                                   world_reason=independent['strict_full_world_reason']), input_sha256=sha(order_path))


def compare(groups, inputs, make_audit):
    old_audit = read(R07 / 'six-01/terminal-ledger-verification.json')
    result = {}
    for future in FUTURES:
        old = R07 / 'six-01' / future
        new = OUT / future
        cells = {'off': {}, 'on': {}}
        first_parity = {}
        order_path = inputs / f'{future}.json'
        for arm in ARMS:
            cells['off'][arm] = raw_arm(old / arm, read(old / f'{arm}-summary.json'), make_audit,
                                        old_audit[future][arm], order_path, False)
            if 'order_outcomes' not in groups[future][arm]:
                cells['on'][arm] = groups[future][arm]
                first_parity[arm] = False
                continue
            audit_issue = None
            try:
                new_audit = make_audit['audit'](new / arm, order_path)
            except (AssertionError, ValueError, KeyError, TypeError) as error:
                new_audit = None
                audit_issue = f'{type(error).__name__}: {error}'
            cells['on'][arm] = raw_arm(new / arm, groups[future][arm], make_audit, new_audit, order_path, True)
            if audit_issue is not None:
                cells['on'][arm]['independent_audit_issue'] = audit_issue
            first_parity[arm] = all((old / arm / name).read_bytes() == (new / arm / name).read_bytes()
                                    for name in ('first-action.json', 'first-public-prefix.json'))
        normal_parity = {name: (old / 'normal' / name).read_bytes() == (new / 'normal' / name).read_bytes()
                         for name in ('events.jsonl', 'trips.csv', 'costs.csv', 'orders.csv', 'terminal_vehicles.json',
                                      'public-quotation.jsonl') if (new / 'normal' / name).is_file()}
        entry = dict(cells=cells, identical_raw_first_snapshot_and_prefix=first_parity,
                     normal_raw_trajectory_equality=normal_parity)
        if all(first_parity.values()):
            contrasts = {}
            for label, left, right in (
                ('first_cheapest_minus_normal_off', cells['off']['normal'], cells['off']['first_cheapest']),
                ('first_cheapest_minus_normal_on', cells['on']['normal'], cells['on']['first_cheapest']),
                ('C_on_minus_off_normal', cells['off']['normal'], cells['on']['normal']),
                ('C_on_minus_off_first_cheapest', cells['off']['first_cheapest'], cells['on']['first_cheapest']),
            ):
                a, b = left['order_outcomes'], right['order_outcomes']
                du = {oid: b[oid]['departing_s'] - order['departing_s']
                      if b[oid]['departing_s'] is not None and order['departing_s'] is not None else None
                      for oid, order in a.items()}
                diff = right['cash_cents'] - left['cash_cents']
                contrasts[label] = dict(cash_through_cutoff_delta_cents=diff,
                    settled_difference_cents=diff if left['settled'] and right['settled'] else None,
                    departure_delta_s=du,
                    each_ticket_no_later=all(d <= 0 for d in du.values()) if None not in du.values() else None)
            entry['contrasts'] = contrasts
            a = contrasts['first_cheapest_minus_normal_off']['settled_difference_cents']
            b = contrasts['first_cheapest_minus_normal_on']['settled_difference_cents']
            entry['settled_interaction_cents'] = b - a if a is not None and b is not None else None
        result[future] = entry
    return result


def run():
    design_path = FROZEN / 'design.json'
    release = R08 / 'reviewer/release.json'
    design = read(design_path)
    permission = read(release)
    require(permission['status'] == 'FIRST_EXECUTION_APPROVED' and permission['design_sha256'] == sha(design_path),
            'independent release does not authorize this frozen design')
    for name, digest in (design['source_and_old_evidence_sha256'] | design['effective_sha256']).items():
        require(sha(ROOT / name) == digest, f'changed since freeze: {name}')
    _, inputs, _ = checked_input()
    where = FROZEN / 'engine'
    modules = {p.stem for p in where.glob('*.py')}
    require(not set(sys.modules).intersection(modules | {'factor_policy'}), 'preloaded engine module')
    adjusted = FROZEN / 'hidden_suffix_c.py'
    harness = dict(__name__='experiments.serviceability._r08_hidden_suffix', __package__='experiments.serviceability',
                   __file__=str(HARNESS), EFFECTIVE_ENGINE=where)
    exec(compile(source(adjusted), str(adjusted), 'exec'), harness)
    require(tuple(harness['ARRIVALS']) == FUTURES and harness['ARMS'] == ARMS and harness['END'] == design['cutoff_s'],
            'different R07 harness contract')
    effective = {name: Path(sys.modules[name].__file__).resolve() for name in modules if name in sys.modules}
    require(all(p.parent == where for p in effective.values()) and 'factor_policy' not in sys.modules,
            'wrong effective imports')
    OUT.mkdir(parents=True, exist_ok=False)
    write(OUT / 'run-gate.json', dict(utc=utc(), design_sha256=sha(design_path), approval_sha256=sha(release),
                                     engine_module_sha256={n: sha(p) for n, p in effective.items()},
                                     cap=6, python=sys.version))
    groups = {}
    for future in FUTURES:
        groups[future] = {}
        (OUT / future).mkdir()
        for arm in ARMS:
            started = time.monotonic()
            target = OUT / future / arm
            try:
                summary = harness['arm_run'](inputs / f'{future}.json', target, arm)
            except Exception as exc:
                summary = dict(status='EVIDENCE_AUDIT_FAILURE', reason=f'{type(exc).__name__}:{exc}',
                               traceback=traceback.format_exc())
            summary['wall_seconds'] = round(time.monotonic() - started, 6)
            groups[future][arm] = summary
            write(OUT / future / f'{arm}-summary.json', summary)
            if (target / 'config.json').is_file():
                write(target / 'effective-source.json', dict(inherited_R07_config=True, c_enabled=True,
                      explanation='config.json retains its R07 base identity; effective files listed here',
                      **{f'{n}_sha256': sha(where / f'{n}.py') for n in ('shared_sim', 's1_policy', 'freight_selection', 'reservation_only')}))
    require('factor_policy' not in sys.modules and all(Path(sys.modules[n].__file__).resolve().parent == where
            for n in modules if n in sys.modules), 'engine imported from unexpected path during run')
    evidence = runpy.run_path(str(R07 / 'verify_terminal_ledger.py'), run_name='_r08_old_audit')
    scores = compare(groups, inputs, evidence)
    write(OUT / 'comparison.json', dict(completed_utc=utc(), attempted_new_worlds=6,
                                      reused_old_worlds=6, cutoff_s=design['cutoff_s'], scenarios=scores))
    print(json.dumps({f: {c: {a: (r.get('cash_cents'), r.get('settled')) for a, r in values.items()}
                         for c, values in row['cells'].items()} for f, row in scores.items()}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--freeze', action='store_true')
    action.add_argument('--run', action='store_true')
    args = parser.parse_args()
    if args.freeze:
        freeze()
    else:
        run()
