"""Run rolling dispatch advice against realtime snapshots in shadow mode."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from src.loadagent.domain.decision_snapshot import DecisionSnapshotRecord


@dataclass
class RealtimeRollingShadowService:
    """A cache-backed, read-only adapter around RollingDispatchAdvisor."""

    advisor: Any = None
    horizons_minutes: tuple[int, ...] = (0, 60, 120, 240)
    advisor_factory: Callable[[Any], Any] | None = None
    _cache: dict[str, dict[str, Any]] = field(default_factory=dict, init=False)

    def advise_for_session(self, snapshot: DecisionSnapshotRecord, session: Any) -> dict[str, Any]:
        """Advise using the exact S1 session that produced the snapshot.

        The factory form keeps the realtime run and the shadow validator on the
        same current allocation without changing S1 writeback behavior.
        """
        return self._advise(snapshot, session=session)

    def advise(self, snapshot: DecisionSnapshotRecord) -> dict[str, Any]:
        return self._advise(snapshot)

    def _advise(self, snapshot: DecisionSnapshotRecord, *, session: Any = None) -> dict[str, Any]:
        if not isinstance(snapshot, DecisionSnapshotRecord):
            raise TypeError("decision_snapshot_record_required")
        key = snapshot.snapshot_sha256
        cached = self._cache.get(key)
        if cached is not None:
            return deepcopy(cached)
        try:
            advisor = self.advisor
            if self.advisor_factory is not None:
                if session is None:
                    raise ValueError("realtime_session_required")
                advisor = self.advisor_factory(session)
            if advisor is None or not hasattr(advisor, "advise"):
                raise TypeError("dispatch_advisor_required")
            advice = advisor.advise(snapshot, self.horizons_minutes)
            if not hasattr(advice, "to_dict"):
                raise TypeError("dispatch_advice_result_required")
            advice_payload = advice.to_dict()
            if not isinstance(advice_payload, dict):
                raise TypeError("dispatch_advice_payload_required")
            # Validate the complete immutable advice contract when the real
            # DispatchAdvice payload is returned. A lightweight adapter is
            # not allowed to bypass the source binding requirement.
            from src.loadagent.domain.dispatch_advice import DispatchAdvice

            source_hash = advice_payload.get("source_snapshot_sha256")
            if not source_hash:
                raise ValueError("advice_snapshot_binding_required")
            if source_hash != snapshot.snapshot_sha256:
                raise ValueError("advice_snapshot_binding_mismatch")
            try:
                validated = DispatchAdvice.from_dict(advice_payload)
            except Exception as exc:
                raise ValueError("dispatch_advice_contract_invalid") from exc
            advice_payload = validated.to_dict()
        except Exception as exc:
            result = {
                "status": "ADVICE_BLOCKED",
                "snapshot_sha256": snapshot.snapshot_sha256,
                "reason_code": type(exc).__name__,
                "detail": str(exc),
                "production_release_allowed": False,
            }
            return self._remember(key, result)
        result = {
            "status": "ADVICE_READY",
            "snapshot_sha256": snapshot.snapshot_sha256,
            "advice": advice_payload,
            "production_release_allowed": False,
        }
        return self._remember(key, result)

    def _remember(self, key: str, result: dict[str, Any]) -> dict[str, Any]:
        self._cache[key] = result
        if len(self._cache) > 64:
            self._cache.pop(next(iter(self._cache)))
        return deepcopy(result)

    def clear(self) -> None:
        self._cache.clear()


def build_realtime_shadow_service(
    config: Mapping[str, Any] | None,
) -> RealtimeRollingShadowService | None:
    """Opt-in real advisor; reuse foundation guards and never enable writeback."""
    from src.loadagent.domain.runtime_guardrails import RollingDispatchRuntimeConfig
    from src.loadagent.application.simulation.rolling_dispatch_runtime import (
        build_rolling_dispatch_runtime,
        build_rolling_dispatch_advisor,
    )

    settings = RollingDispatchRuntimeConfig.from_mapping(config)
    if not settings.enabled:
        return None
    root = dict(config or {})
    raw = root.get("rolling_dispatch_v1", root)
    build_rolling_dispatch_runtime({"rolling_dispatch_v1": raw})
    profile = deepcopy(raw["advisor_profile"])
    return RealtimeRollingShadowService(
        advisor_factory=lambda session: build_rolling_dispatch_advisor(
            session=session, profile=profile
        ),
        horizons_minutes=settings.horizons_minutes,
    )


__all__ = ["RealtimeRollingShadowService", "build_realtime_shadow_service"]
