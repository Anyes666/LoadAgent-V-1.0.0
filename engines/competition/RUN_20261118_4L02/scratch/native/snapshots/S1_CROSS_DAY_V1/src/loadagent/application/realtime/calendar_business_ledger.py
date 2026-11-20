"""Opt-in, reproducible quantity/time/cost projection of actual calendar events.

Payables are obligations, never payment evidence. Unknown rates remain unknown.
"""
from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP

from src.loadagent.domain.business_costs import allocate_cents, reconcile_costs
from .calendar_business import arrived_orders, business_facts, local_time

SCHEMA = 'loadagent-business-ledger-v1'


def normalize_accounting(raw):
    if isinstance(raw,dict) and raw.get('schema') == 'loadagent-business-ledger-v2':
        from .calendar_resource_ledger import normalize_resource_accounting

        return normalize_resource_accounting(raw)
    fields = {'schema', 'evidence_kind', 'evidence_ref', 'allocation_basis',
              'wait_rate_yuan_per_hour', 'free_wait_minutes', 'bay_rate_yuan_per_hour',
              'bay_cost_in_vehicle_quote'}
    if not isinstance(raw, dict) or set(raw) != fields or raw.get('schema') != SCHEMA:
        raise ValueError('invalid_business_accounting_contract')
    if raw['evidence_kind'] not in {'ILLUSTRATIVE_ASSUMPTION', 'CONTRACT_CONFIRMED'}:
        raise ValueError('accounting_evidence_kind_required')
    if not isinstance(raw['evidence_ref'], str) or not raw['evidence_ref'].strip():
        raise ValueError('accounting_evidence_ref_required')
    if raw['allocation_basis'] not in {'weight', 'volume'}:
        raise ValueError('accounting_allocation_basis_invalid')
    if not isinstance(raw['bay_cost_in_vehicle_quote'], bool):
        raise ValueError('accounting_inclusion_flag_required')
    for name in ('wait_rate_yuan_per_hour', 'bay_rate_yuan_per_hour', 'free_wait_minutes'):
        value = raw[name]
        if value is None and name != 'free_wait_minutes':
            continue
        if isinstance(value, bool):
            raise ValueError('accounting_rate_invalid')
        try:
            number = Decimal(str(value))
        except Exception as exc:
            raise ValueError('accounting_rate_invalid') from exc
        if not number.is_finite() or number < 0:
            raise ValueError('accounting_rate_invalid')
    return deepcopy(raw)


def _seconds(start, end):
    return max(0.0, (local_time(end) - local_time(start)).total_seconds())


def _charge(rate, seconds):
    if rate is None:
        return None
    return int((Decimal(str(rate)) * Decimal(str(seconds)) * 100 / 3600).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def build_business_ledger(snapshot, configuration):
    if configuration.get('schema') == 'loadagent-business-ledger-v2':
        from .calendar_resource_ledger import build_resource_ledger

        return build_resource_ledger(snapshot,configuration)
    config = normalize_accounting(configuration)
    now = local_time(snapshot['server_now'])
    rows = snapshot['rows']
    ops = snapshot['operations']
    events = ops['events']
    received = arrived_orders(rows, now)
    units, order_inputs = {}, {}
    for (lane, oid), payload in received.items():
        key = lane + '/' + oid
        order_inputs[key] = payload
        for cid in payload['cargo_ids']:
            units[lane + '/' + cid] = key
    vehicles = ops['vehicles']
    assigned_list = [cid for v in vehicles for cid in v['cargo_ids']]
    loaded_list = [cid for v in vehicles for cid in v['loaded_cargo_ids']]
    departed = {cid for v in vehicles if v['state'] == 'DISPATCHED' for cid in v['loaded_cargo_ids']}
    assigned, loaded = set(assigned_list), set(loaded_list)
    if (len(assigned_list) != len(assigned) or len(loaded_list) != len(loaded)
            or not departed <= loaded <= assigned <= set(units)):
        raise ValueError('business_ledger_quantity_conservation_failed')

    timelines, uses, payables, costs, allocations = [], [], [], [], {}
    missing, unallocated = [], 0
    total = 0
    all_costs_positive_resource = False
    proposal_by_order = {}
    for head in (snapshot.get('rolling_matching') or {}).get('lanes', {}).values():
        proposal = head.get('proposal') or {}
        for order in proposal.get('orders', []):
            proposal_by_order[proposal['lane'] + '/' + order['order_id']] = proposal.get('release_timing')
    for vehicle in vehicles:
        vid, lane = vehicle['vehicle_id'], vehicle['lane']
        loading = vehicle.get('loading_started_at')
        end = vehicle.get('departed_at') or now.isoformat()
        wait = _seconds(vehicle['arrived_at'], loading or end)
        bay = _seconds(loading, end) if loading else 0.0
        use = dict(vehicle_id=vid, lane=lane, waiting_seconds=wait, bay_seconds=bay,
                   vehicle_site_seconds=_seconds(vehicle['arrived_at'], end))
        uses.append(use)
        quote_fact = (vehicle.get('business_input') or {}).get('vehicle_cost') or {}
        quote_due = bool(vehicle['plan_key'])
        quote = quote_fact.get('amount_cents') if quote_due else 0
        wait_fee = _charge(config['wait_rate_yuan_per_hour'], max(0, wait - float(config['free_wait_minutes']) * 60))
        bay_fee = _charge(config['bay_rate_yuan_per_hour'], bay)
        if quote_due and quote_fact.get('status') not in {'RECORDED', 'CONFIRMED'}:
            quote = None
        for label, value in [('vehicle_quote', quote), ('vehicle_wait', wait_fee), ('internal_bay', bay_fee)]:
            if value is None:
                missing.append({'vehicle_id': vid, 'item': label})
        external = (quote or 0) + (wait_fee or 0)
        internal = 0 if config['bay_cost_in_vehicle_quote'] else (bay_fee or 0)
        all_costs_positive_resource |= (wait_fee or 0) > 0 or internal > 0
        if quote_due or external:
            # There is one deterministic obligation row per physical trip, also before payment.
            payables.append(dict(trip_id=vid, vehicle_id=vid, vehicle_quote_cents=quote,
                                 quote_ref=(vehicle.get('business_input') or {}).get('quote_ref'),
                                 extra_wait_cents=wait_fee, covered_payable_cents=external,
                                 paid_cents=None, payment_status='NOT_RECORDED',
                                 quote_commit_event='PLAN_ASSIGNED'))
        weights = {}
        for cid in vehicle['cargo_ids']:
            key = units[cid]
            payload = order_inputs[key]
            weight = (payload['unit_weight_kg'] if config['allocation_basis'] == 'weight'
                      else payload['unit_length_m'] * payload['unit_width_m'] * payload['unit_height_m'])
            weights[key] = weights.get(key, 0) + weight
        covered = external + internal
        distributed = allocate_cents(covered, weights)
        for key, value in distributed['allocations'].items():
            allocations[key] = allocations.get(key, 0) + value
        unallocated += distributed['unallocated_cents']
        total += covered
        costs.append(dict(trip_id=vid, bay_allocation_cents=bay_fee,
                          bay_included_in_quote=config['bay_cost_in_vehicle_quote'],
                          internal_cost_in_pool_cents=internal, covered_pool_cents=covered))
    for order in business_facts(snapshot)['orders']:
        key = order['lane'] + '/' + order['order_id']
        payload = order_inputs[key]
        ids = {order['lane'] + '/' + cid for cid in payload['cargo_ids']}
        loading_times = [v['loading_started_at'] for v in vehicles
                         if ids.intersection(v['cargo_ids']) and v.get('loading_started_at')]
        first_load = min(loading_times) if loading_times else None
        piece_starts = [e['started_at'] for e in events
                        if e['kind'] == 'CARGO_LOADED' and e['cargo_id'] in ids]
        piece_starts.extend(v['active_load']['started_at'] for v in vehicles
                            if v.get('active_load') and v['active_load']['cargo_id'] in ids)
        timing = proposal_by_order.get(key) or {}
        timelines.append({**order, 'order_key': key, 'loading_started_at': first_load,
                          'first_piece_loading_at': min(piece_starts) if piece_starts else None,
                          'waiting_seconds': _seconds(order['warehouse_scan_at'], first_load or now),
                          'residence_seconds': _seconds(order['warehouse_scan_at'], order['last_departed_at'] or now),
                          'expected_start_at': timing.get('release_not_before'),
                          'predicted_departure_at': timing.get('predicted_departure_at')})
    exception_by_trip = {}
    for event in events:
        assessment = event.get('assessment') or {}
        if event['kind'] == 'BUSINESS_GATE_EVALUATED' and assessment.get('is_deadline_exception'):
            vid = event['vehicle_id']
            state = next(v for v in vehicles if v['vehicle_id'] == vid)
            exception_by_trip.setdefault(vid, dict(trip_id=vid, observed_at=event['at'],
                source_event_sequence=event['sequence'], spread_yuan=assessment['spread_yuan'],
                departed=state['state'] == 'DISPATCHED'))
    return dict(schema=SCHEMA, run_id=snapshot['run_id'], observed_at=now.isoformat(), evidence=deepcopy(config),
        quantity=dict(received=len(units), unassigned=len(units)-len(assigned),
                      assigned_not_loaded=len(assigned)-len(loaded), loaded_not_departed=len(loaded)-len(departed),
                      departed=len(departed), conserved=True),
        orders=timelines, resource_use=uses, deadline_exceptions=list(exception_by_trip.values()),
        resource_escalations=[deepcopy(e) for e in events if e['kind'] == 'RESOURCE_ESCALATED'],
        costs=dict(external_payables=payables, trip_costs=costs,
                   order_allocations=[dict(order_key=k, allocated_cost_cents=v) for k,v in sorted(allocations.items())],
                   covered_pool_cents=total, unallocated_cents=unallocated, adjustments=[],
                   full_pool_cents=None if missing else total,
                   missing=missing, resource_coverage='INCOMPLETE' if missing else 'COMPLETE',
                   has_positive_resource_cost=bool(all_costs_positive_resource),
                   full_resource_acceptance=not missing and bool(all_costs_positive_resource),
                   reconciliation=reconcile_costs(total, allocations, unallocated)))
