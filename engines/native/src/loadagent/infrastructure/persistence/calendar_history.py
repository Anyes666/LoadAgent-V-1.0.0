"""Local calendar run registry and append-only saved-observation deltas.

The store is deliberately separate from frozen S01 archives. Readers never create,
repair or recalculate history. Hash chains detect accidental inconsistency, not attacks.
"""

from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
from typing import Any

SCHEMA_VERSION = 1
CONTRACT = "loadagent-calendar-history-v1"
ENTITY_KINDS = ("orders", "vehicles", "tasks")
STREAM_KINDS = ("input_events", "operation_events")
RUN_ID = re.compile(r"CAL-[0-9a-f]{20}\Z")


class CalendarHistoryError(ValueError):
    """Missing, ambiguous or inconsistent saved facts must fail closed."""


def encoded(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def fingerprint(value: Any) -> str:
    return sha256(encoded(value).encode("utf-8")).hexdigest()


def default_history_path() -> Path:
    configured = os.environ.get("LOADAGENT_CALENDAR_HISTORY_DB")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parents[4] / ".loadagent/calendar-sender/history.sqlite3"


def validate_run_id(value: str) -> str:
    if not isinstance(value, str) or not RUN_ID.fullmatch(value):
        raise CalendarHistoryError("实时历史运行ID无效，未切换运行。")
    return value


def empty_facts() -> dict:
    return {"state": {}, **{k: {} for k in ENTITY_KINDS}, **{k: [] for k in STREAM_KINDS}}


def apply_delta(facts: dict, delta: dict) -> dict:
    if set(delta) != {"state", *ENTITY_KINDS, *STREAM_KINDS}:
        raise CalendarHistoryError("实时历史增量结构不完整。")
    facts["state"] = deepcopy(delta["state"])
    for kind in ENTITY_KINDS:
        if not isinstance(delta[kind], dict):
            raise CalendarHistoryError("实时历史实体增量无效。")
        for key, item in delta[kind].items():
            if not isinstance(item, dict) or item.get("id") != key:
                raise CalendarHistoryError("实时历史实体身份不一致。")
            facts[kind][key] = deepcopy(item)
    for kind in STREAM_KINDS:
        if not isinstance(delta[kind], list):
            raise CalendarHistoryError("实时历史事件增量无效。")
        for item in delta[kind]:
            if item.get("sequence") != len(facts[kind]) + 1:
                raise CalendarHistoryError("实时历史来源事件序号不连续。")
            facts[kind].append(deepcopy(item))
    return facts


@dataclass(frozen=True)
class SavedCalendarHistory:
    metadata: dict
    observations: tuple[dict, ...]


_SCHEMA = """
CREATE TABLE IF NOT EXISTS history_runs (
    registration_no INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL UNIQUE,
    request_hash TEXT UNIQUE,
    metadata_json TEXT NOT NULL,
    metadata_hash TEXT NOT NULL,
    latest_seq INTEGER NOT NULL DEFAULT 0,
    latest_at TEXT,
    emission_state TEXT NOT NULL DEFAULT 'REGISTERED'
);
CREATE TABLE IF NOT EXISTS history_dates (
    business_date TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES history_runs(run_id),
    PRIMARY KEY (business_date, run_id)
);
CREATE TABLE IF NOT EXISTS history_observations (
    run_id TEXT NOT NULL REFERENCES history_runs(run_id),
    seq INTEGER NOT NULL CHECK(seq > 0),
    observed_at TEXT NOT NULL,
    input_seq INTEGER NOT NULL,
    operation_revision INTEGER NOT NULL,
    delta_json TEXT NOT NULL,
    previous_hash TEXT NOT NULL,
    observation_hash TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
"""


class CalendarHistoryRepository:
    """Short read-only transaction, followed by validation outside the connection."""

    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()

    def _connect(self):
        if not self.path.is_file():
            raise CalendarHistoryError("实时历史数据库不存在，未创建或使用其他来源代替。")
        db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=5)
        db.execute("PRAGMA query_only=ON")
        if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            db.close()
            raise CalendarHistoryError("实时历史数据库版本不支持。")
        db.execute("BEGIN")
        return db

    @staticmethod
    def _metadata(row) -> dict:
        number, run_id, request_hash, raw, digest, latest, at, status = row
        data = json.loads(raw)
        if (
            fingerprint(data) != digest
            or data.get("run_id") != run_id
            or data.get("request_hash") != request_hash
        ):
            raise CalendarHistoryError("实时运行登记与保存指纹不一致。")
        validate_run_id(run_id)
        if data.get("contract_version") != CONTRACT or not data.get("business_dates"):
            raise CalendarHistoryError("实时运行登记契约不完整。")
        return {
            **data,
            "registration_no": number,
            "latest_seq": latest,
            "latest_at": at,
            "emission_state": status,
        }

    def catalog(self) -> list[dict]:
        try:
            with closing(self._connect()) as db:
                rows = db.execute(
                    "SELECT registration_no,run_id,request_hash,metadata_json,metadata_hash,"
                    "latest_seq,latest_at,emission_state FROM history_runs ORDER BY registration_no"
                ).fetchall()
                dates = db.execute(
                    "SELECT run_id,business_date FROM history_dates ORDER BY business_date"
                ).fetchall()
            result = [self._metadata(row) for row in rows]
            for meta in result:
                if meta["business_dates"] != [day for rid, day in dates if rid == meta["run_id"]]:
                    raise CalendarHistoryError("实时运行业务日期索引不一致。")
            return result
        except CalendarHistoryError:
            raise
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
            raise CalendarHistoryError("实时历史数据库不可读或登记损坏；未显示缓存。") from exc

    def load(self, run_id: str) -> SavedCalendarHistory:
        validate_run_id(run_id)
        try:
            with closing(self._connect()) as db:
                row = db.execute(
                    "SELECT registration_no,run_id,request_hash,metadata_json,metadata_hash,"
                    "latest_seq,latest_at,emission_state FROM history_runs WHERE run_id=?",
                    (run_id,),
                ).fetchone()
                rows = db.execute(
                    "SELECT seq,observed_at,input_seq,operation_revision,delta_json,"
                    "previous_hash,observation_hash FROM history_observations WHERE run_id=? ORDER BY seq",
                    (run_id,),
                ).fetchall()
            if row is None:
                raise CalendarHistoryError("指定实时历史运行不存在，未切换运行。")
            meta = self._metadata(row)
            if meta["coverage"] != "FULL_FROM_REGISTRATION":
                raise CalendarHistoryError("该运行缺少完整历史前缀，禁止从终态或重算结果倒填。")
            if not rows or meta["latest_seq"] != len(rows):
                raise CalendarHistoryError("实时历史观察点缺失或截断，已阻断回看。")
            previous, observations, facts = "", [], empty_facts()
            last_at = None
            for expected, row in enumerate(rows, 1):
                seq, at, source, revision, raw, before, digest = row
                delta = json.loads(raw)
                item = {
                    "run_id": run_id,
                    "seq": seq,
                    "observed_at": at,
                    "input_seq": source,
                    "operation_revision": revision,
                    "delta": delta,
                    "previous_hash": before,
                }
                if seq != expected or before != previous or fingerprint(item) != digest:
                    raise CalendarHistoryError("实时历史观察序号或哈希链不完整，已阻断回看。")
                instant = datetime.fromisoformat(at)
                if instant.tzinfo is None or last_at is not None and instant < last_at:
                    raise CalendarHistoryError("实时历史观察时钟回退，时间线有歧义，已阻断回看。")
                apply_delta(facts, delta)
                if (
                    len(facts["input_events"]) != source
                    or len(facts["operation_events"]) != revision
                ):
                    raise CalendarHistoryError("实时历史来源事件前缀与观察点不一致。")
                observations.append({**item, "hash": digest})
                previous, last_at = digest, instant
            if meta["latest_at"] != observations[-1]["observed_at"] or meta[
                "emission_state"
            ] != facts["state"].get("emission_state"):
                raise CalendarHistoryError("实时历史登记终点与观察事实不一致。")
            return SavedCalendarHistory(meta, tuple(observations))
        except CalendarHistoryError:
            raise
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
            raise CalendarHistoryError("实时历史事实不可读或损坏，已阻断回看。") from exc


class CalendarHistoryStore:
    """One service writer; independent connections permit serialized compute threads."""

    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self._lock = threading.RLock()
        self._last: dict[str, tuple[int, dict]] = {}

    def _connect(self, *, initialize=False):
        if not initialize and not self.path.is_file():
            raise CalendarHistoryError("历史保存库丢失，运行已停止，禁止静默重建前缀。")
        if initialize:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if initialize:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                db.close()
                raise CalendarHistoryError("实时历史数据库版本不支持，未覆盖。")
            db.executescript(_SCHEMA)
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        return db

    def initialize_empty(self):
        """Explicit first-run setup only; never repair or replace an existing database."""
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with self.path.open("xb"):
                    pass
            except FileExistsError as exc:
                raise CalendarHistoryError("历史库已存在，禁止按空库覆盖。") from exc
            with closing(self._connect(initialize=True)) as db, db:
                pass

    def register(self, metadata: dict) -> dict:
        validate_run_id(metadata["run_id"])
        with self._lock:
            try:
                with closing(self._connect(initialize=True)) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    row = db.execute(
                        "SELECT metadata_json FROM history_runs WHERE run_id=?",
                        (metadata["run_id"],),
                    ).fetchone()
                    request_hash = metadata.get("request_hash")
                    if request_hash:
                        other = db.execute(
                            "SELECT run_id FROM history_runs WHERE request_hash=?", (request_hash,)
                        ).fetchone()
                        if other and other[0] != metadata["run_id"]:
                            raise CalendarHistoryError("同一创建请求不能绑定其他运行。")
                    if row:
                        saved = json.loads(row[0])
                        for key in (
                            "plan_fingerprint",
                            "parameters_fingerprint",
                            "request_hash",
                            "version_label",
                        ):
                            if saved.get(key) != metadata.get(key):
                                raise CalendarHistoryError(
                                    "运行创建请求与原计划或参数冲突，未覆盖。"
                                )
                    else:
                        db.execute(
                            "INSERT INTO history_runs(run_id,request_hash,metadata_json,metadata_hash) VALUES(?,?,?,?)",
                            (
                                metadata["run_id"],
                                request_hash,
                                encoded(metadata),
                                fingerprint(metadata),
                            ),
                        )
                        db.executemany(
                            "INSERT INTO history_dates(business_date,run_id) VALUES(?,?)",
                            [(d, metadata["run_id"]) for d in metadata["business_dates"]],
                        )
                return next(
                    m
                    for m in CalendarHistoryRepository(self.path).catalog()
                    if m["run_id"] == metadata["run_id"]
                )
            except CalendarHistoryError:
                raise
            except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
                raise CalendarHistoryError("实时运行登记失败，未创建可发送运行。") from exc

    def append(
        self,
        run_id: str,
        facts: dict,
        observed_at: str,
        input_seq: int,
        revision: int,
        *,
        force_observation=False,
    ) -> int:
        with self._lock:
            try:
                # Resolve and validate the previous committed prefix before opening a write transaction.
                catalog = {m["run_id"]: m for m in CalendarHistoryRepository(self.path).catalog()}
                meta = catalog.get(run_id)
                if not meta or meta["coverage"] != "FULL_FROM_REGISTRATION":
                    raise CalendarHistoryError("实时运行缺少完整历史登记，禁止保存伪前缀。")
                seq = meta["latest_seq"]
                cached = self._last.get(run_id)
                if cached is not None and cached[0] == seq:
                    before = cached[1]
                elif seq:
                    saved = CalendarHistoryRepository(self.path).load(run_id)
                    before = empty_facts()
                    for item in saved.observations:
                        apply_delta(before, item["delta"])
                else:
                    before = empty_facts()
                # Own the mutable state; old entities/events are inspected only.
                # Changed values below are copied into an independent delta.
                facts = {**facts, "state": deepcopy(facts["state"])}
                instant = datetime.fromisoformat(observed_at)
                if instant.tzinfo is None:
                    raise CalendarHistoryError("历史观察时间缺少时区。")
                if (
                    before["state"].get("clock_discontinuity")
                    or meta["latest_at"]
                    and instant < datetime.fromisoformat(meta["latest_at"])
                ):
                    # Keep original timestamps and scheduler semantics, but mark the timeline unsafe.
                    # Readers refuse this run instead of inventing a corrected clock or future facts.
                    facts["state"]["clock_discontinuity"] = True
                if facts == before and (not force_observation or meta["latest_at"] == observed_at):
                    return seq
                delta = {"state": deepcopy(facts["state"])}
                for kind in ENTITY_KINDS:
                    if set(before[kind]) - set(facts[kind]):
                        raise CalendarHistoryError("历史事实实体不能在后续观察中消失。")
                    delta[kind] = {
                        key: deepcopy(value)
                        for key, value in facts[kind].items()
                        if before[kind].get(key) != value
                    }
                for kind in STREAM_KINDS:
                    prefix = before[kind]
                    if facts[kind][: len(prefix)] != prefix:
                        raise CalendarHistoryError("已保存来源事件前缀不能改写。")
                    delta[kind] = deepcopy(facts[kind][len(prefix) :])
                with closing(self._connect()) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    head = db.execute(
                        "SELECT latest_seq FROM history_runs WHERE run_id=?", (run_id,)
                    ).fetchone()[0]
                    if head != seq:
                        raise CalendarHistoryError("实时历史写入版本冲突。")
                    last = db.execute(
                        "SELECT observation_hash FROM history_observations WHERE run_id=? AND seq=?",
                        (run_id, seq),
                    ).fetchone()
                    item = {
                        "run_id": run_id,
                        "seq": seq + 1,
                        "observed_at": observed_at,
                        "input_seq": input_seq,
                        "operation_revision": revision,
                        "delta": delta,
                        "previous_hash": last[0] if last else "",
                    }
                    # Validate source prefixes before committing either facts or the registry head.
                    # The committed cache owns its nested values. Copy its
                    # containers, not the entire ever-growing event prefix.
                    # apply_delta replaces/copies every changed value; a failed
                    # validation or transaction cannot mutate the old cache.
                    candidate = {
                        "state": before["state"],
                        **{kind: dict(before[kind]) for kind in ENTITY_KINDS},
                        **{kind: list(before[kind]) for kind in STREAM_KINDS},
                    }
                    candidate = apply_delta(candidate, delta)
                    if (
                        len(candidate["input_events"]) != input_seq
                        or len(candidate["operation_events"]) != revision
                    ):
                        raise CalendarHistoryError("观察点来源序号不完整。")
                    db.execute(
                        "INSERT INTO history_observations VALUES(?,?,?,?,?,?,?,?)",
                        (
                            run_id,
                            seq + 1,
                            observed_at,
                            input_seq,
                            revision,
                            encoded(delta),
                            item["previous_hash"],
                            fingerprint(item),
                        ),
                    )
                    db.execute(
                        "UPDATE history_runs SET latest_seq=?,latest_at=?,emission_state=? WHERE run_id=?",
                        (seq + 1, observed_at, facts["state"]["emission_state"], run_id),
                    )
                # Publish the independently owned candidate only after commit.
                self._last[run_id] = (seq + 1, candidate)
                return seq + 1
            except CalendarHistoryError:
                raise
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
                raise CalendarHistoryError(
                    "实时历史事实保存失败，已停止发射，未补造历史。"
                ) from exc
