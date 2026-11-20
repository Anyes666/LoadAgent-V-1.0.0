"""Causal adapter from realtime arrival facts to forecast history rows."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence


def _time(value: Any) -> datetime:
    result = (
        value
        if isinstance(value, datetime)
        else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    )
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("arrival_time_timezone_required")
    return result


def build_forecast_history(
    events: Sequence[Mapping[str, Any]],
    *,
    decision_at: datetime,
    vehicle_available_by_bucket: Mapping[str, bool],
    window_minutes: int = 15,
) -> list[dict[str, Any]]:
    """Aggregate only past order arrivals into the existing forecast contract.

    Vehicle availability is required as an independent fact; no default is
    invented. Future events are excluded to prevent information leakage.
    """
    decision = _time(decision_at)
    if window_minutes <= 0 or 60 % window_minutes:
        raise ValueError("forecast_window_minutes_invalid")
    groups: dict[tuple[str, datetime], dict[str, Any]] = defaultdict(
        lambda: {
            "cargo_count": 0,
            "volume_m3": 0.0,
            "weight_kg": 0.0,
            "revenue_yuan": 0.0,
            "urgent_cargo_count": 0,
            "deadline_within_window_count": 0,
            "service_level": "STANDARD",
            "cargo_category": "GENERAL",
            "first_at": None,
            "last_at": None,
        }
    )
    for raw in events:
        if not isinstance(raw, Mapping) or raw.get("kind") != "ORDER_ARRIVAL":
            continue
        at = _time(raw.get("at"))
        if at >= decision:
            continue
        lane = str(raw.get("lane") or raw.get("payload", {}).get("destination") or "").strip()
        payload = raw.get("payload") if isinstance(raw.get("payload"), Mapping) else {}
        if not lane or not str(payload.get("order_id") or "").strip():
            raise ValueError("forecast_order_fact_invalid")
        local = at.astimezone(decision.tzinfo)
        bucket_minute = (local.minute // window_minutes) * window_minutes
        bucket = local.replace(minute=bucket_minute, second=0, microsecond=0)
        key = (lane, bucket)
        row = groups[key]
        quantity = int(payload.get("quantity") or 0)
        if quantity <= 0:
            raise ValueError("forecast_quantity_positive_required")
        volume = (
            float(
                payload.get("unit_volume_m3")
                or (
                    float(payload.get("unit_length_m") or 0)
                    * float(payload.get("unit_width_m") or 0)
                    * float(payload.get("unit_height_m") or 0)
                )
            )
            * quantity
        )
        weight = float(payload.get("unit_weight_kg") or 0) * quantity
        row["cargo_count"] += quantity
        row["volume_m3"] += volume
        row["weight_kg"] += weight
        row["revenue_yuan"] += float(payload.get("freight_currency") or 0)
        row["urgent_cargo_count"] += (
            quantity if payload.get("urgent") or payload.get("fresh") else 0
        )
        row["first_at"] = at if row["first_at"] is None else min(row["first_at"], at)
        row["last_at"] = at if row["last_at"] is None else max(row["last_at"], at)
    output = []
    for (lane, bucket), row in sorted(groups.items()):
        availability_key = f"{lane}|{bucket.isoformat()}"
        if availability_key not in vehicle_available_by_bucket:
            raise ValueError("vehicle_availability_evidence_required:" + availability_key)
        observed = max(row["last_at"], row["first_at"])
        output.append(
            {
                "observation_id": f"{lane}|{bucket.isoformat()}",
                "lane_id": lane,
                "observed_at": min(observed, decision).isoformat(),
                "order_created_at": row["first_at"].isoformat(),
                "cargo_ready_at": row["first_at"].isoformat(),
                "window_minutes": window_minutes,
                "service_level": row["service_level"],
                "cargo_category": row["cargo_category"],
                "cargo_count": row["cargo_count"],
                "volume_m3": round(row["volume_m3"], 6),
                "weight_kg": round(row["weight_kg"], 6),
                "revenue_yuan": round(row["revenue_yuan"], 6),
                "urgent_cargo_count": row["urgent_cargo_count"],
                "deadline_within_window_count": row["deadline_within_window_count"],
                "vehicle_available": bool(vehicle_available_by_bucket[availability_key]),
            }
        )
    return output
