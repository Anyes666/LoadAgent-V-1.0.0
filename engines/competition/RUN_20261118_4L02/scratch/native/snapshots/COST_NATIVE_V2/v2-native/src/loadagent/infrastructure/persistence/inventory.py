"""Transactional inventory aggregate and replay journal, independent of saved history."""

from __future__ import annotations

from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3

from src.loadagent.domain.inventory import (
    SCHEMA, InventoryError, apply, balances, digest, empty_state, identifier, require, timestamp,
    outbound_manifest, checked_simulation, _assert_invariants,
)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class InventoryStore:
    """One SQLite write transaction covers event, quantity facts and version.

    BEGIN IMMEDIATE serializes competing writers across threads/processes. The
    expected revision detects stale snapshots after the writer lock is obtained.
    No process-local lock is relied on for stock exclusion.
    """

    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / "inventory.sqlite3"
        self.marker = self.root / "initialized-v1.json"

    def initialize(self):
        require(not self.marker.exists() or self.path.is_file(), "INVENTORY_DATABASE_MISSING")
        self.root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5, isolation_level=None)) as con:
            try:
                con.execute("BEGIN IMMEDIATE")
                tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                require(not tables or {"inventory_state", "inventory_events"}.issubset(tables),
                        "INVENTORY_SCHEMA_UNSUPPORTED")
                con.execute("CREATE TABLE IF NOT EXISTS inventory_state "
                            "(singleton INTEGER PRIMARY KEY CHECK(singleton=1), body TEXT NOT NULL)")
                con.execute("CREATE TABLE IF NOT EXISTS inventory_events "
                            "(revision INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE, "
                            "request_hash TEXT NOT NULL, body TEXT NOT NULL, result TEXT NOT NULL)")
                row = con.execute("SELECT body FROM inventory_state WHERE singleton=1").fetchone()
                if row is None:
                    require(not self.marker.exists() and
                            not con.execute("SELECT 1 FROM inventory_events LIMIT 1").fetchone(),
                            "INVENTORY_STATE_MISSING")
                    con.execute("INSERT INTO inventory_state VALUES(1,?)", (_json(empty_state()),))
                else:
                    require(json.loads(row[0])["schema"] == SCHEMA, "INVENTORY_SCHEMA_UNSUPPORTED")
                con.commit()
            except BaseException:
                con.rollback()
                raise
        self.marker.write_text(_json({"schema": SCHEMA}), encoding="utf-8")
        return self.snapshot()

    def _connect(self):
        require(self.path.is_file(), "INVENTORY_DATABASE_MISSING" if self.marker.exists()
                else "INVENTORY_NOT_INITIALIZED")
        # mode=rw prevents a missing file being silently recreated during a race.
        return sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True,
                               timeout=5, isolation_level=None)

    @contextmanager
    def cost_loop_guard(self):
        """OS-owned lock, same byte/flock protocol as the existing CAL service.

        Keep the lock inode; a crashed process automatically releases ownership.
        SQLite still owns every individual business transaction/version check.
        """
        require(self.path.is_file(), "INVENTORY_NOT_INITIALIZED")
        with (self.root / ".cost-loop.lock").open("a+b") as handle:
            if handle.seek(0, os.SEEK_END) == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise InventoryError("LOOP_BUSY") from exc
            yield

    def raw_snapshot(self):
        with closing(self._connect()) as con:
            state=json.loads(con.execute("SELECT body FROM inventory_state WHERE singleton=1").fetchone()[0])
        require(state["schema"]==SCHEMA,"INVENTORY_SCHEMA_UNSUPPORTED")
        return state

    def snapshot(self):
        if not self.path.exists() and not self.marker.exists():
            state=empty_state()
            return {**state,"initialized":False,"balances":{}}
        state=self.raw_snapshot()
        ready = []
        for oid, order in state["orders"].items():
            if order["status"] == "RESERVED":
                try:
                    outbound_manifest(state, [oid])
                    ready.append(oid)
                except InventoryError:
                    pass
        known = sorted(oid for oid,o in state["orders"].items()
                       if o["status"] in {"OPEN", "RESERVED"} and oid not in ready)
        return {**state, "initialized": True, "balances": balances(state), "ready_order_ids": sorted(ready),
                "executable_order_ids": sorted(ready), "known_not_ready_order_ids": known}

    def execute(self, *, event_id, kind, payload, occurred_at, expected_revision):
        identifier(event_id)
        require(type(expected_revision) is int and expected_revision >= 0, "REVISION_REQUIRED")
        event = {"event_id": event_id, "kind": kind, "payload": payload,
                 "occurred_at": timestamp(occurred_at)}
        if kind == "VEHICLE_ARRIVED":
            require(timestamp(payload["arrived_at"]) <= event["occurred_at"], "FUTURE_VEHICLE_FACT")
        if kind == "SET_RESEARCH_POOLING_POLICY":
            require(timestamp(payload["at"]) == event["occurred_at"], "POLICY_EVENT_TIME_MISMATCH")
        try:
            with closing(self._connect()) as con:
                try:
                    con.execute("BEGIN IMMEDIATE")
                    state, response = self._append_event(con, event, expected_revision)
                    if not response["duplicate"]:
                        con.execute("UPDATE inventory_state SET body=? WHERE singleton=1", (_json(state),))
                    con.commit()
                    return response
                except BaseException:
                    con.rollback()
                    raise
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                raise InventoryError("TRANSACTION_BUSY", "retry with a fresh revision") from exc
            raise

    def _append_event(self, con, event, expected_revision, *, working_state=None):
        event_id, kind = event["event_id"], event["kind"]
        old = con.execute("SELECT request_hash,body,result FROM inventory_events WHERE event_id=?",
                          (event_id,)).fetchone()
        if old:
            version = json.loads(old[1]).get("event_schema_version", 1)
            require(type(version) is int and version in {1, 2}, "EVENT_SCHEMA_UNSUPPORTED")
            retry = {**event, "event_schema_version": 2} if version == 2 else event
            require(old[0] == digest(retry), "EVENT_ID_REUSED")
            return working_state, {**json.loads(old[2]), "duplicate": True}
        state = working_state
        if state is None:
            state = json.loads(con.execute("SELECT body FROM inventory_state WHERE singleton=1").fetchone()[0])
        require(state["schema"] == SCHEMA, "INVENTORY_SCHEMA_UNSUPPORTED")
        require(state["revision"] == expected_revision, "REVISION_CONFLICT",
                f"expected={expected_revision}, actual={state['revision']}")
        if state.get("cost_loop"):
            current = timestamp(state["cost_loop"]["at"])
            when = event["occurred_at"]
            require(when >= current if kind == "COST_LOOP_CLOCK" else when == current,
                    "EVENT_NOT_AT_BUSINESS_CLOCK")
        if kind == "COST_LOOP_START":
            latest = con.execute("SELECT MAX(json_extract(body,'$.occurred_at')) FROM inventory_events").fetchone()[0]
            require(latest is None or event["occurred_at"] >= latest, "SNAPSHOT_HAS_FUTURE_FACTS")
        event = {**event, "event_schema_version": 2}
        state, result = apply(state, kind, event["payload"], event_schema_version=2,
                              event_occurred_at=event["occurred_at"], copy_state=working_state is None)
        response = {"event_id": event_id, "revision": state["revision"], "duplicate": False, "result": result}
        con.execute("INSERT INTO inventory_events VALUES(?,?,?,?,?)",
                    (state["revision"], event_id, digest(event), _json(event), _json(response)))
        return state, response

    def replay(self):
        with closing(self._connect()) as con:
            con.execute("BEGIN")
            rows = con.execute("SELECT revision,event_id,request_hash,body,result "
                               "FROM inventory_events ORDER BY revision").fetchall()
            stored = json.loads(con.execute("SELECT body FROM inventory_state WHERE singleton=1").fetchone()[0])
            con.commit()
        state = empty_state()
        for revision, event_id, fingerprint, body, recorded in rows:
            event = json.loads(body)
            require(digest(event) == fingerprint and event["event_id"] == event_id,
                    "JOURNAL_HASH_MISMATCH")
            state, result = apply(state, event["kind"], event["payload"],
                                  event_schema_version=event.get("event_schema_version", 1),
                                  event_occurred_at=event["occurred_at"], copy_state=False)
            require(state["revision"] == revision and result == json.loads(recorded)["result"],
                    "REPLAY_RESULT_MISMATCH")
        require(state == stored, "REPLAY_STATE_MISMATCH")
        return {"schema": SCHEMA, "revision": state["revision"], "events": len(rows),
                "state_hash": digest(state), "balances": balances(state), "matched": True}

    def cost_snapshot(self, observed_at):
        """One DB read snapshot supplies inventory and actual outbound feedback times."""
        from src.loadagent.domain.cost_decision import at

        with closing(self._connect()) as con:
            con.execute("BEGIN")
            state = json.loads(con.execute("SELECT body FROM inventory_state WHERE singleton=1").fetchone()[0])
            intake=(state.get("cost_loop") or {}).get("intake")
            if intake is not None:
                require(at(state["cost_loop"]["at"])==at(observed_at),"SNAPSHOT_HAS_FUTURE_FACTS")
                ready_hus=intake["ready_hus"]
            else:
                events = [json.loads(r[0]) for r in con.execute("SELECT body FROM inventory_events ORDER BY revision")]
            con.commit()
        if intake is not None:
            return state, self._intake_readiness(state, ready_hus)
        require(all(at(e["occurred_at"]) <= at(observed_at) for e in events), "SNAPSHOT_HAS_FUTURE_FACTS")
        business_events = []
        for e in events:
            if e["kind"] == "COST_LOOP_DELIVER":
                row = state["cost_loop"]["events"][e["payload"]["id"]]
                if row["kind"] == "INVENTORY":
                    business_events.append({**row["payload"], "occurred_at":e["occurred_at"]})
            else:
                business_events.append(e)
        ready_hus = {e["payload"]["hu_id"]: e["occurred_at"] for e in business_events
                     if e["kind"] == "HU_ARRIVED_OUTBOUND"}
        ready = {}
        for oid in state["orders"]:
            hus = [h for h in state["hus"].values() if h["active"] and h["order_id"] == oid]
            if hus and all(h["hu_id"] in ready_hus for h in hus):
                ready[oid] = max((ready_hus[h["hu_id"]] for h in hus), key=at)
        return state, ready


    @staticmethod
    def _intake_readiness(state, ready_hus):
        from src.loadagent.domain.cost_decision import at

        by_order={}
        for h in state["hus"].values():
            if h["active"] and h["order_id"]:
                by_order.setdefault(h["order_id"],[]).append(h["hu_id"])
        ready={oid:max((ready_hus[hu] for hu in ids),key=at) for oid,ids in by_order.items()
               if all(hu in ready_hus for hu in ids)}
        return ready

class SimulationInventoryStore(InventoryStore):
    """Private, single-writer simulation store with atomic journal checkpoints.

    The in-process state is borrowed for reads. Event application and journal
    writes run in one transaction per checkpoint. A failed command aborts the
    current batch and invalidates this store for further processing.
    """

    _READINESS_INVARIANT_KINDS = {
        "COST_ADVICE", "COST_ACCEPT", "COST_WAKE", "COST_REVIEW",
        "COST_LOOP_ADVANCE", "COST_LOOP_CLOCK",
    }

    def begin_simulation(self):
        self.initialize()
        self._working = super().raw_snapshot()
        _assert_invariants(self._working)
        self._batch = self._connect()
        self._batch.execute("BEGIN IMMEDIATE")
        self._checkpoint_revision = self._working["revision"]
        self._readiness_dirty = True
        self._readiness_cache = None
        self._readiness_metrics = {"recomputes": 0, "cache_hits": 0, "hu_scans": 0}

    def raw_snapshot(self):
        if not hasattr(self, "_working"):
            return super().raw_snapshot()
        require(self._working is not None, "SIMULATION_BATCH_ABORTED")
        return self._working

    def execute(self, *, event_id, kind, payload, occurred_at, expected_revision):
        identifier(event_id)
        require(type(expected_revision) is int and expected_revision >= 0, "REVISION_REQUIRED")
        event = {"event_id": event_id, "kind": kind, "payload": payload, "occurred_at": timestamp(occurred_at)}
        if kind == "VEHICLE_ARRIVED":
            require(timestamp(payload["arrived_at"]) <= event["occurred_at"], "FUTURE_VEHICLE_FACT")
        if kind == "SET_RESEARCH_POOLING_POLICY":
            require(timestamp(payload["at"]) == event["occurred_at"], "POLICY_EVENT_TIME_MISMATCH")
        try:
            with checked_simulation():
                self._working, response = self._append_event(self._batch, event, expected_revision,
                                                              working_state=self.raw_snapshot())
            if kind not in self._READINESS_INVARIANT_KINDS:
                self._readiness_dirty = True
            if response["revision"] - self._checkpoint_revision >= 64:
                self.checkpoint()
                self._batch.execute("BEGIN IMMEDIATE")
            return response
        except BaseException:
            self._batch.rollback()
            self._batch.close()
            self._working = None
            raise

    def checkpoint(self):
        _assert_invariants(self._working)
        self._batch.execute("UPDATE inventory_state SET body=? WHERE singleton=1", (_json(self._working),))
        self._batch.commit()
        self._checkpoint_revision = self._working["revision"]

    def finish_simulation(self):
        self.checkpoint()
        self._batch.close()

    def cost_snapshot(self, observed_at):
        from src.loadagent.domain.cost_decision import at

        state = self.raw_snapshot()
        loop = state["cost_loop"]
        require(at(loop["at"]) == at(observed_at), "SNAPSHOT_HAS_FUTURE_FACTS")
        if self._readiness_dirty:
            self._readiness_cache = self._intake_readiness(state, loop["intake"]["ready_hus"])
            self._readiness_metrics["recomputes"] += 1
            self._readiness_metrics["hu_scans"] += len(state["hus"])
            self._readiness_dirty = False
        else:
            self._readiness_metrics["cache_hits"] += 1
        return state, dict(self._readiness_cache)

    def scale_metrics(self):
        return dict(self._readiness_metrics)
