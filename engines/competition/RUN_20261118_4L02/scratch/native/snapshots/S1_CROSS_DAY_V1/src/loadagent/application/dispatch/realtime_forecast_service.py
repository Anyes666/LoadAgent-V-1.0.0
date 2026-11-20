"""Explicit orchestration seam for causal realtime arrival forecasting."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from .forecasting import ForecastScenarioSet, HistoricalQuantileForecastProvider
from .realtime_forecast_adapter import build_forecast_history


def forecast_realtime_arrivals(
    events: Sequence[Mapping[str, Any]],
    *,
    lane_id: str,
    decision_at: datetime,
    vehicle_available_by_bucket: Mapping[str, bool],
    horizons_minutes: Sequence[int] = (10, 30),
    min_samples: int = 3,
) -> ForecastScenarioSet:
    """Build and run the existing forecast contract from realtime facts.

    This is an explicit, read-only seam: it never mutates events and returns
    ``FORECAST_NOT_READY`` when the existing provider lacks matched history.
    It does not infer vehicle availability or economic values.
    """
    history = build_forecast_history(
        events,
        decision_at=decision_at,
        vehicle_available_by_bucket=vehicle_available_by_bucket,
    )
    return HistoricalQuantileForecastProvider(min_samples=min_samples).forecast(
        history=history,
        lane_id=lane_id,
        decision_at=decision_at,
        horizons_minutes=horizons_minutes,
    )


__all__ = ["forecast_realtime_arrivals"]
