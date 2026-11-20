"""A4 landscape loading guide rendered from the shared offline Three.js viewer."""

from __future__ import annotations

import base64
from html import escape
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any, Mapping

from src.loadagent.exports.loading_visualization import visualization_html_bytes
from src.loadagent.exports.playwright_pdf_runtime import (
    close_reusable_chromium,
    reusable_chromium,
)


_SAFE_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

_SNAPSHOT_BACKENDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "swiftshader",
        (
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--enable-webgl",
            "--ignore-gpu-blocklist",
        ),
    ),
    (
        "d3d11",
        (
            "--use-gl=angle",
            "--use-angle=d3d11",
            "--enable-webgl",
            "--ignore-gpu-blocklist",
        ),
    ),
)

_GUIDE_SECTIONS = frozenset({"front", "overviews", "specifications", "steps"})
_MAX_VEHICLES_PER_RENDER_PART = 4
_MAX_STEP_IMAGES_PER_RENDER_PART = 48


def _percent(value: object) -> str:
    if value is None:
        return "未提供"
    return f"{float(value) * 100:.1f}%"


def _number(value: object, digits: int = 1) -> str:
    if value is None or value == "":
        return "未提供"
    number = float(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:.{digits}f}"


def _image_data_url(data: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")


def _color(value: object) -> str:
    text = str(value or "")
    return text if _SAFE_COLOR.fullmatch(text) else "#94a3b8"


def _identity_labels(identity: Mapping[str, Any]) -> dict[str, str]:
    version = identity.get("version_no")
    return {
        "task": str(identity.get("task_id") or "未绑定任务"),
        "version": f"V{int(version)}" if version is not None else "未绑定版本",
        "safety": str(identity.get("safety_status") or "未提供"),
        "fingerprint": str(identity.get("decision_fingerprint") or ""),
        "result_hash": str(identity.get("result_sha256") or ""),
        "review": "可提交人工审核" if identity.get("review_eligible") else "不可提交审核",
        "planning_gate": "通过" if identity.get("planning_gate_passed") else "未通过",
        "field_release": str(identity.get("field_release_status") or "AWAITING_FIELD_EVIDENCE"),
        "release": "现场签字放行已生效"
        if identity.get("release_allowed")
        else "现场放行未授权，禁止发车",
    }


def _footer(identity: Mapping[str, Any]) -> str:
    labels = _identity_labels(identity)
    return (
        "<footer>"
        f"任务 {escape(labels['task'])} / {escape(labels['version'])}　"
        f"安全状态 {escape(labels['safety'])}　"
        f"方案指纹 {escape(labels['fingerprint'][:16])}…　"
        f"审核资格 {escape(labels['review'])}　"
        f"<b>{escape(labels['release'])}</b>"
        "</footer>"
    )


def _page(title: str, body: str, identity: Mapping[str, Any], *, subtitle: str = "") -> str:
    return (
        "<section class='page'>"
        f"<header><div><h1>{escape(title)}</h1><p>{escape(subtitle)}</p></div>"
        "<span class='direction'>车尾 / 装卸口　X=0　→　车头</span></header>"
        f"<main>{body}</main>{_footer(identity)}</section>"
    )


def _metric(label: str, value: str) -> str:
    return f"<div class='metric'><span>{escape(label)}</span><strong>{escape(value)}</strong></div>"


def _capture_views(
    browser: Any,
    visualization: dict,
    guide: dict,
    identity: Mapping[str, Any],
) -> tuple[dict[str, dict[str, bytes]], bool]:
    captures: dict[str, dict[str, bytes]] = {}
    degraded = False
    raw_vehicles = {
        str(vehicle.get("vehicle_id")): vehicle for vehicle in visualization.get("vehicles") or []
    }
    command_index = 0
    for vehicle in guide.get("vehicles") or []:
        vehicle_id = str(vehicle["vehicle_id"])
        raw_vehicle = raw_vehicles.get(vehicle_id)
        if raw_vehicle is None:
            raise RuntimeError(f"loading_guide_vehicle_missing:{vehicle_id}")
        vehicle_visualization = dict(visualization)
        vehicle_visualization["vehicles"] = [raw_vehicle]
        viewer_page = browser.new_page(
            viewport={"width": 1280, "height": 920}, device_scale_factor=1
        )
        try:
            viewer_page.set_content(
                visualization_html_bytes(
                    vehicle_visualization,
                    report_identity=identity,
                    snapshot_mode=True,
                ).decode("utf-8"),
                wait_until="load",
            )
            root = viewer_page.locator(".la-viewer[data-loadagent-root='true']")
            root.wait_for(state="visible", timeout=15_000)
            viewer_page.wait_for_function(
                "document.querySelector('.la-viewer[data-loadagent-root=true]')?.dataset.viewerReady === 'true'",
                timeout=15_000,
            )
            viewer_page.add_style_tag(
                content=(
                    ".la-toolbar,.la-metrics,.la-slider-row,.la-step-controls,.la-current-status,.la-view-mode,"
                    ".la-filters,.la-legend,.la-scene-controls,.la-axis-note,.la-tooltip,.la-warning{display:none!important}"
                    ".la-scene-wrap,.la-webgl,.la-layer-canvas{height:620px!important;min-height:620px!important}"
                )
            )
            viewer_page.evaluate(
                "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
            )
            vehicle_views: dict[str, bytes] = {}

            def capture(command: dict, label: str) -> bytes:
                nonlocal command_index
                command_index += 1
                token = f"guide-{command_index}"
                payload = {**command, "token": token}
                viewer_page.evaluate(
                    "command => { const root = document.querySelector('.la-viewer[data-loadagent-root=true]');"
                    "root.dispatchEvent(new CustomEvent('loadagent-viewer-command', {detail: command})); }",
                    payload,
                )
                viewer_page.wait_for_function(
                    "token => document.querySelector('.la-viewer[data-loadagent-root=true]')?.dataset.renderToken === token",
                    arg=token,
                    timeout=10_000,
                )
                if (
                    root.get_attribute("data-degraded-view") == "true"
                    or not viewer_page.locator("canvas.la-webgl").is_visible()
                ):
                    raise RuntimeError(f"loading_guide_webgl_degraded:{label}")
                result = viewer_page.evaluate(
                    """() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => {
                      const root = document.querySelector('.la-viewer[data-loadagent-root=true]');
                      const source = root.querySelector('canvas.la-webgl');
                      if (!source || source.width < 1 || source.height < 1) {
                        resolve({data_url: '', signal_ratio: 0}); return;
                      }
                      const sample = document.createElement('canvas');
                      sample.width = 160; sample.height = 90;
                      const context = sample.getContext('2d', {willReadFrequently: true});
                      context.fillStyle = '#ffffff';
                      context.fillRect(0, 0, sample.width, sample.height);
                      context.drawImage(source, 0, 0, sample.width, sample.height);
                      const pixels = context.getImageData(0, 0, sample.width, sample.height).data;
                      let signal = 0;
                      for (let index = 0; index < pixels.length; index += 4) {
                        if (Math.min(pixels[index], pixels[index + 1], pixels[index + 2]) < 245) signal += 1;
                      }
                      const output = document.createElement('canvas');
                      output.width = source.width; output.height = source.height;
                      const outputContext = output.getContext('2d');
                      outputContext.fillStyle = '#ffffff';
                      outputContext.fillRect(0, 0, output.width, output.height);
                      outputContext.drawImage(source, 0, 0, output.width, output.height);
                      resolve({
                        data_url: output.toDataURL('image/jpeg', 0.94),
                        signal_ratio: signal / (sample.width * sample.height),
                      });
                    })))"""
                )
                if result["signal_ratio"] < 0.003 or not result["data_url"].startswith(
                    "data:image/jpeg;base64,"
                ):
                    raise RuntimeError(f"loading_guide_snapshot_blank:{label}")
                return base64.b64decode(result["data_url"].split(",", 1)[1])

            final_step = max((int(float(box["load_seq"])) for box in vehicle["boxes"]), default=0)
            for view in ("three", "top", "side", "door"):
                vehicle_views[view] = capture(
                    {
                        "vehicle_id": vehicle_id,
                        "step": final_step,
                        "highlighted_ids": [],
                        "camera_view": view,
                        "mode": "three",
                        "show_cab": view == "three",
                        "fit_scope": "vehicle",
                    },
                    f"{vehicle_id}:{view}",
                )
            for step in vehicle["steps"]:
                vehicle_views[f"step-{step['guide_step']}"] = capture(
                    {
                        "vehicle_id": vehicle_id,
                        "step": step["end_load_seq"],
                        "highlighted_ids": step["cargo_ids"],
                        "camera_view": "three",
                        "mode": "three",
                        "show_cab": False,
                        "fit_scope": "highlighted",
                    },
                    f"{vehicle_id}:step-{step['guide_step']}",
                )
            captures[vehicle_id] = vehicle_views
        finally:
            viewer_page.close()
    return captures, degraded


def _guide_document(pages: list[str]) -> str:
    style = """
    @page{size:A4 landscape;margin:0}*{box-sizing:border-box}html,body{margin:0;padding:0;font-family:'Microsoft YaHei','Noto Sans CJK SC',sans-serif;color:#172033;background:#fff}
    .page{width:297mm;height:210mm;padding:10mm 12mm 8mm;page-break-after:always;position:relative;display:flex;flex-direction:column;overflow:hidden}.page:last-child{page-break-after:auto}
    header{height:18mm;display:flex;justify-content:space-between;align-items:flex-start;border-bottom:1px solid #dbe4ee;padding-bottom:3mm}h1{font-size:20pt;margin:0;color:#0f766e}header p{margin:1mm 0 0;color:#64748b;font-size:9pt}.direction{font-size:9pt;color:#475569;padding-top:2mm}
    main{flex:1;min-height:0;padding-top:5mm}footer{height:8mm;border-top:1px solid #e2e8f0;padding-top:2mm;color:#64748b;font-size:7.5pt;white-space:nowrap;overflow:hidden}footer b{color:#b91c1c}
    .cover-title{text-align:center;margin:0 0 4mm}.cover-title span{letter-spacing:4px;color:#0f766e;font-size:9pt}.cover-title h2{font-size:28pt;margin:1mm 0}.cover-title p{margin:0;color:#64748b}.metrics{display:grid;grid-template-columns:repeat(5,1fr);gap:3mm;margin:3mm 0}.vehicle-strip{display:grid;grid-template-columns:repeat(4,1fr);gap:3mm;margin:3mm 0}.metric{background:#f0fdfa;border:1px solid #ccfbf1;border-radius:3mm;padding:3mm}.metric span{display:block;font-size:8pt;color:#64748b}.metric strong{display:block;font-size:14pt;margin-top:1mm}.summary{border-left:4px solid #14b8a6;background:#f8fafc;padding:3mm 4mm;margin:3mm 0;font-size:9pt;line-height:1.6}.fact-note{font-size:7.5pt;color:#475569;margin:2mm 0;line-height:1.35}.release-banner{text-align:center;background:#fff7ed;color:#b91c1c;border:1px solid #fed7aa;padding:2.5mm;margin-top:3mm;font-weight:bold}
    .briefing-grid,.report-grid{display:grid;grid-template-columns:1fr 1fr;gap:3mm}.briefing-card,.report-card{border:1px solid #cbd5e1;border-radius:2.5mm;background:#f8fafc;padding:3mm;min-height:31mm}.briefing-card:first-child{grid-column:1/-1;min-height:24mm}.briefing-card h3,.report-card h3,.detail-card h3{font-size:11pt;color:#0f766e;margin:0 0 1.5mm}.briefing-card p,.report-card p{font-size:8.8pt;line-height:1.55;margin:0;color:#334155}.briefing-full{grid-column:1/-1}.report-card{min-height:62mm}.detail-grid{display:grid;grid-template-rows:1fr 1fr;gap:3mm;height:145mm}.detail-grid.detail-single{grid-template-rows:1fr}.detail-card{border:1px solid #cbd5e1;border-left:4px solid #f59e0b;border-radius:2mm;background:#fff;padding:3mm;overflow:hidden}.detail-card p{font-size:8pt;line-height:1.38;margin:.8mm 0}.detail-card small{font-size:7pt;color:#64748b}.detail-status{background:#fffbeb;padding:1.5mm}.no-checks{background:#ecfdf5;color:#047857;border:1px solid #a7f3d0;padding:8mm;font-size:11pt}.rule-overview{font-size:7.8pt}.rule-overview th,.rule-overview td{padding:1.5mm}.rule-overview th:nth-child(1){width:10%}.rule-overview th:nth-child(2){width:20%}.rule-overview th:nth-child(3){width:24%}
    table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:8.5pt}th{background:#0f766e;color:#fff}th,td{padding:2.2mm;border-bottom:1px solid #dbe4ee;text-align:left;vertical-align:middle;overflow-wrap:anywhere}tbody tr:nth-child(even){background:#f8fafc}.spec-table i{display:inline-block;width:4mm;height:4mm;border-radius:1mm;margin-right:2mm;vertical-align:middle}.note{font-size:8.5pt;color:#64748b;margin:0 0 3mm}
    .overview-grid{display:grid;grid-template-columns:1.55fr 1fr;gap:4mm;height:112mm}.overview-grid figure,.step-grid figure{margin:0;border:1px solid #dbe4ee;border-radius:3mm;overflow:hidden;background:#fff;display:flex;flex-direction:column}.overview-grid img,.step-grid img{width:100%;height:100%;object-fit:cover;min-height:0}.overview-grid figcaption,.step-grid figcaption{font-size:8pt;color:#64748b;text-align:center;padding:1.5mm;background:#f8fafc}.orthos{display:grid;grid-template-rows:repeat(3,1fr);gap:2mm;min-height:0}.orthos figure{min-height:0}.vehicle-strip{margin-top:3mm}.vehicle-facts{border:1px solid #dbe4ee;border-radius:2.5mm;background:#f8fafc;padding:2mm;margin-top:2mm;font-size:8pt;line-height:1.35;max-height:24mm;overflow:hidden}.vehicle-facts p{margin:1mm 0}.degraded{color:#b45309;background:#fffbeb;padding:2mm;font-size:8pt}
    .step-head{display:flex;gap:8mm;align-items:center;font-size:10pt}.step-head strong{font-size:14pt;color:#0f766e}.milestone{border-left:4px solid #0ea5e9;background:#eff6ff;padding:2mm 3mm;margin:2mm 0;font-size:8.5pt;color:#334155}.progress{height:3mm;background:#e2e8f0;border-radius:3mm;margin:3mm 0;overflow:hidden}.progress span{display:block;height:100%;background:#14b8a6}.step-grid{display:grid;grid-template-columns:1.6fr 1fr;gap:4mm;height:128mm}.instructions{overflow:hidden;display:flex;flex-direction:column;gap:2mm}.instruction{display:grid;grid-template-columns:5mm 1fr;gap:2.5mm;border:1px solid #dbe4ee;border-radius:2.5mm;padding:2.5mm;background:#fff}.instruction>i{width:5mm;height:100%;min-height:14mm;border-radius:1.5mm}.instruction h3{font-size:10pt;margin:0 0 1mm}.instruction p{font-size:8pt;color:#475569;margin:.6mm 0}.instruction .risk{color:#b45309}.instruction-note{font-size:8pt;color:#64748b;background:#f8fafc;border:1px dashed #cbd5e1;padding:2mm;margin:0}
    """
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><style>"
        + style
        + "</style></head><body>"
        + "".join(pages)
        + "</body></html>"
    )


def _guide_html(
    guide: dict,
    summary: Mapping[str, Any],
    identity: Mapping[str, Any],
    captures: Mapping[str, Mapping[str, bytes]],
    degraded: bool,
    *,
    sections: frozenset[str] | None = None,
) -> str:
    active_sections = sections or _GUIDE_SECTIONS
    if not active_sections or not active_sections <= _GUIDE_SECTIONS:
        raise ValueError("loading_guide_sections_invalid")
    labels = _identity_labels(identity)
    totals = guide.get("totals") or {}
    vehicles = list(guide.get("vehicles") or [])
    llm_source = (
        "已调用 DeepSeek（仅润色无事实占位骨架）"
        if summary.get("source") == "deepseek_style_skeleton"
        else "本次未调用 LLM，使用本地事实模板"
    )
    fact_basis = (
        "；".join(
            f"{row.get('事实项', '事实项')}：{row.get('事实值', '未提供')}"
            for row in summary.get("fact_basis") or []
            if isinstance(row, Mapping)
        )
        or "当前方案结构化结果"
    )

    def _vehicle_rows(rows: list[dict]) -> str:
        return (
            "".join(
                "<tr>"
                f"<td>{escape(str(vehicle['vehicle_id']))}</td>"
                f"<td>{escape(str(vehicle.get('vehicle_type') or '未提供'))}</td>"
                f"<td>{len(vehicle.get('boxes') or [])}</td>"
                f"<td>{escape('、'.join(str(value) for value in vehicle.get('unload_groups') or []) or '未提供')}</td>"
                f"<td>{_number((vehicle.get('totals') or {}).get('cargo_volume_m3'), 2)} m³</td>"
                f"<td>{_percent((vehicle.get('totals') or {}).get('volume_utilization'))}</td>"
                f"<td>{_percent((vehicle.get('totals') or {}).get('weight_utilization'))}</td>"
                f"<td>{len(vehicle.get('steps') or [])}</td>"
                "</tr>"
                for vehicle in rows
            )
            or "<tr><td colspan='8'>当前方案无可执行放置，未生成装车步骤图。</td></tr>"
        )

    # Keep the summary page readable: eight rows fit with the metrics and release
    # banner; additional vehicles get a continuation index page instead of
    # colliding with the fixed footer.
    vehicle_index_chunks = [
        vehicles[index : index + 8] for index in range(0, len(vehicles), 8)
    ] or [[]]
    vehicle_rows = _vehicle_rows(vehicle_index_chunks[0])
    cover_body = (
        "<div class='cover-title'><span>LOADAGENT</span><h2>装车指导书</h2>"
        f"<p>{escape(labels['task'])} / {escape(labels['version'])}</p></div>"
        "<div class='metrics'>"
        + _metric(
            "已装 / 未装", f"{guide.get('placed_count', 0)} / {guide.get('unplaced_count', 0)} 件"
        )
        + _metric("车辆", f"{len(vehicles)} 辆")
        + _metric("货物体积", f"{_number(totals.get('cargo_volume_m3'), 2)} m³")
        + _metric("整车体积装载率", _percent(totals.get("volume_utilization")))
        + _metric("整车重量利用率", _percent(totals.get("weight_utilization")))
        + "</div>"
        f"<div class='summary'>{escape(str(summary.get('short_text') or '请按本指导完成现场复核。'))}</div>"
        "<div class='fact-note'><b>方案事实说明</b>　"
        f"{escape(llm_source)}。<b>解释依据（本地锁定）</b>：{escape(fact_basis)}。"
        f"<b>完整方案指纹</b>：{escape(labels['fingerprint'])}</div>"
        "<table><thead><tr><th>车辆</th><th>车型</th><th>件数</th><th>卸货组</th><th>货物体积</th><th>体积率</th><th>重量率</th><th>指导步骤</th></tr></thead>"
        f"<tbody>{vehicle_rows}</tbody></table>"
        f"<div class='release-banner'>审核资格：{escape(labels['review'])}；"
        f"规划安全门禁：{escape(labels['planning_gate'])}；"
        f"现场放行状态：{escape(labels['field_release'])}；{escape(labels['release'])}</div>"
    )
    briefing_sections = list(summary.get("briefing_sections") or [])
    briefing_cards = "".join(
        "<section class='briefing-card'>"
        f"<h3>{escape(str(section.get('title') or '现场说明'))}</h3>"
        f"<p>{escape(str(section.get('text') or ''))}</p>"
        "</section>"
        for section in briefing_sections
    )
    if not briefing_cards:
        briefing_cards = (
            "<section class='briefing-card briefing-full'><h3>【当前结论】</h3>"
            f"<p>{escape(str(summary.get('rendered_text') or '请按本指导完成现场复核。'))}</p></section>"
        )
    briefing_body = (
        "<p class='note'>班组长可按以下五部分向装车人员交底。车辆、货物编号、装车顺序和规则结果仍以本指导书后续明细为准。</p>"
        f"<div class='briefing-grid'>{briefing_cards}</div>"
    )
    pages = [
        _page(
            "批次与车辆索引", cover_body, identity, subtitle="现场执行前请核对任务、车辆和货物标签"
        )
    ]

    report_overview = list(summary.get("report_overview") or [])
    overview_chunks = [
        report_overview[index : index + 4] for index in range(0, len(report_overview), 4)
    ]
    for chunk_index, chunk in enumerate(overview_chunks, 1):
        cards = "".join(
            "<section class='report-card'>"
            f"<h3>{escape(str(section.get('title') or '报告说明'))}</h3>"
            f"<p>{escape(str(section.get('text') or ''))}</p>"
            "</section>"
            for section in chunk
        )
        pages.append(
            _page(
                "整份报告先用人话说一遍",
                "<p class='note'>本页事实来自当前 Decision Package；逐件坐标和顺序仍以后续明细为准。</p>"
                f"<div class='report-grid'>{cards}</div>",
                identity,
                subtitle=f"报告导读 {chunk_index}/{len(overview_chunks)}",
            )
        )

    check_details = list(summary.get("check_details") or [])
    # A rule card contains several operational fields. Keep one complete card per
    # page so a large affected-object set cannot collide with the fixed footer.
    check_chunks = [[detail] for detail in check_details]
    if not check_chunks:
        check_chunks = [[]]
    for chunk_index, chunk in enumerate(check_chunks, 1):
        if chunk:
            detail_cards = "".join(
                "<section class='detail-card'>"
                f"<h3>{escape(str(detail.get('rule_id') or ''))} · {escape(str(detail.get('rule_name') or '检查项'))}</h3>"
                f"<p class='detail-status'><b>检查结论：</b>{escape(str(detail.get('status_label') or '未提供'))}</p>"
                f"<p><b>要检查什么：</b>{escape(str(detail.get('what_to_check') or ''))}</p>"
                f"<p><b>为什么需要检查（当前记录）：</b>{escape(str(detail.get('why') or ''))}</p>"
                f"<p><b>可能影响：</b>{escape(str(detail.get('impact') or ''))}</p>"
                f"<p><b>影响对象：</b>{escape(str(detail.get('affected') or ''))}</p>"
                f"<p><b>现场怎么处理：</b>{escape(str(detail.get('action') or ''))}</p>"
                f"<p><b>什么情况下必须停：</b>{escape(str(detail.get('stop_condition') or ''))}</p>"
                f"<small>事实依据：{escape(str(detail.get('fact_basis') or ''))}</small>"
                "</section>"
                for detail in chunk
            )
        else:
            detail_cards = "<div class='no-checks'>当前规则报告没有必须处理、建议检查、现场确认或尚未判断项目。</div>"
        pages.append(
            _page(
                f"需要处理或检查的项目：{len(check_details)} 项",
                f"<div class='detail-grid{' detail-single' if len(chunk) == 1 else ''}'>{detail_cards}</div>",
                identity,
                subtitle=f"逐项检查说明 {chunk_index}/{len(check_chunks)}",
            )
        )

    rule_overview = list(summary.get("rule_status_overview") or [])
    rule_chunks = [
        rule_overview[index : index + 7] for index in range(0, len(rule_overview), 7)
    ] or [[]]
    for chunk_index, chunk in enumerate(rule_chunks, 1):
        rule_rows = (
            "".join(
                "<tr>"
                f"<td>{escape(str(row.get('rule_id') or ''))}</td>"
                f"<td>{escape(str(row.get('rule_name') or ''))}</td>"
                f"<td>{escape(str(row.get('status_label') or '未提供'))}</td>"
                f"<td>{escape(str(row.get('plain_summary') or ''))}</td>"
                "</tr>"
                for row in chunk
            )
            or "<tr><td colspan='4'>当前报告未提供规则检查记录。</td></tr>"
        )
        pages.append(
            _page(
                "14 项规则检查全貌",
                "<p class='note'>通过、当前不适用和尚未判断是不同状态；所有项目均按当前规则报告原样列出。</p>"
                "<table class='rule-overview'><thead><tr><th>编号</th><th>规则</th><th>本次状态</th><th>人话说明</th></tr></thead>"
                f"<tbody>{rule_rows}</tbody></table>",
                identity,
                subtitle=f"规则结果完整索引 {chunk_index}/{len(rule_chunks)}",
            )
        )
    pages.append(
        _page(
            "装车前交底",
            briefing_body,
            identity,
            subtitle="先讲明白为什么这样装，再按车辆步骤逐项执行",
        )
    )
    for chunk_index, chunk in enumerate(vehicle_index_chunks[1:], 2):
        continuation_body = (
            f"<p class='note'>车辆索引续页 {chunk_index - 1}：本页继续列出剩余车辆，车辆总览和分步3D页面随后按车辆分别给出。</p>"
            "<table><thead><tr><th>车辆</th><th>车型</th><th>件数</th><th>卸货组</th><th>货物体积</th><th>体积率</th><th>重量率</th><th>指导步骤</th></tr></thead>"
            f"<tbody>{_vehicle_rows(chunk)}</tbody></table>"
        )
        pages.append(
            _page(
                "车辆索引续页",
                continuation_body,
                identity,
                subtitle=f"车辆索引续页 {chunk_index - 1}",
            )
        )

    if "front" not in active_sections:
        pages = []
    if active_sections == frozenset({"front"}):
        return _guide_document(pages)

    for vehicle in vehicles if "overviews" in active_sections else []:
        vehicle_id = str(vehicle["vehicle_id"])
        views = captures.get(vehicle_id) or {}
        dims = (
            f"{_number(vehicle['inner_length_cm'])} × {_number(vehicle['inner_width_cm'])} × "
            f"{_number(vehicle['inner_height_cm'])} cm"
        )
        overview = (
            "<div class='overview-grid'>"
            f"<figure class='overview-main'><img src='{_image_data_url(views['three'])}'><figcaption>最终装载 3D</figcaption></figure>"
            "<div class='orthos'>"
            f"<figure><img src='{_image_data_url(views['top'])}'><figcaption>俯视图</figcaption></figure>"
            f"<figure><img src='{_image_data_url(views['side'])}'><figcaption>侧视图</figcaption></figure>"
            f"<figure><img src='{_image_data_url(views['door'])}'><figcaption>车尾门视图</figcaption></figure>"
            "</div></div>"
            "<div class='vehicle-strip'>"
            + _metric("车厢内尺寸", dims)
            + _metric("已装件数", f"{len(vehicle['boxes'])} 件")
            + _metric("体积装载率", _percent(vehicle["totals"].get("volume_utilization")))
            + _metric("重量装载率", _percent(vehicle["totals"].get("weight_utilization")))
            + "</div>"
            + "<div class='vehicle-facts'>"
            + f"<p><b>承运卸货组：</b>{escape('、'.join(str(value) for value in vehicle.get('unload_groups') or []) or '未提供')}　<b>已记录风险：</b>{escape('、'.join(vehicle.get('risk_codes') or []) or '无')}</p>"
            + f"<p><b>现场说明：</b>本车共 {len(vehicle['boxes'])} 件，按真实顺序分为 {len(vehicle.get('steps') or [])} 个展示节点；逐件坐标见装车明细 Excel。</p>"
            + "</div>"
            + (
                "<p class='degraded'>WebGL 不可用，本页使用同一载荷的 Canvas 分层视图。</p>"
                if degraded
                else ""
            )
        )
        pages.append(
            _page(
                f"车辆总览 · {vehicle_id}",
                overview,
                identity,
                subtitle=str(vehicle.get("vehicle_type") or "未提供"),
            )
        )

    specifications = (
        sorted(
            list(guide.get("specifications") or []),
            key=lambda row: (
                -int(row.get("count") or 0),
                -float(row.get("total_volume_m3") or 0),
                str(row.get("spec_group") or ""),
            ),
        )
        if "specifications" in active_sections
        else []
    )
    specification_summary = specifications[:28]
    specification_offsets = (
        range(0, max(len(specification_summary), 1), 14)
        if "specifications" in active_sections
        else ()
    )
    for chunk_index in specification_offsets:
        rows = specification_summary[chunk_index : chunk_index + 14]
        table_rows = (
            "".join(
                "<tr>"
                f"<td><i style='background:{_color(row.get('color'))}'></i>{escape(str(row['spec_group']))}</td>"
                f"<td>{escape(str(row['cargo_name']))}</td><td>{row['count']}</td>"
                f"<td>{' × '.join(_number(value) for value in row['dimensions_cm'])}</td>"
                f"<td>{_number(row.get('weight_kg'))}</td><td>{_number(row.get('total_volume_m3'), 3)}</td>"
                f"<td>{escape('、'.join(row.get('risk_codes') or []) or '无已记录风险代码')}</td>"
                "</tr>"
                for row in rows
            )
            or "<tr><td colspan='7'>无已装货物规格。</td></tr>"
        )
        body = (
            f"<p class='note'>颜色与 3D 视图保持一致；尺寸为方案中的实际占用长 × 宽 × 高。本页显示按件数排序的前 {len(specification_summary)} 个规格组，完整逐件事实见装车明细 Excel。</p>"
            "<table class='spec-table'><thead><tr><th>规格组</th><th>货物名称</th><th>件数</th><th>占用尺寸(cm)</th>"
            "<th>单件重量(kg)</th><th>总体积(m³)</th><th>风险代码</th></tr></thead>"
            f"<tbody>{table_rows}</tbody></table>"
        )
        pages.append(
            _page("货物构成摘要", body, identity, subtitle=f"摘要第 {chunk_index // 14 + 1} 页")
        )

    for vehicle in vehicles if "steps" in active_sections else []:
        vehicle_id = str(vehicle["vehicle_id"])
        vehicle_total = len(vehicle["boxes"])
        for step in vehicle["steps"]:
            instruction_items = sorted(
                step["instructions"],
                key=lambda item: (
                    not bool(item.get("risk_codes")),
                    -int(item.get("count") or 0),
                    str(item.get("spec_group") or ""),
                ),
            )
            visible_items = instruction_items[:8]
            omitted_instruction_count = max(0, len(instruction_items) - len(visible_items))
            cards = "".join(
                "<article class='instruction'>"
                f"<i style='background:{_color(item.get('color'))}'></i>"
                f"<div><h3>{escape(str(item['cargo_name']))} × {item['count']} 件</h3>"
                f"<p>规格组 {escape(str(item['spec_group']))}　|　{escape(str(item['orientation']))}</p>"
                f"<p>占用尺寸 {' × '.join(_number(value) for value in item['dimensions_cm'])} cm　|　"
                f"卸货组 {escape(str(item.get('unload_group') if item.get('unload_group') is not None else '未提供'))}</p>"
                f"<p class='risk'>现场关注：{escape('、'.join(item.get('risk_codes') or []) or '无已记录风险代码')}</p></div>"
                "</article>"
                for item in visible_items
            )
            if omitted_instruction_count:
                cards += (
                    f"<p class='instruction-note'>本步另有 {omitted_instruction_count} 类规格组，"
                    "请按装车明细 Excel 中相同指导步骤筛选后执行。</p>"
                )
            progress = step["cumulative_count"] / vehicle_total if vehicle_total else 0
            step_image = _image_data_url(captures[vehicle_id][f"step-{step['guide_step']}"])
            body = (
                "<div class='step-head'>"
                f"<strong>本步 {step['box_count']} 件</strong><span>累计 {step['cumulative_count']} / {vehicle_total} 件</span>"
                f"<span>真实装车顺序 {escape(str(step['start_load_seq']))}–{escape(str(step['end_load_seq']))}</span>"
                "</div>"
                f"<div class='milestone'><b>{escape(str(step.get('milestone_label') or '阶段节点'))}</b>：{escape(str(step.get('milestone_reason') or '按真实装车顺序形成的展示节点'))}</div>"
                f"<div class='progress'><span style='width:{progress * 100:.3f}%'></span></div>"
                "<div class='step-grid'>"
                f"<figure><img src='{step_image}'>"
                "<figcaption>黄色边框/亮色：本步；弱化：此前已装；隐藏：后续未装</figcaption></figure>"
                f"<div class='instructions'>{cards}</div></div>"
            )
            pages.append(
                _page(
                    f"车辆 {vehicle_id} · 步骤 {step['vehicle_step']}/{len(vehicle['steps'])}",
                    body,
                    identity,
                    subtitle="按真实装车顺序连续执行",
                )
            )

    return _guide_document(pages)


def _render_html_part(browser: Any, html: str, target: Path) -> None:
    page = browser.new_page()
    try:
        page.set_content(html, wait_until="load")
        page.wait_for_function(
            "() => Array.from(document.images).every("
            "image => image.complete && image.naturalWidth > 0)",
            timeout=15_000,
        )
        page.evaluate(
            """async () => {
              await Promise.all(Array.from(document.images, image => image.decode()));
              await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            }"""
        )
        page.pdf(
            path=str(target),
            format="A4",
            landscape=True,
            print_background=True,
            prefer_css_page_size=True,
        )
    finally:
        page.close()
    if not target.is_file() or target.stat().st_size < 100:
        raise RuntimeError("loading_guide_pdf_part_render_failed")


def _merge_pdf_parts(parts: list[Path], target: Path) -> None:
    try:
        from pypdf import PdfReader, PdfWriter
    except Exception:  # pragma: no cover - depends on installed package name
        try:
            from PyPDF2 import PdfReader, PdfWriter
        except Exception as exc:  # pragma: no cover - environment specific
            raise RuntimeError("pdf_merge_dependency_unavailable") from exc
    if not parts:
        raise RuntimeError("loading_guide_pdf_parts_missing")
    writer = PdfWriter()
    for part in parts:
        reader = PdfReader(str(part))
        for page in reader.pages:
            writer.add_page(page)
    with target.open("wb") as stream:
        writer.write(stream)
    if not target.is_file() or target.stat().st_size < 100:
        raise RuntimeError("loading_guide_pdf_merge_failed")


def _vehicle_render_batches(vehicles: list[dict]) -> list[list[dict]]:
    batches: list[list[dict]] = []
    batch: list[dict] = []
    step_images = 0
    for vehicle in vehicles:
        vehicle_step_images = len(vehicle.get("steps") or [])
        if batch and (
            len(batch) >= _MAX_VEHICLES_PER_RENDER_PART
            or step_images + vehicle_step_images > _MAX_STEP_IMAGES_PER_RENDER_PART
        ):
            batches.append(batch)
            batch = []
            step_images = 0
        batch.append(vehicle)
        step_images += vehicle_step_images
    if batch:
        batches.append(batch)
    return batches


def _render_loading_guide_with_browser(
    browser: Any,
    visualization: dict,
    guide: dict,
    summary: Mapping[str, Any],
    identity: Mapping[str, Any],
    target: Path,
) -> None:
    """Render bounded image batches, then merge them in the original page order."""
    with TemporaryDirectory(prefix=".loading_guide_parts_", dir=target.parent) as raw_dir:
        part_dir = Path(raw_dir)
        front_part = part_dir / "000_front.pdf"
        _render_html_part(
            browser,
            _guide_html(
                guide,
                summary,
                identity,
                {},
                False,
                sections=frozenset({"front"}),
            ),
            front_part,
        )
        overview_parts: list[Path] = []
        step_parts: list[Path] = []
        vehicles = list(guide.get("vehicles") or [])
        vehicle_index = 1
        for vehicle_batch in _vehicle_render_batches(vehicles):
            batch_start = vehicle_index
            batch_end = vehicle_index + len(vehicle_batch) - 1
            vehicle_index = batch_end + 1
            vehicle_guide = dict(guide)
            vehicle_guide["vehicles"] = vehicle_batch
            captures, degraded = _capture_views(
                browser,
                visualization,
                vehicle_guide,
                identity,
            )
            if degraded:
                raise RuntimeError("loading_guide_webgl_degraded")
            overview_part = part_dir / f"overview_{batch_start:05d}_{batch_end:05d}.pdf"
            _render_html_part(
                browser,
                _guide_html(
                    vehicle_guide,
                    summary,
                    identity,
                    captures,
                    degraded,
                    sections=frozenset({"overviews"}),
                ),
                overview_part,
            )
            overview_parts.append(overview_part)
            if any(vehicle.get("steps") for vehicle in vehicle_batch):
                step_part = part_dir / f"steps_{batch_start:05d}_{batch_end:05d}.pdf"
                _render_html_part(
                    browser,
                    _guide_html(
                        vehicle_guide,
                        summary,
                        identity,
                        captures,
                        degraded,
                        sections=frozenset({"steps"}),
                    ),
                    step_part,
                )
                step_parts.append(step_part)

        specification_part = part_dir / "500_specifications.pdf"
        _render_html_part(
            browser,
            _guide_html(
                guide,
                summary,
                identity,
                {},
                False,
                sections=frozenset({"specifications"}),
            ),
            specification_part,
        )
        _merge_pdf_parts(
            [front_part, *overview_parts, specification_part, *step_parts],
            target,
        )


def render_loading_guide_pdf(
    visualization: dict,
    guide: dict,
    summary: Mapping[str, Any],
    identity: Mapping[str, Any],
    target: str | Path,
) -> None:
    """Capture one vehicle at a time and merge a bounded-memory guide PDF."""
    target = Path(target)
    last_error: Exception | None = None
    for backend_name, browser_args in _SNAPSHOT_BACKENDS:
        try:
            browser = reusable_chromium(args=browser_args)
            _render_loading_guide_with_browser(
                browser,
                visualization,
                guide,
                summary,
                identity,
                target,
            )
            return
        except Exception as exc:
            last_error = RuntimeError(f"{backend_name}:{exc}")
            if target.exists():
                target.unlink()
        finally:
            close_reusable_chromium()
    raise RuntimeError("loading_guide_true_3d_render_failed") from last_error
