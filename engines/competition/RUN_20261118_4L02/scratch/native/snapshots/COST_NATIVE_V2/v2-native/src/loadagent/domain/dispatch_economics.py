"""Auditable contribution-profit arithmetic for rolling dispatch decisions."""

from __future__ import annotations

from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from src.loadagent.domain.operational_contracts import (
    MoneyAmount,
    ValueStatus,
    canonical_sha256,
)


DISPATCH_ECONOMICS_VERSION = "loadagent-dispatch-economics-v1"
ECONOMIC_COMPONENTS = (
    "revenue",
    "vehicle_cost",
    "cargo_and_vehicle_waiting_cost",
    "delay_and_breach_cost",
    "temporary_vehicle_cost",
    "loading_and_rehandling_cost",
    "attributable_exception_cost",
    "terminal_backlog_cost",
)
_COST_COMPONENTS = ECONOMIC_COMPONENTS[1:]


class DispatchEconomicsError(ValueError):
    """Raised when economic evidence cannot be used unambiguously."""


def _money_dict(value: MoneyAmount) -> dict[str, Any]:
    return {
        "status": value.status.value,
        "amount_yuan": value.amount_yuan,
        "evidence_sha256": value.evidence_sha256,
    }


@dataclass(frozen=True)
class ContributionProfitResult:
    status: str
    components: Mapping[str, MoneyAmount]
    total: MoneyAmount
    missing_fields: tuple[str, ...]
    calculation_sha256: str
    result_sha256: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "components",
            MappingProxyType(dict(self.components)),
        )

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": DISPATCH_ECONOMICS_VERSION,
            "status": self.status,
            "components": {
                name: _money_dict(self.components[name]) for name in ECONOMIC_COMPONENTS
            },
            "total": _money_dict(self.total),
            "missing_fields": list(self.missing_fields),
            "calculation_sha256": self.calculation_sha256,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "result_sha256": self.result_sha256}


def evaluate_contribution_profit(
    *,
    revenue: MoneyAmount,
    vehicle_cost: MoneyAmount,
    cargo_and_vehicle_waiting_cost: MoneyAmount,
    delay_and_breach_cost: MoneyAmount,
    temporary_vehicle_cost: MoneyAmount,
    loading_and_rehandling_cost: MoneyAmount,
    attributable_exception_cost: MoneyAmount,
    terminal_backlog_cost: MoneyAmount,
) -> ContributionProfitResult:
    components = {
        "revenue": revenue,
        "vehicle_cost": vehicle_cost,
        "cargo_and_vehicle_waiting_cost": cargo_and_vehicle_waiting_cost,
        "delay_and_breach_cost": delay_and_breach_cost,
        "temporary_vehicle_cost": temporary_vehicle_cost,
        "loading_and_rehandling_cost": loading_and_rehandling_cost,
        "attributable_exception_cost": attributable_exception_cost,
        "terminal_backlog_cost": terminal_backlog_cost,
    }
    for name, value in components.items():
        if not isinstance(value, MoneyAmount):
            raise DispatchEconomicsError(f"economic_component_money_required:{name}")
    for name in _COST_COMPONENTS:
        value = components[name]
        if value.status is ValueStatus.KNOWN and value.arithmetic_value() < 0:
            raise DispatchEconomicsError(f"negative_cost:{name}")

    serialized_components = {name: _money_dict(components[name]) for name in ECONOMIC_COMPONENTS}
    calculation_sha256 = canonical_sha256(
        {
            "contract_version": DISPATCH_ECONOMICS_VERSION,
            "components": serialized_components,
        }
    )
    missing_fields = tuple(
        name for name in ECONOMIC_COMPONENTS if components[name].status is ValueStatus.MISSING
    )
    if missing_fields:
        status = "PROFIT_NOT_DETERMINABLE"
        total = MoneyAmount.missing()
    else:
        amount = components["revenue"].arithmetic_value() - math.fsum(
            components[name].arithmetic_value() for name in _COST_COMPONENTS
        )
        status = "KNOWN"
        total = MoneyAmount.known(round(amount, 2), calculation_sha256)
    result = ContributionProfitResult(
        status=status,
        components=components,
        total=total,
        missing_fields=missing_fields,
        calculation_sha256=calculation_sha256,
        result_sha256="",
    )
    object.__setattr__(result, "result_sha256", canonical_sha256(result.body()))
    return result


@dataclass(frozen=True)
class ProfitOutcome:
    outcome_id: str
    profit_yuan: float
    probability: float

    @classmethod
    def create(
        cls,
        outcome_id: str,
        profit_yuan: float,
        probability: float,
    ) -> "ProfitOutcome":
        resolved_id = str(outcome_id or "").strip()
        if not resolved_id:
            raise DispatchEconomicsError("profit_outcome_id_required")
        if (
            isinstance(profit_yuan, bool)
            or not isinstance(profit_yuan, (int, float))
            or not math.isfinite(float(profit_yuan))
        ):
            raise DispatchEconomicsError("profit_outcome_value_finite_required")
        if (
            isinstance(probability, bool)
            or not isinstance(probability, (int, float))
            or not math.isfinite(float(probability))
        ):
            raise DispatchEconomicsError("profit_outcome_probability_finite_required")
        if not 0.0 <= float(probability) <= 1.0:
            raise DispatchEconomicsError("profit_outcome_probability_out_of_range")
        return cls(resolved_id, float(profit_yuan), float(probability))

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome_id": self.outcome_id,
            "profit_yuan": self.profit_yuan,
            "probability": self.probability,
        }


@dataclass(frozen=True)
class ProfitQuantiles:
    p10_yuan: float
    p50_yuan: float
    p90_yuan: float
    ordered_outcome_ids: tuple[str, ...]
    quantiles_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": DISPATCH_ECONOMICS_VERSION,
            "p10_yuan": self.p10_yuan,
            "p50_yuan": self.p50_yuan,
            "p90_yuan": self.p90_yuan,
            "ordered_outcome_ids": list(self.ordered_outcome_ids),
            "quantiles_sha256": self.quantiles_sha256,
        }


def weighted_profit_quantiles(
    outcomes: Sequence[ProfitOutcome],
) -> ProfitQuantiles:
    try:
        supplied = tuple(outcomes)
    except TypeError as exc:
        raise DispatchEconomicsError("profit_outcomes_required") from exc
    if not supplied:
        raise DispatchEconomicsError("profit_outcomes_required")
    if any(not isinstance(item, ProfitOutcome) for item in supplied):
        raise DispatchEconomicsError("profit_outcome_required")
    ids = tuple(item.outcome_id for item in supplied)
    if len(set(ids)) != len(ids):
        raise DispatchEconomicsError("profit_outcome_id_duplicate")
    if not math.isclose(
        math.fsum(item.probability for item in supplied),
        1.0,
        rel_tol=0.0,
        abs_tol=1e-9,
    ):
        raise DispatchEconomicsError("scenario_probability_sum_invalid")

    ordered = tuple(sorted(supplied, key=lambda item: (item.profit_yuan, item.outcome_id)))

    def quantile(target: float) -> float:
        cumulative = 0.0
        for item in ordered:
            cumulative = math.fsum((cumulative, item.probability))
            if cumulative + 1e-12 >= target:
                return item.profit_yuan
        return ordered[-1].profit_yuan

    body = {
        "contract_version": DISPATCH_ECONOMICS_VERSION,
        "outcomes": [item.to_dict() for item in ordered],
        "p10_yuan": quantile(0.10),
        "p50_yuan": quantile(0.50),
        "p90_yuan": quantile(0.90),
        "ordered_outcome_ids": [item.outcome_id for item in ordered],
    }
    return ProfitQuantiles(
        p10_yuan=body["p10_yuan"],
        p50_yuan=body["p50_yuan"],
        p90_yuan=body["p90_yuan"],
        ordered_outcome_ids=tuple(body["ordered_outcome_ids"]),
        quantiles_sha256=canonical_sha256(body),
    )


__all__ = [
    "DISPATCH_ECONOMICS_VERSION",
    "ECONOMIC_COMPONENTS",
    "ContributionProfitResult",
    "DispatchEconomicsError",
    "ProfitOutcome",
    "ProfitQuantiles",
    "evaluate_contribution_profit",
    "weighted_profit_quantiles",
]
