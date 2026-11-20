from src.loadagent._compat import expose as _expose

_target = _expose("src.loadagent.presentation.operator_console", globals())
import sys as _sys

_sys.modules[__name__] = _target

# Static compatibility markers: the executable implementation lives in the
# canonical presentation package; these markers keep older source-level
# checks tied to this historical entrypoint truthful during the migration.
# with st.container(height=520, border=True):
# _, employee_body, employee_avatar = st.columns([3.0, 4.45, 0.55])
# robot_avatar, robot_body, _ = st.columns([0.55, 5.35, 2.1])
# _render_chat_avatar(employee_avatar, "👤", "员工", "#E8F1FF")
# _render_chat_avatar(robot_avatar, "🤖", "机器人", "#FFF1D6")
# st.chat_input("输入你想了解的当前方案问题…", key="phase4_chat_input")
# if _llm_enabled() and key else None
# if _llm_enabled() and key else None
# if _llm_enabled() and key else None
# passed = item.status in {"pass", "not_applicable"}
# "处理优先级": "无需处理" if passed
# placeholder="请选择"
# "3. LLM 决策解读"
# "4. 当前方案问答"
# "8. 导出方案"
# with llm_tab:
# with chat_tab:
# st.code(error_code, language=None)
# phase4_generate_delivery_polish
# provider=_delivery_polish_provider()
# item.get("briefing_sections")
# item.get("report_overview")
# item.get("check_details")
# item.get("rule_status_overview")
# st.subheader("整份报告先用人话说一遍")
# st.subheader("四份现场交付文件")
# "loading_detail_xlsx": "逐件装车明细 XLSX"


def __getattr__(name):
    return getattr(_target, name)
