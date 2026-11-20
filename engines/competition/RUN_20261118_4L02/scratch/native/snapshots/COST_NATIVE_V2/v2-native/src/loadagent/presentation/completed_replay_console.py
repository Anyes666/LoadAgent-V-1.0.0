"""Lightweight display of a prevalidated completed run; no runtime imports."""

from pathlib import Path
import streamlit as st
import json
import sqlite3


def render_prebuilt_replay(database: Path, run_id: str, *, render_viewer: bool = True) -> bool:
    from src.loadagent.exports.completed_replay_artifact import (
        artifact_path,
        read_completed_artifact,
    )
    from src.loadagent.presentation.loading_viewer_component import render_completed_replay_artifact

    path = artifact_path(database, run_id)
    if not path.is_file():
        return False
    try:
        artifact = read_completed_artifact(path, database, run_id)
    except (ValueError, KeyError, RuntimeError, OSError) as exc:
        st.error(f"预生成成果校验失败，已停止回放：{exc}")
        return True
    summary = artifact["summary"]
    st.caption("只读预生成成果 · 企业派生模拟 · 运行完成不等于货物全部发完")
    columns = st.columns(4)
    columns[0].metric("运行状态", "REPLAY_READY")
    columns[1].metric("日终 READY", f"{summary['ready_count']:,}")
    columns[2].metric(
        "已模拟发运", f"{summary['dispatch_count']} 车 / {summary['dispatched_count']:,} 件"
    )
    columns[3].metric("外部事件 / 动作", f"{summary['external_events']:,} / {summary['actions']:,}")
    st.caption("上方为日终摘要；画面内库存随事实游标更新。运营展示约5分钟，逐动作审计可随时切换。")
    if render_viewer:
        render_completed_replay_artifact(artifact["transport"], key="completed_warehouse_viewer")
    from src.loadagent.presentation.replay_evidence_chat import render_replay_evidence_chat

    render_replay_evidence_chat(database, run_id, artifact)
    with st.expander("源证据与日终摘要"):
        st.code(
            f"run={run_id}\nsource_file_sha256={artifact['source_file_sha256']}\nlatest_fact_sha256={artifact['latest_fact_sha256']}"
        )
        st.json(summary["final_summary"])
    render_dispatch_evidence(database, run_id)
    return True


def render_dispatch_evidence(database: Path, run_id: str) -> None:
    """Load original per-vehicle decision packages only on explicit audit access."""
    with st.expander("逐车决策、费用与货物证据"):
        st.caption(
            "费用按原决策包口径保存；情景参数不等于企业真实结算。读取证据不会执行求解或恢复尾补。"
        )
        key = "completed_dispatch_evidence"
        identity = (str(database.resolve()), run_id)
        if st.button("读取逐车决策与费用证据", key="completed_load_dispatch_evidence"):
            try:
                from src.loadagent.application.simulation.completed_replay import (
                    load_completed_replay,
                )

                evidence = load_completed_replay(database, run_id)
                st.session_state[key] = {
                    "identity": identity,
                    "dispatches": evidence["snapshot"]["dispatches"],
                }
            except (ValueError, KeyError, RuntimeError, OSError, sqlite3.Error) as exc:
                st.error(f"逐车证据校验失败：{exc}")
                return
        cached = st.session_state.get(key)
        if not cached or cached["identity"] != identity:
            return
        dispatches = cached["dispatches"]
        by_vehicle = {item["vehicle_instance_id"]: item for item in dispatches}
        if not by_vehicle:
            st.info("该运行没有发运事实")
            return
        selected = st.selectbox("证据车辆", list(by_vehicle), key="completed_evidence_vehicle")
        dispatch = by_vehicle[selected]
        st.json(dispatch, expanded=False)
        st.download_button(
            "下载该车原始决策与费用证据",
            json.dumps(dispatch, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8"),
            file_name=selected + "-dispatch-evidence.json",
            mime="application/json",
            key="completed_dispatch_download",
        )
