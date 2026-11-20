"""Replay confirmed task facts and price a declared set of obligations.

This module has no scheduler, persistence, or payment side effects. Time fields
are timezone-aware; money is integer cents. Event visibility limits every read.
"""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json

SCHEMA = 'loadagent-task-evaluation-v1'
KINDS = ('VEHICLE_ARRIVED', 'CARGO_ARRIVED', 'CARGO_READY', 'CARGO_READY_BY_START', 'TASK_DECLARED',
         'VEHICLE_COMMITTED', 'BILLING_STARTED', 'HANDLING_STARTED',
         'CARGO_PLACED', 'LOADING_COMPLETED', 'TASK_CANCELLED',
         'VEHICLE_DEPARTED', 'BILLING_ENDED', 'VEHICLE_RELEASED', 'EXTERNAL_RESCUE_CONFIRMED')
TERM_EVENTS = set(KINDS) - {'CARGO_ARRIVED', 'CARGO_READY', 'CARGO_READY_BY_START', 'CARGO_PLACED'}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def _time(value):
    if not isinstance(value, str):
        raise ValueError('task_timestamp_required')
    try:
        at = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError('task_timestamp_invalid') from exc
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError('task_timestamp_requires_timezone')
    return at


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('task_identity_required')
    return value


def _integer(value, *, nullable=False):
    if nullable and value is None:
        return value
    if type(value) is not int or value < 0:
        raise ValueError('nonnegative_integer_cents_or_seconds_required')
    return value


def _terms(raw):
    # Validation and sorting never mutate term dictionaries; avoid recursive copies.
    if not isinstance(raw, list):
        raise ValueError('task_terms_required')
    terms = list(raw)
    ids, components = set(), set()
    for t in terms:
        if not isinstance(t, dict):
            raise ValueError('task_term_invalid')
        for key in ('id', 'trip_id', 'basis_ref', 'component_id', 'payer', 'payee'):
            _text(t.get(key))
        if t['id'] in ids:
            raise ValueError('duplicate_obligation_id')
        ids.add(t['id'])
        component = (t['trip_id'], t['component_id'])
        if component in components:
            raise ValueError('duplicate_task_cost_component')
        components.add(component)
        common = {'id', 'trip_id', 'basis_ref', 'kind', 'component_id', 'payer', 'payee'}
        if t.get('kind') == 'TIME':
            fields = common | {'start_kind', 'end_kind', 'rate_cents_per_hour', 'free_seconds', 'included_in', 'activation_kind'}
            if not common | {'start_kind', 'end_kind', 'rate_cents_per_hour', 'free_seconds'} <= set(t) or set(t) - fields:
                raise ValueError('time_term_fields_invalid')
            if t['start_kind'] not in TERM_EVENTS or t['end_kind'] not in TERM_EVENTS or t['start_kind'] == t['end_kind']:
                raise ValueError('time_term_event_invalid')
            if t.get('activation_kind') is not None and t['activation_kind'] not in TERM_EVENTS:
                raise ValueError('time_term_activation_invalid')
            _integer(t['rate_cents_per_hour'], nullable=True)
            _integer(t['free_seconds'])
            if t.get('included_in') is not None and t['rate_cents_per_hour'] is not None:
                raise ValueError('included_cost_requires_null_rate')
        elif t.get('kind') == 'FIXED':
            if not common | {'trigger_kind', 'amount_cents'} <= set(t) or set(t) - (common | {'trigger_kind', 'amount_cents', 'cancel_before_start_cents'}) or t['trigger_kind'] not in TERM_EVENTS:
                raise ValueError('fixed_term_fields_invalid')
            _integer(t['amount_cents'], nullable=True)
            if 'cancel_before_start_cents' in t:
                _integer(t['cancel_before_start_cents'], nullable=True)
        else:
            raise ValueError('task_term_kind_invalid')
    by_id = {t['id']: t for t in terms}
    for t in terms:
        inc = t.get('included_in')
        if inc is not None and (inc not in by_id or by_id[inc]['kind'] != 'FIXED'
                                or by_id[inc]['trip_id'] != t['trip_id']
                                or by_id[inc]['payer'] != t['payer'] or by_id[inc]['payee'] != t['payee']):
            raise ValueError('included_obligation_reference_invalid')
    return sorted(terms, key=lambda t: t['id'])


def evaluate_task_responsibility(*, events, terms, observed_at, coverage, context, previous=None,
                                 schema='loadagent-task-evaluation-input-v1'):
    """Evaluate one visible fact stream; previous is an immutable prior result.

    COMPLETE coverage explicitly asserts that absent events have not happened
    in the declared stream. PARTIAL retains unknown trigger/end completeness.
    A TASK_DECLARED fact identifies a task without locking a vehicle; commitment
    and contractual billing can therefore begin independently.
    """
    if schema != 'loadagent-task-evaluation-input-v1':
        raise ValueError('task_input_schema_invalid')
    now = _time(observed_at)
    if coverage not in {'COMPLETE', 'PARTIAL'}:
        raise ValueError('event_coverage_required')
    if not isinstance(context, dict) or set(context) != {'scenario_id', 'scope_id', 'rule_version', 'service_deadlines'}:
        raise ValueError('task_context_invalid')
    for k in ('scenario_id', 'scope_id', 'rule_version'):
        _text(context[k])
    deadlines = context['service_deadlines']
    if not isinstance(deadlines, dict):
        raise ValueError('service_set_required')
    for oid, cutoff in deadlines.items():
        _text(oid)
        if cutoff is not None:
            _time(cutoff)
    terms = _terms(terms)
    identities, visible = {}, []
    if not isinstance(events, list):
        raise ValueError('task_events_required')
    for raw in events:
        if not isinstance(raw, dict):
            raise ValueError('task_event_invalid')
        # Events are read-only here; nested manifests are copied when a trip is created.
        e = raw
        for k in ('id', 'kind', 'source_ref'):
            _text(e.get(k))
        at, seen = _time(e.get('at')), _time(e.get('visible_at'))
        if e['kind'] not in KINDS or seen < at:
            raise ValueError('task_event_kind_or_visibility_invalid')
        h = _digest(e)
        if e['id'] in identities:
            if identities[e['id']] != h:
                raise ValueError('event_id_conflict')
            continue
        identities[e['id']] = h
        if seen <= now:
            visible.append(e)
    visible.sort(key=lambda e: (_time(e['at']), KINDS.index(e['kind']), e['id']))
    event_hashes = {e['id']: identities[e['id']] for e in visible}
    terms_hash, context_hash = _digest(terms), _digest(context)
    if previous is not None:
        # Only the top-level hash field is removed; nested prior evidence stays read-only.
        p = dict(previous)
        h = p.pop('evaluation_sha256', None)
        if (h != _digest(p) or p.get('schema') != SCHEMA or p.get('terms_sha256') != terms_hash
                or p.get('context_sha256') != context_hash or p.get('coverage') != coverage
                or _time(p['observed_at']) > now
                or any(event_hashes.get(k) != v for k, v in p['event_hashes'].items())):
            raise ValueError('previous_evaluation_mismatch')
    trips, arrivals, cargo_arrivals, ready, locks, bound, completed = {}, {}, {}, {}, {}, {}, {}
    for e in visible:
        kind, stamp = e['kind'], e['at']
        if kind == 'VEHICLE_ARRIVED':
            key = _text(e.get('vehicle_id'))
            if key in arrivals and _time(arrivals[key]) != _time(stamp):
                raise ValueError('vehicle_arrival_conflict')
            arrivals[key] = stamp
            continue
        if kind in {'CARGO_ARRIVED', 'CARGO_READY', 'CARGO_READY_BY_START'}:
            oid = _text(e.get('order_id'))
            if kind in {'CARGO_READY', 'CARGO_READY_BY_START'}:
                if oid not in cargo_arrivals or _time(cargo_arrivals[oid]) > _time(stamp):
                    raise ValueError('cargo_ready_before_arrival')
                if kind == 'CARGO_READY_BY_START' and oid in ready:
                    continue
                if oid in ready and _time(ready[oid]) != _time(stamp):
                    raise ValueError('cargo_ready_conflict')
                ready[oid] = stamp
            else:
                if oid in cargo_arrivals and _time(cargo_arrivals[oid]) != _time(stamp):
                    raise ValueError('cargo_arrival_conflict')
                cargo_arrivals[oid] = stamp
            continue
        tid, vid = _text(e.get('trip_id')), _text(e.get('vehicle_id'))
        if kind in {'TASK_DECLARED', 'VEHICLE_COMMITTED'}:
            orders = e.get('orders')
            if (not isinstance(orders, dict) or not orders or any(
                    not isinstance(ids, list) or not ids for ids in orders.values())):
                raise ValueError('complete_task_manifest_required')
            ids = [cid for oid, members in orders.items() for cid in members]
            for v in [*orders, *ids]:
                _text(v)
            if len(ids) != len(set(ids)):
                raise ValueError('task_manifest_duplicate_cargo')
            if tid not in trips:
                trips[tid] = dict(trip_id=tid, vehicle_id=vid, orders=deepcopy(orders),
                                  events={}, placed_cargo_ids=[], cancelled=False)
            t = trips[tid]
            if t['vehicle_id'] != vid or t['orders'] != orders:
                raise ValueError('task_manifest_or_vehicle_conflict')
            if kind == 'TASK_DECLARED' and kind in t['events']:
                raise ValueError('duplicate_task_transition')
            if kind == 'VEHICLE_COMMITTED':
                if kind in t['events'] or t['cancelled']:
                    raise ValueError('task_commitment_conflict')
                if any(v['vehicle_id']==vid and 'VEHICLE_DEPARTED' in v['events'] for v in trips.values()):
                    raise ValueError('vehicle_return_not_observed')
                if any(v['vehicle_id']==vid and v['cancelled'] and v['placed_cargo_ids'] for v in trips.values()):
                    raise ValueError('partial_load_requires_recovery')
                if vid in locks or any(oid in bound for oid in orders):
                    raise ValueError('task_vehicle_or_order_already_committed')
                locks[vid] = tid
                bound.update({oid: tid for oid in orders})
            t['events'][kind] = stamp
            continue
        if tid not in trips or trips[tid]['vehicle_id'] != vid:
            raise ValueError('task_not_declared')
        t = trips[tid]
        times = t['events']
        if kind in times and kind not in {'CARGO_PLACED', 'EXTERNAL_RESCUE_CONFIRMED'}:
            raise ValueError('duplicate_task_transition')
        if kind == 'HANDLING_STARTED':
            if ('VEHICLE_COMMITTED' not in times or vid not in arrivals or t['cancelled']
                    or any(oid not in ready for oid in t['orders'])):
                raise ValueError('task_not_ready_to_load')
        elif kind == 'CARGO_PLACED':
            oid, cid = e.get('order_id'), e.get('cargo_id')
            if ('HANDLING_STARTED' not in times or t['cancelled'] or 'VEHICLE_RELEASED' in times
                    or cid not in t['orders'].get(oid, []) or cid in t['placed_cargo_ids']):
                raise ValueError('cargo_placement_invalid')
            t['placed_cargo_ids'].append(cid)
        elif kind in {'LOADING_COMPLETED', 'VEHICLE_DEPARTED'}:
            if t['cancelled'] or len(t['placed_cargo_ids']) != sum(map(len, t['orders'].values())):
                raise ValueError('whole_order_departure_blocked')
            if kind == 'VEHICLE_DEPARTED':
                if 'LOADING_COMPLETED' not in times:
                    raise ValueError('loading_completion_required')
                completed.update({oid: stamp for oid in t['orders']})
        elif kind == 'TASK_CANCELLED':
            if 'VEHICLE_DEPARTED' in times or 'VEHICLE_COMMITTED' not in times:
                raise ValueError('task_cannot_cancel')
            t['cancelled'] = True
        elif kind == 'VEHICLE_RELEASED':
            if not t['cancelled'] and 'VEHICLE_DEPARTED' not in times:
                raise ValueError('actual_release_requires_cancel_or_departure')
            if locks.get(vid) != tid:
                raise ValueError('task_has_no_vehicle_lock')
            del locks[vid]
            # Loaded cargo needs an unloading/recovery workflow before reassignment.
            if not t['placed_cargo_ids']:
                for oid in t['orders']:
                    bound.pop(oid, None)
        elif kind == 'BILLING_ENDED' and 'BILLING_STARTED' not in times:
            raise ValueError('billing_end_before_start')
        elif kind == 'EXTERNAL_RESCUE_CONFIRMED':
            t.setdefault('rescue_events', []).append(e['id'])
        times[kind] = stamp
    trip_rows = []
    for tid, t in sorted(trips.items()):
        times = t['events']
        com, released = times.get('VEHICLE_COMMITTED'), times.get('VEHICLE_RELEASED')
        arrival = arrivals.get(t['vehicle_id'])
        started, loaded, departed = (times.get(k) for k in ('HANDLING_STARTED', 'LOADING_COMPLETED', 'VEHICLE_DEPARTED'))
        def seconds(a, b):
            return None if not a else max(0.0, ((_time(b) if b else now) - _time(a)).total_seconds())
        prearrival_end = min((_time(x) for x in (arrival, released, observed_at) if x is not None))
        trip_rows.append({**deepcopy(t), 'arrived_at': arrival,
                          'commitment_seconds': seconds(com, released),
                          'prearrival_lock_seconds': None if not com else seconds(com, prearrival_end.isoformat()),
                          'site_wait_seconds': seconds(arrival, started or released),
                          'post_load_seconds': seconds(loaded, departed or released),
                          'responsibility_open': bool(com and not released)})
    charges = []
    for term in sorted(terms, key=lambda t: (t['kind'] != 'FIXED', t['id'])):
        task = trips.get(term['trip_id'], {})
        times = dict(task.get('events', {}))
        if task.get('vehicle_id') in arrivals:
            times['VEHICLE_ARRIVED'] = arrivals[task['vehicle_id']]
        trigger = term.get('trigger_kind', term.get('start_kind'))
        start = times.get(trigger)
        amount, status, billed, end = None, 'UNKNOWN_TRIGGER', None, None
        if term.get('activation_kind') and term['activation_kind'] not in times:
            if coverage == 'COMPLETE':
                amount, status = 0, 'NOT_TRIGGERED'
            else:
                status = 'UNKNOWN_ACTIVATION'
        elif start is None:
            if coverage == 'COMPLETE':
                amount, status = 0, 'NOT_TRIGGERED'
        elif term['kind'] == 'FIXED':
            amount = term['amount_cents']
            if term['trigger_kind'] == 'EXTERNAL_RESCUE_CONFIRMED' and amount is not None:
                amount *= len(task.get('rescue_events', []))
            if ('cancel_before_start_cents' in term and 'TASK_CANCELLED' in times
                    and 'HANDLING_STARTED' not in times):
                amount = term['cancel_before_start_cents']
            status = 'KNOWN' if amount is not None else 'UNKNOWN_AMOUNT'
        else:
            end = times.get(term['end_kind'])
            if end and _time(end) < _time(start):
                raise ValueError('charge_interval_reversed')
            elapsed = Decimal(str(((_time(end) if end else now) - _time(start)).total_seconds()))
            billed = max(Decimal(0), elapsed - term['free_seconds'])
            if term.get('included_in'):
                parent = next(c for c in charges if c['id'] == term['included_in'])
                if parent['status'] == 'KNOWN':
                    amount, status = 0, 'INCLUDED'
                else:
                    status = 'UNKNOWN_INCLUSION'
            elif term['rate_cents_per_hour'] is not None:
                amount = int((billed * term['rate_cents_per_hour'] / 3600).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
                status = 'KNOWN' if end or coverage == 'COMPLETE' else 'PARTIAL_INTERVAL'
            else:
                status = 'UNKNOWN_RATE'
        charges.append(dict(id=term['id'], trip_id=term['trip_id'], status=status,
                            amount_cents=amount, start_at=start, end_at=end,
                            billed_seconds=None if billed is None else float(billed),
                            open_interval=bool(start and term['kind'] == 'TIME' and not end),
                            basis_ref=term['basis_ref'], included_in=term.get('included_in'),
                            component_id=term['component_id'],payer=term['payer'],payee=term['payee'],
                            payment_status='NOT_RECORDED'))
    prior = {c['id']: c for c in previous['charges']} if previous else {}
    for c in charges:
        old = prior.get(c['id'], {}).get('amount_cents', 0)
        c['increment_cents'] = None if old is None or c['amount_cents'] is None else c['amount_cents'] - old
    missing = [c['id'] for c in charges if c['status'].startswith('UNKNOWN') or c['status'] == 'PARTIAL_INTERVAL']
    service = []
    for oid, cutoff in sorted(deadlines.items()):
        dep = completed.get(oid)
        state = 'INCOMPLETE' if not dep else 'DEADLINE_UNKNOWN' if cutoff is None else 'LATE' if _time(dep) > _time(cutoff) else 'ON_TIME'
        service.append(dict(order_id=oid, departed_at=dep, deadline_at=cutoff, status=state))
    result = dict(schema=SCHEMA, observed_at=observed_at, coverage=coverage,
                  context=deepcopy(context), context_sha256=context_hash,
                  terms_sha256=terms_hash, event_hashes=event_hashes,
                  trips=trip_rows, cargo_ready_at=ready, charges=charges, service=service,
                  known_payable_cents=sum(c['amount_cents'] or 0 for c in charges),
                  payable_cents=None if missing else sum(c['amount_cents'] or 0 for c in charges),
                  missing_obligations=missing,
                  increment_cents=None if missing or any(c['increment_cents'] is None for c in charges) else sum(c['increment_cents'] for c in charges),
                  cost_scope='EXACT_DECLARED_TASK_TERMS',
                  cost_status='INCOMPLETE' if missing else 'KNOWN_TO_OBSERVATION')
    result['evaluation_sha256'] = _digest(result)
    return result
