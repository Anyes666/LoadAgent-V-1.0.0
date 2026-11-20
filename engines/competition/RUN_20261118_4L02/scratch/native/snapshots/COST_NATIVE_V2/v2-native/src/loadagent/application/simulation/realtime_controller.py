"""Wall-clock paced controller for the archived full-auto simulation runtime."""

from __future__ import annotations

from datetime import datetime, timedelta
from threading import Event, Lock, Thread
import time
from typing import Any, Callable, Sequence


class RealtimeSimulationController:
    """Advance due arrival events without blocking the Streamlit render thread."""

    def __init__(
        self,
        runtime,
        events: Sequence,
        *,
        start_at: datetime,
        speed: int = 1,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if start_at.tzinfo is None or start_at.utcoffset() is None:
            raise ValueError("simulation_start_timezone_required")
        if speed <= 0:
            raise ValueError("simulation_speed_positive_required")
        self._runtime = runtime
        self._events = tuple(events)
        self._start_at = start_at
        self._speed = int(speed)
        self._monotonic = monotonic
        self._lock = Lock()
        self._advance_lock = Lock()
        self._stop = Event()
        self._running = False
        self._virtual_anchor = start_at
        self._wall_anchor = monotonic()
        self._latest_snapshot = runtime.snapshot()
        self._processed_event_count = int(self._latest_snapshot.get("processed_event_count") or 0)
        self._worker: Thread | None = None

    def _virtual_now_locked(self, now: float | None = None) -> datetime:
        if not self._running:
            return self._virtual_anchor
        elapsed = max(0.0, (self._monotonic() if now is None else now) - self._wall_anchor)
        return self._virtual_anchor + timedelta(minutes=elapsed * self._speed)

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._wall_anchor = self._monotonic()
            self._running = True
            if self._worker is None or not self._worker.is_alive():
                self._worker = Thread(
                    target=self._run, daemon=True, name="loadagent-realtime-simulation"
                )
                self._worker.start()

    def pause(self) -> None:
        # Wait for an already-started event commit, while keeping ordinary
        # snapshot reads non-blocking during that commit.
        with self._advance_lock:
            with self._lock:
                self._virtual_anchor = self._virtual_now_locked()
                self._running = False

    def set_speed(self, speed: int) -> None:
        if speed <= 0:
            raise ValueError("simulation_speed_positive_required")
        with self._lock:
            now = self._monotonic()
            self._virtual_anchor = self._virtual_now_locked(now)
            self._wall_anchor = now
            self._speed = int(speed)

    def stop(self) -> None:
        self.pause()
        self._stop.set()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            target_time = self._virtual_now_locked()
            state = self._latest_snapshot
            processed = self._processed_event_count
            running = self._running
            speed = self._speed
        next_at = self._events[processed].simulated_at if processed < len(self._events) else None
        lag_minutes = (
            max(0.0, (target_time - next_at).total_seconds() / 60.0)
            if next_at is not None and next_at <= target_time
            else 0.0
        )
        display_time = target_time
        if lag_minutes > 0:
            fact_time = state.get("current_virtual_time")
            display_time = datetime.fromisoformat(str(fact_time)) if fact_time else self._start_at
        return {
            **state,
            "display_virtual_time": display_time.isoformat(),
            "target_virtual_time": target_time.isoformat(),
            "simulation_start_time": self._start_at.isoformat(),
            "simulation_speed": speed,
            "simulation_running": running,
            "backend_lag_minutes": round(lag_minutes, 3),
        }

    def _publish_snapshot_locked(self) -> None:
        state = self._runtime.snapshot()
        self._latest_snapshot = state
        self._processed_event_count = int(state.get("processed_event_count") or 0)
        if state.get("status") in {"COMPLETED", "INTEGRITY_FATAL"}:
            self._virtual_anchor = self._virtual_now_locked()
            self._running = False

    def _publish_snapshot(self) -> None:
        with self._lock:
            self._publish_snapshot_locked()

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                running = self._running
                virtual_time = self._virtual_now_locked()
                processed = self._processed_event_count
            if not running:
                self._stop.wait(0.05)
                continue
            if processed >= len(self._events):
                with self._lock:
                    self._publish_snapshot_locked()
                self._stop.wait(0.05)
                continue
            if self._events[processed].simulated_at > virtual_time:
                self._stop.wait(0.05)
                continue
            # Keep the event commit atomic with pause(). Snapshot readers use
            # the separate state lock and can still observe the pre-commit
            # state while a long event is being processed.
            with self._advance_lock:
                with self._lock:
                    if not self._running or self._processed_event_count != processed:
                        continue
                self._runtime.advance_event_boundary()
                with self._lock:
                    self._publish_snapshot_locked()
            # Leave a scheduling window for Streamlit and the browser bridge
            # when many events become due at a high display multiplier.
            self._stop.wait(0.01)


__all__ = ["RealtimeSimulationController"]
