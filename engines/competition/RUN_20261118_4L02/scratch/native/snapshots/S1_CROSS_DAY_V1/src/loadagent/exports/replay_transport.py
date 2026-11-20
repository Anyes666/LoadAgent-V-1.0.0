"""Lossless completed-replay transport; authoritative facts remain in the archive."""

from __future__ import annotations
import base64
import gzip
from hashlib import sha256
import json

REPLAY_TRANSPORT_VERSION = "loadagent-completed-replay-gzip-v1"
MAX_REPLAY_BYTES = 25 * 1024 * 1024


def pack_replay_payload(payload: dict) -> dict:
    """Transmit every vehicle once, restoring only the duplicate flat boxes view in JS."""
    projection = payload.get("operation_replay") or {}
    if payload.get("replay_mode") != "AUDIT_REPLAY" or not projection.get("simulation_run_id"):
        raise ValueError("completed_replay_identity_required")
    vehicles = payload["vehicles"]
    boxes = [box for vehicle in vehicles for box in vehicle["boxes"]]
    if any(len(vehicle["boxes"]) != vehicle["totals"]["placed_count"] for vehicle in vehicles):
        raise ValueError("completed_replay_geometry_incomplete")
    if boxes != payload.get("boxes"):
        raise ValueError("completed_replay_flat_geometry_mismatch")
    body = {key: value for key, value in payload.items() if key != "boxes"}
    encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )
    if len(encoded) > MAX_REPLAY_BYTES:
        raise ValueError("completed_replay_size_budget_exceeded")
    return {
        "transport_version": REPLAY_TRANSPORT_VERSION,
        "simulation_run_id": projection["simulation_run_id"],
        "latest_fact_sha256": projection["latest_fact_sha256"],
        "uncompressed_bytes": len(encoded),
        "payload_sha256": sha256(encoded).hexdigest(),
        "gzip_base64": base64.b64encode(gzip.compress(encoded, compresslevel=3, mtime=0)).decode(
            "ascii"
        ),
    }
