"""Frozen two-month synthetic warehouse replay fixtures."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import random
from typing import Any

from src.loadagent.domain.density_classification import classify_order_density
from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.domain.warehouse_events import WarehouseEvent, warehouse_event_stream_sha256

from .dimension_estimator import estimate_dimensions


SYNTHETIC_REPLAY_VERSION = "warehouse-synthetic-replay-v1"
_TZ = timezone(timedelta(hours=8))
_CARGO = (
    ("板材", 700.0, "托盘", False),
    ("家电", 22.0, "纸箱", True),
    ("日用品纸箱", 35.0, "纸箱", False),
    ("编织袋饲料", 45.0, "袋装", False),
    ("机械配件", 180.0, "木箱", False),
)
_DESTINATIONS = ("北京", "上海", "河南")


def _batch_offsets() -> list[int]:
    return [round(index * 59 / 34) for index in range(35)]


def _split(batch_index: int) -> str:
    if batch_index < 5:
        return "PILOT"
    if batch_index < 25:
        return "DEVELOPMENT"
    if batch_index < 30:
        return "VALIDATION"
    return "HOLDOUT"


def generate_synthetic_replay(
    *, seed: int = 20260823, orders_per_batch: int = 12
) -> dict[str, Any]:
    """Generate 35 frozen batches spanning a 60-day calendar window."""
    if orders_per_batch <= 0:
        raise ValueError("orders_per_batch_positive_required")
    rng = random.Random(int(seed))
    start = datetime(2026, 6, 1, 7, 0, tzinfo=_TZ)
    recorded_base = datetime(2026, 8, 23, 0, 0, tzinfo=timezone.utc)
    orders: list[dict[str, Any]] = []
    events: list[WarehouseEvent] = []
    batches = []
    sequence = 0
    for batch_index, day_offset in enumerate(_batch_offsets()):
        split = _split(batch_index)
        batch_id = f"SYN-B{batch_index + 1:02d}"
        batch_order_ids = []
        vehicle_time = (start + timedelta(days=day_offset, hours=1)).replace(
            second=0, microsecond=0
        )
        sequence += 1
        events.append(
            WarehouseEvent(
                event_id=f"{batch_id}-VEHICLE",
                scenario_id="SYNTHETIC-TWO-MONTH-V1",
                event_type="VEHICLE_AVAILABLE",
                entity_type="VEHICLE",
                entity_id=f"{batch_id}-TRUCK",
                simulated_at=vehicle_time,
                recorded_at=recorded_base + timedelta(seconds=sequence),
                source_sequence=sequence,
                source="SYNTHETIC",
                actor_role="SYSTEM_SIMULATOR",
                planned_or_actual="NOT_APPLICABLE",
                idempotency_key=f"IDEM-{batch_id}-VEHICLE",
                causation_id=None,
                correlation_id=batch_id,
                payload={"vehicle_type": "9.6M_BOX", "lane": _DESTINATIONS[batch_index % 3]},
            )
        )
        for order_index in range(orders_per_batch):
            sequence += 1
            cargo_name, unit_weight, package, fragile = _CARGO[
                (batch_index + order_index) % len(_CARGO)
            ]
            estimate = estimate_dimensions(cargo_name)
            dims = estimate["nominal_cm"]
            quantity = 1 + rng.randrange(1, 5)
            minute = 60 + order_index * 17 + rng.randrange(0, 8)
            arrival = (start + timedelta(days=day_offset, minutes=minute)).replace(
                second=0, microsecond=0
            )
            order_id = f"SYN-{batch_index + 1:02d}-{order_index + 1:03d}"
            waybill_no = f"WB{seed % 10000:04d}{batch_index + 1:02d}{order_index + 1:02d}"
            volume = dims[0] * dims[1] * dims[2] / 1_000_000.0
            order = {
                "order_id": order_id,
                "waybill_no": waybill_no,
                "cargo_name": cargo_name,
                "destination": _DESTINATIONS[(batch_index + order_index) % 3],
                "unit_length_m": dims[0] / 100.0,
                "unit_width_m": dims[1] / 100.0,
                "unit_height_m": dims[2] / 100.0,
                "unit_volume_m3": round(volume, 6),
                "unit_weight_kg": unit_weight,
                "quantity": quantity,
                "package": package,
                "fragile": fragile,
                "urgent": order_index % 11 == 0,
                "arrival_day": day_offset + 1,
                "arrival_hour": round(arrival.hour + arrival.minute / 60.0, 4),
                "max_delay_days": 0 if order_index % 11 == 0 else 1,
                "batch_id": batch_id,
                "dataset_split": split,
                "source": "SYNTHETIC",
                "evidence_label": "NON_ENTERPRISE_FIXTURE",
                "dimension_estimate": estimate,
            }
            order["density_classification"] = classify_order_density(order).to_dict()
            orders.append(order)
            batch_order_ids.append(order_id)
            order_event_id = f"{order_id}-ARRIVED"
            events.append(
                WarehouseEvent(
                    event_id=order_event_id,
                    scenario_id="SYNTHETIC-TWO-MONTH-V1",
                    event_type="ORDER_ARRIVED",
                    entity_type="ORDER",
                    entity_id=order_id,
                    simulated_at=arrival,
                    recorded_at=recorded_base + timedelta(seconds=sequence),
                    source_sequence=sequence,
                    source="SYNTHETIC",
                    actor_role="SYSTEM_SIMULATOR",
                    planned_or_actual="NOT_APPLICABLE",
                    idempotency_key=f"IDEM-{order_event_id}",
                    causation_id=None,
                    correlation_id=batch_id,
                    payload={"order_id": order_id, "waybill_no": waybill_no},
                )
            )
            sequence += 1
            events.append(
                WarehouseEvent(
                    event_id=f"{order_id}-READY",
                    scenario_id="SYNTHETIC-TWO-MONTH-V1",
                    event_type="CARGO_READY",
                    entity_type="CARGO",
                    entity_id=f"{order_id}-1",
                    simulated_at=arrival,
                    recorded_at=recorded_base + timedelta(seconds=sequence),
                    source_sequence=sequence,
                    source="SYNTHETIC",
                    actor_role="SYSTEM_SIMULATOR",
                    planned_or_actual="ACTUAL",
                    idempotency_key=f"IDEM-{order_id}-READY",
                    causation_id=order_event_id,
                    correlation_id=batch_id,
                    payload={"order_id": order_id, "quantity": quantity},
                )
            )
        batches.append(
            {
                "batch_id": batch_id,
                "calendar_day_offset": day_offset,
                "split": split,
                "order_ids": batch_order_ids,
            }
        )
    manifest_body = {
        "contract_version": SYNTHETIC_REPLAY_VERSION,
        "seed": int(seed),
        "calendar_start": start.date().isoformat(),
        "calendar_end": (start + timedelta(days=59)).date().isoformat(),
        "batch_count": len(batches),
        "order_count": len(orders),
        "split_counts": {
            name: sum(1 for row in batches if row["split"] == name)
            for name in ("PILOT", "DEVELOPMENT", "VALIDATION", "HOLDOUT")
        },
        "batches_sha256": canonical_sha256(batches),
        "orders_sha256": canonical_sha256(orders),
        "events_sha256": warehouse_event_stream_sha256(events),
        "evidence_label": "NON_ENTERPRISE_FIXTURE",
        "enterprise_benefit_claim_allowed": False,
        "production_release_allowed": False,
    }
    return {
        "manifest": {**manifest_body, "manifest_sha256": canonical_sha256(manifest_body)},
        "batches": batches,
        "orders": orders,
        "events": events,
    }


__all__ = ["SYNTHETIC_REPLAY_VERSION", "generate_synthetic_replay"]
