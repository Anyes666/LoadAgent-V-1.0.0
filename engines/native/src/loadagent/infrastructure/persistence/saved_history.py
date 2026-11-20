"""Explicitly retained history; runtime journals are never enrolled automatically."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import shutil
import sqlite3
import threading
import uuid

from .calendar_history import CalendarHistoryStore, CalendarHistoryRepository


class SavedHistory:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.path = self.root / "history.sqlite3"
        self.archives = self.root / "archives"
        self._lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        initialized = self.root / "history-store-initialized.json"
        if not self.path.exists():
            if initialized.exists():
                raise ValueError("已保存历史数据库丢失，禁止静默重建空库")
            CalendarHistoryStore(self.path).initialize_empty()
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS saved_history(
                kind TEXT NOT NULL CHECK(kind IN ('live','replay')), source_id TEXT NOT NULL,
                saved_at TEXT NOT NULL, metadata_json TEXT NOT NULL,
                PRIMARY KEY(kind,source_id))""")
        if not initialized.exists():
            initialized.write_text('{"schema":"loadagent-manual-history-v1"}\n', "utf-8")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def identity(value):
        if not re.fullmatch(r"(?:CAL|JOB)-[A-Za-z0-9_-]{1,100}", value):
            raise ValueError("运行编号无效")
        return value

    def catalog(self):
        with closing(self.connect()) as db:
            return [
                {"kind": k, "source_id": i, "saved_at": at, "metadata": json.loads(raw)}
                for k, i, at, raw in db.execute(
                    "SELECT * FROM saved_history ORDER BY saved_at DESC,source_id"
                )
            ]

    def get(self, kind, identity):
        self.identity(identity)
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT saved_at,metadata_json FROM saved_history WHERE kind=? AND source_id=?",
                (kind, identity),
            ).fetchone()
        if row is None:
            raise ValueError("尚未主动保存到历史")
        return {
            "kind": kind,
            "source_id": identity,
            "saved_at": row[0],
            "metadata": json.loads(row[1]),
        }

    def _record(self, db, kind, identity, metadata):
        db.execute(
            "INSERT INTO saved_history VALUES(?,?,?,?)",
            (
                kind,
                identity,
                datetime.now(timezone.utc).isoformat(),
                json.dumps(metadata, ensure_ascii=False),
            ),
        )

    def save_job(self, row, directory, expected_fingerprint):
        identity = self.identity(row["job_id"])
        if row["status"] != "REPLAY_READY":
            raise ValueError("推演完成并可回放后才能保存历史")
        directory = Path(directory).resolve()
        manifest_path = directory / "manifest.json"
        fingerprint = sha256(manifest_path.read_bytes()).hexdigest()
        if (
            not expected_fingerprint
            or fingerprint != expected_fingerprint
            or fingerprint != row["artifact_fingerprint"]
        ):
            raise ValueError("归档指纹已改变，未保存")
        manifest = json.loads(manifest_path.read_text("utf-8"))
        if manifest.get("job_id") != identity or manifest.get("run_id") != row["run_id"]:
            raise ValueError("归档与任务身份不一致")
        with self._lock:
            try:
                existing = self.get("replay", identity)
                if existing["metadata"]["artifact_fingerprint"] != fingerprint:
                    raise ValueError("同一历史编号已绑定其他归档")
                return existing
            except ValueError as exc:
                if str(exc) != "尚未主动保存到历史":
                    raise
            self.archives.mkdir(exist_ok=True)
            stage = self.archives / (".pending-" + uuid.uuid4().hex)
            target = self.archives / identity
            stage.mkdir()
            try:
                for name, digest in manifest["files"].items():
                    if Path(name).name != name or name in (".", ".."):
                        raise ValueError("归档文件路径不安全")
                    content = (directory / name).read_bytes()
                    if sha256(content).hexdigest() != digest:
                        raise ValueError("归档内容校验失败，未保存")
                    (stage / name).write_bytes(content)
                (stage / "manifest.json").write_bytes(manifest_path.read_bytes())
                if target.exists():
                    raise ValueError("存在未登记的同名历史文件，禁止覆盖")
                os.replace(stage, target)
                metadata = {
                    **row,
                    "saved_to_history": True,
                    "synthetic": bool(manifest.get("synthetic")),
                    "saved_archive": identity,
                }
                with closing(self.connect()) as db, db:
                    self._record(db, "replay", identity, metadata)
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
        return self.get("replay", identity)

    def job_directory(self, identity):
        self.get("replay", identity)
        directory = self.archives / self.identity(identity)
        if not (directory / "manifest.json").is_file():
            raise ValueError("已保存归档文件缺失")
        return directory

    def save_live(self, source, identity):
        self.identity(identity)
        with self._lock:
            try:
                return self.get("live", identity)
            except ValueError as exc:
                if str(exc) != "尚未主动保存到历史":
                    raise
            # Validate the native hash chain, then take a consistent SQL snapshot.
            CalendarHistoryRepository(source).load(identity)
            with closing(
                sqlite3.connect(Path(source).resolve().as_uri() + "?mode=ro", uri=True)
            ) as src:
                src.execute("BEGIN")
                cols = [
                    r[1]
                    for r in src.execute("PRAGMA table_info(history_runs)")
                    if r[1] != "registration_no"
                ]
                row = src.execute(
                    "SELECT " + ",".join(cols) + " FROM history_runs WHERE run_id=?", (identity,)
                ).fetchone()
                if row[cols.index("emission_state")] == "RUNNING":
                    raise ValueError("请先暂停运行，再保存当前完整观察前缀")
                dates = src.execute(
                    "SELECT * FROM history_dates WHERE run_id=?", (identity,)
                ).fetchall()
                observations = src.execute(
                    "SELECT * FROM history_observations WHERE run_id=? ORDER BY seq", (identity,)
                ).fetchall()
            metadata = {
                **json.loads(row[cols.index("metadata_json")]),
                "latest_seq": row[cols.index("latest_seq")],
                "emission_state": row[cols.index("emission_state")],
                "saved_to_history": True,
            }
            with closing(self.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "INSERT INTO history_runs("
                    + ",".join(cols)
                    + ") VALUES("
                    + ",".join("?" for _ in cols)
                    + ")",
                    row,
                )
                db.executemany("INSERT INTO history_dates VALUES(?,?)", dates)
                db.executemany(
                    "INSERT INTO history_observations VALUES(?,?,?,?,?,?,?,?)", observations
                )
                self._record(db, "live", identity, metadata)
        return self.get("live", identity)
