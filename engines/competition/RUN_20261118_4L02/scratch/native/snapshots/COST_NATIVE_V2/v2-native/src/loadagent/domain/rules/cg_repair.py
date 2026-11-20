"""Bounded R008 repair with explicit inputs and an authoritative verifier."""

from copy import deepcopy
from dataclasses import dataclass
import math
from typing import Callable, Mapping, Sequence

import pandas as pd

from src.loadagent.domain.packing.input_validation import validate_planner_inputs
from .rule_engine import ORIENT_MAP, _get_placed_dims, _get_result_dims, audit_rule_results


@dataclass(frozen=True)
class CGRepairResult:
    placements: list[dict]
    checks: list[dict]
    translations_cm: list[dict]


def _only_r008_warning(checks):
    if not all(isinstance(c, Mapping) and c.get("status") in
               {"pass", "fail", "manual_review", "warn", "info", "report_only"} for c in checks):
        return False
    blocking = [c for c in checks if c.get("status") in {"fail", "manual_review", "warn"}]
    return (len(blocking) == 1 and blocking[0].get("rule_id") == "R008"
            and blocking[0].get("status") == "warn")


def repair_r008(
    *,
    placements: Sequence[Mapping],
    cargo: Sequence[Mapping],
    vehicles: Sequence[Mapping],
    rules: Sequence[str],
    initial_checks: Sequence[Mapping],
    verify_layout: Callable,
    rule_parameters: Mapping | None = None,
) -> CGRepairResult | None:
    """Try the existing per-vehicle rigid XY translation, without moving inputs.

    ``cargo`` is expanded HU/cargo data in centimetres/kilograms, not aggregate
    orders. ``verify_layout`` has run_all_checks' DataFrame interface and must
    deterministically check all supplied rules without changing caller state.
    Both original and translated layouts are verified; the supplied original
    report must identify R008 as its sole warning/review/failure. Full R001-R014
    coverage is mandatory. No database, configuration, clock or search is used.
    """
    try:
        return _repair(
            deepcopy(list(placements)), deepcopy(list(cargo)), deepcopy(list(vehicles)),
            list(rules), deepcopy(list(initial_checks)), verify_layout,
            deepcopy(dict(rule_parameters or {})),
        )
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None


def _repair(records, cargo_rows, vehicle_rows, rules, initial_checks, verifier, parameters):
    expected = {f"R{i:03}" for i in range(1, 15)}
    if not records or set(rules) != expected or len(rules) != len(expected):
        return None
    if not _only_r008_warning(initial_checks):
        return None
    cargo_df, vehicle_df = pd.DataFrame(cargo_rows), pd.DataFrame(vehicle_rows)
    if validate_planner_inputs(cargo_df, vehicle_df):
        return None
    cargo_by_id = {str(c["cargo_id"]): c for c in cargo_rows}
    vehicle_by_id = {str(v["vehicle_id"]): v for v in vehicle_rows}
    if len({str(r["cargo_id"]) for r in records}) != len(records):
        return None
    # Translation cannot correct identity, orientation or dimensions. Reject
    # malformed metadata even when a verifier would fall back to orientation 0.
    for row in records:
        cid, vid = str(row["cargo_id"]), str(row["vehicle_id"])
        if cid not in cargo_by_id or vid not in vehicle_by_id:
            return None
        item = cargo_by_id[cid]
        orientation = row.get("orientation", 0)
        token = str(orientation).strip().lower()
        if token not in ORIENT_MAP and token not in {"0", "1", "2", "3", "4", "5"}:
            return None
        dims = _get_result_dims(row, item)
        nominal = _get_placed_dims(item, orientation)
        if any(not math.isfinite(float(row[k])) for k in ("x", "y", "z")):
            return None
        if any(not math.isfinite(float(dims[k])) or float(dims[k]) <= 0 or
               not math.isclose(float(dims[k]), float(nominal[k]), abs_tol=1e-6, rel_tol=1e-9)
               for k in ("dim_x", "dim_y", "dim_z")):
            return None

    def verify(rows):
        try:
            checks = verifier(pd.DataFrame(deepcopy(cargo_rows)), pd.DataFrame(deepcopy(vehicle_rows)),
                              pd.DataFrame(deepcopy(rows)), enabled=list(rules), **deepcopy(parameters))
            if not audit_rule_results(checks, expected_ids=rules)["complete"]:
                return None
            return deepcopy(checks)
        except Exception:
            # No proof is available from this verifier invocation.
            return None

    original_checks = verify(records)
    if original_checks is None or any(c["status"] in {"fail", "manual_review"} or
            (c["status"] == "warn" and c["rule_id"] != "R008") or
            (c["rule_id"] == "R010" and c.get("violations")) for c in original_checks):
        return None
    x_range = parameters.get("cg_x_range", (0.3, 0.7))
    y_range = parameters.get("cg_y_range", (0.2, 0.8))
    for bounds in (x_range, y_range):
        if len(bounds) != 2 or not all(math.isfinite(float(n)) for n in bounds) or not 0 <= bounds[0] <= bounds[1] <= 1:
            return None
    translated = deepcopy(records)
    translations = []
    for vehicle_id in sorted({str(row["vehicle_id"]) for row in records}):
        vehicle = vehicle_by_id[vehicle_id]
        group = [row for row in translated if str(row["vehicle_id"]) == vehicle_id]
        total_weight = weighted_x = weighted_y = 0.0
        min_x = min_y = float("inf")
        max_x = max_y = float("-inf")
        for row in group:
            item = cargo_by_id[str(row["cargo_id"])]
            dim_x = float(row.get("dim_x") or item["length_cm"])
            dim_y = float(row.get("dim_y") or item["width_cm"])
            weight = float(item["weight_kg"])
            x, y = float(row.get("x") or 0.0), float(row.get("y") or 0.0)
            total_weight += weight
            weighted_x += weight * (x + dim_x / 2.0)
            weighted_y += weight * (y + dim_y / 2.0)
            min_x, max_x = min(min_x, x), max(max_x, x + dim_x)
            min_y, max_y = min(min_y, y), max(max_y, y + dim_y)
        if total_weight <= 0.0:
            return None
        length, width = float(vehicle["inner_length_cm"]), float(vehicle["inner_width_cm"])
        cg_x, cg_y = weighted_x / total_weight, weighted_y / total_weight
        delta_x = min(max(cg_x, length * x_range[0]), length * x_range[1]) - cg_x
        delta_y = min(max(cg_y, width * y_range[0]), width * y_range[1]) - cg_y
        if not (-min_x <= delta_x <= length - max_x and -min_y <= delta_y <= width - max_y):
            return None
        # Retain the existing adapter's all-or-nothing multi-vehicle behaviour.
        if abs(delta_x) < 1e-9 and abs(delta_y) < 1e-9:
            return None
        for row in group:
            row["x"] = float(row.get("x") or 0.0) + delta_x
            row["y"] = float(row.get("y") or 0.0) + delta_y
        translations.append({"vehicle_id": vehicle_id, "delta_x_cm": round(delta_x, 6),
                             "delta_y_cm": round(delta_y, 6)})
    checks = verify(translated)
    if checks is None or any(c["status"] in {"fail", "manual_review", "warn"} or
            (c["rule_id"] == "R010" and c.get("violations")) for c in checks):
        return None
    return CGRepairResult(translated, checks, translations)
