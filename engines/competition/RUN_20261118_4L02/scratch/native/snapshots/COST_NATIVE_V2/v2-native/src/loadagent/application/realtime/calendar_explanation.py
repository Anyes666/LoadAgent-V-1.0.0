"""Version-bound explanation. Providers select local templates, never supply facts."""

from src.loadagent.application.realtime.calendar_evidence import verify_evidence

TEMPLATES = ("identity", "progress", "risks", "boundary")


def explain_calendar_evidence(evidence, *, provider=None):
    if not verify_evidence(evidence):
        raise ValueError("evidence_fingerprint_mismatch")
    f = evidence["facts"]
    risks = [
        f"{b['lane']}/{b['dispatch_id']} {r['rule_id']} {r['status']}：{r['recommended_action']}"
        for b in f["risk_batches"]
        for r in b["rules"]
        if r["status"] in {"fail", "warning", "manual_review"}
    ]
    unknown = sum(r["status"] == "not_evaluated" for b in f["risk_batches"] for r in b["rules"])
    waiting = [v["operation"]["vehicle_id"] for v in f["vehicles"] if not v["dispatch_id"]]
    texts = {
        "identity": f"本解释仅适用于运行 {f['run_id']}、车辆范围 {f['vehicle_id'] or '全部到场车辆'}，证据 {evidence['fingerprint']}。冻结时间 {evidence['observed_at']}。",
        "progress": f"已到场车辆 {len(f['vehicles'])} 辆；原方案 {sum(len(v['planned_records']) for v in f['vehicles'])} 件，模拟已装 {sum(len(v['operation'].get('loaded_cargo_ids') or []) for v in f['vehicles'])} 件。未分配车辆：{'、'.join(waiting) or '无'}。未分配不等于规则通过，具体阻断以后台决策记录为准。",
        "risks": "批次后检风险："
        + ("；".join(risks) if risks else "未记录已评估风险，不能据此推定安全")
        + f"。未评估规则 {unknown} 项。",
        "boundary": "这是仿真快照解释，不是现场装车确认或发车批准，不构成企业收益结论。大模型只能选择本地文案的顺序，事实由确定性代码填入。运行事实变化后旧解释失效。",
    }
    # The provider still sees only template identifiers, never these backend facts.
    selected_lanes = (
        {v["operation"]["lane"] for v in f["vehicles"]}
        if f["vehicle_id"]
        else set(f.get("lane_status") or {})
    )
    blockers = [
        f"{lane}：{state['matching_status']['waiting_reason_detail']}"
        for lane, state in (f.get("lane_status") or {}).items()
        if lane in selected_lanes
        and isinstance(state.get("matching_status"), dict)
        and state["matching_status"].get("pending_piece_count", 0) > 0
        and (state.get("matching_status") or {}).get("waiting_reason_detail")
    ]
    if blockers:
        texts["progress"] += "\n后台待配原因：" + "；".join(blockers)
    order = list(TEMPLATES)
    mode = "LOCAL_TEMPLATE"
    error = None
    if provider is not None:
        try:
            response = provider.propose_expression_plan(
                {
                    "question": "解释当前实时运行的进度、风险与仿真边界",
                    "intent": "calendar_risk",
                    "audience": "operator",
                    "tone": "worker_plain",
                    "available_fact_roles": [],
                    "allowed_template_ids": list(TEMPLATES),
                    "required_template_ids": list(TEMPLATES),
                    "sentence_style": "brief",
                }
            )
            if (
                set(response) != {"version", "sentence_plans", "tone", "sentence_style"}
                or response["version"] != "expression-plan-v2"
                or response["tone"] != "worker_plain"
                or response["sentence_style"] != "brief"
            ):
                raise ValueError("invalid_expression_plan")
            plans = response["sentence_plans"]
            candidate = [p["template_id"] for p in plans]
            if (
                len(candidate) != len(TEMPLATES)
                or set(candidate) != set(TEMPLATES)
                or any(
                    set(p) != {"template_id", "fact_roles"} or p["fact_roles"] != [] for p in plans
                )
            ):
                raise ValueError("invalid_expression_templates")
            order = candidate
            mode = "LLM_TEMPLATE_SELECTION"
        except Exception as exc:
            # Never display provider body/credential-bearing errors as business facts.
            error = type(exc).__name__
            mode = "LOCAL_FALLBACK"
    return {
        "run_id": f["run_id"],
        "vehicle_id": f["vehicle_id"],
        "fingerprint": evidence["fingerprint"],
        "observed_at": evidence["observed_at"],
        "mode": mode,
        "error_type": error,
        "text": "\n\n".join(texts[k] for k in order),
    }
