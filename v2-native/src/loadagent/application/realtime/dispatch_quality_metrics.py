"""Deterministic comparison of planning and realized loading quality."""

from __future__ import annotations

from typing import Any, Mapping


def _ratio(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(float(value), 6)


def build_dispatch_quality_metrics(dispatch: Mapping[str, Any]) -> dict[str, Any]:
    """Project auditable planning-vs-realized metrics without inventing values."""
    planning_volume = _ratio(dispatch.get("planning_volume_utilization"))
    actual_volume = _ratio(dispatch.get("volume_utilization"))
    planning_weight = _ratio(dispatch.get("planning_weight_utilization"))
    actual_weight = _ratio(dispatch.get("weight_utilization"))
    placed = dispatch.get("piece_count")
    selected = dispatch.get("selected_piece_count")
    fulfillment = _ratio(dispatch.get("actual_piece_fulfillment"))
    return {
        "dispatch_id": str(dispatch.get("dispatch_id") or ""),
        "planning_volume_utilization": planning_volume,
        "actual_volume_utilization": actual_volume,
        "volume_utilization_gap": (
            round(actual_volume - planning_volume, 6)
            if actual_volume is not None and planning_volume is not None
            else None
        ),
        "planning_weight_utilization": planning_weight,
        "actual_weight_utilization": actual_weight,
        "weight_utilization_gap": (
            round(actual_weight - planning_weight, 6)
            if actual_weight is not None and planning_weight is not None
            else None
        ),
        "selected_piece_count": selected
        if isinstance(selected, int) and not isinstance(selected, bool)
        else None,
        "placed_piece_count": placed
        if isinstance(placed, int) and not isinstance(placed, bool)
        else None,
        "actual_piece_fulfillment": fulfillment,
        "quality_status": "MEASURED"
        if actual_volume is not None and actual_weight is not None
        else "INCOMPLETE",
        "source": "DISPATCH_AND_BLOCKSPACE_FACTS",
    }


__all__ = ["build_dispatch_quality_metrics"]
