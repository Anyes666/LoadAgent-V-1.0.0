"""Compact task-page explanation; requests only run when the user submits."""

import streamlit as st


def render_loading_task_panel(risks, run_id, vehicle_id, *, request_api):
    if not risks:
        st.caption("此来源未记录新风险视图，不能据此判断无风险。")
        return
    cards = [c for c in risks["cards"] if not vehicle_id or c["vehicle_id"] == vehicle_id]
    notices = [c for c in risks["unknowns"] if not vehicle_id or c["vehicle_id"] == vehicle_id]
    if cards:
        st.subheader("需要关注的货物")
    for card in cards:
        with st.container(border=True):
            label = "已证实硬问题" if card["classification"] == "BLOCKING_FACT" else "需要人工检查"
            st.markdown("**" + label + " · " + card["rule_id"] + "**")
            st.write(card["vehicle_id"] + " · " + ("、".join(card["cargo_ids"]) or "车辆整体"))
            st.write(card["description"])
            for step in card["checks"]:
                st.write("• " + step)
    if notices:
        with st.expander(f"{len(notices)}辆车资料待补全／部分未评估"):
            for notice in notices:
                st.write(notice["vehicle_id"] + "：" + notice["description"])
    with st.container(border=True):
        st.subheader("方案解释 Agent")
        st.caption("实时仿真 · " + (vehicle_id or "全部到场范围") + " · 模型不能修改结果或批准发车")
        answer_key = "loading_agent_task_answer:" + run_id
        old = st.session_state.get(answer_key)
        with st.form("loading_agent_task_form:" + run_id):
            question = st.text_input("向当前证据提问", value="总结当前情况", max_chars=800)
            use_llm = st.checkbox("请求已配置模型（发送脱敏计数和受控规则摘要）")
            submitted = st.form_submit_button("解读当前任务")
        if submitted:
            try:
                previous = (
                    old.get("query")
                    if old
                    and old.get("source_risk_fingerprint") == risks["fingerprint"]
                    and old["scope"].get("vehicle_id") == vehicle_id
                    else None
                )
                old = request_api(
                    "/calendar/runs/" + run_id + "/agent",
                    {
                        "question": question,
                        "risk_fingerprint": risks["fingerprint"],
                        "vehicle_id": vehicle_id,
                        "previous_query": previous,
                        "use_llm": use_llm,
                    },
                    timeout=60,
                )
                st.session_state[answer_key] = old
            except ValueError as exc:
                old = None
                st.session_state.pop(answer_key, None)
                st.error("解读未完成：" + str(exc))
        if old:
            if (
                old.get("stale")
                or old["source_risk_fingerprint"] != risks["fingerprint"]
                or old["scope"].get("vehicle_id") != vehicle_id
            ):
                st.info("先前回答已过期；运行、车辆或证据已变化，请重新解读。")
            else:
                st.caption(
                    old["mode"] + (" · " + old["error_type"] if old.get("error_type") else "")
                )
                st.text(old["text"])
                with st.expander("回答依据"):
                    for claim in old["claims"]:
                        st.caption(
                            claim["citation"]["source_path"]
                            + " · "
                            + claim["citation"]["fingerprint"][:12]
                        )
