"""Deterministic ERP/WMS/TMS integration contracts and an auditable outbox.

The gateway deliberately stops at a local, persisted contract boundary.  A
transport is injected for a real enterprise environment; no missing endpoint is
treated as a successful write-back.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from typing import Any, Callable, Mapping

from src.loadagent.infrastructure.persistence.repository import ShadowRepository


INTEGRATION_CONTRACT_VERSION = "loadagent-enterprise-gateway-v1"
NOT_CONFIGURED = "NOT_CONFIGURED"


class IntegrationContractError(ValueError):
    """Raised when an external payload cannot be safely mapped."""


@dataclass(frozen=True)
class GatewayActor:
    actor_id: str
    role: str

    def normalized(self) -> "GatewayActor":
        actor = str(self.actor_id).strip()
        role = str(self.role).strip().upper()
        if not actor:
            raise IntegrationContractError("actor_id_required")
        if role not in ROLE_PERMISSIONS:
            raise IntegrationContractError("unknown_role")
        return GatewayActor(actor, role)


@dataclass(frozen=True)
class EndpointConfig:
    system: str
    base_url: str = ""
    enabled: bool = False

    def normalized(self) -> "EndpointConfig":
        system = str(self.system).strip().upper()
        if system not in {"ERP", "WMS", "TMS"}:
            raise IntegrationContractError("unknown_enterprise_system")
        return EndpointConfig(system, str(self.base_url).strip(), bool(self.enabled))


ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "DISPATCHER": frozenset(
        {
            "integration.ingest",
            "plan.writeback",
            "manual.takeover.request",
            "health.read",
        }
    ),
    "SAFETY_OFFICER": frozenset(
        {
            "manual.takeover.approve",
            "health.read",
        }
    ),
    "AUDITOR": frozenset({"audit.read", "health.read"}),
    "ADMIN": frozenset({"*"}),
}


def require_permission(actor: GatewayActor, permission: str) -> GatewayActor:
    normalized = actor.normalized()
    allowed = ROLE_PERMISSIONS[normalized.role]
    if "*" not in allowed and permission not in allowed:
        raise PermissionError(f"permission_denied:{normalized.role}:{str(permission).strip()}")
    return normalized


def _text(payload: Mapping[str, Any], *names: str) -> str:
    for name in names:
        value = payload.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _number(payload: Mapping[str, Any], name: str, *, positive: bool = True) -> float:
    value = payload.get(name)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise IntegrationContractError(f"{name}_numeric_required") from None
    if number <= 0 and positive:
        raise IntegrationContractError(f"{name}_positive_required")
    return number


def _dimension_cm(payload: Mapping[str, Any], field: str) -> tuple[float, str]:
    if field in payload:
        return _number(payload, field), "cm"
    metre_field = field.removesuffix("_cm") + "_m"
    if metre_field in payload:
        return _number(payload, metre_field) * 100.0, "m_to_cm"
    raise IntegrationContractError(f"{field}_required")


def normalize_order_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise IntegrationContractError("order_payload_object_required")
    order_id = _text(payload, "order_id", "external_order_id")
    cargo_id = _text(payload, "cargo_id", "item_id", "external_cargo_id")
    destination = _text(payload, "destination", "destination_code")
    if not order_id:
        raise IntegrationContractError("order_id_required")
    if not cargo_id:
        raise IntegrationContractError("cargo_id_required")
    if not destination:
        raise IntegrationContractError("destination_required")
    length_cm, length_source = _dimension_cm(payload, "length_cm")
    width_cm, width_source = _dimension_cm(payload, "width_cm")
    height_cm, height_source = _dimension_cm(payload, "height_cm")
    weight_kg = _number(payload, "weight_kg")
    quantity_value = payload.get("quantity", 1)
    try:
        quantity = int(quantity_value)
    except (TypeError, ValueError):
        raise IntegrationContractError("quantity_integer_required") from None
    if quantity < 1:
        raise IntegrationContractError("quantity_positive_required")
    normalized = {
        "order_id": order_id,
        "cargo_id": cargo_id,
        "destination": destination,
        "length_cm": length_cm,
        "width_cm": width_cm,
        "height_cm": height_cm,
        "weight_kg": weight_kg,
        "quantity": quantity,
        "source_mapping": {
            "length_cm": length_source,
            "width_cm": width_source,
            "height_cm": height_source,
        },
    }
    for field in (
        "urgent",
        "fresh",
        "fragile",
        "hazardous_status",
        "packaging_status",
        "load_bearing_status",
        "support_status",
        "unload_seq",
    ):
        if field in payload:
            normalized[field] = payload[field]
    return normalized


def normalize_vehicle_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise IntegrationContractError("vehicle_payload_object_required")
    vehicle_id = _text(payload, "vehicle_id", "external_vehicle_id", "vehicle_code")
    if not vehicle_id:
        raise IntegrationContractError("vehicle_id_required")
    vehicle_type = _text(payload, "vehicle_type", "vehicle_type_id") or "UNKNOWN"
    length_cm, length_source = _dimension_cm(payload, "inner_length_cm")
    width_cm, width_source = _dimension_cm(payload, "inner_width_cm")
    height_cm, height_source = _dimension_cm(payload, "inner_height_cm")
    max_weight_kg = _number(payload, "max_weight_kg")
    normalized = {
        "vehicle_id": vehicle_id,
        "vehicle_type": vehicle_type,
        "inner_length_cm": length_cm,
        "inner_width_cm": width_cm,
        "inner_height_cm": height_cm,
        "max_weight_kg": max_weight_kg,
        "source_mapping": {
            "inner_length_cm": length_source,
            "inner_width_cm": width_source,
            "inner_height_cm": height_source,
        },
    }
    for field in ("fixed_cost", "location", "driver_id", "availability_status"):
        if field in payload:
            normalized[field] = payload[field]
    return normalized


def _payload_hash(value: Mapping[str, Any]) -> str:
    import json

    raw = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class EnterpriseGateway:
    """Contract boundary for inbound events and outbound status write-back."""

    def __init__(
        self,
        repository: ShadowRepository,
        *,
        endpoints: Mapping[str, EndpointConfig] | None = None,
    ) -> None:
        self.repository = repository
        source = endpoints or {}
        self.endpoints = {system: config.normalized() for system, config in source.items()}

    def _endpoint(self, system: str) -> EndpointConfig:
        normalized = str(system).strip().upper()
        return self.endpoints.get(normalized, EndpointConfig(normalized))

    def _enqueue(
        self,
        *,
        actor: GatewayActor,
        permission: str,
        idempotency_key: str,
        source_system: str,
        target_system: str,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        payload: dict[str, Any],
        status: str = "PENDING",
    ) -> dict[str, Any]:
        normalized_actor = require_permission(actor, permission)
        message = self.repository.enqueue_integration_message(
            idempotency_key=idempotency_key,
            source_system=source_system,
            target_system=target_system,
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            payload=payload,
            operator=normalized_actor.actor_id,
            status=status,
        )
        self.repository.add_integration_audit_event(
            actor_id=normalized_actor.actor_id,
            role=normalized_actor.role,
            action=event_type,
            outcome="IDEMPOTENT_REPLAY" if message.get("idempotent_replay") else status,
            details={
                "message_id": message["message_id"],
                "payload_sha256": _payload_hash(payload),
                "target_system": str(target_system).upper(),
            },
            idempotency_key=idempotency_key,
        )
        return message

    def ingest_order(
        self,
        payload: Mapping[str, Any],
        *,
        source_system: str,
        idempotency_key: str,
        actor: GatewayActor,
    ) -> dict[str, Any]:
        source = str(source_system).strip().upper()
        if source not in {"ERP", "WMS"}:
            raise IntegrationContractError("order_source_must_be_erp_or_wms")
        normalized = normalize_order_payload(payload)
        return self._enqueue(
            actor=actor,
            permission="integration.ingest",
            idempotency_key=idempotency_key,
            source_system=source,
            target_system="LOADAGENT",
            event_type="ORDER_UPSERT",
            aggregate_type="ORDER",
            aggregate_id=normalized["order_id"],
            payload=normalized,
        )

    def ingest_vehicle(
        self,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str,
        actor: GatewayActor,
    ) -> dict[str, Any]:
        normalized = normalize_vehicle_payload(payload)
        return self._enqueue(
            actor=actor,
            permission="integration.ingest",
            idempotency_key=idempotency_key,
            source_system="TMS",
            target_system="LOADAGENT",
            event_type="VEHICLE_UPSERT",
            aggregate_type="VEHICLE",
            aggregate_id=normalized["vehicle_id"],
            payload=normalized,
        )

    def writeback_plan_status(
        self,
        task_id: str,
        version_no: int,
        *,
        target_system: str,
        idempotency_key: str,
        actor: GatewayActor,
    ) -> dict[str, Any]:
        target = str(target_system).strip().upper()
        if target not in {"ERP", "WMS", "TMS"}:
            raise IntegrationContractError("unknown_writeback_target")
        plan = self.repository.get_plan_version(task_id, int(version_no))
        payload = {
            "task_id": str(task_id),
            "plan_version_no": int(version_no),
            "plan_result_sha256": str(plan["result_sha256"]),
            "decision_status": str(plan["decision_status"]),
            "safety_status": str(plan["safety_status"]),
            "planning_release_allowed": bool(plan["planning_release_allowed"]),
            "field_release_status": str(plan["field_release"]["status"]),
            "field_release_allowed": bool(plan["field_release"]["release_allowed"]),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        return self._enqueue(
            actor=actor,
            permission="plan.writeback",
            idempotency_key=idempotency_key,
            source_system="LOADAGENT",
            target_system=target,
            event_type="PLAN_STATUS_WRITEBACK",
            aggregate_type="PLAN",
            aggregate_id=f"{task_id}:V{int(version_no)}",
            payload=payload,
        )

    def request_manual_takeover(
        self,
        task_id: str,
        version_no: int,
        *,
        reason: str,
        idempotency_key: str,
        actor: GatewayActor,
    ) -> dict[str, Any]:
        normalized_actor = require_permission(actor, "manual.takeover.request")
        text = str(reason).strip()
        if not text:
            raise IntegrationContractError("takeover_reason_required")
        plan = self.repository.get_plan_version(task_id, int(version_no))
        payload = {
            "task_id": str(task_id),
            "plan_version_no": int(version_no),
            "plan_result_sha256": str(plan["result_sha256"]),
            "reason": text,
            "requested_by": normalized_actor.actor_id,
            "status": "MANUAL_REQUIRED",
        }
        return self._enqueue(
            actor=normalized_actor,
            permission="manual.takeover.request",
            idempotency_key=idempotency_key,
            source_system="LOADAGENT",
            target_system="TMS",
            event_type="MANUAL_TAKEOVER_REQUESTED",
            aggregate_type="PLAN",
            aggregate_id=f"{task_id}:V{int(version_no)}",
            payload=payload,
            status="MANUAL_REQUIRED",
        )

    def dispatch_pending(
        self,
        *,
        actor: GatewayActor,
        transport: Callable[[dict[str, Any], EndpointConfig], Mapping[str, Any]] | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        normalized_actor = require_permission(actor, "plan.writeback")
        messages = self.repository.list_integration_messages(status="PENDING", limit=limit)
        results: list[dict[str, Any]] = []
        for message in messages:
            endpoint = self._endpoint(message["target_system"])
            if transport is None or not endpoint.enabled or not endpoint.base_url:
                result = self.repository.update_integration_message(
                    message["message_id"],
                    status=NOT_CONFIGURED,
                    operator=normalized_actor.actor_id,
                    error="enterprise_endpoint_not_configured",
                    increment_attempt=True,
                )
                self.repository.add_integration_audit_event(
                    actor_id=normalized_actor.actor_id,
                    role=normalized_actor.role,
                    action="INTEGRATION_DISPATCH",
                    outcome=NOT_CONFIGURED,
                    details={"message_id": message["message_id"]},
                    idempotency_key=message["idempotency_key"],
                )
                results.append(result)
                continue
            try:
                response = dict(transport(message, endpoint))
            except Exception as exc:
                result = self.repository.update_integration_message(
                    message["message_id"],
                    status="FAILED",
                    operator=normalized_actor.actor_id,
                    error=type(exc).__name__,
                    increment_attempt=True,
                )
                outcome = "FAILED"
            else:
                result = self.repository.update_integration_message(
                    message["message_id"],
                    status="ACKED",
                    operator=normalized_actor.actor_id,
                    response=response,
                    increment_attempt=True,
                )
                outcome = "ACKED"
            self.repository.add_integration_audit_event(
                actor_id=normalized_actor.actor_id,
                role=normalized_actor.role,
                action="INTEGRATION_DISPATCH",
                outcome=outcome,
                details={"message_id": message["message_id"]},
                idempotency_key=message["idempotency_key"],
            )
            results.append(result)
        return results

    def health_check(self, *, actor: GatewayActor) -> dict[str, Any]:
        normalized_actor = require_permission(actor, "health.read")
        try:
            integrity = self.repository.integrity_check()
        except Exception as exc:
            integrity = f"ERROR:{type(exc).__name__}"
        backlog = self.repository.integration_outbox_summary()
        endpoint_status = {
            system: {
                "configured": bool(config.enabled and config.base_url),
                "base_url_present": bool(config.base_url),
            }
            for system, config in sorted(self.endpoints.items())
        }
        if integrity != "ok":
            status = "BLOCKED"
        elif not any(item["configured"] for item in endpoint_status.values()):
            status = NOT_CONFIGURED
        elif backlog["failed"]:
            status = "DEGRADED"
        else:
            status = "OK"
        self.repository.add_integration_audit_event(
            actor_id=normalized_actor.actor_id,
            role=normalized_actor.role,
            action="HEALTH_CHECK",
            outcome=status,
            details={"integrity": integrity, "backlog": backlog},
        )
        return {
            "contract_version": INTEGRATION_CONTRACT_VERSION,
            "status": status,
            "integrity": integrity,
            "endpoint_status": endpoint_status,
            "outbox": backlog,
        }


__all__ = [
    "EndpointConfig",
    "EnterpriseGateway",
    "GatewayActor",
    "INTEGRATION_CONTRACT_VERSION",
    "IntegrationContractError",
    "NOT_CONFIGURED",
    "ROLE_PERMISSIONS",
    "normalize_order_payload",
    "normalize_vehicle_payload",
    "require_permission",
]
