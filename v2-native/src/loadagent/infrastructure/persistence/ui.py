"""Streamlit UI for persisted enterprise shadow-trial tasks and replays."""

from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from src.loadagent.infrastructure.persistence.replay import run_replay
from src.loadagent.infrastructure.persistence.repository import ShadowRepository
from src.loadagent.infrastructure.persistence.services import EnterpriseShadowService


ROOT = Path(__file__).resolve().parents[4]


def _settings() -> dict:
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    value = config.get("enterprise_shadow")
    return value if isinstance(value, dict) else {}


@st.cache_resource
def _service() -> EnterpriseShadowService:
    settings = _settings()
    configured = Path(
        str(
            settings.get(
                "database_path",
                ".loadagent/loadagent_shadow_v1.sqlite3",
            )
        )
    )
    database = configured if configured.is_absolute() else ROOT / configured
    repository = ShadowRepository(
        database,
        busy_timeout_ms=int(settings.get("busy_timeout_ms", 5000)),
    )
    return EnterpriseShadowService(repository, workspace_root=ROOT)


def _require_upload(file, label: str) -> bytes:
    if file is None:
        raise ValueError(f"{label}_required")
    return file.getvalue()


def _task_center(service: EnterpriseShadowService, operator: str) -> None:
    st.subheader("新建影子任务")
    cargo_file = st.file_uploader(
        "货物 CSV",
        type=["csv"],
        key="enterprise_task_cargo",
    )
    vehicle_file = st.file_uploader(
        "车辆 CSV",
        type=["csv"],
        key="enterprise_task_vehicle",
    )
    if st.button(
        "保存输入并生成 V1",
        type="primary",
        disabled=not operator.strip() or cargo_file is None or vehicle_file is None,
    ):
        try:
            plan = service.create_task_and_plan(
                operator=operator,
                cargo_bytes=_require_upload(cargo_file, "cargo"),
                vehicle_bytes=_require_upload(vehicle_file, "vehicle"),
                cargo_name=cargo_file.name,
                vehicle_name=vehicle_file.name,
            )
            st.session_state["enterprise_task_id"] = plan["task_id"]
            st.success(
                f"已保存 {plan['task_id']} / V{plan['version_no']}；"
                f"安全状态 {plan['safety_status']}。"
            )
        except Exception as exc:
            st.error(f"任务创建失败：{type(exc).__name__}: {exc}")

    st.divider()
    tasks = service.repository.list_tasks()
    if not tasks:
        st.info("暂无历史任务。")
        return
    task_ids = [item["task_id"] for item in tasks]
    selected_task = st.selectbox(
        "历史任务",
        task_ids,
        index=task_ids.index(st.session_state["enterprise_task_id"])
        if st.session_state.get("enterprise_task_id") in task_ids
        else 0,
    )
    detail = service.task_detail(selected_task)
    task = detail["task"]
    st.json(
        {
            "task_id": task["task_id"],
            "status": task["status"],
            "operator": task["operator"],
            "active_plan_version": task["active_plan_version"],
            "algorithm_version": task["algorithm_version"],
            "config_version": task["config_version"],
        }
    )

    versions = detail["versions"]
    if not versions:
        return
    version_numbers = [int(item["version_no"]) for item in versions]
    selected_version = st.selectbox(
        "方案版本",
        version_numbers,
        format_func=lambda value: f"V{value}",
    )
    plan = service.repository.get_plan_version(selected_task, selected_version)
    metrics_columns = st.columns(6)
    metrics = plan["metrics"]
    for column, key, label in zip(
        metrics_columns,
        (
            "total_cargo_count",
            "placed_count",
            "unplaced_count",
            "vehicle_count",
            "volume_utilization",
            "weight_utilization",
        ),
        ("总货量", "已装", "未装", "车辆", "空间利用率", "重量利用率"),
    ):
        value = metrics.get(key, 0)
        if "utilization" in key:
            value = f"{float(value):.2%}"
        column.metric(label, value)
    if plan["safety_status"] in {"BLOCK", "UNKNOWN"}:
        st.error(f"企业安全状态：{plan['safety_status']}。该版本禁止放行或审核通过。")
    else:
        st.warning(f"企业安全状态：{plan['safety_status']}。仍需人工审核后才能用于现场。")
    field_release = plan["field_release"]
    if field_release["release_allowed"]:
        st.success(f"现场放行状态：{field_release['status']}。")
    else:
        st.warning(f"现场放行状态：{field_release['status']}；当前禁止发车。")
    with st.expander("Enterprise Plan Envelope"):
        st.json(plan["envelope"])
    artifacts = service.export_plan_artifacts(
        selected_task,
        selected_version,
    )
    export_columns = st.columns(len(artifacts))
    for column, artifact in zip(export_columns, artifacts.values()):
        column.download_button(
            f"下载 {artifact['filename']}",
            artifact["data"],
            artifact["filename"],
            artifact["mime"],
        )

    st.markdown("#### 改单、换车或重算")
    revised_cargo = st.file_uploader(
        "修订货物 CSV",
        type=["csv"],
        key="enterprise_revision_cargo",
    )
    revised_vehicle = st.file_uploader(
        "修订车辆 CSV",
        type=["csv"],
        key="enterprise_revision_vehicle",
    )
    reason = st.text_input("修订原因", key="enterprise_revision_reason")
    if st.button(
        "保存新快照并生成下一版本",
        disabled=(
            not operator.strip()
            or revised_cargo is None
            or revised_vehicle is None
            or not reason.strip()
        ),
    ):
        try:
            updated = service.replan(
                selected_task,
                operator=operator,
                reason=reason,
                cargo_bytes=revised_cargo.getvalue(),
                vehicle_bytes=revised_vehicle.getvalue(),
                cargo_name=revised_cargo.name,
                vehicle_name=revised_vehicle.name,
            )
            st.success(f"已生成 V{updated['version_no']}。")
            st.rerun()
        except Exception as exc:
            st.error(f"重算失败：{type(exc).__name__}: {exc}")

    if len(version_numbers) >= 2:
        st.markdown("#### 版本比较")
        comparison_columns = st.columns(2)
        left = comparison_columns[0].selectbox(
            "左版本",
            version_numbers,
            format_func=lambda value: f"V{value}",
            key="enterprise_compare_left",
        )
        right = comparison_columns[1].selectbox(
            "右版本",
            version_numbers,
            index=len(version_numbers) - 1,
            format_func=lambda value: f"V{value}",
            key="enterprise_compare_right",
        )
        if st.button("比较版本"):
            st.json(service.compare_versions(selected_task, left, right))

    st.markdown("#### 激活历史版本")
    activation_reason = st.text_input(
        "激活/回滚原因",
        key="enterprise_activation_reason",
    )
    if st.button(
        f"激活 V{selected_version}",
        disabled=not operator.strip() or not activation_reason.strip(),
    ):
        try:
            service.repository.activate_plan(
                selected_task,
                selected_version,
                operator=operator,
                reason=activation_reason,
            )
            st.success(f"当前激活版本已切换为 V{selected_version}。")
            st.rerun()
        except Exception as exc:
            st.error(f"激活失败：{type(exc).__name__}: {exc}")

    st.markdown("#### 审核记录")
    field_template = service.field_release_evidence_template(
        selected_task,
        selected_version,
    )
    st.download_button(
        "下载现场安全证据模板",
        json.dumps(
            field_template,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        ).encode("utf-8"),
        f"{selected_task}_V{selected_version}_field_safety_template.json",
        "application/json",
    )
    field_file = st.file_uploader(
        "现场安全证据 JSON",
        type=["json"],
        key="enterprise_field_safety_evidence",
    )
    if st.button(
        "校验并提交现场放行记录",
        disabled=not operator.strip() or field_file is None,
    ):
        try:
            evidence = json.loads(field_file.getvalue().decode("utf-8-sig"))
            if not isinstance(evidence, dict):
                raise ValueError("field_safety_evidence_object_required")
            record = service.submit_field_release_evidence(
                selected_task,
                selected_version,
                operator=operator,
                evidence=evidence,
            )
            st.success("现场放行记录已追加：" + str(record["assessment"]["status"]))
            st.rerun()
        except Exception as exc:
            st.error(f"现场证据提交失败：{type(exc).__name__}: {exc}")

    review_status = st.selectbox(
        "审核状态",
        ("needs_review", "approved", "rejected"),
    )
    review_note = st.text_area("审核备注")
    if st.button("保存审核记录", disabled=not operator.strip()):
        try:
            service.repository.append_review(
                selected_task,
                selected_version,
                operator=operator,
                review_status=review_status,
                note=review_note,
            )
            st.success("审核记录已追加，方案事实未修改。")
        except Exception as exc:
            st.error(f"审核失败：{type(exc).__name__}: {exc}")


def _replay_center(service: EnterpriseShadowService, operator: str) -> None:
    st.subheader("真实历史批次 Replay")
    cargo_file = st.file_uploader(
        "历史 cargo.csv",
        type=["csv"],
        key="replay_cargo",
    )
    vehicle_file = st.file_uploader(
        "历史 vehicle.csv",
        type=["csv"],
        key="replay_vehicle",
    )
    human_file = st.file_uploader(
        "可选 human_plan.csv（cargo_id,vehicle_id）",
        type=["csv"],
        key="replay_human",
    )
    if st.button(
        "运行并保存 Replay",
        type="primary",
        disabled=not operator.strip() or cargo_file is None or vehicle_file is None,
    ):
        try:
            report = run_replay(
                service,
                operator=operator,
                cargo_bytes=cargo_file.getvalue(),
                vehicle_bytes=vehicle_file.getvalue(),
                cargo_name=cargo_file.name,
                vehicle_name=vehicle_file.name,
                human_plan_bytes=human_file.getvalue() if human_file else None,
                human_plan_name=human_file.name if human_file else None,
            )
            st.session_state["enterprise_replay_report"] = report
        except Exception as exc:
            st.error(f"Replay 失败：{type(exc).__name__}: {exc}")
    report = st.session_state.get("enterprise_replay_report")
    if not isinstance(report, dict):
        return
    st.json({key: value for key, value in report.items() if key not in {"json_bytes", "csv_bytes"}})
    if report.get("human_plan_errors"):
        st.error("人工方案比较无效：" + "；".join(report["human_plan_errors"]))
    st.download_button(
        "下载 Replay JSON",
        report["json_bytes"],
        f"{report['task_id']}_V{report['plan_version_no']}_replay.json",
        "application/json",
    )
    st.download_button(
        "下载 Replay CSV",
        report["csv_bytes"],
        f"{report['task_id']}_V{report['plan_version_no']}_replay.csv",
        "text/csv",
    )


st.set_page_config(
    page_title="LoadAgent Enterprise Shadow Trial",
    page_icon="📦",
    layout="wide",
)
st.title("LoadAgent Enterprise Shadow Trial v1.0")
st.caption("冻结算法内核｜SQLite 任务留存｜不可覆盖版本｜Replay｜UNKNOWN 禁止放行")
service = _service()
with st.sidebar:
    operator = st.text_input("操作人", key="enterprise_operator")
    page = st.radio("功能", ("任务中心", "Replay Center"))
    st.caption(f"数据库完整性：{service.repository.integrity_check()}")

if page == "任务中心":
    _task_center(service, operator)
else:
    _replay_center(service, operator)
