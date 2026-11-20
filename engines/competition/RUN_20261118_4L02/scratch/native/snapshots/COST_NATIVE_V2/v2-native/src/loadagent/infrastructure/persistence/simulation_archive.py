"""Append-only SQLite archive for full-auto simulation evidence."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from datetime import datetime
from enum import Enum
from hashlib import sha256
import base64
import json
import math
from pathlib import Path
import sqlite3
from typing import Any, Iterable, Iterator, Mapping
import zlib

from src.loadagent.domain.operational_contracts import canonical_sha256


SIMULATION_ARCHIVE_SCHEMA_VERSION = 1
SIMULATION_DATABASE_FILENAME = "loadagent_simulation_v1.sqlite3"
_GENESIS_SHA256 = "0" * 64
_OPERATION_ACTION_FIELDS = frozenset(
    {
        "contract_version",
        "action_id",
        "action_sequence",
        "simulation_run_id",
        "scenario_id",
        "simulated_at",
        "action_type",
        "causation_id",
        "correlation_id",
        "source_fact_id",
        "source_event_sha256",
        "lane_id",
        "bay_id",
        "task_id",
        "vehicle_instance_id",
        "cargo_id",
        "from_state",
        "to_state",
        "payload",
        "execution_scope",
        "external_writeback_count",
    }
)
_OPERATION_ACTION_TYPES = frozenset(
    {
        "VEHICLE_BAY_ASSIGNED",
        "VEHICLE_QUEUED",
        "START_LOADING",
        "LOAD_CARGO",
        "LOCK_CARGO",
        "POST_CHECK_COMPLETED",
        "SEAL",
        "DISPATCH",
        "VEHICLE_DISPATCHED",
        "BAY_RELEASED",
    }
)


class _ClosableConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def simulation_database_path(root: str | Path) -> Path:
    return Path(root) / ".loadagent" / SIMULATION_DATABASE_FILENAME


def _jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _json(value: Any) -> str:
    return json.dumps(
        _jsonable(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


_COMPRESSED_STATE_PREFIX = "zlib64:"


def _encode_state_json(state: Mapping[str, Any]) -> str:
    """Store large recovery states compactly without changing their identity."""
    # Runtime mappings retain insertion order (notably the session order pool).
    # Sorting here changes later list projections and their decision hashes.
    # Canonical identity checks still use canonical_sha256, independently.
    raw = json.dumps(
        _jsonable(state),
        ensure_ascii=False,
        sort_keys=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    if len(raw) < 4096:
        return raw
    compressed = base64.b64encode(zlib.compress(raw.encode("utf-8"), level=6)).decode("ascii")
    encoded = f"{_COMPRESSED_STATE_PREFIX}{compressed}"
    return encoded if len(encoded) < len(raw) else raw


def _decode_state_json(value: str) -> dict[str, Any]:
    if not value.startswith(_COMPRESSED_STATE_PREFIX):
        return json.loads(value)
    encoded = value[len(_COMPRESSED_STATE_PREFIX) :]
    raw = zlib.decompress(base64.b64decode(encoded)).decode("utf-8")
    return json.loads(raw)


def _aware_iso(value: datetime, error: str) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(error)
    return value.isoformat()


def _required(value: Any, error: str) -> str:
    resolved = str(value or "").strip()
    if not resolved:
        raise ValueError(error)
    return resolved


def _sha256(value: Any, error: str) -> str:
    resolved = _required(value, error).upper()
    if len(resolved) != 64 or any(c not in "0123456789ABCDEF" for c in resolved):
        raise ValueError(error)
    return resolved


def _validate_operation_action(
    payload: Mapping[str, Any],
    *,
    simulation_run_id: str,
    fact_id: str,
    occurred_at: str,
) -> None:
    action = dict(payload)
    if set(action) != _OPERATION_ACTION_FIELDS:
        raise ValueError("operation_action_fields_invalid")
    if action["contract_version"] != "loadagent-operation-action-v1":
        raise ValueError("operation_action_contract_invalid")
    sequence = action["action_sequence"]
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence <= 0:
        raise ValueError("operation_action_sequence_invalid")
    expected_action_id = f"ACTION-{sequence:08d}"
    if action["action_id"] != expected_action_id or fact_id != expected_action_id:
        raise ValueError("operation_action_id_invalid")
    if action["simulation_run_id"] != simulation_run_id:
        raise ValueError("operation_action_run_binding_invalid")
    if action["simulated_at"] != occurred_at:
        raise ValueError("operation_action_time_binding_invalid")
    try:
        simulated_at = datetime.fromisoformat(str(action["simulated_at"]))
    except ValueError as exc:
        raise ValueError("operation_action_time_invalid") from exc
    _aware_iso(simulated_at, "operation_action_time_invalid")
    action_type = str(action["action_type"])
    if action_type not in _OPERATION_ACTION_TYPES:
        raise ValueError("operation_action_type_invalid")
    for field in (
        "scenario_id",
        "causation_id",
        "correlation_id",
        "source_fact_id",
        "lane_id",
        "bay_id",
        "vehicle_instance_id",
        "from_state",
        "to_state",
    ):
        _required(action[field], f"operation_action_{field}_required")
    _sha256(action["source_event_sha256"], "operation_action_source_sha256_invalid")
    if action["execution_scope"] != "SIMULATION":
        raise ValueError("operation_action_execution_scope_invalid")
    if action["external_writeback_count"] != 0:
        raise ValueError("operation_action_external_writeback_invalid")
    if not isinstance(action["payload"], Mapping):
        raise ValueError("operation_action_payload_invalid")
    task_actions = {
        "START_LOADING",
        "LOAD_CARGO",
        "LOCK_CARGO",
        "POST_CHECK_COMPLETED",
        "SEAL",
        "DISPATCH",
    }
    if action_type in task_actions:
        _required(action["task_id"], "operation_action_task_id_required")
    if action_type in {"LOAD_CARGO", "LOCK_CARGO"}:
        _required(action["cargo_id"], "operation_action_cargo_id_required")
    if action_type != "LOAD_CARGO":
        return
    load = dict(action["payload"])
    load_sequence = load.get("load_seq")
    if isinstance(load_sequence, bool) or not isinstance(load_sequence, int) or load_sequence <= 0:
        raise ValueError("operation_action_load_sequence_invalid")
    for field in ("dim_x_cm", "dim_y_cm", "dim_z_cm"):
        value = load.get(field)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or float(value) <= 0
        ):
            raise ValueError("operation_action_load_dimensions_invalid")
    _required(load.get("handling_method"), "operation_action_handling_method_required")
    if not isinstance(load.get("locked"), bool):
        raise ValueError("operation_action_locked_flag_invalid")
    render_status = load.get("render_status")
    if render_status not in {"RENDERABLE", "ACTION_NOT_RENDERABLE"}:
        raise ValueError("operation_action_render_status_invalid")
    if render_status == "RENDERABLE":
        for field in ("x_cm", "y_cm", "z_cm"):
            value = load.get(field)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or float(value) < 0
            ):
                raise ValueError("operation_action_load_coordinates_invalid")
        if load.get("orientation") is None:
            raise ValueError("operation_action_load_orientation_invalid")


class SimulationArchiveRepository:
    """Store immutable plan/run identities and a hash-chained fact stream."""

    def __init__(
        self, database_path: str | Path, *, busy_timeout_ms: int = 5000, read_only: bool = False
    ):
        self.database_path = Path(database_path)
        self.busy_timeout_ms = int(busy_timeout_ms)
        self.read_only = read_only
        if not read_only:
            self.database_path.parent.mkdir(parents=True, exist_ok=True)
            self.initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path.resolve().as_uri() + "?mode=ro"
            if self.read_only
            else self.database_path,
            uri=self.read_only,
            timeout=max(0.1, self.busy_timeout_ms / 1000.0),
            factory=_ClosableConnection,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
        if self.read_only:
            connection.execute("PRAGMA query_only = ON")
            return connection
        connection.execute("PRAGMA journal_mode = WAL")
        # Bound the transient WAL footprint without weakening transactional
        # durability. SQLite will checkpoint periodically and trim the WAL.
        connection.execute("PRAGMA wal_autocheckpoint = 1000")
        connection.execute("PRAGMA journal_size_limit = 8388608")
        return connection

    @contextmanager
    def transaction(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
            ).fetchone()
            if existing is not None:
                row = connection.execute("SELECT MAX(version) FROM schema_version").fetchone()
                version = None if row is None else row[0]
                if int(version or 0) != SIMULATION_ARCHIVE_SCHEMA_VERSION:
                    raise RuntimeError("simulation_archive_schema_incompatible")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_version (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS simulation_plans (
                    plan_version_id TEXT PRIMARY KEY,
                    contract_version TEXT NOT NULL,
                    frozen_at TEXT NOT NULL,
                    original_xlsx BLOB NOT NULL,
                    original_xlsx_sha256 TEXT NOT NULL,
                    normalized_events_sha256 TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL,
                    event_count INTEGER NOT NULL CHECK(event_count >= 0),
                    plan_record_sha256 TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS simulation_runs (
                    simulation_run_id TEXT PRIMARY KEY,
                    plan_version_id TEXT NOT NULL REFERENCES simulation_plans(plan_version_id),
                    binding_sha256 TEXT NOT NULL,
                    seed INTEGER NOT NULL,
                    config_sha256 TEXT NOT NULL,
                    algorithm_version TEXT NOT NULL,
                    rules_version TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    execution_scope TEXT NOT NULL CHECK(execution_scope = 'SIMULATION'),
                    external_writeback_count INTEGER NOT NULL CHECK(external_writeback_count = 0),
                    production_release_allowed INTEGER NOT NULL CHECK(production_release_allowed = 0),
                    run_record_sha256 TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS simulation_facts (
                    simulation_run_id TEXT NOT NULL REFERENCES simulation_runs(simulation_run_id),
                    sequence INTEGER NOT NULL CHECK(sequence > 0),
                    fact_type TEXT NOT NULL,
                    fact_id TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    previous_fact_sha256 TEXT NOT NULL,
                    fact_sha256 TEXT NOT NULL UNIQUE,
                    PRIMARY KEY(simulation_run_id, sequence),
                    UNIQUE(simulation_run_id, fact_id),
                    UNIQUE(simulation_run_id, idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS idx_simulation_facts_type
                    ON simulation_facts(simulation_run_id, fact_type, sequence);
                CREATE TABLE IF NOT EXISTS simulation_state_snapshots (
                    simulation_run_id TEXT NOT NULL REFERENCES simulation_runs(simulation_run_id),
                    processed_event_count INTEGER NOT NULL CHECK(processed_event_count > 0),
                    contract_version TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    state_sha256 TEXT NOT NULL,
                    fact_sequence INTEGER NOT NULL,
                    fact_sha256 TEXT NOT NULL,
                    snapshot_record_sha256 TEXT NOT NULL UNIQUE,
                    PRIMARY KEY(simulation_run_id, processed_event_count),
                    FOREIGN KEY(simulation_run_id, fact_sequence)
                        REFERENCES simulation_facts(simulation_run_id, sequence)
                );
                CREATE INDEX IF NOT EXISTS idx_simulation_state_snapshots_latest
                    ON simulation_state_snapshots(simulation_run_id, processed_event_count DESC);
                """
            )
            connection.execute(
                "INSERT OR IGNORE INTO schema_version(version, applied_at) VALUES (?, ?)",
                (SIMULATION_ARCHIVE_SCHEMA_VERSION, datetime.now().astimezone().isoformat()),
            )
            for table in (
                "simulation_plans",
                "simulation_runs",
                "simulation_facts",
                "simulation_state_snapshots",
            ):
                connection.executescript(
                    f"""
                    CREATE TRIGGER IF NOT EXISTS {table}_immutable_update
                    BEFORE UPDATE ON {table}
                    BEGIN SELECT RAISE(ABORT, '{table}_immutable'); END;
                    CREATE TRIGGER IF NOT EXISTS {table}_immutable_delete
                    BEFORE DELETE ON {table}
                    BEGIN SELECT RAISE(ABORT, '{table}_immutable'); END;
                    """
                )

    def register_plan(
        self,
        *,
        plan_version_id: str,
        original_xlsx: bytes,
        normalized_events_sha256: str,
        manifest_sha256: str,
        contract_version: str,
        frozen_at: datetime,
        event_count: int,
    ) -> dict[str, Any]:
        plan_id = _required(plan_version_id, "plan_version_id_required")
        raw = bytes(original_xlsx)
        body = {
            "plan_version_id": plan_id,
            "contract_version": _required(contract_version, "contract_version_required"),
            "frozen_at": _aware_iso(frozen_at, "frozen_at_timezone_required"),
            "original_xlsx_sha256": sha256(raw).hexdigest().upper(),
            "normalized_events_sha256": _sha256(
                normalized_events_sha256, "normalized_events_sha256_invalid"
            ),
            "manifest_sha256": _sha256(manifest_sha256, "manifest_sha256_invalid"),
            "event_count": int(event_count),
        }
        if body["event_count"] < 0:
            raise ValueError("event_count_nonnegative_required")
        record = {**body, "plan_record_sha256": canonical_sha256(body)}
        with self.transaction(immediate=True) as connection:
            existing = connection.execute(
                "SELECT * FROM simulation_plans WHERE plan_version_id = ?", (plan_id,)
            ).fetchone()
            if existing is not None:
                current = self._plan_row(existing)
                if current != record:
                    raise ValueError("simulation_plan_identity_conflict")
                return current
            connection.execute(
                """
                INSERT INTO simulation_plans(
                    plan_version_id, contract_version, frozen_at, original_xlsx,
                    original_xlsx_sha256, normalized_events_sha256, manifest_sha256,
                    event_count, plan_record_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan_id,
                    body["contract_version"],
                    body["frozen_at"],
                    raw,
                    body["original_xlsx_sha256"],
                    body["normalized_events_sha256"],
                    body["manifest_sha256"],
                    body["event_count"],
                    record["plan_record_sha256"],
                ),
            )
        return record

    def create_run(
        self,
        *,
        simulation_run_id: str,
        plan_version_id: str,
        binding_sha256: str,
        seed: int,
        config_sha256: str,
        algorithm_version: str,
        rules_version: str,
        created_at: datetime,
    ) -> dict[str, Any]:
        body = {
            "simulation_run_id": _required(simulation_run_id, "simulation_run_id_required"),
            "plan_version_id": _required(plan_version_id, "plan_version_id_required"),
            "binding_sha256": _sha256(binding_sha256, "binding_sha256_invalid"),
            "seed": int(seed),
            "config_sha256": _sha256(config_sha256, "config_sha256_invalid"),
            "algorithm_version": _required(algorithm_version, "algorithm_version_required"),
            "rules_version": _required(rules_version, "rules_version_required"),
            "created_at": _aware_iso(created_at, "created_at_timezone_required"),
            "execution_scope": "SIMULATION",
            "external_writeback_count": 0,
            "production_release_allowed": False,
        }
        record = {**body, "run_record_sha256": canonical_sha256(body)}
        try:
            with self.transaction(immediate=True) as connection:
                if (
                    connection.execute(
                        "SELECT 1 FROM simulation_runs WHERE simulation_run_id = ?",
                        (body["simulation_run_id"],),
                    ).fetchone()
                    is not None
                ):
                    raise ValueError("simulation_run_id_already_exists")
                connection.execute(
                    """
                    INSERT INTO simulation_runs(
                        simulation_run_id, plan_version_id, binding_sha256, seed,
                        config_sha256, algorithm_version, rules_version, created_at,
                        execution_scope, external_writeback_count,
                        production_release_allowed, run_record_sha256
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        body["simulation_run_id"],
                        body["plan_version_id"],
                        body["binding_sha256"],
                        body["seed"],
                        body["config_sha256"],
                        body["algorithm_version"],
                        body["rules_version"],
                        body["created_at"],
                        "SIMULATION",
                        0,
                        0,
                        record["run_record_sha256"],
                    ),
                )
        except sqlite3.IntegrityError as exc:
            if "simulation_runs.simulation_run_id" in str(exc):
                raise ValueError("simulation_run_id_already_exists") from exc
            raise
        return record

    def append_fact(
        self,
        *,
        simulation_run_id: str,
        fact_type: str,
        fact_id: str,
        occurred_at: datetime,
        payload: Mapping[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]:
        return self.append_event_boundary(
            simulation_run_id=simulation_run_id,
            facts=(
                {
                    "fact_type": fact_type,
                    "fact_id": fact_id,
                    "occurred_at": occurred_at,
                    "payload": payload,
                    "idempotency_key": idempotency_key,
                },
            ),
        )[0]

    def append_event_boundary(
        self,
        *,
        simulation_run_id: str,
        facts: Iterable[Mapping[str, Any]],
        state_snapshot: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        run_id = _required(simulation_run_id, "simulation_run_id_required")
        normalized_facts = []
        for fact in facts:
            fact_type = _required(fact["fact_type"], "fact_type_required").upper()
            fact_id = _required(fact["fact_id"], "fact_id_required")
            occurred_at = _aware_iso(fact["occurred_at"], "occurred_at_timezone_required")
            payload = dict(fact["payload"])
            if fact_type == "OPERATION_ACTION":
                _validate_operation_action(
                    payload,
                    simulation_run_id=run_id,
                    fact_id=fact_id,
                    occurred_at=occurred_at,
                )
            payload_json = _json(payload)
            normalized_facts.append(
                {
                    "fact_type": fact_type,
                    "fact_id": fact_id,
                    "occurred_at": occurred_at,
                    "payload_json": payload_json,
                    "payload_sha256": sha256(payload_json.encode("utf-8")).hexdigest().upper(),
                    "idempotency_key": _required(
                        fact["idempotency_key"], "idempotency_key_required"
                    ),
                }
            )
        records = []
        with self.transaction(immediate=True) as connection:
            latest = connection.execute(
                """
                SELECT sequence, fact_sha256 FROM simulation_facts
                WHERE simulation_run_id = ? ORDER BY sequence DESC LIMIT 1
                """,
                (run_id,),
            ).fetchone()
            sequence = 1 if latest is None else int(latest["sequence"]) + 1
            previous = _GENESIS_SHA256 if latest is None else str(latest["fact_sha256"])
            # Action sequence is strictly increasing with fact sequence. Use
            # the indexed latest action row instead of scanning every action
            # payload through JSON for each event boundary.
            latest_action = connection.execute(
                """
                SELECT payload_json FROM simulation_facts
                WHERE simulation_run_id = ? AND fact_type = 'OPERATION_ACTION'
                ORDER BY sequence DESC LIMIT 1
                """,
                (run_id,),
            ).fetchone()
            latest_action_sequence = (
                0
                if latest_action is None
                else int(json.loads(latest_action[0]).get("action_sequence") or 0)
            )
            next_action_sequence = latest_action_sequence + 1
            for fact in normalized_facts:
                existing = connection.execute(
                    """
                    SELECT * FROM simulation_facts
                    WHERE simulation_run_id = ? AND idempotency_key = ?
                    """,
                    (run_id, fact["idempotency_key"]),
                ).fetchone()
                if existing is not None:
                    record = self._fact_row(existing)
                    if (
                        record["fact_type"] != fact["fact_type"]
                        or record["fact_id"] != fact["fact_id"]
                        or record["occurred_at"] != fact["occurred_at"]
                        or record["payload_sha256"] != fact["payload_sha256"]
                    ):
                        raise ValueError("simulation_fact_idempotency_conflict")
                    records.append(record)
                    continue
                if fact["fact_type"] == "OPERATION_ACTION":
                    action_sequence = int(json.loads(fact["payload_json"])["action_sequence"])
                    if action_sequence != next_action_sequence:
                        raise ValueError("operation_action_sequence_gap")
                    next_action_sequence += 1
                body = {
                    "simulation_run_id": run_id,
                    "sequence": sequence,
                    "fact_type": fact["fact_type"],
                    "fact_id": fact["fact_id"],
                    "occurred_at": fact["occurred_at"],
                    "payload_sha256": fact["payload_sha256"],
                    "idempotency_key": fact["idempotency_key"],
                    "previous_fact_sha256": previous,
                }
                record = {
                    **body,
                    "payload": json.loads(fact["payload_json"]),
                    "fact_sha256": canonical_sha256(body),
                }
                connection.execute(
                    """
                    INSERT INTO simulation_facts(
                        simulation_run_id, sequence, fact_type, fact_id, occurred_at,
                        payload_json, payload_sha256, idempotency_key,
                        previous_fact_sha256, fact_sha256
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        sequence,
                        fact["fact_type"],
                        fact["fact_id"],
                        fact["occurred_at"],
                        fact["payload_json"],
                        fact["payload_sha256"],
                        fact["idempotency_key"],
                        previous,
                        record["fact_sha256"],
                    ),
                )
                records.append(record)
                sequence += 1
                previous = record["fact_sha256"]
            if state_snapshot is not None:
                if not records:
                    raise ValueError("simulation_state_snapshot_fact_anchor_required")
                state = dict(state_snapshot)
                state_sha256 = _sha256(
                    state.get("state_sha256"), "simulation_state_snapshot_sha256_invalid"
                )
                state_body = {key: value for key, value in state.items() if key != "state_sha256"}
                if canonical_sha256(state_body) != state_sha256:
                    raise ValueError("simulation_state_snapshot_hash_mismatch")
                processed_event_count = int(state.get("processed_event_count") or 0)
                if processed_event_count <= 0:
                    raise ValueError("simulation_state_snapshot_event_count_invalid")
                contract_version = _required(
                    state.get("contract_version"),
                    "simulation_state_snapshot_contract_version_required",
                )
                state_json = _encode_state_json(state)
                anchor = records[-1]
                snapshot_body = {
                    "simulation_run_id": run_id,
                    "processed_event_count": processed_event_count,
                    "contract_version": contract_version,
                    "state_sha256": state_sha256,
                    "fact_sequence": anchor["sequence"],
                    "fact_sha256": anchor["fact_sha256"],
                }
                snapshot_record_sha256 = canonical_sha256(snapshot_body)
                existing_snapshot = connection.execute(
                    """
                    SELECT * FROM simulation_state_snapshots
                    WHERE simulation_run_id = ? AND processed_event_count = ?
                    """,
                    (run_id, processed_event_count),
                ).fetchone()
                if existing_snapshot is not None:
                    if self._state_snapshot_row(existing_snapshot) != {
                        **snapshot_body,
                        "state": _decode_state_json(state_json),
                        "snapshot_record_sha256": snapshot_record_sha256,
                    }:
                        raise ValueError("simulation_state_snapshot_identity_conflict")
                else:
                    connection.execute(
                        """
                        INSERT INTO simulation_state_snapshots(
                            simulation_run_id, processed_event_count, contract_version,
                            state_json, state_sha256, fact_sequence, fact_sha256,
                            snapshot_record_sha256
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            processed_event_count,
                            contract_version,
                            state_json,
                            state_sha256,
                            anchor["sequence"],
                            anchor["fact_sha256"],
                            snapshot_record_sha256,
                        ),
                    )
        return records

    def load_latest_state_snapshot(self, simulation_run_id: str) -> dict[str, Any] | None:
        run_id = _required(simulation_run_id, "simulation_run_id_required")
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT s.* FROM simulation_state_snapshots s
                JOIN simulation_facts f
                  ON f.simulation_run_id = s.simulation_run_id
                 AND f.sequence = s.fact_sequence
                 AND f.fact_sha256 = s.fact_sha256
                WHERE s.simulation_run_id = ?
                ORDER BY s.processed_event_count DESC LIMIT 1
                """,
                (run_id,),
            ).fetchone()
        return None if row is None else self._state_snapshot_row(row)

    def load_run(self, simulation_run_id: str) -> dict[str, Any]:
        run_id = _required(simulation_run_id, "simulation_run_id_required")
        with self._connect() as connection:
            run_row = connection.execute(
                "SELECT * FROM simulation_runs WHERE simulation_run_id = ?", (run_id,)
            ).fetchone()
            if run_row is None:
                raise KeyError("simulation_run_not_found")
            plan_row = connection.execute(
                """
                SELECT p.* FROM simulation_plans p
                JOIN simulation_runs r ON r.plan_version_id = p.plan_version_id
                WHERE r.simulation_run_id = ?
                """,
                (run_id,),
            ).fetchone()
            rows = connection.execute(
                "SELECT * FROM simulation_facts WHERE simulation_run_id = ? ORDER BY sequence",
                (run_id,),
            ).fetchall()
        run = self._run_row(run_row)
        plan = self._plan_row(plan_row)
        facts = []
        previous = _GENESIS_SHA256
        for expected_sequence, row in enumerate(rows, 1):
            fact = self._fact_row(row)
            if fact["sequence"] != expected_sequence:
                raise RuntimeError("simulation_fact_sequence_mismatch")
            if fact["previous_fact_sha256"] != previous:
                raise RuntimeError("simulation_fact_chain_mismatch")
            facts.append(fact)
            previous = fact["fact_sha256"]
        checkpoints = [fact for fact in facts if fact["fact_type"] == "CHECKPOINT"]
        return {
            "plan": plan,
            "run": run,
            "facts": facts,
            "latest_checkpoint": checkpoints[-1] if checkpoints else None,
            "latest_fact_sha256": previous,
        }

    def load_run_summary(self, simulation_run_id: str) -> dict[str, Any]:
        run_id = _required(simulation_run_id, "simulation_run_id_required")
        with self._connect() as connection:
            run_row = connection.execute(
                "SELECT * FROM simulation_runs WHERE simulation_run_id = ?", (run_id,)
            ).fetchone()
            if run_row is None:
                raise KeyError("simulation_run_not_found")
            plan_row = connection.execute(
                """
                SELECT p.* FROM simulation_plans p
                JOIN simulation_runs r ON r.plan_version_id = p.plan_version_id
                WHERE r.simulation_run_id = ?
                """,
                (run_id,),
            ).fetchone()

            def latest(fact_type: str) -> sqlite3.Row | None:
                return connection.execute(
                    """
                    SELECT * FROM simulation_facts
                    WHERE simulation_run_id = ? AND fact_type = ?
                    ORDER BY sequence DESC LIMIT 1
                    """,
                    (run_id, fact_type),
                ).fetchone()

            latest_fact_row = connection.execute(
                """
                SELECT * FROM simulation_facts
                WHERE simulation_run_id = ? ORDER BY sequence DESC LIMIT 1
                """,
                (run_id,),
            ).fetchone()
            checkpoint_row = latest("CHECKPOINT")
            status_row = latest("RUN_STATUS")
            export_row = connection.execute(
                """
                SELECT * FROM simulation_facts
                WHERE simulation_run_id = ? AND fact_type = 'EXPORT_INDEX'
                  AND json_extract(payload_json, '$.export_scope') = 'RUN'
                ORDER BY sequence DESC LIMIT 1
                """,
                (run_id,),
            ).fetchone()
            fact_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM simulation_facts WHERE simulation_run_id = ?",
                    (run_id,),
                ).fetchone()[0]
            )

        latest_fact = None if latest_fact_row is None else self._fact_row(latest_fact_row)
        return {
            "plan": self._plan_row(plan_row),
            "run": self._run_row(run_row),
            "latest_checkpoint": (
                None if checkpoint_row is None else self._fact_row(checkpoint_row)
            ),
            "latest_status": None if status_row is None else self._fact_row(status_row),
            "latest_export_index": (None if export_row is None else self._fact_row(export_row)),
            "latest_fact_sha256": (
                _GENESIS_SHA256 if latest_fact is None else latest_fact["fact_sha256"]
            ),
            "fact_count": fact_count,
        }

    def load_operation_action_projection(
        self,
        simulation_run_id: str,
        *,
        after_action_sequence: int = 0,
        limit: int = 500,
    ) -> dict[str, Any]:
        """Return a verified, read-only cursor page of committed operation actions."""
        run_id = _required(simulation_run_id, "simulation_run_id_required")
        cursor = int(after_action_sequence)
        page_limit = int(limit)
        if cursor < 0:
            raise ValueError("operation_action_cursor_invalid")
        if page_limit <= 0 or page_limit > 5000:
            raise ValueError("operation_action_limit_invalid")

        loaded = self.load_run(run_id)
        actions: list[dict[str, Any]] = []
        expected_action_sequence = 1
        for fact in loaded["facts"]:
            if fact["fact_type"] != "OPERATION_ACTION":
                continue
            action = dict(fact["payload"])
            _validate_operation_action(
                action,
                simulation_run_id=run_id,
                fact_id=fact["fact_id"],
                occurred_at=fact["occurred_at"],
            )
            if action["action_sequence"] != expected_action_sequence:
                raise RuntimeError("operation_action_sequence_mismatch")
            expected_action_sequence += 1
            actions.append(action)

        selected = [action for action in actions if int(action["action_sequence"]) > cursor][
            :page_limit
        ]
        next_cursor = int(selected[-1]["action_sequence"]) if selected else cursor
        body = {
            "contract_version": "loadagent-operation-action-projection-v1",
            "status": "READY",
            "simulation_run_id": run_id,
            "after_action_sequence": cursor,
            "actions": selected,
            "next_cursor": next_cursor,
            "has_more": next_cursor < len(actions),
            "latest_action_sequence": len(actions),
            "latest_fact_sha256": loaded["latest_fact_sha256"],
        }
        return {**body, "projection_sha256": canonical_sha256(body)}

    def load_verified_operation_actions(self, simulation_run_id: str) -> dict[str, Any]:
        """Load and verify the complete action stream with one fact-chain scan."""
        run_id = _required(simulation_run_id, "simulation_run_id_required")
        loaded = self.load_run(run_id)
        actions: list[dict[str, Any]] = []
        expected_action_sequence = 1
        for fact in loaded["facts"]:
            if fact["fact_type"] != "OPERATION_ACTION":
                continue
            action = dict(fact["payload"])
            _validate_operation_action(
                action,
                simulation_run_id=run_id,
                fact_id=fact["fact_id"],
                occurred_at=fact["occurred_at"],
            )
            if action["action_sequence"] != expected_action_sequence:
                raise RuntimeError("operation_action_sequence_mismatch")
            expected_action_sequence += 1
            actions.append(action)
        body = {
            "contract_version": "loadagent-operation-action-projection-v1",
            "status": "READY",
            "simulation_run_id": run_id,
            "after_action_sequence": 0,
            "actions": actions,
            "next_cursor": len(actions),
            "has_more": False,
            "latest_action_sequence": len(actions),
            "latest_fact_sha256": loaded["latest_fact_sha256"],
        }
        return {**body, "projection_sha256": canonical_sha256(body)}

    def load_completed_evidence(self, simulation_run_id: str) -> dict[str, Any]:
        """Read a consistent completed fact chain and terminal snapshot, never replay events."""
        run_id = _required(simulation_run_id, "simulation_run_id_required")
        with self._connect() as connection:
            connection.execute("BEGIN")
            run_row = connection.execute(
                "SELECT * FROM simulation_runs WHERE simulation_run_id = ?",
                (run_id,),
            ).fetchone()
            if run_row is None:
                raise KeyError("simulation_run_not_found")
            run = self._run_row(run_row)
            plan = self._plan_row(
                connection.execute(
                    "SELECT * FROM simulation_plans WHERE plan_version_id = ?",
                    (run["plan_version_id"],),
                ).fetchone()
            )
            previous = _GENESIS_SHA256
            latest = {}
            actions = []
            action_fact_sequences = []
            events = []
            fact_count = 0
            for row in connection.execute(
                "SELECT * FROM simulation_facts WHERE simulation_run_id = ? ORDER BY sequence",
                (run_id,),
            ):
                fact = self._fact_row(row)
                fact_count += 1
                if fact["sequence"] != fact_count or fact["previous_fact_sha256"] != previous:
                    raise RuntimeError("simulation_fact_chain_mismatch")
                previous = fact["fact_sha256"]
                latest[fact["fact_type"]] = fact
                if fact["fact_type"] == "OPERATION_ACTION":
                    action = fact["payload"]
                    _validate_operation_action(
                        action,
                        simulation_run_id=run_id,
                        fact_id=fact["fact_id"],
                        occurred_at=fact["occurred_at"],
                    )
                    if action["action_sequence"] != len(actions) + 1:
                        raise RuntimeError("operation_action_sequence_mismatch")
                    actions.append(action)
                    action_fact_sequences.append(fact["sequence"])
                elif fact["fact_type"] == "EXOGENOUS_EVENT":
                    events.append(fact)
            if latest.get("RUN_STATUS", {}).get("payload", {}).get("status") != "COMPLETED":
                raise RuntimeError("replay_run_not_completed")
            checkpoint = latest.get("CHECKPOINT")
            if checkpoint is None:
                raise RuntimeError("replay_checkpoint_missing")
            raw = connection.execute(
                "SELECT * FROM simulation_state_snapshots WHERE simulation_run_id = ? "
                "ORDER BY processed_event_count DESC LIMIT 1",
                (run_id,),
            ).fetchone()
            if raw is None:
                raise RuntimeError("replay_terminal_snapshot_missing")
            snapshot = self._state_snapshot_row(raw)
            anchor = latest.get("FINAL_SUMMARY") or checkpoint
            if (
                snapshot["fact_sequence"] != anchor["sequence"]
                or snapshot["fact_sha256"] != anchor["fact_sha256"]
                or snapshot["processed_event_count"]
                != checkpoint["payload"]["processed_event_count"]
            ):
                raise RuntimeError("replay_terminal_snapshot_mismatch_no_tail_replay")
            if (
                snapshot["processed_event_count"] != plan["event_count"]
                or len(events) != plan["event_count"]
            ):
                raise RuntimeError("replay_event_count_mismatch")
        return {
            "run": run,
            "plan": plan,
            "checkpoint": checkpoint,
            "state_snapshot": snapshot,
            "actions": actions,
            "events": events,
            "action_fact_sequences": action_fact_sequences,
            "final_summary": latest.get("FINAL_SUMMARY", {}).get("payload"),
            "latest_fact_sha256": previous,
            "fact_count": fact_count,
        }

    def integrity_check(self) -> str:
        with self._connect() as connection:
            row = connection.execute("PRAGMA integrity_check").fetchone()
        return str(row[0]) if row is not None else "missing"

    def table_counts(self) -> dict[str, int]:
        with self._connect() as connection:
            return {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in ("simulation_plans", "simulation_runs", "simulation_facts")
            }

    @staticmethod
    def _plan_row(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        value.pop("original_xlsx")
        body = {
            key: value[key]
            for key in (
                "plan_version_id",
                "contract_version",
                "frozen_at",
                "original_xlsx_sha256",
                "normalized_events_sha256",
                "manifest_sha256",
                "event_count",
            )
        }
        if canonical_sha256(body) != value["plan_record_sha256"]:
            raise RuntimeError("simulation_plan_record_hash_mismatch")
        return value

    @staticmethod
    def _run_row(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        value["production_release_allowed"] = bool(value["production_release_allowed"])
        body = {
            key: value[key]
            for key in (
                "simulation_run_id",
                "plan_version_id",
                "binding_sha256",
                "seed",
                "config_sha256",
                "algorithm_version",
                "rules_version",
                "created_at",
                "execution_scope",
                "external_writeback_count",
                "production_release_allowed",
            )
        }
        if canonical_sha256(body) != value["run_record_sha256"]:
            raise RuntimeError("simulation_run_record_hash_mismatch")
        return value

    @staticmethod
    def _fact_row(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        payload_json = str(value.pop("payload_json"))
        if sha256(payload_json.encode("utf-8")).hexdigest().upper() != value["payload_sha256"]:
            raise RuntimeError("simulation_fact_payload_hash_mismatch")
        body = {
            key: value[key]
            for key in (
                "simulation_run_id",
                "sequence",
                "fact_type",
                "fact_id",
                "occurred_at",
                "payload_sha256",
                "idempotency_key",
                "previous_fact_sha256",
            )
        }
        if canonical_sha256(body) != value["fact_sha256"]:
            raise RuntimeError("simulation_fact_hash_mismatch")
        return {**body, "payload": json.loads(payload_json), "fact_sha256": value["fact_sha256"]}

    @staticmethod
    def _state_snapshot_row(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        state_json = str(value.pop("state_json"))
        state = _decode_state_json(state_json)
        state_sha256 = str(value["state_sha256"])
        state_body = {key: item for key, item in state.items() if key != "state_sha256"}
        if (
            state.get("state_sha256") != state_sha256
            or canonical_sha256(state_body) != state_sha256
        ):
            raise RuntimeError("simulation_state_snapshot_hash_mismatch")
        body = {
            key: value[key]
            for key in (
                "simulation_run_id",
                "processed_event_count",
                "contract_version",
                "state_sha256",
                "fact_sequence",
                "fact_sha256",
            )
        }
        if canonical_sha256(body) != value["snapshot_record_sha256"]:
            raise RuntimeError("simulation_state_snapshot_record_hash_mismatch")
        return {
            **body,
            "state": state,
            "snapshot_record_sha256": value["snapshot_record_sha256"],
        }


__all__ = [
    "SIMULATION_ARCHIVE_SCHEMA_VERSION",
    "SIMULATION_DATABASE_FILENAME",
    "SimulationArchiveRepository",
    "simulation_database_path",
]
