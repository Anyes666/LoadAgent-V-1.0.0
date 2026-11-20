"""Deterministic single-bay forecasts from received facts only, SIMULATION only.

A forecast is conditional on timely worker observations, not an execution promise.
Missing fixed-task timing or economic clearance blocks forecasting, not guessed time.
"""

from datetime import timedelta
import math

from .calendar_plan import timestamp

POLICY_VERSION = "calendar-precise-release-v1"
SETTLE_SECONDS = 2.0  # Finite synthetic quiet window, not an enterprise calibration.
BUSY_STATES = {"QUEUED", "LOADING", "LOADED"}


def _duration(value):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError("missing_or_invalid_duration")
    return float(value)


def bay_available_at(operations, lane, now):
    """Preserve active and FIFO queued work; never infer progress during downtime."""
    busy = [v for v in operations["vehicles"] if v["lane"] == lane and v["state"] in BUSY_STATES]
    active = [v for v in busy if v["state"] != "QUEUED"]
    if len(active) > 1:
        return {"status": "BLOCKED", "reason": "multiple_active_bay_tasks"}
    cursor = now
    try:
        departure = _duration(operations["settings"].get("departure_seconds"))
        for vehicle in active + [v for v in busy if v["state"] == "QUEUED"]:
            if operations.get("business_policy") and not (vehicle.get("business") or {}).get(
                "allowed"
            ):
                return {"status": "BLOCKED", "reason": "fixed_task_business_unresolved"}
            ids = vehicle["cargo_ids"]
            loaded = vehicle["loaded_cargo_ids"]
            if not ids or len(set(ids)) != len(ids) or not set(loaded) <= set(ids):
                raise ValueError("invalid_fixed_cargo_prefix")
            if vehicle["state"] == "LOADED":
                if set(loaded) != set(ids):
                    raise ValueError("incomplete_loaded_task")
                cursor = max(cursor, timestamp(vehicle["departure_due_at"]))
                continue
            remaining = [cid for cid in ids if cid not in loaded]
            if vehicle["state"] == "LOADING":
                task = vehicle["active_load"]
                if not task or task["cargo_id"] not in remaining:
                    raise ValueError("missing_active_task")
                cursor = max(cursor, timestamp(task["ends_at"]))
                remaining.remove(task["cargo_id"])
            timings = vehicle["cargo_timing"]
            cursor += timedelta(
                seconds=sum(_duration(timings[cid]["duration_seconds"]) for cid in remaining)
                + departure
            )
        return {
            "status": "KNOWN",
            "available_at": cursor.isoformat(),
            "fixed_task_count": len(busy),
        }
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"status": "BLOCKED", "reason": "fixed_task_timing_unknown"}


def assess_release(cargo_timing, deadlines, bay, now, settings, *, settle_until, triggered, money, lane=None, operations=None):
    """All units leave at whole-vehicle departure, regardless of load sequence."""
    if bay["status"] != "KNOWN":
        return {"status": "BLOCKED", "reason": bay["reason"]}
    try:
        load = sum(_duration(t["duration_seconds"]) for t in cargo_timing.values())
        departure = _duration(settings.get("departure_seconds"))
        if not deadlines or set(deadlines) != set(cargo_timing):
            raise ValueError("candidate_deadline_missing")
        due = min(timestamp(t) for t in deadlines.values())
        latest = due - timedelta(seconds=load + departure)
        ready = latest if money["status"] == "BELOW_3000_WAIT" else now
        # Full utilization does not wait. Neither does a deadline-critical candidate.
        if not triggered and money["status"] != "BELOW_3000_WAIT":
            ready = max(now, min(settle_until, latest))
        unconstrained_start = max(now, ready)
        start = max(unconstrained_start, timestamp(bay["available_at"]))
        if 'resource_windows' in settings or 'resource_profile' in settings:
            from .calendar_resources import next_operation_resource_start

            start = next_operation_resource_start(operations or {'settings':settings,'vehicles':[]}, lane, start, load, departure, observed_at=now)
            if start is None:
                return {'status': 'BLOCKED', 'reason': 'resource_window_unavailable'}
            ready = max(ready, start)
        leave = start + timedelta(seconds=load + departure)
        late = max(0.0, (leave - due).total_seconds())
        result = {
            "policy_version": POLICY_VERSION,
            "status": "LATE_BEST_EFFORT" if late else "ON_TIME",
            "cargo_timing": cargo_timing,
            "deadlines": deadlines,
            "load_seconds": load,
            "departure_seconds": departure,
            "earliest_deadline_at": due.isoformat(),
            "latest_start_at": latest.isoformat(),
            "release_not_before": ready.isoformat(),
            "bay_available_at": bay["available_at"],
            "predicted_departure_at": leave.isoformat(),
            "predicted_lateness_seconds": late,
            "resource_delay_seconds": max(0.0, (start - unconstrained_start).total_seconds()),
            "scope": "SIMULATION_CONDITIONAL_FORECAST",
        }
        if settings.get('resource_profile'):
            from .calendar_resources import resource_requirements

            result['resource_ids'] = ['SIMULATED-BAY/'+lane] + [
                r['pool_id'] for r in resource_requirements(settings,lane)]
        return result
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"status": "BLOCKED", "reason": "candidate_timing_or_deadline_unknown"}


def release_time_check(proposal, now):
    """Recheck actual commit time after geometry work; no stale punctuality claim."""
    timing = proposal.get("release_timing")
    if not timing:
        return None  # Fixture/V1 compatibility, not the V2 precise-release path.
    if now < timestamp(timing["release_not_before"]):
        return "release_not_due"
    leave = now + timedelta(seconds=timing["load_seconds"] + timing["departure_seconds"])
    if timing["status"] == "ON_TIME" and leave > timestamp(timing["earliest_deadline_at"]):
        return "deadline_crossed_during_calculation"
    return None
