"""Causal aggregate forecasts for rolling dispatch decisions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
import re
from typing import Any, Mapping, Protocol, Sequence

from src.loadagent.domain.dispatch_advice import ASSURANCE_LABELS
from src.loadagent.domain.operational_contracts import canonical_sha256


FORECAST_SCENARIO_VERSION = "loadagent-forecast-scenario-v1"
FORECAST_SCENARIO_SET_VERSION = "loadagent-forecast-scenario-set-v1"
HISTORICAL_QUANTILE_MODEL_VERSION = "historical-quantile-forecast-v1"
HISTORICAL_QUANTILE_FEATURE_VERSION = "cargo-ready-lane-weekday-quarter-hour-v1"

_FORECAST_STATUSES = {"FORECAST_READY", "FORECAST_NOT_READY"}
_QUANTILE_LABELS = ("P10", "P50", "P90")
_QUANTILE_PROBABILITIES = {"P10": 0.1, "P50": 0.8, "P90": 0.1}
_EVIDENCE_LABELS = {
    "NON_ENTERPRISE_FIXTURE",
    "HISTORICAL_REPLAY",
    "SHADOW_TRIAL",
    "FIELD_EXECUTED",
}
_SHA256_PATTERN = re.compile(r"^[A-Fa-f0-9]{64}$")
_OBSERVATION_FIELDS = frozenset(
    {
        "observation_id",
        "lane_id",
        "observed_at",
        "order_created_at",
        "cargo_ready_at",
        "window_minutes",
        "service_level",
        "cargo_category",
        "cargo_count",
        "volume_m3",
        "weight_kg",
        "revenue_yuan",
        "urgent_cargo_count",
        "deadline_within_window_count",
        "vehicle_available",
    }
)


class ForecastContractError(ValueError):
    """Raised when a forecast would be non-causal or unverifiable."""


class ForecastScenarioProvider(Protocol):
    def forecast(
        self,
        *,
        history: Sequence[Mapping[str, Any]],
        lane_id: str,
        decision_at: datetime,
        horizons_minutes: Sequence[int],
    ) -> "ForecastScenarioSet": ...


def _required_text(value: Any, reason: str) -> str:
    result = str(value or "").strip()
    if not result:
        raise ForecastContractError(reason)
    return result


def _aware_time(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        result = value
    else:
        try:
            result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise ForecastContractError(f"{field}_invalid") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ForecastContractError(f"{field}_timezone_required")
    return result


def _sha256(value: Any, reason: str) -> str:
    result = str(value or "").strip()
    if not _SHA256_PATTERN.fullmatch(result):
        raise ForecastContractError(reason)
    return result.upper()


def _non_negative_integer(value: Any, reason: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ForecastContractError(reason)
    return value


def _positive_integer(value: Any, reason: str) -> int:
    result = _non_negative_integer(value, reason)
    if result == 0:
        raise ForecastContractError(reason)
    return result


def _non_negative_number(value: Any, reason: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ForecastContractError(reason)
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise ForecastContractError(reason)
    return result


def _probability(value: Any, reason: str) -> float:
    result = _non_negative_number(value, reason)
    if result > 1.0:
        raise ForecastContractError(reason)
    return result


def _unique_sorted_text(values: Sequence[Any], reason: str) -> tuple[str, ...]:
    try:
        result = tuple(sorted(_required_text(value, reason) for value in values))
    except TypeError as exc:
        raise ForecastContractError(reason) from exc
    if len(set(result)) != len(result):
        raise ForecastContractError(reason)
    return result


def _normalized_horizons(values: Sequence[int]) -> tuple[int, ...]:
    if isinstance(values, (str, bytes)):
        raise ForecastContractError("forecast_horizons_invalid")
    try:
        horizons = tuple(values)
    except TypeError as exc:
        raise ForecastContractError("forecast_horizons_invalid") from exc
    if not horizons:
        raise ForecastContractError("forecast_horizons_invalid")
    if any(
        isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in horizons
    ):
        raise ForecastContractError("forecast_horizons_invalid")
    if len(set(horizons)) != len(horizons):
        raise ForecastContractError("forecast_horizons_invalid")
    return tuple(sorted(horizons))


def _model_sha256(
    *,
    model_version: str,
    feature_version: str,
    minimum_sample_size: int,
) -> str:
    return canonical_sha256(
        {
            "model_version": model_version,
            "feature_version": feature_version,
            "minimum_sample_size": minimum_sample_size,
            "quantile_probabilities": _QUANTILE_PROBABILITIES,
            "low_scenario_policy": "ZERO_ARRIVAL_BASELINE",
        }
    )


@dataclass(frozen=True)
class ForecastScenario:
    scenario_id: str
    horizon_minutes: int
    quantile_label: str
    probability: float
    forecast_bucket_key: str
    forecast_cargo_count: int
    forecast_volume_m3: float
    forecast_weight_kg: float
    forecast_revenue_yuan: float
    urgent_cargo_count: int
    deadline_within_window_count: int
    vehicle_available_probability: float
    forecast_scenario_sha256: str

    @classmethod
    def create(
        cls,
        *,
        scenario_id: str,
        horizon_minutes: int,
        quantile_label: str,
        probability: float,
        forecast_bucket_key: str,
        forecast_cargo_count: int,
        forecast_volume_m3: float,
        forecast_weight_kg: float,
        forecast_revenue_yuan: float,
        urgent_cargo_count: int,
        deadline_within_window_count: int,
        vehicle_available_probability: float,
    ) -> "ForecastScenario":
        horizon = _positive_integer(
            horizon_minutes,
            "forecast_horizon_positive_integer_required",
        )
        label = str(quantile_label or "").strip().upper()
        if label not in _QUANTILE_LABELS:
            raise ForecastContractError("forecast_quantile_label_invalid")
        cargo_count = _non_negative_integer(
            forecast_cargo_count,
            "forecast_cargo_count_non_negative_integer_required",
        )
        urgent_count = _non_negative_integer(
            urgent_cargo_count,
            "forecast_urgent_count_non_negative_integer_required",
        )
        deadline_count = _non_negative_integer(
            deadline_within_window_count,
            "forecast_deadline_count_non_negative_integer_required",
        )
        if urgent_count > cargo_count:
            raise ForecastContractError("forecast_urgent_count_exceeds_total")
        if deadline_count > cargo_count:
            raise ForecastContractError("forecast_deadline_count_exceeds_total")
        body = {
            "contract_version": FORECAST_SCENARIO_VERSION,
            "scenario_id": _required_text(
                scenario_id,
                "forecast_scenario_id_required",
            ),
            "horizon_minutes": horizon,
            "quantile_label": label,
            "probability": _probability(
                probability,
                "forecast_probability_out_of_range",
            ),
            "forecast_bucket_key": _required_text(
                forecast_bucket_key,
                "forecast_bucket_key_required",
            ),
            "forecast_cargo_count": cargo_count,
            "forecast_volume_m3": _non_negative_number(
                forecast_volume_m3,
                "forecast_volume_non_negative_number_required",
            ),
            "forecast_weight_kg": _non_negative_number(
                forecast_weight_kg,
                "forecast_weight_non_negative_number_required",
            ),
            "forecast_revenue_yuan": _non_negative_number(
                forecast_revenue_yuan,
                "forecast_revenue_non_negative_number_required",
            ),
            "urgent_cargo_count": urgent_count,
            "deadline_within_window_count": deadline_count,
            "vehicle_available_probability": _probability(
                vehicle_available_probability,
                "vehicle_available_probability_out_of_range",
            ),
        }
        return cls(
            scenario_id=body["scenario_id"],
            horizon_minutes=horizon,
            quantile_label=label,
            probability=body["probability"],
            forecast_bucket_key=body["forecast_bucket_key"],
            forecast_cargo_count=cargo_count,
            forecast_volume_m3=body["forecast_volume_m3"],
            forecast_weight_kg=body["forecast_weight_kg"],
            forecast_revenue_yuan=body["forecast_revenue_yuan"],
            urgent_cargo_count=urgent_count,
            deadline_within_window_count=deadline_count,
            vehicle_available_probability=body["vehicle_available_probability"],
            forecast_scenario_sha256=canonical_sha256(body),
        )

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": FORECAST_SCENARIO_VERSION,
            "scenario_id": self.scenario_id,
            "horizon_minutes": self.horizon_minutes,
            "quantile_label": self.quantile_label,
            "probability": self.probability,
            "forecast_bucket_key": self.forecast_bucket_key,
            "forecast_cargo_count": self.forecast_cargo_count,
            "forecast_volume_m3": self.forecast_volume_m3,
            "forecast_weight_kg": self.forecast_weight_kg,
            "forecast_revenue_yuan": self.forecast_revenue_yuan,
            "urgent_cargo_count": self.urgent_cargo_count,
            "deadline_within_window_count": self.deadline_within_window_count,
            "vehicle_available_probability": self.vehicle_available_probability,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.body(),
            "forecast_scenario_sha256": self.forecast_scenario_sha256,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ForecastScenario":
        if not isinstance(value, Mapping):
            raise ForecastContractError("forecast_scenario_mapping_required")
        raw = dict(value)
        stored_hash = str(raw.pop("forecast_scenario_sha256", ""))
        if canonical_sha256(raw) != stored_hash:
            raise ForecastContractError("forecast_scenario_hash_mismatch")
        if raw.get("contract_version") != FORECAST_SCENARIO_VERSION:
            raise ForecastContractError("forecast_scenario_contract_version_invalid")
        result = cls.create(
            scenario_id=raw.get("scenario_id"),
            horizon_minutes=raw.get("horizon_minutes"),
            quantile_label=raw.get("quantile_label"),
            probability=raw.get("probability"),
            forecast_bucket_key=raw.get("forecast_bucket_key"),
            forecast_cargo_count=raw.get("forecast_cargo_count"),
            forecast_volume_m3=raw.get("forecast_volume_m3"),
            forecast_weight_kg=raw.get("forecast_weight_kg"),
            forecast_revenue_yuan=raw.get("forecast_revenue_yuan"),
            urgent_cargo_count=raw.get("urgent_cargo_count"),
            deadline_within_window_count=raw.get("deadline_within_window_count"),
            vehicle_available_probability=raw.get("vehicle_available_probability"),
        )
        if result.to_dict() != dict(value):
            raise ForecastContractError("forecast_scenario_contract_mismatch")
        return result


@dataclass(frozen=True)
class ForecastScenarioSet:
    status: str
    lane_id: str
    decision_at: datetime
    training_cutoff_at: datetime | None
    horizons_minutes: tuple[int, ...]
    model_version: str
    feature_version: str
    minimum_sample_size: int
    model_sha256: str
    input_sha256: str
    sample_size: int
    missing_rate: float
    calibration_status: str
    calibration_sample_size: int
    calibration_mean_absolute_error: float | None
    scenarios: tuple[ForecastScenario, ...]
    reason_codes: tuple[str, ...]
    evidence_label: str
    assurance_labels: tuple[str, ...]
    optimization_status: str
    production_release_allowed: bool
    forecast_scenario_set_sha256: str

    @classmethod
    def create(
        cls,
        *,
        status: str,
        lane_id: str,
        decision_at: datetime,
        training_cutoff_at: datetime | None,
        horizons_minutes: Sequence[int],
        model_version: str,
        feature_version: str,
        minimum_sample_size: int,
        model_sha256: str,
        input_sha256: str,
        sample_size: int,
        missing_rate: float,
        calibration_status: str,
        calibration_sample_size: int,
        calibration_mean_absolute_error: float | None,
        scenarios: Sequence[ForecastScenario],
        reason_codes: Sequence[str],
        evidence_label: str,
    ) -> "ForecastScenarioSet":
        resolved_status = str(status or "").strip().upper()
        if resolved_status not in _FORECAST_STATUSES:
            raise ForecastContractError("forecast_status_invalid")
        decision = _aware_time(decision_at, "decision_at")
        cutoff = (
            None
            if training_cutoff_at is None
            else _aware_time(training_cutoff_at, "training_cutoff_at")
        )
        if cutoff is not None and cutoff >= decision:
            raise ForecastContractError("future_information_leakage")
        horizons = _normalized_horizons(horizons_minutes)
        minimum = _positive_integer(
            minimum_sample_size,
            "minimum_sample_size_positive_integer_required",
        )
        sample_count = _non_negative_integer(
            sample_size,
            "forecast_sample_size_non_negative_integer_required",
        )
        resolved_missing_rate = _probability(
            missing_rate,
            "forecast_missing_rate_out_of_range",
        )
        calibration = str(calibration_status or "").strip().upper()
        if calibration not in {"NOT_RUN", "CALIBRATED"}:
            raise ForecastContractError("forecast_calibration_status_invalid")
        calibration_count = _non_negative_integer(
            calibration_sample_size,
            "forecast_calibration_sample_size_invalid",
        )
        calibration_error = None
        if calibration_mean_absolute_error is not None:
            calibration_error = _non_negative_number(
                calibration_mean_absolute_error,
                "forecast_calibration_error_invalid",
            )
        if calibration == "NOT_RUN" and (calibration_count != 0 or calibration_error is not None):
            raise ForecastContractError("forecast_calibration_not_run_values_invalid")
        if calibration == "CALIBRATED" and (calibration_count == 0 or calibration_error is None):
            raise ForecastContractError("forecast_calibration_values_required")
        try:
            supplied_scenarios = tuple(scenarios)
        except TypeError as exc:
            raise ForecastContractError("forecast_scenario_required") from exc
        if any(not isinstance(item, ForecastScenario) for item in supplied_scenarios):
            raise ForecastContractError("forecast_scenario_required")
        quantile_rank = {label: index for index, label in enumerate(_QUANTILE_LABELS)}
        resolved_scenarios = tuple(
            sorted(
                supplied_scenarios,
                key=lambda item: (
                    item.horizon_minutes,
                    quantile_rank[item.quantile_label],
                    item.scenario_id,
                ),
            )
        )
        scenario_ids = tuple(item.scenario_id for item in resolved_scenarios)
        if len(set(scenario_ids)) != len(scenario_ids):
            raise ForecastContractError("forecast_scenario_id_duplicate")
        reasons = _unique_sorted_text(
            reason_codes,
            "forecast_reason_codes_invalid",
        )
        if resolved_status == "FORECAST_READY":
            if cutoff is None:
                raise ForecastContractError("training_cutoff_required")
            if sample_count < minimum:
                raise ForecastContractError("forecast_sample_size_insufficient")
            if reasons:
                raise ForecastContractError("ready_forecast_reason_codes_forbidden")
            cls._validate_ready_scenarios(resolved_scenarios, horizons)
        else:
            if resolved_scenarios:
                raise ForecastContractError("not_ready_scenarios_forbidden")
            if not reasons:
                raise ForecastContractError("not_ready_reason_code_required")
        resolved_model_version = _required_text(
            model_version,
            "forecast_model_version_required",
        )
        resolved_feature_version = _required_text(
            feature_version,
            "forecast_feature_version_required",
        )
        resolved_model_hash = _sha256(
            model_sha256,
            "forecast_model_sha256_invalid",
        )
        expected_model_hash = _model_sha256(
            model_version=resolved_model_version,
            feature_version=resolved_feature_version,
            minimum_sample_size=minimum,
        )
        if resolved_model_hash != expected_model_hash:
            raise ForecastContractError("forecast_model_hash_mismatch")
        label = str(evidence_label or "").strip().upper()
        if label not in _EVIDENCE_LABELS:
            raise ForecastContractError("forecast_evidence_label_invalid")
        body = {
            "contract_version": FORECAST_SCENARIO_SET_VERSION,
            "status": resolved_status,
            "lane_id": _required_text(lane_id, "forecast_lane_id_required"),
            "decision_at": decision.isoformat(),
            "training_cutoff_at": None if cutoff is None else cutoff.isoformat(),
            "horizons_minutes": list(horizons),
            "model_version": resolved_model_version,
            "feature_version": resolved_feature_version,
            "minimum_sample_size": minimum,
            "model_sha256": resolved_model_hash,
            "input_sha256": _sha256(
                input_sha256,
                "forecast_input_sha256_invalid",
            ),
            "sample_size": sample_count,
            "missing_rate": resolved_missing_rate,
            "calibration_status": calibration,
            "calibration_sample_size": calibration_count,
            "calibration_mean_absolute_error": calibration_error,
            "scenarios": [item.to_dict() for item in resolved_scenarios],
            "reason_codes": list(reasons),
            "evidence_label": label,
            "assurance_labels": list(ASSURANCE_LABELS),
            "optimization_status": "BLOCKED_DATA_ACCESS",
            "production_release_allowed": False,
        }
        return cls(
            status=resolved_status,
            lane_id=body["lane_id"],
            decision_at=decision,
            training_cutoff_at=cutoff,
            horizons_minutes=horizons,
            model_version=resolved_model_version,
            feature_version=resolved_feature_version,
            minimum_sample_size=minimum,
            model_sha256=resolved_model_hash,
            input_sha256=body["input_sha256"],
            sample_size=sample_count,
            missing_rate=resolved_missing_rate,
            calibration_status=calibration,
            calibration_sample_size=calibration_count,
            calibration_mean_absolute_error=calibration_error,
            scenarios=resolved_scenarios,
            reason_codes=reasons,
            evidence_label=label,
            assurance_labels=ASSURANCE_LABELS,
            optimization_status="BLOCKED_DATA_ACCESS",
            production_release_allowed=False,
            forecast_scenario_set_sha256=canonical_sha256(body),
        )

    @staticmethod
    def _validate_ready_scenarios(
        scenarios: tuple[ForecastScenario, ...],
        horizons: tuple[int, ...],
    ) -> None:
        if {item.horizon_minutes for item in scenarios} != set(horizons):
            raise ForecastContractError("forecast_scenario_horizons_mismatch")
        ordered_fields = (
            "forecast_cargo_count",
            "forecast_volume_m3",
            "forecast_weight_kg",
            "forecast_revenue_yuan",
            "urgent_cargo_count",
            "deadline_within_window_count",
        )
        for horizon in horizons:
            rows = tuple(item for item in scenarios if item.horizon_minutes == horizon)
            if tuple(item.quantile_label for item in rows) != _QUANTILE_LABELS:
                raise ForecastContractError("forecast_quantile_scenarios_incomplete")
            if not math.isclose(
                sum(item.probability for item in rows),
                1.0,
                rel_tol=0.0,
                abs_tol=1e-9,
            ):
                raise ForecastContractError("forecast_probability_not_closed")
            for field in ordered_fields:
                values = tuple(getattr(item, field) for item in rows)
                if not values[0] <= values[1] <= values[2]:
                    raise ForecastContractError("forecast_quantiles_out_of_order")

    def body(self) -> dict[str, Any]:
        return {
            "contract_version": FORECAST_SCENARIO_SET_VERSION,
            "status": self.status,
            "lane_id": self.lane_id,
            "decision_at": self.decision_at.isoformat(),
            "training_cutoff_at": (
                None if self.training_cutoff_at is None else self.training_cutoff_at.isoformat()
            ),
            "horizons_minutes": list(self.horizons_minutes),
            "model_version": self.model_version,
            "feature_version": self.feature_version,
            "minimum_sample_size": self.minimum_sample_size,
            "model_sha256": self.model_sha256,
            "input_sha256": self.input_sha256,
            "sample_size": self.sample_size,
            "missing_rate": self.missing_rate,
            "calibration_status": self.calibration_status,
            "calibration_sample_size": self.calibration_sample_size,
            "calibration_mean_absolute_error": (self.calibration_mean_absolute_error),
            "scenarios": [item.to_dict() for item in self.scenarios],
            "reason_codes": list(self.reason_codes),
            "evidence_label": self.evidence_label,
            "assurance_labels": list(self.assurance_labels),
            "optimization_status": self.optimization_status,
            "production_release_allowed": self.production_release_allowed,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.body(),
            "forecast_scenario_set_sha256": self.forecast_scenario_set_sha256,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ForecastScenarioSet":
        if not isinstance(value, Mapping):
            raise ForecastContractError("forecast_scenario_set_mapping_required")
        raw = dict(value)
        stored_hash = str(raw.pop("forecast_scenario_set_sha256", ""))
        if canonical_sha256(raw) != stored_hash:
            raise ForecastContractError("forecast_scenario_set_hash_mismatch")
        if raw.get("contract_version") != FORECAST_SCENARIO_SET_VERSION:
            raise ForecastContractError("forecast_contract_version_invalid")
        if tuple(raw.get("assurance_labels") or ()) != ASSURANCE_LABELS:
            raise ForecastContractError("forecast_assurance_labels_invalid")
        if raw.get("optimization_status") != "BLOCKED_DATA_ACCESS":
            raise ForecastContractError("forecast_optimization_status_invalid")
        if raw.get("production_release_allowed") is not False:
            raise ForecastContractError("forecast_production_release_must_be_false")
        result = cls.create(
            status=raw.get("status"),
            lane_id=raw.get("lane_id"),
            decision_at=raw.get("decision_at"),
            training_cutoff_at=raw.get("training_cutoff_at"),
            horizons_minutes=raw.get("horizons_minutes") or (),
            model_version=raw.get("model_version"),
            feature_version=raw.get("feature_version"),
            minimum_sample_size=raw.get("minimum_sample_size"),
            model_sha256=raw.get("model_sha256"),
            input_sha256=raw.get("input_sha256"),
            sample_size=raw.get("sample_size"),
            missing_rate=raw.get("missing_rate"),
            calibration_status=raw.get("calibration_status"),
            calibration_sample_size=raw.get("calibration_sample_size"),
            calibration_mean_absolute_error=raw.get("calibration_mean_absolute_error"),
            scenarios=tuple(
                ForecastScenario.from_dict(item) for item in raw.get("scenarios") or ()
            ),
            reason_codes=raw.get("reason_codes") or (),
            evidence_label=raw.get("evidence_label"),
        )
        if result.to_dict() != dict(value):
            raise ForecastContractError("forecast_scenario_set_contract_mismatch")
        return result


class HistoricalQuantileForecastProvider:
    """Explainable lane/time-bucket baseline using only prior observations."""

    def __init__(self, *, min_samples: int = 3) -> None:
        self.min_samples = _positive_integer(
            min_samples,
            "minimum_sample_size_positive_integer_required",
        )

    def forecast(
        self,
        *,
        history: Sequence[Mapping[str, Any]],
        lane_id: str,
        decision_at: datetime,
        horizons_minutes: Sequence[int],
    ) -> ForecastScenarioSet:
        lane = _required_text(lane_id, "forecast_lane_id_required")
        decision = _aware_time(decision_at, "decision_at")
        horizons = _normalized_horizons(horizons_minutes)
        normalized = self._normalize_history(history, decision_at=decision)
        training_cutoff = max(item["observed_at"] for item in normalized) if normalized else None
        decision_bucket = decision.hour * 4 + decision.minute // 15
        matched = tuple(
            item
            for item in normalized
            if item["lane_id"] == lane
            and item["cargo_ready_at"].astimezone(decision.tzinfo).weekday() == decision.weekday()
            and (
                item["cargo_ready_at"].astimezone(decision.tzinfo).hour * 4
                + item["cargo_ready_at"].astimezone(decision.tzinfo).minute // 15
            )
            == decision_bucket
        )
        input_sha256 = canonical_sha256(
            {
                "lane_id": lane,
                "decision_at": decision.isoformat(),
                "horizons_minutes": list(horizons),
                "history": [
                    self._observation_body(item)
                    for item in sorted(
                        normalized,
                        key=lambda row: row["observation_id"],
                    )
                ],
            }
        )
        model_sha256 = _model_sha256(
            model_version=HISTORICAL_QUANTILE_MODEL_VERSION,
            feature_version=HISTORICAL_QUANTILE_FEATURE_VERSION,
            minimum_sample_size=self.min_samples,
        )
        if len(matched) < self.min_samples:
            return ForecastScenarioSet.create(
                status="FORECAST_NOT_READY",
                lane_id=lane,
                decision_at=decision,
                training_cutoff_at=training_cutoff,
                horizons_minutes=horizons,
                model_version=HISTORICAL_QUANTILE_MODEL_VERSION,
                feature_version=HISTORICAL_QUANTILE_FEATURE_VERSION,
                minimum_sample_size=self.min_samples,
                model_sha256=model_sha256,
                input_sha256=input_sha256,
                sample_size=len(matched),
                missing_rate=0.0,
                calibration_status="NOT_RUN",
                calibration_sample_size=0,
                calibration_mean_absolute_error=None,
                scenarios=(),
                reason_codes=("INSUFFICIENT_MATCHED_HISTORY",),
                evidence_label="NON_ENTERPRISE_FIXTURE",
            )
        scenarios = tuple(
            scenario
            for horizon in horizons
            for scenario in self._scenarios_for_horizon(
                matched,
                lane_id=lane,
                decision_at=decision,
                horizon_minutes=horizon,
                input_sha256=input_sha256,
            )
        )
        return ForecastScenarioSet.create(
            status="FORECAST_READY",
            lane_id=lane,
            decision_at=decision,
            training_cutoff_at=training_cutoff,
            horizons_minutes=horizons,
            model_version=HISTORICAL_QUANTILE_MODEL_VERSION,
            feature_version=HISTORICAL_QUANTILE_FEATURE_VERSION,
            minimum_sample_size=self.min_samples,
            model_sha256=model_sha256,
            input_sha256=input_sha256,
            sample_size=len(matched),
            missing_rate=0.0,
            calibration_status="NOT_RUN",
            calibration_sample_size=0,
            calibration_mean_absolute_error=None,
            scenarios=scenarios,
            reason_codes=(),
            evidence_label="NON_ENTERPRISE_FIXTURE",
        )

    @staticmethod
    def _normalize_history(
        history: Sequence[Mapping[str, Any]],
        *,
        decision_at: datetime,
    ) -> tuple[dict[str, Any], ...]:
        if isinstance(history, (str, bytes)):
            raise ForecastContractError("forecast_history_sequence_required")
        try:
            rows = tuple(history)
        except TypeError as exc:
            raise ForecastContractError("forecast_history_sequence_required") from exc
        normalized: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for value in rows:
            if not isinstance(value, Mapping):
                raise ForecastContractError("forecast_observation_mapping_required")
            raw = dict(value)
            if set(raw) != _OBSERVATION_FIELDS:
                raise ForecastContractError("forecast_observation_fields_invalid")
            observation_id = _required_text(
                raw.get("observation_id"),
                "observation_id_required",
            )
            if observation_id in seen_ids:
                raise ForecastContractError("observation_id_duplicate")
            seen_ids.add(observation_id)
            observed_at = _aware_time(raw.get("observed_at"), "observed_at")
            order_created_at = _aware_time(
                raw.get("order_created_at"),
                "order_created_at",
            )
            cargo_ready_at = _aware_time(
                raw.get("cargo_ready_at"),
                "cargo_ready_at",
            )
            if (
                observed_at >= decision_at
                or order_created_at >= decision_at
                or cargo_ready_at >= decision_at
            ):
                raise ForecastContractError("future_information_leakage")
            if order_created_at > cargo_ready_at:
                raise ForecastContractError("order_created_after_cargo_ready")
            if observed_at < cargo_ready_at:
                raise ForecastContractError("observation_before_cargo_ready")
            cargo_count = _non_negative_integer(
                raw.get("cargo_count"),
                "cargo_count_non_negative_integer_required",
            )
            urgent_count = _non_negative_integer(
                raw.get("urgent_cargo_count"),
                "urgent_cargo_count_non_negative_integer_required",
            )
            deadline_count = _non_negative_integer(
                raw.get("deadline_within_window_count"),
                "deadline_count_non_negative_integer_required",
            )
            if urgent_count > cargo_count:
                raise ForecastContractError("urgent_cargo_count_exceeds_total")
            if deadline_count > cargo_count:
                raise ForecastContractError("deadline_count_exceeds_total")
            vehicle_available = raw.get("vehicle_available")
            if not isinstance(vehicle_available, bool):
                raise ForecastContractError("vehicle_available_boolean_required")
            normalized.append(
                {
                    "observation_id": observation_id,
                    "lane_id": _required_text(raw.get("lane_id"), "lane_id_required"),
                    "observed_at": observed_at,
                    "order_created_at": order_created_at,
                    "cargo_ready_at": cargo_ready_at,
                    "window_minutes": _positive_integer(
                        raw.get("window_minutes"),
                        "window_minutes_positive_integer_required",
                    ),
                    "service_level": _required_text(
                        raw.get("service_level"),
                        "service_level_required",
                    ),
                    "cargo_category": _required_text(
                        raw.get("cargo_category"),
                        "cargo_category_required",
                    ),
                    "cargo_count": cargo_count,
                    "volume_m3": _non_negative_number(
                        raw.get("volume_m3"),
                        "volume_m3_non_negative_number_required",
                    ),
                    "weight_kg": _non_negative_number(
                        raw.get("weight_kg"),
                        "weight_kg_non_negative_number_required",
                    ),
                    "revenue_yuan": _non_negative_number(
                        raw.get("revenue_yuan"),
                        "revenue_yuan_non_negative_number_required",
                    ),
                    "urgent_cargo_count": urgent_count,
                    "deadline_within_window_count": deadline_count,
                    "vehicle_available": vehicle_available,
                }
            )
        return tuple(normalized)

    @staticmethod
    def _observation_body(value: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "observation_id": value["observation_id"],
            "lane_id": value["lane_id"],
            "observed_at": value["observed_at"].isoformat(),
            "order_created_at": value["order_created_at"].isoformat(),
            "cargo_ready_at": value["cargo_ready_at"].isoformat(),
            "window_minutes": value["window_minutes"],
            "service_level": value["service_level"],
            "cargo_category": value["cargo_category"],
            "cargo_count": value["cargo_count"],
            "volume_m3": value["volume_m3"],
            "weight_kg": value["weight_kg"],
            "revenue_yuan": value["revenue_yuan"],
            "urgent_cargo_count": value["urgent_cargo_count"],
            "deadline_within_window_count": value["deadline_within_window_count"],
            "vehicle_available": value["vehicle_available"],
        }

    @staticmethod
    def _scenarios_for_horizon(
        rows: Sequence[Mapping[str, Any]],
        *,
        lane_id: str,
        decision_at: datetime,
        horizon_minutes: int,
        input_sha256: str,
    ) -> tuple[ForecastScenario, ...]:
        scaled: dict[str, list[float]] = {
            "cargo_count": [],
            "volume_m3": [],
            "weight_kg": [],
            "revenue_yuan": [],
            "urgent_cargo_count": [],
            "deadline_within_window_count": [],
        }
        for row in rows:
            scale = horizon_minutes / row["window_minutes"]
            for field in scaled:
                scaled[field].append(float(row[field]) * scale)
        vehicle_probability = round(
            sum(1 for row in rows if row["vehicle_available"]) / len(rows),
            6,
        )
        bucket = decision_at.hour * 4 + decision_at.minute // 15
        bucket_key = (
            f"{lane_id}|WD{decision_at.weekday()}|QB{bucket:02d}|"
            f"SL_ALL|CAT_ALL|H{horizon_minutes:04d}"
        )
        scenarios: list[ForecastScenario] = []
        for label in _QUANTILE_LABELS:
            if label == "P10":
                values = {field: 0.0 for field in scaled}
            else:
                quantile = 0.5 if label == "P50" else 0.9
                values = {field: _nearest_rank(items, quantile) for field, items in scaled.items()}
            cargo_count = int(round(values["cargo_count"]))
            urgent_count = min(
                cargo_count,
                int(round(values["urgent_cargo_count"])),
            )
            deadline_count = min(
                cargo_count,
                int(round(values["deadline_within_window_count"])),
            )
            scenario_id = (
                f"FS-{horizon_minutes:04d}-{label}-"
                f"{canonical_sha256({'input_sha256': input_sha256, 'horizon': horizon_minutes, 'quantile': label})[:12]}"
            )
            scenarios.append(
                ForecastScenario.create(
                    scenario_id=scenario_id,
                    horizon_minutes=horizon_minutes,
                    quantile_label=label,
                    probability=_QUANTILE_PROBABILITIES[label],
                    forecast_bucket_key=bucket_key,
                    forecast_cargo_count=cargo_count,
                    forecast_volume_m3=round(values["volume_m3"], 6),
                    forecast_weight_kg=round(values["weight_kg"], 6),
                    forecast_revenue_yuan=round(values["revenue_yuan"], 6),
                    urgent_cargo_count=urgent_count,
                    deadline_within_window_count=deadline_count,
                    vehicle_available_probability=vehicle_probability,
                )
            )
        return tuple(scenarios)


def _nearest_rank(values: Sequence[float], quantile: float) -> float:
    ordered = sorted(float(value) for value in values)
    index = max(0, math.ceil(quantile * len(ordered)) - 1)
    return ordered[index]


__all__ = [
    "FORECAST_SCENARIO_SET_VERSION",
    "FORECAST_SCENARIO_VERSION",
    "ForecastContractError",
    "ForecastScenario",
    "ForecastScenarioProvider",
    "ForecastScenarioSet",
    "HistoricalQuantileForecastProvider",
]
