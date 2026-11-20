"""Read-only evidence for overlapping vehicle loading intervals.

This module deliberately does not infer a loading duration from a dispatch
timestamp.  Parallel loading is reported only when both a start action and a
 later end action are present for each vehicle.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping

_START_ACTIONS = {"START_LOADING"}
_END_ACTIONS = {
    "SEAL",
    "DISPATCH",
    "VEHICLE_DISPATCHED",
    "BAY_RELEASED",
    "LOADING_COMPLETED",
}


@dataclass(frozen=True)
class LoadingInterval:
    vehicle_id: str
    loading_start: datetime
    loading_end: datetime

    @property
    def duration_seconds(self) -> float:
        return (self.loading_end - self.loading_start).total_seconds()


@dataclass(frozen=True)
class LoadingParallelEvidence:
    loading_intervals: tuple[LoadingInterval, ...]
    observed_at: datetime | None
    active_loading_vehicle_count: int
    max_parallel_loading_vehicle_count: int
    parallel_evidence_status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "observed_at": self.observed_at.isoformat() if self.observed_at else None,
            "loading_intervals": [
                {
                    "vehicle_id": interval.vehicle_id,
                    "loading_start": interval.loading_start.isoformat(),
                    "loading_end": interval.loading_end.isoformat(),
                    "duration_seconds": interval.duration_seconds,
                }
                for interval in self.loading_intervals
            ],
            "active_loading_vehicle_count": self.active_loading_vehicle_count,
            "max_parallel_loading_vehicle_count": self.max_parallel_loading_vehicle_count,
            "parallel_evidence_status": self.parallel_evidence_status,
        }


def assess_loading_parallel_evidence(
    actions: Iterable[Mapping[str, Any]],
    *,
    observed_at: datetime | str | None = None,
) -> LoadingParallelEvidence:
    """Assess verifiable loading overlap from operation actions.

    ``START_LOADING`` opens an interval.  The first later end action in
    ``_END_ACTIONS`` closes it.  A vehicle without both timestamps is retained
    as evidence-incomplete but is not counted as an active interval.

    Status values are:

    * ``VERIFIED_PARALLEL``: at least two positive-duration intervals overlap;
    * ``VERIFIED_SERIAL``: all complete intervals exist and no overlap occurs;
    * ``INSUFFICIENT_EVIDENCE``: an interval is missing an end, has no positive
      duration, or no complete interval is available.
    """
    starts: dict[str, datetime] = {}
    intervals: list[LoadingInterval] = []
    completed_vehicles: set[str] = set()
    incomplete = False
    latest_observed_at: datetime | None = None

    for action in actions:
        action_type = str(action.get("action_type") or action.get("type") or "")
        if action_type not in _START_ACTIONS | _END_ACTIONS:
            continue
        vehicle_id = _vehicle_id(action)
        if not vehicle_id:
            raise ValueError("loading_parallel_vehicle_id_missing")
        timestamp = _timestamp(action)
        if timestamp is None:
            raise ValueError("loading_parallel_timestamp_missing")
        if latest_observed_at is None or timestamp > latest_observed_at:
            latest_observed_at = timestamp

        if action_type in _START_ACTIONS:
            if vehicle_id in starts:
                incomplete = True
            else:
                starts[vehicle_id] = timestamp
                completed_vehicles.discard(vehicle_id)
            continue

        if action_type in _END_ACTIONS:
            start = starts.pop(vehicle_id, None)
            if start is None:
                if vehicle_id not in completed_vehicles:
                    incomplete = True
            elif timestamp <= start:
                incomplete = True
            else:
                intervals.append(LoadingInterval(vehicle_id, start, timestamp))
                completed_vehicles.add(vehicle_id)

    if starts:
        incomplete = True

    intervals.sort(key=lambda item: (item.loading_start, item.vehicle_id))
    observation_time = (
        _coerce_observed_at(observed_at) if observed_at is not None else latest_observed_at
    )
    max_parallel = _max_overlap(intervals)
    active_count = _active_count(intervals, starts, observation_time)
    if max_parallel >= 2:
        status = "VERIFIED_PARALLEL"
    elif incomplete or not intervals:
        status = "INSUFFICIENT_EVIDENCE"
    else:
        status = "VERIFIED_SERIAL"

    return LoadingParallelEvidence(
        loading_intervals=tuple(intervals),
        observed_at=observation_time,
        active_loading_vehicle_count=active_count,
        max_parallel_loading_vehicle_count=max_parallel,
        parallel_evidence_status=status,
    )


def _vehicle_id(action: Mapping[str, Any]) -> str:
    payload = action.get("payload")
    if isinstance(payload, Mapping):
        value = action.get("vehicle_instance_id") or payload.get("vehicle_instance_id")
    else:
        value = action.get("vehicle_instance_id")
    return str(value).strip() if value is not None else ""


def _timestamp(action: Mapping[str, Any]) -> datetime | None:
    value = action.get("simulated_at") or action.get("occurred_at")
    if value is None:
        payload = action.get("payload")
        if isinstance(payload, Mapping):
            value = payload.get("simulated_at") or payload.get("occurred_at")
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return None


def _coerce_observed_at(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    raise ValueError("loading_parallel_observed_at_invalid")


def _active_count(
    intervals: list[LoadingInterval],
    open_starts: Mapping[str, datetime],
    observed_at: datetime | None,
) -> int:
    if observed_at is None:
        return 0
    complete = sum(
        interval.loading_start <= observed_at < interval.loading_end for interval in intervals
    )
    incomplete = sum(start <= observed_at for start in open_starts.values())
    return complete + incomplete


def _max_overlap(intervals: list[LoadingInterval]) -> int:
    points: list[tuple[datetime, int]] = []
    for interval in intervals:
        points.append((interval.loading_start, 1))
        points.append((interval.loading_end, -1))
    # End before start at an identical instant: touching intervals are serial.
    points.sort(key=lambda point: (point[0], point[1]))
    active = maximum = 0
    for _, delta in points:
        active += delta
        maximum = max(maximum, active)
    return maximum
