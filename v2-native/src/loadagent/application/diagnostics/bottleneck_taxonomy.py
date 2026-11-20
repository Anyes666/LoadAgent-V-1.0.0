"""Shared stable reason taxonomy for diagnostics and operational output."""

PRIORITY = (
    "vehicle_dimension_impossible",
    "vehicle_weight_limit",
    "vehicle_capacity_exhausted",
    "regular_lane_pattern_lane_length_shortfall",
    "regular_lane_pattern_capacity_and_search_gap",
    "floor_only_constraint",
    "composite_support_missing",
    "ordering_fit_loss",
    "no_single_space_fit",
    "regular_lane_pattern_search_not_proven",
    "candidate_exhausted_collision",
    "protected_top_constraint",
    "candidate_exhausted_support",
    "unknown",
)

REASON_CATEGORIES = {
    "vehicle_dimension_impossible": "objective_input_infeasible",
    "vehicle_weight_limit": "objective_input_infeasible",
    "vehicle_capacity_exhausted": "objective_input_infeasible",
    "regular_lane_pattern_lane_length_shortfall": "objective_input_infeasible",
    "regular_lane_pattern_capacity_and_search_gap": "objective_input_infeasible",
    "floor_only_constraint": "business_rule_infeasible",
    "protected_top_constraint": "business_rule_infeasible",
    "composite_support_missing": "solver_search_or_representation",
    "ordering_fit_loss": "solver_search_or_representation",
    "no_single_space_fit": "solver_search_or_representation",
    "regular_lane_pattern_search_not_proven": "solver_search_or_representation",
    "candidate_exhausted_collision": "solver_search_or_representation",
    "candidate_exhausted_support": "solver_search_or_representation",
    "unknown": "solver_search_or_representation",
}


def reason_category(reason: str) -> str:
    return REASON_CATEGORIES.get(reason, "solver_search_or_representation")
