"""Streamlit v2 bridge for the locally bundled LoadAgent Three.js viewer."""

from __future__ import annotations

from typing import Any, Mapping

import streamlit as st
from packaging.version import Version

from src.loadagent.exports.viewer_assets import loading_viewer_assets


def build_loading_viewer_payload(*args, **kwargs):
    from src.loadagent.exports.loading_visualization import build_loading_viewer_payload as build

    return build(*args, **kwargs)


def _require_supported_streamlit(version: str) -> None:
    if Version(version) < Version("1.58.0"):
        raise RuntimeError("streamlit_1_58_or_newer_required")


def _component_renderer():
    _require_supported_streamlit(st.__version__)
    if not hasattr(st.components, "v2"):
        raise RuntimeError("streamlit_1_58_or_newer_required")
    assets = loading_viewer_assets()
    return st.components.v2.component(
        "loadagent_loading_viewer",
        css=assets["viewer.css"],
        js=assets["component.js"],
    )


def render_loading_viewer(
    model: dict,
    vehicle_id: str | None = None,
    *,
    key: str,
    report_identity: Mapping[str, Any] | None = None,
    include_all_vehicles: bool = False,
    compact_replay: bool = False,
    on_vehicle_selected_change=None,
    dashboard: Mapping[str, Any] | None = None,
    on_order_selected_change=None,
    on_report_requested_change=None,
    on_action_requested_change=None,
    on_replay_cursor_change=None,
    operation_replay: Mapping[str, Any] | None = None,
    replay_mode: str = "LIVE_FOLLOW",
    live_scene: Mapping[str, Any] | None = None,
    agent_answer=None,
    on_agent_request_change=None,
):
    """Mount one viewer instance; all high-frequency controls stay in JS."""
    payload = build_loading_viewer_payload(
        model,
        vehicle_id,
        report_identity=report_identity,
        include_all_vehicles=include_all_vehicles,
        dashboard=dashboard,
    )
    payload["surface"] = "streamlit"
    if live_scene is not None:
        if operation_replay is not None:
            raise ValueError("live_scene_and_operation_replay_are_exclusive")
        payload["live_scene"] = dict(live_scene)
        if agent_answer is not None:
            payload["live_scene"]["agent_answer"] = agent_answer
    if operation_replay is not None:
        if replay_mode not in {"LIVE_FOLLOW", "AUDIT_REPLAY"}:
            raise ValueError("operation_replay_mode_invalid")
        payload["operation_replay"] = dict(operation_replay)
        payload["replay_mode"] = replay_mode
    payload["streamlit_events"] = {
        "vehicle_selected": on_vehicle_selected_change is not None,
        "order_selected": on_order_selected_change is not None,
        "report_requested": on_report_requested_change is not None,
        "action_requested": on_action_requested_change is not None,
        "replay_cursor": on_replay_cursor_change is not None,
    }
    if compact_replay:
        from src.loadagent.exports.replay_transport import pack_replay_payload

        payload = pack_replay_payload(payload)
    component_args = {
        "key": key,
        "data": payload,
        "width": "stretch",
        "height": "content",
    }
    if on_vehicle_selected_change is not None:
        component_args["on_vehicle_selected_change"] = on_vehicle_selected_change
    if on_order_selected_change is not None:
        component_args["on_order_selected_change"] = on_order_selected_change
    if on_report_requested_change is not None:
        component_args["on_report_requested_change"] = on_report_requested_change
    if on_action_requested_change is not None:
        component_args["on_action_requested_change"] = on_action_requested_change
    if on_replay_cursor_change is not None:
        component_args["on_replay_cursor_change"] = on_replay_cursor_change
    if on_agent_request_change is not None:
        component_args["on_agent_request_change"] = on_agent_request_change
    return _component_renderer()(
        **component_args,
    )


def render_completed_replay_artifact(
    transport: dict, *, key: str, agent_answer=None, on_agent_request_change=None
):
    """Display a prevalidated artifact; playback and vehicle selection stay in the browser."""
    import base64
    import gzip
    from hashlib import sha256
    import json

    if transport.get("contract") == "candidate-replay-transport-v1":
        raw = json.dumps(
            transport, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
        if len(raw) > 64 * 1024 * 1024:
            raise ValueError("完整回放传输超过候选64MiB预算；未截断观察点")
        transport = {
            "precompute_replay": "candidate-replay-gzip-v1",
            "run_id": transport["run_id"],
            "uncompressed_bytes": len(raw),
            "payload_sha256": sha256(raw).hexdigest(),
            "gzip_base64": base64.b64encode(gzip.compress(raw, mtime=0)).decode("ascii"),
        }
    if agent_answer is not None:
        transport = {**transport, "agent_answer": agent_answer}
    args = {"key": key, "data": transport, "width": "stretch", "height": "content"}
    if on_agent_request_change is not None:
        args["on_agent_request_change"] = on_agent_request_change
    return _component_renderer()(**args)
