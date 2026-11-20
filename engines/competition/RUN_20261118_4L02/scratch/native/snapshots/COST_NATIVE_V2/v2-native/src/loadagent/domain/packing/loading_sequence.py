"""Derive worker-facing loading order from validated placement geometry."""

from __future__ import annotations

import heapq
import math

import pandas as pd


LOAD_SEQUENCE_POLICY = "front_to_rear_support_aware_v1"
_GEOMETRY_COLUMNS = {
    "vehicle_id",
    "cargo_id",
    "x",
    "y",
    "z",
    "dim_x",
    "dim_y",
    "dim_z",
    "load_seq",
}
_EPSILON = 1e-6


def _number(row: pd.Series, key: str) -> float:
    try:
        value = float(row[key])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid placement geometry: {key}") from exc
    if not math.isfinite(value):
        raise ValueError(f"invalid placement geometry: {key}")
    return value


def _overlap(start_a: float, length_a: float, start_b: float, length_b: float) -> float:
    return min(start_a + length_a, start_b + length_b) - max(start_a, start_b)


def _supports(lower: dict, upper: dict) -> bool:
    return (
        abs(lower["z"] + lower["dim_z"] - upper["z"]) <= _EPSILON
        and _overlap(lower["x"], lower["dim_x"], upper["x"], upper["dim_x"]) > _EPSILON
        and _overlap(lower["y"], lower["dim_y"], upper["y"], upper["dim_y"]) > _EPSILON
    )


def _priority(row: dict) -> tuple:
    return (-row["x"], row["z"], row["y"], row["cargo_id"])


def assign_physical_load_sequence(placements: pd.DataFrame) -> pd.DataFrame:
    """Number each vehicle from its front toward its rear door.

    Supporting boxes are always numbered before boxes resting directly on
    them. Among boxes whose supports are already available, greater X wins
    because the public coordinate contract places the rear door at X=0.
    """

    if placements.empty:
        return placements.copy()
    missing = sorted(_GEOMETRY_COLUMNS.difference(placements.columns))
    if missing:
        raise ValueError("missing placement columns: " + ",".join(missing))

    result = placements.copy()
    rows: dict[int, dict] = {}
    positions_by_vehicle: dict[str, list[int]] = {}
    for position in range(len(result)):
        source = result.iloc[position]
        row = {
            "position": position,
            "vehicle_id": str(source["vehicle_id"]),
            "cargo_id": str(source["cargo_id"]),
            "x": _number(source, "x"),
            "y": _number(source, "y"),
            "z": _number(source, "z"),
            "dim_x": _number(source, "dim_x"),
            "dim_y": _number(source, "dim_y"),
            "dim_z": _number(source, "dim_z"),
        }
        if row["dim_x"] <= 0 or row["dim_y"] <= 0 or row["dim_z"] <= 0:
            raise ValueError("invalid placement geometry: non-positive dimensions")
        rows[position] = row
        positions_by_vehicle.setdefault(row["vehicle_id"], []).append(position)

    sequence_by_position: dict[int, int] = {}
    for vehicle_id in sorted(positions_by_vehicle):
        positions = positions_by_vehicle[vehicle_id]
        dependents = {position: [] for position in positions}
        indegree = {position: 0 for position in positions}
        for upper_position in positions:
            upper = rows[upper_position]
            for lower_position in positions:
                if lower_position == upper_position:
                    continue
                if _supports(rows[lower_position], upper):
                    dependents[lower_position].append(upper_position)
                    indegree[upper_position] += 1

        ready = [
            (*_priority(rows[position]), position)
            for position in positions
            if indegree[position] == 0
        ]
        heapq.heapify(ready)
        ordered_positions = []
        while ready:
            *_, position = heapq.heappop(ready)
            ordered_positions.append(position)
            for dependent in dependents[position]:
                indegree[dependent] -= 1
                if indegree[dependent] == 0:
                    heapq.heappush(
                        ready,
                        (*_priority(rows[dependent]), dependent),
                    )

        if len(ordered_positions) != len(positions):
            raise ValueError("physical loading sequence contains a support cycle")
        for sequence, position in enumerate(ordered_positions, start=1):
            sequence_by_position[position] = sequence

    load_seq_column = result.columns.get_loc("load_seq")
    for position, sequence in sequence_by_position.items():
        result.iat[position, load_seq_column] = sequence
    result["load_seq"] = pd.to_numeric(result["load_seq"], errors="raise").astype("int64")
    return result
