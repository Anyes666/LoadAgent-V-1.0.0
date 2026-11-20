"""Validate and download one report packet bound to the selected saved run."""

import base64
from hashlib import sha256
from io import BytesIO
import json
from zipfile import BadZipFile, ZipFile

import streamlit as st


def validate_packet(packet, row):
    blob = base64.b64decode(packet["base64"], validate=True)
    if (
        len(blob) > 64 * 1024**2
        or len(blob) != packet["bytes"]
        or sha256(blob).hexdigest() != packet["sha256"]
    ):
        raise ValueError("报告包大小或校验不符")
    with ZipFile(BytesIO(blob)) as bundle:
        names = bundle.namelist()
        if (
            len(names) != len(set(names))
            or sum(item.file_size for item in bundle.infolist()) > 256 * 1024**2
        ):
            raise ValueError("报告包成员或展开大小异常")
        manifest = json.loads(bundle.read("报告清单.json"))
        if (
            manifest != packet["manifest"]
            or manifest["contract"] != "loadagent-precompute-run-reports-v1"
            or manifest["job_id"] != row["job_id"]
            or manifest["run_id"] != row["run_id"]
            or manifest["artifact_fingerprint"] != row.get("artifact_fingerprint")
            or manifest["report_scope"]
            != ("COMPLETE_SAVED_RUN" if row["status"] == "REPLAY_READY" else "DIAGNOSTICS_ONLY")
            or set(names) != set(manifest["files"]) | {"报告清单.json"}
        ):
            raise ValueError("报告与所选运行身份不符")
        for name, info in manifest["files"].items():
            content = bundle.read(name)
            if len(content) != info["bytes"] or sha256(content).hexdigest() != info["sha256"]:
                raise ValueError("报告文件校验失败：" + name)
        return {
            "zip": blob,
            "pdf": bundle.read("运行汇总.pdf"),
            "xlsx": bundle.read("运行明细.xlsx"),
        }


def render_reports(row, api):
    identity = (row["job_id"], row["status"], row.get("artifact_fingerprint"))
    cache = st.session_state.get("precompute_report_packet")
    if cache and cache["identity"] != identity:
        st.session_state.pop("precompute_report_packet", None)
        cache = None
    terminal = row["status"] in {"REPLAY_READY", "FAILED", "CANCELLED", "INTERRUPTED"}
    with st.expander("导出本次运行报告"):
        st.caption(
            "完整运行导出汇总PDF、明细Excel及CSV；覆盖保存的完整观察区间，与回放游标无关。失败、取消和中断仅导出诊断。报告保留业务明细，请妥善保管。"
        )
        if not terminal:
            st.info("本次运行尚未结束，结束后可生成报告。")
        if st.button(
            "生成本次运行报告", key="report-generate-" + row["job_id"], disabled=not terminal
        ):
            st.session_state.pop("precompute_report_packet", None)
            cache = None
            try:
                with st.spinner("正在校验已保存结果并生成PDF和Excel…"):
                    packet = api(
                        "/precompute/jobs/" + row["job_id"] + "/reports",
                        {
                            "status": row["status"],
                            "artifact_fingerprint": row.get("artifact_fingerprint"),
                        },
                        timeout=180,
                    )
                    cache = {"identity": identity, **validate_packet(packet, row)}
                    st.session_state["precompute_report_packet"] = cache
            except (ValueError, KeyError, TypeError, OSError, BadZipFile) as exc:
                st.error("报告生成或校验失败，未提供下载：" + str(exc))
        if cache:
            st.success(
                "报告已生成"
                if row["status"] == "REPLAY_READY"
                else "状态与诊断报告已生成（无完整结果）"
            )
            stem = "precompute-" + row["job_id"]
            for label, key, suffix, mime in (
                ("下载全部报告 ZIP", "zip", "-reports.zip", "application/zip"),
                ("下载汇总 PDF", "pdf", "-summary.pdf", "application/pdf"),
                (
                    "下载明细 Excel",
                    "xlsx",
                    "-details.xlsx",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            ):
                st.download_button(
                    label,
                    cache[key],
                    file_name=stem + suffix,
                    mime=mime,
                    key="report-download-" + key + "-" + row["job_id"],
                    on_click="ignore",
                )
