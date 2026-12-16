"""Conditional rigid-body demand at one cargo support interface."""


_GRAVITY_HUNDREDTHS = 981
_NORMAL_ACCELERATION_TENTHS = 10
_FORCE_DENOMINATOR = 1_000_000
_FRICTION_TENTHS = (("0.2", 2), ("0.4", 4), ("0.6", 6))


def _ceil_force_n(grams: int, acceleration_tenths: int) -> int:
    numerator = grams * _GRAVITY_HUNDREDTHS * acceleration_tenths
    return (numerator + _FORCE_DENOMINATOR - 1) // _FORCE_DENOMINATOR


def _tipping_status(margin: int) -> str:
    if margin > 0:
        return "positive_margin"
    if margin == 0:
        return "critical"
    return "exceeded"


def screen(
    length_mm: int,
    width_mm: int,
    height_mm: int,
    grams: int,
    cg2mass: list[int],
) -> dict:
    """Evaluate a rigid body on a rectangular support at local z = 0.

    The input is already in vehicle axes, with x forward and z up.
    cg2mass contains the sums of each component's mass in grams multiplied
    by its doubled local centroid coordinate in millimetres, in x/y/z order.
    signed_margin_scaled is twenty times the moment margin in gram-mm before
    applying gravity. Multiply it by 981 / 2_000_000_000 for N m.
    """
    dimensions_and_mass = (length_mm, width_mm, height_mm, grams)
    if any(type(value) is not int or value <= 0 for value in dimensions_and_mass):
        raise ValueError("support dimensions and mass must be positive integers")
    if not isinstance(cg2mass, list) or len(cg2mass) != 3:
        raise ValueError("cg2mass must be a list of three integers")

    bounds = [2 * grams * dimension for dimension in (length_mm, width_mm, height_mm)]
    if any(type(value) is not int or not 0 <= value <= limit
           for value, limit in zip(cg2mass, bounds)):
        raise ValueError("cg2mass must describe a centroid within the local bounds")

    x, y, z = cg2mass
    load_cases = (
        ("front", 8, bounds[0] - x),
        ("rear", 5, x),
        ("y_positive", 5, bounds[1] - y),
        ("y_negative", 5, y),
    )
    directions = {}
    for direction, acceleration_tenths, edge_distance_times_double_mass in load_cases:
        margin = (
            _NORMAL_ACCELERATION_TENTHS * edge_distance_times_double_mass
            - acceleration_tenths * z
        )
        directions[direction] = {
            "horizontal_acceleration_tenths_g": acceleration_tenths,
            "inertia_without_friction_n": _ceil_force_n(grams, acceleration_tenths),
            "sliding_residual_n": {
                label: _ceil_force_n(
                    grams,
                    max(0, acceleration_tenths - friction_tenths),
                )
                for label, friction_tenths in _FRICTION_TENTHS
            },
            "tipping": {
                "status": _tipping_status(margin),
                "signed_margin_scaled": margin,
            },
        }

    worst_margin = min(item["tipping"]["signed_margin_scaled"] for item in directions.values())
    return {
        "assumptions": {
            "scope": "rigid_body_on_single_rectangular_support_interface",
            "gravity_m_s2": 9.81,
            "normal_acceleration_tenths_g": _NORMAL_ACCELERATION_TENTHS,
            "friction_coefficients_assumed": [0.2, 0.4, 0.6],
        },
        "directions": directions,
        "worst_tipping": {
            "status": _tipping_status(worst_margin),
            "directions": [
                name for name, item in directions.items()
                if item["tipping"]["signed_margin_scaled"] == worst_margin
            ],
            "signed_margin_scaled": worst_margin,
        },
        "unknowns": {
            "additional_horizontal_restraint_capacity": "unknown",
            "additional_restraint_area": "unknown",
            "anchorage": "unknown",
            "relative_movement": "unknown",
            "restraint_cost": "unknown",
            "orientation_evidence": "unknown",
        },
    }
