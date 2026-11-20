"""Bounded whole-fleet patterns for repeated rectangular cargo."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from itertools import combinations_with_replacement, permutations
import math
import time

import pandas as pd
from ortools.linear_solver import pywraplp
from ortools.sat.python import cp_model

from .cargo_classifier import CargoClassifier
from .input_validation import parse_bool


CLASS_ORDER = {"F": 0, "M": 1, "S": 2}
MAX_CARGO_TYPES = 24
MAX_HEIGHT_SIGNATURES = 8
MAX_CARGO_ITEMS = 5000
MAX_VEHICLES = 64
LARGE_BATCH_LNS_MIN_ITEMS = 500
LARGE_BATCH_LNS_LANE_COUNT = 12
LARGE_BATCH_LNS_MAX_ROUNDS = 3
LARGE_BATCH_LNS_TIME_SHARE = 0.30
LARGE_BATCH_LNS_SETUP_ALLOWANCE_SECONDS = 0.5
LARGE_BATCH_COST_TIME_SHARE = 0.20


@dataclass(frozen=True)
class _CargoType:
    index: int
    cargo_class: str
    height_cm: int
    weight_tenths_kg: int
    count: int


@dataclass(frozen=True)
class _Pattern:
    index: int
    mode: str
    length_cm: int
    type_indices: tuple[int, ...]
    placements: tuple[tuple[int, int, int, int, int], ...]
    weight_tenths_kg: int


def _yes(value: object, default: bool = False) -> bool:
    return parse_bool(value, default=default)


def _all_statuses(frame: pd.DataFrame, column: str, allowed: set[str]) -> bool:
    if column not in frame:
        return False
    return frame[column].astype(str).str.strip().str.lower().isin(allowed).all()


def regular_lane_patterns_eligibility(
    cargo_df: pd.DataFrame,
    vehicle_df: pd.DataFrame,
) -> tuple[bool, str]:
    cargo_required = {
        "cargo_id",
        "length_cm",
        "width_cm",
        "height_cm",
        "weight_kg",
        "fragile",
        "can_rotate",
        "can_stack",
        "unload_seq",
    }
    if not cargo_required.issubset(cargo_df.columns):
        return False, "missing_required_cargo_columns"
    if cargo_df.empty or vehicle_df.empty:
        return False, "cargo_or_vehicle_empty"
    if len(cargo_df) > MAX_CARGO_ITEMS:
        return False, "cargo_limit_exceeded"
    if len(vehicle_df) > MAX_VEHICLES:
        return False, "vehicle_limit_exceeded"
    if cargo_df["cargo_id"].astype(str).duplicated().any():
        return False, "duplicate_cargo_id"
    numeric = cargo_df[["length_cm", "width_cm", "height_cm", "weight_kg", "unload_seq"]].apply(
        pd.to_numeric, errors="coerce"
    )
    if (
        numeric.isna().any().any()
        or (numeric[["length_cm", "width_cm", "height_cm", "weight_kg"]] <= 0).any().any()
    ):
        return False, "invalid_numeric_cargo"
    if not (numeric["length_cm"].sub(120.0).abs() <= 1e-6).all():
        return False, "unsupported_length_signature"
    if not (numeric["width_cm"].sub(100.0).abs() <= 1e-6).all():
        return False, "unsupported_width_signature"
    if not numeric["height_cm"].map(lambda value: abs(value - round(value)) <= 1e-6).all():
        return False, "non_integral_height"
    if numeric["height_cm"].nunique() > MAX_HEIGHT_SIGNATURES:
        return False, "height_signature_limit_exceeded"
    if numeric["unload_seq"].nunique(dropna=True) != 1:
        return False, "multiple_unload_sequences"
    if not cargo_df["can_rotate"].map(lambda value: _yes(value, True)).all():
        return False, "non_rotatable_cargo"
    if not cargo_df["can_stack"].map(lambda value: _yes(value, True)).all():
        return False, "non_stackable_cargo"
    adequate = {"adequate", "yes", "true", "ok", "sufficient", "合格", "充足"}
    for column in ("packaging_status", "load_bearing_status", "support_status"):
        if not _all_statuses(cargo_df, column, adequate):
            return False, f"unconfirmed_{column}"
    if not _all_statuses(
        cargo_df,
        "hazardous_status",
        {"non_hazardous", "not_hazardous", "no", "false", "0", "非危险品"},
    ):
        return False, "hazardous_or_unconfirmed_cargo"
    vehicle_required = {
        "vehicle_id",
        "inner_length_cm",
        "inner_width_cm",
        "inner_height_cm",
        "max_weight_kg",
    }
    if not vehicle_required.issubset(vehicle_df.columns):
        return False, "missing_required_vehicle_columns"
    vehicle_numeric = vehicle_df[
        ["inner_length_cm", "inner_width_cm", "inner_height_cm", "max_weight_kg"]
    ].apply(pd.to_numeric, errors="coerce")
    if vehicle_numeric.isna().any().any() or (vehicle_numeric <= 0).any().any():
        return False, "invalid_numeric_vehicle"
    if (vehicle_numeric["inner_width_cm"] < 240.0 - 1e-6).any() or (
        vehicle_numeric["inner_height_cm"] < 300.0 - 1e-6
    ).any():
        return False, "vehicle_cross_section_too_small"
    return True, ""


def _cargo_types(
    cargo_df: pd.DataFrame,
    heavy_threshold_kg: float,
) -> tuple[list[_CargoType], dict[int, deque[str]], pd.DataFrame]:
    classified = CargoClassifier(
        heavy_threshold_kg=heavy_threshold_kg,
    ).classify(cargo_df)
    classified = classified.copy()
    classified["_height"] = pd.to_numeric(classified["height_cm"]).round().astype(int)
    classified["_weight"] = (pd.to_numeric(classified["weight_kg"]) * 10).round().astype(int)
    types = []
    ids_by_type: dict[int, deque[str]] = {}
    grouped = classified.groupby(["cargo_class", "_height", "_weight"], sort=True)
    for index, ((cargo_class, height, weight), rows) in enumerate(grouped):
        types.append(_CargoType(index, str(cargo_class), int(height), int(weight), len(rows)))
        ids_by_type[index] = deque(sorted(rows["cargo_id"].astype(str)))
    return types, ids_by_type, classified


def _stack_safe(sequence: tuple[int, ...], types: list[_CargoType]) -> bool:
    classes = [types[index].cargo_class for index in sequence]
    return (
        classes.count("F") <= 1
        and classes.count("S") <= 1
        and ("F" not in classes or classes[0] == "F")
        and ("S" not in classes or classes[-1] == "S")
        and all(
            types[upper].weight_tenths_kg <= types[lower].weight_tenths_kg
            for lower, upper in zip(sequence, sequence[1:])
        )
    )


def _vertical_sequence(
    combo: tuple[int, ...],
    types: list[_CargoType],
) -> tuple[int, ...] | None:
    sequence = tuple(
        sorted(
            combo,
            key=lambda index: (
                CLASS_ORDER[types[index].cargo_class],
                -types[index].weight_tenths_kg,
                -types[index].height_cm,
                index,
            ),
        )
    )
    if not _stack_safe(sequence, types):
        return None
    if sum(types[index].height_cm for index in sequence) > 300:
        return None
    return sequence


def _rotated_sequence(
    combo: tuple[int, ...],
    types: list[_CargoType],
) -> tuple[int, ...] | None:
    for sequence in sorted(set(permutations(combo))):
        if not _stack_safe(sequence, types):
            continue
        heights = [types[index].height_cm for index in sequence]
        if all(upper <= lower for lower, upper in zip(heights, heights[1:])):
            return tuple(sequence)
    return None


def _patterns(types: list[_CargoType]) -> list[_Pattern]:
    records = []
    seen = set()
    type_indices = tuple(item.index for item in types)
    for size in (1, 2, 3):
        for combo in combinations_with_replacement(type_indices, size):
            if any(combo.count(index) > types[index].count for index in set(combo)):
                continue
            vertical = _vertical_sequence(combo, types)
            if vertical is not None:
                z = 0
                placements = []
                for index in vertical:
                    height = types[index].height_cm
                    placements.append((index, z, 1, 100, height))
                    z += height
                key = ("vertical", tuple(sorted(Counter(vertical).items())))
                if key not in seen:
                    seen.add(key)
                    records.append(("vertical", 100, vertical, tuple(placements)))
            rotated = _rotated_sequence(combo, types)
            if rotated is not None:
                placements = tuple(
                    (index, layer * 100, 3, types[index].height_cm, 100)
                    for layer, index in enumerate(rotated)
                )
                key = ("rotated", tuple(sorted(Counter(rotated).items())))
                if key not in seen:
                    seen.add(key)
                    records.append(("rotated", types[rotated[0]].height_cm, rotated, placements))
    records.sort(key=lambda row: (-len(row[2]), row[1], row[0], row[2]))
    return [
        _Pattern(
            index,
            mode,
            length,
            sequence,
            placements,
            sum(types[type_index].weight_tenths_kg for type_index in sequence),
        )
        for index, (mode, length, sequence, placements) in enumerate(records)
    ]


def _result_records(
    solution_counts: dict[tuple[int, int], int],
    patterns: list[_Pattern],
    ids_by_type: dict[int, deque[str]],
    vehicles: pd.DataFrame,
) -> list[dict]:
    records = []
    load_sequence = defaultdict(int)
    for lane_index in range(len(vehicles) * 2):
        vehicle_index, lane_side = divmod(lane_index, 2)
        vehicle_id = str(vehicles.iloc[vehicle_index]["vehicle_id"])
        x = 0
        chosen = []
        for pattern in patterns:
            chosen.extend([pattern] * solution_counts.get((lane_index, pattern.index), 0))
        chosen.sort(
            key=lambda item: (
                -len(item.type_indices),
                -item.length_cm,
                item.mode,
                item.type_indices,
            )
        )
        for pattern in chosen:
            for type_index, z, orientation, dim_x, dim_z in pattern.placements:
                cargo_id = ids_by_type[type_index].popleft()
                load_sequence[vehicle_id] += 1
                records.append(
                    {
                        "vehicle_id": vehicle_id,
                        "cargo_id": cargo_id,
                        "x": float(x),
                        "y": float(lane_side * 120),
                        "z": float(z),
                        "orientation": orientation,
                        "dim_x": float(dim_x),
                        "dim_y": 120.0,
                        "dim_z": float(dim_z),
                        "load_seq": load_sequence[vehicle_id],
                        "risk_tags": "regular_lane_pattern",
                    }
                )
            x += pattern.length_cm
    return records


def _scip_status_name(status: int) -> str:
    names = {
        pywraplp.Solver.OPTIMAL: "OPTIMAL",
        pywraplp.Solver.FEASIBLE: "FEASIBLE",
        pywraplp.Solver.INFEASIBLE: "INFEASIBLE",
        pywraplp.Solver.UNBOUNDED: "UNBOUNDED",
        pywraplp.Solver.ABNORMAL: "ABNORMAL",
        pywraplp.Solver.NOT_SOLVED: "NOT_SOLVED",
    }
    return names.get(status, f"STATUS_{status}")


def _build_scip_lane_model(
    types: list[_CargoType],
    patterns: list[_Pattern],
    vehicles: pd.DataFrame,
):
    solver = pywraplp.Solver.CreateSolver("SCIP")
    if solver is None:
        return None
    solver.SetNumThreads(1)
    variables = {}
    lane_count = len(vehicles) * 2
    for lane_index in range(lane_count):
        vehicle_index = lane_index // 2
        length = int(math.floor(float(vehicles.iloc[vehicle_index]["inner_length_cm"])))
        for pattern in patterns:
            upper = min(
                length // pattern.length_cm,
                max(types[index].count for index in pattern.type_indices),
            )
            variables[(lane_index, pattern.index)] = solver.IntVar(
                0,
                upper,
                f"lane_{lane_index}_pattern_{pattern.index}",
            )
        solver.Add(
            sum(variables[(lane_index, pattern.index)] * pattern.length_cm for pattern in patterns)
            <= length
        )
    for cargo_type in types:
        solver.Add(
            sum(
                variables[(lane_index, pattern.index)]
                * pattern.type_indices.count(cargo_type.index)
                for lane_index in range(lane_count)
                for pattern in patterns
                if cargo_type.index in pattern.type_indices
            )
            <= cargo_type.count
        )
    for vehicle_index, vehicle in vehicles.iterrows():
        capacity = int(round(float(vehicle["max_weight_kg"]) * 10))
        solver.Add(
            sum(
                variables[(vehicle_index * 2 + lane_side, pattern.index)] * pattern.weight_tenths_kg
                for lane_side in (0, 1)
                for pattern in patterns
            )
            <= capacity
        )
    placed_expression = sum(
        variables[(lane_index, pattern.index)] * len(pattern.type_indices)
        for lane_index in range(lane_count)
        for pattern in patterns
    )
    height_expression = sum(
        variables[(lane_index, pattern.index)]
        * sum(types[index].height_cm for index in pattern.type_indices)
        for lane_index in range(lane_count)
        for pattern in patterns
    )
    return solver, variables, placed_expression, height_expression


def _solution_totals(
    solution_counts: dict[tuple[int, int], int],
    types: list[_CargoType],
    patterns: list[_Pattern],
    lane_count: int,
) -> tuple[int, int]:
    placed = sum(
        solution_counts[(lane_index, pattern.index)] * len(pattern.type_indices)
        for lane_index in range(lane_count)
        for pattern in patterns
    )
    height = sum(
        solution_counts[(lane_index, pattern.index)]
        * sum(types[index].height_cm for index in pattern.type_indices)
        for lane_index in range(lane_count)
        for pattern in patterns
    )
    return placed, height


def _improve_sparse_lane_neighborhood(
    types: list[_CargoType],
    patterns: list[_Pattern],
    vehicles: pd.DataFrame,
    incumbent: dict[tuple[int, int], int],
    *,
    time_limit_seconds: float,
) -> tuple[dict[tuple[int, int], int], dict]:
    lane_count = len(vehicles) * 2
    audit = {
        "attempted": False,
        "status": "not_attempted",
        "neighborhood_lane_count": 0,
        "placed_improvement": 0,
    }
    if time_limit_seconds < 0.05 or lane_count <= LARGE_BATCH_LNS_LANE_COUNT:
        return incumbent, audit

    lane_loads = {
        lane_index: sum(
            incumbent[(lane_index, pattern.index)] * len(pattern.type_indices)
            for pattern in patterns
        )
        for lane_index in range(lane_count)
    }
    neighborhood = set(
        sorted(
            range(lane_count),
            key=lambda lane_index: (lane_loads[lane_index], lane_index),
        )[:LARGE_BATCH_LNS_LANE_COUNT]
    )
    model = _build_scip_lane_model(types, patterns, vehicles)
    if model is None:
        audit["status"] = "SCIP_UNAVAILABLE"
        return incumbent, audit
    solver, variables, _, _ = model
    for key, variable in variables.items():
        if key[0] not in neighborhood:
            solver.Add(variable == incumbent[key])
    solver.SetHint(
        list(variables.values()),
        [incumbent[key] for key in variables],
    )
    objective = solver.Objective()
    for lane_index in range(lane_count):
        for pattern in patterns:
            objective.SetCoefficient(
                variables[(lane_index, pattern.index)],
                len(pattern.type_indices),
            )
    objective.SetMaximization()
    solver.SetTimeLimit(max(int(time_limit_seconds * 1000), 1))
    status = solver.Solve()
    audit.update(
        {
            "attempted": True,
            "status": _scip_status_name(status),
            "neighborhood_lane_count": len(neighborhood),
        }
    )
    if status not in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
        return incumbent, audit

    candidate = {key: int(round(variable.solution_value())) for key, variable in variables.items()}
    incumbent_placed, _ = _solution_totals(
        incumbent,
        types,
        patterns,
        lane_count,
    )
    candidate_placed, _ = _solution_totals(
        candidate,
        types,
        patterns,
        lane_count,
    )
    audit["placed_improvement"] = max(candidate_placed - incumbent_placed, 0)
    return (candidate if candidate_placed > incumbent_placed else incumbent), audit


def _improve_sparse_lane_neighborhoods(
    types: list[_CargoType],
    patterns: list[_Pattern],
    vehicles: pd.DataFrame,
    incumbent: dict[tuple[int, int], int],
    *,
    target_placed: int,
    time_limit_seconds: float,
) -> tuple[dict[tuple[int, int], int], dict]:
    started = time.monotonic()
    lane_count = len(vehicles) * 2
    current = incumbent
    initial_placed, _ = _solution_totals(
        incumbent,
        types,
        patterns,
        lane_count,
    )
    rounds = []
    for _ in range(LARGE_BATCH_LNS_MAX_ROUNDS):
        current_placed, _ = _solution_totals(
            current,
            types,
            patterns,
            lane_count,
        )
        if current_placed >= target_placed:
            break
        remaining = (
            float(time_limit_seconds)
            - (time.monotonic() - started)
            - LARGE_BATCH_LNS_SETUP_ALLOWANCE_SECONDS
        )
        if remaining < 0.05:
            break
        candidate, round_audit = _improve_sparse_lane_neighborhood(
            types,
            patterns,
            vehicles,
            current,
            time_limit_seconds=remaining,
        )
        rounds.append(round_audit)
        current = candidate
        if round_audit["placed_improvement"] <= 0:
            break
    final_placed, _ = _solution_totals(
        current,
        types,
        patterns,
        lane_count,
    )
    attempted_rounds = [round_ for round_ in rounds if round_["attempted"]]
    last_round = (
        attempted_rounds[-1]
        if attempted_rounds
        else {
            "status": "not_attempted",
            "neighborhood_lane_count": 0,
        }
    )
    return current, {
        "attempted": bool(attempted_rounds),
        "status": last_round["status"],
        "neighborhood_lane_count": last_round["neighborhood_lane_count"],
        "placed_improvement": max(final_placed - initial_placed, 0),
        "round_count": len(attempted_rounds),
        "rounds": rounds,
    }


def _selected_vehicle_indices(
    solution_counts: dict[tuple[int, int], int],
    patterns: list[_Pattern],
    vehicle_count: int,
) -> set[int]:
    return {
        vehicle_index
        for vehicle_index in range(vehicle_count)
        if any(
            solution_counts[(vehicle_index * 2 + lane_side, pattern.index)] > 0
            for lane_side in (0, 1)
            for pattern in patterns
        )
    }


def _improve_complete_solution_vehicle_cost(
    types: list[_CargoType],
    patterns: list[_Pattern],
    vehicles: pd.DataFrame,
    incumbent: dict[tuple[int, int], int],
    *,
    target_placed: int,
    target_height: int,
    minimum_total_lane_length_cm: int | None,
    time_limit_seconds: float,
) -> tuple[dict[tuple[int, int], int], dict]:
    audit = {
        "attempted": False,
        "status": "not_attempted",
        "attempts": [],
        "dropped_vehicle_ids": [],
        "fixed_cost_improvement": 0.0,
    }
    if time_limit_seconds < 0.1:
        return incumbent, audit
    costs = pd.to_numeric(vehicles["fixed_cost"], errors="coerce")
    if costs.isna().any() or (costs < 0).any():
        audit["status"] = "cost_unavailable"
        return incumbent, audit
    selected = _selected_vehicle_indices(incumbent, patterns, len(vehicles))
    available_lane_length = int(
        sum(2 * math.floor(float(value)) for value in vehicles["inner_length_cm"])
    )
    representatives = {}
    for vehicle_index in selected:
        vehicle = vehicles.iloc[vehicle_index]
        lane_length = 2 * math.floor(float(vehicle["inner_length_cm"]))
        if (
            minimum_total_lane_length_cm is not None
            and available_lane_length - lane_length < minimum_total_lane_length_cm
        ):
            continue
        signature = (
            float(vehicle["inner_length_cm"]),
            float(vehicle["inner_width_cm"]),
            float(vehicle["inner_height_cm"]),
            float(vehicle["max_weight_kg"]),
            float(costs.iloc[vehicle_index]),
        )
        representatives.setdefault(signature, vehicle_index)
    candidates = sorted(
        representatives.values(),
        key=lambda vehicle_index: (
            -float(costs.iloc[vehicle_index])
            / max(2 * math.floor(float(vehicles.iloc[vehicle_index]["inner_length_cm"])), 1),
            -float(costs.iloc[vehicle_index]),
            str(vehicles.iloc[vehicle_index]["vehicle_id"]),
        ),
    )
    if not candidates:
        audit["status"] = "no_lane_feasible_drop_candidate"
        return incumbent, audit

    started = time.monotonic()
    incumbent_cost = float(sum(costs.iloc[index] for index in selected))
    for position, dropped_index in enumerate(candidates):
        remaining = float(time_limit_seconds) - (time.monotonic() - started)
        if remaining < LARGE_BATCH_LNS_SETUP_ALLOWANCE_SECONDS:
            break
        attempt_share = remaining / max(len(candidates) - position, 1)
        model_started = time.monotonic()
        model = _build_scip_lane_model(types, patterns, vehicles)
        if model is None:
            audit["status"] = "SCIP_UNAVAILABLE"
            break
        solver, variables, placed_expression, height_expression = model
        dropped_lanes = {dropped_index * 2, dropped_index * 2 + 1}
        lane_slack = {}
        for lane_index in range(len(vehicles) * 2):
            capacity = math.floor(float(vehicles.iloc[lane_index // 2]["inner_length_cm"]))
            used = sum(
                incumbent[(lane_index, pattern.index)] * pattern.length_cm for pattern in patterns
            )
            lane_slack[lane_index] = capacity - used
        relocation_lanes = set(
            sorted(
                (
                    lane_index
                    for lane_index in range(len(vehicles) * 2)
                    if lane_index not in dropped_lanes
                ),
                key=lambda lane_index: (-lane_slack[lane_index], lane_index),
            )[:LARGE_BATCH_LNS_LANE_COUNT]
        )
        neighborhood = dropped_lanes | relocation_lanes
        for key, variable in variables.items():
            if key[0] not in neighborhood:
                solver.Add(variable == incumbent[key])
        solver.Add(placed_expression == target_placed)
        solver.Add(height_expression == target_height)
        for lane_side in (0, 1):
            lane_index = dropped_index * 2 + lane_side
            for pattern in patterns:
                solver.Add(variables[(lane_index, pattern.index)] == 0)
        solver.SetHint(
            list(variables.values()),
            [0 if key[0] // 2 == dropped_index else incumbent[key] for key in variables],
        )
        setup_elapsed = time.monotonic() - model_started
        attempt_budget = max(attempt_share - setup_elapsed, 0.001)
        solver.SetTimeLimit(max(int(attempt_budget * 1000), 1))
        status = solver.Solve()
        status_name = _scip_status_name(status)
        attempt = {
            "vehicle_id": str(vehicles.iloc[dropped_index]["vehicle_id"]),
            "vehicle_type_id": str(vehicles.iloc[dropped_index].get("vehicle_type_id", "")),
            "fixed_cost": float(costs.iloc[dropped_index]),
            "status": status_name,
            "time_limit_seconds": attempt_budget,
            "neighborhood_lane_count": len(neighborhood),
        }
        audit["attempted"] = True
        audit["attempts"].append(attempt)
        audit["status"] = status_name
        if status not in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
            continue
        candidate = {
            key: int(round(variable.solution_value())) for key, variable in variables.items()
        }
        candidate_selected = _selected_vehicle_indices(
            candidate,
            patterns,
            len(vehicles),
        )
        candidate_cost = float(sum(costs.iloc[index] for index in candidate_selected))
        if candidate_cost + 1e-9 >= incumbent_cost:
            continue
        audit["dropped_vehicle_ids"] = sorted(
            str(vehicles.iloc[index]["vehicle_id"]) for index in selected - candidate_selected
        )
        audit["fixed_cost_improvement"] = incumbent_cost - candidate_cost
        return candidate, audit
    return incumbent, audit


def _minimum_total_lane_length(
    types: list[_CargoType],
    patterns: list[_Pattern],
    *,
    time_limit_seconds: float,
) -> dict:
    """Return a proven aggregate lane-length lower bound when available."""
    model = cp_model.CpModel()
    variables = {
        pattern.index: model.NewIntVar(
            0,
            sum(cargo_type.count for cargo_type in types),
            f"minimum_lane_pattern_{pattern.index}",
        )
        for pattern in patterns
    }
    for cargo_type in types:
        model.Add(
            sum(
                variables[pattern.index] * pattern.type_indices.count(cargo_type.index)
                for pattern in patterns
                if cargo_type.index in pattern.type_indices
            )
            == cargo_type.count
        )
    total_length = sum(variables[pattern.index] * pattern.length_cm for pattern in patterns)
    model.Minimize(total_length)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(float(time_limit_seconds), 0.001)
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 0
    status = solver.Solve(model)
    status_name = solver.StatusName(status)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return {
            "status": status_name,
            "minimum_total_lane_length_cm": None,
            "proven_minimum": False,
        }
    return {
        "status": status_name,
        "minimum_total_lane_length_cm": int(solver.Value(total_length)),
        "proven_minimum": status == cp_model.OPTIMAL,
    }


def _capacity_only_addition_options(
    vehicle_df: pd.DataFrame,
    lane_length_shortfall_cm: int | None,
) -> list[dict]:
    if lane_length_shortfall_cm is None or lane_length_shortfall_cm <= 0:
        return []
    options = {}
    for _, vehicle in vehicle_df.iterrows():
        lane_length = 2 * math.floor(float(vehicle["inner_length_cm"]))
        if lane_length <= 0:
            continue
        additional_count = math.ceil(lane_length_shortfall_cm / lane_length)
        raw_cost = pd.to_numeric(
            pd.Series([vehicle.get("fixed_cost")]),
            errors="coerce",
        ).iloc[0]
        unit_cost = (
            float(raw_cost)
            if pd.notna(raw_cost) and math.isfinite(float(raw_cost)) and float(raw_cost) >= 0
            else None
        )
        vehicle_type_id = str(vehicle.get("vehicle_type_id", "") or "")
        signature = (
            vehicle_type_id,
            float(vehicle["inner_length_cm"]),
            float(vehicle["inner_width_cm"]),
            float(vehicle["inner_height_cm"]),
            float(vehicle["max_weight_kg"]),
            unit_cost,
        )
        options.setdefault(
            signature,
            {
                "vehicle_type_id": vehicle_type_id,
                "representative_vehicle_id": str(vehicle["vehicle_id"]),
                "additional_vehicle_count": int(additional_count),
                "additional_lane_length_cm": int(additional_count * lane_length),
                "lane_length_margin_cm": int(
                    additional_count * lane_length - lane_length_shortfall_cm
                ),
                "unit_fixed_cost": unit_cost,
                "estimated_incremental_fixed_cost": (
                    round(unit_cost * additional_count, 2) if unit_cost is not None else None
                ),
                "advisory_only": True,
                "availability_confirmed": False,
                "requires_3d_validation": True,
            },
        )
    return sorted(
        options.values(),
        key=lambda option: (
            option["estimated_incremental_fixed_cost"] is None,
            option["estimated_incremental_fixed_cost"]
            if option["estimated_incremental_fixed_cost"] is not None
            else math.inf,
            option["additional_vehicle_count"],
            option["lane_length_margin_cm"],
            option["vehicle_type_id"],
            option["representative_vehicle_id"],
        ),
    )


def regular_lane_pattern_capacity_assessment(
    cargo_df: pd.DataFrame,
    vehicle_df: pd.DataFrame,
    *,
    heavy_threshold_kg: float = 200.0,
    time_limit_seconds: float = 1.0,
) -> dict:
    eligible, reason = regular_lane_patterns_eligibility(cargo_df, vehicle_df)
    if not eligible:
        return {"status": "ineligible", "reason": reason}
    types, _, _ = _cargo_types(cargo_df, float(heavy_threshold_kg))
    if len(types) > MAX_CARGO_TYPES:
        return {"status": "ineligible", "reason": "cargo_type_limit_exceeded"}
    patterns = _patterns(types)
    lower_bound = _minimum_total_lane_length(
        types,
        patterns,
        time_limit_seconds=time_limit_seconds,
    )
    available = int(sum(2 * math.floor(float(value)) for value in vehicle_df["inner_length_cm"]))
    minimum = lower_bound["minimum_total_lane_length_cm"]
    proven = bool(lower_bound["proven_minimum"])
    shortfall = max(int(minimum) - available, 0) if proven and minimum is not None else None
    return {
        "status": "ok",
        "reason": "",
        "pattern_count": len(patterns),
        "cargo_type_count": len(types),
        "minimum_total_lane_length_cm": minimum,
        "minimum_total_lane_length_proven": proven,
        "available_total_lane_length_cm": available,
        "lane_length_shortfall_cm": shortfall,
        "capacity_only_addition_options": _capacity_only_addition_options(
            vehicle_df,
            shortfall,
        ),
        "full_load_lane_length_feasible": (shortfall == 0 if shortfall is not None else None),
        "lower_bound_solver_status": lower_bound["status"],
    }


def solve_regular_lane_patterns(
    cargo_df: pd.DataFrame,
    vehicle_df: pd.DataFrame,
    *,
    time_limit_seconds: float = 15.0,
    heavy_threshold_kg: float = 200.0,
) -> dict:
    started = time.monotonic()
    if (
        isinstance(time_limit_seconds, bool)
        or not isinstance(time_limit_seconds, (int, float))
        or not math.isfinite(float(time_limit_seconds))
        or float(time_limit_seconds) <= 0
    ):
        return {"status": "ineligible", "reason": "invalid_time_limit"}
    if (
        isinstance(heavy_threshold_kg, bool)
        or not isinstance(heavy_threshold_kg, (int, float))
        or not math.isfinite(float(heavy_threshold_kg))
        or float(heavy_threshold_kg) <= 0
    ):
        return {"status": "ineligible", "reason": "invalid_heavy_threshold"}
    eligible, reason = regular_lane_patterns_eligibility(cargo_df, vehicle_df)
    if not eligible:
        return {"status": "ineligible", "reason": reason}
    types, ids_by_type, classified = _cargo_types(
        cargo_df,
        float(heavy_threshold_kg),
    )
    if len(types) > MAX_CARGO_TYPES:
        return {"status": "ineligible", "reason": "cargo_type_limit_exceeded"}
    patterns = _patterns(types)
    vehicles = vehicle_df.reset_index(drop=True)
    lane_count = len(vehicles) * 2
    lower_bound = _minimum_total_lane_length(
        types,
        patterns,
        time_limit_seconds=min(
            max(float(time_limit_seconds) * 0.05, 0.05),
            1.0,
        ),
    )
    available_lane_length = int(
        sum(2 * math.floor(float(value)) for value in vehicles["inner_length_cm"])
    )
    minimum_lane_length = lower_bound["minimum_total_lane_length_cm"]
    lane_length_shortfall = (
        max(int(minimum_lane_length) - available_lane_length, 0)
        if lower_bound["proven_minimum"] and minimum_lane_length is not None
        else None
    )

    model = _build_scip_lane_model(types, patterns, vehicles)
    if model is None:
        return {
            "status": "not_solved",
            "reason": "scip_backend_unavailable",
            "metrics": {"solver_backend": "SCIP"},
        }
    solver, variables, placed_expression, height_expression = model
    cost_values = pd.to_numeric(
        vehicles.get("fixed_cost", pd.Series(math.nan, index=vehicles.index)),
        errors="coerce",
    )
    known_costs = bool(cost_values.notna().all() and (cost_values >= 0).all())
    fulfillment_objective = solver.Objective()
    for lane_index in range(lane_count):
        for pattern in patterns:
            fulfillment_objective.SetCoefficient(
                variables[(lane_index, pattern.index)],
                len(pattern.type_indices),
            )
    fulfillment_objective.SetMaximization()
    remaining_before_fulfillment = max(
        float(time_limit_seconds) - (time.monotonic() - started),
        0.001,
    )
    lns_reserved_seconds = 0.0
    cost_reserved_seconds = 0.0
    if (
        len(cargo_df) >= LARGE_BATCH_LNS_MIN_ITEMS
        and lane_count > LARGE_BATCH_LNS_LANE_COUNT
        and remaining_before_fulfillment >= 1.0
    ):
        lns_reserved_seconds = remaining_before_fulfillment * LARGE_BATCH_LNS_TIME_SHARE
        if known_costs and lane_length_shortfall == 0:
            cost_reserved_seconds = remaining_before_fulfillment * LARGE_BATCH_COST_TIME_SHARE
    fulfillment_time_limit = max(
        remaining_before_fulfillment - lns_reserved_seconds - cost_reserved_seconds,
        0.001,
    )
    solver.SetTimeLimit(max(int(fulfillment_time_limit * 1000), 1))
    fulfillment_status = solver.Solve()
    fulfillment_status_name = _scip_status_name(fulfillment_status)
    status = fulfillment_status
    status_name = fulfillment_status_name
    cost_refinement_status = "not_attempted"
    cost_refinement_hint_applied = False
    cost_refinement_solver_rebuilt = False
    vehicle_drop_audit = {
        "attempted": False,
        "status": "not_attempted",
        "attempts": [],
        "dropped_vehicle_ids": [],
        "fixed_cost_improvement": 0.0,
    }
    solution_counts = {}
    placed_best = 0
    height_best = 0
    fulfillment_best_bound = None
    lns_audit = {
        "attempted": False,
        "status": "not_attempted",
        "neighborhood_lane_count": 0,
        "placed_improvement": 0,
        "round_count": 0,
        "rounds": [],
    }
    if fulfillment_status in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
        solution_counts = {
            key: int(round(variable.solution_value())) for key, variable in variables.items()
        }
        placed_best, height_best = _solution_totals(
            solution_counts,
            types,
            patterns,
            lane_count,
        )
        fulfillment_best_bound = fulfillment_objective.BestBound()
        if (
            fulfillment_status != pywraplp.Solver.OPTIMAL
            and placed_best < len(cargo_df)
            and lns_reserved_seconds > 0
        ):
            lns_seconds = max(
                float(time_limit_seconds) - (time.monotonic() - started),
                0.0,
            )
            solution_counts, lns_audit = _improve_sparse_lane_neighborhoods(
                types,
                patterns,
                vehicles,
                solution_counts,
                target_placed=len(cargo_df),
                time_limit_seconds=lns_seconds,
            )
            placed_best, height_best = _solution_totals(
                solution_counts,
                types,
                patterns,
                lane_count,
            )
        remaining_seconds = max(
            float(time_limit_seconds) - (time.monotonic() - started),
            0.0,
        )
        if known_costs and placed_best == len(cargo_df) and remaining_seconds >= 0.1:
            solution_counts, vehicle_drop_audit = _improve_complete_solution_vehicle_cost(
                types,
                patterns,
                vehicles,
                solution_counts,
                target_placed=placed_best,
                target_height=height_best,
                minimum_total_lane_length_cm=(
                    int(minimum_lane_length)
                    if lower_bound["proven_minimum"] and minimum_lane_length is not None
                    else None
                ),
                time_limit_seconds=remaining_seconds,
            )
            placed_best, height_best = _solution_totals(
                solution_counts,
                types,
                patterns,
                lane_count,
            )
            remaining_seconds = max(
                float(time_limit_seconds) - (time.monotonic() - started),
                0.0,
            )
        if (
            known_costs
            and remaining_seconds >= 0.05
            and (fulfillment_status == pywraplp.Solver.OPTIMAL or placed_best == len(cargo_df))
        ):
            cost_model = _build_scip_lane_model(types, patterns, vehicles)
            if cost_model is None:
                cost_refinement_status = "SCIP_UNAVAILABLE"
            else:
                cost_refinement_solver_rebuilt = True
                (
                    cost_solver,
                    cost_variables,
                    cost_placed_expression,
                    cost_height_expression,
                ) = cost_model
                cost_solver.Add(cost_placed_expression == placed_best)
                cost_solver.Add(cost_height_expression == height_best)
                used_variables = {
                    vehicle_index: cost_solver.BoolVar(f"vehicle_{vehicle_index}_used")
                    for vehicle_index in range(len(vehicles))
                }
                for vehicle_index in range(len(vehicles)):
                    vehicle_pattern_count = sum(
                        cost_variables[(vehicle_index * 2 + lane_side, pattern.index)]
                        for lane_side in (0, 1)
                        for pattern in patterns
                    )
                    cost_solver.Add(vehicle_pattern_count >= used_variables[vehicle_index])
                    for lane_side in (0, 1):
                        for pattern in patterns:
                            variable = cost_variables[
                                (vehicle_index * 2 + lane_side, pattern.index)
                            ]
                            cost_solver.Add(
                                variable <= variable.ub() * used_variables[vehicle_index]
                            )
                hint_variables = list(cost_variables.values())
                hint_values = [solution_counts[key] for key in cost_variables]
                for vehicle_index, used_variable in used_variables.items():
                    vehicle_used = any(
                        solution_counts[(vehicle_index * 2 + lane_side, pattern.index)] > 0
                        for lane_side in (0, 1)
                        for pattern in patterns
                    )
                    hint_variables.append(used_variable)
                    hint_values.append(1 if vehicle_used else 0)
                cost_solver.SetHint(hint_variables, hint_values)
                cost_refinement_hint_applied = True
                cost_objective = cost_solver.Objective()
                for index, variable in used_variables.items():
                    cost_objective.SetCoefficient(
                        variable,
                        int(round(float(cost_values.iloc[index]) * 100)) * 10 + 1,
                    )
                cost_objective.SetMinimization()
                cost_solver.SetTimeLimit(max(int(remaining_seconds * 1000), 1))
                cost_status = cost_solver.Solve()
                cost_refinement_status = _scip_status_name(cost_status)
                if cost_status in (
                    pywraplp.Solver.OPTIMAL,
                    pywraplp.Solver.FEASIBLE,
                ):
                    status = cost_status
                    status_name = cost_refinement_status
                    solution_counts = {
                        key: int(round(variable.solution_value()))
                        for key, variable in cost_variables.items()
                    }
    fulfillment_placed_upper_bound = (
        math.floor(float(fulfillment_best_bound) + 1e-7)
        if fulfillment_best_bound is not None and math.isfinite(float(fulfillment_best_bound))
        else None
    )
    metrics = {
        "elapsed_seconds": time.monotonic() - started,
        "pattern_count": len(patterns),
        "cargo_type_count": len(types),
        "solver_backend": "SCIP",
        "solver_status": status_name,
        "fulfillment_status": fulfillment_status_name,
        "fulfillment_proven_optimal": fulfillment_status == pywraplp.Solver.OPTIMAL,
        "fulfillment_best_bound": fulfillment_best_bound,
        "fulfillment_placed_upper_bound": fulfillment_placed_upper_bound,
        "proven_unplaced_count_lower_bound": (
            max(len(cargo_df) - fulfillment_placed_upper_bound, 0)
            if fulfillment_placed_upper_bound is not None
            else None
        ),
        "unproven_search_gap_count": (
            max(fulfillment_placed_upper_bound - placed_best, 0)
            if fulfillment_placed_upper_bound is not None
            and fulfillment_status != pywraplp.Solver.OPTIMAL
            else 0
        ),
        "fulfillment_objective": "placed_count",
        "fulfillment_time_limit_seconds": fulfillment_time_limit,
        "cost_refinement_reserved_seconds": cost_reserved_seconds,
        "cost_refinement_reserve_eligible": cost_reserved_seconds > 0,
        "lns_attempted": lns_audit["attempted"],
        "lns_status": lns_audit["status"],
        "lns_neighborhood_lane_count": lns_audit["neighborhood_lane_count"],
        "lns_placed_improvement": lns_audit["placed_improvement"],
        "lns_round_count": lns_audit["round_count"],
        "lns_rounds": lns_audit["rounds"],
        "cost_refinement_status": cost_refinement_status,
        "cost_refinement_hint_applied": cost_refinement_hint_applied,
        "cost_refinement_solver_rebuilt": cost_refinement_solver_rebuilt,
        "vehicle_drop_attempted": vehicle_drop_audit["attempted"],
        "vehicle_drop_status": vehicle_drop_audit["status"],
        "vehicle_drop_attempts": vehicle_drop_audit["attempts"],
        "vehicle_drop_vehicle_ids": vehicle_drop_audit["dropped_vehicle_ids"],
        "vehicle_drop_fixed_cost_improvement": vehicle_drop_audit["fixed_cost_improvement"],
        "solver_proven_optimal": (
            fulfillment_status == pywraplp.Solver.OPTIMAL
            and (not known_costs or cost_refinement_status in ("OPTIMAL", "not_attempted"))
        ),
        "time_limit_seconds": float(time_limit_seconds),
        "cost_objective_available": known_costs,
        "minimum_total_lane_length_cm": minimum_lane_length,
        "minimum_total_lane_length_proven": lower_bound["proven_minimum"],
        "available_total_lane_length_cm": available_lane_length,
        "lane_length_shortfall_cm": lane_length_shortfall,
        "full_load_lane_length_feasible": (
            lane_length_shortfall == 0 if lane_length_shortfall is not None else None
        ),
        "lower_bound_solver_status": lower_bound["status"],
    }
    if fulfillment_status not in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
        return {"status": "not_solved", "reason": status_name, "metrics": metrics}
    records = _result_records(solution_counts, patterns, ids_by_type, vehicles)
    placed_ids = {row["cargo_id"] for row in records}
    unplaced_ids = [
        cargo_id for cargo_id in cargo_df["cargo_id"].astype(str) if cargo_id not in placed_ids
    ]
    selected_vehicle_ids = sorted({row["vehicle_id"] for row in records})
    metrics.update(
        {
            "selected_vehicle_count": len(selected_vehicle_ids),
            "selected_vehicle_ids": selected_vehicle_ids,
            "classified_counts": classified["cargo_class"].value_counts().sort_index().to_dict(),
        }
    )
    if lane_length_shortfall is not None and lane_length_shortfall > 0:
        unplaced_reason = (
            "regular_lane_pattern_capacity_and_search_gap"
            if fulfillment_status != pywraplp.Solver.OPTIMAL
            else "regular_lane_pattern_lane_length_shortfall"
        )
    elif fulfillment_status != pywraplp.Solver.OPTIMAL:
        unplaced_reason = "regular_lane_pattern_search_not_proven"
    else:
        unplaced_reason = "regular_lane_pattern_capacity_exhausted"
    return {
        "status": "ok" if not unplaced_ids else "partial",
        "reason": "",
        "result": records,
        "unplaced": [
            {
                "cargo_id": cargo_id,
                "unplaced_reason": unplaced_reason,
            }
            for cargo_id in unplaced_ids
        ],
        "metrics": metrics,
    }
