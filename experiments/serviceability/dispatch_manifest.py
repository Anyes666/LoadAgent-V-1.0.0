"""Validate a complete research departure manifest against its source orders and fleet."""

from decimal import Decimal, DecimalException, localcontext

from .independent_certificate import (
    EPSILON_GRID, EXACT_GRID, POOL_NAMES, Rejection, check_schedule, evaluate_geometry, integer, require,
)


VERSION = 'serviceability-departure-manifest-v2'
UNITS = 'order-m-kg-m3-layout-cm-truck-cm-kg-m3-time-s'


def identifier_list(values):
    return (isinstance(values, (list, tuple)) and bool(values)
            and all(isinstance(value, str) and value for value in values) and len(values) == len(set(values)))


def positive_decimal(value):
    result = Decimal(str(value))
    if not result.is_finite() or result <= 0:
        raise ValueError('NONPOSITIVE_OR_NONFINITE_MEASUREMENT')
    return result


def facts_by_id(orders, expected):
    require(identifier_list(expected), 'INVALID_MANIFEST', 'INVALID_OBLIGATION_SET')
    facts = {}
    hu_owner = {}
    for row in orders:
        for key in ('id', 'route', 'ready', 'hus', 'kg', 'm3'):
            require(key in row and row[key] is not None, 'INCOMPLETE_MANIFEST', 'MISSING_ORDER_FACT', order=row.get('id'), key=key)
        oid = row['id']
        require(isinstance(oid, str) and oid and oid not in facts and isinstance(row['route'], str) and row['route'],
                'INVALID_MANIFEST', 'ORDER_IDENTITY_OR_ROUTE', order=oid)
        require(isinstance(row['hus'], (list, tuple)) and row['hus'], 'INVALID_MANIFEST', 'EMPTY_ORDER_HU_SET', order=oid)
        for hu in row['hus']:
            for key in ('id', 'l', 'w', 'h', 'kg', 'fragile', 'can_stack', 'max_top_load_kg', 'unload_seq', 'category', 'shape'):
                require(key in hu and hu[key] is not None, 'INCOMPLETE_MANIFEST', 'MISSING_HU_FACT', order=oid, hu=hu.get('id'), key=key)
            hid = hu['id']
            require(isinstance(hid, str) and hid and hid not in hu_owner, 'INVALID_MANIFEST', 'DUPLICATE_OR_EMPTY_HU_ID', order=oid, hu=hid)
            hu_owner[hid] = oid
        integer(row['ready'])
        if 'latest_departure' in row:
            integer(row['latest_departure'])
        positive_decimal(row['kg'])
        positive_decimal(row['m3'])
        facts[oid] = row
    require(facts.keys() == set(expected), 'INCOMPLETE_MANIFEST', 'ORDER_CATALOG_SCOPE_MISMATCH',
            missing=sorted(set(expected) - facts.keys()), outside_scope=sorted(facts.keys() - set(expected)))
    return facts


def reported_geometry(orders, placements, truck):
    exact = evaluate_geometry(orders, truck, placements, None, 'NOT_RUN', EXACT_GRID)
    tolerant = evaluate_geometry(orders, truck, placements, None, 'NOT_RUN', EPSILON_GRID)
    if (exact['status'], exact['reason']) != (tolerant['status'], tolerant['reason']):
        return dict(status='MEASUREMENT_INDETERMINATE', reason='GEOMETRY_TOLERANCE_SENSITIVE',
                    evidence=dict(exact=exact['reason'], tolerant=tolerant['reason'],
                                  exact_status=exact['status'], tolerant_status=tolerant['status']))
    if exact['reason'] == 'MEASUREMENT_OFF_INTEGER_GRID':
        return dict(status='MEASUREMENT_INDETERMINATE', reason='MEASUREMENT_OFF_INTEGER_GRID', evidence={})
    return dict(status=exact['status'], reason=exact['reason'])


def bind_trips(trips, facts, vehicles, deadline):
    assigned = {}
    bound = []
    specs = {}
    for trip in trips:
        tid = trip.get('id')
        for key in ('id', 'order_ids', 'vehicle_id', 'route', 'cycle', 'called', 'arrived', 'start',
                    'load_end', 'depart', 'hu_count', 'resources', 'placements'):
            require(key in trip and trip[key] is not None, 'INCOMPLETE_MANIFEST', 'MISSING_TRIP_FACT', trip=tid, key=key)
        ids = trip['order_ids']
        require(identifier_list(ids), 'INVALID_MANIFEST', 'EMPTY_OR_DUPLICATE_TRIP_ORDERS', trip=tid)
        start, depart = integer(trip['start']), integer(trip['depart'])
        rows = []
        for oid in ids:
            require(oid in facts, 'INVALID_MANIFEST', 'UNKNOWN_TRIP_ORDER', trip=tid, order=oid)
            require(oid not in assigned, 'INVALID_MANIFEST', 'ORDER_ASSIGNED_TWICE', trip=tid, order=oid, previous=assigned.get(oid))
            row = facts[oid]
            require(trip['route'] == row['route'], 'INVALID_MANIFEST', 'ORDER_ROUTE_MISMATCH', trip=tid, order=oid)
            require(row['ready'] <= start, 'INVALID_MANIFEST', 'ORDER_NOT_READY_AT_START',
                    trip=tid, order=oid, ready=row['ready'], start=start)
            due = min(deadline, row.get('latest_departure', deadline))
            require(depart <= due, 'INVALID_MANIFEST', 'ORDER_DEPARTURE_DEADLINE', trip=tid, order=oid, depart=depart, deadline=due)
            assigned[oid] = tid
            rows.append(row)
        hu_count = sum(len(row['hus']) for row in rows)
        largest = max(len(row['hus']) for row in rows)
        require(integer(trip['hu_count'], 1) == hu_count, 'INVALID_MANIFEST', 'TRIP_HU_COUNT_MISMATCH',
                trip=tid, actual=hu_count, declared=trip['hu_count'])
        if 'largest_order_hu' in trip:
            require(integer(trip['largest_order_hu'], 1) == largest, 'INVALID_MANIFEST', 'LARGEST_ORDER_HU_MISMATCH',
                    trip=tid, actual=largest, declared=trip['largest_order_hu'])
        vehicle = vehicles.get(trip['vehicle_id'])
        require(vehicle is not None and vehicle.get('truck') is not None and vehicle.get('eligible_routes') is not None,
                'INCOMPLETE_MANIFEST', 'MISSING_VEHICLE_PROFILE_OR_ELIGIBILITY', trip=tid, vehicle=trip['vehicle_id'])
        require(identifier_list(vehicle['eligible_routes']) and trip['route'] in vehicle['eligible_routes'],
                'INVALID_MANIFEST', 'VEHICLE_ROUTE_NOT_ELIGIBLE', trip=tid, vehicle=trip['vehicle_id'])
        specs[tid] = vehicle['truck']
        bound.append(trip | dict(hu_count=hu_count, largest_order_hu=largest, eligible_routes=vehicle['eligible_routes']))
    require(assigned.keys() == facts.keys(), 'INVALID_MANIFEST', 'MISSING_REQUIRED_ORDERS',
            orders=sorted(facts.keys() - assigned.keys()))
    return bound, specs, assigned


def check_trip_cargo(trip, facts, truck):
    tid = trip['id']
    rows = [facts[oid] for oid in trip['order_ids']]
    for field, limit in (('kg', 'max_kg'), ('m3', 'max_m3')):
        require(limit in truck and truck[limit] is not None, 'INCOMPLETE_MANIFEST', 'MISSING_TRUCK_LIMIT', trip=tid, field=limit)
        with localcontext() as context:
            context.prec = 100
            current = sum(positive_decimal(row[field]) for row in rows)
            maximum = positive_decimal(truck[limit])
            excess = current - maximum
        require(excess <= 0, 'MEASUREMENT_INDETERMINATE' if excess <= Decimal('0.000001') else 'INVALID_MANIFEST',
                'DECLARED_VEHICLE_CAPACITY_EXCEEDED', trip=tid, axis=field, actual=str(current), limit=str(maximum))
    for field in ('length_cm', 'width_cm', 'height_cm'):
        require(field in truck and truck[field] is not None, 'INCOMPLETE_MANIFEST', 'MISSING_TRUCK_LIMIT', trip=tid, field=field)
    for row in trip['placements']:
        require(row.get('vehicle_id', trip['vehicle_id']) == trip['vehicle_id'] and row.get('trip_id', tid) == tid,
                'INVALID_MANIFEST', 'LAYOUT_CONTAINER_MISMATCH', trip=tid, hu=row.get('cargo_id'))
    geometry = reported_geometry(rows, trip['placements'], truck)
    if geometry['status'] != 'GEOMETRY_CERTIFIED':
        status = 'MEASUREMENT_INDETERMINATE' if geometry['status'] == 'MEASUREMENT_INDETERMINATE' else 'INVALID_MANIFEST'
        raise Rejection(status, 'TRIP_GEOMETRY_NOT_CERTIFIED', trip=tid, geometry=geometry)


def check_dispatch_manifest(orders, trips, vehicles, capacities, *, expected_order_ids=None, deadline=None, units=None,
                            dock_by_route=None, forklifts_by_dock=None, booking_lead_s=1800, staging_mode='relay',
                            setup_s=30, unit_load_s=30, close_s=600, capacity_policy='on_acquire'):
    """Certify all required orders depart under a complete *given* scope and declared resource rules.

    Orders and vehicle profiles are independently supplied facts. Required IDs must
    match the source order catalog. The objective is departure, with no claim about
    delivery, current economic admission, or commitments absent from the inputs.
    Missing facts prevent a manifest certificate. `check_schedule` remains the
    compatible entry point for local resource intervals alone.
    """
    try:
        for source, label in ((orders, 'orders'), (trips, 'trips'), (vehicles, 'vehicles'), (capacities, 'capacities'),
                              (expected_order_ids, 'expected_order_ids'), (deadline, 'deadline'), (units, 'units'),
                              (dock_by_route, 'dock_by_route'), (forklifts_by_dock, 'forklifts_by_dock')):
            require(source is not None, 'INCOMPLETE_MANIFEST', 'MISSING_MANIFEST_SOURCE', field=label)
        require(units == UNITS, 'INVALID_MANIFEST', 'UNSUPPORTED_UNIT_CONTRACT', expected=UNITS)
        integer(deadline)
        for pool in POOL_NAMES:
            require(capacities.get(pool) is not None, 'INCOMPLETE_MANIFEST', 'MISSING_RESOURCE_CAPACITY', pool=pool)
        facts = facts_by_id(orders, expected_order_ids)
        bound, specs, assigned = bind_trips(trips, facts, vehicles, deadline)
        schedule = check_schedule(bound, capacities, booking_lead_s=booking_lead_s, deadline=deadline, dock_by_route=dock_by_route,
                                  forklifts_by_dock=forklifts_by_dock, staging_mode=staging_mode, setup_s=setup_s,
                                  unit_load_s=unit_load_s, close_s=close_s, capacity_policy=capacity_policy)
        if schedule['status'] != 'SCHEDULE_CERTIFIED':
            return dict(status='INVALID_MANIFEST', reason='RESOURCE_SCHEDULE_NOT_CERTIFIED', evidence={'schedule': schedule})
        for trip in bound:
            check_trip_cargo(trip, facts, specs[trip['id']])
        return dict(status='DEPARTURE_MANIFEST_CERTIFIED', reason='GIVEN_SCOPE_COVERED', evidence=dict(
            certificate_scope='source_bound_departure_manifest', assigned_orders=assigned,
            hu_count=sum(trip['hu_count'] for trip in bound), trip_count=len(bound), deadline=deadline, units=units,
            resource_peak=schedule['evidence']['resource_peak'], staging_mode=staging_mode, capacity_policy=capacity_policy))
    except Rejection as exc:
        return exc.result
    except (AttributeError, KeyError, TypeError, ValueError, DecimalException) as exc:
        return dict(status='INVALID_MANIFEST', reason='MALFORMED_MANIFEST', evidence={'detail': str(exc)})
