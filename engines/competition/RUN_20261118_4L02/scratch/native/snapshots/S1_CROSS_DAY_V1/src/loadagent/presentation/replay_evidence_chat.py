"""Employee chat below the completed replay; independent fragment and durable history."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import gzip
import html
import json
import logging
import os
from pathlib import Path

import streamlit as st

from src.loadagent.integrations.llm.replay_chat import load_replay_chat_context
from src.loadagent.integrations.llm.replay_dialogue import (
    binding_for,
    check_model_connection,
    model_configuration,
    respond,
)
from src.loadagent.infrastructure.persistence.replay_conversations import ReplayConversationStore


_STATUS_LABELS = {
    "available": "可用 · 最近调用成功",
    "unchecked": "已配置 · 尚未验证",
    "authentication_failed": "认证失败 · 请核对Key",
    "insufficient_balance": "余额不足",
    "permission_denied": "权限不足",
    "rate_limited": "暂时限流 · 可稍后重试",
    "service_unreachable": "请求失败 · 暂不能确认可用",
    "response_invalid": "响应异常 · 请重试",
    "not_configured": "未配置Key",
    "disabled": "已在配置中关闭",
    "configuration_unavailable": "配置读取失败",
}


def _scope_options(artifact):
    payload = json.loads(gzip.decompress(base64.b64decode(artifact["transport"]["gzip_base64"])))
    vehicles = {row["vehicle_id"]: row for row in payload["vehicles"]}
    options = {"DAY": "一天的整体情况"}
    for action in payload["operation_replay"]["actions"]:
        if action["action_type"] == "DISPATCH":
            identifier = action["vehicle_instance_id"]
            vehicle = vehicles[identifier]
            options[identifier] = " · ".join(
                [
                    vehicle.get("lane_name", ""),
                    vehicle["vehicle_type"],
                    "车次" + identifier.rsplit("-", 1)[-1],
                ]
            )
    return options


def _time_label(timestamp):
    return datetime.fromisoformat(timestamp).astimezone().strftime("%m-%d %H:%M")


def _bubble(turn, index):
    _, employee = st.columns([1, 3])
    with employee:
        with st.container(key=f"replay-employee-{index}"):
            st.caption("我 · " + _time_label(turn["recorded_at"]))
            st.write(turn["question"])
    assistant, _ = st.columns([5, 1])
    with assistant:
        with st.container(key=f"replay-engineer-{index}"):
            st.caption("物流讲解助手")
            st.write(turn["answer"])
            st.caption(turn.get("expression_mode", "本地说明"))
            if turn.get("grounding_status") in {
                "provider_validation_failed",
                "provider_transport_failed",
            }:
                st.caption("本轮智能请求未成功完成解释，上方保留的是有证据的本地讲解。")
            with st.expander("依据与上下文"):
                st.caption(f"这条回答接续了前 {turn.get('history_turn_count', 0)} 轮问答。")
                cache = turn.get("cache_usage") or {}
                hit, miss = (
                    cache.get("prompt_cache_hit_tokens"),
                    cache.get("prompt_cache_miss_tokens"),
                )
                if hit is not None and miss is not None:
                    st.caption(
                        f"本次DeepSeek输入缓存：命中 {hit:,} tokens，未命中 {miss:,} tokens。以接口实际返回为准。"
                    )
                else:
                    st.caption("本轮没有可报告的缓存命中数据；本地聊天记录照常保存。")
                st.json(
                    {
                        key: turn.get(key)
                        for key in (
                            "source_identity",
                            "scope",
                            "package_sha256",
                            "evidence_items",
                            "topics",
                            "style",
                            "grounding_status",
                            "model",
                            "api_status",
                            "provider_attempt_count",
                            "cache_usage",
                            "catalog_sha256",
                        )
                    }
                )


@st.fragment
def render_replay_evidence_chat(database: Path, run_id: str, artifact: dict):
    project = Path(__file__).resolve().parents[3]
    source = {
        "run_id": run_id,
        "source_file_sha256": artifact["source_file_sha256"],
        "latest_fact_sha256": artifact["latest_fact_sha256"],
    }
    identity = (str(database.resolve()), *source.values())
    state = st.session_state.get("replay_dialogue_state")
    if not isinstance(state, dict) or state.get("identity") != identity:
        state = {"identity": identity, "options": _scope_options(artifact), "selected": {}}
        st.session_state["replay_dialogue_state"] = state
    try:
        store = ReplayConversationStore(
            Path(
                os.environ.get(
                    "LOADAGENT_REPLAY_CHAT_DB", project / ".loadagent/replay_conversations.sqlite3"
                )
            )
        )
        provider, config = model_configuration(project)
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "Replay conversation initialization failed (%s)", type(exc).__name__
        )
        st.error("聊天记录或模型配置暂时无法读取，请检查本机存储与配置。3D回放仍可继续。")
        return
    health = st.session_state.get("replay_model_health", {})
    if (
        health.get("credential_id") != config["credential_id"]
        or health.get("configuration") != config["configuration"]
    ):
        health = {**config, "status": "unchecked" if provider else config["configuration"]}
        st.session_state["replay_model_health"] = health
    with st.container(border=True, key="replay-evidence-assistant"):
        st.markdown("### 物流讲解助手")
        day = artifact["summary"].get("end_at", "")[:10]
        st.caption(f"聊聊 {day} 这一天的模拟运营 · 用日常语言看懂数据 · 可以接着追问")
        status_area, check_area = st.columns([4, 1])
        if check_area.button(
            "检测连接", disabled=provider is None, key="replay_chat_check_key", width="stretch"
        ):
            with st.spinner("正在检测当前模型和Key…"):
                health.update(check_model_connection(provider))
        controls = st.columns([2, 1, 1])
        scope = controls[0].selectbox(
            "聊哪个范围",
            list(state["options"]),
            format_func=state["options"].get,
            key="replay_dialogue_scope",
        )
        binding = binding_for(source, scope)
        try:
            sessions = store.list_conversations(binding)
            if not sessions:
                store.create(binding)
                sessions = store.list_conversations(binding)
            if controls[2].button("新对话", key="replay_new_conversation", width="stretch"):
                identifier = store.create(binding)
                st.session_state[f"replay_conversation_{scope}"] = identifier
                sessions = store.list_conversations(binding)
            lookup = {row["id"]: row for row in sessions}
            session_key = f"replay_conversation_{scope}"
            if st.session_state.get(session_key) not in lookup:
                st.session_state[session_key] = sessions[0]["id"]
            identifier = st.selectbox(
                "会话记录 · 刷新后可继续",
                list(lookup),
                key=session_key,
                format_func=lambda key: (
                    _time_label(lookup[key]["created_at"]) + " · " + lookup[key]["title"]
                ),
            )
            history = store.load(identifier, binding)
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Replay conversation read blocked (%s)", type(exc).__name__
            )
            st.error("会话记录校验失败，已停止读取和续问。请检查聊天数据库；运行归档未受影响。")
            return
        st.caption("范围独立于上方3D选车和时间轴；本机同一运行、同一范围的历史会话会保留。")
        chat_area = st.container(
            height=400, border=True, autoscroll=True, key="replay-dialogue-history"
        )
        quick = (
            [
                ("今天发得怎么样", "今天发了多少货，还有多少在等？"),
                ("待运是什么意思", "READY待运是什么意思？"),
            ]
            if scope == "DAY"
            else [
                ("这趟车的情况", "这趟装得怎么样？"),
                ("装载率讲通俗点", "这辆车的空间和重量装载率是多少？请用通俗的话解释。"),
            ]
        )
        quick.append(("再讲简单一点", "刚才的解释我没听懂，请讲得简单一点。"))
        quick_question = None
        for column, (label, question) in zip(st.columns(3), quick):
            if column.button(label, key="replay_quick_" + label, width="stretch"):
                quick_question = question
        typed = st.chat_input(
            "接着问，例如：那这是什么意思？能讲得简单一点吗？",
            max_chars=1500,
            key="replay_dialogue_input",
        )
        question = typed or quick_question
        if question:
            try:
                with st.spinner("正在核对归档并接着为你讲解…"):
                    context = load_replay_chat_context(
                        database, run_id, source["source_file_sha256"], source["latest_fact_sha256"]
                    )
                    active_provider = provider
                    answer = respond(
                        context,
                        scope,
                        question,
                        history,
                        provider=active_provider,
                        provider_status=config["configuration"] if active_provider else "offline",
                    )
                    if answer.get("api_status") != "not_called":
                        health.update(
                            {
                                "status": answer["api_status"],
                                "checked_at": datetime.now(timezone.utc).isoformat(),
                            }
                        )
                    from src.loadagent.exports.completed_replay_artifact import (
                        file_sha256,
                        has_wal_frames,
                    )

                    if (
                        has_wal_frames(database)
                        or file_sha256(database) != source["source_file_sha256"]
                    ):
                        raise ValueError("source_changed_during_answer")
                    store.append(identifier, binding, answer, expected_count=len(history))
                history = store.load(identifier, binding)
                state.pop("error", None)
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "Replay dialogue request blocked (%s)", type(exc).__name__
                )
                if (
                    isinstance(exc, ValueError)
                    and str(exc) == "conversation_context_budget_exceeded"
                ):
                    state["error"] = (
                        "这场对话已达到单次请求的上下文预算，历史没有删除。请点‘新对话’继续；旧记录仍可查看和下载。"
                    )
                elif (
                    isinstance(exc, ValueError)
                    and str(exc) == "conversation_changed_in_another_window"
                ):
                    state["error"] = (
                        "另一窗口刚更新了这场对话。记录已保留，请基于最新消息重新发送。"
                    )
                else:
                    state["error"] = (
                        "本轮未完成证据校验或记录保存，未加入会话。请重试；已保存的历史和运行归档不变。"
                    )
        with chat_area:
            if not history:
                st.info(
                    "你好，我可以帮你把这一天的数字讲明白。先问“今天发了多少货”，接着问“待运是什么意思”，我们就能连着聊。"
                )
            for index, turn in enumerate(history):
                _bubble(turn, index)
        with status_area:
            label = _STATUS_LABELS.get(health["status"], "状态未知")
            suffix = (
                " ｜ 检测于 " + _time_label(health["checked_at"])
                if health.get("checked_at")
                else ""
            )
            status_class = (
                "available"
                if health["status"] == "available"
                else "pending"
                if health["status"] == "unchecked"
                else "unavailable"
            )
            st.markdown(
                f'<div class="replay-key-status {status_class}">DeepSeek Key：{html.escape(label + suffix)}</div>',
                unsafe_allow_html=True,
            )
        if state.get("error"):
            st.error(state["error"])
        tail = st.columns([3, 1])
        tail[0].caption(
            f"已保存 {len(history)} 轮问答。智能讲解会发送当前问题、已核验说明和本场历史；不上传原始订单明细。"
        )
        if history:
            tail[1].download_button(
                "下载本场记录",
                _json_export(binding, identifier, history),
                file_name=run_id + "-chat-" + identifier[:8] + ".json",
                mime="application/json",
                key="replay_dialogue_download",
                width="stretch",
            )
        st.caption(
            "所有数字来自这次归档；模型只组织有依据的说明。模拟结果不等于企业实绩，证据不足时会直接说明。"
        )


def _json_export(binding, identifier, history):
    return json.dumps(
        {"conversation_id": identifier, "binding": binding, "turns": history},
        ensure_ascii=False,
        indent=2,
        allow_nan=False,
    ).encode("utf-8")
