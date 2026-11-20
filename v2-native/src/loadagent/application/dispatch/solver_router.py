"""Deterministic G0-G3 geometry assessment and solver routing."""

from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
from enum import Enum
from typing import Any, Mapping, Sequence

from src.loadagent.domain.operational_contracts import canonical_sha256


SOLVER_ROUTER_VERSION = "loadagent-geometry-router-v1"


class GeometryLevel(str, Enum):
    G0 = "G0"
    G1 = "G1"
    G2 = "G2"
    G3 = "G3"


class SolverRoute(str, Enum):
    REGULAR_LANE_TEMPLATE = "REGULAR_LANE_TEMPLATE"
    MULTISTART_BLOCKSPACE = "MULTISTART_BLOCKSPACE"
    REGION_2D = "REGION_2D"
    MANUAL_LOAD_REVIEW = "MANUAL_LOAD_REVIEW"


_LEVEL_RANK = {
    GeometryLevel.G0: 0,
    GeometryLevel.G1: 1,
    GeometryLevel.G2: 2,
    GeometryLevel.G3: 3,
}


@dataclass(frozen=True)
class GeometryAssessment:
    cargo_id: str
    level: GeometryLevel
    reasons: tuple[str, ...]
    missing_fields: tuple[str, ...]
    deterministic_coordinates_allowed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "cargo_id": self.cargo_id,
            "level": self.level.value,
            "reasons": list(self.reasons),
            "missing_fields": list(self.missing_fields),
            "deterministic_coordinates_allowed": self.deterministic_coordinates_allowed,
        }


def _row(value: Mapping[str, Any] | Any) -> dict[str, Any]:
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError("cargo_mapping_required")


def _positive(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


def _dimensions_complete(row: Mapping[str, Any]) -> bool:
    centimetres = all(_positive(row.get(field)) for field in ("length_cm", "width_cm", "height_cm"))
    metres = all(
        _positive(row.get(field)) for field in ("unit_length_m", "unit_width_m", "unit_height_m")
    )
    return centimetres or metres


def assess_cargo_geometry(cargo: Mapping[str, Any] | Any) -> GeometryAssessment:
    row = _row(cargo)
    cargo_id = str(row.get("cargo_id") or row.get("order_id") or "").strip()
    source = str(row.get("geometry_source") or "").strip().upper()
    confidence = str(row.get("geometry_confidence") or "UNKNOWN").strip().upper()
    dimensions = _dimensions_complete(row)
    orientation_known = row.get("orientation_constraints_known") is True or (
        row.get("can_rotate") is not None and row.get("can_stack") is not None
    )
    repeated_spec = bool(
        str(row.get("repeat_spec_id") or row.get("regular_pattern_id") or "").strip()
    )
    verified_source = source in {"MEASURED", "VERIFIED_TEMPLATE"}
    declared_source = source not in {"", "UNKNOWN", "ESTIMATED", "INFERRED"}
    if (
        dimensions
        and verified_source
        and confidence == "VERIFIED"
        and repeated_spec
        and orientation_known
    ):
        return GeometryAssessment(
            cargo_id,
            GeometryLevel.G3,
            ("verified_repeat_spec",),
            (),
            True,
        )
    if (
        dimensions
        and declared_source
        and confidence in {"DECLARED", "VERIFIED"}
        and orientation_known
    ):
        return GeometryAssessment(
            cargo_id,
            GeometryLevel.G2,
            ("complete_dimensions_and_basic_constraints",),
            (),
            True,
        )
    coarse_available = (
        any(
            _positive(row.get(field))
            for field in (
                "footprint_m2",
                "loading_meters",
                "outer_length_cm",
                "outer_width_cm",
                "height_upper_bound_cm",
            )
        )
        or dimensions
    )
    if coarse_available:
        missing = []
        if not dimensions:
            missing.append("complete_dimensions")
        if not declared_source:
            missing.append("trusted_geometry_source")
        if not orientation_known:
            missing.append("orientation_constraints")
        return GeometryAssessment(
            cargo_id,
            GeometryLevel.G1,
            ("coarse_footprint_or_outer_envelope_only",),
            tuple(missing),
            False,
        )
    missing = ["dimensions_or_footprint"]
    if not _positive(row.get("weight_kg", row.get("unit_weight_kg"))):
        missing.append("weight_kg")
    return GeometryAssessment(
        cargo_id,
        GeometryLevel.G0,
        ("geometry_and_footprint_unavailable",),
        tuple(missing),
        False,
    )


def route_solver(
    cargo_items: Sequence[Mapping[str, Any] | Any],
    *,
    capabilities: Mapping[str, bool] | None = None,
) -> dict[str, Any]:
    assessments = [assess_cargo_geometry(item) for item in cargo_items]
    batch_level = min(
        (item.level for item in assessments),
        key=lambda level: _LEVEL_RANK[level],
        default=GeometryLevel.G0,
    )
    available = {
        str(key).strip().upper(): bool(value) for key, value in dict(capabilities or {}).items()
    }
    reasons: list[str] = []
    if batch_level is GeometryLevel.G3:
        if available.get(SolverRoute.REGULAR_LANE_TEMPLATE.value, False):
            route = SolverRoute.REGULAR_LANE_TEMPLATE
        elif available.get(SolverRoute.MULTISTART_BLOCKSPACE.value, False):
            route = SolverRoute.MULTISTART_BLOCKSPACE
            reasons.append("regular_lane_template_unavailable_fallback_to_3d")
        else:
            route = SolverRoute.MANUAL_LOAD_REVIEW
            reasons.append("deterministic_geometry_solver_unavailable")
    elif batch_level is GeometryLevel.G2:
        if available.get(SolverRoute.MULTISTART_BLOCKSPACE.value, False):
            route = SolverRoute.MULTISTART_BLOCKSPACE
        else:
            route = SolverRoute.MANUAL_LOAD_REVIEW
            reasons.append("multistart_blockspace_unavailable")
    elif batch_level is GeometryLevel.G1:
        if available.get(SolverRoute.REGION_2D.value, False):
            route = SolverRoute.REGION_2D
        else:
            route = SolverRoute.MANUAL_LOAD_REVIEW
            reasons.append("region_2d_solver_unavailable")
    else:
        route = SolverRoute.MANUAL_LOAD_REVIEW
        reasons.append("g0_requires_manual_load_review")
    body = {
        "contract_version": SOLVER_ROUTER_VERSION,
        "batch_geometry_level": batch_level.value,
        "route": route.value,
        "manual_review_required": route is SolverRoute.MANUAL_LOAD_REVIEW,
        "coordinate_claim_allowed": route
        in {
            SolverRoute.REGULAR_LANE_TEMPLATE,
            SolverRoute.MULTISTART_BLOCKSPACE,
        },
        "allowed_conclusion": {
            SolverRoute.REGULAR_LANE_TEMPLATE: "DETERMINISTIC_COORDINATE_CANDIDATE_REQUIRES_POST_CHECK",
            SolverRoute.MULTISTART_BLOCKSPACE: "DETERMINISTIC_3D_CANDIDATE_REQUIRES_POST_CHECK",
            SolverRoute.REGION_2D: "COARSE_REGION_PLAN_NO_EXACT_COORDINATE_CLAIM",
            SolverRoute.MANUAL_LOAD_REVIEW: "MANUAL_LOAD_REVIEW",
        }[route],
        "reasons": reasons,
        "cargo_assessments": [item.to_dict() for item in assessments],
    }
    return {**body, "route_sha256": canonical_sha256(body)}


__all__ = [
    "GeometryAssessment",
    "GeometryLevel",
    "SOLVER_ROUTER_VERSION",
    "SolverRoute",
    "assess_cargo_geometry",
    "route_solver",
]
