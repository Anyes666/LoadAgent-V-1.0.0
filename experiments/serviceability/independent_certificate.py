"""Independent witness checks for the fixed-orientation four-lane experiment.

No planner, production validator, or third-party library is used. Digits are
converted at the input boundary; geometry and statics use integer arithmetic.
"""

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, DecimalException, localcontext
from itertools import combinations
from math import prod


VERSION = 'serviceability-certificate-v1'
SEARCH_OUTCOMES = {'NOT_RUN', 'CANDIDATE_NOT_COVERED', 'HEURISTIC_NOT_FOUND', 'TIMEOUT'}
CG_TOLERANCE_NM = 1


class Rejection(ValueError):
    def __init__(self, status, reason, **evidence):
        super().__init__(reason)
        self.result = dict(status=status, reason=reason, evidence=evidence)


def require(condition, status, reason, **evidence):
    if not condition:
        raise Rejection(status, reason, **evidence)


def integer(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError('EXPECTED_INTEGER')
    return value


def scaled(value, factor, *, noise='0'):
    value = Decimal(str(value))
    if not value.is_finite():
        raise ValueError('NONFINITE_MEASUREMENT')
    with localcontext() as context:
        context.prec = max(28, len(value.as_tuple().digits) + len(str(factor)))
        value *= factor
        nearest = value.to_integral_value()
        if abs(nearest - value) > Decimal(noise):
            raise ValueError('MEASUREMENT_OFF_INTEGER_GRID')
    return int(nearest)


@dataclass(frozen=True)
class GeometryGrid:
    per_m: int
    per_kg: int
    length_slack: int
    centre_slack: int
    length_noise: str = '0'
    mass_noise: str = '0'

    def metres(self, value):
        return scaled(value, self.per_m, noise=self.length_noise)

    def centimetres(self, value):
        return scaled(value, self.per_m // 100, noise=self.length_noise)

    def kilograms(self, value):
        return scaled(value, self.per_kg, noise=self.mass_noise)

    def cubic_metres(self, value):
        return scaled(value, self.per_m**3, noise=self.length_noise)


LEGACY_GRID = GeometryGrid(10**9, 1000, 0, CG_TOLERANCE_NM, '0.5', '0.0001')
EXACT_GRID = GeometryGrid(10**40, 10**20, 0, 0)
EPSILON_GRID = GeometryGrid(EXACT_GRID.per_m, EXACT_GRID.per_kg, EXACT_GRID.per_m // 10**9, EXACT_GRID.per_m // 10**9)


@dataclass(frozen=True)
class Freight:
    order: str
    size: tuple
    grams: int
    offset: tuple
    stackable: bool
    max_top: int
    stop: int
    predecessors: tuple


@dataclass(frozen=True)
class Box:
    identity: str
    origin: tuple
    far: tuple


@dataclass(frozen=True)
class Body:
    size: tuple
    max_grams: int
    max_volume: int
    count: int
    usable_length: int
    excluded_x: tuple


def read_body(truck, grid):
    size = tuple(grid.centimetres(truck[key]) for key in ('length_cm', 'width_cm', 'height_cm'))
    clearance = grid.centimetres(truck.get('front_clearance_cm', 0))
    excluded = tuple(sorted(tuple(grid.centimetres(x) for x in span)
                            for span in truck.get('reserved_x_cm', ())))
    mass = grid.kilograms(truck['max_kg'])
    volume = grid.cubic_metres(truck['max_m3'])
    if (min(size) <= 0 or not 0 <= clearance < size[0] or mass <= 0 or volume <= 0
            or any(not 0 <= a <= b <= size[0] for a, b in excluded)):
        raise ValueError('INVALID_VEHICLE_SPECIFICATION')
    return Body(size, mass, volume, integer(truck.get('trip_hu_limit', 80), 1), size[0] - clearance,
                tuple((a, b) for a, b in excluded if a < b))


def read_freight(orders, requested, grid):
    by_order = {}
    all_freight = {}
    for order in orders:
        identity = order['id']
        require(identity and order['route'] and identity not in by_order, 'INVALID_INPUT', 'ORDER_ID_OR_ROUTE', order=identity)
        members = set()
        for row in order['hus']:
            hid = row['id']
            require(hid and hid not in all_freight, 'INVALID_INPUT', 'DUPLICATE_OR_EMPTY_HU_ID', hu=hid)
            require(row.get('shape', 'box') == 'box' and row.get('category', 'general') == 'general',
                    'INVALID_INPUT', 'UNSUPPORTED_CARGO_CLASS', hu=hid)
            size = tuple(grid.metres(row[key]) for key in ('l', 'w', 'h'))
            offset = tuple(grid.centimetres(x) for x in row.get('cg_offset_cm', (0, 0, 0)))
            grams = grid.kilograms(row['kg'])
            max_top = grid.kilograms(row.get('max_top_load_kg', row['kg']))
            stack = row.get('can_stack', True)
            fragile = row.get('fragile', False)
            predecessors = row.get('load_after', ())
            require(min(size) > 0 and grams > 0 and max_top >= 0 and len(offset) == 3
                    and all(2 * abs(d) <= side for d, side in zip(offset, size))
                    and type(stack) is bool and type(fragile) is bool and isinstance(predecessors, (list, tuple)),
                    'INVALID_INPUT', 'INVALID_HU_ATTRIBUTES', hu=hid)
            all_freight[hid] = Freight(identity, size, grams, offset, stack and not fragile,
                                       min(grams, max_top), integer(row.get('unload_seq', 1), 1), tuple(predecessors))
            members.add(hid)
        require(members, 'INVALID_INPUT', 'EMPTY_ORDER', order=identity)
        if 'kg' in order:
            declared = grid.kilograms(order['kg'])
            declared_slack = grid.per_kg // 10_000 if grid.length_slack else 0
            require(abs(declared - sum(all_freight[hid].grams for hid in members)) <= declared_slack, 'INVALID_INPUT',
                    'ORDER_HANDLING_WEIGHT_MISMATCH', order=identity)
        if 'pieces' in order:
            require(integer(order['pieces'], 1) == sum(integer(row['pieces'], 1) for row in order['hus']),
                    'INVALID_INPUT', 'ORDER_HANDLING_PIECES_MISMATCH', order=identity)
        by_order[identity] = order['route'], members
    chosen = list(by_order) if requested is None else list(requested)
    require(chosen and len(set(chosen)) == len(chosen) and set(chosen) <= by_order.keys(),
            'INVALID_INPUT', 'INVALID_SELECTED_ORDER_SET')
    require(len({by_order[identity][0] for identity in chosen}) == 1, 'INVALID_INPUT', 'MIXED_ROUTES')
    members = set().union(*(by_order[identity][1] for identity in chosen))
    return {hid: freight for hid, freight in all_freight.items() if hid in members}


def necessary_conditions(freight, body, grid):
    slack = grid.length_slack
    mass_slack = grid.per_kg // 10**7 if slack else 0
    volume_slack = grid.per_m**3 // 10**7 if slack else 0
    aggregate = {
        'HU_LIMIT': (len(freight), body.count),
        'PAYLOAD': (sum(unit.grams for unit in freight.values()), body.max_grams + mass_slack),
        'ENCLOSED_VOLUME': (sum(prod(unit.size) for unit in freight.values()), body.max_volume + volume_slack),
    }
    for reason, (actual, maximum) in aggregate.items():
        require(actual <= maximum, 'CAPACITY_INFEASIBLE', reason, actual=actual, limit=maximum)

    clear_intervals = []
    end = 0
    for left, right in body.excluded_x:
        clear_intervals.append(max(0, min(left, body.usable_length) - end))
        end = max(end, right)
    clear_intervals.append(max(0, body.usable_length - end))
    envelope = (body.usable_length, *body.size[1:])
    for hid, unit in freight.items():
        require(unit.size[0] <= max(clear_intervals) + 3 * slack and all(a <= b + 3 * slack for a, b in zip(unit.size, envelope)),
                'GEOMETRY_INFEASIBLE_PROVEN', 'FIXED_ORIENTATION_SINGLE_HU', hu=hid, size_nm=unit.size,
                usable_body_nm=envelope, longest_clear_x_nm=max(clear_intervals))
    for (aid, a), (bid, b) in combinations(freight.items(), 2):
        axis_sums = tuple(x + y for x, y in zip(a.size, b.size))
        require(any(sum_length <= span + 5 * slack for sum_length, span in zip(axis_sums, envelope)),
                'GEOMETRY_INFEASIBLE_PROVEN', 'NO_AXIS_SEPARATES_HU_PAIR', hus=[aid, bid],
                axis_sums_nm=axis_sums, usable_body_nm=envelope)


def read_boxes(placements, freight, body, grid):
    slack = grid.length_slack
    rows = list(placements)
    ids = [row['cargo_id'] for row in rows]
    require(len(ids) == len(freight) and set(ids) == freight.keys(), 'INVALID_LAYOUT', 'WHOLE_ORDER_HU_SET',
            missing=sorted(freight.keys() - set(ids)), extra=sorted(set(ids) - freight.keys()), actual=len(ids))
    sequence = [row['load_seq'] for row in rows]
    require(all(type(n) is int for n in sequence) and sorted(sequence) == list(range(1, len(rows) + 1)),
            'INVALID_LAYOUT', 'LOAD_SEQUENCE')
    boxes = []
    for row in sorted(rows, key=lambda row: row['load_seq']):
        hid = row['cargo_id']
        origin = tuple(grid.centimetres(row[key]) for key in ('x', 'y', 'z'))
        size = tuple(grid.centimetres(row[key]) for key in ('dim_x', 'dim_y', 'dim_z'))
        direction = row.get('orientation')
        require(type(direction) is int and direction == 0 and min(size) > 0
                and all(abs(a - b) <= slack for a, b in zip(size, freight[hid].size)),
                'INVALID_LAYOUT', 'FIXED_ORIENTATION_OR_DIMENSION', hu=hid)
        far = tuple(a + b for a, b in zip(origin, size))
        require(min(origin) >= -slack and all(x <= y + slack for x, y in zip(far, body.size)),
                'INVALID_LAYOUT', 'BODY_BOUNDARY', hu=hid)
        require(far[0] <= body.usable_length + slack, 'INVALID_LAYOUT', 'FRONT_CLEARANCE', hu=hid)
        require(all(max(origin[0], a) + slack >= min(far[0], b) for a, b in body.excluded_x),
                'INVALID_LAYOUT', 'RESERVED_SPAN', hu=hid)
        boxes.append(Box(hid, origin, far))
    return boxes


def overlaps(a, b, axis, slack):
    return min(a.far[axis], b.far[axis]) - max(a.origin[axis], b.origin[axis]) > slack


def inspect_layout(boxes, freight, body, grid):
    slack = grid.length_slack
    weight_slack = grid.per_kg // 10**7 if slack else 0
    parent = {}
    depth = {}
    on_top = defaultdict(int)
    prior = []
    for box in boxes:
        hid = box.identity
        unit = freight[hid]
        require(all(identity in depth for identity in unit.predecessors), 'INVALID_LAYOUT', 'BUSINESS_PRECEDENCE', hu=hid)
        supports = []
        for installed in prior:
            shared_yz = overlaps(box, installed, 1, slack) and overlaps(box, installed, 2, slack)
            require(not (shared_yz and overlaps(box, installed, 0, slack)), 'INVALID_LAYOUT', 'OVERLAP', hus=[hid, installed.identity])
            require(not (shared_yz and installed.origin[0] + slack < box.far[0]),
                    'INVALID_LAYOUT', 'INSERT_BLOCKED', hus=[hid, installed.identity])
            if (abs(installed.far[2] - box.origin[2]) <= slack and all(installed.origin[a] <= box.origin[a] + slack
                                                                    and box.far[a] <= installed.far[a] + slack for a in (0, 1))):
                supports.append(installed.identity)
        depth[hid] = 1
        if box.origin[2] > slack:
            require(len(supports) == 1, 'INVALID_LAYOUT', 'INCOMPLETE_INSTALLED_SUPPORT', hu=hid, supports=supports)
            support = supports[0]
            parent[hid] = support
            depth[hid] += depth[support]
            require(depth[hid] <= 3, 'INVALID_LAYOUT', 'LAYER_LIMIT', hu=hid, depth=depth[hid])
            while support is not None:
                bearing = freight[support]
                on_top[support] += unit.grams
                require(bearing.stackable, 'INVALID_LAYOUT', 'FORBIDDEN_STACK', support=support, hu=hid)
                require(on_top[support] <= bearing.max_top + weight_slack, 'INVALID_LAYOUT', 'ANCESTOR_LOAD', support=support,
                        actual_g=on_top[support], limit_g=bearing.max_top)
                support = parent.get(support)
        prior.append(box)

    for a, b in combinations(boxes, 2):
        if freight[a.identity].stop == freight[b.identity].stop:
            continue
        early, late = (a, b) if freight[a.identity].stop < freight[b.identity].stop else (b, a)
        door = late.origin[0] < early.origin[0] and overlaps(early, late, 1, slack) and overlaps(early, late, 2, slack)
        above = late.origin[2] + slack >= early.far[2] and overlaps(early, late, 0, slack) and overlaps(early, late, 1, slack)
        require(not (door or above), 'INVALID_LAYOUT', 'UNLOAD_BLOCKED', hus=[early.identity, late.identity])

    twice_mass = 2 * sum(unit.grams for unit in freight.values())
    moments = [sum(freight[b.identity].grams * (b.origin[axis] + b.far[axis] + 2 * freight[b.identity].offset[axis])
                   for b in boxes) for axis in range(3)]
    for axis, (low, high) in enumerate(((3, 7), (2, 8))):
        lower = low * body.size[axis] - 10 * grid.centre_slack
        upper = high * body.size[axis] + 10 * grid.centre_slack
        require(lower * twice_mass <= 10 * moments[axis] <= upper * twice_mass,
                'INVALID_LAYOUT', 'CARGO_CG_RANGE', axis=axis, twice_moment_g_nm=moments[axis], twice_mass_g=twice_mass)
    return dict(hu_count=len(boxes), mass_g=twice_mass // 2, twice_moments_g_nm=moments, support_parent=parent,
                above_g=dict(on_top))


def check_geometry(orders, placements, truck, selected_order_ids=None):
    """Check the given whole-order load or return a supported reason it cannot be certified."""
    return classify_outcome(orders, truck, placements=placements, selected_order_ids=selected_order_ids)


def classify_outcome(orders, truck, *, placements=None, selected_order_ids=None, search_status='NOT_RUN'):
    """A failed finite search remains inconclusive unless a necessary condition proves impossibility."""
    return evaluate_geometry(orders, truck, placements, selected_order_ids, search_status, LEGACY_GRID)


def evaluate_geometry(orders, truck, placements, selected_order_ids, search_status, grid):
    try:
        if search_status not in SEARCH_OUTCOMES:
            raise ValueError('UNKNOWN_SEARCH_STATUS')
        body = read_body(truck, grid)
        freight = read_freight(orders, selected_order_ids, grid)
        necessary_conditions(freight, body, grid)
    except Rejection as exc:
        return exc.result
    except (KeyError, TypeError, ValueError, DecimalException) as exc:
        return dict(status='INVALID_INPUT', reason=str(exc), evidence={})
    if placements is None:
        return dict(status=search_status, reason='NO_LAYOUT_WITNESS_OR_PROOF', evidence={'hu_count': len(freight)})
    try:
        return dict(status='GEOMETRY_CERTIFIED', reason='GIVEN_LAYOUT',
                    evidence=inspect_layout(read_boxes(placements, freight, body, grid), freight, body, grid))
    except Rejection as exc:
        return exc.result
    except (KeyError, TypeError, ValueError, DecimalException) as exc:
        return dict(status='INVALID_LAYOUT', reason=str(exc), evidence={})


POOL_NAMES = ('dock', 'crew', 'fork', 'staging')


def capacity_calendar(values):
    if type(values) is int:
        return (0,), (integer(values),)
    entries = sorted((integer(at), integer(limit)) for at, limit in values)
    times, limits = zip(*entries)
    if times[0] != 0 or len(set(times)) != len(times):
        raise ValueError('INVALID_CAPACITY_CALENDAR')
    return times, limits


def capacity_at(calendar, t):
    times, capacities = calendar
    return capacities[bisect_right(times, t) - 1]


def schedule_intervals(trips, *, deadline, booking_lead_s, dock_by_route, forklifts_by_dock,
                       staging_mode, setup_s, unit_load_s, close_s):
    used_trips = set()
    used_orders = set()
    vehicle_cycles = defaultdict(list)
    intervals = []
    for trip in trips:
        tid, vehicle, route = trip['id'], trip['vehicle_id'], trip['route']
        cycle = integer(trip['cycle'], 1)
        called, arrived, start, load_end, depart = (integer(trip[k]) for k in
                                                   ('called', 'arrived', 'start', 'load_end', 'depart'))
        count = integer(trip['hu_count'], 1)
        available = None if trip.get('return_at') is None else integer(trip['return_at'])
        order_ids = trip.get('order_ids', ())
        require(all(isinstance(value, str) and value for value in (tid, vehicle, route)) and tid not in used_trips,
                'INVALID_SCHEDULE', 'TRIP_IDENTITY', trip=tid)
        require(len(order_ids) == len(set(order_ids)) and not used_orders.intersection(order_ids),
                'INVALID_SCHEDULE', 'ORDER_ASSIGNED_TWICE', trip=tid)
        used_trips.add(tid)
        used_orders.update(order_ids)
        require(called + booking_lead_s <= arrived <= start, 'INVALID_SCHEDULE', 'BOOKING_OR_ARRIVAL_TIME', trip=tid)
        require(load_end == start + setup_s + unit_load_s * count and depart == load_end + close_s,
                'INVALID_SCHEDULE', 'LOADING_OR_CLOSE_DURATION', trip=tid)
        require(deadline is None or depart <= deadline, 'INVALID_SCHEDULE', 'DEPARTURE_DEADLINE', trip=tid)
        require(available is None or available >= depart, 'INVALID_SCHEDULE', 'RETURN_BEFORE_DEPARTURE', trip=tid)
        eligible = trip.get('eligible_routes')
        require(eligible is None or (isinstance(eligible, (list, tuple, set)) and route in eligible),
                'INVALID_SCHEDULE', 'VEHICLE_ROUTE_NOT_ELIGIBLE', trip=tid)
        vehicle_cycles[vehicle].append((called, cycle, available, tid))
        resources = trip['resources']
        require(set(resources) == set(POOL_NAMES), 'INVALID_SCHEDULE', 'RESOURCE_SET', trip=tid)
        cells = len(resources['staging'])
        if staging_mode == 'whole_ticket':
            needed = integer(trip['largest_order_hu'], 1)
            valid_staging = needed <= cells <= count
        else:
            valid_staging = 1 <= cells <= min(4, count)
        require(valid_staging, 'INVALID_SCHEDULE', 'STAGING_REQUIREMENT', trip=tid, mode=staging_mode, cells=cells)
        docks, crew, forks = (resources[k] for k in ('dock', 'crew', 'fork'))
        require(len(docks) == len(crew) == 1 and len(forks) == 2,
                'INVALID_SCHEDULE', 'REQUIRED_RESOURCE_QUANTITY', trip=tid)
        if dock_by_route is not None:
            require(dock_by_route.get(route) == docks[0], 'INVALID_SCHEDULE', 'WRONG_ROUTE_DOCK', trip=tid, route=route)
        if forklifts_by_dock is not None:
            dock = docks[0]
            assigned = forklifts_by_dock.get(dock, forklifts_by_dock.get(str(dock), ()))
            require(set(assigned) == set(forks), 'INVALID_SCHEDULE', 'WRONG_DOCK_FORKLIFTS', trip=tid)
        for pool, identities in resources.items():
            units = {integer(unit, 1) for unit in identities}
            require(len(units) == len(identities), 'INVALID_SCHEDULE', 'DUPLICATE_RESOURCE', trip=tid, pool=pool)
            end = load_end if pool in ('crew', 'fork') else depart
            intervals.extend((start, end, pool, unit, tid) for unit in units)

    for vehicle, uses in vehicle_cycles.items():
        ordered = sorted(uses, key=lambda use: (use[0], use[1], use[3]))
        for prior, next_use in zip(ordered, ordered[1:]):
            _, previous_cycle, prior_return, previous_trip = prior
            next_call, next_cycle, _, next_trip = next_use
            require(prior_return is not None and next_call >= prior_return and next_cycle == previous_cycle + 1,
                    'INVALID_SCHEDULE', 'VEHICLE_COMMITMENT_OVERLAP_OR_CYCLE', vehicle=vehicle,
                    previous_trip=previous_trip, next_trip=next_trip)
    return intervals


def verify_intervals(intervals, calendars, capacity_policy):
    begins = defaultdict(list)
    ends = defaultdict(list)
    for start, end, pool, unit, tid in intervals:
        begins[start].append((pool, unit, tid))
        ends[end].append((pool, unit, tid))
    changes = {t for times, _ in calendars.values() for t in times}
    occupied = {name: {} for name in POOL_NAMES}
    peak = dict.fromkeys(POOL_NAMES, 0)
    for t in sorted(set(begins) | set(ends) | changes):
        for pool, unit, _ in ends.get(t, ()):
            del occupied[pool][unit]
        acquiring = set()
        for pool, unit, tid in begins.get(t, ()):
            holds = occupied[pool]
            require(unit not in holds, 'INVALID_SCHEDULE', 'RESOURCE_OVERLAP', pool=pool, unit=unit,
                    at=t, trip=tid, other_trip=holds.get(unit))
            holds[unit] = tid
            acquiring.add(pool)
        for pool, holds in occupied.items():
            peak[pool] = max(peak[pool], len(holds))
            if holds and (pool in acquiring or capacity_policy == 'continuous'):
                capacity = capacity_at(calendars[pool], t)
                require(len(holds) <= capacity, 'INVALID_SCHEDULE', 'RESOURCE_CAPACITY', pool=pool, at=t,
                        used=len(holds), capacity=capacity)
                units_to_check = holds if capacity_policy == 'continuous' else (
                    unit for name, unit, _ in begins.get(t, ()) if name == pool)
                require(all(unit <= capacity for unit in units_to_check), 'INVALID_SCHEDULE', 'RESOURCE_ID_NOT_AVAILABLE',
                        pool=pool, at=t, capacity=capacity)
    return peak


def check_schedule(trips, capacities, *, booking_lead_s=1800, deadline=None, dock_by_route=None,
                   forklifts_by_dock=None, staging_mode='relay', setup_s=30, unit_load_s=30, close_s=600,
                   capacity_policy='on_acquire'):
    """Check declared loading intervals and commitments under a stated station model.

    Resource keys are dock, crew, fork and staging, each with integer unit IDs.
    A capacity is a fixed integer or (effective second, capacity) pairs from 0.
    The relay permits one through four reusable staging slots per truck. The
    whole-ticket scenario reserves at least the given largest ticket's HU count.
    The on-acquire profile permits an already-started job to finish across shifts.
    """
    try:
        if staging_mode not in ('relay', 'whole_ticket') or capacity_policy not in ('on_acquire', 'continuous'):
            raise ValueError('UNKNOWN_RESOURCE_ASSUMPTION')
        integer(booking_lead_s)
        integer(setup_s)
        integer(unit_load_s, 1)
        integer(close_s)
        if deadline is not None:
            integer(deadline)
        trips = list(trips)
        calendars = {name: capacity_calendar(capacities[name]) for name in POOL_NAMES}
        intervals = schedule_intervals(trips, deadline=deadline, booking_lead_s=booking_lead_s,
                                       dock_by_route=dock_by_route, forklifts_by_dock=forklifts_by_dock,
                                       staging_mode=staging_mode, setup_s=setup_s, unit_load_s=unit_load_s, close_s=close_s)
        peak = verify_intervals(intervals, calendars, capacity_policy)
        return dict(status='SCHEDULE_CERTIFIED', reason='GIVEN_INTERVALS', evidence={
            'trips': len(trips), 'intervals': sorted(intervals), 'resource_peak': peak,
            'eligibility_supplied': sum('eligible_routes' in trip for trip in trips),
            'trip_order_ids_supplied': sum('order_ids' in trip for trip in trips), 'deadline': deadline,
            'staging_assumption': staging_mode, 'capacity_policy': capacity_policy,
        })
    except Rejection as exc:
        return exc.result
    except (KeyError, TypeError, ValueError, DecimalException) as exc:
        return dict(status='INVALID_SCHEDULE', reason=str(exc), evidence={})
