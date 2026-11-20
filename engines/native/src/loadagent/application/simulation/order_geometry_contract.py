"""Shared geometry contract for orders entering the full simulation path."""

from __future__ import annotations

import math
from numbers import Real
from typing import Any, Mapping


SIMULATION_ORDER_GEOMETRY_CONTRACT_VERSION = "simulation-order-geometry-v1"
SIMULATION_ORDER_GEOMETRY_EVIDENCE_LABEL = "SYNTHETIC_GEOMETRY_FIXED_INPUT"
SIMULATION_ORDER_VOLUME_DECIMAL_PLACES = 6


def _positive_number(payload: Mapping[str, Any], field: str) -> float:
    value = payload.get(field)
    if (
        isinstance(value, bool)
        or not isinstance(value, Real)
        or not math.isfinite(float(value))
        or float(value) <= 0
    ):
        raise ValueError(f"simulation_order_{field}_positive_number_required")
    return float(value)


def validate_simulation_order_geometry(
    payload: Mapping[str, Any],
) -> dict[str, float]:
    """Require explicit, positive dimensions and a consistent unit volume."""
    if not isinstance(payload, Mapping):
        raise ValueError("simulation_order_payload_mapping_required")
    length = _positive_number(payload, "unit_length_m")
    width = _positive_number(payload, "unit_width_m")
    height = _positive_number(payload, "unit_height_m")
    weight = _positive_number(payload, "unit_weight_kg")
    declared_volume = _positive_number(payload, "unit_volume_m3")
    expected_volume = round(
        length * width * height,
        SIMULATION_ORDER_VOLUME_DECIMAL_PLACES,
    )
    if (
        round(
            declared_volume,
            SIMULATION_ORDER_VOLUME_DECIMAL_PLACES,
        )
        != expected_volume
    ):
        raise ValueError("simulation_order_unit_volume_geometry_mismatch")
    return {
        "unit_length_m": length,
        "unit_width_m": width,
        "unit_height_m": height,
        "unit_weight_kg": weight,
        "unit_volume_m3": declared_volume,
    }


__all__ = [
    "SIMULATION_ORDER_GEOMETRY_CONTRACT_VERSION",
    "SIMULATION_ORDER_GEOMETRY_EVIDENCE_LABEL",
    "SIMULATION_ORDER_VOLUME_DECIMAL_PLACES",
    "validate_simulation_order_geometry",
]
