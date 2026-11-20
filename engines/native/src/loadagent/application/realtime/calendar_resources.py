"""Explicit, finite resource windows; never rebase cargo arrival timestamps."""
from datetime import timedelta
import math
from .calendar_business import local_time


def normalize_resource_windows(raw):
    if not isinstance(raw, dict) or len(raw) > 1000:
        raise ValueError('resource_windows_mapping_required')
    result = {}
    for lane, intervals in raw.items():
        if not isinstance(lane, str) or not lane.strip() or not isinstance(intervals, list) or len(intervals) > 1000:
            raise ValueError('invalid_resource_window_lane')
        previous = None
        normalized = []
        for interval in intervals:
            if not isinstance(interval, dict) or set(interval) != {'start', 'end'}:
                raise ValueError('resource_window_requires_start_end')
            start, end = local_time(interval['start']), local_time(interval['end'])
            if start >= end or (previous is not None and start < previous):
                raise ValueError('resource_windows_overlap_or_reversed')
            normalized.append(dict(start=start.isoformat(), end=end.isoformat()))
            previous = end
        result[lane] = normalized
    return result


def next_resource_start(settings, lane, now, duration_seconds):
    if not math.isfinite(duration_seconds) or duration_seconds < 0:
        raise ValueError('resource_duration_invalid')
    windows = settings.get('resource_windows')
    if windows is None:
        return now
    duration = timedelta(seconds=duration_seconds)
    for interval in windows.get(lane, []):
        start = max(now, local_time(interval['start']))
        if start + duration <= local_time(interval['end']):
            return start
    return None


def normalize_resource_profile(raw):
    """Named labor/equipment capacities. Units in a labor pool are people."""
    from copy import deepcopy

    if (not isinstance(raw, dict) or set(raw) != {'schema','evidence_kind','evidence_ref','pools','requirements'}
            or raw['schema'] != 'loadagent-resource-profile-v1'
            or raw['evidence_kind'] not in {'ILLUSTRATIVE_ASSUMPTION','CONTRACT_CONFIRMED'}
            or not isinstance(raw['evidence_ref'], str) or not raw['evidence_ref'].strip()
            or not isinstance(raw['pools'], list) or not 1 <= len(raw['pools']) <= 100
            or not isinstance(raw['requirements'], dict) or not raw['requirements']):
        raise ValueError('invalid_resource_profile')
    result = deepcopy(raw)
    pools = {}
    for pool in result['pools']:
        if (not isinstance(pool, dict) or set(pool) != {'id','kind','capacity','windows'}
                or not isinstance(pool['id'], str) or not pool['id'].strip() or pool['id'] in pools
                or pool['kind'] not in {'LABOR','EQUIPMENT'}
                or type(pool['capacity']) is not int or not 1 <= pool['capacity'] <= 1000):
            raise ValueError('invalid_resource_pool')
        pool['windows'] = normalize_resource_windows({pool['id']:pool['windows']})[pool['id']]
        pools[pool['id']] = pool
    for lane, requirements in result['requirements'].items():
        if not isinstance(lane,str) or not lane.strip() or not isinstance(requirements,list) or not requirements:
            raise ValueError('resource_requirements_required')
        used = set()
        for row in requirements:
            if (not isinstance(row,dict) or set(row) != {'pool_id','units','release_at'}
                    or row['pool_id'] not in pools or row['pool_id'] in used
                    or type(row['units']) is not int or not 1 <= row['units'] <= pools[row['pool_id']]['capacity']
                    or row['release_at'] not in {'LOADING_COMPLETED','VEHICLE_DEPARTED'}):
                raise ValueError('invalid_resource_requirement')
            used.add(row['pool_id'])
    return result


def resource_requirements(settings, lane):
    profile = settings.get('resource_profile')
    if profile is None:
        return []
    if lane not in profile['requirements']:
        raise ValueError('lane_resource_requirements_missing')
    return profile['requirements'][lane]


def _forecast_release(vehicle, release_at, operations, now):
    if (release_at == 'VEHICLE_DEPARTED' and operations.get('business_policy')
            and not (vehicle.get('business') or {}).get('allowed')):
        return None
    if vehicle.get('loaded_at'):
        complete = local_time(vehicle['loaded_at'])
    elif vehicle.get('active_load'):
        active = vehicle['active_load']
        rest = [cid for cid in vehicle['cargo_ids']
                if cid not in vehicle['loaded_cargo_ids'] and cid != active['cargo_id']]
        complete = max(now,local_time(active['ends_at'])) + timedelta(
            seconds=sum(vehicle['cargo_timing'][cid]['duration_seconds'] for cid in rest))
    else:
        raise ValueError('active_resource_timing_missing')
    if release_at == 'LOADING_COMPLETED':
        return max(now,complete)
    return max(now,local_time(vehicle['departure_due_at'])) if vehicle.get('departure_due_at') else (
        complete + timedelta(seconds=operations['settings']['departure_seconds']))


def next_operation_resource_start(operations, lane, now, load_seconds, departure_seconds, *, observed_at=None):
    """Intersect existing bay windows, pool calendars and active resource leases.

    Only acquired resources affect capacity; a provisional plan acquires nothing.
    Forecast releases remain conditional on actual completion feedback.
    """
    settings = operations['settings']
    requirements = resource_requirements(settings,lane)
    pools = {p['id']:p for p in (settings.get('resource_profile') or {}).get('pools',[])}
    start = now
    boundary_count = 2 + sum(len(p['windows']) for p in pools.values()) + sum(
        len(v.get('resource_allocations',[])) for v in operations['vehicles'])
    for _ in range(boundary_count + 10):
        previous = start
        start = next_resource_start(settings,lane,start,load_seconds+departure_seconds)
        if start is None:
            return None
        for requirement in requirements:
            pool = pools[requirement['pool_id']]
            duration = load_seconds + (departure_seconds if requirement['release_at']=='VEHICLE_DEPARTED' else 0)
            ready = next_resource_start({'resource_windows':{pool['id']:pool['windows']}},pool['id'],start,duration)
            if ready is None:
                return None
            start = max(start,ready)
            holds = []
            for vehicle in operations['vehicles']:
                for lease in vehicle.get('resource_allocations',[]):
                    if lease['pool_id']==pool['id'] and not lease.get('released_at'):
                        release = _forecast_release(vehicle,lease['release_at'],operations,observed_at or now)
                        if release is None:
                            return None
                        holds.append((release,lease['units']))
            for candidate in sorted({start,*[t for t,_ in holds if t>start]}):
                if sum(n for t,n in holds if t>candidate)+requirement['units'] <= pool['capacity']:
                    start = candidate
                    break
            else:
                return None
        if start == previous:
            return start
    raise ValueError('resource_calendar_intersection_budget')


def resources_available_now(operations, lane, now, load_seconds, departure_seconds):
    ready = next_operation_resource_start(operations,lane,now,load_seconds,departure_seconds)
    if ready is None or ready > now:
        return False
    pools = {p['id']:p for p in (operations['settings'].get('resource_profile') or {}).get('pools',[])}
    for requirement in resource_requirements(operations['settings'],lane):
        occupied = sum(lease['units'] for v in operations['vehicles']
            for lease in v.get('resource_allocations',[])
            if lease['pool_id']==requirement['pool_id'] and not lease.get('released_at'))
        if occupied+requirement['units'] > pools[requirement['pool_id']]['capacity']:
            return False
    return True
