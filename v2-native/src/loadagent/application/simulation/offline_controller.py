"""Background controller for compute-first, replay-after simulation runs."""

from __future__ import annotations

from copy import deepcopy
from threading import Event, Lock, Thread
import time
from typing import Any


class OfflineSimulationController:
    """Advance archived event boundaries without a wall-clock display target."""

    def __init__(self, runtime, *, total_event_count: int) -> None:
        total = int(total_event_count)
        if total <= 0:
            raise ValueError("offline_simulation_event_count_positive_required")
        self._runtime = runtime
        self._total_event_count = total
        self._lock = Lock()
        self._stop = Event()
        self._worker: Thread | None = None
        self._computation_status = "READY"
        self._error: str | None = None
        self._active_event: dict[str, Any] | None = None
        self._active_event_started: float | None = None
        self._latest_snapshot = runtime.snapshot()

    def start(self) -> None:
        with self._lock:
            if self._computation_status != "READY":
                return
            self._computation_status = "RUNNING"
            self._worker = Thread(
                target=self._run,
                daemon=True,
                name="loadagent-offline-simulation",
            )
            self._worker.start()

    def stop(self) -> None:
        self._stop.set()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            state = deepcopy(self._latest_snapshot)
            computation_status = self._computation_status
            error = self._error
            active_event = deepcopy(self._active_event)
            active_event_started = self._active_event_started
        processed = max(0, int(state.get("processed_event_count") or 0))
        progress = min(1.0, processed / self._total_event_count)
        replay_ready = (
            computation_status == "COMPLETED"
            and state.get("status") == "COMPLETED"
            and state.get("execution_scope") == "SIMULATION"
            and int(state.get("external_writeback_count") or 0) == 0
        )
        return {
            **state,
            "execution_mode": "OFFLINE_THEN_REPLAY",
            "computation_status": computation_status,
            "computation_running": computation_status == "RUNNING",
            "total_event_count": self._total_event_count,
            "progress_ratio": progress,
            "replay_ready": replay_ready,
            "computation_error": error,
            "active_event": active_event,
            "active_event_elapsed_seconds": (
                None
                if active_event_started is None
                else round(max(0.0, time.monotonic() - active_event_started), 1)
            ),
        }

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                with self._lock:
                    processed = int(self._latest_snapshot.get("processed_event_count") or 0)
                if processed >= self._total_event_count:
                    final = self._runtime.snapshot()
                    self._publish_terminal(final)
                    return
                next_event = getattr(self._runtime, "next_event_summary", lambda: None)()
                with self._lock:
                    self._active_event = deepcopy(next_event)
                    self._active_event_started = time.monotonic()
                delta = self._runtime.advance_event_boundary()
                status = str(delta.get("status") or "RUNNING")
                with self._lock:
                    self._latest_snapshot.update(deepcopy(delta))
                    self._active_event = None
                    self._active_event_started = None
                if status in {"COMPLETED", "INTEGRITY_FATAL"}:
                    self._publish_terminal(self._runtime.snapshot())
                    return
            with self._lock:
                self._computation_status = "STOPPED"
                self._active_event = None
                self._active_event_started = None
        except Exception as exc:
            with self._lock:
                self._computation_status = "FAILED"
                self._error = f"{type(exc).__name__}:{exc}"
                self._active_event = None
                self._active_event_started = None

    def _publish_terminal(self, state: dict[str, Any]) -> None:
        with self._lock:
            self._latest_snapshot = deepcopy(state)
            self._computation_status = (
                "COMPLETED" if state.get("status") == "COMPLETED" else "INTEGRITY_FATAL"
            )


__all__ = ["OfflineSimulationController"]
