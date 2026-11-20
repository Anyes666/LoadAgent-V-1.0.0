"""Bounded append-only tail geometry advice. NEVER changes a released task.

The supported experiment is one pending rectangular piece on rear floor slack,
with the entire existing plan retained (stricter than merely locking loaded and
active pieces). It is not a general fixed-obstacle repacker or equipment planner.
"""

from __future__ import annotations

from copy import deepcopy
import math

import pandas as pd

from src.loadagent.application.simulation.state_codec import export_session_state
from src.loadagent.domain.rules.rule_engine import run_all_checks
from src.loadagent.infrastructure.persistence.calendar_history import fingerprint

VERSION = "calendar-fixed-tail-shadow-v1"


def _cargo_rows(orders):
    rows = []
    for order in orders:
        for cid in order.get("cargo_ids") or [
            f"{order['order_id']}-{i}" for i in range(1, int(order["quantity"]) + 1)
        ]:
            rows.append(
                {
                    "cargo_id": cid,
                    "length_cm": float(order["unit_length_m"]) * 100,
                    "width_cm": float(order["unit_width_m"]) * 100,
                    "height_cm": float(order["unit_height_m"]) * 100,
                    "weight_kg": float(order["unit_weight_kg"]),
                    "unload_seq": order.get("unload_seq", 1),
                    "fragile": "yes" if order.get("fragile") else "no",
                    "can_rotate": "yes" if order.get("can_rotate", True) else "no",
                    "can_stack": "yes" if order.get("can_stack", True) else "no",
                    **{
                        key: order.get(key, "")
                        for key in (
                            "category",
                            "shape",
                            "hazardous_status",
                            "packaging_status",
                            "load_bearing_status",
                            "support_status",
                        )
                    },
                }
            )
    return pd.DataFrame(rows)


def _checked(checks):
    return (
        len(checks) == 14
        and {c.get("rule_id") for c in checks} == {f"R{i:03}" for i in range(1, 15)}
        and all(c.get("status") in {"pass", "info", "report_only"} for c in checks)
    )


def evaluate_tail_shadow(session, operations, lane, now):
    """Use only causal session pending pool and existing LOADING operation facts."""
    result = {
        "contract_version": VERSION,
        "observed_at": now.isoformat(),
        "source_operation_revision": operations["revision"],
        "source_sha256": fingerprint(
            {"session": export_session_state(session), "operations": operations}
        ),
        "status": "NO_LOADING_VEHICLE",
        "vehicles": [],
        "can_writeback": False,
        "production_release_allowed": False,
        "economic_release_allowed": False,
        "equipment_reachability_status": "UNVERIFIED",
        "search_scope": "ONE_RECTANGULAR_PENDING_PIECE_ON_REAR_FLOOR_KEEP_ENTIRE_PLAN",
    }
    pending = session.engine._priority_sort(
        session.pool.pending(session.day, session.hour), session.day, session.hour
    )
    for vehicle in operations["vehicles"]:
        if vehicle["lane"] != lane or vehicle["state"] != "LOADING":
            continue
        entry = {
            "vehicle_id": vehicle["vehicle_id"],
            "status": "BLOCKED",
            "reason": None,
            "candidate_count": 0,
            "candidate": None,
            "loaded_cargo_ids": deepcopy(vehicle["loaded_cargo_ids"]),
            "active_cargo_id": (vehicle.get("active_load") or {}).get("cargo_id"),
            "retained_plan_cargo_ids": deepcopy(vehicle["cargo_ids"]),
        }
        result["vehicles"].append(entry)
        dispatch = next(
            (
                d
                for d in session.dispatches
                if vehicle["plan_key"].startswith(f"{lane}/{d['dispatch_id']}/")
            ),
            None,
        )
        if dispatch is None:
            entry["reason"] = "saved_plan_not_found"
            continue
        source_id = vehicle["plan_key"][len(f"{lane}/{dispatch['dispatch_id']}/") :]
        original = [
            deepcopy(r)
            for r in dispatch["deep_check"]["result_records"]
            if r["vehicle_id"] == source_id
        ]
        known = {f"{lane}/{r['cargo_id']}" for r in original}
        fixed = set(vehicle["loaded_cargo_ids"])
        if entry["active_cargo_id"]:
            fixed.add(entry["active_cargo_id"])
        entry["fixed_execution_cargo_ids"] = sorted(fixed)
        if (
            not original
            or known != set(vehicle["cargo_ids"])
            or len(known) != len(original)
            or not fixed.issubset(known)
        ):
            entry["reason"] = "execution_plan_identity_mismatch"
            continue
        template = next(
            (v for v in session.engine.fleet if v["vehicle_type_id"] == vehicle["vehicle_type_id"]),
            None,
        )
        if template is None:
            entry["reason"] = "vehicle_geometry_unknown"
            continue
        vehicle_df = pd.DataFrame([{**template, "vehicle_id": source_id}])
        base_cargo = _cargo_rows(dispatch["orders_snapshot"])
        base_df = pd.DataFrame(original)
        base_checks = run_all_checks(base_cargo, vehicle_df, base_df)
        if not _checked(base_checks):
            entry["reason"] = "existing_plan_rule_risk"
            continue
        rear_slack = min(float(r["x"]) for r in original)
        entry["rear_floor_band_cm"] = rear_slack
        if rear_slack <= 1e-6:
            entry["status"], entry["reason"] = "NO_CANDIDATE", "no_full_width_rear_floor_band"
            continue
        if not pending:
            entry["status"], entry["reason"] = "NO_CANDIDATE", "no_current_pending_cargo"
            continue
        rejected = []
        for order in pending[:4]:
            if order.get("shape") != "rectangular":
                rejected.append(
                    {"order_id": order["order_id"], "reason": "not_confirmed_rectangular"}
                )
                continue
            cid = next(iter(order.get("cargo_ids") or [f"{order['order_id']}-1"]), None)
            if not cid or f"{lane}/{cid}" in known:
                continue
            unit = deepcopy(order)
            unit.update(quantity=1, cargo_ids=[cid])
            dims = [
                float(order[k]) * 100 for k in ("unit_length_m", "unit_width_m", "unit_height_m")
            ]
            if not all(math.isfinite(v) and v > 0 for v in dims):
                rejected.append({"cargo_id": cid, "reason": "geometry_unknown"})
                continue
            dx, dy, dz = dims
            if (
                dx > rear_slack + 1e-6
                or dy > template["inner_width_cm"]
                or dz > template["inner_height_cm"]
            ):
                rejected.append({"cargo_id": cid, "reason": "no_rear_floor_fit"})
                continue
            for y in sorted({0.0, float(template["inner_width_cm"]) - dy}):
                entry["candidate_count"] += 1
                row = {
                    "vehicle_id": source_id,
                    "cargo_id": cid,
                    "x": 0.0,
                    "y": y,
                    "z": 0.0,
                    "dim_x": dx,
                    "dim_y": dy,
                    "dim_z": dz,
                    "orientation": 0,
                    "load_seq": max(int(r["load_seq"]) for r in original) + 1,
                }
                trial = original + [row]
                checks = run_all_checks(
                    pd.concat([base_cargo, _cargo_rows([unit])], ignore_index=True),
                    vehicle_df,
                    pd.DataFrame(trial),
                )
                if not _checked(checks):
                    rejected.append(
                        {
                            "cargo_id": cid,
                            "reason": "candidate_rule_risk",
                            "rules": [
                                r
                                for r in checks
                                if r["status"] not in {"pass", "info", "report_only"}
                            ],
                        }
                    )
                    continue
                # Exact prefix equality proves loaded/active/all already released rows
                # retain coordinates, orientation, dimensions and sequence numbers.
                if trial[:-1] != original:
                    raise ValueError("tail_shadow_fixed_prefix_changed")
                entry.update(
                    status="GEOMETRY_CANDIDATE_SHADOW_ONLY",
                    reason="equipment_and_execution_unverified",
                    candidate={
                        "added_cargo_id": f"{lane}/{cid}",
                        "added_volume_m3": dx * dy * dz / 1e6,
                        "result_records": trial,
                        "post_check": checks,
                        "original_records_sha256": fingerprint(original),
                        "candidate_records_sha256": fingerprint(trial),
                    },
                )
                break
            if entry["candidate"]:
                break
        entry["rejections"] = rejected
        if not entry["candidate"]:
            entry.update(status="NO_CANDIDATE", reason="no_valid_bounded_append_candidate")
    if result["vehicles"]:
        result["status"] = "SHADOW_OBSERVED"
    return result
