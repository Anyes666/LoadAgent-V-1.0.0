from __future__ import annotations
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from .clock import RealtimeClock
from .event_log import JsonlEventLog
from .models import RealtimePlan, RealtimePlanEvent, parse_plan
from .emitter import RealtimePlanEmitter


class RealtimeRun:
    def __init__(
        self,
        run_id: str,
        session,
        *,
        lane_id: str,
        start_at: datetime,
        data_dir: Path,
        lane_resolver: Callable[[str], dict],
    ):
        self.run_id = run_id
        self.session = session
        self.lane_id = lane_id
        self.plan = None
        self.emitter = None
        self._lock = threading.RLock()
        self._seq = 0
        self._seen = set()
        self._subs = set()
        self._stop = threading.Event()
        self._thread = None
        self.log = JsonlEventLog(data_dir / (run_id + ".jsonl"))
        self.clock = RealtimeClock(start_at, self._tick)
        self.start_at = start_at
        self._last_tick_at = start_at
        self._restore_from_disk()

    def subscribe(self, q, loop=None):
        with self._lock:
            self._subs.add((loop, q))

    def unsubscribe(self, q):
        with self._lock:
            for item in tuple(self._subs):
                if item[1] is q:
                    self._subs.discard(item)

    def _publish(self, typ, payload):
        with self._lock:
            self._seq += 1
            event = {
                "simulation_run_id": self.run_id,
                "lane_id": self.lane_id,
                "start_at": self.start_at.isoformat(),
                "seq": self._seq,
                "simulated_at": self.clock.now().isoformat(),
                "emitted_at": datetime.now(timezone.utc).isoformat(),
                "source": "realtime_service",
                "type": typ,
                "payload": payload,
            }
            self.log.append(event)
            subscribers = tuple(self._subs)
        for loop, q in subscribers:
            try:
                if loop is None:
                    q.put_nowait(event)
                else:
                    loop.call_soon_threadsafe(q.put_nowait, event)
            except Exception:
                pass

    def _restore_from_disk(self):
        cp = self.log.load_checkpoint()
        if not cp or cp.get("simulation_run_id") != self.run_id:
            return
        if cp.get("plan"):
            try:
                self.load_plan(parse_plan(cp["plan"], self.run_id))
            except ValueError:
                pass
        for item in self.log.read():
            p = item.get("payload") or {}
            if (
                item.get("type") != "input_accepted"
                or not p.get("event_id")
                or p.get("payload") is None
            ):
                continue
            idem = str(p.get("idempotency_key") or p["event_id"])
            if idem in self._seen:
                continue
            if p.get("kind") == "ORDER_ARRIVAL":
                self.session.add_order_batch([dict(p["payload"])])
            elif p.get("kind") == "VEHICLE_ARRIVAL":
                self.session.add_vehicles(
                    str(p["payload"].get("vehicle_type_id")), int(p["payload"].get("count") or 1)
                )
            self._seen.add(idem)
        self._seq = int(cp.get("seq") or 0)
        self._last_tick_at = datetime.fromisoformat(
            cp.get("simulated_at") or self.start_at.isoformat()
        )

    def load_plan(self, plan):
        self.plan = plan
        self.emitter = RealtimePlanEmitter(plan, self._apply_with_lateness)
        self._publish("input_accepted", {"kind": "PLAN", "event_count": len(plan.events)})

    def _apply_with_lateness(self, e, late):
        self._apply(e, late)

    def _apply(self, e, late_by_seconds=0.0):
        with self._lock:
            if e.idempotency_key in self._seen:
                return
            self._seen.add(e.idempotency_key)
            result = (
                self.session.add_order_batch([e.payload])
                if e.kind == "ORDER_ARRIVAL"
                else self.session.add_vehicles(
                    str(e.payload.get("vehicle_type_id")), int(e.payload.get("count") or 1)
                )
            )
        self._publish(
            "input_accepted",
            {
                "event_id": e.event_id,
                "idempotency_key": e.idempotency_key,
                "kind": e.kind,
                "payload": e.payload,
                "result": result,
                "scheduled_at": e.at.isoformat(),
                "accepted_at": datetime.now(timezone.utc).isoformat(),
                "late_by_seconds": round(late_by_seconds, 3),
            },
        )

    def _tick(self, now):
        with self._lock:
            if self.emitter:
                self.emitter.emit_due(now)
            delta = max(0.0, (now - self._last_tick_at).total_seconds())
            self._last_tick_at = now
            if delta:
                self.session.advance(delta / 3600)
            snapshot = self.session.snapshot()
        self._publish("snapshot", snapshot)
        self.log.checkpoint(
            {
                "simulation_run_id": self.run_id,
                "lane_id": self.lane_id,
                "start_at": self.start_at.isoformat(),
                "seq": self._seq,
                "simulated_at": now.isoformat(),
                "seen_idempotency_keys": sorted(self._seen),
                "plan": (
                    {
                        "contract_version": "realtime-plan-v1",
                        "simulation_run_id": self.plan.simulation_run_id,
                        "business_date": self.plan.business_date,
                        "lane_id": self.plan.lane_id,
                        "events": [
                            {
                                "event_id": e.event_id,
                                "at": e.at.isoformat(),
                                "kind": e.kind,
                                "payload": e.payload,
                                "idempotency_key": e.idempotency_key,
                            }
                            for e in self.plan.events
                        ],
                    }
                    if self.plan
                    else None
                ),
                "snapshot": snapshot,
            }
        )

    def _loop(self):
        while not self._stop.wait(0.1):
            if self.clock.running:
                self.clock.pump()

    def events_after(self, last_seq):
        return [e for e in self.log.read() if int(e.get("seq", 0)) > last_seq]

    def snapshot(self):
        return {
            "run_id": self.run_id,
            "running": self.clock.running,
            "seq": self._seq,
            "simulated_at": self.clock.now().isoformat(),
            "state": self.session.snapshot(),
        }

    def control(self, action):
        if action in {"start", "resume"}:
            self.clock.start()
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(target=self._loop, daemon=True)
                self._thread.start()
        elif action in {"pause", "stop"}:
            self.clock.pause()
        else:
            raise ValueError("control_action_invalid")
        self._publish("run_state", {"action": action, "running": self.clock.running})


class RealtimeRunManager:
    def __init__(
        self,
        data_dir: Path,
        session_factory: Callable[[str], Any],
        lane_resolver: Callable[[str], dict],
    ):
        self.data_dir = data_dir
        self.session_factory = session_factory
        self.lane_resolver = lane_resolver
        self.runs = {}
        self._lock = threading.RLock()

    def create(self, run_id, lane_id, start_at=None):
        with self._lock:
            if run_id in self.runs:
                return self.runs[run_id]
            log = JsonlEventLog(self.data_dir / (run_id + ".jsonl"))
            cp = log.load_checkpoint()
            restored_start = (
                start_at
                or (datetime.fromisoformat(cp["start_at"]) if cp and cp.get("start_at") else None)
                or datetime.now(timezone.utc)
            )
            run = RealtimeRun(
                run_id,
                self.session_factory(lane_id),
                lane_id=lane_id,
                start_at=restored_start,
                data_dir=self.data_dir,
                lane_resolver=self.lane_resolver,
            )
            self.runs[run_id] = run
            return run

    def load_existing(self, run_id):
        with self._lock:
            if run_id in self.runs:
                return self.runs[run_id]
            cp = JsonlEventLog(self.data_dir / (run_id + ".jsonl")).load_checkpoint()
            if not cp or cp.get("simulation_run_id") != run_id:
                return None
            lane_id = str(cp.get("lane_id") or "")
            return self.create(run_id, lane_id)
