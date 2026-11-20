"""Deterministic scenario comparison for smart dispatch shadow evaluation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class ScenarioDecision:
    action: str
    reason_code: str
    score: float
    candidate: Mapping[str, Any] | None = None


def compare_scenarios(
    *,
    candidates: Sequence[Mapping[str, Any]],
    pending: Sequence[Mapping[str, Any]],
    forecast_piece_count_10m: int = 0,
    forecast_incremental_profit_yuan: float | None = None,
    waiting_cost_per_hour: float = 0.0,
    wait_minutes: int = 10,
    minimum_volume_utilization: float = 0.80,
) -> ScenarioDecision:
    """Compare immediate dispatch with a bounded wait recommendation.

    This function only scores already-safe candidates. Forecast data is an
    optional scenario input; it never changes the current candidate geometry.
    """
    safe = [
        item
        for item in candidates
        if isinstance(item, Mapping) and not item.get("manual_review_required")
    ]
    urgent = any(
        bool(item.get("urgent") or item.get("fresh") or item.get("must_ship_same_day"))
        for item in pending
    )
    overdue = any(bool(item.get("deadline_due") or item.get("overdue")) for item in pending)
    if not safe:
        return ScenarioDecision("wait", "no_safe_candidate", 0.0, None)
    selected = max(
        safe,
        key=lambda item: (
            float(item.get("benefit") or 0.0),
            float(item.get("volume_utilization") or 0.0),
        ),
    )
    volume = float(selected.get("volume_utilization") or 0.0)
    immediate_score = (
        float(selected.get("benefit") or 0.0)
        + max(0.0, volume - minimum_volume_utilization) * 100.0
    )
    if urgent or overdue:
        return ScenarioDecision(
            "dispatch_now", "time_priority", round(immediate_score, 4), selected
        )
    wait_penalty = float(waiting_cost_per_hour) * wait_minutes / 60.0 * max(1, len(pending))
    # A count forecast is descriptive only. It is not a revenue estimate.
    # Waiting can be recommended economically only when an independently
    # evaluated incremental-profit value is supplied.
    if forecast_incremental_profit_yuan is not None:
        wait_score = float(forecast_incremental_profit_yuan) - wait_penalty
        if wait_score > immediate_score and volume < minimum_volume_utilization:
            return ScenarioDecision(
                f"wait_{int(wait_minutes)}m",
                "forecast_pool_improvement",
                round(wait_score, 4),
                selected,
            )
    if volume >= minimum_volume_utilization:
        return ScenarioDecision(
            "dispatch_now", "utilization_target", round(immediate_score, 4), selected
        )
    return ScenarioDecision(
        "dispatch_now", "avoid_unproductive_wait", round(immediate_score, 4), selected
    )
