"""Read-only adapter for two explicitly configured, completed S01 archives.

This schema is deliberately separate from the live calendar and production solver.
Paths come from an operator-controlled local index, never from browser parameters.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from typing import Any


class HistoryArchiveError(ValueError):
    """An unavailable or inconsistent archive must not be replaced by stale data."""


@dataclass(frozen=True)
class SavedS01Run:
    run_id: str
    label: str
    business_dates: tuple[str, ...]
    config: dict[str, Any]
    summary: dict[str, Any]
    orders: list[dict[str, Any]]
    vehicles: list[dict[str, Any]]
    tasks: list[dict[str, Any]]
    events: list[dict[str, Any]]
    checkpoints: list[dict[str, Any]]
    fingerprint: str


STRATEGIES = {
    "baseline_path": ("FIFO基线", "S01_FIFO_CAPACITY_V1"),
    "second_path": ("最早单锚定＋大占用填补", "S01_OLDEST_ANCHORED_DOMINANT_FILL_V1"),
}


def default_index_path() -> Path:
    configured = os.environ.get("LOADAGENT_S01_HISTORY_INDEX")
    if configured:
        return Path(configured).expanduser().resolve()
    root = Path(__file__).resolve().parents[4]
    return root.parent / "企业数据" / "S01同条件策略对照_20260930" / "对照运行索引.json"


class S01HistoryRepository:
    def __init__(self, index_path: str | Path):
        self.index_path = Path(index_path).resolve()

    def load_runs(self) -> tuple[SavedS01Run, SavedS01Run]:
        """No process-global cache: an unavailable/changed archive fails closed."""
        try:
            index = json.loads(self.index_path.read_text(encoding="utf-8"))
            paths = [Path(index[k]).resolve() for k in STRATEGIES]
            if len(set(paths)) != 2:
                raise HistoryArchiveError("两个运行版本不能指向同一份档案。")
            runs = tuple(self._read(path, *STRATEGIES[key]) for key, path in zip(STRATEGIES, paths))
            if runs[0].run_id == runs[1].run_id:
                raise HistoryArchiveError("两个运行版本的运行ID重复。")
            if index.get("second_run_id", runs[1].run_id) != runs[1].run_id:
                raise HistoryArchiveError("第二策略运行ID与配置索引不一致。")
            if index.get("baseline_run_id", runs[0].run_id) != runs[0].run_id:
                raise HistoryArchiveError("FIFO运行ID与配置索引不一致。")
            return runs
        except HistoryArchiveError:
            raise
        except (OSError, KeyError, TypeError, ValueError, sqlite3.Error) as exc:
            raise HistoryArchiveError(
                "S01本地档案不可用或结构不完整；未切换到其他历史数据。"
            ) from exc

    @staticmethod
    def _read(folder: Path, label: str, strategy: str) -> SavedS01Run:
        path = folder / "运行档案.sqlite"
        digest = sha256(path.read_bytes()).hexdigest()
        manifest = json.loads((folder / "交付哈希.json").read_text(encoding="utf-8"))
        entries = [e for e in manifest if e.get("file") == path.name]
        if len(entries) != 1 or entries[0]["sha256"] != digest:
            raise HistoryArchiveError(f"{label}档案哈希与保存的交付记录不一致。")
        # Connection context managers do not close SQLite connections; closing() does.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise HistoryArchiveError(f"{label}数据库完整性检查失败。")
            if db.execute("PRAGMA foreign_key_check").fetchall():
                raise HistoryArchiveError(f"{label}数据库关联检查失败。")
            header = db.execute(
                "SELECT run_id,status,config_json,summary_json FROM runs"
            ).fetchall()
            if (
                len(header) != 1
                or header[0][0] != folder.name
                or header[0][1] != "COMPLETED_WITH_RECORDED_OUTCOMES"
            ):
                raise HistoryArchiveError(f"{label}不是指定的已完成运行档案。")
            run_id, _, config_json, summary_json = header[0]
            config, summary = json.loads(config_json), json.loads(summary_json)
            required = {
                "inputs",
                "clock",
                "fleet",
                "operation",
                "technical_policy",
                "economics",
                "outputs",
                "simulation_allowed",
                "physical_execution_allowed",
                "deployment_allowed",
                "is_runtime_import_config",
                "approvals",
            }
            if (
                not isinstance(config, dict)
                or not isinstance(summary, dict)
                or not required <= config.keys()
            ):
                raise HistoryArchiveError(f"{label}运行参数结构不完整。")
            for section, keys in {
                "clock": {"start", "stop"},
                "fleet": {"count", "payload_kg", "volume_m3"},
                "operation": {"workcells"},
                "technical_policy": {"utilization_threshold", "max_wait_hours"},
            }.items():
                if not isinstance(config[section], dict) or not keys <= config[section].keys():
                    raise HistoryArchiveError(f"{label}共同条件结构不完整。")
            entities = {}
            for table, key in (
                ("orders", "order_id"),
                ("vehicles", "vehicle_id"),
                ("tasks", "task_id"),
            ):
                entities[table] = [
                    json.loads(row[0])
                    for row in db.execute(
                        f"SELECT details_json FROM {table} WHERE run_id=? ORDER BY {key}", (run_id,)
                    )
                ]
                if not all(isinstance(row, dict) for row in entities[table]):
                    raise HistoryArchiveError(f"{label}实体记录结构不完整。")
                ids = [row[key] for row in entities[table]]
                if len(ids) != len(set(ids)):
                    raise HistoryArchiveError(f"{label}实体ID重复。")
            dates = tuple(
                row[0]
                for row in db.execute(
                    "SELECT DISTINCT business_date FROM orders WHERE run_id=? ORDER BY business_date",
                    (run_id,),
                )
            )
            events = [
                {
                    "seq": r[0],
                    "at": r[1],
                    "kind": r[2],
                    "entity_id": r[3],
                    "payload": json.loads(r[4]),
                }
                for r in db.execute(
                    "SELECT seq,business_at,kind,entity_id,payload_json FROM events WHERE run_id=? ORDER BY seq",
                    (run_id,),
                )
            ]
            checkpoints = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT details_json FROM checkpoints WHERE run_id=? ORDER BY ordinal",
                    (run_id,),
                )
            ]
            audit = db.execute(
                "SELECT count(*),coalesce(min(passed),0) FROM audit_checks WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if not audit[0] or audit[1] != 1:
                raise HistoryArchiveError(f"{label}没有完整通过的保存审计。")
        if (
            summary.get("strategy") != strategy
            or not events
            or events[0]["payload"].get("strategy") != strategy
        ):
            raise HistoryArchiveError(f"{label}策略身份不一致。")
        if config.get("physical_execution_allowed") or config.get("deployment_allowed"):
            raise HistoryArchiveError("这个历史入口只允许已批准的本地仿真档案。")
        if summary.get("orders") != len(entities["orders"]) or summary.get("candidates") != sum(
            r["candidate"] for r in entities["orders"]
        ):
            raise HistoryArchiveError(f"{label}保存摘要与订单分母不一致。")
        if digest != sha256(path.read_bytes()).hexdigest():
            raise HistoryArchiveError(f"{label}读取期间档案发生变化。")
        return SavedS01Run(
            run_id,
            label,
            dates,
            config,
            summary,
            entities["orders"],
            entities["vehicles"],
            entities["tasks"],
            events,
            checkpoints,
            digest,
        )
