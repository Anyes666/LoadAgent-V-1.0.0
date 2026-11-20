"""Bounded logical-time driver for the existing CAL core; never re-solves replay."""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
import time

from src.loadagent.application.realtime.calendar_plan import normalize_plan, timestamp
from src.loadagent.application.realtime.calendar_runtime import CalendarRun
from src.loadagent.infrastructure.persistence.precompute_observations import ObservationSpool

LIMITS = {
    "orders": 400,
    "physical_cargo_units": 800,
    "physical_vehicles": 100,
    "lanes": 7,
    "observation_seconds": None,
    "input_file_bytes": 4194304,
    "archive_bytes": 67108864,
}


class ComputationCancelled(RuntimeError):
    pass


def input_identity(plan):
    if plan.get("contract_version") == "loadagent-enterprise-simulation-plan-v1":
        from .enterprise_simulation import identity

        return identity(plan)
    from src.loadagent.application.realtime.calendar_plan import plan_identity

    return plan_identity(plan)


def validate_support(raw, start, end, *, input_bytes=None):
    """Reject unsupported settings, never silently truncate or disable them."""
    if raw.get("generation", {}).get("kind") == "ENTERPRISE_ARRIVAL_PREVIEW_V1":
        raise ValueError("企业到场数据当前仅供预览；请完成验收后另行安排计算")
    if (
        isinstance(raw, dict)
        and raw.get("contract_version") == "loadagent-enterprise-simulation-plan-v1"
    ):
        from .enterprise_simulation import validate

        if (
            raw.get("order_transport_policy", "WHOLE_ORDER_SAME_VEHICLE_V1")
            != "WHOLE_ORDER_SAME_VEHICLE_V1"
        ):
            raise ValueError("新企业模拟计划禁止自动拆单")
        raw = {**raw, "order_transport_policy": "WHOLE_ORDER_SAME_VEHICLE_V1"}
        _, summary = validate(raw, start, end)
        return raw, summary
    if raw.get("generation", {}).get("kind") == "SYNTHETIC_FIXED_WAREHOUSE_V1":
        from .warehouse_order_plan import compile_fleet

        raw = compile_fleet(raw, start)
    if raw.get("generation", {}).get("kind") == "IMPORTED_WAREHOUSE_FLEET_V1":
        from .warehouse_order_plan import bind_dynamic_fleet
        from src.loadagent.domain.fixed_warehouse import revision

        gen = raw["generation"]
        if gen.get("warehouse_revision") != revision(gen.get("warehouse_profile")):
            raise ValueError("仓库配置快照指纹不一致")
        raw = bind_dynamic_fleet(raw, gen["warehouse_profile"])
    plan = normalize_plan(raw)
    if plan.get("operations", {}).get("rolling_matching_enabled") is True:
        raise ValueError("候选首版未验收滚动换配，请明确关闭后新建计划；不会静默改参数")
    start, end = timestamp(start), timestamp(end)
    if end <= start:
        raise ValueError("观察结束须晚于开始，不设固定时长上限；资源预算仍适用")
    first = min(timestamp(e["at"]) for e in plan["events"])
    if start > first:
        raise ValueError("观察起点不能晚于首条输入；不补造之前的状态")
    orders = [e for e in plan["events"] if e["kind"] == "ORDER_ARRIVAL"]
    counts = {
        "orders": len(orders),
        "physical_cargo_units": sum(e["payload"]["quantity"] for e in orders),
        "physical_vehicles": sum(
            e["payload"]["count"] for e in plan["events"] if e["kind"] == "VEHICLE_ARRIVAL"
        ),
        "lanes": len({e["lane"] for e in plan["events"]}),
    }
    for key, count in counts.items():
        if count > LIMITS[key]:
            raise ValueError(
                f"当前推演{key}上限{LIMITS[key]}，实际{count}；请缩短时长或降低日均车数，未截断计划"
            )
    size = (
        input_bytes
        if input_bytes is not None
        else len(json.dumps(raw, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    )
    if size > LIMITS["input_file_bytes"]:
        raise ValueError("输入文件超过4MiB；未运行")
    return plan, {
        **counts,
        "input_start": first.isoformat(),
        "input_end": max(timestamp(e["at"]) for e in plan["events"]).isoformat(),
        "observation_start": start.isoformat(),
        "observation_end": end.isoformat(),
    }


class LogicalClock:
    def __init__(self, at):
        self.at = timestamp(at)

    def __call__(self):
        return self.at


def business_prefix(snapshot):
    result = deepcopy(snapshot)
    for key in (
        "run_id",
        "created_at",
        "history",
        "server_now",
        "run_context",
        "seq",
        "reason",
        "vehicle_load_snapshots",
        "load_event_projections",
        "shadow_snapshots",
        "shadow_advice",
    ):
        result.pop(key, None)
    result["rows"] = [r for r in result["rows"] if r.get("accepted_at")]
    return result


def observe(run, clock, *, include_business=True):
    # These are existing adapters; no geometry is fabricated by the offline driver.
    from src.loadagent.presentation.calendar_projection import calendar_projection
    from src.loadagent.presentation.loading_viewer_component import build_loading_viewer_payload

    snapshot = run.snapshot(**({"view": "replay"} if not include_business else {}))
    projection = calendar_projection(snapshot)
    payload = build_loading_viewer_payload(
        projection["model"], include_all_vehicles=True, dashboard=projection["dashboard"]
    )
    payload["live_scene"] = projection["live_scene"]
    payload["surface"] = "standalone"
    payload["dashboard"]["status_text"] = "计划推演只读回放 · 合成/导入仿真 · 使用已保存后端方案"
    return {
        "at": clock.at.isoformat(),
        "snapshot": snapshot,
        "payload": payload,
        **({"business": business_prefix(snapshot)} if include_business else {}),
    }


def next_time(run, current, end):
    # Preserve the frozen CAL order: normalize_plan order, pump input+scan,
    # drain all accepted work, operations advance, then take one observation.
    candidates = [end]
    # New daily-rate tests retain every input and operation boundary. An idle
    # minute cannot trigger dispatch without both pending cargo and a vehicle; skipping
    # only that redundant observation avoids quadratic growth in empty frames.
    daily = run.plan.get("generation", {}).get("kind") in {
        "SYNTHETIC_DAILY_RATE_V1",
        "SYNTHETIC_FIXED_WAREHOUSE_V1",
    }
    pending = (
        any(
            session.pool.pending(session.day, session.hour)
            and any(n > 0 for n in (session.engine.vehicle_availability or {}).values())
            for session in run._sessions.values()
        )
        if daily
        else True
    )
    if not daily or pending:
        candidates.append(current.replace(second=0, microsecond=0) + timedelta(minutes=1))
    candidates.extend(
        timestamp(r["at"])
        for r in run.rows
        if r["status"] == "PENDING" and timestamp(r["at"]) > current
    )
    for vehicle in run._operations.data["vehicles"]:
        due = (
            (vehicle.get("active_load") or {}).get("ends_at")
            if vehicle["state"] == "LOADING"
            else vehicle.get("departure_due_at")
            if vehicle["state"] == "LOADED"
            else None
        )
        if due and timestamp(due) > current:
            candidates.append(timestamp(due))
    return min(t for t in candidates if current < t <= end)


def execute(
    raw, directory, *, start, end, run_id=None, version_label="", cancelled=None, progress=None
):
    """Observe a closed interval, including events exactly at end. No future lookahead."""
    if raw.get("contract_version") == "loadagent-enterprise-simulation-plan-v1":
        from .enterprise_simulation import execute as execute_enterprise

        return execute_enterprise(
            raw,
            directory,
            start=start,
            end=end,
            run_id=run_id,
            version_label=version_label,
            cancelled=cancelled,
            progress=progress,
        )
    plan, summary = validate_support(raw, start, end)
    directory = Path(directory)
    if directory.exists():
        raise ValueError("计算工作目录必须是新目录，不覆盖既有版本")
    directory.mkdir(parents=True)
    clock = LogicalClock(start)
    compact_observations = plan.get("generation", {}).get("kind") == "SYNTHETIC_FIXED_WAREHOUSE_V1"
    # Imported fleets keep every existing observation/scan. Only their lossless
    # storage encoding shares the fixed-warehouse columnar representation.
    columnar_observations = compact_observations or (
        plan.get("generation", {}).get("kind") == "IMPORTED_WAREHOUSE_FLEET_V1"
    )
    run = CalendarRun(
        plan,
        directory / "runtime",
        now=clock,
        run_id=run_id,
        version_label=version_label,
        checkpoint_policy="terminal_only",
        shadow_snapshot_policy="terminal_only",
        history_flush_policy="logical_boundary" if compact_observations else "each_refresh",
    )
    from src.loadagent.exports.precompute_archive import (
        canonical,
        geometry_versions,
        ledger,
        columnar_content,
        COLUMNAR_ENCODING,
        COMPRESSED_ENCODING,
    )
    import zlib
    from hashlib import sha256

    spool = ObservationSpool(directory / "observations.sqlite3")
    versions, jobs, identity = {}, 0, None
    previous_facts = None
    has_shapes = columnar_observations and any(
        e.get("payload", {}).get("cargo_geometry") for e in plan["events"]
    )
    begin = time.perf_counter()
    end = timestamp(end)
    try:
        run.control("start")
        while True:
            if cancelled and cancelled():
                raise ComputationCancelled("用户取消，未发布可回放归档")
            run.pump()
            while run.compute_one():
                jobs += 1
                if run.status == "ERROR":
                    raise RuntimeError(run.reason)
                if cancelled and cancelled():
                    raise ComputationCancelled("用户取消，未发布可回放归档")
            if run.status == "ERROR":
                raise RuntimeError(run.reason)
            if compact_observations or clock.at == end:
                # An idle sub-minute endpoint is an actual saved observation too.
                # The realtime default still deduplicates unchanged observations.
                run._refresh(force_history=True)
            # Keep every original solver scan and durable input/operation event.
            # Fixed-warehouse replay needs a new rendered observation only when
            # its complete business ledger changes; idle scans are still in CAL
            # history and are not fabricated as warehouse events. Always retain
            # both observation endpoints, including an unchanged closing frame.
            current_facts = canonical(ledger(run._cached)) if compact_observations else None
            if compact_observations and current_facts == previous_facts and clock.at != end:
                clock.at = next_time(run, clock.at, end)
                continue
            previous_facts = current_facts
            frame = observe(run, clock, include_business=False)
            if identity is None:
                identity = {
                    k: frame["snapshot"]["history"][k]
                    for k in ("plan_fingerprint", "parameters_fingerprint")
                }
            geometry, refs = geometry_versions((frame,))
            versions.update(geometry)
            content = {"payload": frame["payload"], "ledger": ledger(frame["snapshot"])}
            raw_content = canonical(
                columnar_content(content, deduplicate_shapes=has_shapes)
                if columnar_observations
                else content
            )
            spool.append(
                frame["at"],
                clock.at.timestamp(),
                refs[0],
                len(content["ledger"]["actions"]),
                zlib.compress(raw_content, level=6),
                sha256(raw_content).hexdigest(),
            )
            del frame, raw_content
            if progress:
                progress(
                    spool.count,
                    (clock.at - timestamp(start)).total_seconds()
                    / (end - timestamp(start)).total_seconds(),
                )
            if clock.at == end:
                break
            clock.at = next_time(run, clock.at, end)
        common = {
            "run_id": run.run_id,
            "cutoff_seq": spool.count,
            "source_history_cutoff_seq": run._history_seq,
            "start": timestamp(start).isoformat(),
            "end": end.isoformat(),
        }
        run.write_checkpoint()
        spool.seal(canonical(common))
        return {
            "contract": "candidate-cal-logical-driver-v2",
            "observation_encoding": COLUMNAR_ENCODING
            if columnar_observations
            else COMPRESSED_ENCODING,
            "source_observation_policy": "LOGICAL_BOUNDARY_V1"
            if compact_observations
            else "EACH_REFRESH",
            "start": timestamp(start).isoformat(),
            "end": end.isoformat(),
            "summary": summary,
            "run_id": run.run_id,
            "jobs": jobs,
            "source_history_cutoff_seq": run._history_seq,
            "observation_store": str(spool.path),
            "observation_count": spool.count,
            "geometry_versions": versions,
            "history_identity": identity,
            "terminal": {"at": end.isoformat(), **content},
            "compute_seconds": time.perf_counter() - begin,
            "runtime_history": str(directory / "runtime/history.sqlite3"),
        }
    finally:
        spool.close()
        run.close()
