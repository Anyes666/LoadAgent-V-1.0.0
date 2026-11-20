"""Historical batch replay and assignment-level human comparison."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

import pandas as pd

from .models import REPLAY_CONTRACT_VERSION
from .services import EnterpriseShadowService, _read_csv


def _human_metrics(
    human_plan_bytes: bytes,
    cargo: pd.DataFrame,
    vehicles: pd.DataFrame,
) -> tuple[dict[str, Any] | None, list[str]]:
    human, _ = _read_csv(human_plan_bytes, "human_plan.csv")
    required = {"cargo_id", "vehicle_id"}
    if not required.issubset(human.columns):
        return None, ["human_plan_missing_columns"]
    cargo_ids = human["cargo_id"].astype("string").str.strip()
    vehicle_ids = human["vehicle_id"].astype("string").str.strip()
    errors: list[str] = []
    if cargo_ids.isna().any() or (cargo_ids == "").any():
        errors.append("human_plan_cargo_id_missing")
    if vehicle_ids.isna().any() or (vehicle_ids == "").any():
        errors.append("human_plan_vehicle_id_missing")
    if cargo_ids.duplicated().any():
        errors.append("human_plan_cargo_id_duplicate")
    known_cargo = set(cargo["cargo_id"].astype(str))
    known_vehicles = set(vehicles["vehicle_id"].astype(str))
    unknown_cargo = sorted(set(cargo_ids.dropna().astype(str)) - known_cargo)
    unknown_vehicles = sorted(set(vehicle_ids.dropna().astype(str)) - known_vehicles)
    if unknown_cargo:
        errors.append("human_plan_unknown_cargo:" + ",".join(unknown_cargo))
    if unknown_vehicles:
        errors.append("human_plan_unknown_vehicle:" + ",".join(unknown_vehicles))
    if errors:
        return None, errors

    assigned_cargo = cargo[cargo["cargo_id"].astype(str).isin(set(cargo_ids))]
    used_vehicles = vehicles[vehicles["vehicle_id"].astype(str).isin(set(vehicle_ids))]
    used_volume = (
        assigned_cargo["length_cm"] * assigned_cargo["width_cm"] * assigned_cargo["height_cm"]
    ).sum()
    vehicle_volume = (
        used_vehicles["inner_length_cm"]
        * used_vehicles["inner_width_cm"]
        * used_vehicles["inner_height_cm"]
    ).sum()
    used_weight = pd.to_numeric(assigned_cargo["weight_kg"], errors="coerce").fillna(0).sum()
    vehicle_weight = pd.to_numeric(used_vehicles["max_weight_kg"], errors="coerce").fillna(0).sum()
    metrics = {
        "total_cargo_count": len(cargo),
        "placed_count": len(assigned_cargo),
        "unplaced_count": len(cargo) - len(assigned_cargo),
        "vehicle_count": len(used_vehicles),
        "volume_utilization": float(used_volume / vehicle_volume) if vehicle_volume else 0.0,
        "weight_utilization": float(used_weight / vehicle_weight) if vehicle_weight else 0.0,
        "hard_fail_count": None,
        "warning_count": None,
        "comparison_scope": "assignment_only_no_coordinate_safety_claim",
    }
    return metrics, []


def replay_report_csv(report: dict[str, Any]) -> bytes:
    buffer = io.StringIO(newline="")
    fields = (
        "metric",
        "loadagent",
        "human",
        "delta",
    )
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    ai = report["ai_metrics"]
    human = report.get("human_metrics") or {}
    comparison = report.get("comparison") or {}
    deltas = comparison.get("metric_deltas") or {}
    for metric in sorted(set(ai) | set(human)):
        writer.writerow(
            {
                "metric": metric,
                "loadagent": ai.get(metric),
                "human": human.get(metric),
                "delta": deltas.get(metric),
            }
        )
    return buffer.getvalue().encode("utf-8-sig")


def run_replay(
    service: EnterpriseShadowService,
    *,
    operator: str,
    cargo_bytes: bytes,
    vehicle_bytes: bytes,
    cargo_name: str,
    vehicle_name: str,
    human_plan_bytes: bytes | None = None,
    human_plan_name: str | None = None,
    assumptions_confirmed: bool = False,
) -> dict[str, Any]:
    plan = service.create_task_and_plan(
        operator=operator,
        cargo_bytes=cargo_bytes,
        vehicle_bytes=vehicle_bytes,
        cargo_name=cargo_name,
        vehicle_name=vehicle_name,
        source_type="REPLAY",
        reason="HISTORICAL_BATCH_REPLAY",
        assumptions_confirmed=assumptions_confirmed,
    )
    cargo_snapshot = service.repository.get_snapshot("cargo", plan["cargo_snapshot_id"])
    vehicle_snapshot = service.repository.get_snapshot("vehicle", plan["vehicle_snapshot_id"])
    cargo, _ = _read_csv(
        cargo_snapshot["normalized_blob"],
        cargo_snapshot["filename"],
    )
    vehicles, _ = _read_csv(
        vehicle_snapshot["normalized_blob"],
        vehicle_snapshot["filename"],
    )
    human_metrics = None
    human_errors: list[str] = []
    if human_plan_bytes is not None:
        human_metrics, human_errors = _human_metrics(human_plan_bytes, cargo, vehicles)
    ai_metrics = plan["metrics"]
    deltas: dict[str, float] = {}
    if human_metrics is not None:
        for key, value in ai_metrics.items():
            human_value = human_metrics.get(key)
            if isinstance(value, (int, float)) and isinstance(human_value, (int, float)):
                deltas[key] = value - human_value
    comparison = (
        {
            "scope": "assignment_only_no_coordinate_safety_claim",
            "metric_deltas": deltas,
        }
        if human_metrics is not None
        else None
    )
    report = {
        "contract_version": REPLAY_CONTRACT_VERSION,
        "task_id": plan["task_id"],
        "plan_version_no": plan["version_no"],
        "ai_metrics": ai_metrics,
        "human_metrics": human_metrics,
        "human_plan_errors": human_errors,
        "comparison": comparison,
        "release_gate": plan["envelope"]["release_gate"],
    }
    replay_id = service.repository.add_replay_run(
        task_id=plan["task_id"],
        plan_version_no=plan["version_no"],
        operator=operator,
        human_plan_filename=human_plan_name,
        human_plan_bytes=human_plan_bytes,
        ai_metrics=ai_metrics,
        human_metrics=human_metrics,
        comparison=comparison,
        report=report,
    )
    report["replay_id"] = replay_id
    report["json_bytes"] = json.dumps(
        report,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        default=str,
    ).encode("utf-8")
    report["csv_bytes"] = replay_report_csv(report)
    return report
