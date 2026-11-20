"""Adapt a live calendar/session view into a causal shadow snapshot.

This adapter is intentionally read-only: it never changes S1 state or dispatch facts.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from src.loadagent.application.dispatch.decision_snapshot_service import capture_verified_state
from src.loadagent.domain.decision_snapshot import DecisionSnapshotRecord
from src.loadagent.domain.operational_contracts import MoneyAmount, canonical_sha256


def normalize_order_for_advisor(raw: Mapping[str, Any]) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Create an advisor-only order view without mutating the realtime fact."""
    order = dict(raw)
    defaults: list[str] = []
    if "allow_split" not in order:
        order["allow_split"] = False
        defaults.append("allow_split=FALSE")
    if "pooling_group" not in order:
        order["pooling_group"] = "DEFAULT"
        defaults.append("pooling_group=DEFAULT")
    for field in ("forbidden_vehicle_type_ids", "incompatible_order_ids"):
        if field not in order:
            order[field] = []
            defaults.append(f"{field}=EMPTY")
    quantity = order.get("quantity")
    freight = order.get("freight_currency")
    explicit = order.get("economic_evidence")
    if isinstance(explicit, Mapping):
        for field in ("unit_revenue", "unit_attributable_cost"):
            if field not in order and field in explicit:
                order[field] = explicit[field]
                defaults.append(f"{field}=EXPLICIT_ECONOMIC_EVIDENCE")
    for field in ("unit_revenue", "unit_attributable_cost"):
        value = order.get(field)
        if isinstance(value, MoneyAmount):
            continue
        if isinstance(value, Mapping) and str(value.get("status") or "").upper() == "KNOWN":
            try:
                order[field] = MoneyAmount.known(
                    float(value["amount_yuan"]), value.get("evidence_sha256")
                )
                defaults.append(f"{field}=MONEY_MAPPING_NORMALIZED")
                continue
            except (KeyError, TypeError, ValueError):
                pass
        if (
            field == "unit_revenue"
            and freight is not None
            and isinstance(quantity, (int, float))
            and quantity > 0
        ):
            order[field] = MoneyAmount.known(float(freight) / float(quantity))
            defaults.append("unit_revenue=FREIGHT_DIVIDED_BY_QUANTITY")
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            order[field] = MoneyAmount.known(float(value))
            defaults.append(f"{field}=NUMERIC_CONVERTED")
        else:
            order[field] = MoneyAmount.missing()
            defaults.append(f"{field}=MISSING")
    if "unit_volume_m3" not in order and all(
        order.get(field) is not None for field in ("unit_length_m", "unit_width_m", "unit_height_m")
    ):
        order["unit_volume_m3"] = (
            float(order["unit_length_m"])
            * float(order["unit_width_m"])
            * float(order["unit_height_m"])
        )
        defaults.append("unit_volume_m3=DERIVED_FROM_DIMENSIONS")
    if (
        order.get("cargo_ids") is None
        and isinstance(order.get("quantity"), int)
        and order.get("quantity") > 0
    ):
        order_id = str(order.get("order_id") or "ORDER")
        order["cargo_ids"] = [f"{order_id}-{index}" for index in range(1, order["quantity"] + 1)]
        defaults.append("cargo_ids=DERIVED_FROM_ORDER_QUANTITY")
    return order, tuple(defaults)


def _normalize_vehicle_economics(raw: Mapping[str, Any]) -> dict[str, Any]:
    vehicle = dict(raw)
    explicit = vehicle.get("economic_evidence")
    if isinstance(explicit, Mapping):
        for field in ("dispatch_cost", "backhaul_revenue", "backhaul_cost"):
            if field not in vehicle and field in explicit:
                vehicle[field] = explicit[field]
    return vehicle


def capture_realtime_decision_snapshot(
    *,
    run_id: str,
    lane_id: str,
    decision_at: datetime,
    trigger_event_id: str,
    trigger_event_type: str,
    trigger_sequence: int,
    active_orders: Sequence[Mapping[str, Any]],
    available_vehicles: Sequence[Mapping[str, Any]],
    vehicle_load_states: Sequence[Mapping[str, Any]],
    candidate_selection: Mapping[str, Any],
    source_event_ids: Sequence[str] | None = None,
    data_quality_status: str = "READY_FOR_REALTIME_SHADOW",
    evidence_label: str = "NON_ENTERPRISE_FIXTURE",
) -> DecisionSnapshotRecord:
    """Capture one immutable snapshot from facts visible to the realtime runtime.

    ``source_event_ids`` must end with ``trigger_event_id``. The source hash is
    computed from the exact input state, so the adapter cannot silently claim a
    different replay source.
    """
    normalized_orders = []
    normalization_notes = []
    for raw_order in active_orders:
        normalized, notes = normalize_order_for_advisor(raw_order)
        # Calendar sessions expose destination names, while the rolling
        # optimizer requires the canonical lane identifier. Derive it from
        # the snapshot lane once, without mutating the realtime order fact.
        normalized.setdefault("lane_id", str(lane_id))
        normalized_orders.append(normalized)
        normalization_notes.extend(notes)
    if normalization_notes and data_quality_status == "READY_FOR_REALTIME_SHADOW":
        data_quality_status = "READY_FOR_REALTIME_SHADOW_WITH_DEFAULTS"
    state = {
        "run_id": str(run_id),
        "lane_id": str(lane_id),
        "decision_at": decision_at.isoformat(),
        "active_orders": normalized_orders,
        "available_vehicles": [_normalize_vehicle_economics(row) for row in available_vehicles],
        "vehicle_load_states": [dict(row) for row in vehicle_load_states],
    }
    event_ids = tuple(source_event_ids or (trigger_event_id,))
    source_hash = canonical_sha256(state)
    return capture_verified_state(
        snapshot_id=f"{run_id}:{trigger_sequence}:{trigger_event_id}",
        batch_id=run_id,
        lane_id=lane_id,
        decision_at=decision_at,
        trigger_event_id=trigger_event_id,
        trigger_event_type=trigger_event_type,
        trigger_sequence=trigger_sequence,
        source_state_sha256=source_hash,
        source_event_ids=event_ids,
        active_orders=normalized_orders,
        available_vehicles=available_vehicles,
        vehicle_load_states=vehicle_load_states,
        candidate_selection=candidate_selection,
        data_quality_status=data_quality_status,
        evidence_label=evidence_label,
    )


__all__ = ["capture_realtime_decision_snapshot", "normalize_order_for_advisor"]
