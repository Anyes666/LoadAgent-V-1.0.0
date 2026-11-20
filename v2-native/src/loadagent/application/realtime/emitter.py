from __future__ import annotations
from datetime import datetime
from typing import Callable
from .models import RealtimePlan, RealtimePlanEvent


class RealtimePlanEmitter:
    """Deterministic due-event emitter; business effects remain in the run."""

    def __init__(self, plan: RealtimePlan, apply: Callable[[RealtimePlanEvent, float], None]):
        self.plan = plan
        self.apply = apply
        self._cursor = 0

    def emit_due(self, now: datetime):
        emitted = 0
        while self._cursor < len(self.plan.events) and self.plan.events[self._cursor].at <= now:
            event = self.plan.events[self._cursor]
            late = max(0.0, (now - event.at).total_seconds())
            self.apply(event, late)
            self._cursor += 1
            emitted += 1
        return emitted
