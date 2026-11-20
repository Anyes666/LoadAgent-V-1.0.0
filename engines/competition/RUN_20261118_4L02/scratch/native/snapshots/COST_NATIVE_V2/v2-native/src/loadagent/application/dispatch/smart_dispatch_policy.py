"""Deterministic, explainable dispatch policy for shadow evaluation.

This module is advisory only. It cannot make an unsafe, unverified, or
missing-gate candidate dispatchable.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class SmartDispatchPolicy:
    minimum_volume_utilization: float = 0.80
    maximum_wait_hours: float | None = 8.0

    def act(self, state: Mapping[str, Any]) -> dict[str, Any]:
        raw_candidates = list(state.get("candidates", []))
        primary = state.get("candidate")
        if isinstance(primary, Mapping) and not raw_candidates:
            raw_candidates = [primary]
        if not raw_candidates:
            return {"dispatch": False, "reason_code": "no_candidate"}
        candidates = [
            item
            for item in raw_candidates
            if isinstance(item, Mapping)
            and item.get("dispatch_gate_passed") is True
            and item.get("safety_verified") is True
        ]
        if not candidates:
            blocked = raw_candidates[0] if isinstance(raw_candidates[0], Mapping) else {}
            return {
                "dispatch": False,
                "reason_code": str(blocked.get("dispatch_gate_reason") or "no_safe_candidate"),
            }
        selected = max(
            candidates,
            key=lambda item: (
                float(item.get("benefit") or 0.0),
                float(item.get("volume_utilization") or 0.0),
                str(item.get("candidate_id") or ""),
            ),
        )
        loaded_ids = set((selected.get("loaded_quantities") or {}).keys())
        pending = [item for item in state.get("pending", []) if isinstance(item, Mapping)]
        loaded_pending = [item for item in pending if str(item.get("order_id") or "") in loaded_ids]
        urgent = any(
            bool(item.get("urgent") or item.get("fresh") or item.get("must_ship_same_day"))
            for item in loaded_pending
        )
        due = any(bool(item.get("deadline_due") or item.get("overdue")) for item in loaded_pending)
        now_day = int(state.get("day") or 0)
        now_hour = float(state.get("hour") or 0.0)

        def waited_hours(item: Mapping[str, Any]) -> float:
            explicit = item.get("waited_hours") or item.get("waiting_hours")
            if explicit is not None:
                return max(0.0, float(explicit))
            arrival_day_value = item.get("arrival_day")
            arrival_hour_value = item.get("arrival_hour")
            arrival_day = int(now_day if arrival_day_value is None else arrival_day_value)
            arrival_hour = float(now_hour if arrival_hour_value is None else arrival_hour_value)
            return max(0.0, (now_day - arrival_day) * 24.0 + now_hour - arrival_hour)

        max_wait = max((waited_hours(item) for item in loaded_pending), default=0.0)
        volume = float(selected.get("volume_utilization") or 0.0)
        result = {
            "candidate": dict(selected),
            "selected_candidate_id": selected.get("candidate_id"),
        }
        if due or urgent:
            return {**result, "dispatch": True, "reason_code": "time_priority"}
        if self.maximum_wait_hours is not None and max_wait >= self.maximum_wait_hours:
            return {**result, "dispatch": True, "reason_code": "wait_limit"}
        if volume >= self.minimum_volume_utilization:
            return {**result, "dispatch": True, "reason_code": "utilization_target"}
        return {
            **result,
            "dispatch": False,
            "reason_code": "wait_for_better_pool",
            "candidate_volume_utilization": volume,
        }


__all__ = ["SmartDispatchPolicy"]
