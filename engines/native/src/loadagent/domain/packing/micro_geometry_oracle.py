"""Exact small-instance oracle for axis-aligned rectangular geometry only."""

from __future__ import annotations

from collections import Counter
from itertools import permutations
from typing import Any, Mapping, Sequence


MICRO_ORACLE_VERSION = "axis-aligned-micro-oracle-v1"
MAX_ORACLE_ITEMS = 6


def _positive(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field}_positive_number_required")
    number = float(value)
    if number <= 0:
        raise ValueError(f"{field}_positive_number_required")
    return number


def _orientations(item: Mapping[str, Any]) -> tuple[tuple[float, float, float], ...]:
    dimensions = (
        _positive(item.get("length_cm"), "length_cm"),
        _positive(item.get("width_cm"), "width_cm"),
        _positive(item.get("height_cm"), "height_cm"),
    )
    if str(item.get("can_rotate", "yes")).lower() in {"no", "false", "0"}:
        return (dimensions,)
    return tuple(sorted(set(permutations(dimensions, 3))))


def _overlaps(candidate: tuple[float, ...], placed: Sequence[dict[str, Any]]) -> bool:
    x, y, z, dx, dy, dz = candidate
    return any(
        x < row["x"] + row["dim_x"]
        and x + dx > row["x"]
        and y < row["y"] + row["dim_y"]
        and y + dy > row["y"]
        and z < row["z"] + row["dim_z"]
        and z + dz > row["z"]
        for row in placed
    )


def solve_micro_geometry(
    items: Sequence[Mapping[str, Any]],
    container: Mapping[str, Any],
    *,
    max_items: int = MAX_ORACLE_ITEMS,
) -> dict[str, Any]:
    """Exhaustively decide small axis-aligned geometry; no safety claims."""
    scope = "AXIS_ALIGNED_RECTANGULAR_GEOMETRY_ONLY"
    rows = [dict(item) for item in items]
    if len(rows) > int(max_items):
        return {
            "contract_version": MICRO_ORACLE_VERSION,
            "status": "UNSUPPORTED_SCALE",
            "proof_scope": scope,
            "item_count": len(rows),
            "max_items": int(max_items),
        }
    try:
        length = _positive(container.get("inner_length_cm"), "inner_length_cm")
        width = _positive(container.get("inner_width_cm"), "inner_width_cm")
        height = _positive(container.get("inner_height_cm"), "inner_height_cm")
        normalized = []
        seen = set()
        for index, row in enumerate(rows):
            cargo_id = str(row.get("cargo_id") or f"ITEM-{index + 1}")
            if cargo_id in seen:
                raise ValueError("cargo_id_unique_required")
            seen.add(cargo_id)
            normalized.append((cargo_id, _orientations(row)))
    except (TypeError, ValueError) as exc:
        return {
            "contract_version": MICRO_ORACLE_VERSION,
            "status": "INVALID_INPUT",
            "proof_scope": scope,
            "reason_code": str(exc),
        }
    if not normalized:
        return {
            "contract_version": MICRO_ORACLE_VERSION,
            "status": "FEASIBLE",
            "proof_scope": scope,
            "placements": [],
            "nodes_visited": 1,
            "filter_reason_counts": {},
        }

    nodes = 0
    filtered: Counter[str] = Counter()

    def search(remaining, placed):
        nonlocal nodes
        nodes += 1
        if not remaining:
            return list(placed)
        xs = sorted({0.0, *(row["x"] + row["dim_x"] for row in placed)})
        ys = sorted({0.0, *(row["y"] + row["dim_y"] for row in placed)})
        zs = sorted({0.0, *(row["z"] + row["dim_z"] for row in placed)})
        for item_index, (cargo_id, orientations) in enumerate(remaining):
            next_remaining = remaining[:item_index] + remaining[item_index + 1 :]
            for dx, dy, dz in orientations:
                for z in zs:
                    for y in ys:
                        for x in xs:
                            candidate = (x, y, z, dx, dy, dz)
                            if x + dx > length or y + dy > width or z + dz > height:
                                filtered["OUT_OF_BOUNDS"] += 1
                                continue
                            if _overlaps(candidate, placed):
                                filtered["COLLISION"] += 1
                                continue
                            row = {
                                "cargo_id": cargo_id,
                                "x": x,
                                "y": y,
                                "z": z,
                                "dim_x": dx,
                                "dim_y": dy,
                                "dim_z": dz,
                            }
                            solved = search(next_remaining, [*placed, row])
                            if solved is not None:
                                return solved
        return None

    solution = search(tuple(normalized), [])
    return {
        "contract_version": MICRO_ORACLE_VERSION,
        "status": "FEASIBLE" if solution is not None else "FORMALLY_INFEASIBLE",
        "proof_scope": scope,
        "placements": solution or [],
        "nodes_visited": nodes,
        "filter_reason_counts": dict(sorted(filtered.items())),
    }


__all__ = ["MAX_ORACLE_ITEMS", "MICRO_ORACLE_VERSION", "solve_micro_geometry"]
