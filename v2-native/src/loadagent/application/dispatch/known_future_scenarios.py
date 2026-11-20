"""Bounded, deterministic future-scenario evaluation for replay/shadow use."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class KnownFutureDecision:
    action: str
    reason_code: str
    horizon_minutes: int
    immediate_candidate_id: str | None
    future_candidate_id: str | None
    immediate_benefit_yuan: float | None
    future_benefit_yuan: float | None
    waiting_cost_yuan: float
    score_delta_yuan: float | None
    evidence_label: str
    input_sha256: str


def _safe(engine: Any, candidates: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for raw in candidates:
        candidate = deepcopy(dict(raw))
        passed, reason = engine._passes_gate(candidate)
        candidate["dispatch_gate_passed"] = bool(passed)
        candidate["dispatch_gate_reason"] = str(reason or "")
        if passed and candidate.get("safety_verified") is True:
            result.append(candidate)
    return result


def _best(candidates: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    return max(
        candidates,
        key=lambda c: (
            float(c.get("benefit") or 0.0),
            float(c.get("volume_utilization") or 0.0),
            str(c.get("candidate_id") or ""),
        ),
        default=None,
    )


def evaluate_known_future(
    *,
    engine: Any,
    pool: Any,
    day: int,
    hour: float,
    future_orders: Sequence[Mapping[str, Any]],
    wait_minutes: int = 10,
    waiting_cost_per_hour: float = 0.0,
) -> KnownFutureDecision:
    if wait_minutes <= 0:
        raise ValueError("wait_minutes_positive_required")
    if isinstance(future_orders, (str, bytes)):
        raise ValueError("future_orders_sequence_required")
    current = _safe(
        engine, engine.propose_candidates(pool, day, hour=hour, require_trigger=False, limit=3)
    )
    immediate = _best(current)
    simulated_pool = deepcopy(pool)
    total_hours = float(hour) + float(wait_minutes) / 60.0
    future_day = int(day) + int(total_hours // 24)
    future_at = total_hours % 24
    existing_ids = set(getattr(pool, "orders", {}).keys())
    future_seen = set()
    for raw in future_orders:
        order = deepcopy(dict(raw))
        order_id = str(order.get("order_id") or "").strip()
        if not order_id or order_id in existing_ids or order_id in future_seen:
            raise ValueError("future_order_id_duplicate_or_missing")
        if order.get("arrival_day") is None or order.get("arrival_hour") is None:
            raise ValueError("future_order_arrival_time_required")
        arrival = (int(order["arrival_day"]), float(order["arrival_hour"]))
        if arrival <= (int(day), float(hour)) or arrival > (future_day, future_at):
            raise ValueError("future_order_outside_wait_horizon")
        future_seen.add(order_id)
        simulated_pool.add(order)
    future = (
        _safe(
            engine,
            engine.propose_candidates(
                simulated_pool, future_day, hour=future_at, require_trigger=False, limit=3
            ),
        )
        if future_orders
        else []
    )
    future_best = _best(future)
    pending_count = len(pool.pending(day, hour))
    wait_cost = float(waiting_cost_per_hour) * float(wait_minutes) / 60.0 * max(1, pending_count)
    immediate_benefit = None if immediate is None else float(immediate.get("benefit") or 0.0)
    future_benefit = None if future_best is None else float(future_best.get("benefit") or 0.0)
    delta = (
        None
        if future_benefit is None or immediate_benefit is None
        else future_benefit - immediate_benefit - wait_cost
    )
    body = {
        "day": day,
        "hour": hour,
        "wait_minutes": wait_minutes,
        "future_orders": [dict(x) for x in future_orders],
        "immediate_candidate_id": None if immediate is None else immediate.get("candidate_id"),
        "future_candidate_id": None if future_best is None else future_best.get("candidate_id"),
        "immediate_benefit_yuan": immediate_benefit,
        "future_benefit_yuan": future_benefit,
        "waiting_cost_yuan": wait_cost,
        "score_delta_yuan": delta,
        "evidence_label": "KNOWN_FUTURE_REPLAY",
    }
    digest = sha256(
        json.dumps(
            body, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
        ).encode()
    ).hexdigest()
    if immediate is None:
        action, reason = "wait", "no_safe_immediate_candidate"
    elif delta is not None and delta > 0:
        action, reason = f"wait_{wait_minutes}m", "known_future_improvement"
    else:
        action, reason = "dispatch_now", "no_future_improvement"
    return KnownFutureDecision(
        action,
        reason,
        wait_minutes,
        body["immediate_candidate_id"],
        body["future_candidate_id"],
        immediate_benefit,
        future_benefit,
        wait_cost,
        delta,
        body["evidence_label"],
        digest,
    )
