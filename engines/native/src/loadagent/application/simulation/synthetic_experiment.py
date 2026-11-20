"""Deterministic event-policy experiments over the frozen synthetic fixture."""

from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime
from typing import Any, Mapping

from src.loadagent.domain.density_classification import classify_order_density
from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.domain.warehouse_events import schedule_warehouse_events


EXPERIMENT_VERSION = "warehouse-event-policy-experiment-v1"
DIMENSION_SCENARIOS = ("LOW", "NOMINAL", "HIGH")


def apply_dimension_scenario(order: Mapping[str, Any], scenario: str) -> dict[str, Any]:
    name = str(scenario).upper()
    if name not in DIMENSION_SCENARIOS:
        raise ValueError("dimension_scenario_invalid")
    row = deepcopy(dict(order))
    estimate = dict(row.get("dimension_estimate") or {})
    values = estimate.get(f"{name.lower()}_cm")
    if not values:
        raise ValueError("dimension_scenario_values_required")
    row["unit_length_m"] = float(values[0]) / 100.0
    row["unit_width_m"] = float(values[1]) / 100.0
    row["unit_height_m"] = float(values[2]) / 100.0
    row["unit_volume_m3"] = round(
        row["unit_length_m"] * row["unit_width_m"] * row["unit_height_m"],
        6,
    )
    row["dimension_scenario"] = name
    row["density_classification"] = classify_order_density(row).to_dict()
    return row


def run_synthetic_event_policy_experiment(
    fixture: Mapping[str, Any],
    *,
    dimension_scenario: str = "NOMINAL",
) -> dict[str, Any]:
    """Compare immediate arrival handling with end-of-batch accumulation."""
    scenario = str(dimension_scenario).upper()
    orders = [apply_dimension_scenario(row, scenario) for row in fixture["orders"]]
    batches = {str(row["batch_id"]): dict(row) for row in fixture["batches"]}
    scheduled = schedule_warehouse_events(fixture["events"])
    ready_at: dict[str, datetime] = {}
    event_type_counts: Counter[str] = Counter()
    for row in scheduled:
        event = row["event"]
        event_type_counts[event["event_type"]] += 1
        if event["event_type"] == "CARGO_READY":
            ready_at[str(event["payload"]["order_id"])] = datetime.fromisoformat(
                str(event["simulated_at"])
            )
    batch_ready: dict[str, list[datetime]] = defaultdict(list)
    for order in orders:
        batch_ready[str(order["batch_id"])].append(ready_at[str(order["order_id"])])

    rows = []
    for order in orders:
        arrived = ready_at[str(order["order_id"])]
        batch_end = max(batch_ready[str(order["batch_id"])])
        rows.append(
            {
                "order_id": str(order["order_id"]),
                "batch_id": str(order["batch_id"]),
                "dataset_split": str(order["dataset_split"]),
                "density_label": str(order["density_classification"]["label"]),
                "arrival_driven_wait_minutes": 0,
                "accumulation_wait_minutes": int((batch_end - arrived).total_seconds() // 60),
            }
        )

    split_metrics = {}
    for split in ("PILOT", "DEVELOPMENT", "VALIDATION", "HOLDOUT"):
        selected = [row for row in rows if row["dataset_split"] == split]
        waits = sorted(row["accumulation_wait_minutes"] for row in selected)
        split_metrics[split] = {
            "order_count": len(selected),
            "arrival_driven_total_wait_minutes": 0,
            "accumulation_total_wait_minutes": sum(waits),
            "accumulation_p95_wait_minutes": (
                waits[min(len(waits) - 1, int(len(waits) * 0.95))] if waits else 0
            ),
        }
    body = {
        "contract_version": EXPERIMENT_VERSION,
        "evidence_label": "NON_ENTERPRISE_FIXTURE",
        "experiment_scope": "EVENT_POLICY_ONLY_NOT_3D_FEASIBILITY",
        "dimension_scenario": scenario,
        "source_manifest_sha256": fixture["manifest"]["manifest_sha256"],
        "batch_count": len(batches),
        "order_count": len(orders),
        "scheduled_event_count": len(scheduled),
        "event_type_counts": dict(sorted(event_type_counts.items())),
        "density_counts": dict(
            sorted(Counter(row["density_classification"]["label"] for row in orders).items())
        ),
        "split_metrics": split_metrics,
        "rows_sha256": canonical_sha256(rows),
        "enterprise_benefit_claim_allowed": False,
        "production_release_allowed": False,
    }
    return {**body, "report_sha256": canonical_sha256(body)}


def run_dimension_sensitivity(fixture: Mapping[str, Any]) -> dict[str, Any]:
    reports = [
        run_synthetic_event_policy_experiment(fixture, dimension_scenario=scenario)
        for scenario in DIMENSION_SCENARIOS
    ]
    body = {
        "contract_version": EXPERIMENT_VERSION,
        "evidence_label": "NON_ENTERPRISE_FIXTURE",
        "reports": reports,
        "production_release_allowed": False,
    }
    return {**body, "sensitivity_sha256": canonical_sha256(body)}


__all__ = [
    "DIMENSION_SCENARIOS",
    "EXPERIMENT_VERSION",
    "apply_dimension_scenario",
    "run_dimension_sensitivity",
    "run_synthetic_event_policy_experiment",
]
