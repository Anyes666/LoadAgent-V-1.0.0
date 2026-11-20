"""Deterministic cargo-demand audit and capacity-feasible fleet preselection.

Capacity feasibility is only a necessary condition. Every returned fleet still
needs the real 3-D Planner and RuleEngine post-check before it is executable.
"""

from __future__ import annotations

from itertools import permutations
import math

import pandas as pd

from src.loadagent.domain.packing.regular_lane_pattern_packing import (
    regular_lane_pattern_capacity_assessment,
)


CARGO_MEASURE_COLUMNS = ("length_cm", "width_cm", "height_cm", "weight_kg")
VEHICLE_MEASURE_COLUMNS = (
    "inner_length_cm",
    "inner_width_cm",
    "inner_height_cm",
    "max_weight_kg",
    "fixed_cost",
)


def _is_yes(value: object) -> bool:
    return str(value).strip().lower() in {"yes", "y", "true", "1", "是"}


def _is_no(value: object) -> bool:
    return str(value).strip().lower() in {"no", "n", "false", "0", "否"}


def _numeric_frame(frame: pd.DataFrame, columns: tuple[str, ...]) -> tuple[pd.DataFrame, list[str]]:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        return frame.copy(), [f"missing_column:{column}" for column in missing]
    normalized = frame.copy()
    for column in columns:
        normalized[column] = pd.to_numeric(normalized[column], errors="coerce")
    invalid = normalized[list(columns)].isna().any(axis=1)
    finite = normalized[list(columns)].map(lambda value: math.isfinite(float(value))).all(axis=1)
    positive_columns = [column for column in columns if column != "fixed_cost"]
    positive = normalized[positive_columns].gt(0).all(axis=1)
    nonnegative_cost = (
        normalized["fixed_cost"].ge(0)
        if "fixed_cost" in columns
        else pd.Series(True, index=normalized.index)
    )
    bad = invalid | ~finite | ~positive | ~nonnegative_cost
    errors = ["invalid_measurement"] if bool(bad.any()) else []
    return normalized, errors


def summarize_cargo_demand(cargo_df: pd.DataFrame) -> dict:
    result = {
        "status": "ok",
        "errors": [],
        "warnings": [],
        "cargo_count": len(cargo_df),
        "total_volume_m3": 0.0,
        "total_weight_kg": 0.0,
        "max_cargo_dimensions_cm": {},
        "unload_group_count": 0,
        "non_stackable_count": 0,
        "fragile_count": 0,
        "non_rotatable_count": 0,
    }
    if cargo_df.empty:
        result.update(status="blocked", errors=["empty_cargo"])
        return result
    cargo, errors = _numeric_frame(cargo_df, CARGO_MEASURE_COLUMNS)
    if errors:
        result.update(
            status="blocked",
            errors=[
                error if error.startswith("missing_column:") else "invalid_cargo_measurement"
                for error in errors
            ],
        )
        return result
    volumes = cargo["length_cm"] * cargo["width_cm"] * cargo["height_cm"] / 1_000_000
    result.update(
        {
            "total_volume_m3": float(volumes.sum()),
            "total_weight_kg": float(cargo["weight_kg"].sum()),
            "max_cargo_dimensions_cm": {
                column: float(cargo[column].max())
                for column in ("length_cm", "width_cm", "height_cm")
            },
            "unload_group_count": int(cargo_df["unload_seq"].nunique(dropna=True))
            if "unload_seq" in cargo_df
            else 0,
            "non_stackable_count": int(
                cargo_df.get("can_stack", pd.Series(dtype=object)).map(_is_no).sum()
            ),
            "fragile_count": int(
                cargo_df.get("fragile", pd.Series(dtype=object)).map(_is_yes).sum()
            ),
            "non_rotatable_count": int(
                cargo_df.get("can_rotate", pd.Series(dtype=object)).map(_is_no).sum()
            ),
        }
    )
    return result


def _vehicle_volume_m3(row: pd.Series) -> float:
    return float(
        row["inner_length_cm"] * row["inner_width_cm"] * row["inner_height_cm"] / 1_000_000
    )


def _item_fits_vehicle(cargo: pd.Series, vehicle: pd.Series) -> bool:
    cargo_dims = tuple(float(cargo[column]) for column in ("length_cm", "width_cm", "height_cm"))
    vehicle_dims = tuple(
        float(vehicle[column])
        for column in ("inner_length_cm", "inner_width_cm", "inner_height_cm")
    )
    orientations = (
        set(permutations(cargo_dims))
        if not _is_no(cargo.get("can_rotate", "yes"))
        else {cargo_dims}
    )
    return float(cargo["weight_kg"]) <= float(vehicle["max_weight_kg"]) and any(
        all(item_dim <= vehicle_dim for item_dim, vehicle_dim in zip(orientation, vehicle_dims))
        for orientation in orientations
    )


def _capacity_feasible(
    ids: list[str], vehicles: pd.DataFrame, volume: float, weight: float
) -> bool:
    selected = vehicles[vehicles["vehicle_id"].isin(ids)]
    return (
        float(selected["_volume_m3"].sum()) + 1e-9 >= volume
        and float(selected["max_weight_kg"].sum()) + 1e-9 >= weight
    )


def _greedy_seed(
    vehicles: pd.DataFrame,
    demand: dict,
    strategy: str,
    *,
    fleet_feasible=None,
) -> list[str]:
    ranked = vehicles.copy()
    if strategy == "minimum_vehicle_count":
        ranked = ranked.sort_values(
            ["_coverage", "vehicle_id"], ascending=[False, True], kind="stable"
        )
    elif strategy == "fixed_cost":
        ranked = ranked.sort_values(["_cost_efficiency", "fixed_cost", "vehicle_id"], kind="stable")
    else:
        ranked = ranked.sort_values(
            ["_balance_score", "fixed_cost", "vehicle_id"],
            ascending=[False, True, True],
            kind="stable",
        )
    selected: list[str] = []
    for vehicle_id in ranked["vehicle_id"].tolist():
        selected.append(vehicle_id)
        capacity_feasible = _capacity_feasible(
            selected,
            vehicles,
            demand["total_volume_m3"],
            demand["total_weight_kg"],
        )
        if capacity_feasible and (fleet_feasible is None or fleet_feasible(selected)):
            break
    return selected


def _candidate(ids: list[str], vehicles: pd.DataFrame, demand: dict, strategy: str) -> dict:
    stable_ids = sorted(set(ids))
    selected = vehicles[vehicles["vehicle_id"].isin(stable_ids)]
    total_volume = float(selected["_volume_m3"].sum())
    total_weight = float(selected["max_weight_kg"].sum())
    return {
        "candidate_id": "fleet:" + ",".join(stable_ids),
        "vehicle_ids": stable_ids,
        "vehicle_count": len(stable_ids),
        "total_capacity_volume_m3": total_volume,
        "total_capacity_weight_kg": total_weight,
        "volume_capacity_ratio": total_volume / demand["total_volume_m3"],
        "weight_capacity_ratio": total_weight / demand["total_weight_kg"],
        "estimated_fixed_cost": float(selected["fixed_cost"].sum()),
        "generation_strategy": strategy,
        "capacity_feasible": True,
        "geometry_slot_feasible": True,
        "volume_capacity_margin_m3": total_volume - demand["total_volume_m3"],
        "weight_capacity_margin_kg": total_weight - demand["total_weight_kg"],
    }


def _geometry_slot_groups(cargo: pd.DataFrame) -> tuple[list[dict], int]:
    grouped: dict[tuple, list[float]] = {}
    dimensions = cargo[["length_cm", "width_cm", "height_cm"]].to_numpy(dtype=float, copy=False)
    weights = cargo["weight_kg"].to_numpy(dtype=float, copy=False)
    optional_values = {
        column: cargo[column].to_numpy(dtype=object, copy=False) if column in cargo else None
        for column in ("can_rotate", "fragile", "can_stack")
    }
    for index, (item_dimensions, weight) in enumerate(zip(dimensions, weights)):
        length, width, height = item_dimensions
        rotatable = not _is_no(
            optional_values["can_rotate"][index]
            if optional_values["can_rotate"] is not None
            else "yes"
        )
        protected_top = _is_yes(
            optional_values["fragile"][index] if optional_values["fragile"] is not None else "no"
        ) or _is_no(
            optional_values["can_stack"][index]
            if optional_values["can_stack"] is not None
            else "yes"
        )
        key = (float(length), float(width), float(height), rotatable, protected_top)
        grouped.setdefault(key, []).append(float(weight))

    constrained: list[dict] = []
    skipped = 0
    for key, weights in sorted(grouped.items()):
        if len(weights) < 2:
            continue
        length, width, height, rotatable, protected_top = key
        if protected_top:
            mode = "protected_top_area"
        elif not rotatable:
            mode = "fixed_orientation_grid"
        else:
            skipped += 1
            continue
        constrained.append(
            {
                "dimensions_cm": (length, width, height),
                "rotatable": bool(rotatable),
                "protected_top": bool(protected_top),
                "required_count": len(weights),
                "minimum_weight_kg": min(weights),
                "constraint_mode": mode,
            }
        )
    return constrained, skipped


def _vehicle_geometry_slot_capacity(group: dict, vehicle: pd.Series) -> int:
    cargo_dimensions = tuple(float(value) for value in group["dimensions_cm"])
    vehicle_dimensions = tuple(
        float(vehicle[column])
        for column in ("inner_length_cm", "inner_width_cm", "inner_height_cm")
    )
    orientations = (
        sorted(set(permutations(cargo_dimensions))) if group["rotatable"] else [cargo_dimensions]
    )
    legal = [
        orientation
        for orientation in orientations
        if all(
            cargo_dimension <= vehicle_dimension
            for cargo_dimension, vehicle_dimension in zip(orientation, vehicle_dimensions)
        )
    ]
    if not legal:
        return 0
    weight_slots = math.floor(float(vehicle["max_weight_kg"]) / float(group["minimum_weight_kg"]))
    if group["constraint_mode"] == "protected_top_area":
        minimum_footprint = min(
            float(orientation[0]) * float(orientation[1]) for orientation in legal
        )
        geometry_slots = math.floor(
            float(vehicle["inner_length_cm"]) * float(vehicle["inner_width_cm"]) / minimum_footprint
        )
    else:
        orientation = cargo_dimensions
        geometry_slots = math.prod(
            math.floor(vehicle_dimension / cargo_dimension)
            for cargo_dimension, vehicle_dimension in zip(orientation, vehicle_dimensions)
        )
    return max(min(int(geometry_slots), int(weight_slots)), 0)


def build_capacity_feasible_fleet_candidates(
    cargo_df: pd.DataFrame,
    available_vehicle_df: pd.DataFrame,
    *,
    max_candidates: int,
    policy: dict | None = None,
) -> dict:
    output = {
        "status": "ok",
        "errors": [],
        "warnings": [],
        "demand_summary": {},
        "lower_bound_audit": {},
        "rejected_vehicles": [],
        "fleet_candidates": [],
        "candidate_generation_audit": {},
    }
    if (
        isinstance(max_candidates, bool)
        or not isinstance(max_candidates, int)
        or max_candidates < 1
    ):
        output.update(status="blocked", errors=["invalid_max_candidates"])
        return output
    demand = summarize_cargo_demand(cargo_df)
    output["demand_summary"] = demand
    if demand["status"] != "ok":
        output.update(status="blocked", errors=list(demand["errors"]))
        return output
    if available_vehicle_df.empty or "vehicle_id" not in available_vehicle_df:
        output.update(status="blocked", errors=["no_available_vehicle"])
        return output
    vehicles, errors = _numeric_frame(available_vehicle_df, VEHICLE_MEASURE_COLUMNS)
    if errors:
        output.update(
            status="blocked",
            errors=[
                error if error.startswith("missing_column:") else "invalid_vehicle_measurement"
                for error in errors
            ],
        )
        return output
    vehicles["vehicle_id"] = vehicles["vehicle_id"].astype(str)
    if vehicles["vehicle_id"].duplicated().any():
        output.update(status="blocked", errors=["duplicate_vehicle_id"])
        return output
    vehicles = vehicles.sort_values("vehicle_id", kind="stable").reset_index(drop=True)
    vehicles["_volume_m3"] = (
        vehicles["inner_length_cm"]
        * vehicles["inner_width_cm"]
        * vehicles["inner_height_cm"]
        / 1_000_000
    )
    volume_need = demand["total_volume_m3"]
    weight_need = demand["total_weight_kg"]
    vehicles["_coverage"] = (
        vehicles["_volume_m3"] / volume_need + vehicles["max_weight_kg"] / weight_need
    )
    vehicles["_cost_efficiency"] = vehicles["fixed_cost"] / vehicles["_coverage"].clip(lower=1e-12)
    vehicles["_balance_score"] = pd.concat(
        [
            vehicles["_volume_m3"] / volume_need,
            vehicles["max_weight_kg"] / weight_need,
        ],
        axis=1,
    ).min(axis=1)
    regular_lane_assessment = regular_lane_pattern_capacity_assessment(
        cargo_df,
        vehicles,
        time_limit_seconds=1.0,
    )
    minimum_lane_length = (
        int(regular_lane_assessment["minimum_total_lane_length_cm"])
        if regular_lane_assessment.get("status") == "ok"
        and regular_lane_assessment.get("minimum_total_lane_length_proven") is True
        and regular_lane_assessment.get("minimum_total_lane_length_cm") is not None
        else None
    )
    available_lane_length = int(
        sum(2 * math.floor(float(value)) for value in vehicles["inner_length_cm"])
    )
    cargo_numeric, _ = _numeric_frame(cargo_df, CARGO_MEASURE_COLUMNS)
    cargo_dims = cargo_numeric[["length_cm", "width_cm", "height_cm"]].to_numpy(dtype=float)
    vehicle_dims = vehicles[["inner_length_cm", "inner_width_cm", "inner_height_cm"]].to_numpy(
        dtype=float
    )
    fixed_geometry_fit = (cargo_dims[:, None, :] <= vehicle_dims[None, :, :]).all(axis=2)
    sorted_cargo_dims = pd.DataFrame(
        [sorted(dimensions) for dimensions in cargo_dims.tolist()]
    ).to_numpy(dtype=float)
    sorted_vehicle_dims = pd.DataFrame(
        [sorted(dimensions) for dimensions in vehicle_dims.tolist()]
    ).to_numpy(dtype=float)
    rotated_geometry_fit = (sorted_cargo_dims[:, None, :] <= sorted_vehicle_dims[None, :, :]).all(
        axis=2
    )
    if "can_rotate" in cargo_numeric:
        rotatable = ~cargo_numeric["can_rotate"].map(_is_no).to_numpy(dtype=bool)
    else:
        rotatable = pd.Series(True, index=cargo_numeric.index).to_numpy(dtype=bool)
    geometry_fit = fixed_geometry_fit.copy()
    geometry_fit[rotatable] = rotated_geometry_fit[rotatable]
    weight_fit = (
        cargo_numeric["weight_kg"].to_numpy(dtype=float)[:, None]
        <= vehicles["max_weight_kg"].to_numpy(dtype=float)[None, :]
    )
    compatibility = geometry_fit & weight_fit
    incompatible_positions = (~compatibility.any(axis=1)).nonzero()[0].tolist()
    incompatible = [
        str(cargo_numeric.iloc[position].get("cargo_id", cargo_numeric.index[position]))
        for position in incompatible_positions
    ]
    if incompatible:
        output.update(status="blocked", errors=["cargo_item_has_no_compatible_vehicle"])
        output["candidate_generation_audit"] = {"incompatible_cargo_ids": incompatible}
        return output
    if (
        float(vehicles["_volume_m3"].sum()) + 1e-9 < volume_need
        or float(vehicles["max_weight_kg"].sum()) + 1e-9 < weight_need
    ):
        output.update(status="blocked", errors=["available_fleet_capacity_insufficient"])
        return output
    if minimum_lane_length is not None and available_lane_length < minimum_lane_length:
        output.update(
            status="blocked",
            errors=["available_fleet_lane_length_insufficient"],
        )
        output["lower_bound_audit"] = {
            "available_vehicle_count": len(vehicles),
            "minimum_total_lane_length_cm": minimum_lane_length,
            "available_total_lane_length_cm": available_lane_length,
            "lane_length_shortfall_cm": minimum_lane_length - available_lane_length,
            "minimum_total_lane_length_proven": True,
            "capacity_only_addition_options": regular_lane_assessment.get(
                "capacity_only_addition_options", []
            ),
        }
        output["candidate_generation_audit"] = {
            "regular_lane_pattern_capacity": regular_lane_assessment,
        }
        return output
    geometry_slot_groups, geometry_slot_skipped_group_count = _geometry_slot_groups(cargo_numeric)
    geometry_slot_capacity = [
        [_vehicle_geometry_slot_capacity(group, vehicle) for _, vehicle in vehicles.iterrows()]
        for group in geometry_slot_groups
    ]
    max_volume = float(vehicles["_volume_m3"].max())
    max_weight = float(vehicles["max_weight_kg"].max())
    volume_lower = math.ceil(volume_need / max_volume)
    weight_lower = math.ceil(weight_need / max_weight)
    output["lower_bound_audit"] = {
        "volume_lower_bound": volume_lower,
        "weight_lower_bound": weight_lower,
        "theoretical_lower_bound": max(volume_lower, weight_lower),
        "available_vehicle_count": len(vehicles),
        "minimum_total_lane_length_cm": minimum_lane_length,
        "available_total_lane_length_cm": (
            available_lane_length if minimum_lane_length is not None else None
        ),
        "minimum_total_lane_length_proven": minimum_lane_length is not None,
    }
    seen: set[tuple[str, ...]] = set()
    candidates: list[dict] = []
    duplicate_candidates_removed = 0
    vehicle_column_by_id = {
        vehicle_id: column for column, vehicle_id in enumerate(vehicles["vehicle_id"].tolist())
    }
    vehicle_signature_by_id = {
        str(row["vehicle_id"]): (
            float(row["inner_length_cm"]),
            float(row["inner_width_cm"]),
            float(row["inner_height_cm"]),
            float(row["max_weight_kg"]),
            float(row["fixed_cost"]),
        )
        for _, row in vehicles.iterrows()
    }
    candidate_signatures: set[tuple[tuple[float, ...], ...]] = set()
    geometry_slot_rejected_keys: set[tuple[str, ...]] = set()
    lane_length_rejected_keys: set[tuple[str, ...]] = set()

    def fleet_signature(ids: tuple[str, ...] | list[str]) -> tuple[tuple[float, ...], ...]:
        return tuple(sorted(vehicle_signature_by_id[vehicle_id] for vehicle_id in ids))

    def geometry_slots_feasible(ids: tuple[str, ...] | list[str]) -> bool:
        if not geometry_slot_groups:
            return True
        selected_columns = [vehicle_column_by_id[vehicle_id] for vehicle_id in sorted(set(ids))]
        return all(
            sum(capacities[column] for column in selected_columns) >= int(group["required_count"])
            for group, capacities in zip(geometry_slot_groups, geometry_slot_capacity)
        )

    def lane_length_feasible(ids: tuple[str, ...] | list[str]) -> bool:
        if minimum_lane_length is None:
            return True
        selected = vehicles[vehicles["vehicle_id"].isin(set(ids))]
        selected_lane_length = int(
            sum(2 * math.floor(float(value)) for value in selected["inner_length_cm"])
        )
        return selected_lane_length >= minimum_lane_length

    def fleet_geometry_feasible(ids: tuple[str, ...] | list[str]) -> bool:
        return geometry_slots_feasible(ids) and lane_length_feasible(ids)

    def add(ids: list[str], strategy: str) -> None:
        key = tuple(sorted(set(ids)))
        if not key or key in seen or len(candidates) >= max_candidates:
            return
        if not _capacity_feasible(list(key), vehicles, volume_need, weight_need):
            return
        selected_columns = [vehicle_column_by_id[vehicle_id] for vehicle_id in key]
        if not bool(compatibility[:, selected_columns].any(axis=1).all()):
            return
        if not geometry_slots_feasible(key):
            geometry_slot_rejected_keys.add(key)
            return
        if not lane_length_feasible(key):
            lane_length_rejected_keys.add(key)
            return
        seen.add(key)
        candidate_signatures.add(fleet_signature(key))
        candidate = _candidate(list(key), vehicles, demand, strategy)
        if minimum_lane_length is not None:
            selected = vehicles[vehicles["vehicle_id"].isin(key)]
            selected_lane_length = int(
                sum(2 * math.floor(float(value)) for value in selected["inner_length_cm"])
            )
            candidate.update(
                {
                    "minimum_total_lane_length_cm": minimum_lane_length,
                    "available_total_lane_length_cm": selected_lane_length,
                    "lane_length_margin_cm": selected_lane_length - minimum_lane_length,
                    "lane_length_feasible": True,
                }
            )
        candidates.append(candidate)

    seeds: list[tuple[str, list[str]]] = []
    for strategy in ("minimum_vehicle_count", "fixed_cost", "balanced_capacity"):
        scalar_seed = _greedy_seed(vehicles, demand, strategy)
        add(scalar_seed, strategy + ":scalar")
        seed = _greedy_seed(
            vehicles,
            demand,
            strategy,
            fleet_feasible=fleet_geometry_feasible,
        )
        seeds.append((strategy, seed))
        add(
            seed,
            strategy if seed == scalar_seed else strategy + ":geometry_slots",
        )
        remaining_ids = [
            vehicle_id for vehicle_id in vehicles["vehicle_id"].tolist() if vehicle_id not in seed
        ]
        add(seed + remaining_ids[:1], strategy + "+1")
        add(seed + remaining_ids[:2], strategy + "+2")
    add(vehicles["vehicle_id"].tolist(), "all_available_relay")

    neighbor_proposals: dict[tuple[str, ...], str] = {}
    neighbor_signatures: set[tuple[tuple[float, ...], ...]] = set()

    def propose_neighbor(ids: list[str], strategy: str) -> None:
        nonlocal duplicate_candidates_removed
        key = tuple(sorted(set(ids)))
        if not key or key in seen:
            duplicate_candidates_removed += 1
            return
        if key in neighbor_proposals:
            duplicate_candidates_removed += 1
            return
        signature = fleet_signature(key)
        if signature in candidate_signatures or signature in neighbor_signatures:
            duplicate_candidates_removed += 1
            return
        neighbor_proposals[key] = strategy
        neighbor_signatures.add(signature)

    all_vehicle_ids = vehicles["vehicle_id"].tolist()
    for strategy, seed in seeds:
        stable_seed = sorted(set(seed))
        remaining_ids = [
            vehicle_id for vehicle_id in all_vehicle_ids if vehicle_id not in stable_seed
        ]
        for removed_id in stable_seed:
            reduced = [vehicle_id for vehicle_id in stable_seed if vehicle_id != removed_id]
            propose_neighbor(reduced, strategy + ":remove_one")
            for added_id in remaining_ids:
                propose_neighbor(reduced + [added_id], strategy + ":swap_one")
        for added_id in remaining_ids:
            propose_neighbor(stable_seed + [added_id], strategy + ":add_one")

    cost_by_id = vehicles.set_index("vehicle_id")["fixed_cost"].to_dict()
    volume_by_id = vehicles.set_index("vehicle_id")["_volume_m3"].to_dict()
    weight_by_id = vehicles.set_index("vehicle_id")["max_weight_kg"].to_dict()

    def neighbor_priority(item: tuple[tuple[str, ...], str]) -> tuple:
        ids, _ = item
        volume_margin = sum(float(volume_by_id[vehicle_id]) for vehicle_id in ids) - volume_need
        weight_margin = sum(float(weight_by_id[vehicle_id]) for vehicle_id in ids) - weight_need
        return (
            sum(float(cost_by_id[vehicle_id]) for vehicle_id in ids),
            len(ids),
            max(volume_margin, 0.0) + max(weight_margin, 0.0),
            ids,
        )

    for ids, strategy in sorted(neighbor_proposals.items(), key=neighbor_priority):
        if len(candidates) >= max_candidates:
            break
        add(list(ids), strategy)

    output["fleet_candidates"] = candidates[:max_candidates]
    output["candidate_generation_audit"] = {
        "max_candidates": max_candidates,
        "generated_candidate_count": len(output["fleet_candidates"]),
        "duplicate_candidates_removed": duplicate_candidates_removed,
        "capacity_infeasible_candidates_generated": 0,
        "geometry_slot_infeasible_candidates_generated": len(geometry_slot_rejected_keys),
        "lane_length_infeasible_candidates_generated": len(lane_length_rejected_keys),
        "geometry_slot_group_count": len(geometry_slot_groups),
        "geometry_slot_skipped_group_count": geometry_slot_skipped_group_count,
        "geometry_slot_groups": [
            {
                "dimensions_cm": list(group["dimensions_cm"]),
                "rotatable": group["rotatable"],
                "protected_top": group["protected_top"],
                "required_count": group["required_count"],
                "constraint_mode": group["constraint_mode"],
            }
            for group in geometry_slot_groups
        ],
        "regular_lane_pattern_capacity": regular_lane_assessment,
        "neighborhood": "deterministic_remove_one_swap_one_add_one_v1",
        "notice": (
            "Geometry slot checks are necessary upper bounds only for "
            "protected-top or fixed-orientation repeated cargo. Capacity "
            "feasibility still does not prove 3-D loading feasibility."
        ),
    }
    if not output["fleet_candidates"]:
        output.update(status="blocked", errors=["no_capacity_feasible_fleet_candidate"])
    return output
