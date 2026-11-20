"""Deterministic post-check for operator-added simulation cargo."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Sequence

import pandas as pd

from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.domain.rules.rule_engine import run_all_checks


MANUAL_ADJUSTMENT_VERSION = "warehouse-manual-adjustment-v1"


def _order_for_cargo(orders: Mapping[str, Mapping[str, Any]], cargo_id: str):
    return next(
        (
            orders[order_id]
            for order_id in sorted(orders, key=len, reverse=True)
            if cargo_id.startswith(f"{order_id}-")
        ),
        None,
    )


def _cargo_record(order: Mapping[str, Any], row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "cargo_id": str(row["cargo_id"]),
        "length_cm": float(row["dim_x_cm"]),
        "width_cm": float(row["dim_y_cm"]),
        "height_cm": float(row["dim_z_cm"]),
        "weight_kg": float(order.get("unit_weight_kg") or 0.0),
        "fragile": order.get("fragile", False),
        "can_rotate": order.get("can_rotate", "yes"),
        "can_stack": order.get("can_stack", "yes"),
        "load_bearing_status": order.get("load_bearing_status", "unknown"),
        "support_status": order.get("support_status", "unknown"),
        "unload_seq": order.get("unload_seq", 1),
        "category": order.get("category", "普通货物"),
    }


def validate_manual_adjustment(
    *,
    orders: Mapping[str, Mapping[str, Any]],
    vehicle_rows: Sequence[Mapping[str, Any]],
    actual_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Run the same deterministic rule registry over actual placement facts."""
    cargo_records = []
    result_records = []
    for row in actual_rows:
        cargo_id = str(row.get("cargo_id") or "")
        order = _order_for_cargo(orders, cargo_id)
        if order is None:
            body = {
                "contract_version": MANUAL_ADJUSTMENT_VERSION,
                "status": "INVALID_INPUT",
                "reason_code": "CARGO_ORDER_NOT_FOUND",
                "cargo_id": cargo_id,
            }
            return {**body, "report_sha256": canonical_sha256(body)}
        cargo_records.append(_cargo_record(order, row))
        placement = row.get("placement") or {}
        result_records.append(
            {
                "cargo_id": cargo_id,
                "vehicle_id": str(row["vehicle_id"]),
                "x": float(placement["x_cm"]),
                "y": float(placement["y_cm"]),
                "z": float(placement["z_cm"]),
                "dim_x": float(row["dim_x_cm"]),
                "dim_y": float(row["dim_y_cm"]),
                "dim_z": float(row["dim_z_cm"]),
                "orientation": placement.get("orientation", 0),
                "load_seq": int(row.get("load_seq") or len(result_records) + 1),
            }
        )
    checks = run_all_checks(
        pd.DataFrame(cargo_records),
        pd.DataFrame([deepcopy(dict(row)) for row in vehicle_rows]),
        pd.DataFrame(result_records),
    )
    hard_failures = [deepcopy(row) for row in checks if row.get("status") == "fail"]
    body = {
        "contract_version": MANUAL_ADJUSTMENT_VERSION,
        "status": "BLOCKED" if hard_failures else "PASS_WITH_REVIEW",
        "hard_failure_count": len(hard_failures),
        "manual_review_count": sum(row.get("status") == "manual_review" for row in checks),
        "warning_count": sum(
            row.get("status") in {"warn", "info", "report_only"} for row in checks
        ),
        "checks": deepcopy(checks),
    }
    return {**body, "report_sha256": canonical_sha256(body)}


__all__ = ["MANUAL_ADJUSTMENT_VERSION", "validate_manual_adjustment"]
