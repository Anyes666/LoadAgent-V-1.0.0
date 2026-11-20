"""Append-only employee conversations, isolated from authoritative simulation data."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from uuid import uuid4


def _json(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _sha(value):
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


class ReplayConversationStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS replay_conversations (
                    id TEXT PRIMARY KEY, binding TEXT NOT NULL, created_at TEXT NOT NULL,
                    title TEXT NOT NULL, turn_count INTEGER NOT NULL DEFAULT 0, tail_sha TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS replay_conversation_turns (
                    conversation_id TEXT NOT NULL REFERENCES replay_conversations(id),
                    sequence INTEGER NOT NULL, payload TEXT NOT NULL, previous_sha TEXT NOT NULL,
                    sha256 TEXT NOT NULL, PRIMARY KEY(conversation_id, sequence)
                );
            """)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def list_conversations(self, binding: dict) -> list[dict]:
        with self._connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT id,created_at,title,turn_count FROM replay_conversations WHERE binding=? ORDER BY created_at DESC,id DESC",
                    (_json(binding),),
                )
            ]

    def create(self, binding: dict) -> str:
        identifier = uuid4().hex
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            db.execute(
                "INSERT INTO replay_conversations(id,binding,created_at,title) VALUES (?,?,?,?)",
                (identifier, _json(binding), now, "新对话"),
            )
        return identifier

    @staticmethod
    def _load(db, identifier, binding):
        session = db.execute(
            "SELECT * FROM replay_conversations WHERE id=?", (identifier,)
        ).fetchone()
        if session is None or session["binding"] != _json(binding):
            raise ValueError("conversation_binding_mismatch")
        rows = db.execute(
            "SELECT * FROM replay_conversation_turns WHERE conversation_id=? ORDER BY sequence",
            (identifier,),
        ).fetchall()
        previous = ""
        turns = []
        for sequence, row in enumerate(rows, 1):
            payload = json.loads(row["payload"])
            digest = _sha(
                {
                    "conversation_id": identifier,
                    "sequence": sequence,
                    "previous_sha": previous,
                    "payload": payload,
                }
            )
            if (
                row["sequence"] != sequence
                or row["previous_sha"] != previous
                or row["sha256"] != digest
            ):
                raise ValueError("conversation_integrity_mismatch")
            if (
                any(
                    payload.get("source_identity", {}).get(k) != v
                    for k, v in binding["source"].items()
                )
                or payload.get("scope") != binding["scope"]
            ):
                raise ValueError("conversation_turn_scope_mismatch")
            turns.append(payload)
            previous = digest
        if len(turns) != session["turn_count"] or previous != session["tail_sha"]:
            raise ValueError("conversation_tail_mismatch")
        return turns

    def load(self, identifier: str, binding: dict) -> list[dict]:
        with self._connect() as db:
            return self._load(db, identifier, binding)

    def append(
        self, identifier: str, binding: dict, response: dict, *, expected_count: int
    ) -> None:
        if (
            any(
                response.get("source_identity", {}).get(k) != v
                for k, v in binding["source"].items()
            )
            or response.get("scope") != binding["scope"]
        ):
            raise ValueError("conversation_turn_scope_mismatch")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            history = self._load(db, identifier, binding)
            if len(history) != expected_count:
                raise ValueError("conversation_changed_in_another_window")
            session = db.execute(
                "SELECT tail_sha FROM replay_conversations WHERE id=?", (identifier,)
            ).fetchone()
            sequence = len(history) + 1
            payload = {**response, "recorded_at": datetime.now(timezone.utc).isoformat()}
            previous = session["tail_sha"]
            digest = _sha(
                {
                    "conversation_id": identifier,
                    "sequence": sequence,
                    "previous_sha": previous,
                    "payload": payload,
                }
            )
            db.execute(
                "INSERT INTO replay_conversation_turns VALUES(?,?,?,?,?)",
                (identifier, sequence, _json(payload), previous, digest),
            )
            title = str(history[0]["question"] if history else response["question"])[:60]
            db.execute(
                "UPDATE replay_conversations SET turn_count=?,tail_sha=?,title=? WHERE id=?",
                (sequence, digest, title, identifier),
            )
