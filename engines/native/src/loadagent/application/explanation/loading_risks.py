"""Low-noise risk view from recorded final checks and actual loading prefixes.

No solver calls, writes, pauses or approvals. Raw statuses stay intact. Business
advisories never enter the piece safety queue. Missing data is not a green pass.
"""

from copy import deepcopy
from hashlib import sha256
import json

from src.loadagent.domain.loading_prefix_risks import prefix_risk_index
from src.loadagent.exports.rule_risk_report import RULE_CATALOG, build_rule_risk_report

CONTRACT = "loadagent-loading-risk-v1"
ADVISORY_RULES = {"R009", "R011"}


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )


def digest(value):
    return sha256(canonical(value).encode("utf-8")).hexdigest()


def _card(source, rid, ids, problem, *, raw_status, evaluation_scope, evidence=None):
    catalog = RULE_CATALOG[rid]
    classification = (
        "BLOCKING_FACT" if raw_status == "fail" and catalog["hard_rule"] else "CHECK_REQUIRED"
    )
    identity = {
        "source": source,
        "rule_id": rid,
        "cargo_ids": sorted(ids),
        "evaluation_scope": evaluation_scope,
        "evidence": evidence or problem,
    }
    return {
        "risk_id": "RISK-" + digest(identity)[:24],
        "vehicle_id": source["vehicle_id"],
        "cargo_ids": sorted(ids),
        "rule_id": rid,
        "rule_name": catalog["rule_name"],
        "classification": classification,
        "raw_status": raw_status,
        "severity": catalog["severity"],
        "evaluation_scope": evaluation_scope,
        "description": str(problem)[:1500],
        "impact": catalog["operational_impact"],
        "action_code": catalog["recommended_action_code"],
        "checks": [
            catalog["recommended_action"],
            "核对对应货物、车厢位置与实际状态；不能仅凭仿真画面确认检查通过。",
        ],
        "evidence_hash": digest(identity["evidence"]),
        "resolution": "NO_HUMAN_CLEARANCE_RECORDED",
    }


def build_loading_risk_view(snapshot, model):
    """Build a deterministic view. model and snapshot are never mutated."""
    run_id = snapshot["run_id"]
    cards, unknowns, advisories = [], [], []
    by_vehicle = {v["vehicle_id"]: v for v in model["vehicles"]}
    for op in (snapshot.get("operations") or {}).get("vehicles", []):
        vehicle = by_vehicle.get(op["vehicle_id"])
        if vehicle is None:
            raise ValueError("risk_projection_vehicle_missing")
        boxes = sorted(
            vehicle.get("boxes", []), key=lambda b: (int(b.get("load_seq", 0)), b["cargo_id"])
        )
        if not boxes:
            continue
        plan_key = op.get("plan_key")
        geometry = {
            k: vehicle.get(k)
            for k in ("inner_length_cm", "inner_width_cm", "inner_height_cm", "max_weight_kg")
        }
        geometry["boxes"] = [
            {
                k: b.get(k)
                for k in (
                    "cargo_id",
                    "load_seq",
                    "x",
                    "y",
                    "z",
                    "dim_x",
                    "dim_y",
                    "dim_z",
                    "weight_kg",
                )
            }
            for b in boxes
        ]
        source = {
            "run_id": run_id,
            "vehicle_id": op["vehicle_id"],
            "plan_key": plan_key,
            "geometry_hash": digest(geometry),
        }
        known_ids = {b["cargo_id"] for b in boxes}
        loaded = list(op.get("loaded_cargo_ids") or [])
        active = (op.get("active_load") or {}).get("cargo_id")
        relevant = set(loaded) | ({active} if active else set())
        if not relevant <= known_ids:
            raise ValueError("risk_cargo_not_in_vehicle")
        notices = []
        missing = [
            k
            for k in ("category", "shape", "weight_kg")
            if any(b.get(k) in (None, "") for b in boxes)
        ]
        if missing:
            notices.append(
                "必要资料不完整：" + "、".join(missing) + "；分类、承载与固定措施不能由模型补造。"
            )
        if any(
            vehicle.get(k) is None
            for k in ("inner_length_cm", "inner_width_cm", "inner_height_cm", "max_weight_kg")
        ):
            notices.append("车厢边界或额定载重资料缺失，相关前缀检查未完成。")
        expected = [b["cargo_id"] for b in boxes]
        prefix_matches = loaded == expected[: len(loaded)] and (
            active is None or active == next(iter(expected[len(loaded) :]), None)
        )
        if not prefix_matches:
            notices.append("实际已装/在装装序与保存方案不一致，前缀检查未评估；不能标为通过。")
        else:
            try:
                for step, rid, ids, problem in prefix_risk_index(canonical(geometry)):
                    if step <= len(loaded) + bool(active):
                        cards.append(
                            _card(
                                source,
                                rid,
                                ids,
                                problem,
                                raw_status="info" if rid == "R010" else "fail",
                                evaluation_scope="loading_prefix",
                                evidence={"step": step, "problem": problem},
                            )
                        )
            except (ValueError, TypeError, KeyError):
                notices.append("前缀几何或装序资料无效，相关检查未评估；请核对原始记录。")
        lane = op.get("lane", "")
        batches = (snapshot.get("sessions", {}).get(lane) or {}).get("dispatches", [])
        batch = next(
            (d for d in batches if plan_key and plan_key.startswith(f"{lane}/{d['dispatch_id']}/")),
            None,
        )
        if batch is None:
            notices.append("对应批次规则证据未记录，不能从几何图推断完整安全结论。")
        else:
            solver_id = plan_key[len(f"{lane}/{batch['dispatch_id']}/") :]
            raw = (batch.get("deep_check") or {}).get("post_check") or []
            report = build_rule_risk_report(raw, evaluation_scope="final_placements")
            for row in report:
                rid, status = row["rule_id"], row["status"]
                if status in {"pass", "not_applicable"}:
                    continue
                if status == "not_evaluated":
                    notices.append("部分最终后检规则未评估；未评估不等于通过。")
                    continue
                violations = [
                    v
                    for v in row["evidence"]
                    if v.get("vehicle_id") in (None, solver_id)
                    or solver_id in (v.get("vehicle_ids") or [])
                ]
                for violation in violations:
                    local = build_rule_risk_report(
                        {"rule_id": rid, "status": row["raw_status"], "violations": [violation]}
                    )
                    entity = next(r for r in local if r["rule_id"] == rid)
                    ids = [
                        f"{lane}/{cid}"
                        for cid in entity["cargo_ids"]
                        if f"{lane}/{cid}" in known_ids
                    ]
                    if entity["cargo_ids"] and not ids:
                        continue
                    if ids and not relevant.intersection(ids):
                        continue
                    if not ids and status == "manual_review":
                        notices.append(
                            "规则资料不足或人工复核范围未明确："
                            + str(violation.get("problem", row["rule_name"]))
                        )
                        continue
                    card = _card(
                        source,
                        rid,
                        ids,
                        violation.get("problem", row["risk_description"]),
                        raw_status=row["raw_status"],
                        evaluation_scope="final_placements",
                        evidence=violation,
                    )
                    if rid in ADVISORY_RULES:
                        card["classification"] = "ADVISORY"
                        advisories.append(card)
                    elif row["hard_rule"] or ids or rid == "R008":
                        cards.append(card)
                    else:
                        notices.append("风险作用范围未明确：" + row["rule_name"])
        if notices:
            unknowns.append(
                {
                    "vehicle_id": op["vehicle_id"],
                    "classification": "KNOWN_UNKNOWN",
                    "description": "；".join(dict.fromkeys(notices)),
                    "cargo_ids": [],
                    "source": source,
                }
            )
    # Same cause from final and prefix remains distinguishable; no polling duplicates.
    cards = list({c["risk_id"]: c for c in cards}.values())
    cards.sort(
        key=lambda c: (
            c["classification"] != "BLOCKING_FACT",
            c["vehicle_id"],
            c["rule_id"],
            c["risk_id"],
        )
    )
    view = {
        "contract_version": CONTRACT,
        "run_id": run_id,
        "source": {
            "mode": "realtime",
            "run_id": run_id,
            "seq": snapshot.get("seq", 0),
            "operation_revision": (snapshot.get("operations") or {}).get("revision", 0),
        },
        "cards": cards,
        "unknowns": unknowns,
        "advisories": advisories,
        "evaluated_prefix_rules": ["R001", "R002", "R003", "R010"],
        "boundary": "算法与仿真证据；几何支撑不等于承载认证，未接入现场绑扎/扫码确认，不是发车批准。",
        "release_allowed": False,
    }
    view["fingerprint"] = digest(view)
    return deepcopy(view)
