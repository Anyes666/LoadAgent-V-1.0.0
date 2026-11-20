"""Read-only archive access. Deliberately has no runtime/driver/solver dependency."""

from datetime import datetime
import json
from pathlib import Path
import base64
import gzip
from hashlib import sha256

from src.loadagent.exports.precompute_archive import (
    read,
    readonly,
    validate,
    observation_encoding,
    decode_content,
    canonical,
    MAX_DECODED_BYTES,
    share_content,
)

SEGMENT_FRAMES = 32
SEGMENT_BYTES = 2 * 1024 * 1024


class ReplayReader:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.manifest = validate(self.directory)
        self.encoding = observation_encoding(self.manifest)

    def index(self, *, artifact_fingerprint):
        plan = read(self.directory / "input-plan.json")
        warehouse = (
            plan.get("generation", {}).get("warehouse_profile")
            if plan.get("generation", {}).get("kind") in {
                "SYNTHETIC_FIXED_WAREHOUSE_V1", "IMPORTED_WAREHOUSE_FLEET_V1"
            }
            else None
        )
        attention = None
        conn = readonly(self.directory / "archive.sqlite3")
        try:
            rows = conn.execute(
                "SELECT seq,business_at,geometry_version,event_seq FROM observations ORDER BY seq"
            )
            observations = [
                {
                    "observation_seq": seq,
                    "at": at,
                    "geometry_version": geo,
                    "applied_event_seq": event,
                }
                for seq, at, geo, event in rows
            ]
            if warehouse:
                blob, checksum = conn.execute(
                    "SELECT content,content_sha256 FROM observations ORDER BY seq DESC LIMIT 1"
                ).fetchone()
                terminal = decode_content(blob, self.encoding, checksum)
                starts = [
                    v["loading_started_at"]
                    for v in terminal["ledger"]["vehicles"]
                    if v.get("loading_started_at")
                ]
                attention = min(starts, key=datetime.fromisoformat) if starts else None
        finally:
            conn.close()
        return {
            "contract": "candidate-replay-index-v2",
            "warehouse_context": warehouse,
            "loading_attention_at": attention,
            "run_id": self.manifest["run_id"],
            "start": self.manifest["start"],
            "end": self.manifest["end"],
            "artifact_fingerprint": artifact_fingerprint,
            "observations": observations,
            "geometry_versions": list(read(self.directory / "geometry.json")["versions"]),
            "segment_frame_limit": SEGMENT_FRAMES,
            "segment_byte_limit": SEGMENT_BYTES,
        }

    def segment(self, *, first_seq, request_id, artifact_fingerprint):
        if type(first_seq) is not int or not 1 <= first_seq <= self.manifest["cutoff_seq"]:
            raise ValueError("帧段起点无效；不回落到首尾帧")
        if type(request_id) is not int or request_id < 0:
            raise ValueError("帧段请求代次无效")
        from src.loadagent.application.explanation.replay_adapter import replay_risk_view

        packet = {
            "contract": "candidate-replay-transport-v2",
            "run_id": self.manifest["run_id"],
            "start": self.manifest["start"],
            "end": self.manifest["end"],
            "geometry_versions": list(read(self.directory / "geometry.json")["versions"]),
            "frames": [],
            "loading_risk_views": {},
        }
        size = len(canonical(packet))
        conn = readonly(self.directory / "archive.sqlite3")
        try:
            rows = conn.execute(
                "SELECT seq,business_at,geometry_version,event_seq,content,content_sha256 "
                "FROM observations WHERE seq>=? ORDER BY seq LIMIT ?",
                (first_seq, SEGMENT_FRAMES),
            )
            for seq, at, ref, event, blob, checksum in rows:
                frame = {
                    "observation_seq": seq,
                    "at": at,
                    "geometry_version": ref,
                    "applied_event_seq": event,
                    **decode_content(blob, self.encoding, checksum),
                }
                risks = replay_risk_view(frame, packet["run_id"])
                frame["payload"]["live_scene"]["loading_risk_ref"] = risks["fingerprint"]
                frame = share_content(frame)
                addition = len(canonical(frame)) + len(canonical(risks)) + 128
                if size + addition > SEGMENT_BYTES - 1024:
                    if not packet["frames"]:
                        raise ValueError("单观察点超过2MiB帧段预算；未截断事实")
                    break
                packet["frames"].append(frame)
                packet["loading_risk_views"][risks["fingerprint"]] = risks
                size += addition
        finally:
            conn.close()
        data = {
            "contract": "candidate-replay-segment-v2",
            "artifact_fingerprint": artifact_fingerprint,
            "request_id": request_id,
            "first_seq": first_seq,
            "last_seq": packet["frames"][-1]["observation_seq"],
            "packet": packet,
        }
        raw = canonical(data)
        if len(raw) > SEGMENT_BYTES:
            raise ValueError("帧段超过2MiB预算；未截断事实")
        return {
            "precompute_replay": "candidate-replay-gzip-v1",
            "run_id": packet["run_id"],
            "uncompressed_bytes": len(raw),
            "payload_sha256": sha256(raw).hexdigest(),
            "gzip_base64": base64.b64encode(gzip.compress(raw, mtime=0)).decode("ascii"),
        }

    def at(self, business_at, *, request_id=0):
        from src.loadagent.application.realtime.calendar_plan import timestamp

        target = timestamp(business_at)
        start, end = (datetime.fromisoformat(self.manifest[k]) for k in ("start", "end"))
        if target.tzinfo is None or not start <= target <= end:
            raise ValueError("回放时刻超出观察区间或缺时区")
        conn = readonly(self.directory / "archive.sqlite3")
        try:
            row = conn.execute(
                "SELECT seq,business_at,geometry_version,event_seq,content,content_sha256 FROM observations WHERE at_epoch<=? ORDER BY at_epoch DESC LIMIT 1",
                (target.timestamp(),),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            raise ValueError("首观察点缺失；不使用终态补造过去")
        seq, at, ref, event_seq, content, checksum = row
        return {
            "run_id": self.manifest["run_id"],
            "playback_business_at": target.isoformat(),
            "observation_at": at,
            "observation_seq": seq,
            "applied_event_seq": event_seq,
            "geometry_version": ref,
            "seek_request_id": request_id,
            **decode_content(content, self.encoding, checksum),
        }

    def transport(self, *, loading_attention=False):
        packet = {
            "contract": "candidate-replay-transport-v1",
            "start": self.manifest["start"],
            "end": self.manifest["end"],
            "run_id": self.manifest["run_id"],
            "geometry_versions": list(read(self.directory / "geometry.json")["versions"]),
            "frames": [],
        }
        if loading_attention:
            from src.loadagent.application.explanation.replay_adapter import replay_risk_view

            packet["loading_risk_views"] = {}
        size = len(canonical(packet))
        conn = readonly(self.directory / "archive.sqlite3")
        try:
            rows = conn.execute(
                "SELECT seq,business_at,geometry_version,event_seq,content,content_sha256 FROM observations ORDER BY seq"
            )
            for seq, at, ref, event_seq, blob, checksum in rows:
                frame = {
                    "observation_seq": seq,
                    "at": at,
                    "geometry_version": ref,
                    "applied_event_seq": event_seq,
                    **decode_content(blob, self.encoding, checksum),
                }
                if loading_attention:
                    risks = replay_risk_view(frame, packet["run_id"])
                    frame["payload"]["live_scene"]["loading_risk_ref"] = risks["fingerprint"]
                    if risks["fingerprint"] not in packet["loading_risk_views"]:
                        size += len(canonical(risks)) + 68
                        if size > MAX_DECODED_BYTES:
                            raise ValueError("旧版完整回放传输超过64MiB；请使用有界帧段")
                        packet["loading_risk_views"][risks["fingerprint"]] = risks
                size += len(canonical(frame)) + 1
                if size > MAX_DECODED_BYTES:
                    raise ValueError("旧版完整回放传输超过64MiB；请使用有界帧段")
                packet["frames"].append(frame)
        finally:
            conn.close()
        return packet

    def agent_evidence(
        self, at, *, job_id, artifact_fingerprint, vehicle_id=None, temporal_scope="current"
    ):
        from src.loadagent.application.explanation.replay_adapter import replay_agent_evidence

        if temporal_scope == "terminal":
            at = self.manifest["end"]
        frame = self.at(at)
        return replay_agent_evidence(
            frame,
            run_id=self.manifest["run_id"],
            job_id=job_id,
            artifact_fingerprint=artifact_fingerprint,
            vehicle_id=vehicle_id,
            temporal_scope=temporal_scope,
        )
