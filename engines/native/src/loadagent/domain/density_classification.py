"""Versioned road-LTL heavy/bulky cargo classification."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping


ROAD_LTL_DENSITY_RULE_VERSION = "ROAD_LTL_DENSITY_V1"
ROAD_LTL_DENSITY_THRESHOLD_KG_M3 = 200.0
ROAD_LTL_DENSITY_SENSITIVITY_KG_M3 = 208.33
ROAD_LTL_RATIO_BOUNDARY_M3_PER_T = 5.0


class DensityClassificationError(ValueError):
    """Raised for invalid rule configuration."""


@dataclass(frozen=True)
class DensityClassification:
    status: str
    label: str
    rule_version: str
    density_kg_m3: float | None
    volume_weight_ratio_m3_per_t: float | None
    threshold_kg_m3: float
    threshold_boundary: bool
    reason_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "label": self.label,
            "rule_version": self.rule_version,
            "density_kg_m3": self.density_kg_m3,
            "volume_weight_ratio_m3_per_t": self.volume_weight_ratio_m3_per_t,
            "threshold_kg_m3": self.threshold_kg_m3,
            "threshold_boundary": self.threshold_boundary,
            "reason_code": self.reason_code,
        }


def _finite_nonnegative(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise DensityClassificationError(f"{field}_numeric_required") from exc
    if not math.isfinite(number) or number < 0:
        raise DensityClassificationError(f"{field}_nonnegative_finite_required")
    return number


def classify_density(
    *,
    total_weight_kg: Any,
    total_volume_m3: Any,
    rule_version: str = ROAD_LTL_DENSITY_RULE_VERSION,
    threshold_kg_m3: float = ROAD_LTL_DENSITY_THRESHOLD_KG_M3,
) -> DensityClassification:
    """Classify cargo; missing or zero inputs remain visibly unknown."""
    version = str(rule_version).strip()
    if not version:
        raise DensityClassificationError("density_rule_version_required")
    threshold = _finite_nonnegative(threshold_kg_m3, "threshold_kg_m3")
    try:
        weight = _finite_nonnegative(total_weight_kg, "total_weight_kg")
        volume = _finite_nonnegative(total_volume_m3, "total_volume_m3")
    except DensityClassificationError:
        return DensityClassification(
            "UNKNOWN",
            "DENSITY_UNKNOWN",
            version,
            None,
            None,
            threshold,
            False,
            "DENSITY_INPUT_INVALID",
        )
    if weight <= 0 or volume <= 0:
        return DensityClassification(
            "UNKNOWN",
            "DENSITY_UNKNOWN",
            version,
            None,
            None,
            threshold,
            False,
            "DENSITY_INPUT_ZERO",
        )
    density = weight / volume
    ratio = volume / (weight / 1000.0)
    boundary = math.isclose(density, threshold, rel_tol=0.0, abs_tol=1e-9)
    return DensityClassification(
        "KNOWN",
        "重货" if density >= threshold else "抛货",
        version,
        round(density, 6),
        round(ratio, 6),
        threshold,
        boundary,
    )


def classify_order_density(
    order: Mapping[str, Any],
    *,
    rule_version: str = ROAD_LTL_DENSITY_RULE_VERSION,
    threshold_kg_m3: float = ROAD_LTL_DENSITY_THRESHOLD_KG_M3,
) -> DensityClassification:
    """Classify an order from total fields or unit fields multiplied by qty."""
    try:
        quantity = max(0, int(order.get("quantity") or 0))
        weight = order.get("total_weight_kg")
        volume = order.get("total_volume_m3")
        if weight in (None, ""):
            weight = float(order.get("unit_weight_kg") or 0.0) * quantity
        if volume in (None, ""):
            volume = float(order.get("unit_volume_m3") or 0.0) * quantity
    except (TypeError, ValueError):
        weight, volume = None, None
    return classify_density(
        total_weight_kg=weight,
        total_volume_m3=volume,
        rule_version=rule_version,
        threshold_kg_m3=threshold_kg_m3,
    )


__all__ = [
    "DensityClassification",
    "DensityClassificationError",
    "ROAD_LTL_DENSITY_RULE_VERSION",
    "ROAD_LTL_DENSITY_THRESHOLD_KG_M3",
    "ROAD_LTL_DENSITY_SENSITIVITY_KG_M3",
    "ROAD_LTL_RATIO_BOUNDARY_M3_PER_T",
    "classify_density",
    "classify_order_density",
]
