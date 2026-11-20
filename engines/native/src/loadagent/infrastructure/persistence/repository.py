"""SQLite persistence for immutable enterprise shadow-trial evidence."""

from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable, Iterator
from uuid import uuid4
from zoneinfo import ZoneInfo

from .models import SnapshotPayload, TaskCreation, TaskStatus


_PARENT_VERSION_UNSPECIFIED = object()


SCHEMA_VERSION = 5
_MIGRATABLE_SCHEMA_VERSIONS = {2, 3, 4}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class _ClosableConnection(sqlite3.Connection):
    """Close SQLite handles after ``with connection`` commits or rolls back."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def _llm_interaction_row(row: sqlite3.Row) -> dict[str, Any]:
    value = dict(row)
    value["response"] = json.loads(value.pop("response_json"))
    value["audit"] = json.loads(value.pop("audit_json"))
    recent_entity = json.loads(value.pop("recent_entity_json"))
    value["recent_entity"] = recent_entity or None
    return value


def _field_release_record_payload(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "authorization_id": value["authorization_id"],
        "task_id": value["task_id"],
        "plan_version_no": int(value["plan_version_no"]),
        "plan_result_sha256": value["plan_result_sha256"],
        "submitted_at": value["submitted_at"],
        "submitted_by": value["submitted_by"],
        "status": value["status"],
        "release_allowed": bool(value["release_allowed"]),
        "evidence_sha256": value["evidence_sha256"],
        "assessment_sha256": value["assessment_sha256"],
        "previous_authorization_sha256": value["previous_authorization_sha256"],
    }


def _field_release_row(row: sqlite3.Row) -> dict[str, Any]:
    value = dict(row)
    value["release_allowed"] = bool(value["release_allowed"])
    evidence_json = str(value.pop("evidence_json"))
    assessment_json = str(value.pop("assessment_json"))
    if hashlib.sha256(evidence_json.encode("utf-8")).hexdigest() != str(value["evidence_sha256"]):
        raise RuntimeError("field_release_evidence_hash_mismatch")
    if hashlib.sha256(assessment_json.encode("utf-8")).hexdigest() != str(
        value["assessment_sha256"]
    ):
        raise RuntimeError("field_release_assessment_hash_mismatch")
    value["evidence"] = json.loads(evidence_json)
    value["assessment"] = json.loads(assessment_json)
    expected_record_hash = hashlib.sha256(
        _json(_field_release_record_payload(value)).encode("utf-8")
    ).hexdigest()
    if expected_record_hash != str(value["record_sha256"]):
        raise RuntimeError("field_release_record_hash_mismatch")
    return value


class ShadowRepository:
    """Transactional repository; immutable evidence tables are trigger-protected."""

    def __init__(self, database_path: str | Path, *, busy_timeout_ms: int = 5000):
        self.database_path = Path(database_path)
        self.busy_timeout_ms = int(busy_timeout_ms)
        self.migration_backup_path: Path | None = None
        self.last_restore_backup_path: Path | None = None
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            timeout=max(self.busy_timeout_ms / 1000.0, 0.1),
            factory=_ClosableConnection,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
        connection.execute("PRAGMA journal_mode = WAL")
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
            schema_table_exists = (
                connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
                ).fetchone()
                is not None
            )
            other_tables_exist = (
                connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name != 'schema_version' LIMIT 1"
                ).fetchone()
                is not None
            )
            existing_version = None
            if schema_table_exists:
                row = connection.execute(
                    "SELECT MAX(version) AS version FROM schema_version"
                ).fetchone()
                existing_version = row["version"] if row is not None else None
            if (
                existing_version is not None
                and int(existing_version) != SCHEMA_VERSION
                and int(existing_version) not in _MIGRATABLE_SCHEMA_VERSIONS
            ):
                raise RuntimeError(
                    f"database_schema_incompatible:{existing_version}:{SCHEMA_VERSION}"
                )
            if existing_version is None and other_tables_exist:
                raise RuntimeError("database_schema_unversioned")
            if (
                existing_version is not None
                and int(existing_version) in _MIGRATABLE_SCHEMA_VERSIONS
            ):
                from_version = int(existing_version)
                self.migration_backup_path = self._backup_before_migration(
                    connection,
                    from_version=from_version,
                )
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    if from_version == 2:
                        self._create_field_release_schema(connection)
                        connection.execute(
                            "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                            (3, _utc_now()),
                        )
                        from_version = 3
                    if from_version == 3:
                        self._create_v4_schema(connection)
                        connection.execute(
                            "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                            (4, _utc_now()),
                        )
                    self._create_v5_schema(connection)
                    connection.execute(
                        "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                        (SCHEMA_VERSION, _utc_now()),
                    )
                    connection.commit()
                except Exception:
                    connection.rollback()
                    raise
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_version (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    status TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    input_snapshot_hash TEXT NOT NULL,
                    initial_cargo_snapshot_id TEXT NOT NULL,
                    initial_vehicle_snapshot_id TEXT NOT NULL,
                    algorithm_version TEXT NOT NULL,
                    config_version TEXT NOT NULL,
                    active_plan_version INTEGER,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cargo_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    created_at TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    raw_blob BLOB NOT NULL,
                    raw_sha256 TEXT NOT NULL,
                    normalized_blob BLOB NOT NULL,
                    normalized_sha256 TEXT NOT NULL,
                    row_count INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    field_mapping_version TEXT NOT NULL,
                    mapping_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS vehicle_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    created_at TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    raw_blob BLOB NOT NULL,
                    raw_sha256 TEXT NOT NULL,
                    normalized_blob BLOB NOT NULL,
                    normalized_sha256 TEXT NOT NULL,
                    row_count INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    field_mapping_version TEXT NOT NULL,
                    mapping_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS plan_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    version_no INTEGER NOT NULL,
                    parent_version_no INTEGER,
                    cargo_snapshot_id TEXT NOT NULL REFERENCES cargo_snapshots(snapshot_id),
                    vehicle_snapshot_id TEXT NOT NULL REFERENCES vehicle_snapshots(snapshot_id),
                    reason TEXT NOT NULL,
                    decision_status TEXT NOT NULL,
                    safety_status TEXT NOT NULL,
                    release_allowed INTEGER NOT NULL,
                    engine_decision_json TEXT NOT NULL,
                    envelope_json TEXT NOT NULL,
                    metrics_json TEXT NOT NULL,
                    result_sha256 TEXT NOT NULL,
                    algorithm_version TEXT NOT NULL,
                    config_version TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(task_id, version_no)
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    plan_version_no INTEGER,
                    occurred_at TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    action TEXT NOT NULL,
                    before_hash TEXT,
                    after_hash TEXT,
                    details_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS replay_runs (
                    replay_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    plan_version_no INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    human_plan_filename TEXT,
                    human_plan_blob BLOB,
                    human_plan_sha256 TEXT,
                    ai_metrics_json TEXT NOT NULL,
                    human_metrics_json TEXT,
                    comparison_json TEXT,
                    report_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS llm_interactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    interaction_id TEXT NOT NULL UNIQUE,
                    task_id TEXT NOT NULL,
                    plan_version_no INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    audience TEXT NOT NULL,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    decision_fingerprint TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    audit_json TEXT NOT NULL,
                    recent_entity_json TEXT NOT NULL,
                    FOREIGN KEY(task_id, plan_version_no)
                        REFERENCES plan_versions(task_id, version_no)
                );

                CREATE INDEX IF NOT EXISTS idx_plan_versions_task
                    ON plan_versions(task_id, version_no);
                CREATE INDEX IF NOT EXISTS idx_audit_logs_task
                    ON audit_logs(task_id, occurred_at);
                CREATE INDEX IF NOT EXISTS idx_llm_interactions_plan
                    ON llm_interactions(task_id, plan_version_no, id);
                """
            )
            self._create_field_release_schema(connection)
            self._create_v4_schema(connection)
            self._create_v5_schema(connection)
            existing = connection.execute(
                "SELECT version FROM schema_version WHERE version = ?",
                (SCHEMA_VERSION,),
            ).fetchone()
            if existing is None:
                connection.execute(
                    "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                    (SCHEMA_VERSION, _utc_now()),
                )
            for table in (
                "cargo_snapshots",
                "vehicle_snapshots",
                "plan_versions",
                "audit_logs",
                "replay_runs",
                "llm_interactions",
                "field_release_authorizations",
                "commercial_comparisons",
                "shadow_trial_manifest_revisions",
                "shadow_trial_events",
                "integration_audit_events",
                "warehouse_simulation_events",
            ):
                connection.executescript(
                    f"""
                    CREATE TRIGGER IF NOT EXISTS {table}_immutable_update
                    BEFORE UPDATE ON {table}
                    BEGIN
                        SELECT RAISE(ABORT, '{table}_immutable');
                    END;
                    CREATE TRIGGER IF NOT EXISTS {table}_immutable_delete
                    BEFORE DELETE ON {table}
                    BEGIN
                        SELECT RAISE(ABORT, '{table}_immutable');
                    END;
                    """
                )

    def _backup_before_migration(
        self,
        connection: sqlite3.Connection,
        *,
        from_version: int,
    ) -> Path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        target = self.database_path.with_name(
            f"{self.database_path.name}.pre-v{from_version}-to-v{SCHEMA_VERSION}."
            f"{timestamp}.{uuid4().hex}.bak"
        )
        temporary = target.with_name(f".{target.name}.tmp")
        sink = sqlite3.connect(temporary)
        try:
            connection.backup(sink)
            row = sink.execute("PRAGMA integrity_check").fetchone()
            if row is None or str(row[0]) != "ok":
                raise RuntimeError("migration_backup_integrity_failed")
        finally:
            sink.close()
        temporary.replace(target)
        return target

    @staticmethod
    def _create_field_release_schema(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS field_release_authorizations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                authorization_id TEXT NOT NULL UNIQUE,
                task_id TEXT NOT NULL,
                plan_version_no INTEGER NOT NULL,
                plan_result_sha256 TEXT NOT NULL,
                submitted_at TEXT NOT NULL,
                submitted_by TEXT NOT NULL,
                status TEXT NOT NULL,
                release_allowed INTEGER NOT NULL CHECK(release_allowed IN (0, 1)),
                evidence_json TEXT NOT NULL,
                evidence_sha256 TEXT NOT NULL,
                assessment_json TEXT NOT NULL,
                assessment_sha256 TEXT NOT NULL,
                previous_authorization_sha256 TEXT,
                record_sha256 TEXT NOT NULL UNIQUE,
                FOREIGN KEY(task_id, plan_version_no)
                    REFERENCES plan_versions(task_id, version_no)
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_field_release_plan
            ON field_release_authorizations(task_id, plan_version_no, id)
            """
        )
        for operation in ("UPDATE", "DELETE"):
            suffix = operation.lower()
            connection.execute(
                f"""
                CREATE TRIGGER IF NOT EXISTS
                    field_release_authorizations_immutable_{suffix}
                BEFORE {operation} ON field_release_authorizations
                BEGIN
                    SELECT RAISE(
                        ABORT,
                        'field_release_authorizations_immutable'
                    );
                END
                """
            )

    @staticmethod
    def _create_v4_schema(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS commercial_comparisons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                comparison_id TEXT NOT NULL UNIQUE,
                task_id TEXT NOT NULL,
                plan_version_no INTEGER NOT NULL,
                plan_result_sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL,
                operator TEXT NOT NULL,
                status TEXT NOT NULL,
                commercial_profit_proven INTEGER NOT NULL CHECK(commercial_profit_proven IN (0, 1)),
                comparison_json TEXT NOT NULL,
                comparison_sha256 TEXT NOT NULL,
                FOREIGN KEY(task_id, plan_version_no)
                    REFERENCES plan_versions(task_id, version_no)
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_commercial_comparisons_plan
            ON commercial_comparisons(task_id, plan_version_no, id)
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS shadow_trial_manifest_revisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trial_id TEXT NOT NULL,
                revision_no INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                operator TEXT NOT NULL,
                status TEXT NOT NULL,
                dataset_version TEXT NOT NULL,
                manifest_json TEXT NOT NULL,
                manifest_sha256 TEXT NOT NULL,
                previous_manifest_sha256 TEXT,
                UNIQUE(trial_id, revision_no),
                UNIQUE(trial_id, manifest_sha256)
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_shadow_trial_manifest_latest
            ON shadow_trial_manifest_revisions(trial_id, revision_no)
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS shadow_trial_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                trial_id TEXT NOT NULL,
                manifest_revision INTEGER NOT NULL,
                sequence INTEGER NOT NULL,
                batch_id TEXT NOT NULL,
                split TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                operator TEXT NOT NULL,
                event_json TEXT NOT NULL,
                event_sha256 TEXT NOT NULL,
                previous_event_sha256 TEXT NOT NULL,
                UNIQUE(trial_id, sequence),
                FOREIGN KEY(trial_id, manifest_revision)
                    REFERENCES shadow_trial_manifest_revisions(trial_id, revision_no)
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_shadow_trial_events_trial
            ON shadow_trial_events(trial_id, sequence)
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS integration_outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id TEXT NOT NULL UNIQUE,
                idempotency_key TEXT NOT NULL UNIQUE,
                source_system TEXT NOT NULL,
                target_system TEXT NOT NULL,
                event_type TEXT NOT NULL,
                aggregate_type TEXT NOT NULL,
                aggregate_id TEXT NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL,
                response_json TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                operator TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_integration_outbox_status
            ON integration_outbox(status, updated_at)
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS integration_audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                sequence INTEGER NOT NULL UNIQUE,
                occurred_at TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                role TEXT NOT NULL,
                action TEXT NOT NULL,
                idempotency_key TEXT,
                outcome TEXT NOT NULL,
                details_json TEXT NOT NULL,
                event_sha256 TEXT NOT NULL UNIQUE,
                previous_event_sha256 TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_integration_audit_time
            ON integration_audit_events(occurred_at, sequence)
            """
        )
        for table in (
            "commercial_comparisons",
            "shadow_trial_manifest_revisions",
            "shadow_trial_events",
            "integration_audit_events",
        ):
            for operation in ("UPDATE", "DELETE"):
                suffix = operation.lower()
                connection.execute(
                    f"""
                    CREATE TRIGGER IF NOT EXISTS {table}_immutable_{suffix}
                    BEFORE {operation} ON {table}
                    BEGIN
                        SELECT RAISE(ABORT, '{table}_immutable');
                    END
                    """
                )

    @staticmethod
    def _create_v5_schema(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS warehouse_simulation_states (
                scenario_id TEXT PRIMARY KEY,
                revision INTEGER NOT NULL,
                scenario_version INTEGER NOT NULL,
                state_json TEXT NOT NULL,
                state_sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS warehouse_simulation_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scenario_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                occurred_at TEXT NOT NULL,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                idempotency_key TEXT,
                command_json TEXT NOT NULL,
                command_sha256 TEXT NOT NULL,
                result_json TEXT NOT NULL,
                state_json TEXT NOT NULL,
                state_sha256 TEXT NOT NULL,
                previous_event_sha256 TEXT NOT NULL,
                event_sha256 TEXT NOT NULL,
                UNIQUE(scenario_id, sequence),
                UNIQUE(scenario_id, idempotency_key),
                UNIQUE(scenario_id, event_sha256),
                FOREIGN KEY(scenario_id)
                    REFERENCES warehouse_simulation_states(scenario_id)
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_warehouse_simulation_events
            ON warehouse_simulation_events(scenario_id, sequence)
            """
        )
        for operation in ("UPDATE", "DELETE"):
            suffix = operation.lower()
            connection.execute(
                f"""
                CREATE TRIGGER IF NOT EXISTS warehouse_simulation_events_immutable_{suffix}
                BEFORE {operation} ON warehouse_simulation_events
                BEGIN
                    SELECT RAISE(ABORT, 'warehouse_simulation_events_immutable');
                END
                """
            )

    def schema_version(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT MAX(version) FROM schema_version").fetchone()
        if row is None or row[0] is None:
            raise RuntimeError("database_schema_unversioned")
        return int(row[0])

    @staticmethod
    def _simulation_payload(value: Any) -> tuple[str, str]:
        payload_json = _json(value)
        return payload_json, hashlib.sha256(payload_json.encode("utf-8")).hexdigest()

    @staticmethod
    def _simulation_event_body(
        *,
        scenario_id: str,
        sequence: int,
        occurred_at: str,
        actor: str,
        action: str,
        idempotency_key: str | None,
        command_sha256: str,
        result_sha256: str,
        state_sha256: str,
        previous_event_sha256: str,
    ) -> dict[str, Any]:
        return {
            "scenario_id": scenario_id,
            "sequence": int(sequence),
            "occurred_at": occurred_at,
            "actor": actor,
            "action": action,
            "idempotency_key": idempotency_key,
            "command_sha256": command_sha256,
            "result_sha256": result_sha256,
            "state_sha256": state_sha256,
            "previous_event_sha256": previous_event_sha256,
        }

    def _insert_simulation_event(
        self,
        connection: sqlite3.Connection,
        *,
        scenario_id: str,
        sequence: int,
        occurred_at: str,
        actor: str,
        action: str,
        idempotency_key: str | None,
        command: dict[str, Any],
        result: dict[str, Any],
        state_json: str,
        state_sha256: str,
        previous_event_sha256: str,
    ) -> str:
        command_json, command_sha256 = self._simulation_payload(command)
        result_json, result_sha256 = self._simulation_payload(result)
        body = self._simulation_event_body(
            scenario_id=scenario_id,
            sequence=sequence,
            occurred_at=occurred_at,
            actor=actor,
            action=action,
            idempotency_key=idempotency_key,
            command_sha256=command_sha256,
            result_sha256=result_sha256,
            state_sha256=state_sha256,
            previous_event_sha256=previous_event_sha256,
        )
        event_sha256 = hashlib.sha256(_json(body).encode("utf-8")).hexdigest()
        connection.execute(
            """
            INSERT INTO warehouse_simulation_events(
                scenario_id, sequence, occurred_at, actor, action,
                idempotency_key, command_json, command_sha256, result_json,
                state_json, state_sha256, previous_event_sha256, event_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                scenario_id,
                sequence,
                occurred_at,
                actor,
                action,
                idempotency_key,
                command_json,
                command_sha256,
                result_json,
                state_json,
                state_sha256,
                previous_event_sha256,
                event_sha256,
            ),
        )
        return event_sha256

    def create_simulation_scenario(
        self,
        scenario_id: str,
        *,
        state: dict[str, Any],
        actor: str = "system",
    ) -> dict[str, Any]:
        normalized_id = str(scenario_id).strip()
        normalized_actor = str(actor).strip()
        if not normalized_id:
            raise ValueError("simulation_scenario_id_required")
        if not normalized_actor:
            raise ValueError("actor_required")
        state_json, state_sha256 = self._simulation_payload(state)
        scenario_version = int(state.get("scenario_version") or 0)
        now = _utc_now()
        with self.transaction(immediate=True) as connection:
            if (
                connection.execute(
                    "SELECT 1 FROM warehouse_simulation_states WHERE scenario_id = ?",
                    (normalized_id,),
                ).fetchone()
                is not None
            ):
                raise ValueError("simulation_scenario_already_exists")
            connection.execute(
                """
                INSERT INTO warehouse_simulation_states(
                    scenario_id, revision, scenario_version, state_json,
                    state_sha256, created_at, updated_at
                ) VALUES (?, 1, ?, ?, ?, ?, ?)
                """,
                (
                    normalized_id,
                    scenario_version,
                    state_json,
                    state_sha256,
                    now,
                    now,
                ),
            )
            event_sha256 = self._insert_simulation_event(
                connection,
                scenario_id=normalized_id,
                sequence=1,
                occurred_at=now,
                actor=normalized_actor,
                action="INITIALIZE",
                idempotency_key=None,
                command={"action": "INITIALIZE"},
                result={"status": "INITIALIZED", "scenario_version": scenario_version},
                state_json=state_json,
                state_sha256=state_sha256,
                previous_event_sha256="0" * 64,
            )
        return {
            "scenario_id": normalized_id,
            "revision": 1,
            "scenario_version": scenario_version,
            "state_sha256": state_sha256,
            "event_sha256": event_sha256,
        }

    def persist_simulation_transition(
        self,
        scenario_id: str,
        *,
        expected_revision: int,
        actor: str,
        action: str,
        idempotency_key: str | None,
        command: dict[str, Any],
        result: dict[str, Any],
        state: dict[str, Any],
    ) -> dict[str, Any]:
        normalized_id = str(scenario_id).strip()
        normalized_actor = str(actor).strip()
        normalized_action = str(action).strip().upper()
        normalized_key = str(idempotency_key).strip() if idempotency_key else None
        if not normalized_id:
            raise ValueError("simulation_scenario_id_required")
        if not normalized_actor:
            raise ValueError("actor_required")
        if not normalized_action:
            raise ValueError("simulation_action_required")
        state_json, state_sha256 = self._simulation_payload(state)
        scenario_version = int(state.get("scenario_version") or 0)
        now = _utc_now()
        with self.transaction(immediate=True) as connection:
            current = connection.execute(
                """
                SELECT revision FROM warehouse_simulation_states
                WHERE scenario_id = ?
                """,
                (normalized_id,),
            ).fetchone()
            if current is None:
                raise KeyError("simulation_scenario_not_found")
            if int(current["revision"]) != int(expected_revision):
                raise RuntimeError("simulation_storage_version_conflict")
            previous = connection.execute(
                """
                SELECT event_sha256 FROM warehouse_simulation_events
                WHERE scenario_id = ? ORDER BY sequence DESC LIMIT 1
                """,
                (normalized_id,),
            ).fetchone()
            if previous is None:
                raise RuntimeError("simulation_event_chain_missing")
            next_revision = int(expected_revision) + 1
            updated = connection.execute(
                """
                UPDATE warehouse_simulation_states
                SET revision = ?, scenario_version = ?, state_json = ?,
                    state_sha256 = ?, updated_at = ?
                WHERE scenario_id = ? AND revision = ?
                """,
                (
                    next_revision,
                    scenario_version,
                    state_json,
                    state_sha256,
                    now,
                    normalized_id,
                    int(expected_revision),
                ),
            )
            if updated.rowcount != 1:
                raise RuntimeError("simulation_storage_version_conflict")
            event_sha256 = self._insert_simulation_event(
                connection,
                scenario_id=normalized_id,
                sequence=next_revision,
                occurred_at=now,
                actor=normalized_actor,
                action=normalized_action,
                idempotency_key=normalized_key,
                command=command,
                result=result,
                state_json=state_json,
                state_sha256=state_sha256,
                previous_event_sha256=str(previous["event_sha256"]),
            )
        return {
            "scenario_id": normalized_id,
            "revision": next_revision,
            "scenario_version": scenario_version,
            "state_sha256": state_sha256,
            "event_sha256": event_sha256,
        }

    @staticmethod
    def _validated_simulation_state(
        normalized_id: str,
        row: sqlite3.Row | None,
        latest: sqlite3.Row | None,
    ) -> dict[str, Any]:
        if row is None:
            raise KeyError("simulation_scenario_not_found")
        state_json = str(row["state_json"])
        actual_hash = hashlib.sha256(state_json.encode("utf-8")).hexdigest()
        if actual_hash != str(row["state_sha256"]):
            raise RuntimeError("simulation_state_hash_mismatch")
        if latest is None or int(latest["sequence"]) != int(row["revision"]):
            raise RuntimeError("simulation_state_event_revision_mismatch")
        if str(latest["state_sha256"]) != str(row["state_sha256"]):
            raise RuntimeError("simulation_state_event_hash_mismatch")
        return {
            "scenario_id": normalized_id,
            "revision": int(row["revision"]),
            "scenario_version": int(row["scenario_version"]),
            "state": json.loads(state_json),
            "state_sha256": str(row["state_sha256"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def _validated_simulation_events(
        self,
        normalized_id: str,
        rows: list[sqlite3.Row],
    ) -> list[dict[str, Any]]:
        previous_hash = "0" * 64
        values: list[dict[str, Any]] = []
        for expected_sequence, row in enumerate(rows, 1):
            if int(row["sequence"]) != expected_sequence:
                raise RuntimeError("simulation_event_sequence_mismatch")
            command_json = str(row["command_json"])
            result_json = str(row["result_json"])
            state_json = str(row["state_json"])
            command_sha256 = hashlib.sha256(command_json.encode("utf-8")).hexdigest()
            result_sha256 = hashlib.sha256(result_json.encode("utf-8")).hexdigest()
            state_sha256 = hashlib.sha256(state_json.encode("utf-8")).hexdigest()
            if command_sha256 != str(row["command_sha256"]):
                raise RuntimeError("simulation_event_command_hash_mismatch")
            if state_sha256 != str(row["state_sha256"]):
                raise RuntimeError("simulation_event_state_hash_mismatch")
            if str(row["previous_event_sha256"]) != previous_hash:
                raise RuntimeError("simulation_event_previous_hash_mismatch")
            body = self._simulation_event_body(
                scenario_id=normalized_id,
                sequence=expected_sequence,
                occurred_at=str(row["occurred_at"]),
                actor=str(row["actor"]),
                action=str(row["action"]),
                idempotency_key=row["idempotency_key"],
                command_sha256=command_sha256,
                result_sha256=result_sha256,
                state_sha256=state_sha256,
                previous_event_sha256=previous_hash,
            )
            event_sha256 = hashlib.sha256(_json(body).encode("utf-8")).hexdigest()
            if event_sha256 != str(row["event_sha256"]):
                raise RuntimeError("simulation_event_hash_mismatch")
            values.append(
                {
                    **body,
                    "event_sha256": event_sha256,
                    "command": json.loads(command_json),
                    "result": json.loads(result_json),
                    "state": json.loads(state_json),
                }
            )
            previous_hash = event_sha256
        return values

    def get_simulation_state(self, scenario_id: str) -> dict[str, Any]:
        normalized_id = str(scenario_id).strip()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM warehouse_simulation_states WHERE scenario_id = ?",
                (normalized_id,),
            ).fetchone()
            latest = connection.execute(
                """
                SELECT sequence, state_sha256 FROM warehouse_simulation_events
                WHERE scenario_id = ? ORDER BY sequence DESC LIMIT 1
                """,
                (normalized_id,),
            ).fetchone()
        return self._validated_simulation_state(normalized_id, row, latest)

    def list_simulation_events(self, scenario_id: str) -> list[dict[str, Any]]:
        normalized_id = str(scenario_id).strip()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM warehouse_simulation_events
                WHERE scenario_id = ? ORDER BY sequence
                """,
                (normalized_id,),
            ).fetchall()
        return self._validated_simulation_events(normalized_id, rows)

    def get_simulation_restore_snapshot(
        self,
        scenario_id: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        normalized_id = str(scenario_id).strip()
        with self._connect() as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT * FROM warehouse_simulation_states WHERE scenario_id = ?",
                (normalized_id,),
            ).fetchone()
            rows = connection.execute(
                """
                SELECT * FROM warehouse_simulation_events
                WHERE scenario_id = ? ORDER BY sequence DESC LIMIT 2
                """,
                (normalized_id,),
            ).fetchall()
        latest_row = rows[0] if rows else None
        current = self._validated_simulation_state(normalized_id, row, latest_row)
        if latest_row is None:
            raise KeyError("simulation_scenario_not_found")
        latest_sequence = int(latest_row["sequence"])
        expected_previous_hash = "0" * 64
        if latest_sequence > 1:
            if len(rows) < 2 or int(rows[1]["sequence"]) != latest_sequence - 1:
                raise RuntimeError("simulation_event_sequence_mismatch")
            expected_previous_hash = str(rows[1]["event_sha256"])
        command_json = str(latest_row["command_json"])
        result_json = str(latest_row["result_json"])
        state_json = str(latest_row["state_json"])
        command_sha256 = hashlib.sha256(command_json.encode("utf-8")).hexdigest()
        result_sha256 = hashlib.sha256(result_json.encode("utf-8")).hexdigest()
        state_sha256 = hashlib.sha256(state_json.encode("utf-8")).hexdigest()
        if command_sha256 != str(latest_row["command_sha256"]):
            raise RuntimeError("simulation_event_command_hash_mismatch")
        if state_sha256 != str(latest_row["state_sha256"]):
            raise RuntimeError("simulation_event_state_hash_mismatch")
        if str(latest_row["previous_event_sha256"]) != expected_previous_hash:
            raise RuntimeError("simulation_event_previous_hash_mismatch")
        event_body = self._simulation_event_body(
            scenario_id=normalized_id,
            sequence=latest_sequence,
            occurred_at=str(latest_row["occurred_at"]),
            actor=str(latest_row["actor"]),
            action=str(latest_row["action"]),
            idempotency_key=latest_row["idempotency_key"],
            command_sha256=command_sha256,
            result_sha256=result_sha256,
            state_sha256=state_sha256,
            previous_event_sha256=expected_previous_hash,
        )
        event_sha256 = hashlib.sha256(_json(event_body).encode("utf-8")).hexdigest()
        if event_sha256 != str(latest_row["event_sha256"]):
            raise RuntimeError("simulation_event_hash_mismatch")
        replayed = {
            "scenario_id": normalized_id,
            "revision": latest_sequence,
            "state": json.loads(state_json),
            "state_sha256": state_sha256,
            "event_sha256": event_sha256,
        }
        return current, replayed

    def replay_simulation_state(self, scenario_id: str) -> dict[str, Any]:
        events = self.list_simulation_events(scenario_id)
        if not events:
            raise KeyError("simulation_scenario_not_found")
        latest = events[-1]
        return {
            "scenario_id": str(scenario_id).strip(),
            "revision": int(latest["sequence"]),
            "state": deepcopy(latest["state"]),
            "state_sha256": latest["state_sha256"],
            "event_sha256": latest["event_sha256"],
        }

    @staticmethod
    def _next_task_id(connection: sqlite3.Connection) -> str:
        business_date = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
        prefix = f"LYS-{business_date}-"
        row = connection.execute(
            """
            SELECT MAX(CAST(SUBSTR(task_id, ?) AS INTEGER)) AS sequence
            FROM tasks
            WHERE task_id LIKE ?
              AND SUBSTR(task_id, ?) <> ''
              AND SUBSTR(task_id, ?) NOT GLOB '*[^0-9]*'
            """,
            (len(prefix) + 1, prefix + "%", len(prefix) + 1, len(prefix) + 1),
        ).fetchone()
        sequence_value = row["sequence"] if isinstance(row, sqlite3.Row) else row[0]
        sequence = int(sequence_value or 0) + 1
        return f"{prefix}{sequence:03d}"

    @staticmethod
    def _insert_snapshot(
        connection: sqlite3.Connection,
        table: str,
        task_id: str,
        payload: SnapshotPayload,
    ) -> str:
        snapshot_id = f"SS-{uuid4().hex}"
        connection.execute(
            f"""
            INSERT INTO {table}(
                snapshot_id, task_id, created_at, filename, raw_blob, raw_sha256,
                normalized_blob, normalized_sha256, row_count, source,
                field_mapping_version, mapping_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot_id,
                task_id,
                _utc_now(),
                Path(payload.filename).name,
                payload.raw_bytes,
                payload.raw_sha256,
                payload.normalized_bytes,
                payload.normalized_sha256,
                payload.row_count,
                payload.source,
                payload.field_mapping_version,
                _json(payload.mapping),
            ),
        )
        return snapshot_id

    def create_task(
        self,
        *,
        operator: str,
        source_type: str,
        cargo: SnapshotPayload,
        vehicles: SnapshotPayload,
        algorithm_version: str,
        config_version: str,
    ) -> TaskCreation:
        operator = str(operator).strip()
        if not operator:
            raise ValueError("operator_required")
        with self.transaction(immediate=True) as connection:
            task_id = self._next_task_id(connection)
            now = _utc_now()
            placeholder = f"PENDING-{uuid4().hex}"
            connection.execute(
                """
                INSERT INTO tasks(
                    task_id, created_at, operator, status, source_type,
                    input_snapshot_hash, initial_cargo_snapshot_id,
                    initial_vehicle_snapshot_id, algorithm_version,
                    config_version, active_plan_version, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    task_id,
                    now,
                    operator,
                    TaskStatus.DRAFT.value,
                    str(source_type),
                    placeholder,
                    placeholder,
                    placeholder,
                    algorithm_version,
                    config_version,
                    now,
                ),
            )
            cargo_id = self._insert_snapshot(connection, "cargo_snapshots", task_id, cargo)
            vehicle_id = self._insert_snapshot(connection, "vehicle_snapshots", task_id, vehicles)
            input_hash = hashlib.sha256(
                f"{cargo.raw_sha256}:{vehicles.raw_sha256}".encode("ascii")
            ).hexdigest()
            connection.execute(
                """
                UPDATE tasks
                SET input_snapshot_hash = ?, initial_cargo_snapshot_id = ?,
                    initial_vehicle_snapshot_id = ?
                WHERE task_id = ?
                """,
                (input_hash, cargo_id, vehicle_id, task_id),
            )
            self._insert_audit(
                connection,
                task_id=task_id,
                plan_version_no=None,
                operator=operator,
                action="TASK_CREATED",
                before_hash=None,
                after_hash=input_hash,
                details={"source_type": source_type},
            )
        return TaskCreation(task_id, cargo_id, vehicle_id)

    def add_snapshots(
        self,
        task_id: str,
        *,
        cargo: SnapshotPayload,
        vehicles: SnapshotPayload,
        operator: str,
        reason: str,
    ) -> tuple[str, str]:
        with self.transaction(immediate=True) as connection:
            if (
                connection.execute("SELECT 1 FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
                is None
            ):
                raise KeyError("task_not_found")
            cargo_id = self._insert_snapshot(connection, "cargo_snapshots", task_id, cargo)
            vehicle_id = self._insert_snapshot(connection, "vehicle_snapshots", task_id, vehicles)
            self._insert_audit(
                connection,
                task_id=task_id,
                plan_version_no=None,
                operator=operator,
                action="INPUT_SNAPSHOTS_ADDED",
                before_hash=None,
                after_hash=hashlib.sha256(
                    f"{cargo.raw_sha256}:{vehicles.raw_sha256}".encode("ascii")
                ).hexdigest(),
                details={"reason": reason},
            )
        return cargo_id, vehicle_id

    @staticmethod
    def _insert_audit(
        connection: sqlite3.Connection,
        *,
        task_id: str,
        plan_version_no: int | None,
        operator: str,
        action: str,
        before_hash: str | None,
        after_hash: str | None,
        details: dict[str, Any],
    ) -> None:
        connection.execute(
            """
            INSERT INTO audit_logs(
                task_id, plan_version_no, occurred_at, operator, action,
                before_hash, after_hash, details_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                plan_version_no,
                _utc_now(),
                str(operator).strip(),
                action,
                before_hash,
                after_hash,
                _json(details),
            ),
        )

    def add_plan_version(
        self,
        *,
        task_id: str,
        cargo_snapshot_id: str,
        vehicle_snapshot_id: str,
        operator: str,
        reason: str,
        decision_status: str,
        safety_status: str,
        release_allowed: bool,
        engine_decision: dict[str, Any],
        envelope: dict[str, Any],
        metrics: dict[str, Any],
        algorithm_version: str,
        config_version: str,
        expected_parent_version_no: int | None | object = _PARENT_VERSION_UNSPECIFIED,
    ) -> dict[str, Any]:
        with self.transaction(immediate=True) as connection:
            task = connection.execute(
                "SELECT active_plan_version FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if task is None:
                raise KeyError("task_not_found")
            for table, snapshot_id in (
                ("cargo_snapshots", cargo_snapshot_id),
                ("vehicle_snapshots", vehicle_snapshot_id),
            ):
                found = connection.execute(
                    f"SELECT 1 FROM {table} WHERE snapshot_id = ? AND task_id = ?",
                    (snapshot_id, task_id),
                ).fetchone()
                if found is None:
                    raise ValueError("snapshot_task_mismatch")
            row = connection.execute(
                "SELECT COALESCE(MAX(version_no), 0) AS value FROM plan_versions WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            version_no = int(row["value"]) + 1
            parent = task["active_plan_version"]
            if (
                expected_parent_version_no is not _PARENT_VERSION_UNSPECIFIED
                and parent != expected_parent_version_no
            ):
                raise ValueError("plan_parent_version_conflict")
            stored_envelope = json.loads(_json(envelope))
            stored_envelope["task_id"] = task_id
            stored_envelope["version_no"] = version_no
            stored_envelope["engine_decision"] = json.loads(_json(engine_decision))
            stored_envelope["metrics"] = json.loads(_json(metrics))
            result_hash = hashlib.sha256(_json(stored_envelope).encode("utf-8")).hexdigest()
            connection.execute(
                """
                INSERT INTO plan_versions(
                    task_id, version_no, parent_version_no, cargo_snapshot_id,
                    vehicle_snapshot_id, reason, decision_status, safety_status,
                    release_allowed, engine_decision_json, envelope_json,
                    metrics_json, result_sha256, algorithm_version,
                    config_version, operator, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    version_no,
                    parent,
                    cargo_snapshot_id,
                    vehicle_snapshot_id,
                    reason,
                    decision_status,
                    safety_status,
                    int(bool(release_allowed)),
                    _json(engine_decision),
                    _json(stored_envelope),
                    _json(metrics),
                    result_hash,
                    algorithm_version,
                    config_version,
                    str(operator).strip(),
                    _utc_now(),
                ),
            )
            task_status = (
                TaskStatus.FAILED.value
                if decision_status in {"system_failure", "input_repair_required"}
                else TaskStatus.BLOCKED.value
                if not bool(stored_envelope.get("release_gate", {}).get("eligible_for_review"))
                else TaskStatus.READY_FOR_REVIEW.value
            )
            connection.execute(
                """
                UPDATE tasks
                SET active_plan_version = ?, status = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (version_no, task_status, _utc_now(), task_id),
            )
            self._insert_audit(
                connection,
                task_id=task_id,
                plan_version_no=version_no,
                operator=operator,
                action="PLAN_VERSION_CREATED",
                before_hash=None,
                after_hash=result_hash,
                details={"reason": reason, "parent_version_no": parent},
            )
        return self.get_plan_version(task_id, version_no)

    def get_task(self, task_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            value = _row(
                connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            )
        if value is None:
            raise KeyError("task_not_found")
        return value

    def mark_task_failed(
        self,
        task_id: str,
        *,
        operator: str,
        error_code: str,
    ) -> dict[str, Any]:
        """Persist a visible failure without storing exception payloads."""
        with self.transaction(immediate=True) as connection:
            if (
                connection.execute(
                    "SELECT 1 FROM tasks WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
                is None
            ):
                raise KeyError("task_not_found")
            connection.execute(
                """
                UPDATE tasks
                SET status = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (TaskStatus.FAILED.value, _utc_now(), task_id),
            )
            self._insert_audit(
                connection,
                task_id=task_id,
                plan_version_no=None,
                operator=operator,
                action="CALCULATION_FAILED",
                before_hash=None,
                after_hash=hashlib.sha256(str(error_code).encode("utf-8")).hexdigest(),
                details={"error_code": str(error_code)},
            )
        return self.get_task(task_id)

    def list_tasks(self, *, limit: int = 200) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC, task_id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(item) for item in rows]

    def list_task_dates(self) -> list[dict[str, Any]]:
        """Return business dates encoded by generated task IDs, newest first."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT substr(task_id, 5, 4) || '-' ||
                       substr(task_id, 9, 2) || '-' ||
                       substr(task_id, 11, 2) AS business_date,
                       COUNT(*) AS task_count
                FROM tasks
                WHERE length(task_id) >= 16
                  AND substr(task_id, 1, 4) = 'LYS-'
                GROUP BY substr(task_id, 5, 8)
                ORDER BY substr(task_id, 5, 8) DESC
                """
            ).fetchall()
        return [dict(item) for item in rows]

    def list_tasks_for_date(self, business_date: str) -> list[dict[str, Any]]:
        compact = str(business_date).strip().replace("-", "")
        if len(compact) != 8 or not compact.isdigit():
            raise ValueError("business_date_invalid")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM tasks
                WHERE task_id LIKE ?
                ORDER BY task_id DESC
                """,
                (f"LYS-{compact}-%",),
            ).fetchall()
        return [dict(item) for item in rows]

    def list_plan_versions(self, task_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, task_id, version_no, parent_version_no,
                       cargo_snapshot_id, vehicle_snapshot_id, reason,
                       decision_status, safety_status, release_allowed,
                       result_sha256, algorithm_version, config_version,
                       operator, created_at
                FROM plan_versions
                WHERE task_id = ?
                ORDER BY version_no
                """,
                (task_id,),
            ).fetchall()
        values = []
        for item in rows:
            value = dict(item)
            value["planning_release_allowed"] = bool(value["release_allowed"])
            field_release = self.get_effective_field_release(
                task_id,
                int(value["version_no"]),
            )
            value["field_release"] = field_release
            value["release_allowed"] = bool(field_release["release_allowed"])
            values.append(value)
        return values

    def append_llm_interaction(
        self,
        task_id: str,
        version_no: int,
        *,
        operator: str,
        audience: str,
        question: str,
        response: dict[str, Any],
        audit: dict[str, Any],
        recent_entity: dict[str, Any] | None,
    ) -> dict[str, Any]:
        question = str(question).strip()
        if not question:
            raise ValueError("question_required")
        response_value = dict(response)
        answer = str(response_value.get("answer") or "")
        interaction_id = f"CHAT-{uuid4().hex}"
        created_at = _utc_now()
        with self.transaction(immediate=True) as connection:
            if (
                connection.execute(
                    """
                SELECT 1 FROM plan_versions
                WHERE task_id = ? AND version_no = ?
                """,
                    (str(task_id), int(version_no)),
                ).fetchone()
                is None
            ):
                raise KeyError("plan_version_not_found")
            connection.execute(
                """
                INSERT INTO llm_interactions(
                    interaction_id, task_id, plan_version_no, created_at,
                    operator, audience, question, answer,
                    decision_fingerprint, response_json, audit_json,
                    recent_entity_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    interaction_id,
                    str(task_id),
                    int(version_no),
                    created_at,
                    str(operator).strip() or "未提供",
                    str(audience),
                    question,
                    answer,
                    str(response_value.get("decision_fingerprint") or ""),
                    _json(response_value),
                    _json(dict(audit)),
                    _json(dict(recent_entity or {})),
                ),
            )
            stored = connection.execute(
                "SELECT * FROM llm_interactions WHERE interaction_id = ?",
                (interaction_id,),
            ).fetchone()
        if stored is None:
            raise RuntimeError("llm_interaction_not_stored")
        return _llm_interaction_row(stored)

    def list_llm_interactions(
        self,
        task_id: str,
        version_no: int,
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM llm_interactions
                WHERE task_id = ? AND plan_version_no = ?
                ORDER BY id
                """,
                (str(task_id), int(version_no)),
            ).fetchall()
        return [_llm_interaction_row(item) for item in rows]

    def get_plan_version(self, task_id: str, version_no: int) -> dict[str, Any]:
        with self._connect() as connection:
            value = _row(
                connection.execute(
                    "SELECT * FROM plan_versions WHERE task_id = ? AND version_no = ?",
                    (task_id, int(version_no)),
                ).fetchone()
            )
        if value is None:
            raise KeyError("plan_version_not_found")
        for key in ("engine_decision_json", "envelope_json", "metrics_json"):
            value[key.removesuffix("_json")] = json.loads(value.pop(key))
        expected_hash = hashlib.sha256(_json(value["envelope"]).encode("utf-8")).hexdigest()
        if expected_hash != str(value["result_sha256"]):
            raise RuntimeError("plan_result_hash_mismatch")
        if value["envelope"].get("engine_decision") != value["engine_decision"]:
            raise RuntimeError("plan_engine_decision_mismatch")
        if value["envelope"].get("metrics") != value["metrics"]:
            raise RuntimeError("plan_metrics_mismatch")
        value["planning_release_allowed"] = bool(value["release_allowed"])
        field_release = self.get_effective_field_release(
            task_id,
            int(version_no),
        )
        value["field_release"] = field_release
        value["release_allowed"] = bool(field_release["release_allowed"])
        return value

    def get_snapshot(self, kind: str, snapshot_id: str) -> dict[str, Any]:
        table = {
            "cargo": "cargo_snapshots",
            "vehicle": "vehicle_snapshots",
        }.get(kind)
        if table is None:
            raise ValueError("invalid_snapshot_kind")
        with self._connect() as connection:
            value = _row(
                connection.execute(
                    f"SELECT * FROM {table} WHERE snapshot_id = ?",
                    (snapshot_id,),
                ).fetchone()
            )
        if value is None:
            raise KeyError("snapshot_not_found")
        if (
            hashlib.sha256(bytes(value["raw_blob"])).hexdigest().upper()
            != str(value["raw_sha256"]).upper()
        ):
            raise RuntimeError("snapshot_raw_hash_mismatch")
        if (
            hashlib.sha256(bytes(value["normalized_blob"])).hexdigest().upper()
            != str(value["normalized_sha256"]).upper()
        ):
            raise RuntimeError("snapshot_normalized_hash_mismatch")
        value["mapping"] = json.loads(value.pop("mapping_json"))
        return value

    def get_verified_plan_bundle(
        self,
        task_id: str,
        version_no: int,
    ) -> dict[str, dict[str, Any]]:
        """Load one plan and verify only the immutable evidence it references."""
        plan = self.get_plan_version(task_id, version_no)
        return {
            "plan": plan,
            "cargo_snapshot": self.get_snapshot("cargo", str(plan["cargo_snapshot_id"])),
            "vehicle_snapshot": self.get_snapshot("vehicle", str(plan["vehicle_snapshot_id"])),
        }

    def activate_plan(
        self,
        task_id: str,
        version_no: int,
        *,
        operator: str,
        reason: str,
    ) -> dict[str, Any]:
        reason = str(reason).strip()
        if not reason:
            raise ValueError("activation_reason_required")
        with self.transaction(immediate=True) as connection:
            task = connection.execute(
                "SELECT active_plan_version FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            plan = connection.execute(
                """
                SELECT result_sha256, safety_status, release_allowed,
                       decision_status, envelope_json
                FROM plan_versions
                WHERE task_id = ? AND version_no = ?
                """,
                (task_id, int(version_no)),
            ).fetchone()
            if task is None or plan is None:
                raise KeyError("task_or_plan_not_found")
            previous = task["active_plan_version"]
            envelope = json.loads(plan["envelope_json"])
            status = (
                TaskStatus.FAILED.value
                if plan["decision_status"] in {"system_failure", "input_repair_required"}
                else TaskStatus.BLOCKED.value
                if not bool(envelope.get("release_gate", {}).get("eligible_for_review"))
                else TaskStatus.READY_FOR_REVIEW.value
            )
            connection.execute(
                """
                UPDATE tasks
                SET active_plan_version = ?, status = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (int(version_no), status, _utc_now(), task_id),
            )
            self._insert_audit(
                connection,
                task_id=task_id,
                plan_version_no=int(version_no),
                operator=operator,
                action="PLAN_ACTIVATED",
                before_hash=str(previous) if previous is not None else None,
                after_hash=str(plan["result_sha256"]),
                details={"reason": reason, "previous_version_no": previous},
            )
        return self.get_task(task_id)

    def append_review(
        self,
        task_id: str,
        version_no: int,
        *,
        operator: str,
        review_status: str,
        note: str,
        before_commit: Callable[[], None] | None = None,
    ) -> None:
        if review_status not in {"approved", "needs_review", "rejected"}:
            raise ValueError("invalid_review_status")
        plan = self.get_plan_version(task_id, version_no)
        if review_status == "approved" and (
            plan["safety_status"] in {"BLOCK", "UNKNOWN"}
            or plan["decision_status"] != "complete_safe_plan"
            or not bool(plan["envelope"].get("release_gate", {}).get("eligible_for_review"))
        ):
            raise ValueError("plan_not_approvable")
        with self.transaction(immediate=True) as connection:
            if before_commit is not None:
                before_commit()
            self._insert_audit(
                connection,
                task_id=task_id,
                plan_version_no=int(version_no),
                operator=operator,
                action="PLAN_REVIEWED",
                before_hash=None,
                after_hash=hashlib.sha256(str(note).encode("utf-8")).hexdigest(),
                details={"review_status": review_status},
            )

    def list_audit_logs(self, task_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_logs WHERE task_id = ? ORDER BY id",
                (task_id,),
            ).fetchall()
        values = []
        for item in rows:
            value = dict(item)
            value["details"] = json.loads(value.pop("details_json"))
            values.append(value)
        return values

    def get_latest_review(
        self,
        task_id: str,
        version_no: int,
    ) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT occurred_at, operator, after_hash, details_json
                FROM audit_logs
                WHERE task_id = ? AND plan_version_no = ?
                  AND action = 'PLAN_REVIEWED'
                ORDER BY id DESC
                LIMIT 1
                """,
                (task_id, int(version_no)),
            ).fetchone()
        if row is None:
            return None
        value = dict(row)
        details = json.loads(value.pop("details_json"))
        return {
            "review_status": details.get("review_status"),
            "reviewer_name": value["operator"],
            "reviewed_at": value["occurred_at"],
            "reviewer_note_sha256": value["after_hash"],
            "reviewer_note_available": False,
        }

    def add_replay_run(
        self,
        *,
        task_id: str,
        plan_version_no: int,
        operator: str,
        human_plan_filename: str | None,
        human_plan_bytes: bytes | None,
        ai_metrics: dict[str, Any],
        human_metrics: dict[str, Any] | None,
        comparison: dict[str, Any] | None,
        report: dict[str, Any],
    ) -> str:
        replay_id = f"RP-{uuid4().hex}"
        human_hash = (
            hashlib.sha256(human_plan_bytes).hexdigest() if human_plan_bytes is not None else None
        )
        with self.transaction(immediate=True) as connection:
            connection.execute(
                """
                INSERT INTO replay_runs(
                    replay_id, task_id, plan_version_no, created_at, operator,
                    human_plan_filename, human_plan_blob, human_plan_sha256,
                    ai_metrics_json, human_metrics_json, comparison_json,
                    report_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    replay_id,
                    task_id,
                    int(plan_version_no),
                    _utc_now(),
                    operator,
                    Path(human_plan_filename).name if human_plan_filename else None,
                    human_plan_bytes,
                    human_hash,
                    _json(ai_metrics),
                    _json(human_metrics) if human_metrics is not None else None,
                    _json(comparison) if comparison is not None else None,
                    _json(report),
                ),
            )
            self._insert_audit(
                connection,
                task_id=task_id,
                plan_version_no=int(plan_version_no),
                operator=operator,
                action="REPLAY_COMPLETED",
                before_hash=None,
                after_hash=hashlib.sha256(_json(report).encode("utf-8")).hexdigest(),
                details={"replay_id": replay_id},
            )
        return replay_id

    def add_commercial_comparison(
        self,
        *,
        task_id: str,
        version_no: int,
        operator: str,
        comparison: dict[str, Any],
    ) -> dict[str, Any]:
        operator = str(operator).strip()
        if not operator:
            raise ValueError("operator_required")
        comparison_value = dict(comparison)
        status = str(comparison_value.get("status") or "").strip().upper()
        if not status:
            raise ValueError("commercial_comparison_status_required")
        comparison_id = f"CMP-{uuid4().hex}"
        comparison_json = _json(comparison_value)
        comparison_sha256 = hashlib.sha256(comparison_json.encode("utf-8")).hexdigest()
        with self.transaction(immediate=True) as connection:
            plan = connection.execute(
                """
                SELECT result_sha256 FROM plan_versions
                WHERE task_id = ? AND version_no = ?
                """,
                (str(task_id), int(version_no)),
            ).fetchone()
            if plan is None:
                raise KeyError("plan_version_not_found")
            connection.execute(
                """
                INSERT INTO commercial_comparisons(
                    comparison_id, task_id, plan_version_no,
                    plan_result_sha256, created_at, operator, status,
                    commercial_profit_proven, comparison_json,
                    comparison_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    comparison_id,
                    str(task_id),
                    int(version_no),
                    str(plan["result_sha256"]),
                    _utc_now(),
                    operator,
                    status,
                    int(bool(comparison_value.get("commercial_profit_proven"))),
                    comparison_json,
                    comparison_sha256,
                ),
            )
            self._insert_audit(
                connection,
                task_id=str(task_id),
                plan_version_no=int(version_no),
                operator=operator,
                action="COMMERCIAL_COMPARISON_RECORDED",
                before_hash=None,
                after_hash=comparison_sha256,
                details={
                    "comparison_id": comparison_id,
                    "status": status,
                    "commercial_profit_proven": bool(
                        comparison_value.get("commercial_profit_proven")
                    ),
                },
            )
        return self.get_commercial_comparison(comparison_id)

    def get_commercial_comparison(self, comparison_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM commercial_comparisons WHERE comparison_id = ?",
                (str(comparison_id),),
            ).fetchone()
        if row is None:
            raise KeyError("commercial_comparison_not_found")
        value = dict(row)
        comparison_json = str(value.pop("comparison_json"))
        if hashlib.sha256(comparison_json.encode("utf-8")).hexdigest() != str(
            value["comparison_sha256"]
        ):
            raise RuntimeError("commercial_comparison_hash_mismatch")
        value["comparison"] = json.loads(comparison_json)
        value["commercial_profit_proven"] = bool(value["commercial_profit_proven"])
        return value

    def list_commercial_comparisons(
        self,
        task_id: str,
        version_no: int,
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT comparison_id FROM commercial_comparisons
                WHERE task_id = ? AND plan_version_no = ?
                ORDER BY id
                """,
                (str(task_id), int(version_no)),
            ).fetchall()
        return [self.get_commercial_comparison(str(row["comparison_id"])) for row in rows]

    @staticmethod
    def _integration_message_row(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        payload_json = str(value.pop("payload_json"))
        if hashlib.sha256(payload_json.encode("utf-8")).hexdigest() != str(value["payload_sha256"]):
            raise RuntimeError("integration_payload_hash_mismatch")
        value["payload"] = json.loads(payload_json)
        response_json = value.pop("response_json")
        value["response"] = (
            json.loads(str(response_json)) if response_json not in (None, "") else None
        )
        return value

    def enqueue_integration_message(
        self,
        *,
        idempotency_key: str,
        source_system: str,
        target_system: str,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        payload: dict[str, Any],
        operator: str,
        status: str = "PENDING",
    ) -> dict[str, Any]:
        """Persist one outbox message with same-key/same-payload replay semantics."""
        key = str(idempotency_key).strip()
        operator = str(operator).strip()
        if not key:
            raise ValueError("idempotency_key_required")
        if not operator:
            raise ValueError("operator_required")
        if not isinstance(payload, dict):
            raise ValueError("integration_payload_object_required")
        payload_json = _json(payload)
        payload_sha256 = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
        with self.transaction(immediate=True) as connection:
            existing = connection.execute(
                "SELECT * FROM integration_outbox WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
            if existing is not None:
                if str(existing["payload_sha256"]) != payload_sha256:
                    raise ValueError("idempotency_key_payload_mismatch")
                value = self._integration_message_row(existing)
                value["idempotent_replay"] = True
                return value
            message_id = f"INT-{uuid4().hex}"
            now = _utc_now()
            connection.execute(
                """
                INSERT INTO integration_outbox(
                    message_id, idempotency_key, source_system, target_system,
                    event_type, aggregate_type, aggregate_id, status,
                    payload_json, payload_sha256, response_json, attempts,
                    last_error, created_at, updated_at, operator
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, NULL, ?, ?, ?)
                """,
                (
                    message_id,
                    key,
                    str(source_system).strip().upper(),
                    str(target_system).strip().upper(),
                    str(event_type).strip().upper(),
                    str(aggregate_type).strip(),
                    str(aggregate_id).strip(),
                    str(status).strip().upper() or "PENDING",
                    payload_json,
                    payload_sha256,
                    now,
                    now,
                    operator,
                ),
            )
        value = self.get_integration_message(message_id)
        value["idempotent_replay"] = False
        return value

    def get_integration_message(self, message_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM integration_outbox WHERE message_id = ?",
                (str(message_id),),
            ).fetchone()
        if row is None:
            raise KeyError("integration_message_not_found")
        return self._integration_message_row(row)

    def list_integration_messages(
        self,
        *,
        status: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM integration_outbox"
        parameters: list[Any] = []
        if status:
            query += " WHERE status = ?"
            parameters.append(str(status).strip().upper())
        query += " ORDER BY id LIMIT ?"
        parameters.append(max(int(limit), 1))
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._integration_message_row(row) for row in rows]

    def update_integration_message(
        self,
        message_id: str,
        *,
        status: str,
        operator: str,
        response: dict[str, Any] | None = None,
        error: str | None = None,
        increment_attempt: bool = False,
    ) -> dict[str, Any]:
        operator = str(operator).strip()
        if not operator:
            raise ValueError("operator_required")
        normalized_status = str(status).strip().upper()
        if not normalized_status:
            raise ValueError("integration_status_required")
        response_json = _json(response) if response is not None else None
        with self.transaction(immediate=True) as connection:
            row = connection.execute(
                "SELECT attempts FROM integration_outbox WHERE message_id = ?",
                (str(message_id),),
            ).fetchone()
            if row is None:
                raise KeyError("integration_message_not_found")
            attempts = int(row["attempts"] or 0) + (1 if increment_attempt else 0)
            connection.execute(
                """
                UPDATE integration_outbox
                SET status = ?, response_json = ?, attempts = ?, last_error = ?,
                    updated_at = ?, operator = ?
                WHERE message_id = ?
                """,
                (
                    normalized_status,
                    response_json,
                    attempts,
                    str(error) if error else None,
                    _utc_now(),
                    operator,
                    str(message_id),
                ),
            )
        return self.get_integration_message(message_id)

    def integration_outbox_summary(self) -> dict[str, Any]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) AS count FROM integration_outbox GROUP BY status"
            ).fetchall()
        counts = {str(row["status"]): int(row["count"]) for row in rows}
        return {
            "counts": counts,
            "pending": counts.get("PENDING", 0),
            "failed": counts.get("FAILED", 0),
            "not_configured": counts.get("NOT_CONFIGURED", 0),
        }

    @staticmethod
    def _integration_audit_row(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        details_json = str(value.pop("details_json"))
        details = json.loads(details_json)
        payload = {
            "event_id": value["event_id"],
            "sequence": int(value["sequence"]),
            "occurred_at": value["occurred_at"],
            "actor_id": value["actor_id"],
            "role": value["role"],
            "action": value["action"],
            "idempotency_key": value["idempotency_key"],
            "outcome": value["outcome"],
            "details": details,
            "previous_event_sha256": value["previous_event_sha256"],
        }
        expected = hashlib.sha256(_json(payload).encode("utf-8")).hexdigest()
        if expected != str(value["event_sha256"]):
            raise RuntimeError("integration_audit_hash_mismatch")
        value["details"] = details
        return value

    def add_integration_audit_event(
        self,
        *,
        actor_id: str,
        role: str,
        action: str,
        outcome: str,
        details: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        actor = str(actor_id).strip()
        if not actor:
            raise ValueError("actor_id_required")
        event_id = f"INT-AUDIT-{uuid4().hex}"
        occurred_at = _utc_now()
        details_value = dict(details or {})
        with self.transaction(immediate=True) as connection:
            previous = connection.execute(
                "SELECT event_sha256, sequence FROM integration_audit_events ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            sequence = int(previous["sequence"] if previous else 0) + 1
            previous_hash = str(previous["event_sha256"] if previous else "0" * 64)
            payload = {
                "event_id": event_id,
                "sequence": sequence,
                "occurred_at": occurred_at,
                "actor_id": actor,
                "role": str(role).strip().upper(),
                "action": str(action).strip().upper(),
                "idempotency_key": str(idempotency_key).strip() if idempotency_key else None,
                "outcome": str(outcome).strip().upper(),
                "details": details_value,
                "previous_event_sha256": previous_hash,
            }
            event_hash = hashlib.sha256(_json(payload).encode("utf-8")).hexdigest()
            connection.execute(
                """
                INSERT INTO integration_audit_events(
                    event_id, sequence, occurred_at, actor_id, role, action,
                    idempotency_key, outcome, details_json, event_sha256,
                    previous_event_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    sequence,
                    occurred_at,
                    actor,
                    payload["role"],
                    payload["action"],
                    payload["idempotency_key"],
                    payload["outcome"],
                    _json(details_value),
                    event_hash,
                    previous_hash,
                ),
            )
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM integration_audit_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
        return self._integration_audit_row(row)

    def list_integration_audit_events(self, *, limit: int = 500) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM integration_audit_events ORDER BY sequence",
            ).fetchall()
        values = []
        previous = "0" * 64
        for row in rows:
            value = self._integration_audit_row(row)
            if int(value["sequence"]) != len(values) + 1:
                raise RuntimeError("integration_audit_sequence_mismatch")
            if str(value["previous_event_sha256"]) != previous:
                raise RuntimeError("integration_audit_chain_mismatch")
            previous = str(value["event_sha256"])
            values.append(value)
        return values[: max(int(limit), 1)]

    def create_shadow_trial_manifest(
        self,
        manifest: dict[str, Any],
        *,
        operator: str,
    ) -> dict[str, Any]:
        operator = str(operator).strip()
        if not operator:
            raise ValueError("operator_required")
        value = dict(manifest)
        if str(value.get("status") or "").upper() not in {
            "DATASET_FROZEN",
            "BLOCKED_DATA_ACCESS",
        }:
            raise ValueError("trial_manifest_not_frozen")
        trial_id = f"TRIAL-{uuid4().hex}"
        return self._insert_shadow_trial_manifest_revision(
            trial_id,
            value,
            operator=operator,
            previous=None,
        )

    def _insert_shadow_trial_manifest_revision(
        self,
        trial_id: str,
        manifest: dict[str, Any],
        *,
        operator: str,
        previous: dict[str, Any] | None,
    ) -> dict[str, Any]:
        manifest_json = _json(dict(manifest))
        manifest_sha256 = hashlib.sha256(manifest_json.encode("utf-8")).hexdigest()
        with self.transaction(immediate=True) as connection:
            row = connection.execute(
                """
                SELECT COALESCE(MAX(revision_no), 0) AS revision_no
                FROM shadow_trial_manifest_revisions
                WHERE trial_id = ?
                """,
                (str(trial_id),),
            ).fetchone()
            revision_no = int(row["revision_no"] or 0) + 1
            if previous is not None and int(previous["revision_no"]) != revision_no - 1:
                raise ValueError("trial_manifest_revision_conflict")
            connection.execute(
                """
                INSERT INTO shadow_trial_manifest_revisions(
                    trial_id, revision_no, created_at, operator, status,
                    dataset_version, manifest_json, manifest_sha256,
                    previous_manifest_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(trial_id),
                    revision_no,
                    _utc_now(),
                    str(operator),
                    str(manifest.get("status") or ""),
                    str(manifest.get("dataset_version") or ""),
                    manifest_json,
                    manifest_sha256,
                    (str(previous["manifest_sha256"]) if previous is not None else None),
                ),
            )
        return self.get_shadow_trial_manifest_revision(trial_id, revision_no)

    def append_shadow_trial_manifest_revision(
        self,
        trial_id: str,
        manifest: dict[str, Any],
        *,
        operator: str,
    ) -> dict[str, Any]:
        previous = self.get_latest_shadow_trial_manifest(trial_id)
        return self._insert_shadow_trial_manifest_revision(
            trial_id,
            dict(manifest),
            operator=str(operator).strip(),
            previous=previous,
        )

    def get_shadow_trial_manifest_revision(
        self,
        trial_id: str,
        revision_no: int,
    ) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM shadow_trial_manifest_revisions
                WHERE trial_id = ? AND revision_no = ?
                """,
                (str(trial_id), int(revision_no)),
            ).fetchone()
        if row is None:
            raise KeyError("shadow_trial_manifest_not_found")
        value = dict(row)
        manifest_json = str(value.pop("manifest_json"))
        if hashlib.sha256(manifest_json.encode("utf-8")).hexdigest() != str(
            value["manifest_sha256"]
        ):
            raise RuntimeError("shadow_trial_manifest_hash_mismatch")
        value["manifest"] = json.loads(manifest_json)
        return value

    def get_latest_shadow_trial_manifest(self, trial_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT revision_no FROM shadow_trial_manifest_revisions
                WHERE trial_id = ?
                ORDER BY revision_no DESC
                LIMIT 1
                """,
                (str(trial_id),),
            ).fetchone()
        if row is None:
            raise KeyError("shadow_trial_manifest_not_found")
        return self.get_shadow_trial_manifest_revision(
            trial_id,
            int(row["revision_no"]),
        )

    def append_shadow_trial_event(
        self,
        trial_id: str,
        event: dict[str, Any],
        *,
        operator: str,
        manifest_revision: int,
    ) -> dict[str, Any]:
        operator = str(operator).strip()
        if not operator:
            raise ValueError("operator_required")
        manifest = self.get_shadow_trial_manifest_revision(
            trial_id,
            int(manifest_revision),
        )
        del manifest
        with self.transaction(immediate=True) as connection:
            duplicate = connection.execute(
                "SELECT * FROM shadow_trial_events WHERE event_id = ?",
                (str(event.get("event_id") or ""),),
            ).fetchone()
            if duplicate is not None:
                existing = self._shadow_trial_event_row(duplicate)
                if existing["event"] == dict(event):
                    return existing
                raise ValueError("duplicate_event_id")
            previous_row = connection.execute(
                """
                SELECT event_sha256, sequence
                FROM shadow_trial_events
                WHERE trial_id = ?
                ORDER BY sequence DESC
                LIMIT 1
                """,
                (str(trial_id),),
            ).fetchone()
            sequence = int(previous_row["sequence"] if previous_row else 0) + 1
            previous_sha256 = str(
                previous_row["event_sha256"] if previous_row else "0" * 64
            ).upper()
            value = dict(event)
            value["sequence"] = sequence
            value["previous_event_sha256"] = previous_sha256
            event_hash = str(value.pop("event_sha256", "") or "").upper()
            expected_hash = hashlib.sha256(_json(value).encode("utf-8")).hexdigest().upper()
            if event_hash and event_hash != expected_hash:
                raise ValueError("event_hash_mismatch")
            value["event_sha256"] = expected_hash
            event_json = _json(value)
            connection.execute(
                """
                INSERT INTO shadow_trial_events(
                    event_id, trial_id, manifest_revision, sequence,
                    batch_id, split, status, created_at, operator,
                    event_json, event_sha256, previous_event_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(value.get("event_id") or ""),
                    str(trial_id),
                    int(manifest_revision),
                    sequence,
                    str(value.get("batch_id") or ""),
                    str(value.get("split") or ""),
                    str(value.get("status") or ""),
                    _utc_now(),
                    operator,
                    event_json,
                    expected_hash,
                    previous_sha256,
                ),
            )
        return self.list_shadow_trial_events(trial_id)[-1]

    @staticmethod
    def _shadow_trial_event_row(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        event_json = str(value.pop("event_json"))
        event = json.loads(event_json)
        event_hash = str(value["event_sha256"]).upper()
        event_without_hash = dict(event)
        event_without_hash.pop("event_sha256", None)
        expected_hash = (
            hashlib.sha256(_json(event_without_hash).encode("utf-8")).hexdigest().upper()
        )
        if event_hash != expected_hash:
            raise RuntimeError("shadow_trial_event_hash_mismatch")
        if (
            str(event.get("previous_event_sha256") or "").upper()
            != str(value["previous_event_sha256"]).upper()
        ):
            raise RuntimeError("shadow_trial_event_previous_hash_mismatch")
        value["event"] = event
        return value

    def list_shadow_trial_events(self, trial_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM shadow_trial_events
                WHERE trial_id = ?
                ORDER BY sequence
                """,
                (str(trial_id),),
            ).fetchall()
        values: list[dict[str, Any]] = []
        previous = "0" * 64
        for row in rows:
            value = self._shadow_trial_event_row(row)
            if int(value["sequence"]) != len(values) + 1:
                raise RuntimeError("shadow_trial_event_sequence_mismatch")
            if str(value["previous_event_sha256"]).upper() != previous:
                raise RuntimeError("shadow_trial_event_chain_mismatch")
            previous = str(value["event_sha256"]).upper()
            values.append(value)
        return values

    def add_field_release_authorization(
        self,
        *,
        task_id: str,
        version_no: int,
        operator: str,
        evidence: dict[str, Any],
        assessment: dict[str, Any],
    ) -> dict[str, Any]:
        operator = str(operator).strip()
        if not operator:
            raise ValueError("operator_required")
        status = str(assessment.get("status") or "").strip().upper()
        if not status:
            raise ValueError("field_release_status_required")
        release_allowed = bool(assessment.get("release_allowed"))
        if release_allowed != (status == "SIGNED_RELEASE"):
            raise ValueError("field_release_status_inconsistent")
        evidence_json = _json(dict(evidence))
        assessment_json = _json(dict(assessment))
        evidence_sha256 = hashlib.sha256(evidence_json.encode("utf-8")).hexdigest()
        assessment_sha256 = hashlib.sha256(assessment_json.encode("utf-8")).hexdigest()
        authorization_id = f"FRA-{uuid4().hex}"
        submitted_at = _utc_now()
        with self.transaction(immediate=True) as connection:
            plan = connection.execute(
                """
                SELECT result_sha256
                FROM plan_versions
                WHERE task_id = ? AND version_no = ?
                """,
                (str(task_id), int(version_no)),
            ).fetchone()
            if plan is None:
                raise KeyError("plan_version_not_found")
            previous_row = connection.execute(
                """
                SELECT *
                FROM field_release_authorizations
                WHERE task_id = ? AND plan_version_no = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (str(task_id), int(version_no)),
            ).fetchone()
            previous = _field_release_row(previous_row) if previous_row is not None else None
            value = {
                "authorization_id": authorization_id,
                "task_id": str(task_id),
                "plan_version_no": int(version_no),
                "plan_result_sha256": str(plan["result_sha256"]),
                "submitted_at": submitted_at,
                "submitted_by": operator,
                "status": status,
                "release_allowed": release_allowed,
                "evidence_sha256": evidence_sha256,
                "assessment_sha256": assessment_sha256,
                "previous_authorization_sha256": (
                    str(previous["record_sha256"]) if previous is not None else None
                ),
            }
            record_sha256 = hashlib.sha256(
                _json(_field_release_record_payload(value)).encode("utf-8")
            ).hexdigest()
            connection.execute(
                """
                INSERT INTO field_release_authorizations(
                    authorization_id, task_id, plan_version_no,
                    plan_result_sha256, submitted_at, submitted_by,
                    status, release_allowed, evidence_json,
                    evidence_sha256, assessment_json, assessment_sha256,
                    previous_authorization_sha256, record_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    authorization_id,
                    str(task_id),
                    int(version_no),
                    str(plan["result_sha256"]),
                    submitted_at,
                    operator,
                    status,
                    int(release_allowed),
                    evidence_json,
                    evidence_sha256,
                    assessment_json,
                    assessment_sha256,
                    value["previous_authorization_sha256"],
                    record_sha256,
                ),
            )
            self._insert_audit(
                connection,
                task_id=str(task_id),
                plan_version_no=int(version_no),
                operator=operator,
                action="FIELD_RELEASE_ASSESSED",
                before_hash=value["previous_authorization_sha256"],
                after_hash=record_sha256,
                details={
                    "authorization_id": authorization_id,
                    "status": status,
                    "release_allowed": release_allowed,
                },
            )
        return self.get_field_release_authorization(authorization_id)

    def get_field_release_authorization(
        self,
        authorization_id: str,
    ) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM field_release_authorizations
                WHERE authorization_id = ?
                """,
                (str(authorization_id),),
            ).fetchone()
        if row is None:
            raise KeyError("field_release_authorization_not_found")
        return _field_release_row(row)

    def list_field_release_authorizations(
        self,
        task_id: str,
        version_no: int,
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM field_release_authorizations
                WHERE task_id = ? AND plan_version_no = ?
                ORDER BY id
                """,
                (str(task_id), int(version_no)),
            ).fetchall()
        values: list[dict[str, Any]] = []
        previous_sha256: str | None = None
        for row in rows:
            value = _field_release_row(row)
            if value["previous_authorization_sha256"] != previous_sha256:
                raise RuntimeError("field_release_hash_chain_mismatch")
            previous_sha256 = str(value["record_sha256"])
            values.append(value)
        return values

    def get_effective_field_release(
        self,
        task_id: str,
        version_no: int,
    ) -> dict[str, Any]:
        with self._connect() as connection:
            plan = connection.execute(
                """
                SELECT result_sha256 FROM plan_versions
                WHERE task_id = ? AND version_no = ?
                """,
                (str(task_id), int(version_no)),
            ).fetchone()
        if plan is None:
            raise KeyError("plan_version_not_found")
        values = self.list_field_release_authorizations(
            task_id,
            int(version_no),
        )
        if not values:
            return {
                "status": "AWAITING_FIELD_EVIDENCE",
                "release_allowed": False,
                "authorization_id": None,
                "authorization_sha256": None,
                "submitted_at": None,
                "submitted_by": None,
            }
        latest = values[-1]
        if str(latest["plan_result_sha256"]) != str(plan["result_sha256"]):
            raise RuntimeError("field_release_plan_hash_mismatch")
        return {
            "status": str(latest["status"]),
            "release_allowed": bool(latest["release_allowed"]),
            "authorization_id": str(latest["authorization_id"]),
            "authorization_sha256": str(latest["record_sha256"]),
            "submitted_at": str(latest["submitted_at"]),
            "submitted_by": str(latest["submitted_by"]),
        }

    def integrity_check(self) -> str:
        with self._connect() as connection:
            row = connection.execute("PRAGMA integrity_check").fetchone()
            if str(row[0]) != "ok":
                return str(row[0])
            snapshots = connection.execute(
                "SELECT 'cargo' AS kind, snapshot_id FROM cargo_snapshots UNION ALL SELECT 'vehicle', snapshot_id FROM vehicle_snapshots"
            ).fetchall()
            plans = connection.execute("SELECT task_id, version_no FROM plan_versions").fetchall()
        for item in snapshots:
            self.get_snapshot(str(item["kind"]), str(item["snapshot_id"]))
        for item in plans:
            self.get_plan_version(str(item["task_id"]), int(item["version_no"]))
        with self._connect() as connection:
            integration_ids = connection.execute(
                "SELECT message_id FROM integration_outbox ORDER BY id"
            ).fetchall()
        for item in integration_ids:
            self.get_integration_message(str(item["message_id"]))
        self.list_integration_audit_events()
        return "ok"

    def backup_to(self, destination: str | Path) -> dict[str, Any]:
        """Create and verify an atomic SQLite backup without copying live WAL files."""
        target = Path(destination)
        if target.resolve() == self.database_path.resolve():
            raise ValueError("backup_destination_must_differ")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        try:
            source = self._connect()
            sink = sqlite3.connect(temporary)
            try:
                source.backup(sink)
                row = sink.execute("PRAGMA integrity_check").fetchone()
                if row is None or str(row[0]) != "ok":
                    raise RuntimeError("backup_integrity_failed")
            finally:
                sink.close()
                source.close()
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        raw = target.read_bytes()
        return {
            "path": str(target),
            "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }

    def restore_from(self, backup_path: str | Path) -> None:
        """Restore a v2-v5 backup through a validated staging database."""
        source_path = Path(backup_path).resolve()
        if not source_path.is_file():
            raise FileNotFoundError("backup_not_found")
        if source_path == self.database_path.resolve():
            raise ValueError("restore_source_must_differ")
        source = sqlite3.connect(source_path)
        stage = self.database_path.with_name(
            f".{self.database_path.name}.{uuid4().hex}.restore-stage"
        )
        try:
            row = source.execute("PRAGMA integrity_check").fetchone()
            if row is None or str(row[0]) != "ok":
                raise RuntimeError("backup_integrity_failed")
            version_row = source.execute("SELECT MAX(version) FROM schema_version").fetchone()
            version = int(version_row[0]) if version_row and version_row[0] is not None else None
            if version not in _MIGRATABLE_SCHEMA_VERSIONS | {SCHEMA_VERSION}:
                raise RuntimeError(f"database_schema_incompatible:{version}:{SCHEMA_VERSION}")
            sink = sqlite3.connect(stage)
            try:
                source.backup(sink)
            finally:
                sink.close()
            # Migrate and integrity-check the staged copy before touching the
            # active database.  A failed migration therefore leaves production
            # untouched.
            staged_repository = ShadowRepository(stage, busy_timeout_ms=self.busy_timeout_ms)
            if staged_repository.integrity_check() != "ok":
                raise RuntimeError("restored_database_integrity_failed")
            staged_checkpoint = sqlite3.connect(stage)
            try:
                staged_checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                staged_checkpoint.close()
            current_backup = self.database_path.with_name(
                f"{self.database_path.name}.pre-restore.{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.{uuid4().hex}.bak"
            )
            self.backup_to(current_backup)
            current = self._connect()
            try:
                current.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                current.close()
            stage.replace(self.database_path)
            for suffix in ("-wal", "-shm"):
                Path(str(self.database_path) + suffix).unlink(missing_ok=True)
            self.last_restore_backup_path = current_backup
        finally:
            source.close()
            stage.unlink(missing_ok=True)
            for suffix in ("-wal", "-shm"):
                Path(str(stage) + suffix).unlink(missing_ok=True)
        self.migration_backup_path = None
        self.initialize()
        if self.integrity_check() != "ok":
            raise RuntimeError("restored_database_integrity_failed")
