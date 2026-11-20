"""Read-only wall-calendar evidence; never a commercial decision or field release.

The presentation layer supplies the existing projection from the SAME snapshot.
The fingerprint covers facts only; observation time is metadata, not a fact version.
"""

from copy import deepcopy
from hashlib import sha256
import json

from src.loadagent.exports.rule_risk_report import build_rule_risk_report
from .calendar_business import business_facts

CONTRACT_VERSION = "loadagent-calendar-evidence-v1"


def canonical_bytes(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def verify_evidence(evidence):
    return (
        evidence.get("contract_version") == CONTRACT_VERSION
        and evidence.get("fingerprint") == sha256(canonical_bytes(evidence["facts"])).hexdigest()
    )


def build_calendar_evidence(snapshot, projection, *, vehicle_id=None):
    """Freeze run or arrived-vehicle evidence without solving or altering coordinates."""
    operations = snapshot.get("operations") or {}
    arrived = operations.get("vehicles") or []
    selected = [v for v in arrived if vehicle_id is None or v["vehicle_id"] == vehicle_id]
    if vehicle_id and not selected:
        raise ValueError("vehicle_not_arrived_or_not_in_run")
    plans = {}
    batches = {}
    for lane, session in snapshot["sessions"].items():
        cargo_orders = {
            f"{lane}/{cid}": f"{lane}/{o['order_id']}"
            for o in session.get("orders", [])
            for cid in o.get("cargo_ids", [])
        }
        for dispatch in session.get("dispatches", []):
            deep = dispatch.get("deep_check") or {}
            batch_key = (lane, dispatch["dispatch_id"])
            batches[batch_key] = {
                "lane": lane,
                "dispatch_id": dispatch["dispatch_id"],
                "safety_verified": bool(dispatch.get("safety_verified")),
                "rules": build_rule_risk_report(
                    deep.get("post_check") or [], evaluation_scope="dispatch_batch"
                ),
                "raw_post_check": deepcopy(deep.get("post_check") or []),
                "unplaced_records": deepcopy(deep.get("unplaced_records") or []),
                "errors": deepcopy(deep.get("errors") or []),
                "warnings": deepcopy(deep.get("warnings") or []),
            }
            groups = {}
            for record in deep.get("result_records") or []:
                groups.setdefault(str(record["vehicle_id"]), []).append(record)
            for solver_id, records in groups.items():
                key = f"{lane}/{dispatch['dispatch_id']}/{solver_id}"
                if key in plans:
                    raise ValueError("duplicate_plan_key")
                plans[key] = (batch_key, records, cargo_orders)
    vehicles, used = [], set()
    for operation in selected:
        key = operation.get("plan_key")
        record = {
            "operation": deepcopy(operation),
            "dispatch_id": None,
            "planned_records": [],
            "cargo_orders": {},
        }
        if key:
            if key not in plans:
                raise ValueError("plan_key_not_found")
            batch_key, records, cargo_orders = plans[key]
            if batch_key[0] != operation["lane"]:
                raise ValueError("plan_key_lane_mismatch")
            record.update(
                dispatch_id=batch_key[1],
                planned_records=deepcopy(records),
                cargo_orders={
                    f"{batch_key[0]}/{r['cargo_id']}": cargo_orders.get(
                        f"{batch_key[0]}/{r['cargo_id']}"
                    )
                    for r in records
                },
            )
            used.add(batch_key)
        vehicles.append(record)
    ids = {v["vehicle_id"] for v in selected}
    model = deepcopy(projection["model"])
    if model.get("trace_id") != snapshot["run_id"]:
        raise ValueError("projection_run_mismatch")
    model["vehicles"] = [v for v in model["vehicles"] if v["vehicle_id"] in ids]
    if {v["vehicle_id"] for v in model["vehicles"]} != ids:
        raise ValueError("projection_vehicle_mismatch")
    # Geometry/sequence must remain exactly those in the saved solver records.
    by_id = {v["vehicle_id"]: v for v in model["vehicles"]}
    for v in vehicles:
        op = v["operation"]
        lane = op["lane"]
        boxes = {b["cargo_id"]: b for b in by_id[op["vehicle_id"]]["boxes"]}
        if set(boxes) != {f"{lane}/{r['cargo_id']}" for r in v["planned_records"]}:
            raise ValueError("projection_cargo_mismatch")
        for r in v["planned_records"]:
            if any(
                boxes[f"{lane}/{r['cargo_id']}"].get(k) != r.get(k)
                for k in ("x", "y", "z", "dim_x", "dim_y", "dim_z", "orientation", "load_seq")
            ):
                raise ValueError("projection_geometry_mismatch")
    model["drawn_count"] = sum(len(v["boxes"]) for v in model["vehicles"])
    business = business_facts(snapshot)
    if vehicle_id and business.get("enabled"):
        business["vehicles"] = [v for v in business["vehicles"] if v["vehicle_id"] == vehicle_id]
        order_keys = {
            (a["actual_destination"], a["order_id"])
            for v in business["vehicles"]
            for a in v.get("allocation_rows", [])
        }
        business["orders"] = [
            r for r in business["orders"] if (r["actual_destination"], r["order_id"]) in order_keys
        ]
    facts = {
        "run_id": snapshot["run_id"],
        "vehicle_id": vehicle_id,
        "seq": snapshot["seq"],
        "operation_revision": operations.get("revision", 0),
        "operation_settings": deepcopy(operations.get("settings") or {}),
        "status": snapshot["status"],
        "reason": snapshot.get("reason", ""),
        "execution_scope": "SIMULATION_ONLY",
        "release_allowed": False,
        "time_mode": "WALL_CALENDAR",
        "timezone": "UTC+08:00",
        "time_scale": 1,
        "economics": snapshot.get("economics", "SIMULATION_FIXTURE_NOT_ENTERPRISE_CALIBRATED"),
        "vehicles": vehicles,
        "business": business,
        "model": model,
        "risk_batches": [batches[k] for k in sorted(used if vehicle_id else batches)],
        "rows": deepcopy(snapshot.get("rows") or []),
        "events": deepcopy(operations.get("events") or []),
        "lane_status": {
            lane: {
                **{k: deepcopy(s.get(k)) for k in ("matching_status", "decision_log", "pool")},
                "shadow_advice": deepcopy((snapshot.get("shadow_advice") or {}).get(lane)),
            }
            for lane, s in snapshot["sessions"].items()
        },
    }
    return {
        "contract_version": CONTRACT_VERSION,
        "observed_at": snapshot["server_now"],
        "fingerprint": sha256(canonical_bytes(facts)).hexdigest(),
        "facts": facts,
    }
