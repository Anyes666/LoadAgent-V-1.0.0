"""Conservative research-only reservation filter with an arrival-time S1 forecast."""

from copy import copy, deepcopy
from pathlib import Path
from time import perf_counter


VERSION = 'prospective-s1-same-loaded-tickets-v1'
MAX_FORECASTS = 4
WALL_GUARD_S = 1.0
SETTLED_STATES = {'LOADING', 'IN_TRANSIT', 'DISPATCHED', 'MARKET'}
ASSUMPTION = 'existing holds release as committed; no additional inbound or competing starts before arrival'


def engines(world):
    """Resolve functions from the effective isolated world, including its C patches."""
    return type(world).decide_route.__globals__, type(world).vehicle_calls.__globals__


def context(world, route, accepted_rows, runtime, calls):
    if not world.unlimited or world.strategy != 'S1' or world.call_mode != 'near_start':
        return None, 'UNSUPPORTED_RULE_OR_SUPPLY'
    if world.announced[route]:
        # The order is disclosed but its actual readiness is private.
        return None, 'ANNOUNCED_NOT_READY'
    if any(vehicle['status'] not in SETTLED_STATES for vehicle in world.vehicles.values()):
        return None, 'UNSETTLED_VEHICLE_COMMITMENT'
    known = world.ready[route]
    if not known or any(o['ready'] > world.t or o['open'] > world.t or o['route'] != route for o in known.values()):
        return None, 'NOT_CURRENT_READY_INPUT'
    reserve = getattr(world, 'reservations', None)
    visible = [o for o in known.values() if reserve is None or o['id'] not in reserve.owner]
    if not visible or {o['id'] for o in accepted_rows} != {o['id'] for o in visible}:
        return None, 'DISCLOSED_QUEUE_MISMATCH'
    trigger = (len(visible) >= calls['NEAR_TICKETS']
               or sum(len(o['hus']) for o in visible) >= calls['NEAR_HUS']
               or world.t - min(o['ready'] for o in visible) >= calls['NEAR_AGE']
               or world.end - world.t <= calls['BATCH_HOURS'])
    if not trigger:
        return None, 'BOOKING_TRIGGER_NOT_MET'
    arrive = world.t + calls['RESP']
    horizon = (world.end - arrive - calls['CLOSE_SEC'] - calls['FEED_SEC']) // calls['HU_SEC']
    if horizon <= 0:
        return None, 'HORIZON_REMAINING'
    remaining = {}
    for pool, resources in world.held.items():
        release = 'planned_load_end' if pool in ('fork', 'crew') else 'planned_depart'
        remaining[pool] = {index: tid for index, tid in resources.items() if world.trips[tid][release] > arrive}
    sandbox = object.__new__(type(world))
    sandbox.t = arrive
    sandbox.held = remaining
    free = sandbox.free(route)
    if free['fork'] < 2 or min(free.values()) <= 0:
        return None, 'RESOURCES_BUSY_AT_ARRIVAL'
    return dict(ready=known, free=free, holds=remaining, reserve=reserve,
                arrive=arrive, horizon=horizon, eligible_ids={row['id'] for row in visible}), ''


def detached_branch(world, route, state, booking_ids, vehicle, native_root):
    branch = object.__new__(type(world))
    branch.t = state['arrive']
    branch.held = deepcopy(state['holds'])
    branch.trial_cache = {}
    branch.ready = {route: deepcopy(state['ready'])}
    branch.announced = {route: {}}
    branch.policy = type(world.policy)(native_root, Path('.'))
    branch.log = lambda *_: None
    if state['reserve'] is not None:
        current = state['reserve']
        branch.reservations = copy(current)
        branch.reservations.owner = current.owner.copy()
        branch.reservations.bookings = current.bookings.copy()
        branch.reservations.closed = current.closed.copy()
        branch.reservations.book((vehicle['id'], vehicle['cycle']), booking_ids)
    return branch


def forecast(world, route, offer, state, runtime, calls, native_root):
    begin = perf_counter()
    _, original, booking_ids, _ = offer
    vehicle = dict(original, status='YARD', cycle=original['cycle'] + 1, arrived=state['arrive'], called=world.t)
    profile = runtime['truck_for'](vehicle['id'])
    quote = runtime['QUOTES'][route][profile['type']]
    result = dict(model=profile['type'], vehicle_id=vehicle['id'], quote_cents=quote)

    def complete(status, **fields):
        return result | dict(status=status, wall_s=perf_counter()-begin) | fields

    ids = set(booking_ids)
    if not ids or len(ids) != len(booking_ids) or not ids <= state['eligible_ids']:
        return complete('UNAVAILABLE_BOOKING_MEMBERS')
    branch = detached_branch(world, route, state, booking_ids, vehicle, native_root)
    actual, _ = branch.visible(route, min(state['free']['staging'], state['horizon']))
    if not actual or not branch.offers(route, [vehicle], actual, 0):
        return complete('NO_ELIGIBLE_YARD_OFFER')
    observation = dict(now=branch.t, end=world.end, route=route, ready=actual, forecasts=[], resources=state['free'].copy(),
                       vehicle=dict(id=vehicle['id'], arrived=vehicle['arrived'], profile=profile,
                                    kg=profile['max_kg'], m3=profile['max_m3'], quote_yuan=quote/100),
                       hu_seconds=calls['HU_SEC'], close_seconds=calls['CLOSE_SEC']+calls['FEED_SEC'], setup_seconds=calls['FEED_SEC'])
    if state['reserve'] is not None:
        key = vehicle['id'], vehicle['cycle']
        observation['reserved_elsewhere'] = [r['id'] for r in actual if branch.reservations.owner.get(r['id'], key) != key]
    action = branch.policy.decide(observation)
    if action['action'] != 'START':
        return complete('NATIVE_'+action['action'])
    if not action['order_ids'] or not set(action['order_ids']) <= {o['id'] for o in actual}:
        return complete('INVALID_NATIVE_MEMBERS')
    final, poses = runtime['top_up'](branch, route, vehicle, 'FORECAST', action['order_ids'], action['placements'],
                                    state['horizon'], calls['FEED_SEC'], calls['HU_SEC'], calls['CLOSE_SEC'])
    if not final or len(set(final)) != len(final) or not set(final) <= state['eligible_ids']:
        return complete('INVALID_FINAL_MEMBERS')
    orders = [branch.ready[route][oid] for oid in final]
    waiting_fee = runtime['wait_fee'](vehicle['arrived'], branch.t)
    gate = runtime['econ_gate'](orders, route, branch.t, truck=profile, wait_fee=waiting_fee)
    if not gate:
        return complete('FINANCIAL_REVIEW')
    poses, rules, layout = runtime['refine_front_layout'](orders, poses, vehicle['id'], native_root,
                                                           trip_key='FORECAST', truck=profile)
    if not layout['eligible']:
        return complete('FINAL_LAYOUT_NOT_CERTIFIED')
    if rules is None:
        runtime['certify_orders'](orders, poses, vehicle['id'], native_root, profile)
    branch.validate_layout(orders, poses, profile)
    depart = branch.t + calls['FEED_SEC'] + len(poses)*calls['HU_SEC'] + calls['CLOSE_SEC']
    if depart > world.end:
        return complete('DEPARTURE_AFTER_CUTOFF')
    return complete('ACCEPTABLE_START', final_order_ids=list(final), native_order_ids=list(action['order_ids']),
                    visible_ids=[row['id'] for row in actual], hu_count=len(poses), start=branch.t,
                    depart=depart, fees_cents=quote+waiting_fee, economic_gate=gate)


def choose_offer(world, route, offers, ready_rows, *, native_root=None):
    """Return the ranking and separate audit evidence. The caller retains booking authority."""
    begin = perf_counter()
    evidence = dict(version=VERSION, decision='KEEP_ORIGINAL', assumption=ASSUMPTION,
                    eligibility='same protected priority order and strictly lower quote; exact ordered confirmed list',
                    forecasts=[], guard_seconds=WALL_GUARD_S, max_forecasts=MAX_FORECASTS)

    def finish(reason, ranked=offers):
        return ranked, evidence | dict(reason=reason, elapsed_seconds=perf_counter()-begin)

    if not offers or len(offers) < 2:
        return finish('INSUFFICIENT_OFFERS')
    incumbent = offers[0]
    rank, vehicle, _, _ = incumbent
    if vehicle['status'] != 'MARKET':
        return finish('KEEP_ALREADY_COMMITTED_VEHICLE')
    competitors = [o for o in offers[1:] if o[1]['status'] == 'MARKET' and o[0][:2] == rank[:2] and o[0][4] < rank[4]]
    if not competitors:
        return finish('NO_CHEAPER_SAME_PRIORITY_OFFER')
    if len(competitors)+1 > MAX_FORECASTS:
        return finish('CANDIDATE_COUNT_LIMIT')
    runtime, calls = engines(world)
    state, reason = context(world, route, list(ready_rows), runtime, calls)
    if state is None:
        return finish(reason)
    root = Path(native_root or world.policy.native_root)
    evidence['snapshot'] = dict(call=world.t, projected_arrive=state['arrive'], ready_tickets=len(state['ready']),
                                unreserved_ready_tickets=len(state['eligible_ids']), free=state['free'].copy())
    verified = []
    baseline = None
    for offer in [incumbent, *competitors]:
        if perf_counter()-begin >= WALL_GUARD_S:
            return finish('WALL_GUARD')
        try:
            comparison = forecast(world, route, offer, state, runtime, calls, root)
        except ValueError as exc:
            comparison = dict(status='FORECAST_REJECTED', vehicle_id=offer[1]['id'], error=str(exc)[:300])
        evidence['forecasts'].append(comparison)
        if perf_counter()-begin >= WALL_GUARD_S:
            return finish('WALL_GUARD')
        if baseline is None:
            if comparison['status'] != 'ACCEPTABLE_START' or rank[1] not in comparison['final_order_ids']:
                return finish('BASELINE_UNCERTAIN')
            baseline = comparison
            continue
        if (comparison['status'] == 'ACCEPTABLE_START' and comparison['final_order_ids'] == baseline['final_order_ids']
                and comparison['start'] <= baseline['start'] and comparison['depart'] <= baseline['depart']
                and comparison['fees_cents'] < baseline['fees_cents'] and comparison['quote_cents'] == offer[0][4]):
            verified.append((comparison['fees_cents'], offer))
    if not verified:
        return finish('NO_EQUIVALENT_CHEAPER_FORECAST')
    best = min(verified, key=lambda item:item[0])[1]
    if baseline['quote_cents'] != rank[4]:
        return finish('INCUMBENT_QUOTE_MISMATCH')
    evidence.update(decision='REPLACE_MARKET_OFFER', incumbent=vehicle['id'], selected=best[1]['id'])
    return finish('SAME_CONFIRMED_ORDER_AND_NO_LATER', [best]+[o for o in offers if o is not best])
