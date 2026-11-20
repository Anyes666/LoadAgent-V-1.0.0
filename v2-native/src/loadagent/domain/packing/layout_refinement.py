"""One bounded geometric candidate for NEW, unreleased single-stop layouts.

X=0 is the rear door. Rigid translation only relocates slack; it does not
increase capacity or prove axle loads, load securing, or equipment reachability.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from typing import Iterable

import pandas as pd

from src.loadagent.domain.packing.loading_sequence import assign_physical_load_sequence
from src.loadagent.domain.rules.rule_engine import run_all_checks

POLICY = "single_stop_front_alignment_v1"
BALANCE_POLICY = "single_stop_longitudinal_balance_v1"
BALANCE_BOTH_POLICY = "single_stop_horizontal_balance_v1"
_RULE_IDS = {f"R{i:03}" for i in range(1, 15)}
_EPS = 1e-6


def _fingerprint(frame: pd.DataFrame) -> str:
    rows = frame.sort_values(["vehicle_id", "cargo_id"]).to_dict("records")
    return hashlib.sha256(
        json.dumps(rows, sort_keys=True, ensure_ascii=False, allow_nan=False, default=str).encode(
            "utf-8"
        )
    ).hexdigest()


def _validated(checks: list[dict]) -> bool:
    return (
        len(checks) == 14
        and {r.get("rule_id") for r in checks} == _RULE_IDS
        and all(r.get("status") in {"pass", "info", "report_only"} for r in checks)
    )


def _no_new_reporting(original: list[dict], candidate: list[dict]) -> bool:
    by_id = {r["rule_id"]: r for r in original}
    return all(
        r.get("status") == "pass"
        or (
            r.get("status") == by_id[r["rule_id"]].get("status")
            and r.get("violations") == by_id[r["rule_id"]].get("violations")
        )
        for r in candidate
    )


def _marked_fixed(row: dict) -> bool:
    return any(
        str(row.get(k, "")).lower() in {"true", "1", "yes"}
        for k in ("fixed", "locked", "loaded", "released")
    ) or str(row.get("state", "")).upper() in {
        "RELEASED",
        "EXECUTING",
        "LOADING",
        "LOADED",
        "DEPARTED",
    }


def refine_unreleased_layout(
    cargo_df: pd.DataFrame,
    vehicle_df: pd.DataFrame,
    placements: pd.DataFrame,
    *,
    plan_phase: str = "UNRELEASED",
    fixed_cargo_ids: Iterable[str] = (),
    front_clearance_cm: float = 0.0,
    heavy_threshold: float = 200.0,
    policy: str = POLICY,
    original_checks: list[dict] | None = None,
) -> tuple[pd.DataFrame, list[dict], dict]:
    """Return a copy, complete checks and audit; rejected candidates never leak.

    Generates at most ONE candidate, then rebuilds support-aware load sequence
    and checks all R001-R014. Any warning/review/failure or new reporting risk retains the original.
    A fixed piece locks its whole vehicle; multi-stop groups are not shifted.
    The caller may only use this on newly computed plans, not saved operations.
    """
    original = placements.copy(deep=True)
    audit = {
        "policy": policy,
        "status": "skipped",
        "plan_phase": plan_phase,
        "production_release_allowed": False,
        "capacity_gain": 0,
        "candidate_count": 0,
        "vehicles": [],
        "translations": [],
    }
    checks: list[dict] = []

    def retain(status, reason):
        audit.update(status=status, reason=reason)
        return original, checks, audit

    balance = policy in {BALANCE_POLICY, BALANCE_BOTH_POLICY}
    if policy not in {POLICY, BALANCE_POLICY, BALANCE_BOTH_POLICY}:
        return retain("rejected", "unknown_refinement_policy")
    if plan_phase != "UNRELEASED":
        return retain("skipped", "plan_not_unreleased")
    if (
        isinstance(front_clearance_cm, bool)
        or not isinstance(front_clearance_cm, (int, float))
        or not math.isfinite(front_clearance_cm)
        or front_clearance_cm < 0
    ):
        return retain("rejected", "invalid_front_clearance")
    if original.empty:
        return retain("skipped", "empty_layout")
    try:
        if balance:
            checks = original_checks if original_checks is not None else run_all_checks(
                cargo_df, vehicle_df, original, heavy_threshold=heavy_threshold
            )
            if len(checks) != len(_RULE_IDS) or {r.get("rule_id") for r in checks} != _RULE_IDS:
                return retain("skipped", "original_rule_coverage")
            if any(r.get("status") in {"fail", "manual_review"} for r in checks):
                return retain("skipped", "original_rule_risk")
            if next(r for r in checks if r["rule_id"] == "R008")["status"] != "warn":
                return retain("skipped", "no_center_of_gravity_warning")
        required = {"vehicle_id", "cargo_id", "x", "y", "z", "dim_x", "dim_y", "dim_z", "load_seq"}
        if not required.issubset(original.columns):
            return retain("rejected", "missing_geometry_columns")
        numeric = original[["x", "y", "z", "dim_x", "dim_y", "dim_z"]].astype(float)
        if not all(math.isfinite(value) for value in numeric.to_numpy().flat):
            return retain("rejected", "nonfinite_geometry")
        if (
            cargo_df.cargo_id.astype(str).duplicated().any()
            or vehicle_df.vehicle_id.astype(str).duplicated().any()
        ):
            return retain("rejected", "duplicate_input_identity")
        fixed = {str(cid) for cid in fixed_cargo_ids}
        fixed.update(str(r["cargo_id"]) for r in cargo_df.to_dict("records") if _marked_fixed(r))
        fixed.update(str(r["cargo_id"]) for r in original.to_dict("records") if _marked_fixed(r))
        cargo_by_id = cargo_df.assign(cargo_id=cargo_df.cargo_id.astype(str)).set_index(
            "cargo_id", drop=False
        )
        vehicle_by_id = vehicle_df.assign(vehicle_id=vehicle_df.vehicle_id.astype(str)).set_index(
            "vehicle_id", drop=False
        )
        candidate = original.copy(deep=True)
        for vid, group in original.groupby("vehicle_id", sort=True):
            info = {"vehicle_id": str(vid)}
            audit["vehicles"].append(info)
            if set(group.cargo_id.astype(str)) & fixed:
                info["reason"] = "fixed_cargo_on_vehicle"
                continue
            if str(vid) not in vehicle_by_id.index or not set(group.cargo_id.astype(str)).issubset(
                cargo_by_id.index
            ):
                return retain("rejected", "unknown_identity")
            stops = pd.to_numeric(
                cargo_by_id.loc[group.cargo_id.astype(str), "unload_seq"], errors="coerce"
            )
            if stops.isna().any() or stops.nunique() != 1 or (stops <= 0).any():
                info["reason"] = "multiple_or_unknown_unload_stops"
                continue
            vehicle = vehicle_by_id.loc[str(vid)]
            length = float(vehicle.inner_length_cm)
            raw_clearance = vehicle.get("front_clearance_cm", front_clearance_cm)
            if isinstance(raw_clearance, bool) or str(raw_clearance) in {"True", "False"}:
                return retain("rejected", "invalid_vehicle_geometry_or_clearance")
            clearance = float(raw_clearance)
            if (
                not math.isfinite(length)
                or length <= 0
                or not math.isfinite(clearance)
                or clearance < 0
                or clearance >= length
            ):
                return retain("rejected", "invalid_vehicle_geometry_or_clearance")
            left = group.x.astype(float)
            right = left + group.dim_x.astype(float)
            gap = length - float(right.max())
            shift = gap - clearance
            balance_evidence = {}
            lateral_shift = 0.0
            if balance:
                weights = cargo_by_id.loc[group.cargo_id.astype(str), "weight_kg"].astype(float).to_numpy()
                if not all(math.isfinite(weight) and weight > 0 for weight in weights):
                    return retain("rejected", "invalid_cargo_weight")
                centers = (left + group.dim_x.astype(float) / 2).to_numpy()
                before = float((centers * weights).sum() / weights.sum())
                shift = (0.0 if .30 * length <= before <= .70 * length else
                         round(max(-float(left.min()), min(shift, length/2-before)), 6))
                balance_evidence = {"longitudinal_cg_before_cm": before,
                                    "longitudinal_cg_after_cm": before + shift}
                if policy == BALANCE_BOTH_POLICY:
                    width = float(vehicle.inner_width_cm)
                    y = group.y.astype(float)
                    right_y = y + group.dim_y.astype(float)
                    cg_y = float(((y+right_y).to_numpy()/2*weights).sum()/weights.sum())
                    if not .20 * width <= cg_y <= .80 * width:
                        lateral_shift = round(max(-float(y.min()),min(width-float(right_y.max()),width/2-cg_y)),6)
                    balance_evidence.update(delta_y_cm=lateral_shift,lateral_cg_before_cm=cg_y,
                                            lateral_cg_after_cm=cg_y+lateral_shift)
            if (abs(shift) <= _EPS and abs(lateral_shift) <= _EPS) or (not balance and shift < 0):
                info["reason"] = "no_alignment_available" if balance else "no_forward_alignment_available"
                continue
            candidate.loc[group.index, "x"] = (left + shift).round(6) if balance else left + shift
            if lateral_shift:
                candidate.loc[group.index,"y"] = (group.y.astype(float) + lateral_shift).round(6)
            info["reason"] = "candidate_generated"
            audit["translations"].append(
                {
                    "vehicle_id": str(vid),
                    "delta_x_cm": shift,
                    "front_gap_before_cm": gap,
                    "front_gap_after_cm": gap - shift if balance else clearance,
                    **balance_evidence,
                }
            )
        if not audit["translations"]:
            return retain("skipped", "no_eligible_vehicle")
        if not balance:
            checks = run_all_checks(cargo_df, vehicle_df, original, heavy_threshold=heavy_threshold)
            if not _validated(checks):
                return retain("skipped", "original_rule_risk")
        audit["original_sha256"] = _fingerprint(original)
        audit["candidate_count"] = 1
        shifted_ids = {row["vehicle_id"] for row in audit["translations"]}
        shifted_rows = candidate[candidate.vehicle_id.astype(str).isin(shifted_ids)]
        resequenced = assign_physical_load_sequence(shifted_rows)
        candidate.loc[resequenced.index, "load_seq"] = resequenced["load_seq"]
        candidate_checks = run_all_checks(
            cargo_df, vehicle_df, candidate, heavy_threshold=heavy_threshold
        )
        audit["candidate_post_check"] = deepcopy(candidate_checks)
        if balance:
            original_cg = next(r for r in checks if r["rule_id"] == "R008")
            candidate_cg = next(r for r in candidate_checks if r["rule_id"] == "R008")
            lateral = [v for v in original_cg["violations"] if v.get("axis") == "Y"]
            remaining = candidate_cg["violations"]
            eligible = (
                len(candidate_checks) == len(_RULE_IDS)
                and {r.get("rule_id") for r in candidate_checks} == _RULE_IDS
                and (candidate_cg["status"] == "pass" or (
                    candidate_cg["status"] == "warn" and remaining
                    and all(v.get("axis") == "Y" and v in lateral for v in remaining)
                ))
                and not any(r.get("status") in {"fail", "manual_review"} for r in candidate_checks)
                and _no_new_reporting(checks, [r for r in candidate_checks if r["rule_id"] != "R008"])
            )
        else:
            eligible = _validated(candidate_checks) and _no_new_reporting(checks, candidate_checks)
        if not eligible:
            return retain("rejected", "candidate_rule_risk")
        audit.update(
            status="accepted",
            reason=("horizontal_center_of_gravity_corrected" if policy == BALANCE_BOTH_POLICY else
                    "longitudinal_center_of_gravity_corrected" if balance else "front_slack_relocated_only"),
            refined_sha256=_fingerprint(candidate),
        )
        return candidate, candidate_checks, audit
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        audit["exception_type"] = type(exc).__name__
        return retain("rejected", "invalid_refinement_input")
    except Exception as exc:
        # The original validated plan remains authoritative; exception is audited.
        audit["exception_type"] = type(exc).__name__
        return retain("rejected", "refinement_check_failed")
