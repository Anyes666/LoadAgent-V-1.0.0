"""Read-only, reproducible completed-display artifacts bound to a frozen source file."""

from __future__ import annotations
import base64
import gzip
from hashlib import sha256
import json
from io import BytesIO
from pathlib import Path

ARTIFACT_VERSION = "loadagent-completed-display-v2"


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def has_wal_frames(database: Path) -> bool:
    wal = Path(str(database) + "-wal")
    try:
        return wal.stat().st_size > 0
    except FileNotFoundError:
        return False


def artifact_path(database: Path, run_id: str) -> Path:
    return (
        database.parent
        / "completed_replay_artifacts"
        / (sha256(run_id.encode()).hexdigest()[:24] + ".json")
    )


def artifact_digest(body: dict) -> str:
    return sha256(
        json.dumps(
            body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def read_completed_artifact(path: Path, database: Path, run_id: str) -> dict:
    # A changing WAL file cannot be identified by hashing the main file alone.
    if has_wal_frames(database):
        raise RuntimeError("replay_artifact_wal_source_requires_consistent_rebuild")
    if path.stat().st_size > 40 * 1024 * 1024:
        raise RuntimeError("replay_artifact_file_budget_exceeded")
    body = json.loads(path.read_text(encoding="utf-8"))
    checksum = body.pop("artifact_sha256", None)
    if checksum != artifact_digest(body):
        raise RuntimeError("replay_artifact_checksum_mismatch")
    if body.get("artifact_version") != ARTIFACT_VERSION or body.get("simulation_run_id") != run_id:
        raise RuntimeError("replay_artifact_identity_mismatch")
    if body.get("source_file_sha256") != file_sha256(database):
        raise RuntimeError("replay_artifact_source_changed")
    envelope = body["transport"]
    if envelope.get("simulation_run_id") != run_id or envelope.get(
        "latest_fact_sha256"
    ) != body.get("latest_fact_sha256"):
        raise RuntimeError("replay_artifact_transport_identity_mismatch")
    with gzip.GzipFile(
        fileobj=BytesIO(base64.b64decode(envelope["gzip_base64"], validate=True))
    ) as handle:
        raw = handle.read(25 * 1024 * 1024 + 1)
    if (
        len(raw) != envelope["uncompressed_bytes"]
        or sha256(raw).hexdigest() != envelope["payload_sha256"]
    ):
        raise RuntimeError("replay_artifact_payload_mismatch")
    if len(raw) > 25 * 1024 * 1024:
        raise RuntimeError("replay_artifact_size_budget_exceeded")
    if has_wal_frames(database):
        raise RuntimeError("replay_artifact_source_changed_during_read")
    return body
