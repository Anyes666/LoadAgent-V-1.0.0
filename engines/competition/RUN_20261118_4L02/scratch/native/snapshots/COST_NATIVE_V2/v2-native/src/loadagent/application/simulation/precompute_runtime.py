"""Candidate-owned subprocess tasks independent of browser sessions."""

from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid

import psutil
from src.loadagent.infrastructure.persistence.precompute_jobs import JobStore, JobConflict
from src.loadagent.exports.precompute_archive import write


def process_record(pid):
    p = psutil.Process(pid)
    return {"pid": pid, "create_time": p.create_time(), "command": p.cmdline()}


def matches(record):
    try:
        return process_record(record["pid"]) == record
    except (psutil.Error, KeyError):
        return False


def stop_verified(record):
    if not matches(record):
        return
    try:
        p = psutil.Process(record["pid"])
        # Only verified Windows redirector descendants with the identical argument
        # vector belong to this command. Never kill arbitrary descendants/port owners.
        for child in reversed(p.children(recursive=True)):
            try:
                child_record = process_record(child.pid)
                if child_record["command"][1:] == record["command"][1:]:
                    stop_verified(child_record)
            except psutil.Error:
                pass
        if not matches(record):
            return
        p.terminate()
        try:
            p.wait(8)
        except psutil.TimeoutExpired:
            if matches(record):
                p.kill()
                p.wait(5)
    except psutil.NoSuchProcess:
        # Worker exit may race any operation after the identity check.
        return


class CandidateTasks:
    def __init__(self, candidate_root, *, code_root=None):
        self.root = Path(candidate_root).resolve()
        self.code = Path(code_root).resolve() if code_root is not None else self.root / "code"
        if (
            Path(__file__).resolve()
            != self.code / "src/loadagent/application/simulation/precompute_runtime.py"
        ):
            raise ValueError("candidate_root_identity_invalid")
        self.store = JobStore(self.root / "state/precompute")
        self.backend = process_record(os.getpid())
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._children = {}
        self._thread = None
        self.calendar_manager = None

    def start(self):
        lease = self.store.lease()
        if lease and lease["mode"] == "PRECOMPUTE":
            detail = lease["detail"]
            if matches(detail.get("backend", {})) and detail["backend"] != self.backend:
                raise JobConflict("另一个已确认候选后台仍持有任务，禁止双owner")
            worker = detail.get("worker")
            if worker and matches(worker):
                expected = str(self.code / "scripts/run_precompute_worker.py")
                if expected not in worker["command"]:
                    raise JobConflict("无法核对旧worker命令，未终止任何未知进程")
                self.store.request_cancel(lease["holder"])
                stop_verified(worker)
        self.store.reconcile()
        self._thread = threading.Thread(
            target=self._watch, name="candidate-task-watch", daemon=True
        )
        self._thread.start()

    def submit(
        self, raw, *, start, end, request_key, version_label="", input_origin="import", seed=None
    ):
        from src.loadagent.application.simulation.precompute_driver import validate_support
        from src.loadagent.application.realtime.calendar_history_facts import (
            runtime_parameters,
            producer_fingerprint,
        )
        from src.loadagent.application.dispatch.contracts import load_lane_fixture
        from src.loadagent.application.simulation.precompute_driver import input_identity
        from src.loadagent.infrastructure.persistence.calendar_history import fingerprint

        if input_origin not in {"import", "generate"}:
            raise ValueError("不支持的输入来源")
        if not isinstance(version_label, str) or len(version_label.strip()) > 80:
            raise ValueError("版本名称须不超过80字符")
        plan, summary = validate_support(raw, start, end)
        enterprise = plan.get("contract_version") == "loadagent-enterprise-simulation-plan-v1"
        if enterprise:
            from .enterprise_simulation import validate, PROFILE

            validate(plan, start, end, verify_source=True)
        directory = self.root / "state/precompute/inputs"
        directory.mkdir(exist_ok=True)
        input_path = directory / (uuid.uuid4().hex + ".json")
        write(
            input_path,
            {
                "plan": plan,
                "start": summary["observation_start"],
                "end": summary["observation_end"],
            },
        )
        metadata = {
            "business_date": summary["observation_start"][:10],
            "version_label": version_label.strip() or "计划推演",
            "input_origin": input_origin,
            "plan_fingerprint": input_identity(plan),
            "parameters_fingerprint": fingerprint(
                PROFILE if enterprise else runtime_parameters(plan, load_lane_fixture())
            ),
            "code_fingerprint": producer_fingerprint(),
            "seed": seed,
            **{
                k: summary[k]
                for k in ("input_start", "input_end", "observation_start", "observation_end")
            },
        }
        row, _created = self.store.create(metadata, input_path=input_path, request_key=request_key)
        return row

    def saved_input(self, job_id):
        """Read the originally saved input; never regenerate, compute or mutate a job."""
        from src.loadagent.application.simulation.precompute_driver import input_identity

        row = self.store.get(job_id)
        if row.get("saved_to_history"):
            directory = self.replay_directory(job_id)
            path = directory / "input-plan.json"
            manifest = json.loads((directory / "manifest.json").read_text("utf-8"))
            content = path.read_bytes()
            if sha256(content).hexdigest() != manifest["files"]["input-plan.json"]:
                raise ValueError("已保存历史输入已损坏")
            request = {
                "plan": json.loads(content),
                "start": row["observation_start"],
                "end": row["observation_end"],
            }
        else:
            path = Path(row["input_path"]).resolve()
            if path.parent != self.store.root / "inputs":
                raise ValueError("历史输入不在候选输入目录，未读取")
            if path.stat().st_size > 4 * 1024 * 1024:
                raise ValueError("历史输入超过4MiB，未读取")
            request = json.loads(path.read_text("utf-8"))
        if input_identity(request["plan"]) != row["plan_fingerprint"]:
            raise ValueError("历史输入身份与保存登记不匹配，未使用")
        if (request["start"], request["end"]) != (row["observation_start"], row["observation_end"]):
            raise ValueError("历史输入观察区间与保存登记不匹配，未使用")
        if request["plan"].get("contract_version") == "loadagent-enterprise-simulation-plan-v1":
            from .enterprise_simulation import validate

            _, summary = validate(request["plan"], request["start"], request["end"])
            return {
                **request,
                "summary": summary,
                "restored_from_job": job_id,
                "input_origin": row["input_origin"],
                "seed": row["seed"],
                "name": row["version_label"][:73] + "-重新核对",
                "enterprise_simulation": True,
                "warnings": ["已恢复原整批仿真输入与模拟参数；新计算使用独立版本，旧记录保留。"],
            }
        events = request["plan"]["events"]
        orders = [event for event in events if event["kind"] == "ORDER_ARRIVAL"]
        summary = {
            "orders": len(orders),
            "physical_cargo_units": sum(event["payload"]["quantity"] for event in orders),
            "physical_vehicles": sum(
                event["payload"]["count"] for event in events if event["kind"] == "VEHICLE_ARRIVAL"
            ),
            "lanes": len({event["lane"] for event in events}),
        }
        if request["plan"].get("generation", {}).get("kind") == "SYNTHETIC_FIXED_WAREHOUSE_V1":
            # Verify saved identity above, then expose order intake again. The
            # internal compiled stock is not a user-uploadable vehicle plan.
            from copy import deepcopy

            request = deepcopy(request)
            request["plan"]["events"] = [
                e for e in request["plan"]["events"] if e["kind"] == "ORDER_ARRIVAL"
            ]
            request["plan"]["generation"]["fleet_compiled"] = False
        return {
            **request,
            "summary": summary,
            "restored_from_job": job_id,
            "input_origin": row["input_origin"],
            "seed": row["seed"],
            "name": row["version_label"][:73] + "-重新核对",
            "warnings": ["这是原任务保存的输入；重新计算将新建独立版本，旧任务与归档保留。"],
        }

    def launch(self, job_id):
        with self._lock:
            token = self.store.claim(job_id, {"backend": self.backend})
            command = [
                sys.executable,
                "-B",
                str(self.code / "scripts/run_precompute_worker.py"),
                "--candidate-root",
                str(self.root),
                "--job-id",
                job_id,
                "--owner-token",
                token,
            ]
            if self.code != self.root / "code":
                command.extend(["--source-root", str(self.code)])
            env = {
                k: v
                for k, v in os.environ.items()
                if k not in {"OPENAI_API_KEY", "DEEPSEEK_API_KEY"}
            }
            env.update(
                PYTHONPATH=str(self.code),
                PYTHONDONTWRITEBYTECODE="1",
                PYTHONIOENCODING="utf-8",
                TEMP=str(self.root / ".venv/cache/tmp"),
                TMP=str(self.root / ".venv/cache/tmp"),
            )
            log = (self.root / "logs" / (job_id + ".log")).open("a", encoding="utf-8")
            try:
                child = subprocess.Popen(
                    command,
                    cwd=self.code,
                    env=env,
                    stdout=log,
                    stderr=log,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                record = process_record(child.pid)
                self.store.attach_worker(job_id, token, record)
                self._children[job_id] = {
                    "child": child,
                    "record": record,
                    "token": token,
                    "launched": time.monotonic(),
                    "phase": "COMPUTING",
                    "phase_at": time.monotonic(),
                }
            except BaseException as error:
                self.store.finish(job_id, token, "FAILED", "WORKER_START_FAILED", str(error))
                if "record" in locals():
                    stop_verified(record)
                raise
            finally:
                log.close()
            return self.store.get(job_id)

    def cancel(self, job_id):
        self.store.request_cancel(job_id)
        return self.store.get(job_id)

    def _watch(self):
        while not self._stop.wait(0.1):
            with self._lock:
                lease = self.store.lease()
                if lease and lease["mode"] == "REALTIME" and self.calendar_manager is not None:
                    run = self.calendar_manager.runs.get(lease["holder"])
                    if run is not None:
                        snapshot = run.snapshot()
                        if (
                            snapshot["status"] != "RUNNING"
                            and not any(r["status"] == "QUEUED" for r in snapshot["rows"])
                            and not any(
                                v["state"] in {"LOADING", "LOADED"}
                                for v in snapshot["operations"]["vehicles"]
                            )
                        ):
                            self.store.release_realtime(lease["holder"])
                for job_id, item in list(self._children.items()):
                    row = self.store.get(job_id)
                    if item["child"].poll() is not None:
                        if row["status"] not in {
                            "REPLAY_READY",
                            "FAILED",
                            "CANCELLED",
                            "INTERRUPTED",
                        }:
                            self.store.finish(
                                job_id,
                                item["token"],
                                "CANCELLED" if row["cancel_requested"] else "INTERRUPTED",
                                "WORKER_EXITED",
                                "worker退出但没有完成可回放发布",
                            )
                        self._children.pop(job_id, None)
                        continue
                    if row["status"] != item["phase"]:
                        item["phase"] = row["status"]
                        item["phase_at"] = time.monotonic()
                    budget = 5 if row["status"] == "FINALIZING" else 180
                    reason = None
                    current_lease = self.store.lease()
                    if row["cancel_requested"]:
                        reason = ("CANCELLED", "USER_CANCELLED", "用户取消；未发布完整结果")
                    elif time.monotonic() - item["phase_at"] > budget:
                        reason = (
                            "FAILED",
                            "PERFORMANCE_BUDGET",
                            "阶段耗时超过固定预算；没有放宽阈值",
                        )
                    elif (
                        current_lease
                        and current_lease["mode"] == "PRECOMPUTE"
                        and matches(current_lease["detail"].get("worker", {}))
                        and psutil.Process(current_lease["detail"]["worker"]["pid"])
                        .memory_info()
                        .rss
                        > 1024**3
                    ):
                        reason = ("FAILED", "MEMORY_BUDGET", "worker RSS超过1GiB；没有放宽阈值")
                    if reason:
                        if not row["cancel_requested"]:
                            self.store.request_cancel(job_id)
                        stop_verified(item["record"])
                        self.store.finish(job_id, item["token"], *reason)
                        self._children.pop(job_id, None)

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(3)
        with self._lock:
            for job_id, item in self._children.items():
                row = self.store.get(job_id)
                if row["status"] not in {"REPLAY_READY", "FAILED", "CANCELLED", "INTERRUPTED"}:
                    self.store.request_cancel(job_id)
                stop_verified(item["record"])
                self.store.finish(
                    job_id,
                    item["token"],
                    "INTERRUPTED",
                    "BACKEND_STOPPED",
                    "候选后台停止；不自动续算",
                )
            self._children.clear()

    def replay_directory(self, job_id):
        row = self.store.get(job_id)
        if row["status"] != "REPLAY_READY":
            raise ValueError("运行尚未归档校验完成，不允许回放")
        if row.get("saved_to_history"):
            directory = self.store.saved_history.job_directory(job_id)
            if (
                sha256((directory / "manifest.json").read_bytes()).hexdigest()
                != row["artifact_fingerprint"]
            ):
                raise ValueError("已保存历史归档指纹不一致")
            return directory
        directory = (self.store.root / row["artifact_relative_path"]).resolve()
        if (
            self.store.root not in directory.parents
            or directory.parent != self.store.root / "archives"
        ):
            raise ValueError("归档路径不在候选范围")
        if (
            sha256((directory / "manifest.json").read_bytes()).hexdigest()
            != row["artifact_fingerprint"]
        ):
            raise ValueError("发布后的归档身份已改变，回放阻断")
        return directory
