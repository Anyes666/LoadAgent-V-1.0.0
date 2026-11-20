"""Durable candidate job registry and one atomic compute lease. No solver imports."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import uuid

STATES = {"READY", "COMPUTING", "FINALIZING", "REPLAY_READY", "FAILED", "CANCELLED", "INTERRUPTED"}
TERMINAL = {"REPLAY_READY", "FAILED", "CANCELLED", "INTERRUPTED"}


class JobConflict(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


class JobStore:
    def __init__(self, root):
        self.saved_history = None
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "jobs.sqlite3"
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS jobs(
                job_id TEXT PRIMARY KEY, run_id TEXT NOT NULL UNIQUE, business_date TEXT NOT NULL,
                version_label TEXT NOT NULL, mode TEXT NOT NULL, input_origin TEXT NOT NULL,
                request_key TEXT NOT NULL UNIQUE, input_path TEXT NOT NULL, plan_fingerprint TEXT NOT NULL,
                parameters_fingerprint TEXT NOT NULL, code_fingerprint TEXT NOT NULL, seed INTEGER,
                input_start TEXT NOT NULL, input_end TEXT NOT NULL, observation_start TEXT NOT NULL,
                observation_end TEXT NOT NULL, status TEXT NOT NULL, cancel_requested INTEGER NOT NULL DEFAULT 0,
                owner_token TEXT, last_observation_seq INTEGER NOT NULL DEFAULT 0, progress REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, error_code TEXT, error_reason TEXT,
                artifact_relative_path TEXT, artifact_fingerprint TEXT);
            CREATE TABLE IF NOT EXISTS compute_lease(
                slot INTEGER PRIMARY KEY CHECK(slot=1), mode TEXT NOT NULL, holder TEXT NOT NULL,
                owner_token TEXT NOT NULL, detail TEXT NOT NULL, updated_at TEXT NOT NULL);
            PRAGMA user_version=1;
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=10000")
        return db

    @contextmanager
    def transaction(self):
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def catalog(self):
        with self.connect() as db:
            return [
                dict(r) for r in db.execute("SELECT * FROM jobs ORDER BY created_at DESC,job_id")
            ]

    def get(self, job_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if row is None:
            if self.saved_history is not None:
                return self.saved_history.get("replay", job_id)["metadata"]
            raise ValueError("任务不存在")
        return dict(row)

    def lease(self):
        with self.connect() as db:
            row = db.execute("SELECT * FROM compute_lease WHERE slot=1").fetchone()
        return None if row is None else {**dict(row), "detail": json.loads(row["detail"])}

    def create(self, metadata, *, input_path, request_key):
        if not isinstance(request_key, str) or not 1 <= len(request_key) <= 150:
            raise ValueError("请求键为空或过长")
        with self.transaction() as db:
            row = db.execute("SELECT * FROM jobs WHERE request_key=?", (request_key,)).fetchone()
            if row:
                for key in (
                    "plan_fingerprint",
                    "parameters_fingerprint",
                    "observation_start",
                    "observation_end",
                    "input_origin",
                ):
                    if row[key] != metadata[key]:
                        raise JobConflict("同一请求键已绑定其他输入/参数/区间")
                return dict(row), False
            identity = uuid.uuid4().hex
            fields = {
                **metadata,
                "job_id": "JOB-" + identity[:20],
                "run_id": "CAL-" + identity[:20],
                "mode": "PRECOMPUTE",
                "request_key": request_key,
                "input_path": str(input_path),
                "status": "READY",
                "created_at": now(),
                "updated_at": now(),
            }
            columns = list(fields)
            db.execute(
                "INSERT INTO jobs("
                + ",".join(columns)
                + ") VALUES("
                + ",".join("?" for _ in columns)
                + ")",
                [fields[k] for k in columns],
            )
            return dict(
                db.execute("SELECT * FROM jobs WHERE job_id=?", (fields["job_id"],)).fetchone()
            ), True

    def claim(self, job_id, detail):
        token = uuid.uuid4().hex
        with self.transaction() as db:
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None or row["status"] != "READY" or row["cancel_requested"]:
                raise JobConflict("任务已被领取、终止或取消，不自动续算")
            if db.execute("SELECT 1 FROM compute_lease").fetchone():
                raise JobConflict("当前有实时或推演计算占用唯一计算槽，可继续查看已完成回放")
            db.execute(
                "INSERT INTO compute_lease VALUES(1,'PRECOMPUTE',?,?,?,?)",
                (job_id, token, json.dumps(detail), now()),
            )
            db.execute(
                "UPDATE jobs SET status='COMPUTING',owner_token=?,updated_at=? WHERE job_id=?",
                (token, now(), job_id),
            )
        return token

    def claim_realtime(self, run_id, detail):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM compute_lease WHERE slot=1").fetchone()
            if row:
                if row["mode"] == "REALTIME" and row["holder"] == run_id:
                    return row["owner_token"]
                raise JobConflict("实时/推演已有计算占用唯一计算槽，未开启本次发射")
            token = uuid.uuid4().hex
            db.execute(
                "INSERT INTO compute_lease VALUES(1,'REALTIME',?,?,?,?)",
                (run_id, token, json.dumps(detail), now()),
            )
            return token

    def _owned(self, db, job_id, token):
        row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        lease = db.execute(
            "SELECT * FROM compute_lease WHERE slot=1 AND holder=? AND owner_token=?",
            (job_id, token),
        ).fetchone()
        if row is None or row["owner_token"] != token or row["status"] in TERMINAL or lease is None:
            raise JobConflict("任务所有权已失效，禁止旧worker发布")
        return row

    def attach_worker(self, job_id, token, worker):
        with self.transaction() as db:
            self._owned(db, job_id, token)
            detail = json.loads(
                db.execute("SELECT detail FROM compute_lease WHERE slot=1").fetchone()[0]
            )
            detail["worker"] = worker
            db.execute(
                "UPDATE compute_lease SET detail=?,updated_at=? WHERE slot=1",
                (json.dumps(detail), now()),
            )

    def progress(self, job_id, token, seq, progress):
        with self.transaction() as db:
            self._owned(db, job_id, token)
            db.execute(
                "UPDATE jobs SET last_observation_seq=?,progress=?,updated_at=? WHERE job_id=?",
                (seq, min(1, max(0, progress)), now(), job_id),
            )

    def begin_finalizing(self, job_id, token):
        with self.transaction() as db:
            row = self._owned(db, job_id, token)
            if row["status"] != "COMPUTING" or row["cancel_requested"]:
                raise JobConflict("取消或状态不符，未进入归档")
            db.execute(
                "UPDATE jobs SET status='FINALIZING',updated_at=? WHERE job_id=?", (now(), job_id)
            )

    def publish(self, job_id, token, relative_path, fingerprint):
        with self.transaction() as db:
            row = self._owned(db, job_id, token)
            if row["status"] != "FINALIZING" or row["cancel_requested"]:
                raise JobConflict("取消/旧worker不能发布可回放结果")
            db.execute(
                "UPDATE jobs SET status='REPLAY_READY',progress=1,artifact_relative_path=?,artifact_fingerprint=?,updated_at=? WHERE job_id=?",
                (relative_path, fingerprint, now(), job_id),
            )
            db.execute("DELETE FROM compute_lease WHERE slot=1 AND owner_token=?", (token,))

    def request_cancel(self, job_id):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None or row["status"] in TERMINAL:
                raise JobConflict("任务已结束或不存在，未取消")
            status = "CANCELLED" if row["status"] == "READY" else row["status"]
            db.execute(
                "UPDATE jobs SET cancel_requested=1,status=?,updated_at=? WHERE job_id=?",
                (status, now(), job_id),
            )

    def finish(self, job_id, token, status, code, reason):
        if status not in {"FAILED", "CANCELLED", "INTERRUPTED"}:
            raise ValueError("无效终止状态")
        with self.transaction() as db:
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None or row["owner_token"] != token or row["status"] in TERMINAL:
                return False
            db.execute(
                "UPDATE jobs SET status=?,error_code=?,error_reason=?,updated_at=? WHERE job_id=?",
                (status, code, str(reason), now(), job_id),
            )
            db.execute(
                "DELETE FROM compute_lease WHERE holder=? AND owner_token=?", (job_id, token)
            )
            return True

    def release_realtime(self, run_id):
        with self.transaction() as db:
            db.execute("DELETE FROM compute_lease WHERE mode='REALTIME' AND holder=?", (run_id,))

    def reconcile(self):
        """Called after matching candidate worker processes have been stopped. Never auto-resume."""
        with self.transaction() as db:
            db.execute(
                "UPDATE jobs SET status='INTERRUPTED',error_code='OWNER_INTERRUPTED',error_reason='候选后台重启，旧任务不自动续算；可用原输入新建版本',updated_at=? WHERE status IN ('COMPUTING','FINALIZING')",
                (now(),),
            )
            db.execute("DELETE FROM compute_lease")
