"""Strict runtime dependency boundary for rolling-dispatch shadow mode."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from src.loadagent.domain.runtime_guardrails import RollingDispatchRuntimeConfig
from src.loadagent.application.dispatch.capacity_revenue_optimizer import CapacityRevenueOptimizer
from src.loadagent.application.dispatch.forecasting import HistoricalQuantileForecastProvider
from src.loadagent.application.dispatch.rolling_advisor import RollingDispatchAdvisor
from src.loadagent.application.simulation.planning_adapter import (
    SimulationCurrentAllocationValidator,
)


class RuntimeConfigurationError(RuntimeError):
    """Raised before simulation state exists when runtime wiring is incomplete."""


@dataclass(frozen=True)
class RollingDispatchRuntimeDependencies:
    config: RollingDispatchRuntimeConfig
    advisor: Any = None
    decision_snapshot_builder: Callable[..., Any] | None = None


_ADVISOR_PROFILE_FIELDS = {
    "economics_version",
    "business_contract_version",
    "solver_config",
}
_SOLVER_CONFIG_FIELDS = {
    "minimum_actionable_gain_yuan",
    "sla_breach_probability_limit",
    "minimum_vehicle_availability_probability",
    "heartbeat_minutes",
    "top_k",
    "time_budget_seconds",
}


def _require_complete_advisor_profile(raw: Mapping[str, Any]) -> None:
    profile = raw.get("advisor_profile")
    if not isinstance(profile, Mapping):
        raise RuntimeConfigurationError("ROLLING_DISPATCH_ADVISOR_CONFIG_MISSING")
    if any(
        field not in profile or profile[field] in (None, "") for field in _ADVISOR_PROFILE_FIELDS
    ):
        raise RuntimeConfigurationError("ROLLING_DISPATCH_ADVISOR_CONFIG_MISSING")
    solver_config = profile["solver_config"]
    if not isinstance(solver_config, Mapping) or any(
        field not in solver_config or solver_config[field] is None
        for field in _SOLVER_CONFIG_FIELDS
    ):
        raise RuntimeConfigurationError("ROLLING_DISPATCH_ADVISOR_CONFIG_MISSING")


def build_rolling_dispatch_advisor(
    *, session: Any, profile: Mapping[str, Any]
) -> RollingDispatchAdvisor:
    """Build the real shadow advisor from explicit, non-production config.

    This factory is intentionally separate from ``build_rolling_dispatch_runtime``:
    the latter remains fail-closed and disabled by default.
    """
    if session is None:
        raise RuntimeConfigurationError("ROLLING_DISPATCH_SESSION_REQUIRED")
    if not isinstance(profile, Mapping):
        raise RuntimeConfigurationError("ROLLING_DISPATCH_ADVISOR_CONFIG_MISSING")
    _require_complete_advisor_profile({"advisor_profile": profile})
    solver_config = dict(profile["solver_config"])
    forecast = HistoricalQuantileForecastProvider(
        min_samples=int(profile.get("minimum_forecast_samples", 3))
    )
    return RollingDispatchAdvisor(
        forecast_provider=forecast,
        capacity_optimizer=CapacityRevenueOptimizer(),
        current_validator=SimulationCurrentAllocationValidator(session),
        economics_version=str(profile["economics_version"]),
        business_contract_version=str(profile["business_contract_version"]),
        solver_config=solver_config,
    )


def build_rolling_dispatch_runtime(
    runtime_config: Mapping[str, Any] | None,
) -> RollingDispatchRuntimeDependencies:
    if not isinstance(runtime_config, Mapping) or "rolling_dispatch_v1" not in runtime_config:
        raise RuntimeConfigurationError("ROLLING_DISPATCH_CONFIG_MISSING")
    config = RollingDispatchRuntimeConfig.from_mapping(runtime_config)
    if config.enabled:
        raw = runtime_config["rolling_dispatch_v1"]
        if not isinstance(raw, Mapping):
            raise RuntimeConfigurationError("ROLLING_DISPATCH_CONFIG_MISSING")
        _require_complete_advisor_profile(raw)
    return RollingDispatchRuntimeDependencies(config=config)


__all__ = [
    "RollingDispatchRuntimeDependencies",
    "RuntimeConfigurationError",
    "build_rolling_dispatch_runtime",
    "build_rolling_dispatch_advisor",
]
