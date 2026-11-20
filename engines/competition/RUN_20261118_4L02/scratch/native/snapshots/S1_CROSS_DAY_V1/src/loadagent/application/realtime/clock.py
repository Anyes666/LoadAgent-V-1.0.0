from __future__ import annotations
import time
from datetime import datetime, timedelta
from threading import Lock
from typing import Callable


class RealtimeClock:
    def __init__(
        self, start_at: datetime, on_tick: Callable[[datetime], None], *, monotonic=time.monotonic
    ):
        if start_at.tzinfo is None:
            raise ValueError("simulation_start_timezone_required")
        self.start_at = start_at
        self._on_tick = on_tick
        self._mono = monotonic
        self._lock = Lock()
        self._running = False
        self._anchor = start_at
        self._wall = monotonic()
        self._last = start_at

    def _now_locked(self):
        return (
            self._anchor + timedelta(seconds=max(0, self._mono() - self._wall))
            if self._running
            else self._last
        )

    def start(self):
        with self._lock:
            self._wall = self._mono()
            self._anchor = self._last
            self._running = True

    def pause(self):
        with self._lock:
            self._last = self._now_locked()
            self._anchor = self._last
            self._running = False

    def now(self):
        with self._lock:
            self._last = self._now_locked()
            return self._last

    @property
    def running(self):
        return self._running

    def pump(self):
        self._on_tick(self.now())
