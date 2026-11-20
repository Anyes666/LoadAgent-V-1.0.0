"""Default Streamlit console for the archived full-auto simulation runtime."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import json
import os
import sqlite3
from threading import RLock
from uuid import uuid4

import pandas as pd
import streamlit as st
import streamlit as _streamlit

from src.loadagent.application.simulation.archived_runtime import (
    ArchivedFullAutoSimulationRuntime,
)
from src.loadagent.application.simulation.full_auto_runtime import (
    FULL_AUTO_ALGORITHM_VERSION,
    full_auto_run_config,
)
from src.loadagent.application.simulation.arrival_plan import (
    ARRIVAL_PLAN_CONTRACT_VERSION,
    bind_frozen_plan_to_run,
    freeze_arrival_plan,
    generate_synthetic_14_day_rolling_plan_xlsx,
    import_arrival_plan_xlsx,
)
from src.loadagent.application.simulation.realtime_controller import (
    RealtimeSimulationController,
)
from src.loadagent.application.simulation.offline_controller import (
    OfflineSimulationController,
)
from src.loadagent.application.dispatch.contracts import load_lane_fixture
from src.loadagent.domain.operational_contracts import canonical_sha256
from src.loadagent.exports.simulation_run_exports import write_simulation_run_bundle
from src.loadagent.exports.simulation_vehicle_exports import (
    write_simulation_vehicle_bundle,
)
from src.loadagent.infrastructure.persistence.simulation_archive import (
    SimulationArchiveRepository,
    simulation_database_path,
)
from src.loadagent.presentation.full_auto_warehouse_projection import (
    build_full_auto_warehouse_projection,
)
from src.loadagent.presentation.loading_viewer_component import render_loading_viewer


ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PLAN_PATH = ROOT / "data" / "templates" / "default_14_day_rolling_plan_v1.xlsx"
DEFAULT_PLAN_SOURCE = "SYNTHETIC_XLSX"
_PREFIX = "full_auto_v1_"
_SPEED_FACTORS = {"1x": 1, "5x": 5, "20x": 20, "50x": 50}
# The UI and frozen-run controller use a wider recovery checkpoint interval than
# the low-level archive default. Event facts remain append-only at every boundary;
# only the expensive full runtime state snapshot is less frequent.
_STATE_SNAPSHOT_EVERY = 2000
_RUNTIME_LOCK_KEY = f"{_PREFIX}runtime_lock"
_RUN_EPOCH_KEY = f"{_PREFIX}run_epoch"
_OPERATION_REPLAY_CURSOR_KEY = f"{_PREFIX}operation_replay_cursor"
_PRESENTATION_SNAPSHOT_FIELDS = {
    "display_virtual_time",
    "target_virtual_time",
    "simulation_start_time",
    "simulation_speed",
    "simulation_running",
    "backend_lag_minutes",
    "planned_counts",
    "dispatch_summaries",
    "warehouse_summary",
    "current_cargo_preview",
    "active_event",
    "active_event_elapsed_seconds",
}
_ALGORITHM_VERSION = FULL_AUTO_ALGORITHM_VERSION
DEFAULT_REPLAY_RUN_ID = "SIM-B2EE58A3A8A7-9420AB4DE426"


@st.cache_data(show_spinner=False)
def _import_plan(raw: bytes, filename: str, source: str = "SYNTHETIC_XLSX"):
    return import_arrival_plan_xlsx(raw, filename=filename, source=source)


def _database_path() -> Path:
    override = str(os.getenv("LOADAGENT_SIMULATION_DB") or "").strip()
    return Path(override) if override else simulation_database_path(ROOT)


def _output_root() -> Path:
    override = str(os.getenv("LOADAGENT_OUTPUT_ROOT") or "").strip()
    return Path(override) if override else ROOT / "配载方案"


def _frozen_status_path() -> Path | None:
    override = str(os.getenv("LOADAGENT_FROZEN_STATUS_FILE") or "").strip()
    if override:
        path = Path(override)
        return path if path.is_file() else None
    candidates = sorted(
        _output_root().rglob("status.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def _read_frozen_status() -> dict | None:
    path = _frozen_status_path()
    if path is None:
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def _replay_run_id() -> str:
    return str(os.getenv("LOADAGENT_REPLAY_RUN_ID") or DEFAULT_REPLAY_RUN_ID).strip()


def _render_prebuilt_replay(run_id: str, *, render_viewer: bool) -> bool:
    from src.loadagent.presentation.completed_replay_console import render_prebuilt_replay

    return render_prebuilt_replay(_database_path(), run_id, render_viewer=render_viewer)


def _render_completed_replay(*, render_viewer: bool, run_id: str | None = None) -> None:
    from src.loadagent.application.simulation.completed_replay import load_completed_replay

    external_controls = run_id is not None
    if run_id is None:
        run_id = st.text_input(
            "已完成运行 ID", value=_replay_run_id(), key=f"{_PREFIX}completed_run_id"
        )
    identity = (str(_database_path().resolve()), run_id)
    cache = st.session_state.get(f"{_PREFIX}completed_evidence")
    if not external_controls and st.button("重新校验成果", key=f"{_PREFIX}reload_completed"):
        cache = None
    if _render_prebuilt_replay(run_id, render_viewer=render_viewer):
        return
    try:
        if cache is None or cache["identity"] != identity:
            with st.spinner("只读校验事实链与终态快照，不执行仿真…"):
                evidence = load_completed_replay(_database_path(), run_id)
                projection = build_full_auto_warehouse_projection(
                    evidence["snapshot"], include_dispatch_history=True
                )
                cache = {"identity": identity, "evidence": evidence, "projection": projection}
                st.session_state[f"{_PREFIX}completed_evidence"] = cache
    except (KeyError, RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
        st.error(f"已完成成果只读加载失败，未启动新仿真：{exc}")
        return
    evidence = cache["evidence"]
    snapshot = evidence["snapshot"]
    projection = cache["projection"]
    st.caption("只读历史成果：运行完成不等于货物全部发完；企业派生模拟，非现场自动化效果。")
    counts = _current_warehouse_counts(snapshot)
    cols = st.columns(3)
    cols[0].metric("运行状态", "REPLAY_READY")
    cols[1].metric("日终待运货物", f"{counts['warehouse_cargo']:,}")
    cols[2].metric("已模拟发车", counts["dispatched_vehicles"])
    st.caption(
        f"终态业务时刻：{snapshot['current_virtual_time']} | 源事实尾哈希：{evidence['latest_fact_sha256']}"
    )
    st.caption("上方为日终摘要；回放内的库存按事实游标更新，可查看线路聚合和完整订单明细。")
    if not render_viewer:
        st.json(projection["dashboard"]["entity_counts"])
        return
    initial_vehicle = (
        snapshot["dispatches"][0]["vehicle_instance_id"]
        if snapshot["dispatches"]
        else _preferred_vehicle_id(projection["model"]["vehicles"])
    )
    render_loading_viewer(
        projection["model"],
        initial_vehicle,
        key="completed_warehouse_viewer",
        include_all_vehicles=True,
        compact_replay=True,
        dashboard=projection["dashboard"],
        operation_replay=evidence["operation_replay"],
        replay_mode="AUDIT_REPLAY",
    )
    with st.expander("源证据与日终摘要"):
        st.json(evidence["final_summary"])
    from src.loadagent.presentation.completed_replay_console import render_dispatch_evidence

    render_dispatch_evidence(_database_path(), run_id)


@st.fragment(run_every=2.0)
def _render_frozen_progress() -> None:
    status = _read_frozen_status()
    if status is None:
        return
    processed = max(0, int(status.get("processed_event_count") or 0))
    total = max(0, int(status.get("total_event_count") or 0))
    ratio = min(1.0, processed / total) if total else 0.0
    st.subheader("冻结仿真实时进度")
    st.progress(ratio, text=f"事件进度：{processed:,} / {total:,}（{ratio:.2%}）")
    metrics = st.columns(4)
    metrics[0].metric("运行状态", str(status.get("status") or "UNKNOWN"))
    metrics[1].metric("模拟发车", f"{int(status.get('dispatch_count') or 0):,} 辆")
    metrics[2].metric("问题记录", f"{int(status.get('issue_count') or 0):,} 条")
    metrics[3].metric("外部写回", f"{int(status.get('external_writeback_count') or 0):,}")
    last_event = status.get("last_processed_event_id")
    if last_event:
        st.caption(f"最近检查点：{last_event} | 每 2 秒自动刷新")


def _load_default_plan(path: Path | None = None) -> tuple[bytes, str]:
    path = DEFAULT_PLAN_PATH if path is None else path
    if path.is_file():
        return path.read_bytes(), path.name
    return (
        generate_synthetic_14_day_rolling_plan_xlsx(seed=20260825),
        path.name,
    )


def _plan_preview(
    raw: bytes,
    filename: str,
    source: str = "SYNTHETIC_XLSX",
) -> dict[str, int]:
    imported = _import_plan(raw, filename, source)
    if not imported.valid:
        return {"cargo": 0, "vehicles": 0, "events": 0}
    values = [event.event_type.value for event in imported.events]
    return {
        "cargo": sum(value == "CARGO_READY" for value in values),
        "vehicles": sum(value == "VEHICLE_AVAILABLE" for value in values),
        "events": len(values),
    }


def _start_run(
    raw: bytes,
    filename: str,
    source: str = "SYNTHETIC_XLSX",
) -> ArchivedFullAutoSimulationRuntime:
    imported = _import_plan(raw, filename, source)
    if not imported.valid:
        raise ValueError("arrival_plan_invalid")
    frozen_at = imported.events[0].simulated_at
    frozen = freeze_arrival_plan(imported, frozen_at=frozen_at)
    run_id = f"SIM-{frozen.plan_version_id[-12:]}-{uuid4().hex[:12].upper()}"
    config_sha256 = canonical_sha256(full_auto_run_config())
    binding = bind_frozen_plan_to_run(
        frozen,
        simulation_run_id=run_id,
        seed=20260825,
        config_sha256=config_sha256,
        algorithm_version=_ALGORITHM_VERSION,
        rules_version="rules-v1",
    )
    archive = SimulationArchiveRepository(_database_path())
    archive.register_plan(
        plan_version_id=frozen.plan_version_id,
        original_xlsx=raw,
        normalized_events_sha256=frozen.normalized_events_sha256,
        manifest_sha256=frozen.manifest_sha256,
        contract_version=ARRIVAL_PLAN_CONTRACT_VERSION,
        frozen_at=datetime.fromisoformat(frozen.frozen_at),
        event_count=len(frozen.events),
    )
    archive.create_run(
        simulation_run_id=run_id,
        plan_version_id=frozen.plan_version_id,
        binding_sha256=binding.binding_sha256,
        seed=binding.seed,
        config_sha256=binding.config_sha256,
        algorithm_version=binding.algorithm_version,
        rules_version=binding.rules_version,
        created_at=datetime.fromisoformat(frozen.frozen_at),
    )
    st.session_state[f"{_PREFIX}run_id"] = run_id
    st.session_state[f"{_PREFIX}events"] = frozen.events
    return ArchivedFullAutoSimulationRuntime(
        frozen.events,
        archive=archive,
        simulation_run_id=run_id,
        automatic_dispatch=True,
        state_snapshot_every=_STATE_SNAPSHOT_EVERY,
    )


def _start_realtime_run(
    raw: bytes,
    filename: str,
    *,
    speed: int,
    source: str = "SYNTHETIC_XLSX",
) -> RealtimeSimulationController:
    runtime = _start_run(raw, filename, source)
    events = tuple(st.session_state[f"{_PREFIX}events"])
    if not events:
        raise ValueError("arrival_plan_events_required")
    first_event_at = events[0].simulated_at
    start_at = first_event_at.replace(hour=0, minute=0, second=0, microsecond=0)
    return RealtimeSimulationController(
        runtime,
        events,
        start_at=start_at,
        speed=speed,
    )


def _start_offline_run(
    raw: bytes,
    filename: str,
    *,
    source: str = "SYNTHETIC_XLSX",
) -> OfflineSimulationController:
    runtime = _start_run(raw, filename, source)
    events = tuple(st.session_state[f"{_PREFIX}events"])
    if not events:
        raise ValueError("arrival_plan_events_required")
    return OfflineSimulationController(runtime, total_event_count=len(events))


def _empty_snapshot() -> dict:
    from src.loadagent.application.simulation.full_auto_runtime import (
        FullAutoSimulationRuntime,
    )

    snapshot = FullAutoSimulationRuntime((), automatic_dispatch=True).snapshot()
    return {
        **snapshot,
        "status": "READY",
        "state_sha256": canonical_sha256(
            {key: value for key, value in snapshot.items() if key != "state_sha256"}
        ),
    }


def _authoritative_snapshot(snapshot: dict) -> dict:
    return {
        key: value for key, value in snapshot.items() if key not in _PRESENTATION_SNAPSHOT_FIELDS
    }


def _load_complete_operation_action_projection(
    archive: SimulationArchiveRepository,
    simulation_run_id: str,
    *,
    page_limit: int = 5000,
) -> dict:
    """Load every verified action page for a completed audit replay."""
    if hasattr(archive, "load_verified_operation_actions"):
        return archive.load_verified_operation_actions(simulation_run_id)
    cursor = 0
    actions: list[dict] = []
    latest_action_sequence = 0
    latest_fact_sha256 = "0" * 64
    while True:
        page = archive.load_operation_action_projection(
            simulation_run_id,
            after_action_sequence=cursor,
            limit=page_limit,
        )
        if page.get("status") != "READY":
            raise RuntimeError("operation_action_projection_not_ready")
        if page.get("simulation_run_id") != simulation_run_id:
            raise RuntimeError("operation_action_projection_run_mismatch")
        page_actions = list(page.get("actions") or ())
        expected_sequence = cursor + 1
        for action in page_actions:
            if int(action.get("action_sequence") or 0) != expected_sequence:
                raise RuntimeError("operation_action_pagination_sequence_mismatch")
            expected_sequence += 1
        next_cursor = int(page.get("next_cursor") or cursor)
        has_more = bool(page.get("has_more"))
        if has_more and next_cursor <= cursor:
            raise RuntimeError("operation_action_pagination_stalled")
        if page_actions and next_cursor != int(page_actions[-1]["action_sequence"]):
            raise RuntimeError("operation_action_pagination_cursor_mismatch")
        actions.extend(page_actions)
        cursor = next_cursor
        latest_action_sequence = int(page.get("latest_action_sequence") or 0)
        latest_fact_sha256 = str(page.get("latest_fact_sha256") or "")
        if cursor > latest_action_sequence:
            raise RuntimeError("operation_action_pagination_cursor_overflow")
        if not has_more:
            break
    if cursor != latest_action_sequence:
        raise RuntimeError("operation_action_projection_incomplete")
    body = {
        "contract_version": "loadagent-operation-action-projection-v1",
        "status": "READY",
        "simulation_run_id": simulation_run_id,
        "after_action_sequence": 0,
        "actions": actions,
        "next_cursor": cursor,
        "has_more": False,
        "latest_action_sequence": latest_action_sequence,
        "latest_fact_sha256": latest_fact_sha256,
    }
    return {**body, "projection_sha256": canonical_sha256(body)}


def _current_warehouse_counts(snapshot: dict) -> dict[str, int]:
    summary = snapshot.get("warehouse_summary")
    if isinstance(summary, dict):
        return {
            key: int(summary.get(key) or 0)
            for key in (
                "warehouse_cargo",
                "arrived_vehicles",
                "on_site_vehicles",
                "dispatched_vehicles",
            )
        }
    cargo = snapshot.get("current_cargo") or ()
    vehicles = (snapshot.get("yard") or {}).get("vehicles") or ()
    return {
        "warehouse_cargo": sum(row.get("status") != "DISPATCHED" for row in cargo),
        "arrived_vehicles": len(vehicles),
        "on_site_vehicles": sum(
            row.get("status") in {"AT_BAY", "QUEUED", "WAITING"} for row in vehicles
        ),
        "dispatched_vehicles": sum(row.get("status") == "DISPATCHED" for row in vehicles),
    }


def _sidebar_dispatch_summaries(snapshot: dict) -> list[dict]:
    profiles = {str(row["vehicle_type_id"]): row for row in load_lane_fixture()["vehicle_types"]}
    summaries = []
    for dispatch in snapshot.get("dispatches") or ():
        vehicle_type = str(dispatch.get("vehicle_type") or "")
        profile = profiles.get(vehicle_type) or {}
        loaded_ids = {str(value) for value in dispatch.get("loaded_cargo_ids") or ()}
        placed = [
            row
            for row in dispatch.get("placements") or ()
            if str(row.get("cargo_id") or "") in loaded_ids
        ]
        used_volume = sum(
            float(row.get("dim_x_cm") or 0)
            * float(row.get("dim_y_cm") or 0)
            * float(row.get("dim_z_cm") or 0)
            for row in placed
        )
        capacity = (
            float(profile.get("inner_length_cm") or 0)
            * float(profile.get("inner_width_cm") or 0)
            * float(profile.get("inner_height_cm") or 0)
        )
        summaries.append(
            {
                "vehicle_id": str(dispatch.get("vehicle_instance_id") or ""),
                "vehicle_type": vehicle_type,
                "lane_name": str(dispatch.get("lane_name") or ""),
                "loaded_count": len(loaded_ids),
                "placed_count": len(placed),
                "volume_utilization": round(used_volume / capacity, 6) if capacity else None,
                "status": "SIMULATED_DISPATCH",
            }
        )
    return summaries


def _preferred_vehicle_id(vehicles: list[dict]) -> str:
    """Start the viewer on a real vehicle carrying facts when one exists."""
    preferred = next(
        (
            row["vehicle_id"]
            for row in vehicles
            if row.get("scene_role") == "vehicle"
            and row.get("vehicle_status") == "AT_BAY"
            and row.get("boxes")
        ),
        None,
    )
    if preferred:
        return preferred
    at_bay = next(
        (
            row["vehicle_id"]
            for row in vehicles
            if row.get("scene_role") == "vehicle" and row.get("vehicle_status") == "AT_BAY"
        ),
        None,
    )
    if at_bay:
        return at_bay
    return next(
        (row["vehicle_id"] for row in vehicles if row.get("scene_role") == "vehicle"),
        next(
            (row["vehicle_id"] for row in vehicles if row.get("scene_role") == "departed_vehicle"),
            vehicles[0]["vehicle_id"],
        ),
    )


def _download_files(files: dict[str, str], *, key_prefix: str, ui=None) -> None:
    target = ui or st
    labels = {
        "loading_guide_pdf": "下载装车指导 PDF",
        "risk_pdf": "下载风险提示 PDF",
        "visualization_html": "下载 3D 可视化 HTML",
        "loading_detail_xlsx": "下载装车明细 XLSX",
        "audit_attachment_json": "下载审计附件 JSON",
        "run_manifest_json": "下载运行 manifest",
        "daily_metrics_csv": "下载逐日指标 CSV",
        "issue_ledger_json": "下载问题台账 JSON",
        "final_summary_json": "下载最终汇总 JSON",
        "engineering_operations_conclusion_json": "下载工程运营双结论 JSON",
    }
    mime_by_suffix = {
        ".pdf": "application/pdf",
        ".html": "text/html",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".json": "application/json",
        ".csv": "text/csv",
    }
    for name, raw_path in files.items():
        path = Path(raw_path)
        if not path.is_file():
            st.error(f"导出文件缺失：{path.name}")
            continue
        target.download_button(
            labels.get(name, f"下载 {path.name}"),
            data=path.read_bytes(),
            file_name=path.name,
            mime=mime_by_suffix.get(path.suffix.lower(), "application/octet-stream"),
            icon=":material/download:",
            width="stretch",
            key=f"{key_prefix}_{name}",
        )


def _render_sidebar(snapshot: dict, *, ui=None) -> None:
    if ui is None:
        ui = _streamlit.sidebar
    st = ui
    st.subheader("当前仓库")
    all_cargo = snapshot.get("current_cargo_preview") or snapshot.get("current_cargo") or []
    all_vehicles = (snapshot.get("yard") or {}).get("vehicles") or []
    cargo = [row for row in all_cargo if row.get("status") != "DISPATCHED"]
    vehicles = [row for row in all_vehicles if row.get("status") in {"AT_BAY", "QUEUED", "WAITING"}]
    dispatched = snapshot.get("dispatches") or []
    planned = snapshot.get("planned_counts") or {}
    clock_time = snapshot.get("current_virtual_time")
    counts = _current_warehouse_counts(snapshot)
    cargo_count = counts["warehouse_cargo"]
    vehicle_count = counts["on_site_vehicles"]
    if not clock_time and planned:
        cargo_count = int(planned.get("cargo") or 0)
        vehicle_count = int(planned.get("vehicles") or 0)
    st.metric("当前货物" if clock_time else "计划货物", f"{cargo_count:,} 件")
    st.metric("在场车辆" if clock_time else "计划车辆", f"{vehicle_count:,} 辆")
    if clock_time:
        st.caption(
            f"累计到场 {counts['arrived_vehicles']:,} 辆 | "
            f"已发车 {counts['dispatched_vehicles']:,} 辆 | "
            f"事实时间 {clock_time}"
        )
    if True:
        if cargo:
            cargo_rows = pd.DataFrame(cargo)
            st.dataframe(
                cargo_rows[["cargo_id", "lane_name", "status"]].head(500),
                hide_index=True,
                width="stretch",
                height=220,
            )
        if vehicles:
            vehicle_rows = pd.DataFrame(vehicles)
            st.dataframe(
                vehicle_rows[["vehicle_id", "vehicle_type", "lane_name", "status"]],
                hide_index=True,
                width="stretch",
                height=180,
            )
        if dispatched:
            dispatch_rows = snapshot.get("dispatch_summaries") or [
                {
                    "vehicle_id": row.get("vehicle_instance_id"),
                    "vehicle_type": row.get("vehicle_type"),
                    "lane_name": row.get("lane_name", ""),
                    "loaded_count": len(row.get("loaded_cargo_ids") or ()),
                    "placed_count": len(row.get("placements") or ()),
                    "volume_utilization": None,
                    "status": "SIMULATED_DISPATCH",
                }
                for row in dispatched
            ]
            st.caption("已模拟发车车辆")
            st.dataframe(
                pd.DataFrame(dispatch_rows)[
                    [
                        "vehicle_id",
                        "vehicle_type",
                        "lane_name",
                        "loaded_count",
                        "placed_count",
                        "volume_utilization",
                        "status",
                    ]
                ].assign(
                    volume_utilization=lambda frame: frame["volume_utilization"].map(
                        lambda value: f"{float(value):.1%}" if pd.notna(value) else "未知"
                    )
                ),
                hide_index=True,
                width="stretch",
                height=180,
            )
        vehicle_ids = sorted(
            {
                str(row.get("vehicle_instance_id") or "")
                for row in dispatched
                if str(row.get("vehicle_instance_id") or "").strip()
            }
        )
        selected = st.selectbox(
            "报告车辆",
            vehicle_ids or ["暂无可导出车辆"],
            disabled=not vehicle_ids,
            key=f"{_PREFIX}report_vehicle",
        )
        export_clicked = st.button(
            "导出单车五件套",
            icon=":material/download:",
            disabled=not vehicle_ids,
            width="stretch",
            key=f"{_PREFIX}export_bundle",
        )
        if vehicle_ids:
            st.caption(f"已选择 {selected}")
        vehicle_result_key = f"{_PREFIX}vehicle_export_result_{selected}"
        if export_clicked:
            try:
                result = write_simulation_vehicle_bundle(
                    snapshot=_authoritative_snapshot(snapshot),
                    simulation_run_id=str(_streamlit.session_state.get(f"{_PREFIX}run_id") or ""),
                    vehicle_instance_id=selected,
                    archive=SimulationArchiveRepository(_database_path()),
                    output_root=_output_root(),
                    completed_at=datetime.fromisoformat(snapshot["current_virtual_time"]),
                )
                _streamlit.session_state[vehicle_result_key] = result
            except Exception as exc:
                _streamlit.session_state[vehicle_result_key] = {
                    "status": "blocked",
                    "reason": f"vehicle_export_failed:{type(exc).__name__}:{exc}",
                }
        vehicle_result = _streamlit.session_state.get(vehicle_result_key)
        if vehicle_result:
            if vehicle_result.get("status") == "ok":
                st.success("五件套已生成")
                _download_files(
                    vehicle_result["files"],
                    key_prefix=f"{_PREFIX}vehicle_download_{selected}",
                    ui=ui,
                )
            else:
                st.error(str(vehicle_result.get("reason") or "单车导出失败"))

        run_export_clicked = st.button(
            "生成运行级报告",
            icon=":material/assessment:",
            disabled=snapshot.get("status") != "COMPLETED",
            width="stretch",
            key=f"{_PREFIX}export_run_reports",
        )
        if run_export_clicked:
            try:
                _streamlit.session_state[f"{_PREFIX}run_export_result"] = (
                    write_simulation_run_bundle(
                        archive=SimulationArchiveRepository(_database_path()),
                        simulation_run_id=str(
                            _streamlit.session_state.get(f"{_PREFIX}run_id") or ""
                        ),
                        output_root=_output_root(),
                        completed_at=datetime.fromisoformat(snapshot["current_virtual_time"]),
                    )
                )
            except Exception as exc:
                _streamlit.session_state[f"{_PREFIX}run_export_result"] = {
                    "status": "blocked",
                    "reason": f"run_export_failed:{type(exc).__name__}:{exc}",
                }
        run_result = _streamlit.session_state.get(f"{_PREFIX}run_export_result")
        if run_result:
            if run_result.get("status") == "ok":
                st.success("运行级报告已生成")
                _download_files(
                    run_result["files"],
                    key_prefix=f"{_PREFIX}run_download",
                    ui=ui,
                )
            else:
                st.error(str(run_result.get("reason") or "运行级报告导出失败"))


@st.fragment(run_every=2.0)
def _render_live_sidebar(planned_counts: dict[str, int]) -> None:
    active = st.session_state.get(f"{_PREFIX}runtime")
    state = active.snapshot() if active is not None else _empty_snapshot()
    _render_sidebar(
        {
            **state,
            "planned_counts": planned_counts,
            "dispatch_summaries": _sidebar_dispatch_summaries(state),
        },
        ui=st,
    )


def _render_warehouse_stage(
    *,
    render_viewer: bool,
    execution_mode: str,
    planned_event_count: int = 0,
) -> None:
    active = st.session_state.get(f"{_PREFIX}runtime")
    offline_replay = execution_mode == "OFFLINE_THEN_REPLAY"
    state = active.snapshot() if active is not None else _empty_snapshot()
    if offline_replay and not bool(state.get("replay_ready")):
        computation_status = str(state.get("computation_status") or "READY")
        processed = max(0, int(state.get("processed_event_count") or 0))
        total = max(
            0,
            int(state.get("total_event_count") or planned_event_count),
        )
        ratio = min(1.0, processed / total) if total else 0.0
        status_columns = st.columns([2.2, 1.2])
        status_columns[0].metric(
            "后端事实时间",
            state.get("current_virtual_time") or "尚未开始",
        )
        status_columns[1].metric("计算状态", computation_status)
        st.progress(
            ratio,
            text=f"后端事件进度：{processed:,} / {total:,}（{ratio:.2%}）",
        )
        active_event = state.get("active_event")
        if isinstance(active_event, dict):
            st.caption(
                f"正在处理第 {int(active_event.get('event_number') or processed + 1):,} 个事件 | "
                f"{active_event.get('event_type') or 'UNKNOWN'} | "
                f"已耗时 {float(state.get('active_event_elapsed_seconds') or 0.0):.1f} 秒"
            )
        if computation_status in {"FAILED", "INTEGRITY_FATAL"}:
            st.error(
                "后端计算失败，3D 回放已阻断："
                + str(state.get("computation_error") or state.get("fatal_error") or "未知错误")
            )
        else:
            st.info("3D 回放将在后端计算完成后开放")
        st.caption("当前阶段不创建 3D 场景，也不使用目标展示时钟。")
        return
    if (
        state["status"] in {"COMPLETED", "INTEGRITY_FATAL"}
        and st.session_state[f"{_PREFIX}running"]
    ):
        st.session_state[f"{_PREFIX}running"] = False
        st.session_state[_RUN_EPOCH_KEY] += 1
        st.rerun()
    if offline_replay and state.get("replay_ready"):
        run_id = str(st.session_state.get(f"{_PREFIX}run_id") or "")
        if not run_id:
            st.error("已完成运行缺少身份，回放已阻断")
            return
        _render_completed_replay(render_viewer=render_viewer, run_id=run_id)
        return
    status_columns = st.columns([2.2, 1.2])
    status_columns[0].metric(
        "仿真时钟（事实）",
        state.get("display_virtual_time") or state.get("current_virtual_time") or "尚未开始",
    )
    running = bool(state.get("simulation_running", st.session_state[f"{_PREFIX}running"]))
    display_status = (
        "REPLAY_READY"
        if offline_replay and state.get("replay_ready")
        else "PAUSED"
        if active is not None and state["status"] == "RUNNING" and not running
        else state["status"]
    )
    status_columns[1].metric("运行状态", display_status)
    if not offline_replay and float(state.get("backend_lag_minutes") or 0.0) > 0:
        st.caption(
            f"目标时钟：{state.get('target_virtual_time')} | "
            f"后台追赶中，滞后 {float(state['backend_lag_minutes']):.1f} 分钟"
        )
    events = st.session_state.get(f"{_PREFIX}events") or ()
    next_index = int(state.get("processed_event_count") or 0)
    next_event = events[next_index] if next_index < len(events) else None
    if offline_replay:
        st.caption("后端事实已冻结，当前区域为只读审计回放。")
    else:
        st.caption(
            "下一事件："
            + (
                f"{next_event.simulated_at.isoformat()} | {next_event.event_type.value}"
                if next_event is not None
                else "无"
            )
        )
    projection_cache_key = (
        str(st.session_state.get(f"{_PREFIX}run_id") or ""),
        str(state.get("state_sha256") or ""),
    )
    projection_cache = st.session_state.get(f"{_PREFIX}warehouse_projection_cache")
    if projection_cache and projection_cache.get("key") == projection_cache_key:
        projection = projection_cache["value"]
    else:
        projection = build_full_auto_warehouse_projection(state)
        st.session_state[f"{_PREFIX}warehouse_projection_cache"] = {
            "key": projection_cache_key,
            "value": projection,
        }
    if not render_viewer:
        st.json(projection["dashboard"]["entity_counts"])
        return

    operation_replay = None
    replay_mode = "AUDIT_REPLAY" if offline_replay else st.session_state[f"{_PREFIX}replay_mode"]
    replay_cursor = int(st.session_state.get(_OPERATION_REPLAY_CURSOR_KEY) or 0)
    run_id = str(st.session_state.get(f"{_PREFIX}run_id") or "")
    if run_id:
        replay_cursor = 0 if replay_mode == "AUDIT_REPLAY" else replay_cursor
        replay_cache_key = (run_id, replay_mode, next_index, replay_cursor)
        replay_cache = st.session_state.get(f"{_PREFIX}operation_replay_cache")
        if replay_cache and replay_cache.get("key") == replay_cache_key:
            operation_replay = replay_cache["value"]
        try:
            if operation_replay is None:
                archive = SimulationArchiveRepository(_database_path(), read_only=True)
                operation_replay = (
                    _load_complete_operation_action_projection(archive, run_id)
                    if replay_mode == "AUDIT_REPLAY"
                    else archive.load_operation_action_projection(
                        run_id,
                        after_action_sequence=replay_cursor,
                        limit=500,
                    )
                )
                st.session_state[f"{_PREFIX}operation_replay_cache"] = {
                    "key": replay_cache_key,
                    "value": operation_replay,
                }
        except (KeyError, RuntimeError, ValueError) as exc:
            if offline_replay:
                st.error(f"审计事实校验失败，3D 回放已阻断：{exc}")
                return
            operation_replay = {
                "contract_version": "loadagent-operation-action-projection-v1",
                "status": "REPLAY_INTEGRITY_BLOCKED",
                "simulation_run_id": run_id,
                "after_action_sequence": 0,
                "actions": [],
                "next_cursor": 0,
                "has_more": False,
                "latest_action_sequence": 0,
                "latest_fact_sha256": "0" * 64,
                "projection_sha256": "0" * 64,
                "integrity_error": str(exc),
            }
    initial = _preferred_vehicle_id(projection["model"]["vehicles"])
    viewer_result = render_loading_viewer(
        projection["model"],
        initial,
        key="full_auto_warehouse_viewer",
        include_all_vehicles=True,
        dashboard=projection["dashboard"],
        operation_replay=operation_replay,
        replay_mode=replay_mode,
        on_replay_cursor_change=(lambda: None) if replay_mode == "LIVE_FOLLOW" else None,
    )
    if replay_mode == "LIVE_FOLLOW" and operation_replay is not None:
        committed_cursor = int(getattr(viewer_result, "replay_cursor", 0) or 0)
        maximum_cursor = int(operation_replay.get("next_cursor") or replay_cursor)
        if replay_cursor < committed_cursor <= maximum_cursor:
            st.session_state[_OPERATION_REPLAY_CURSOR_KEY] = committed_cursor
            st.session_state.pop(f"{_PREFIX}operation_replay_cache", None)


@st.fragment(run_every=2.0)
def _render_running_warehouse_stage(**kwargs) -> None:
    active = st.session_state.get(f"{_PREFIX}runtime")
    if kwargs["execution_mode"] == "OFFLINE_THEN_REPLAY" and active is not None:
        if active.snapshot().get("replay_ready"):
            st.rerun()
    _render_warehouse_stage(**kwargs)


def render_full_auto_simulation_console(
    *,
    render_viewer: bool = True,
    execution_mode: str = "REALTIME",
    workspace: str | None = None,
    default_plan_path: Path | None = None,
    default_plan_source: str | None = None,
) -> None:
    if execution_mode not in {"REALTIME", "OFFLINE_THEN_REPLAY"}:
        raise ValueError("full_auto_execution_mode_invalid")
    offline_replay = execution_mode == "OFFLINE_THEN_REPLAY"
    plan_source = default_plan_source or DEFAULT_PLAN_SOURCE
    st.markdown(
        """
        <style>
        [data-testid="stMain"] [data-stale="true"] {
            opacity: 1 !important;
            transition: none !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    if workspace is None:
        st.title(
            "LoadAgent 后端计算与 3D 事实回放" if offline_replay else "LoadAgent 全自动仓库运营仿真"
        )
        st.caption("RESEARCH_PROTOTYPE | SIMULATION_ONLY | 外部写回 0")
    if offline_replay:
        surface = workspace or st.radio(
            "工作区", ("查看已完成成果", "新建计算"), horizontal=True, key=f"{_PREFIX}surface"
        )
        if surface == "查看已完成成果":
            _render_completed_replay(render_viewer=render_viewer)
            return
    st.session_state.setdefault(f"{_PREFIX}running", False)
    st.session_state.setdefault(f"{_PREFIX}settings", False)
    st.session_state.setdefault(f"{_PREFIX}speed", "5x")
    st.session_state.setdefault(
        f"{_PREFIX}replay_mode",
        "AUDIT_REPLAY" if offline_replay else "LIVE_FOLLOW",
    )
    if offline_replay:
        st.session_state[f"{_PREFIX}replay_mode"] = "AUDIT_REPLAY"
    st.session_state.setdefault(_RUNTIME_LOCK_KEY, RLock())
    st.session_state.setdefault(_RUN_EPOCH_KEY, 0)
    runtime_lock = st.session_state[_RUNTIME_LOCK_KEY]
    if f"{_PREFIX}plan_raw" not in st.session_state:
        raw, filename = _load_default_plan(default_plan_path)
        st.session_state[f"{_PREFIX}plan_raw"] = raw
        st.session_state[f"{_PREFIX}plan_filename"] = filename

    runtime = st.session_state.get(f"{_PREFIX}runtime")
    snapshot = runtime.snapshot() if runtime is not None else _empty_snapshot()
    planned_counts = _plan_preview(
        st.session_state[f"{_PREFIX}plan_raw"],
        st.session_state[f"{_PREFIX}plan_filename"],
        plan_source,
    )

    running = bool(
        False
        if offline_replay
        else snapshot.get("simulation_running", st.session_state[f"{_PREFIX}running"])
    )
    st.session_state[f"{_PREFIX}running"] = running
    controls = st.columns([1.4, 1.4] if offline_replay else [1.1, 1.1, 1.4])
    if offline_replay:
        controls[0].metric(
            "当前阶段",
            "3D 事实回放" if snapshot.get("replay_ready") else "后端完整计算",
        )
        settings_control = controls[1]
    else:
        if controls[0].button(
            "暂停" if running else "继续",
            icon=":material/pause:" if running else ":material/play_arrow:",
            disabled=runtime is None or snapshot["status"] in {"COMPLETED", "INTEGRITY_FATAL"},
            width="stretch",
        ):
            with runtime_lock:
                if running:
                    runtime.pause()
                else:
                    runtime.start()
                st.session_state[f"{_PREFIX}running"] = not running
                st.session_state[_RUN_EPOCH_KEY] += 1
            st.rerun()
        selected_speed = controls[1].selectbox(
            "速度",
            tuple(_SPEED_FACTORS),
            index=tuple(_SPEED_FACTORS).index(st.session_state[f"{_PREFIX}speed"]),
            label_visibility="collapsed",
        )
        st.session_state[f"{_PREFIX}speed"] = selected_speed
        selected_factor = _SPEED_FACTORS[selected_speed]
        if (
            runtime is not None
            and hasattr(runtime, "set_speed")
            and int(snapshot.get("simulation_speed") or selected_factor) != selected_factor
        ):
            runtime.set_speed(selected_factor)
        settings_control = controls[2]
    if settings_control.button(
        "计划设置",
        icon=":material/event_note:",
        disabled=(offline_replay and snapshot.get("computation_status") == "RUNNING"),
        width="stretch",
    ):
        with runtime_lock:
            if runtime is not None and hasattr(runtime, "pause"):
                runtime.pause()
            st.session_state[f"{_PREFIX}running"] = False
            st.session_state[_RUN_EPOCH_KEY] += 1
            st.session_state[f"{_PREFIX}settings"] = True
        st.rerun()

    with st.sidebar:
        if offline_replay and snapshot.get("replay_ready"):
            _render_sidebar(
                {
                    **snapshot,
                    "planned_counts": planned_counts,
                    "dispatch_summaries": _sidebar_dispatch_summaries(snapshot),
                },
                ui=st,
            )
        else:
            _render_live_sidebar(planned_counts)

    if not offline_replay:
        st.session_state[f"{_PREFIX}replay_mode"] = (
            st.segmented_control(
                "3D 播放模式",
                ("LIVE_FOLLOW", "AUDIT_REPLAY"),
                default=st.session_state[f"{_PREFIX}replay_mode"],
            )
            or "LIVE_FOLLOW"
        )

    if st.session_state[f"{_PREFIX}settings"]:
        with st.container(border=True):
            uploaded = st.file_uploader(
                "到场计划 XLSX",
                type=["xlsx"],
                key=f"{_PREFIX}uploader",
            )
            if uploaded is not None:
                st.session_state[f"{_PREFIX}plan_raw"] = uploaded.getvalue()
                st.session_state[f"{_PREFIX}plan_filename"] = uploaded.name
            imported = _import_plan(
                st.session_state[f"{_PREFIX}plan_raw"],
                st.session_state[f"{_PREFIX}plan_filename"],
                plan_source,
            )
            if imported.valid:
                st.success(
                    f"计划校验通过：{len(imported.events):,} 个事件 | "
                    f"版本 {imported.plan_version_id}"
                )
            else:
                st.error("计划校验失败")
                st.json(list(imported.errors))
            a, b = st.columns(2)
            if a.button("关闭", width="stretch"):
                st.session_state[f"{_PREFIX}settings"] = False
                st.rerun()
            if b.button(
                "冻结并创建新运行",
                type="primary",
                disabled=not imported.valid,
                width="stretch",
            ):
                with runtime_lock:
                    previous = st.session_state.get(f"{_PREFIX}runtime")
                    if previous is not None and hasattr(previous, "stop"):
                        previous.stop()
                    created = (
                        _start_offline_run(
                            st.session_state[f"{_PREFIX}plan_raw"],
                            st.session_state[f"{_PREFIX}plan_filename"],
                            source=plan_source,
                        )
                        if offline_replay
                        else _start_realtime_run(
                            st.session_state[f"{_PREFIX}plan_raw"],
                            st.session_state[f"{_PREFIX}plan_filename"],
                            speed=_SPEED_FACTORS[st.session_state[f"{_PREFIX}speed"]],
                            source=plan_source,
                        )
                    )
                    st.session_state[f"{_PREFIX}runtime"] = created
                    created.start()
                    st.session_state[f"{_PREFIX}running"] = True
                    st.session_state[_OPERATION_REPLAY_CURSOR_KEY] = 0
                    st.session_state[_RUN_EPOCH_KEY] += 1
                    st.session_state[f"{_PREFIX}settings"] = False
                st.rerun()

    if runtime is None and not st.session_state[f"{_PREFIX}settings"]:
        if st.button(
            "开始后端完整计算" if offline_replay else "使用当前计划开始全自动仿真",
            type="primary",
            icon=":material/play_arrow:",
        ):
            with runtime_lock:
                active = (
                    _start_offline_run(
                        st.session_state[f"{_PREFIX}plan_raw"],
                        st.session_state[f"{_PREFIX}plan_filename"],
                        source=plan_source,
                    )
                    if offline_replay
                    else _start_realtime_run(
                        st.session_state[f"{_PREFIX}plan_raw"],
                        st.session_state[f"{_PREFIX}plan_filename"],
                        speed=_SPEED_FACTORS[st.session_state[f"{_PREFIX}speed"]],
                        source=plan_source,
                    )
                )
                active.start()
                st.session_state[f"{_PREFIX}runtime"] = active
                st.session_state[f"{_PREFIX}running"] = True
                st.session_state[_OPERATION_REPLAY_CURSOR_KEY] = 0
                st.session_state[_RUN_EPOCH_KEY] += 1
            st.rerun()

    if not st.session_state[f"{_PREFIX}settings"]:
        render_stage = (
            _render_warehouse_stage
            if offline_replay and snapshot.get("replay_ready")
            else _render_running_warehouse_stage
        )
        render_stage(
            render_viewer=render_viewer,
            execution_mode=execution_mode,
            planned_event_count=int(planned_counts.get("events") or 0),
        )


__all__ = ["render_full_auto_simulation_console"]
