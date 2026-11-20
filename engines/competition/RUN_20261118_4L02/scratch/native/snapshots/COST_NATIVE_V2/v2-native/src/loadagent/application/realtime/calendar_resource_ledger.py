"""Phase usage and declared cost responsibilities on the existing CAL facts.

This projection never schedules work, changes S1, or creates a payment event.
"""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP

from src.loadagent.domain.business_costs import allocate_cents, reconcile_costs
from .calendar_business import arrived_orders, local_time

SCHEMA = 'loadagent-business-ledger-v2'
PHASES = {'vehicle': {'WAITING','LOADING','POST_LOAD'},
          'cargo': {'WAITING','LOADING','POST_LOAD'}, 'bay': {'LOADING','POST_LOAD'}}


def normalize_resource_accounting(raw):
    fields = {'schema','evidence_kind','evidence_ref','allocation_basis','operator_id','carrier_id','rules'}
    if (not isinstance(raw,dict) or set(raw) != fields or raw['schema'] != SCHEMA
            or raw['evidence_kind'] not in {'ILLUSTRATIVE_ASSUMPTION','CONTRACT_CONFIRMED'}
            or raw['allocation_basis'] not in {'weight','volume'}
            or any(not isinstance(raw[k],str) or not raw[k].strip()
                   for k in ['evidence_ref','operator_id','carrier_id'])
            or not isinstance(raw['rules'],list) or not 1 <= len(raw['rules']) <= 100):
        raise ValueError('invalid_resource_accounting_v2')
    fields = {'id','subject','phases','treatment','rate_yuan_per_unit_hour','free_minutes',
              'payer','payee','basis_ref','included_in','effective_from','effective_until'}
    ids, slots = set(), set()
    for rule in raw['rules']:
        if not isinstance(rule,dict) or set(rule) != fields:
            raise ValueError('invalid_cost_responsibility_fields')
        if (any(not isinstance(rule[k],str) or not rule[k].strip() for k in ['id','subject','payer','payee','basis_ref'])
                or rule['id'] in ids or not isinstance(rule['phases'],list) or not rule['phases']
                or len(rule['phases']) != len(set(rule['phases']))):
            raise ValueError('invalid_cost_responsibility_identity')
        allowed = PHASES.get(rule['subject'], {'OCCUPIED'} if rule['subject'].startswith('pool:') else set())
        if not set(rule['phases']) <= allowed:
            raise ValueError('invalid_cost_responsibility_phase')
        for phase in rule['phases']:
            key = (rule['subject'],phase)
            if key in slots:
                raise ValueError('duplicate_cost_responsibility')
            slots.add(key)
        ids.add(rule['id'])
        if rule['treatment'] not in {'PAYABLE','ALLOCATION','INCLUDED','USAGE_ONLY'}:
            raise ValueError('invalid_cost_treatment')
        if rule['treatment'] == 'INCLUDED':
            if rule['included_in'] != 'VEHICLE_QUOTE' or rule['subject']=='cargo':
                raise ValueError('included_cost_requires_vehicle_quote')
        elif rule['included_in'] is not None:
            raise ValueError('unexpected_inclusion_reference')
        rate = rule['rate_yuan_per_unit_hour']
        if rate is not None:
            try:
                number = Decimal(str(rate))
            except Exception as exc:
                raise ValueError('invalid_resource_rate') from exc
            if isinstance(rate,bool) or not number.is_finite() or number < 0:
                raise ValueError('invalid_resource_rate')
        if rule['treatment'] in {'INCLUDED','USAGE_ONLY'} and rate is not None:
            raise ValueError('nonpriced_treatment_requires_null_rate')
        free = rule['free_minutes']
        if type(free) not in {int,float} or not Decimal(str(free)).is_finite() or free < 0:
            raise ValueError('invalid_free_minutes')
        try:
            valid_window = local_time(rule['effective_from']) < local_time(rule['effective_until'])
        except (TypeError,ValueError) as exc:
            raise ValueError('invalid_cost_effective_window') from exc
        if not valid_window:
            raise ValueError('invalid_cost_effective_window')
    return deepcopy(raw)


def validate_accounting_resources(config, settings, lanes):
    """A complete declared scope names every measured phase, including unknowns."""
    from .calendar_resources import resource_requirements

    expected = {(subject,phase) for subject,phases in PHASES.items() for phase in phases}
    profile = settings.get('resource_profile')
    if profile is None:
        raise ValueError('accounting_v2_requires_resource_profile')
    used = set()
    for lane in lanes:
        requirements = resource_requirements(settings,lane)
        kinds = {p['id']:p['kind'] for p in profile['pools']}
        if {kinds[r['pool_id']] for r in requirements} != {'LABOR','EQUIPMENT'}:
            raise ValueError('accounting_v2_requires_labor_and_equipment')
        used.update(r['pool_id'] for r in requirements)
    expected.update(('pool:'+pid,'OCCUPIED') for pid in used)
    declared = {(r['subject'],phase) for r in config['rules'] for phase in r['phases']}
    if expected != declared:
        raise ValueError('accounting_scope_missing_or_unknown_resource_phase')


def resource_usage(snapshot):
    """Cargo phases describe batch residence, not individual forklift actions."""
    now = local_time(snapshot['server_now'])
    operations = snapshot['operations']
    pools = {p['id']:p for p in operations['settings']['resource_profile']['pools']}
    inputs = arrived_orders(snapshot['rows'],now)
    uses = []

    def add(subject, resource_id, phase, start, end, units, unit, trip=None, order=None):
        if start is None:
            return
        a, b = local_time(start), min(now,local_time(end)) if end else now
        if b < a:
            raise ValueError('resource_timeline_reversed')
        if b == a:
            return
        seconds = (b-a).total_seconds()
        uses.append(dict(subject=subject,resource_id=resource_id,phase=phase,
            start_at=a.isoformat(),end_at=b.isoformat(),units=units,unit=unit,
            elapsed_seconds=seconds,unit_seconds=seconds*units,trip_id=trip,order_key=order))

    vehicles = operations['vehicles']
    for v in vehicles:
        arrival, start, loaded, departed = (v.get(k) for k in
            ['arrived_at','loading_started_at','loaded_at','departed_at'])
        actual = [local_time(t) for t in [arrival,start,loaded,departed] if t]
        if actual != sorted(actual) or (actual and actual[-1] > now):
            raise ValueError('resource_timeline_reversed_or_future')
        vid = v['vehicle_id']
        add('vehicle',vid,'WAITING',arrival,start,1,'vehicle',vid)
        add('vehicle',vid,'LOADING',start,loaded,1,'vehicle',vid)
        add('vehicle',vid,'POST_LOAD',loaded,departed,1,'vehicle',vid)
        add('bay','SIMULATED-BAY/'+v['lane'],'LOADING',start,loaded,1,'bay',vid)
        add('bay','SIMULATED-BAY/'+v['lane'],'POST_LOAD',loaded,departed,1,'bay',vid)
        for lease in v.get('resource_allocations',[]):
            pool = pools[lease['pool_id']]
            add('pool:'+pool['id'],pool['id'],'OCCUPIED',lease['acquired_at'],lease['released_at'],
                lease['units'],'person' if pool['kind']=='LABOR' else 'equipment',vid)
    for (lane,oid), payload in inputs.items():
        ids = {lane+'/'+cid for cid in payload['cargo_ids']}
        owners = [v for v in vehicles if ids.intersection(v['cargo_ids'])]
        if len(owners)>1:
            raise ValueError('resource_ledger_requires_whole_order')
        v = owners[0] if owners else {}
        key = lane+'/'+oid
        start, loaded, departed = (v.get(k) for k in ['loading_started_at','loaded_at','departed_at'])
        arrival = payload['business']['warehouse_scan_at']
        quantity = payload['quantity']
        add('cargo',key,'WAITING',arrival,start,quantity,'piece',v.get('vehicle_id'),key)
        add('cargo',key,'LOADING',start,loaded,quantity,'piece',v.get('vehicle_id'),key)
        add('cargo',key,'POST_LOAD',loaded,departed,quantity,'piece',v.get('vehicle_id'),key)
    for pid,pool in pools.items():
        rows = [u for u in uses if u['subject']=='pool:'+pid]
        for at in {u['start_at'] for u in rows} | {u['end_at'] for u in rows}:
            count = sum(u['units'] for u in rows if u['start_at']<=at<u['end_at'])
            if count>pool['capacity']:
                raise ValueError('resource_ledger_capacity_exceeded')
    return uses


def build_resource_ledger(snapshot, configuration):
    from .calendar_business_ledger import build_business_ledger

    config = normalize_resource_accounting(configuration)
    inputs = arrived_orders(snapshot['rows'],local_time(snapshot['server_now']))
    validate_accounting_resources(config,snapshot['operations']['settings'],{r['lane'] for r in snapshot['rows']})
    # Reuse v1's quantity, timeline and exception projection. Its provisional
    # cost section is replaced completely by the responsibility-based v2 pool.
    base = build_business_ledger(snapshot,dict(schema='loadagent-business-ledger-v1',
        evidence_kind=config['evidence_kind'],evidence_ref=config['evidence_ref'],
        allocation_basis=config['allocation_basis'],wait_rate_yuan_per_hour=None,
        bay_rate_yuan_per_hour=None,free_wait_minutes=0,bay_cost_in_vehicle_quote=False))
    uses = resource_usage(snapshot)
    vehicles = {v['vehicle_id']:v for v in snapshot['operations']['vehicles']}
    order_inputs = {lane+'/'+oid:p for (lane,oid),p in inputs.items()}
    order_lanes = {lane+'/'+oid:lane for lane,oid in inputs}
    charges, missing, unpriced = [], [], []
    allocations = defaultdict(int)
    unallocated, external, internal = 0, 0, 0

    def distribute(cents, trip_id, order_key=None):
        nonlocal unallocated
        if order_key:
            allocations[order_key] += cents
            return
        ids = set((vehicles.get(trip_id) or {}).get('cargo_ids',[]))
        weights = {}
        for key,payload in order_inputs.items():
            lane = order_lanes[key]
            count = sum(lane+'/'+cid in ids for cid in payload['cargo_ids'])
            if count:
                unit = (payload['unit_weight_kg'] if config['allocation_basis']=='weight' else
                    payload['unit_length_m']*payload['unit_width_m']*payload['unit_height_m'])
                weights[key] = count*unit
        result = allocate_cents(cents,weights)
        for key,value in result['allocations'].items():
            allocations[key] += value
        unallocated += result['unallocated_cents']

    for vid,v in vehicles.items():
        if not v.get('plan_key'):
            continue
        fact = (v.get('business_input') or {}).get('vehicle_cost') or {}
        quote = fact.get('amount_cents') if fact.get('status') in {'RECORDED','CONFIRMED'} else None
        if quote is None:
            missing.append(dict(trip_id=vid,item='vehicle_quote'))
        else:
            external += quote
            distribute(quote,vid)
        charges.append(dict(id='QUOTE/'+vid,trip_id=vid,rule_id='VEHICLE_QUOTE',
            treatment='PAYABLE',amount_cents=quote,payer=config['operator_id'],payee=config['carrier_id'],
            basis_ref=(v.get('business_input') or {}).get('quote_ref'),included_in=None,usage_indices=[]))
    for rule in config['rules']:
        groups = defaultdict(list)
        for index,use in enumerate(uses):
            if use['subject']==rule['subject'] and use['phase'] in rule['phases']:
                groups[(use['trip_id'],use['order_key'])].append((index,use))
        if rule['treatment'] in {'PAYABLE','ALLOCATION'} and rule['rate_yuan_per_unit_hour'] is None:
            missing.append(dict(rule_id=rule['id'],item='rate'))
        if rule['treatment']=='USAGE_ONLY':
            unpriced.append(rule['id'])
        for (trip,order), entries in groups.items():
            indices = [i for i,_ in entries]
            valid = all(local_time(u['start_at'])>=local_time(rule['effective_from'])
                and local_time(u['end_at'])<=local_time(rule['effective_until']) for _,u in entries)
            units = {u['units'] for _,u in entries}
            if len(units)!=1:
                raise ValueError('variable_unit_charge_requires_separate_rule')
            seconds = sum(Decimal(str(u['unit_seconds'])) for _,u in entries)
            billed = max(Decimal(0),seconds-Decimal(str(rule['free_minutes']))*60*next(iter(units)))
            amount = None
            if not valid:
                missing.append(dict(rule_id=rule['id'],trip_id=trip,order_key=order,item='effective_window'))
            elif rule['treatment']=='INCLUDED':
                amount = 0
            elif rule['rate_yuan_per_unit_hour'] is not None:
                amount = int((Decimal(str(rule['rate_yuan_per_unit_hour']))*billed*100/3600).quantize(
                    Decimal('1'),rounding=ROUND_HALF_UP))
            if amount is not None and rule['treatment'] in {'PAYABLE','ALLOCATION'}:
                if rule['treatment']=='PAYABLE':
                    external += amount
                else:
                    internal += amount
                distribute(amount,trip,order)
            charges.append(dict(id=rule['id']+'/'+str(trip)+'/'+str(order),trip_id=trip,order_key=order,
                rule_id=rule['id'],treatment=rule['treatment'],amount_cents=amount,
                payer=rule['payer'],payee=rule['payee'],basis_ref=rule['basis_ref'],
                included_in=rule['included_in'],usage_indices=indices,
                billed_unit_seconds=str(billed),rate_yuan_per_unit_hour=rule['rate_yuan_per_unit_hour']))
    pool = external+internal
    payable_groups = defaultdict(list)
    for charge in charges:
        if charge['treatment']=='PAYABLE':
            payable_groups[charge['trip_id']].append(charge)
    payables = [dict(trip_id=trip,covered_payable_cents=sum(c['amount_cents'] or 0 for c in rows),
        charge_ids=[c['id'] for c in rows],paid_cents=None,payment_status='NOT_RECORDED')
        for trip,rows in payable_groups.items()]
    base.update(schema=SCHEMA,evidence=deepcopy(config),resource_usage=uses,
        usage_scope='BATCH_RESIDENCE_AND_ACTUAL_RESOURCE_LEASES',
        resource_profile=deepcopy(snapshot['operations']['settings']['resource_profile']))
    pool_map = {p['id']:p for p in base['resource_profile']['pools']}
    base['resource_calendar_violations'] = [dict(usage_index=i,resource_id=u['resource_id'],
        reason='ACTUAL_OCCUPANCY_OUTSIDE_DECLARED_WINDOW',start_at=u['start_at'],end_at=u['end_at'])
        for i,u in enumerate(uses) if u['subject'].startswith('pool:') and not any(
            local_time(w['start'])<=local_time(u['start_at'])<=local_time(u['end_at'])<=local_time(w['end'])
            for w in pool_map[u['resource_id']]['windows'])]
    base['costs'] = dict(charges=charges,external_payables=payables,
        external_payable_cents=external,internal_allocation_cents=internal,
        covered_pool_cents=pool,full_pool_cents=None if missing or unpriced else pool,
        coverage_scope='EXACT_DECLARED_RESOURCE_PHASES_V2',
        resource_coverage='INCOMPLETE' if missing or unpriced else 'DECLARED_SCOPE_COMPLETE',
        missing=missing,usage_only_rules=unpriced,full_resource_acceptance=not missing and not unpriced,
        order_allocations=[dict(order_key=k,allocated_cost_cents=v) for k,v in sorted(allocations.items())],
        unallocated_cents=unallocated,adjustments=[],
        reconciliation=reconcile_costs(pool,allocations,unallocated))
    return base


def build_task_arrangement(snapshot, *, task_events, terms, context, coverage,
                           release_on_departure=False, previous=None):
    """Read current CAL facts into the v1 task-responsibility contract.

    Additional confirmed facts may declare readiness, commitments and contract
    liability; they cannot supply loading/departure facts in place of CAL.
    The resulting payable covers exactly ``terms``, independently of the v2
    cost pool. Existing resource measurement is reused without rescheduling.
    """
    from src.loadagent.domain.task_responsibility import evaluate_task_responsibility

    if type(release_on_departure) is not bool or not isinstance(task_events, list):
        raise ValueError('task_arrangement_input_invalid')
    operations = snapshot['operations']
    if not operations['settings'].get('resource_profile'):
        raise ValueError('task_evaluation_requires_resource_profile')
    now = local_time(snapshot['server_now'])
    allowed = {'TASK_DECLARED', 'VEHICLE_COMMITTED', 'BILLING_STARTED', 'BILLING_ENDED',
               'CARGO_READY', 'TASK_CANCELLED', 'VEHICLE_RELEASED'}
    for e in task_events:
        if not isinstance(e, dict) or e.get('kind') not in allowed:
            raise ValueError('external_task_fact_cannot_override_execution')
    external = deepcopy(task_events)
    visible = [e for e in external if local_time(e['visible_at']) <= now]
    declared_orders = {r['lane']+'/'+r['payload']['order_id']: r['payload']
                       for r in snapshot['rows'] if r['kind']=='ORDER_ARRIVAL'}
    if not isinstance(context, dict) or not isinstance(context.get('service_deadlines'), dict):
        raise ValueError('task_context_invalid')
    for oid, cutoff in context['service_deadlines'].items():
        if oid not in declared_orders:
            raise ValueError('task_service_order_not_in_plan')
        actual = declared_orders[oid]['business']['dispatch_deadline_at']
        if cutoff is not None and local_time(cutoff) != local_time(actual):
            raise ValueError('task_service_deadline_differs_from_plan')
    known_vehicles = {v['vehicle_id'] for v in operations['vehicles']}
    for r in snapshot['rows']:
        if r['kind']=='VEHICLE_ARRIVAL':
            p = r['payload']
            known_vehicles.update(r['lane']+'/'+p['vehicle_id'] +
                (f"[第{i+1}辆]" if p['count']>1 else '') for i in range(p['count']))
    if any(e.get('vehicle_id') not in known_vehicles for e in visible if e['kind']!='CARGO_READY'):
        raise ValueError('task_vehicle_not_in_plan')
    inputs = arrived_orders(snapshot['rows'], now)
    cargo_orders = {lane+'/'+cid: lane+'/'+oid
                    for (lane, oid), p in inputs.items() for cid in p['cargo_ids']}
    source = 'CAL/'+str(snapshot['run_id'])
    facts = list(external)

    def add(key, kind, at, **fields):
        facts.append(dict(id=source+'/'+key, kind=kind, at=at, visible_at=at,
                          source_ref=source, **fields))

    ops_events = operations['events']
    for e in ops_events:
        if e['kind'] == 'CARGO_ARRIVED':
            add('ARRIVED/'+str(e['sequence']), 'CARGO_ARRIVED', e['at'], order_id=e['order_id'])
        elif e['kind'] == 'VEHICLE_ARRIVED':
            add('ARRIVED/'+str(e['sequence']), 'VEHICLE_ARRIVED', e['at'], vehicle_id=e['vehicle_id'])
    mapping, readiness = {}, {}
    for e in visible:
        if e['kind'] == 'CARGO_READY':
            readiness[e['order_id']] = 'EXPLICIT_CONFIRMED_READY'
    for v in operations['vehicles']:
        if not v.get('plan_key'):
            continue
        orders = {}
        for cid in v['cargo_ids']:
            if cid not in cargo_orders:
                raise ValueError('task_snapshot_cargo_attribution_missing')
            orders.setdefault(cargo_orders[cid], []).append(cid)
        orders = {oid: sorted(ids) for oid, ids in orders.items()}
        assigned = next((e for e in ops_events if e['kind']=='PLAN_ASSIGNED'
                         and e.get('vehicle_id')==v['vehicle_id']), None)
        if assigned is None:
            raise ValueError('task_snapshot_assignment_event_missing')
        candidates = [e for e in visible if e['kind'] in {'TASK_DECLARED', 'VEHICLE_COMMITTED'}
                      and e['vehicle_id']==v['vehicle_id'] and local_time(e['at'])<=local_time(assigned['at'])
                      and not any(x['trip_id']==e['trip_id'] and x['kind'] in {'TASK_CANCELLED','VEHICLE_RELEASED'}
                                  and local_time(x['at'])<=local_time(assigned['at']) for x in visible)]
        tids = {e['trip_id'] for e in candidates}
        if len(tids)>1:
            raise ValueError('task_snapshot_multiple_candidate_identities')
        tid = next(iter(tids), v['plan_key'])
        if candidates and any({k:sorted(ids) for k,ids in e.get('orders',{}).items()} != orders
                              for e in candidates):
            raise ValueError('task_snapshot_manifest_conflict')
        mapping[v['vehicle_id']] = tid
        if not any(e['kind']=='VEHICLE_COMMITTED' and e['trip_id']==tid for e in visible):
            add('COMMIT/'+v['plan_key'], 'VEHICLE_COMMITTED', assigned['at'],
                trip_id=tid, vehicle_id=v['vehicle_id'], orders=orders)
        start = v.get('loading_started_at')
        if start:
            for oid in orders:
                # Confirmed handling only establishes "ready by this time".
                # Keep this inference alongside later explicit readiness facts.
                add('READY-BY/'+v['plan_key']+'/'+oid, 'CARGO_READY_BY_START', start, order_id=oid)
                readiness.setdefault(oid, 'INFERRED_READY_BY_BATCH_START')
    translate = {'LOADING_STARTED':'HANDLING_STARTED', 'CARGO_LOADED':'CARGO_PLACED',
                 'LOADING_COMPLETED':'LOADING_COMPLETED', 'VEHICLE_DEPARTED':'VEHICLE_DEPARTED'}
    for e in ops_events:
        vid = e.get('vehicle_id')
        if e['kind'] not in translate or vid not in mapping:
            continue
        extra = {}
        if e['kind']=='CARGO_LOADED':
            extra=dict(order_id=cargo_orders[e['cargo_id']], cargo_id=e['cargo_id'])
        add('EXEC/'+str(e['sequence']),translate[e['kind']],e['at'],
            trip_id=mapping[vid],vehicle_id=vid,**extra)
        if e['kind']=='VEHICLE_DEPARTED' and release_on_departure:
            if not any(x['kind']=='VEHICLE_RELEASED' and x['trip_id']==mapping[vid] for x in visible):
                add('RELEASE/'+str(e['sequence']),'VEHICLE_RELEASED',e['at'],
                    trip_id=mapping[vid],vehicle_id=vid)
    if previous is not None:
        _validate_task_arrangement(previous)
        if previous['source_plan_fingerprint'] != snapshot['history']['plan_fingerprint']:
            raise ValueError('previous_task_plan_mismatch')
    old = None if previous is None else previous['task_evaluation']
    result = evaluate_task_responsibility(events=facts,terms=terms,observed_at=snapshot['server_now'],
        coverage=coverage,context=context,previous=old)
    from src.loadagent.domain.operational_contracts import canonical_sha256

    arrangement = dict(schema='loadagent-task-arrangement-v1',task_evaluation=result,
                source_run_id=snapshot['run_id'],
                source_plan_fingerprint=snapshot['history']['plan_fingerprint'],
                source_revision=operations['revision'],
                readiness_basis=readiness,resource_usage=resource_usage(snapshot),
                resource_profile_sha256=canonical_sha256(operations['settings']['resource_profile']),
                open_resource_leases=[dict(vehicle_id=v['vehicle_id'],pool_id=r['pool_id'])
                    for v in operations['vehicles'] for r in v.get('resource_allocations',[])
                    if not r.get('released_at')],
                release_on_departure=release_on_departure,
                effects='READ_ONLY_NO_EXECUTION_OR_PAYMENT')
    arrangement['arrangement_sha256'] = canonical_sha256(arrangement)
    return arrangement


def _validate_task_arrangement(arrangement):
    from src.loadagent.domain.operational_contracts import canonical_sha256

    body = deepcopy(arrangement)
    identity = body.pop('arrangement_sha256', None)
    if body.get('schema') != 'loadagent-task-arrangement-v1' or identity != canonical_sha256(body):
        raise ValueError('task_arrangement_identity_mismatch')


def compare_task_arrangements(left, right):
    """Compare closed arrangements only within identical service/term scope."""
    _validate_task_arrangement(left)
    _validate_task_arrangement(right)
    a, b = left['task_evaluation'], right['task_evaluation']
    result = dict(schema='loadagent-task-comparison-v1', status=None, preferred=None,
                  right_minus_left_payable_cents=None, resource_difference=[],
                  cost_scope='EXACT_DECLARED_TASK_TERMS',
                  left_sha256=left['arrangement_sha256'], right_sha256=right['arrangement_sha256'])
    scope_matches = all(left[k]==right[k] for k in (
        'source_plan_fingerprint','resource_profile_sha256','release_on_departure'))
    scope_matches = scope_matches and all(a[k]==b[k] for k in (
        'context_sha256','terms_sha256','coverage'))
    scope_matches = scope_matches and local_time(a['observed_at'])==local_time(b['observed_at'])
    if not scope_matches:
        result['status'] = 'INCOMPARABLE_SCOPE'
    elif not a['service'] or not b['service'] or any(r['status']!='ON_TIME' for r in a['service']+b['service']):
        result['status'] = 'INCOMPARABLE_SERVICE'
    elif a['payable_cents'] is None or b['payable_cents'] is None:
        result['status'] = 'INCOMPLETE_COST'
    elif (left['open_resource_leases'] or right['open_resource_leases']
          or any(t['responsibility_open'] for t in a['trips']+b['trips'])
          or any(c['open_interval'] for c in a['charges']+b['charges'])):
        result['status'] = 'INCOMPLETE_RESPONSIBILITY'
    else:
        delta = b['payable_cents'] - a['payable_cents']
        def total(rows):
            values = defaultdict(float)
            for r in rows:
                values[(r['subject'],r['phase'],r['unit'])] += r['unit_seconds']
            return values
        la, rb = total(left['resource_usage']), total(right['resource_usage'])
        result.update(status='COMPARABLE', right_minus_left_payable_cents=delta,
                      preferred='LEFT' if delta>0 else 'RIGHT' if delta<0 else 'EQUAL',
                      resource_difference=[dict(subject=k[0],phase=k[1],unit=k[2],
                          right_minus_left_unit_seconds=rb[k]-la[k]) for k in sorted(la.keys()|rb.keys())])
    return result
