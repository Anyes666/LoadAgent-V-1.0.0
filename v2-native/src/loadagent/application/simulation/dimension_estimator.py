"""Deterministic, versioned cargo-name dimension estimates for simulation."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from src.loadagent.domain.operational_contracts import canonical_sha256


DIMENSION_TEMPLATE_VERSION = "synthetic-name-dimensions-v1"

_TEMPLATES = (
    ({"板材", "木板", "家具板"}, "板材", (120.0, 100.0, 160.0), "medium"),
    ({"家电", "冰箱", "洗衣机"}, "家电", (80.0, 60.0, 70.0), "medium"),
    ({"纸箱", "日用品", "食品"}, "纸箱", (60.0, 40.0, 40.0), "medium"),
    ({"编织袋", "袋装", "饲料"}, "袋装", (80.0, 50.0, 30.0), "low"),
    ({"机械配件", "金属件", "五金"}, "机械配件", (50.0, 40.0, 30.0), "medium"),
)


def estimate_dimensions(cargo_name: str) -> dict[str, Any]:
    """Return nominal/low/high dimensions without claiming measurement."""
    name = str(cargo_name or "").strip()
    match = next(
        (row for row in _TEMPLATES if any(token in name for token in row[0])),
        None,
    )
    if match is None:
        body = {
            "template_version": DIMENSION_TEMPLATE_VERSION,
            "cargo_name": name,
            "normalized_category": "UNKNOWN",
            "measure_method": "estimated_name",
            "dimension_confidence": "low",
            "status": "MANUAL_DIMENSION_REVIEW",
            "nominal_cm": None,
            "low_cm": None,
            "high_cm": None,
            "need_manual_check": True,
        }
    else:
        _, category, nominal, confidence = match
        spread = 0.15 if confidence == "medium" else 0.25
        body = {
            "template_version": DIMENSION_TEMPLATE_VERSION,
            "cargo_name": name,
            "normalized_category": category,
            "measure_method": "estimated_name",
            "dimension_confidence": confidence,
            "status": "ESTIMATED_FOR_SIMULATION",
            "nominal_cm": list(nominal),
            "low_cm": [round(value * (1.0 - spread), 2) for value in nominal],
            "high_cm": [round(value * (1.0 + spread), 2) for value in nominal],
            "need_manual_check": True,
        }
    return {**deepcopy(body), "estimate_sha256": canonical_sha256(body)}


__all__ = ["DIMENSION_TEMPLATE_VERSION", "estimate_dimensions"]
