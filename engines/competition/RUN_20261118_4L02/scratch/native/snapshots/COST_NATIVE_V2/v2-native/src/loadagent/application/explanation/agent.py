"""Evidence-bound read-only explanation agent shared by live and archive adapters.

The optional model selects verified claims and a read-only query, not business
values, severity, actions or approvals. Local evidence rendering is authoritative.
"""

from copy import deepcopy
import re

from .loading_risks import CONTRACT as RISK_CONTRACT, digest

CONTRACT = "loadagent-loading-agent-evidence-v1"
ANSWER_VERSION = "loading-agent-answer-v1"
QUERIES = ("summary", "progress", "risks", "checks", "waiting", "boundary", "unsupported")
COUNT_KEYS = ("arrived", "pending", "queued", "loading", "loaded", "departed")
BOUNDARY = "这里只解释已记录的算法／仿真事实，不是现场装车确认或发车批准；承载、绑扎及设备状态仍需现场证据。"


def build_agent_evidence(*, scope, risk_view, counts, waiting=None, observed_at=None):
    if scope.get("mode") not in {"realtime", "precompute"} or scope.get("run_id") != risk_view.get(
        "run_id"
    ):
        raise ValueError("agent_scope_mismatch")
    if risk_view.get("contract_version") != RISK_CONTRACT:
        raise ValueError("agent_risk_contract_invalid")
    unsigned = {k: v for k, v in risk_view.items() if k != "fingerprint"}
    if digest(unsigned) != risk_view.get("fingerprint"):
        raise ValueError("agent_risk_fingerprint_mismatch")
    if set(counts) != set(COUNT_KEYS) or any(
        type(counts[k]) is not int or counts[k] < 0 for k in COUNT_KEYS
    ):
        raise ValueError("agent_counts_invalid")
    if counts["arrived"] != sum(counts[k] for k in COUNT_KEYS[1:]):
        raise ValueError("agent_counts_conservation")
    evidence = {
        "contract_version": CONTRACT,
        "scope": deepcopy(scope),
        "observed_at": observed_at,
        "facts": {
            "counts": deepcopy(counts),
            "risk_view": deepcopy(risk_view),
            "waiting": deepcopy(waiting or []),
        },
    }
    evidence["fingerprint"] = digest(evidence)
    return evidence


def realtime_agent_evidence(calendar_evidence, *, projection_risks):
    from src.loadagent.application.realtime.calendar_evidence import verify_evidence

    if not verify_evidence(calendar_evidence):
        raise ValueError("calendar_evidence_fingerprint_mismatch")
    facts = calendar_evidence["facts"]
    selected = facts["vehicle_id"]
    risks = deepcopy(projection_risks)
    if selected:
        for key in ("cards", "unknowns", "advisories"):
            risks[key] = [r for r in risks[key] if r["vehicle_id"] == selected]
        risks["fingerprint"] = digest({k: v for k, v in risks.items() if k != "fingerprint"})
    ops = [v["operation"] for v in facts["vehicles"]]
    assigned = {c for v in ops for c in v.get("cargo_ids", [])}
    loaded = {c for v in ops for c in v.get("loaded_cargo_ids", [])}
    departed = {c for v in ops if v["state"] == "DISPATCHED" for c in v.get("loaded_cargo_ids", [])}
    loading = {(v.get("active_load") or {}).get("cargo_id") for v in ops} - {None}
    if not departed <= loaded <= assigned or loading & loaded or not loading <= assigned:
        raise ValueError("agent_operation_conservation")
    if selected:
        arrived = len(assigned)
    else:
        arrived = sum(
            int(r["payload"]["quantity"])
            for r in facts["rows"]
            if r.get("accepted_at") and r["kind"] == "ORDER_ARRIVAL"
        )
    counts = {
        "arrived": arrived,
        "pending": arrived - len(assigned),
        "queued": len(assigned - loaded - loading),
        "loading": len(loading),
        "loaded": len(loaded - departed),
        "departed": len(departed),
    }
    waiting = []
    lanes = {v["lane"] for v in ops} if selected else set(facts.get("lane_status", {}))
    for lane, state in facts.get("lane_status", {}).items():
        status = state.get("matching_status") or {}
        if lane in lanes and status.get("pending_piece_count", 0) > 0:
            waiting.append(
                {
                    "reason_code": status.get("reason_code", "not_recorded"),
                    "detail": status.get("waiting_reason_detail")
                    or "后台未记录具体原因，不能推断缺货或规则通过。",
                }
            )
    return build_agent_evidence(
        scope={
            "mode": "realtime",
            "run_id": facts["run_id"],
            "vehicle_id": selected,
            "source_fingerprint": calendar_evidence["fingerprint"],
            "seq": facts["seq"],
            "operation_revision": facts["operation_revision"],
        },
        risk_view=risks,
        counts=counts,
        waiting=waiting,
        observed_at=calendar_evidence["observed_at"],
    )


def _question_intent(question, previous_query):
    if any(
        w in question
        for w in ("帮我修改", "替我", "自动发车", "批准", "执行", "重算", "删除", "写SQL")
    ):
        return "unsupported"
    if any(w in question for w in ("风险", "支撑", "碰撞", "超载", "危险", "固定", "绑扎", "检查")):
        return "checks" if any(w in question for w in ("怎么", "检查", "人工")) else "risks"
    if any(w in question for w in ("为什么", "等待", "没装", "待配", "原因")):
        return "waiting"
    if any(w in question for w in ("多少", "进度", "装了", "已装", "发走", "状态")):
        return "progress"
    if any(w in question for w in ("边界", "现场", "真实", "安全吗", "可以发车")):
        return "boundary"
    if (
        any(w in question for w in ("简单", "没听懂", "刚才", "什么意思", "详细"))
        and previous_query in QUERIES
    ):
        return previous_query
    return (
        "summary" if any(w in question for w in ("总结", "解读", "概况", "情况")) else "unsupported"
    )


def _catalog(evidence, risk_id):
    fp = evidence["fingerprint"]
    facts = evidence["facts"]
    counts, risks = facts["counts"], facts["risk_view"]
    entries = []

    def add(kind, path, text, safe, *, required=False):
        claim = {
            "claim_id": "C" + str(len(entries) + 1),
            "kind": kind,
            "text": text,
            "citation": {"fingerprint": fp, "source_path": path},
            "required": required,
            "safe_summary": safe,
        }
        entries.append(claim)

    add(
        "progress",
        "facts.counts",
        f"在当前所选范围，到场{counts['arrived']}件：待配{counts['pending']}件、待装{counts['queued']}件、在装{counts['loading']}件、已装未离场{counts['loaded']}件、已离场{counts['departed']}件。已离场与已装未离场分开计数。",
        {"counts": counts},
    )
    cards = [c for c in risks["cards"] if risk_id is None or c["risk_id"] == risk_id]
    if not cards:
        add(
            "risks",
            "facts.risk_view.cards",
            "当前范围无已记录逐件风险。这个结论仅限已覆盖检查，不代表现场承载、绑扎和实装已验证。",
            {"piece_risk_count": 0},
        )
    for index, card in enumerate(cards):
        from src.loadagent.exports.rule_risk_report import RULE_CATALOG

        standard = RULE_CATALOG[card["rule_id"]]
        label = "已证实硬问题" if card["classification"] == "BLOCKING_FACT" else "需要人工检查"
        scope = "装载前缀" if card["evaluation_scope"] == "loading_prefix" else "最终方案后检"
        add(
            "risks",
            "facts.risk_view.cards." + card["risk_id"],
            f"{label}｜{card['vehicle_id']}｜{'、'.join(card['cargo_ids']) or '车辆整体'}：{card['description']}（来源：{scope}，{card['rule_id']}）。",
            {
                "risk_ref": "risk_" + str(index + 1),
                "rule_id": card["rule_id"],
                "classification": card["classification"],
                "evaluation_scope": card["evaluation_scope"],
                "meaning": standard["risk_description"],
            },
            required=True,
        )
        add(
            "checks",
            "facts.risk_view.cards." + card["risk_id"] + ".checks",
            "人工检查："
            + "；".join(card["checks"])
            + "。未记录人工检查通过；点击已读不能消除规则证据。",
            {
                "rule_id": card["rule_id"],
                "action_code": card["action_code"],
                "approved_steps": [standard["recommended_action"]],
            },
            required=True,
        )
    for index, notice in enumerate(risks["unknowns"]):
        add(
            "risks",
            f"facts.risk_view.unknowns.{index}",
            "资料待补全｜" + notice["vehicle_id"] + "：" + notice["description"],
            {
                "classification": "KNOWN_UNKNOWN",
                "meaning": "必要资料或相应时点规则证据不足，不能推定通过",
            },
            required=True,
        )
    for index, reason in enumerate(facts["waiting"]):
        add(
            "waiting",
            f"facts.waiting.{index}",
            "已记录待配原因：" + reason["detail"],
            {"reason_code": reason["reason_code"]},
        )
    if not facts["waiting"]:
        add(
            "waiting",
            "facts.waiting",
            "此范围没有已保存的具体待配原因，不能仅凭件数补猜原因。",
            {"reason": "NOT_RECORDED"},
        )
    add(
        "boundary",
        "scope",
        BOUNDARY,
        {"execution_scope": "SIMULATION_ONLY", "release_allowed": False},
        required=True,
    )
    add(
        "unsupported",
        "scope",
        "我只能解释当前证据，不能修改坐标、执行调度或批准发车；没有记录的原因也不能补造。",
        {"read_only": True},
    )
    return entries


def explain_loading_evidence(
    evidence, question, *, provider=None, previous_query=None, risk_id=None
):
    if evidence.get("contract_version") != CONTRACT or digest(
        {k: v for k, v in evidence.items() if k != "fingerprint"}
    ) != evidence.get("fingerprint"):
        raise ValueError("agent_evidence_fingerprint_mismatch")
    if not isinstance(question, str) or not 0 < len(question.strip()) <= 800:
        raise ValueError("agent_question_length_invalid")
    if risk_id is not None and risk_id not in {
        c["risk_id"] for c in evidence["facts"]["risk_view"]["cards"]
    }:
        raise ValueError("agent_risk_scope_mismatch")
    query = "checks" if risk_id else _question_intent(question, previous_query)
    catalog = _catalog(evidence, risk_id)
    mode, error, calls = "LOCAL_GROUNDED", None, 0
    selected = []
    if provider is not None and query != "unsupported":
        # Only controlled words, claim summaries and numeric counters leave this layer.
        # No original question/history, entity IDs or violation free text are sent.
        hints = [
            w
            for w in (
                "为什么",
                "没装",
                "待配",
                "风险",
                "支撑",
                "检查",
                "人工",
                "进度",
                "多少",
                "简单",
                "详细",
                "总结",
                "碰撞",
                "超载",
                "绑扎",
                "现场",
            )
            if w in question
        ]
        payload = {
            "question": " ".join(hints) or query,
            "expected_query": query,
            "previous_query": previous_query if previous_query in QUERIES else None,
            "allowed_queries": list(QUERIES),
            "available_claims": [
                {
                    "claim_id": c["claim_id"],
                    "kind": c["kind"],
                    "required": c["required"],
                    "summary": c["safe_summary"],
                }
                for c in catalog
            ],
        }
        try:
            calls = 1
            plan = provider.propose_loading_answer(payload)
            if (
                not isinstance(plan, dict)
                or set(plan) != {"version", "query", "claim_ids", "style"}
                or plan["version"] != ANSWER_VERSION
                or plan["query"] not in QUERIES
                or plan["style"] not in {"plain", "simple", "detail"}
            ):
                raise ValueError("agent_provider_schema_invalid")
            ids = plan["claim_ids"]
            known = {c["claim_id"]: c for c in catalog}
            if (
                not isinstance(ids, list)
                or not ids
                or len(ids) > len(known)
                or any(not isinstance(i, str) or i not in known for i in ids)
                or len(ids) != len(set(ids))
            ):
                raise ValueError("agent_provider_claim_invalid")
            if plan["query"] != query:
                raise ValueError("agent_provider_query_mismatch")
            selected = [known[i] for i in ids]
            mode = "LLM_GROUNDED_CLAIMS"
        except Exception as exc:
            mode, error = "LOCAL_FALLBACK", type(exc).__name__
    kinds = {"progress", "risks", "boundary"} if query == "summary" else {query, "boundary"}
    if query in {"checks", "risks"}:
        kinds.update({"checks", "risks"})
    # Models cannot hide relevant safety facts, unknowns or the simulation boundary.
    # The local query owns completeness and order. Model selection cannot hide
    # a progress count or reorder safety facts between identical questions.
    selected = [c for c in catalog if c["kind"] in kinds]
    claims = [{k: deepcopy(v) for k, v in c.items() if k != "safe_summary"} for c in selected]
    return {
        "contract_version": ANSWER_VERSION,
        "scope": deepcopy(evidence["scope"]),
        "fingerprint": evidence["fingerprint"],
        "query": query,
        "mode": mode,
        "error_type": error,
        "llm_call_count": calls,
        "claims": claims,
        "text": "\n\n".join(c["text"] for c in claims),
        "release_allowed": False,
    }
