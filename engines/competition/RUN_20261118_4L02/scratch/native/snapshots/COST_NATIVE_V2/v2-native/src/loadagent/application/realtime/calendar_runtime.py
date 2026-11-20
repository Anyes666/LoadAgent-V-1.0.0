"""Wall-calendar scheduler. Only received inputs reach InteractiveSession.

A stopped browser does not stop this worker. A stopped worker never rewrites dates.
Persistence is local and simulation-only; uncertain in-flight inputs fail closed.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, is_dataclass
from hashlib import sha256
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import queue
import threading

from src.loadagent.application.dispatch.contracts import load_lane_fixture, WHOLE_ORDER_POLICY
from src.loadagent.application.dispatch.interactive import InteractiveSession
from .calendar_business import VERSION as BUSINESS_VERSION, business_facts, route_id
from src.loadagent.application.realtime.decision_snapshot_adapter import (
    capture_realtime_decision_snapshot,
)
from src.loadagent.application.realtime.warehouse_load_adapter import replay_warehouse_load_events
from src.loadagent.domain.safe_candidates import select_safe_top3
from src.loadagent.domain.operational_contracts import MoneyAmount
from src.loadagent.application.dispatch.order_source import OrderEvent
from .calendar_operations import CalendarOperations
from .calendar_tail_shadow import evaluate_tail_shadow
from .calendar_release_timing import release_time_check
from .calendar_reservations import (
    ReservationBook,
    evaluate_reservation,
    release_reservation,
    reservation_matching_status,
    source_fingerprint,
)
from src.loadagent.application.simulation.state_codec import (
    export_session_state,
    restore_session_state,
)
from .calendar_history_facts import capture_history_facts, producer_fingerprint, runtime_parameters
from src.loadagent.infrastructure.persistence.calendar_history import (
    CONTRACT as HISTORY_CONTRACT,
    CalendarHistoryError,
    CalendarHistoryRepository,
    CalendarHistoryStore,
    fingerprint,
    validate_run_id,
)
from .calendar_plan import LOCAL_TZ, LANES, normalize_plan, plan_identity, timestamp, vehicle_profiles


def now_local():
    return datetime.now(timezone.utc).astimezone(LOCAL_TZ)


def _json_default(value):
    if isinstance(value, datetime):
        return value.isoformat()
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    if is_dataclass(value):
        return asdict(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _write_json(path, value):
    temporary = path.with_suffix(".new")
    with temporary.open("w", encoding="utf-8") as stream:
        # Encode once instead of issuing a Python write for every JSON token.
        # Preserve exact JSON options and the same fsync -> atomic replace order.
        stream.write(json.dumps(value, ensure_ascii=False, allow_nan=False, default=str))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def calendar_run_identity(plan_fingerprint, request_hash=None):
    identity = (
        sha256(("calendar-independent-v1:" + request_hash).encode("utf-8")).hexdigest()
        if request_hash
        else plan_fingerprint
    )
    return "CAL-" + identity[:20]


class CalendarRun:
    def __init__(
        self,
        plan,
        directory,
        *,
        now=now_local,
        session_factory=None,
        shadow_advisor=None,
        restore=False,
        restore_stop=None,
        restore_progress=None,
        run_id=None,
        request_hash=None,
        version_label="",
        history_store=None,
        checkpoint_policy="each_refresh",
        shadow_snapshot_policy="each_refresh",
        history_flush_policy="each_refresh",
    ):
        if checkpoint_policy not in ("each_refresh", "terminal_only"):
            raise ValueError("unknown_calendar_checkpoint_policy")
        self._checkpoint_policy = checkpoint_policy
        if history_flush_policy not in ("each_refresh", "logical_boundary"):
            raise ValueError("unknown_calendar_history_flush_policy")
        if history_flush_policy == "logical_boundary" and checkpoint_policy != "terminal_only":
            raise ValueError("logical_boundary_history_requires_offline_checkpoint")
        self._history_flush_policy = history_flush_policy
        if shadow_snapshot_policy not in ("each_refresh", "terminal_only"):
            raise ValueError("unknown_calendar_shadow_snapshot_policy")
        if shadow_snapshot_policy == "terminal_only" and shadow_advisor is not None:
            raise ValueError("shadow_advisor_requires_live_snapshots")
        self._shadow_snapshot_policy = shadow_snapshot_policy
        self._deferred_shadow_capture = None
        self._restore_stop = restore_stop
        self._restore_progress = restore_progress
        if plan.get("contract_version") == BUSINESS_VERSION:
            plan = normalize_plan(plan)
        elif not restore and "order_transport_policy" not in plan:
            # Direct v1 construction is also a new run: persist its rule identity
            # before fingerprinting. Never upgrade an old restored run here.
            plan = {**plan, "order_transport_policy": WHOLE_ORDER_POLICY}
        self.plan = plan
        self.run_id = validate_run_id(
            run_id or calendar_run_identity(plan_identity(plan), request_hash)
        )
        self._history_store = history_store or CalendarHistoryStore(
            Path(directory) / "history.sqlite3"
        )
        self._history_events = []
        self._history_seq = 0
        self._history_producer = producer_fingerprint()
        self.directory = Path(directory) / self.run_id
        self.directory.mkdir(parents=True, exist_ok=True)
        self.now = now
        self._session_factory = session_factory or self._new_session
        self._shadow_advisor = shadow_advisor
        self._lock = threading.RLock()
        self._view_lock = threading.Lock()
        self._sessions = {}
        self._session_views = {}
        self._shadow_snapshots = {}
        self._shadow_advice = {}
        self._tail_shadow = {}
        self._vehicle_load_snapshots = {}
        self._load_event_projections = []
        self._jobs = queue.Queue()
        self._reservation_wakes = {}
        self._compute_stop = threading.Event()
        self._compute_thread = None
        self._last_sync = {}
        self.status = "READY"
        self.reason = "待开启；只在计划中的真实日期和时间发送"
        self.seq = 0
        self.rows = [
            {**deepcopy(e), "status": "PENDING", "accepted_at": None, "late_by_seconds": None}
            for e in plan["events"]
        ]
        self.created_at = self.now()
        self.origin = self.created_at.date()
        self._last_scan = None
        self._cached = {}
        self._read_epoch = object()
        self._read_revision = 0
        self._journal_path = self.directory / "events.jsonl"
        self._operations_path = self.directory / "operations.json"
        saved_ops = (
            json.loads(self._operations_path.read_text(encoding="utf-8"))
            if self._operations_path.exists()
            else None
        )
        self._operations = CalendarOperations(
            self.plan.get("operations"),
            saved_ops,
            business_policy=self.plan.get("business_policy"),
        )
        self._reservation_book = (
            ReservationBook()
            if self._operations.data["settings"].get("rolling_matching_enabled")
            else None
        )
        self._operations_running = False
        self._operations_restarted = restore
        if restore:
            self._restore()
        parameters = runtime_parameters(plan, load_lane_fixture())
        saved_header = (
            json.loads((self.directory / "plan.json").read_text(encoding="utf-8"))
            if restore
            else None
        )
        registration = saved_header.get("history_registration") if saved_header else None
        if registration:
            if (
                registration.get("run_id") != self.run_id
                or registration.get("plan_fingerprint") != plan_identity(plan)
                or registration.get("parameters_fingerprint") != fingerprint(parameters)
            ):
                raise CalendarHistoryError("保存的实时运行身份或参数与当前配置不一致，未恢复发射。")
            try:
                known = {
                    m["run_id"]: m
                    for m in CalendarHistoryRepository(self._history_store.path).catalog()
                }
            except CalendarHistoryError:
                # Missing store may register the run as blocked, but a damaged store is never rebuilt.
                if self._history_store.path.exists():
                    raise
                known = {}
            if self.run_id not in known:
                registration = {**registration, "coverage": "MISSING_HISTORY"}
            elif (
                known[self.run_id]["coverage"] == "FULL_FROM_REGISTRATION"
                and not known[self.run_id]["latest_seq"]
            ):
                raise CalendarHistoryError("历史首观察点缺失，禁止从重启后的状态补造运行初态。")
        else:
            registration = {
                "contract_version": HISTORY_CONTRACT,
                "run_id": self.run_id,
                "identity_mode": "INDEPENDENT_REQUEST" if request_hash else "PLAN_IDENTITY",
                "request_hash": request_hash,
                "version_label": version_label,
                "created_at": self.created_at.isoformat(),
                "business_dates": sorted({e["at"][:10] for e in plan["events"]}),
                "plan_fingerprint": plan_identity(plan),
                "parameters": parameters,
                "parameters_fingerprint": fingerprint(parameters),
                "producer_fingerprint": self._history_producer,
                "coverage": "LEGACY_NO_PREFIX" if restore else "FULL_FROM_REGISTRATION",
                "planned_orders": sum(e["kind"] == "ORDER_ARRIVAL" for e in plan["events"]),
                "planned_pieces": sum(
                    e["payload"]["quantity"] for e in plan["events"] if e["kind"] == "ORDER_ARRIVAL"
                ),
                "planned_vehicles": sum(
                    e["payload"]["count"] for e in plan["events"] if e["kind"] == "VEHICLE_ARRIVAL"
                ),
            }
        if not restore:
            # Persist full identity before database registration: a crash cannot turn a new
            # independent version into a legacy content-identity run on the next startup.
            _write_json(
                self.directory / "plan.json",
                {
                    "plan": plan,
                    "created_at": self.created_at.isoformat(),
                    "history_registration": registration,
                },
            )
        self._history_registration = self._history_store.register(registration)
        self._refresh()

    def _new_session(self, lane_name):
        lane = deepcopy(load_lane_fixture())
        profiles = vehicle_profiles(e for e in self.plan["events"] if e["lane"] == lane_name)
        lane["vehicle_types"] = list(profiles.values())
        lane["lane_id"] = LANES.get(lane_name, route_id(lane_name))
        lane["destination"] = lane_name
        contract = self.plan.get("business_contract")
        return InteractiveSession(
            lane,
            strategy="S1",
            deep_check="block_space",
            auto_commit=not bool(
                self.plan.get("operations", {}).get("rolling_matching_enabled", False)
            ),
            # Absent in old plans: preserve historical coordinates on replay/restore.
            layout_refinement_enabled=self.plan.get("operations", {}).get(
                "layout_refinement_enabled", False
            ),
            business_contract=contract,
            order_transport_policy=self.plan["order_transport_policy"],
            work_dir=self.directory / "calculation" / lane["lane_id"],
        )

    def project_dispatch_load_events(
        self, *, lane: str, dispatch_id: str, scenario_id: str, simulated_at
    ):
        """Persist one idempotent dispatch load-event projection into this run."""
        session = self._sessions.get(lane)
        if session is None:
            raise ValueError("lane_session_not_found")
        marker = f"{self.run_id}:{lane}:{dispatch_id}"
        if any(row.get("projection_key") == marker for row in self._load_event_projections):
            return {"status": "IDEMPOTENT_REPLAY", "projection_key": marker}
        events = session.project_dispatch_load_events(
            dispatch_id, scenario_id=scenario_id, simulated_at=simulated_at
        )
        result = self.apply_warehouse_events(events)
        projection = {
            "projection_key": marker,
            "lane": lane,
            "dispatch_id": dispatch_id,
            "event_ids": [event.event_id for event in events],
            "status": result["status"],
        }
        self._load_event_projections.append(projection)
        self._record("LOAD_EVENTS_PROJECTED", projection)
        self._refresh()
        return {**result, "projection": projection}

    def apply_warehouse_events(self, events):
        """Apply actual/simulated warehouse events to the read-only run view."""
        result = replay_warehouse_load_events(events)
        self._vehicle_load_snapshots = result.get("snapshots") or {}
        self._refresh()
        return result

    def _capture_shadow_snapshots(
        self, views, instant, trigger_event_id, trigger_event_type, sessions=None, *, force=False
    ):
        """Capture causal inputs for future rolling advice; never changes S1 facts."""
        if self._shadow_snapshot_policy == "terminal_only" and not force:
            self._deferred_shadow_capture = (
                views,
                instant,
                trigger_event_id,
                trigger_event_type,
                sessions,
            )
            return
        captured = {}
        for lane, view in views.items():
            try:
                orders = []
                raw_payload_by_order = {
                    str(row.get("payload", {}).get("order_id")): row.get("payload", {})
                    for row in self.rows
                    if row.get("kind") == "ORDER_ARRIVAL"
                    and row.get("lane") == lane
                    and row.get("status") == "SENT"
                }
                for raw in view.get("orders") or []:
                    order = deepcopy(raw)
                    # InteractiveSession intentionally keeps a compact S1
                    # order shape. Reattach only advisor economics from the
                    # accepted input payload for the read-only shadow view.
                    source = raw_payload_by_order.get(str(order.get("order_id"))) or {}
                    for field in ("freight_currency", "unit_revenue", "unit_attributable_cost"):
                        if field not in order and field in source:
                            order[field] = deepcopy(source[field])
                    if order.get("dispatched_day") is not None:
                        continue
                    if order.get("cargo_ready_at") is None:
                        day = order.get("arrival_day")
                        hour = order.get("arrival_hour")
                        if day is None or hour is None:
                            continue
                        from datetime import timedelta

                        ready_day = self.origin + timedelta(days=int(day) - 1)
                        minutes = round(float(hour) * 60)
                        order["cargo_ready_at"] = datetime.combine(
                            ready_day, datetime.min.time(), tzinfo=instant.tzinfo
                        ) + timedelta(minutes=minutes)
                    order.setdefault("allow_split", False)
                    order.setdefault("forbidden_vehicle_type_ids", [])
                    order.setdefault("incompatible_order_ids", [])
                    orders.append(order)
                vehicles = []
                fixture_types = {
                    row["vehicle_type_id"]: row
                    for row in vehicle_profiles(self.rows).values()
                }
                for vehicle_type_id, count in (view.get("vehicles") or {}).items():
                    spec = fixture_types.get(str(vehicle_type_id), {})
                    for index in range(max(0, int(count))):
                        vehicles.append(
                            {
                                "vehicle_instance_id": f"{vehicle_type_id}-AVAILABLE-{index + 1:03d}",
                                "vehicle_type_id": str(vehicle_type_id),
                                "lane_id": str(view.get("lane_id") or lane),
                                "dispatch_eligible": True,
                                "approved_for_rolling_dispatch": True,
                                "available_at": instant.isoformat(),
                                "dispatch_cost": MoneyAmount.known(
                                    float(spec.get("fixed_cost", 0.0))
                                ),
                                "backhaul": {"return_mode": "NONE"},
                                "volume_m3": float(spec.get("volume_m3") or 1.0),
                                "max_weight_kg": float(spec.get("max_weight_kg") or 1.0),
                                "state_change_count": 0,
                            }
                        )
                selection = select_safe_top3([])
                # The default realtime path must not run a second candidate
                # search merely to build an unused shadow snapshot. Enable
                # candidate projection only when an explicit shadow advisor
                # has been injected.
                if (
                    self._shadow_advisor is not None
                    and sessions
                    and lane in sessions
                    and trigger_event_type != "TICK"
                ):
                    selection = sessions[lane].project_candidate_selection()
                history = (self.plan.get("forecast_history") or {}).get(lane)
                if history:
                    selection = deepcopy(selection)
                    selection["forecast_history"] = deepcopy(history)
                    from src.loadagent.domain.operational_contracts import canonical_sha256

                    selection.pop("selection_sha256", None)
                    selection["selection_sha256"] = canonical_sha256(selection)
                snapshot_event_type = {
                    "ORDER_ARRIVAL": "ORDER_ARRIVED",
                    "VEHICLE_ARRIVAL": "VEHICLE_AVAILABLE",
                }.get(trigger_event_type, trigger_event_type)
                snapshot = capture_realtime_decision_snapshot(
                    run_id=self.run_id,
                    lane_id=str(view.get("lane_id") or lane),
                    decision_at=instant,
                    trigger_event_id=trigger_event_id,
                    trigger_event_type=snapshot_event_type,
                    trigger_sequence=max(1, self.seq),
                    active_orders=orders,
                    available_vehicles=vehicles,
                    vehicle_load_states=(
                        list(self._vehicle_load_snapshots.values())
                        or view.get("vehicle_load_states")
                        or []
                    ),
                    candidate_selection=selection,
                    data_quality_status="READY_FOR_REALTIME_SHADOW_WITH_DEFAULTS",
                )
                captured[lane] = snapshot.to_dict()
                if self._shadow_advisor is not None:
                    self._shadow_advice[lane] = (
                        self._shadow_advisor.advise_for_session(snapshot, sessions[lane])
                        if hasattr(self._shadow_advisor, "advise_for_session")
                        else self._shadow_advisor.advise(snapshot)
                    )
            except Exception as exc:
                captured[lane] = {
                    "status": "SNAPSHOT_BLOCKED",
                    "error": type(exc).__name__ + ": " + str(exc),
                }
        self._shadow_snapshots = captured

    def _record(self, kind, data):
        record = {
            "seq": self.seq + 1,
            "simulation_run_id": self.run_id,
            "type": kind,
            "recorded_at": self.now().isoformat(),
            "payload": data,
        }
        with self._journal_path.open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps(record, ensure_ascii=False, allow_nan=False, default=str) + "\n"
            )
            stream.flush()
            os.fsync(stream.fileno())
        self.seq += 1
        self._history_events.append(record)

    def _synchronize(self, lane, instant, scan=False):
        session = self._sessions.get(lane)
        if session is None:
            session = self._session_factory(lane)
            self._sessions[lane] = session
        previous = self._last_sync.get(lane)
        # Civil time is assigned explicitly; InteractiveSession.advance compresses nights.
        # Preserve its existing daily cutoff event rather than changing it to midnight.
        if previous is not None:
            for day in range(
                (previous.date() - self.origin).days + 1, (instant.date() - self.origin).days + 2
            ):
                cutoff = (day, session.day_end_hour)
                old = (
                    (previous.date() - self.origin).days + 1,
                    previous.hour + previous.minute / 60 + previous.second / 3600,
                )
                new = (
                    (instant.date() - self.origin).days + 1,
                    instant.hour + instant.minute / 60 + instant.second / 3600,
                )
                if old < cutoff <= new:
                    session.day, session.hour = cutoff
                    session._emit(OrderEvent("day_end", day, session.day_end_hour))
        session.day = (instant.date() - self.origin).days + 1
        session.hour = (
            instant.hour + instant.minute / 60 + (instant.second + instant.microsecond / 1e6) / 3600
        )
        self._last_sync[lane] = instant
        if scan:
            session.advance(0)  # scan only; no elapsed-time compression
        return session

    def _deliver(self, row, accepted):
        session = self._synchronize(row["lane"], accepted)
        if row["kind"] == "ORDER_ARRIVAL":
            payload = deepcopy(row["payload"])
            if self.plan.get("business_policy"):
                # Do not shift a late-but-accepted scan across midnight or extend its SLA.
                scan = timestamp(payload["warehouse_scan_at"])
                payload["arrival_day"] = (scan.date() - self.origin).days + 1
                payload["arrival_hour"] = (
                    scan.hour + scan.minute / 60 + (scan.second + scan.microsecond / 1e6) / 3600
                )
                session.add_order_batch([payload], use_csv_time=True)
            else:
                session.add_order_batch([payload])
        else:
            session.add_vehicles(row["payload"]["vehicle_type_id"], row["payload"]["count"])

    def _check_restore_cancelled(self):
        if self._restore_stop is not None and self._restore_stop.is_set():
            raise InterruptedError("calendar_restore_cancelled")

    def _restore(self):
        self._check_restore_cancelled()
        saved = json.loads((self.directory / "plan.json").read_text(encoding="utf-8"))
        self.created_at = timestamp(saved["created_at"])
        self.origin = self.created_at.date()
        by_id = {row["event_id"]: row for row in self.rows}
        pending = set()
        if self._journal_path.exists():
            lines = self._journal_path.read_text(encoding="utf-8").splitlines()
            if self._restore_progress:
                self._restore_progress(0, len(lines))
            for index, line in enumerate(lines, 1):
                self._check_restore_cancelled()
                record = json.loads(line)
                if record["seq"] != self.seq + 1 or record["simulation_run_id"] != self.run_id:
                    raise ValueError("日历发射日志序号不完整，拒绝继续发送")
                self.seq = record["seq"]
                self._history_events.append(record)
                p = record["payload"]
                if record["type"] == "BEGIN":
                    pending.add(p["event_id"])
                elif record["type"] == "ACCEPTED":
                    row = by_id[p["event_id"]]
                    self._deliver(row, timestamp(p["accepted_at"]))
                    row.update({**p, "status": "SENT"})
                elif record["type"] == "ROLLING_RESERVATION":
                    if self._reservation_book is None:
                        raise ValueError("rolling_journal_without_opt_in")
                    self._reservation_book.apply(p["event"])
                elif record["type"] == "ROLLING_RELEASE":
                    if self._reservation_book is None:
                        raise ValueError("rolling_release_without_opt_in")
                    self._reservation_book.apply(p["event"])
                    if fingerprint(p["session_state"]) != p["session_state_sha256"]:
                        raise ValueError("rolling_release_state_hash_mismatch")
                    self._sessions[p["lane"]] = restore_session_state(p["session_state"])
                elif record["type"] == "TAIL_SHADOW_OBSERVED":
                    if (
                        self._reservation_book is None
                        or fingerprint(p["observations"]) != p["observations_sha256"]
                    ):
                        raise ValueError("tail_shadow_observation_invalid")
                    self._tail_shadow = deepcopy(p["observations"])
                elif record["type"] == "APPLIED":
                    row = by_id[p["event_id"]]
                    row.update(p)
                    pending.discard(p["event_id"])
                elif record["type"] == "MISSED":
                    by_id[p["event_id"]].update(p)
                elif record["type"] == "SCAN_ACCEPTED":
                    instant = timestamp(p["at"])
                    for lane in list(self._sessions):
                        self._synchronize(lane, instant, scan=True)
                if self._restore_progress:
                    self._restore_progress(index, len(lines))
        self._check_restore_cancelled()
        self._session_views = self._capture_session_views()
        self.status = "ERROR" if pending else "PAUSED"
        self.reason = (
            "存在未完成的计算记录，禁止自动重发，请检查日志"
            if pending
            else "服务重启后已恢复已接收输入；请明确恢复发射，停机期间错过的项不会补发"
        )

    def _missed(self, row, reason):
        data = {"event_id": row["event_id"], "status": "MISSED", "reason": reason}
        self._record("MISSED", data)
        row.update(data)

    def control(self, action):
        with self._lock:
            if action not in {"start", "pause"}:
                raise ValueError("只允许开启发射或暂停发射")
            if self.status == "ERROR":
                raise ValueError(self.reason)
            if action == "start":
                if self.status == "RUNNING":
                    return self.snapshot()
                current = self.now()
                for row in self.rows:
                    if row["status"] == "PENDING" and timestamp(row["at"]) < current:
                        self._missed(row, "开启/恢复时已过计划时间，不补发")
                if self._operations_restarted:
                    candidate = CalendarOperations(saved=self._operations.data)
                    candidate.resume(current)
                    _write_json(self._operations_path, candidate.data)
                    self._operations = candidate
                    self._operations_restarted = False
                self._operations_running = True
                self.status = "RUNNING"
                self.reason = "按服务器真实日历自动发送；不加速、不重设日期"
            else:
                self.status = "PAUSED"
                self.reason = "只暂停发射，现实时间继续；错过的时刻不会补发"
            self._record("CONTROL", {"action": action})
            self._refresh()
            return self.snapshot()

    def _advance_operations(self, current):
        if not self._operations_running or self.status == "ERROR":
            return False
        if not self._operations.has_due_work(self.rows, self._session_views, current):
            return False
        candidate = CalendarOperations(saved=self._operations.data)
        if not candidate.advance(self.rows, self._session_views, current):
            return False
        old_departed = {
            v["vehicle_id"] for v in self._operations.data["vehicles"] if v["state"] == "DISPATCHED"
        }
        _write_json(self._operations_path, candidate.data)
        self._operations = candidate
        if self._reservation_book and any(
            v["state"] == "DISPATCHED" and v["vehicle_id"] not in old_departed
            for v in candidate.data["vehicles"]
        ):
            # Finite operational boundary trigger; do not wait a minute after bay release.
            self._record("SCAN_ACCEPTED", {"at": current.isoformat(), "cause": "BAY_AVAILABLE"})
            self._jobs.put(("SCAN", None, current))
        return True

    def pump(self):
        with self._lock:
            if self.status != "RUNNING":
                try:
                    if self._advance_operations(self.now()):
                        self._refresh()
                except Exception as exc:
                    self.status = "ERROR"
                    self.reason = f"仿真作业失败，已停止：{type(exc).__name__}: {exc}"
                    self._refresh(persist=False)
                return
            current = self.now()
            try:
                for row in self.rows:
                    if row["status"] != "PENDING" or timestamp(row["at"]) > current:
                        continue
                    actual = self.now()  # include any prior solver latency
                    lateness = (actual - timestamp(row["at"])).total_seconds()
                    if lateness > 2.0:
                        self._missed(
                            row, f"已错过发送窗口（晚 {lateness:.3f} 秒）；系统未改日期或补发"
                        )
                        continue
                    accepted = {
                        "event_id": row["event_id"],
                        "status": "QUEUED",
                        "accepted_at": actual.isoformat(),
                        "late_by_seconds": lateness,
                    }
                    self._record("ACCEPTED", accepted)
                    row.update(accepted)
                    self._jobs.put(("INPUT", deepcopy(row), actual))
                if self._reservation_book is not None:
                    for lane, head in self._reservation_book.data["lanes"].items():
                        due = head.get("next_evaluation_at")
                        token = (head["version"], due)
                        if (
                            due
                            and timestamp(due) <= current
                            and self._reservation_wakes.get(lane) != token
                        ):
                            self._record(
                                "SCAN_ACCEPTED",
                                {
                                    "at": current.isoformat(),
                                    "cause": "ROLLING_RELEASE_TIMER",
                                    "lane": lane,
                                    "scheduled_at": due,
                                    "reservation_version": head["version"],
                                },
                            )
                            self._jobs.put(("SCAN", None, current))
                            self._reservation_wakes[lane] = token
                # Retain time-sensitive dispatch rules without running a solver every frame.
                minute = current.replace(second=0, microsecond=0)
                if minute != self._last_scan:
                    self._record("SCAN_ACCEPTED", {"at": current.isoformat()})
                    self._jobs.put(("SCAN", None, current))
                    self._last_scan = minute
                self._advance_operations(current)
                if all(row["status"] != "PENDING" for row in self.rows):
                    self.reason = "所有计划项已处理；后台继续按现实时间检查待配货物"
                self._refresh()
            except Exception as exc:
                self.status = "ERROR"
                self.reason = f"计算/持久化失败，发射已停止：{type(exc).__name__}: {exc}"
                self._refresh(persist=False)

    def _project_new_dispatches(self, before, instant):
        """Project only newly committed dispatches; projection failures never block S1."""
        for lane, session in self._sessions.items():
            old_ids = set(before.get(lane, ()))
            for dispatch in session.dispatches:
                dispatch_id = str(dispatch.get("dispatch_id") or "")
                if not dispatch_id or dispatch_id in old_ids:
                    continue
                try:
                    self.project_dispatch_load_events(
                        lane=lane,
                        dispatch_id=dispatch_id,
                        scenario_id=self.run_id,
                        simulated_at=instant,
                    )
                except Exception as exc:
                    self._record(
                        "LOAD_EVENTS_BLOCKED",
                        {
                            "lane": lane,
                            "dispatch_id": dispatch_id,
                            "reason_code": type(exc).__name__,
                            "detail": str(exc),
                        },
                    )

    def _update_reservations(self):
        if self._reservation_book is None:
            return
        for lane, session in list(self._sessions.items()):
            with self._lock:
                instant = self.now()
                self._advance_operations(instant)
                ops = self._operations.snapshot()
                rows = deepcopy(self.rows)
                enabled = self._operations_running and self.status != "ERROR"
            # All geometric work is outside the scheduler lock.
            evaluation = evaluate_reservation(
                session,
                ops,
                lane,
                rows,
                instant,
                business=bool(self.plan.get("business_policy")),
                previous=(self._reservation_book.data["lanes"].get(lane) or {}).get("proposal"),
            )
            proposed = evaluation.get("proposal")
            clone, release = (
                release_reservation(session, proposed, ops, lane, instant)
                if enabled and proposed
                else (None, None)
            )
            if release:
                evaluation["release_check"] = deepcopy(release)
            with self._lock:
                if not self._jobs.empty():
                    evaluation["release_delay_reason"] = "accepted_inputs_pending"
                event = self._reservation_book.observed_event(lane, evaluation, instant)
                if event:
                    self._record("ROLLING_RESERVATION", {"event": event})
                    self._reservation_book.apply(event)
                if self.plan.get('accounting') and self._operations.observe_resource_pressure(lane, evaluation, instant):
                    _write_json(self._operations_path, self._operations.data)
                if (
                    clone is None
                    or not self._jobs.empty()
                    or not self._operations_running
                    or self.status == "ERROR"
                ):
                    continue
                current = self.now()
                if proposed["source_sha256"] != source_fingerprint(
                    session, self._operations.snapshot(), lane, current
                ):
                    continue  # New minute/input/vehicle change: re-evaluate at next causal trigger.
                reason = release_time_check(proposed, current)
                if reason:
                    # Geometry latency can cross an exact latest-start boundary. Re-evaluate
                    # once on current facts rather than committing a stale on-time promise.
                    self._record("SCAN_ACCEPTED", {"at": current.isoformat(), "cause": reason})
                    self._jobs.put(("SCAN", None, current))
                    continue
                event = self._reservation_book.released_event(lane, release, current)
                # Journal before adopting any resource consumption. A partial INPUT remains
                # blocked on restore until its APPLIED is saved; no duplicate auto-release.
                state = export_session_state(clone)
                self._record(
                    "ROLLING_RELEASE",
                    {
                        "lane": lane,
                        "event": event,
                        "session_state": state,
                        "session_state_sha256": fingerprint(state),
                    },
                )
                self._reservation_book.apply(event)
                self._sessions[lane] = clone

    def _observe_tail_shadow(self):
        if self._reservation_book is None:
            return
        with self._lock:
            ops, instant = self._operations.snapshot(), self.now()
        observations = {}
        for lane, session in self._sessions.items():
            try:
                observations[lane] = evaluate_tail_shadow(session, ops, lane, instant)
            except Exception as exc:
                observations[lane] = {
                    "status": "SHADOW_BLOCKED",
                    "reason": "shadow_evaluation_failed",
                    "exception_type": type(exc).__name__,
                    "observed_at": instant.isoformat(),
                    "source_operation_revision": ops["revision"],
                    "can_writeback": False,
                    "production_release_allowed": False,
                    "vehicles": [],
                }
        with self._lock:
            # Original source revision/time stays explicit even if operations moved
            # during rule checks. UI must not label an old observation as current.
            self._record(
                "TAIL_SHADOW_OBSERVED",
                {
                    "observations": observations,
                    "observations_sha256": fingerprint(observations),
                },
            )
            self._tail_shadow = observations

    def _capture_session_views(self, *, full_logs=False):
        """Own changed session facts; reuse independently owned unchanged log entries."""
        views = {}
        for lane, session in self._sessions.items():
            source = session.snapshot()
            book = getattr(self, "_reservation_book", None)
            if book is not None:
                source["matching_status"] = reservation_matching_status(
                    source["matching_status"],
                    book.data["lanes"].get(lane) or {},
                )
            log = source.get("decision_log")
            previous_view = self._session_views.get(lane, {})
            view = {
                key: previous_view[key]
                if key in previous_view and previous_view[key] == item
                else deepcopy(item)
                for key, item in source.items()
                if key != "decision_log"
            }
            if log is None:
                views[lane] = deepcopy(source)
                continue
            if (
                not full_logs
                and getattr(self, "_checkpoint_policy", None) == "terminal_only"
                and self.plan.get("generation", {}).get("kind") == "SYNTHETIC_FIXED_WAREHOUSE_V1"
            ):
                # Offline scene/history facts never consume diagnostic decision
                # logs. Preserve the full mutable originals in each session and
                # capture them once in the final checkpoint, rather than copying
                # and comparing every old scan entry at every minute boundary.
                view["decision_log"] = []
                views[lane] = view
                continue
            previous = self._session_views.get(lane, {}).get("decision_log", [])
            # A log entry may be amended (for example by shadow policy). Compare
            # every entry, rather than assuming an append-only prefix. Retained
            # entries belong to published views, never to the mutable session.
            if log[: len(previous)] == previous:
                # Compare the entire prefix in C; still detect amended entries.
                view["decision_log"] = previous + deepcopy(log[len(previous) :])
            else:
                view["decision_log"] = [
                    previous[index]
                    if index < len(previous) and previous[index] == entry
                    else deepcopy(entry)
                    for index, entry in enumerate(log)
                ]
            views[lane] = view
        return views

    def compute_one(self):
        try:
            kind, row, instant = self._jobs.get_nowait()
        except queue.Empty:
            return False
        try:
            if kind == "INPUT":
                self._deliver(row, instant)
            else:
                for lane in list(self._sessions):
                    self._synchronize(lane, instant, scan=True)
            self._update_reservations()
            views = self._capture_session_views()
            if self._reservation_book is not None:
                with self._lock:
                    # Released work is fixed. Start it before read-only geometric
                    # analysis can consume its remaining exact-deadline slack.
                    self._session_views = views
                    self._advance_operations(self.now())
            self._observe_tail_shadow()
            with self._lock:
                if kind == "INPUT":
                    actual_row = next(
                        item for item in self.rows if item["event_id"] == row["event_id"]
                    )
                    applied = {
                        "event_id": row["event_id"],
                        "status": "SENT",
                        "computed_at": self.now().isoformat(),
                    }
                    self._record("APPLIED", applied)
                    actual_row.update(applied)
                else:
                    self._record("SCAN", {"at": instant.isoformat()})
                self._session_views = views
                self._capture_shadow_snapshots(
                    views,
                    instant,
                    row["event_id"] if kind == "INPUT" else f"SCAN-{self.seq + 1}",
                    row["kind"] if kind == "INPUT" else "TICK",
                    self._sessions,
                )
                if self._reservation_book is None:
                    # Preserve the legacy A/B ordering; rolling mode advanced the
                    # fixed task before its read-only shadow above.
                    self._advance_operations(self.now())
                self._refresh()
        except Exception as exc:
            with self._lock:
                self.status = "ERROR"
                self.reason = f"计算或作业持久化失败，已停止：{type(exc).__name__}: {exc}"
                self._refresh(persist=False)
        finally:
            self._jobs.task_done()
        return True

    def start_compute(self):
        self._compute_thread = threading.Thread(
            target=self._compute_loop, name="calendar-compute-" + self.run_id, daemon=True
        )
        self._compute_thread.start()

    def _compute_loop(self):
        while not self._compute_stop.wait(0.05):
            if self.status != "ERROR":
                self.compute_one()

    def close(self):
        self._compute_stop.set()
        if self._compute_thread:
            self._compute_thread.join(timeout=35)

    def _refresh(self, *, persist=True, force_history=False):
        previous_rows = self._cached.get("rows", [])
        snapshot_ids = {
            lane: row.get("snapshot_id")
            for lane, row in self._shadow_snapshots.items()
            if isinstance(row, dict) and row.get("snapshot_id")
        }
        value = {
            "run_id": self.run_id,
            "status": self.status,
            "reason": self.reason,
            "seq": self.seq,
            "run_context": {
                "run_id": self.run_id,
                "mode": "WALL_CALENDAR",
                "time_scale": 1,
                "snapshot_ids": snapshot_ids,
                "source": "CALENDAR_RUN_FACTS",
            },
            "created_at": self.created_at.isoformat(),
            "history": {
                "business_dates": self._history_registration["business_dates"],
                "registration_no": self._history_registration["registration_no"],
                "coverage": self._history_registration["coverage"],
                "plan_fingerprint": self._history_registration["plan_fingerprint"],
                "parameters_fingerprint": self._history_registration["parameters_fingerprint"],
                "version_label": self._history_registration["version_label"],
                "database_contract": HISTORY_CONTRACT,
            },
            "rows": [
                previous_rows[index]
                if index < len(previous_rows) and previous_rows[index] == row
                else deepcopy(row)
                for index, row in enumerate(self.rows)
            ],
            # Captured views own their nested values and are replaced as a whole.
            # Public snapshot reads detach them at the JSON boundary below.
            "sessions": dict(self._session_views),
            "order_transport_policy": self.plan.get("order_transport_policy"),
            "vehicle_load_snapshots": deepcopy(self._vehicle_load_snapshots),
            "load_event_projections": deepcopy(self._load_event_projections),
            # Capture produces detached to_dict values and replaces the entire
            # mapping. Public reads still detach at the JSON boundary.
            "shadow_snapshots": dict(self._shadow_snapshots),
            "shadow_advice": deepcopy(self._shadow_advice),
            **(
                {
                    "rolling_matching": self._reservation_book.snapshot(),
                    "fixed_tail_shadow": deepcopy(self._tail_shadow),
                }
                if self._reservation_book
                else {}
            ),
            "operations": (
                self._cached["operations"]
                if self._cached.get("operations", {}).get("revision")
                == self._operations.data["revision"]
                else self._operations.snapshot()
            ),
            "time_mode": "WALL_CALENDAR",
            "timezone": "UTC+08:00",
            "time_scale": 1,
            "economics": "ORDER_AND_VEHICLE_INPUT_LEDGER_WITH_3000_GATE"
            if self.plan.get("business_policy")
            else "SIMULATION_FIXTURE_NOT_ENTERPRISE_CALIBRATED",
            **(
                {
                    "business_policy": deepcopy(self.plan["business_policy"]),
                    "lane_catalog": {r["lane"]: route_id(r["lane"]) for r in self.rows},
                }
                if self.plan.get("business_policy")
                else {}
            ),
        }
        if self.plan.get('accounting'):
            from .calendar_business_ledger import build_business_ledger

            value['business_ledger'] = build_business_ledger(
                {**value, 'server_now': self.now().isoformat()}, self.plan['accounting'])
        if (
            persist
            and (self._history_flush_policy == "each_refresh" or force_history)
            and self._history_registration["coverage"] == "FULL_FROM_REGISTRATION"
        ):
            try:
                facts = capture_history_facts(value, self._history_events, borrow_streams=True)
                facts["state"]["producer_fingerprint"] = self._history_producer
                self._history_seq = self._history_store.append(
                    self.run_id,
                    facts,
                    self.now().isoformat(),
                    self.seq,
                    value["operations"]["revision"],
                    **({"force_observation": True} if force_history else {}),
                )
            except CalendarHistoryError as exc:
                self.status = "ERROR"
                self.reason = "历史保存失败，已停止：" + str(exc)
                self._refresh(persist=False)
                raise
        value["history"]["latest_saved_observation"] = self._history_seq
        with self._view_lock:
            self._cached = value
            self._read_revision += 1
        if persist and self._checkpoint_policy == "each_refresh":
            self.write_checkpoint()

    def write_checkpoint(self):
        """Write the complete published diagnostic state with the original durability."""
        if (
            self._checkpoint_policy == "terminal_only"
            and self.plan.get("generation", {}).get("kind") == "SYNTHETIC_FIXED_WAREHOUSE_V1"
        ):
            self._session_views = self._capture_session_views(full_logs=True)
            self._refresh(persist=False)
        if self._deferred_shadow_capture is not None:
            self._capture_shadow_snapshots(*self._deferred_shadow_capture, force=True)
            self._deferred_shadow_capture = None
            self._refresh(persist=False)
        with self._view_lock:
            value = self._cached
        _write_json(self.directory / "checkpoint.json", value)

    def catalog_entry(self):
        """Read the same published status as snapshot, without copying history."""
        with self._view_lock:
            return {"run_id": self.run_id, "status": self._cached["status"]}

    def read_token(self):
        """Published identity, including status and clock-derived business facts."""
        with self._view_lock:
            # V2 deadlines can become overdue without a new input or operation.
            # Do not reuse those facts across a moving wall clock.
            clock = self.now().isoformat() if self.plan.get("business_policy") else None
            return self._read_epoch, self._read_revision, clock

    @staticmethod
    def _read_view(source, view):
        if view == "replay":
            # Offline frames project geometry, inventory and operations; decision
            # logs remain intact in the full runtime snapshot and checkpoint.
            return {
                **{key: value for key, value in source.items() if key != "shadow_snapshots"},
                "sessions": {
                    lane: {key: value for key, value in session.items() if key != "decision_log"}
                    for lane, session in source["sessions"].items()
                },
            }
        common = {
            key: source[key]
            for key in (
                "run_id",
                "status",
                "reason",
                "seq",
                "created_at",
                "time_mode",
                "timezone",
                "time_scale",
            )
            if key in source
        }
        if view == "sender":
            return {
                **common,
                **{key: source[key] for key in ("rows", "history", "run_context") if key in source},
            }
        operations = source.get("operations") or {}
        vehicle_keys = (
            "vehicle_id",
            "source_vehicle_id",
            "lane",
            "vehicle_type_id",
            "arrived_at",
            "state",
        )
        common["operations"] = {
            "revision": operations.get("revision", 0),
            "vehicles": [
                {key: vehicle[key] for key in vehicle_keys if key in vehicle}
                for vehicle in operations.get("vehicles", [])
            ],
        }
        if view == "context":
            return common
        common["sessions"] = {
            lane: {
                "pool": session["pool"],
                "matching_status": session["matching_status"],
                "decision_log": session["decision_log"][-10:],
                "dispatches": [
                    {"dispatch_id": dispatch["dispatch_id"]} for dispatch in session["dispatches"]
                ],
            }
            for lane, session in source["sessions"].items()
        }
        for key in ("rolling_matching", "fixed_tail_shadow"):
            if key in source:
                common[key] = source[key]
        return common

    def evaluate_task_arrangement(self, *, task_events, terms, context, coverage,
                                  release_on_departure=False, previous=None):
        """Evaluate responsibility against detached current facts, without dispatching."""
        from .calendar_resource_ledger import build_task_arrangement

        return build_task_arrangement(self.snapshot(), task_events=task_events, terms=terms,
            context=context, coverage=coverage, release_on_departure=release_on_departure,
            previous=previous)

    def snapshot(self, *, view=None):
        if view not in (None, "context", "sender", "scene", "replay"):
            raise ValueError("unknown_calendar_read_view")
        with self._view_lock:
            # JSON encoding already makes an independent boundary copy. Keep
            # it under the publication lock instead of deep-copying the same
            # growing history immediately before encoding it again.
            value = dict(self._cached if view is None else self._read_view(self._cached, view))
            value["server_now"] = self.now().isoformat()
            if self.plan.get("business_policy") and view in (None, "scene", "replay"):
                # Business facts only inspect published source facts. Attach the
                # derived result to this new top-level object, then detach once.
                source = (
                    {**self._cached, "server_now": value["server_now"]}
                    if view == "scene"
                    else value
                )
                value["business_facts"] = business_facts(source)
            return json.loads(
                json.dumps(value, ensure_ascii=False, allow_nan=False, default=_json_default)
            )


class CalendarManager:
    def __init__(self, root, *, now=now_local, session_factory=None, shadow_advisor=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.now = now
        self.session_factory = session_factory
        self.shadow_advisor = shadow_advisor
        self.history_store = CalendarHistoryStore(self.root / "history.sqlite3")
        self.runs = {}
        self.failures = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._worker = None
        self._recovery_worker = None
        self._recovering = {}
        self._storage_guard = None

    def _acquire_storage_guard(self):
        # OS-owned byte/flock lock survives stale lock files, but not process exit.
        # Never unlink the file: another process may already hold the same inode.
        handle = (self.root / ".calendar-service.lock").open("a+b")
        try:
            if handle.seek(0, os.SEEK_END) == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise RuntimeError("calendar_storage_in_use: " + str(self.root.resolve())) from exc
        self._storage_guard = handle

    def recovery_state(self):
        with self._lock:
            rows = deepcopy(list(self._recovering.values()))
        return {"pending": len(rows), "runs": rows}

    def catalog(self):
        with self._lock:
            runs = list(self.runs.values())
            recovering = deepcopy(list(self._recovering.values()))
            failures = dict(self.failures)
        return {
            "runs": [r.catalog_entry() for r in runs],
            "recovering": recovering,
            "failures": failures,
        }

    def submit(self, raw, *, new_version=False, request_id=None, version_label=""):
        plan = normalize_plan(raw)
        if (
            not isinstance(new_version, bool)
            or not isinstance(version_label, str)
            or len(version_label.strip()) > 80
        ):
            raise ValueError("运行版本参数无效")
        version_label = version_label.strip()
        if any(ord(c) < 32 for c in version_label):
            raise ValueError("版本备注不能包含控制字符")
        if new_version:
            if (
                not isinstance(request_id, str)
                or not 1 <= len(request_id) <= 128
                or any(ord(c) < 33 or ord(c) > 126 for c in request_id)
            ):
                raise ValueError("新建独立版本必须提供稳定的1–128位创建请求编号；重试不能更换")
            request_hash = sha256(request_id.encode("utf-8")).hexdigest()
        else:
            if request_id is not None:
                raise ValueError("独立创建请求编号仅用于new_version=true")
            request_hash = None
        run_id = calendar_run_identity(plan_identity(plan), request_hash)
        with self._lock:
            if self._stop.is_set():
                raise ValueError("calendar_service_stopping")
            if run_id in self.runs:
                existing = self.runs[run_id]
                if (
                    plan_identity(existing.plan) != plan_identity(plan)
                    or existing._history_registration["version_label"] != version_label
                    or existing._history_registration.get("request_hash") != request_hash
                ):
                    raise CalendarHistoryError("同一创建请求与原计划或版本备注冲突，未覆盖。")
                return existing
            if run_id in self._recovering:
                raise ValueError("calendar_run_recovering: " + run_id)
            if run_id in self.failures:
                raise ValueError("calendar_run_recovery_failed: " + run_id)
            restore = (self.root / run_id / "plan.json").is_file()
            if restore:
                saved = json.loads((self.root / run_id / "plan.json").read_text(encoding="utf-8"))
                registration = saved.get("history_registration") or {}
                if (
                    plan_identity(normalize_plan(saved["plan"])) != plan_identity(plan)
                    or registration.get("version_label", "") != version_label
                ):
                    raise CalendarHistoryError(
                        "同一保存运行的创建请求与原计划或版本备注不一致，未恢复或覆盖。"
                    )
            run = CalendarRun(
                plan,
                self.root,
                now=self.now,
                session_factory=self.session_factory,
                shadow_advisor=self.shadow_advisor,
                restore=restore,
                run_id=run_id,
                request_hash=request_hash,
                version_label=version_label,
                history_store=self.history_store,
            )
            self.runs[run_id] = run
            if self._worker is not None:
                run.start_compute()
            return run

    def _restore_history(self, paths):
        for path in paths:
            if self._stop.is_set():
                break
            run_id = path.parent.name
            with self._lock:
                self._recovering[run_id]["status"] = "RESTORING"

            def progress(done, total):
                with self._lock:
                    self._recovering[run_id].update(processed_events=done, total_events=total)

            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                if saved["plan"].get("order_transport_policy") != "WHOLE_ORDER_SAME_VEHICLE_V1":
                    raise ValueError(
                        "旧运行未声明整票同车规则，禁止按新规则续算；已保存历史仍可只读查看，请新建计划。"
                    )
                plan = normalize_plan(saved["plan"])
                registration = saved.get("history_registration") or {}
                if (
                    calendar_run_identity(plan_identity(plan), registration.get("request_hash"))
                    != run_id
                ):
                    raise ValueError("calendar_saved_run_identity_mismatch")
                # Expensive replay must NOT hold the shared manager lock. Publish
                # only after the full original replay and all rule checks finish.
                run = CalendarRun(
                    plan,
                    self.root,
                    now=self.now,
                    session_factory=self.session_factory,
                    shadow_advisor=self.shadow_advisor,
                    restore=True,
                    restore_stop=self._stop,
                    restore_progress=progress,
                    run_id=run_id,
                    request_hash=registration.get("request_hash"),
                    version_label=registration.get("version_label", ""),
                    history_store=self.history_store,
                )
                with self._lock:
                    self.runs[run_id] = run
                    if not self._stop.is_set():
                        run.start_compute()
            except InterruptedError:
                if not self._stop.is_set():
                    with self._lock:
                        self.failures[run_id] = "calendar_restore_interrupted"
            except Exception as exc:
                with self._lock:
                    self.failures[run_id] = str(exc)
            finally:
                with self._lock:
                    self._recovering.pop(run_id, None)

    def start(self, *, background_restore=False):
        if self._worker is not None:
            return
        self._acquire_storage_guard()
        try:
            # Small journals first: a long archived simulation must not delay
            # every other run. The events WITHIN each journal keep their order.
            def journal_size(path):
                journal = path.parent / "events.jsonl"
                return (journal.stat().st_size if journal.exists() else 0, path.parent.name)

            paths = sorted(self.root.glob("CAL-*/plan.json"), key=journal_size)
            with self._lock:
                paths = [p for p in paths if p.parent.name not in self.runs]
                self._recovering = {
                    p.parent.name: {
                        "run_id": p.parent.name,
                        "status": "QUEUED",
                        "processed_events": 0,
                        "total_events": None,
                    }
                    for p in paths
                }
                existing = list(self.runs.values())
            self._worker = threading.Thread(
                target=self._loop, name="loadagent-calendar-sender", daemon=True
            )
            self._worker.start()
            for run in existing:
                run.start_compute()
            if background_restore:
                self._recovery_worker = threading.Thread(
                    target=self._restore_history,
                    args=(paths,),
                    name="loadagent-calendar-recovery",
                    daemon=True,
                )
                self._recovery_worker.start()
            else:
                self._restore_history(paths)
        except BaseException:
            self.close()
            raise

    def _loop(self):
        while not self._stop.wait(0.25):
            with self._lock:
                runs = list(self.runs.values())
            for run in runs:
                run.pump()

    def close(self):
        self._stop.set()
        # A current rule/solver call may take time. Do not release ownership
        # while any recovery thread can still write into this directory.
        if self._recovery_worker:
            self._recovery_worker.join()
        if self._worker:
            self._worker.join()
        with self._lock:
            runs = list(self.runs.values())
        for run in runs:
            run.close()
            if run._compute_thread:
                run._compute_thread.join()
        if self._storage_guard is not None:
            self._storage_guard.close()
            self._storage_guard = None
