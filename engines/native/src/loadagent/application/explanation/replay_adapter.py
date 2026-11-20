"""Derive read-only prefix evidence without writing or resealing an archive."""

from copy import deepcopy

from .agent import build_agent_evidence
from .loading_risks import build_loading_risk_view, digest


def replay_risk_view(frame, run_id):
    payload, ledger = frame["payload"], frame["ledger"]
    if payload["live_scene"]["run_id"] != run_id:
        raise ValueError("replay_agent_run_mismatch")
    vehicles = []
    for vehicle in payload["vehicles"]:
        boxes = deepcopy(
            vehicle.get("boxes")
            or [b for b in payload["boxes"] if b["vehicle_id"] == vehicle["vehicle_id"]]
        )
        vehicles.append(
            {
                **vehicle,
                "boxes": boxes,
                "max_weight_kg": vehicle.get("totals", {}).get("capacity_weight_kg"),
            }
        )
    snapshot = {
        "run_id": run_id,
        "seq": frame["applied_event_seq"],
        "operations": {"revision": frame["observation_seq"], "vehicles": ledger["vehicles"]},
        "sessions": {},
    }
    # Old payloads do not contain complete final post-check/category/SOP evidence.
    # Prefix geometry is evaluated, and missing final evidence is stated explicitly.
    risks = build_loading_risk_view(snapshot, {"vehicles": vehicles})
    risks["source"].update(
        mode="precompute",
        observation_seq=frame["observation_seq"],
        geometry_version=frame["geometry_version"],
    )
    risks["fingerprint"] = digest({k: v for k, v in risks.items() if k != "fingerprint"})
    return risks


def replay_agent_evidence(
    frame, *, run_id, job_id, artifact_fingerprint, vehicle_id=None, temporal_scope="current"
):
    if temporal_scope not in {"current", "terminal"}:
        raise ValueError("replay_agent_temporal_scope_invalid")
    risks = replay_risk_view(frame, run_id)
    counts = deepcopy(frame["ledger"]["counts"])
    if vehicle_id:
        op = next((v for v in frame["ledger"]["vehicles"] if v["vehicle_id"] == vehicle_id), None)
        if op is None:
            raise ValueError("replay_agent_vehicle_not_at_prefix")
        for key in ("cards", "unknowns", "advisories"):
            risks[key] = [r for r in risks[key] if r["vehicle_id"] == vehicle_id]
        risks["fingerprint"] = digest({k: v for k, v in risks.items() if k != "fingerprint"})
        assigned = len(op["cargo_ids"])
        loaded = len(op["loaded_cargo_ids"])
        active = int(bool(op.get("active_load")))
        departed = loaded if op["state"] == "DISPATCHED" else 0
        counts = {
            "arrived": assigned,
            "pending": 0,
            "queued": assigned - loaded - active,
            "loading": active,
            "loaded": loaded - departed,
            "departed": departed,
        }
    return build_agent_evidence(
        scope={
            "mode": "precompute",
            "run_id": run_id,
            "job_id": job_id,
            "artifact_fingerprint": artifact_fingerprint,
            "vehicle_id": vehicle_id,
            "temporal_scope": temporal_scope,
            "observation_seq": frame["observation_seq"],
            "applied_event_seq": frame["applied_event_seq"],
            "geometry_version": frame["geometry_version"],
            "business_at": frame.get("playback_business_at", frame.get("at")),
            "source_fingerprint": risks["fingerprint"],
        },
        risk_view=risks,
        counts=counts,
        observed_at=frame.get("observation_at", frame.get("at")),
    )
