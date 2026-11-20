"""Fail-closed runtime contract for the data-ready decision path."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, NoReturn


DATA_READY_RUNTIME_VERSION = "loadagent-data-ready-runtime-v1"
ROLLING_DISPATCH_RUNTIME_VERSION = "loadagent-rolling-dispatch-runtime-v1"


class RuntimeContractError(ValueError):
    """Raised when a runtime configuration weakens a foundation-stage gate."""


class WritebackBlockedError(PermissionError):
    """A write-back attempt rejected by the read-only runtime."""

    def __init__(self, audit_event: Mapping[str, Any]) -> None:
        self.audit_event = dict(audit_event)
        super().__init__(str(self.audit_event["reason_code"]))


@dataclass(frozen=True)
class DataReadyRuntimeConfig:
    enabled: bool = False
    decision_mode: str = "shadow"
    writeback_enabled: bool = False
    solver_effect_mode: str = "adapter_only"
    optimization_gate: str = "BLOCKED_DATA_ACCESS"

    @classmethod
    def from_mapping(cls, config: Mapping[str, Any] | None) -> "DataReadyRuntimeConfig":
        root = dict(config or {})
        raw = root.get("data_ready_v1", root)
        if not isinstance(raw, Mapping):
            raise RuntimeContractError("data_ready_v1_object_required")
        enabled = raw.get("enabled", False)
        writeback = raw.get("writeback_enabled", False)
        if not isinstance(enabled, bool):
            raise RuntimeContractError("enabled_boolean_required")
        if not isinstance(writeback, bool):
            raise RuntimeContractError("writeback_enabled_boolean_required")
        result = cls(
            enabled=enabled,
            decision_mode=str(raw.get("decision_mode", "shadow")).strip().lower(),
            writeback_enabled=writeback,
            solver_effect_mode=str(raw.get("solver_effect_mode", "adapter_only")).strip().lower(),
            optimization_gate=str(raw.get("optimization_gate", "BLOCKED_DATA_ACCESS"))
            .strip()
            .upper(),
        )
        result.assert_foundation_safe()
        return result

    def assert_foundation_safe(self) -> None:
        if self.decision_mode != "shadow":
            raise RuntimeContractError("decision_mode_must_be_shadow")
        if self.writeback_enabled:
            raise RuntimeContractError("writeback_must_remain_disabled")
        if self.solver_effect_mode != "adapter_only":
            raise RuntimeContractError("solver_effect_mode_must_be_adapter_only")
        if self.optimization_gate != "BLOCKED_DATA_ACCESS":
            raise RuntimeContractError("optimization_gate_must_remain_blocked")

    def status(self) -> dict[str, Any]:
        self.assert_foundation_safe()
        return {
            "contract_version": DATA_READY_RUNTIME_VERSION,
            "status": "SHADOW_READY" if self.enabled else "FEATURE_DISABLED",
            "enabled": self.enabled,
            "decision_mode": self.decision_mode,
            "writeback_enabled": self.writeback_enabled,
            "solver_effect_mode": self.solver_effect_mode,
            "optimization_gate": self.optimization_gate,
            "production_release_allowed": False,
        }

    def reject_writeback(
        self,
        *,
        operation: str,
        target_system: str,
        actor_id: str,
        occurred_at: datetime | None = None,
    ) -> NoReturn:
        timestamp = occurred_at or datetime.now(timezone.utc)
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise RuntimeContractError("occurred_at_timezone_required")
        raise WritebackBlockedError(
            {
                "contract_version": DATA_READY_RUNTIME_VERSION,
                "event_type": "WRITEBACK_BLOCKED",
                "operation": str(operation).strip() or "UNKNOWN",
                "target_system": str(target_system).strip().upper() or "UNKNOWN",
                "actor_id": str(actor_id).strip() or "UNKNOWN",
                "occurred_at": timestamp.isoformat(),
                "reason_code": "DATA_READY_PATH_READ_ONLY",
                "production_state": "NO_GO",
            }
        )


@dataclass(frozen=True)
class RollingDispatchRuntimeConfig:
    enabled: bool = False
    mode: str = "shadow"
    heartbeat_minutes: int = 15
    horizons_minutes: tuple[int, ...] = (0, 60, 120, 240)
    writeback_enabled: bool = False
    execution_scope: str = "SIMULATION"
    optimization_gate: str = "BLOCKED_DATA_ACCESS"

    @classmethod
    def from_mapping(
        cls,
        config: Mapping[str, Any] | None,
    ) -> "RollingDispatchRuntimeConfig":
        if config is not None and not isinstance(config, Mapping):
            raise RuntimeContractError("rolling_dispatch_config_object_required")
        root = dict(config or {})
        raw = root.get("rolling_dispatch_v1", root)
        if not isinstance(raw, Mapping):
            raise RuntimeContractError("rolling_dispatch_v1_object_required")
        enabled = raw.get("enabled", False)
        writeback_enabled = raw.get("writeback_enabled", False)
        heartbeat_minutes = raw.get("heartbeat_minutes", 15)
        horizons_minutes = raw.get("horizons_minutes", (0, 60, 120, 240))
        if not isinstance(enabled, bool):
            raise RuntimeContractError("rolling_dispatch_enabled_boolean_required")
        if not isinstance(writeback_enabled, bool):
            raise RuntimeContractError("rolling_dispatch_writeback_enabled_boolean_required")
        if (
            isinstance(heartbeat_minutes, bool)
            or not isinstance(heartbeat_minutes, int)
            or heartbeat_minutes <= 0
        ):
            raise RuntimeContractError("rolling_dispatch_heartbeat_positive_integer_required")
        if not isinstance(horizons_minutes, (list, tuple)) or any(
            isinstance(value, bool) or not isinstance(value, int) for value in horizons_minutes
        ):
            raise RuntimeContractError("rolling_dispatch_horizons_invalid")
        result = cls(
            enabled=enabled,
            mode=str(raw.get("mode", "shadow")).strip().lower(),
            heartbeat_minutes=heartbeat_minutes,
            horizons_minutes=tuple(horizons_minutes),
            writeback_enabled=writeback_enabled,
            execution_scope=str(raw.get("execution_scope", "SIMULATION")).strip().upper(),
            optimization_gate=str(raw.get("optimization_gate", "BLOCKED_DATA_ACCESS"))
            .strip()
            .upper(),
        )
        result.assert_foundation_safe()
        return result

    def assert_foundation_safe(self) -> None:
        if self.mode != "shadow":
            raise RuntimeContractError("rolling_dispatch_mode_must_be_shadow")
        if self.writeback_enabled:
            raise RuntimeContractError("rolling_dispatch_writeback_must_be_disabled")
        if self.execution_scope != "SIMULATION":
            raise RuntimeContractError("rolling_dispatch_scope_must_be_simulation")
        if self.optimization_gate != "BLOCKED_DATA_ACCESS":
            raise RuntimeContractError("rolling_dispatch_optimization_gate_must_remain_blocked")
        if self.horizons_minutes != (0, 60, 120, 240):
            raise RuntimeContractError("rolling_dispatch_horizons_invalid")
        if (
            isinstance(self.heartbeat_minutes, bool)
            or not isinstance(self.heartbeat_minutes, int)
            or self.heartbeat_minutes <= 0
        ):
            raise RuntimeContractError("rolling_dispatch_heartbeat_positive_integer_required")

    def status(self) -> dict[str, Any]:
        self.assert_foundation_safe()
        return {
            "contract_version": ROLLING_DISPATCH_RUNTIME_VERSION,
            "status": "SHADOW_READY" if self.enabled else "FEATURE_DISABLED",
            "enabled": self.enabled,
            "mode": self.mode,
            "heartbeat_minutes": self.heartbeat_minutes,
            "horizons_minutes": list(self.horizons_minutes),
            "writeback_enabled": self.writeback_enabled,
            "execution_scope": self.execution_scope,
            "optimization_gate": self.optimization_gate,
            "production_release_allowed": False,
        }


__all__ = [
    "DATA_READY_RUNTIME_VERSION",
    "ROLLING_DISPATCH_RUNTIME_VERSION",
    "DataReadyRuntimeConfig",
    "RollingDispatchRuntimeConfig",
    "RuntimeContractError",
    "WritebackBlockedError",
]
