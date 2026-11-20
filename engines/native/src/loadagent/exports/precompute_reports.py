"""Read-only, run-bound reports projected from fully validated saved archives."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from io import BytesIO, StringIO
import csv
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

CONTRACT = "loadagent-precompute-run-reports-v1"
LOCAL_TZ = timezone(timedelta(hours=8))
STATES = {
    "AVAILABLE": "空车待用",
    "LOADING": "在装",
    "LOADED": "已装未离场",
    "LOADED_NOT_DEPARTED": "已装未离场",
    "DISPATCHED": "已离场",
    "DEPARTED": "已离场",
    "PENDING": "待配",
    "PARTIAL": "部分完成",
    "QUARANTINED": "缺件数隔离",
}
ORDER_HEADERS = [
    "订单ID",
    "线路",
    "到场时间（北京时间）",
    "已知件数",
    "待配",
    "排队待装",
    "在装未完成",
    "已装未离场",
    "已离场",
    "终点状态",
]
VEHICLE_HEADERS = [
    "车辆ID",
    "线路",
    "到场时间（北京时间）",
    "装车开始",
    "计划装完",
    "计划离场",
    "终点状态",
    "分配件数",
    "终点已装件数",
    "终点已离场件数",
]
ALLOCATION_HEADERS = [
    "车辆ID",
    "作业ID",
    "订单ID",
    "订单箱序起（从1）",
    "订单箱序止（含）",
    "车内格位起（从1）",
    "车内格位止（含）",
    "分配件数",
    "终点已装件数",
    "终点已离场件数",
]
DAILY_HEADERS = [
    "业务日期",
    "当日到场票数",
    "当日到场已知件数",
    "当日缺件数隔离票数",
    "当日到场车辆",
    "当日离场车辆",
    "当日离场件数",
    "日末待配",
    "日末排队待装",
    "日末在装未完成",
    "日末已装未离场",
    "日末累计离场",
    "末次保存观察时间",
]
EXCEPTION_HEADERS = [
    "类型",
    "对象ID",
    "线路",
    "说明",
    "已知件数",
    "待配",
    "排队待装",
    "在装未完成",
    "已装未离场",
]


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


def _csv(headers, rows):
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(headers)
    for row in rows:
        # CSV viewers may execute imported identifiers; the workbook preserves
        # exact strings as explicit text. Numeric quantities stay numeric.
        writer.writerow(
            [
                "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                for v in row
            ]
        )
    return output.getvalue().encode("utf-8-sig")


def _time(value):
    if value is None:
        return ""
    instant = (
        datetime.fromtimestamp(value, LOCAL_TZ)
        if isinstance(value, (int, float))
        else datetime.fromisoformat(value)
    )
    return instant.astimezone(LOCAL_TZ).isoformat()


def _order(oid, lane, at, quantity, pending, queued, loading, loaded, departed):
    if quantity is None:
        return [oid, lane, at, None, None, None, None, None, None, STATES["QUARANTINED"]]
    if (
        pending + queued + loading + loaded + departed != quantity
        or min(pending, queued, loading, loaded, departed) < 0
    ):
        raise ValueError("报告逐票数量不守恒")
    state = "DEPARTED" if departed == quantity else "PENDING" if pending == quantity else "PARTIAL"
    return [oid, lane, at, quantity, pending, queued, loading, loaded, departed, STATES[state]]


def _enterprise(reader):
    from src.loadagent.application.simulation.enterprise_simulation import PROFILE
    from src.loadagent.infrastructure.persistence.enterprise_simulation import readonly

    reader._unchanged()
    daily = defaultdict(lambda: [0] * 6)
    with readonly(reader.directory / "simulation.sqlite3") as db:
        last = db.execute("SELECT at FROM observations ORDER BY seq DESC LIMIT 1").fetchone()[0]
        assigned = defaultdict(lambda: [0, 0, 0])
        allocations = []
        for vid, lid, oid, first, count, cell, begin, depart in db.execute(
            "SELECT l.vehicle_id,l.id,a.order_id,a.first_piece,a.quantity,a.first_cell,l.start,l.departed_at "
            "FROM allocations a JOIN loads l ON a.load_id=l.id ORDER BY l.start,l.id,a.first_cell"
        ):
            loaded = min(count, max(0, int((last - begin) // PROFILE["load_seconds"]) - cell))
            departed = count if depart <= last else 0
            totals = assigned[oid]
            totals[0] += count
            totals[1] += loaded
            totals[2] += departed
            allocations.append(
                [
                    vid,
                    lid,
                    oid,
                    first + 1,
                    first + count,
                    cell + 1,
                    cell + count,
                    count,
                    loaded,
                    departed,
                ]
            )
        orders = []
        for oid, at, quantity, lane in db.execute(
            "SELECT id,at_text,quantity,lane FROM orders ORDER BY at,source_key"
        ):
            a, l, d = assigned[oid]
            orders.append(_order(oid, lane, at, quantity, (quantity or 0) - a, 0, a - l, l - d, d))
            values = daily[at[:10]]
            values[0] += 1
            values[1] += quantity or 0
            values[2] += quantity is None
        vehicles = []
        for vid, lane, at, begin, loaded_at, depart, quantity in db.execute(
            "SELECT v.id,v.lane,v.arrived_at,l.start,l.loaded_at,l.departed_at,l.quantity "
            "FROM vehicles v LEFT JOIN loads l ON l.vehicle_id=v.id ORDER BY v.arrived_at,v.id"
        ):
            loaded = (
                0
                if begin is None
                else min(quantity, max(0, int((last - begin) // PROFILE["load_seconds"])))
            )
            departed = (quantity or 0) if depart is not None and depart <= last else 0
            state = (
                "AVAILABLE"
                if begin is None
                else "DEPARTED"
                if depart <= last
                else "LOADED"
                if loaded_at <= last
                else "LOADING"
            )
            vehicles.append(
                [
                    vid,
                    lane,
                    _time(at),
                    _time(begin),
                    _time(loaded_at),
                    _time(depart),
                    STATES[state],
                    quantity or 0,
                    loaded,
                    departed,
                ]
            )
            daily[_time(at)[:10]][3] += 1
            if depart is not None and depart <= last:
                daily[_time(depart)[:10]][4] += 1
                daily[_time(depart)[:10]][5] += quantity
        # Preserve the last actual saved observation in each local date. A
        # midnight endpoint belongs to its own date; no interpolated frames.
        closes = {}
        for at, arrived, pending, loading, loaded, departed in db.execute(
            "SELECT at_text,arrived,pending,loading,loaded,departed FROM observations ORDER BY seq"
        ):
            closes[at[:10]] = [pending, 0, loading, loaded, departed, at]
        end = reader.at(reader.plan["end"])["observation"]
    reader._unchanged()
    return {
        "orders": orders,
        "vehicles": vehicles,
        "allocations": allocations,
        "daily": daily,
        "closes": closes,
        "counts": {
            "arrived": end["arrived"],
            "pending": end["pending"],
            "queued": 0,
            "loading": end["loading"],
            "loaded": end["loaded"],
            "departed": end["departed"],
        },
        "profile": PROFILE,
        "missing_quantity_orders": end["quarantined_orders"],
        "observations": reader.manifest["observations"],
        "method": "统一箱整数网格容量与装卸仿真",
        "reference_sha256": reader.plan["reference_sha256"],
        "dispatch_audit": {
            "status": "NOT_RECORDED",
            "summary": None,
            "plans": [],
            "order_transport_policy": reader.plan.get("order_transport_policy"),
            "whole_order_constraints": [
                {"order_id": o[0], "lane": o[1], "reason_code": "WHOLE_ORDER_MANUAL_HANDLING"}
                for o in orders
                if o[3] is not None and o[3] > reader.manifest["grid"]["capacity"]
            ],
            "terminal_search_diagnostics": [],
        },
    }


def _calendar(reader):
    from src.loadagent.exports.precompute_archive import readonly, decode_content

    terminal = reader.at(reader.manifest["end"])
    ledger = terminal["ledger"]
    orders = [
        _order(
            o["order_id"],
            o["lane"],
            o["arrived_at"],
            o["quantity"],
            *[o[k] for k in ("pending", "queued", "loading", "loaded", "departed")],
        )
        for o in ledger["orders"]
    ]
    daily = defaultdict(lambda: [0] * 6)
    for order in orders:
        daily[order[2][:10]][0] += 1
        daily[order[2][:10]][1] += order[3]
    vehicles = []
    for v in ledger["vehicles"]:
        loaded = len(v["loaded_cargo_ids"])
        departed = loaded if v["state"] == "DISPATCHED" else 0
        vehicles.append(
            [
                v["vehicle_id"],
                v["lane"],
                v["arrived_at"],
                v.get("loading_started_at"),
                v.get("loaded_at"),
                v.get("departure_due_at"),
                STATES.get(v["state"], v["state"]),
                len(v["cargo_ids"]),
                loaded,
                departed,
            ]
        )
        daily[v["arrived_at"][:10]][3] += 1
        if departed:
            daily[v["departed_at"][:10]][4] += 1
            daily[v["departed_at"][:10]][5] += departed
    closes = {}
    with readonly(reader.directory / "archive.sqlite3") as db:
        for at, content, checksum in db.execute(
            "SELECT business_at,content,content_sha256 FROM observations "
            "WHERE seq IN (SELECT MAX(seq) FROM observations GROUP BY substr(business_at,1,10)) ORDER BY seq"
        ):
            counts = decode_content(content, reader.encoding, checksum)["ledger"]["counts"]
            closes[at[:10]] = [
                counts[k] for k in ("pending", "queued", "loading", "loaded", "departed")
            ] + [at]
    # Old CAL archives save per-cargo geometry rather than interval allocations.
    placements = []
    loaded_ids = {cid for v in ledger["vehicles"] for cid in v["loaded_cargo_ids"]}
    departed_ids = {
        cid
        for v in ledger["vehicles"]
        if v["state"] == "DISPATCHED"
        for cid in v["loaded_cargo_ids"]
    }
    for box in terminal["payload"]["boxes"]:
        placements.append(
            [
                box.get(k)
                for k in (
                    "vehicle_id",
                    "cargo_id",
                    "order_id",
                    "load_seq",
                    "x",
                    "y",
                    "z",
                    "dim_x",
                    "dim_y",
                    "dim_z",
                )
            ]
            + [box["cargo_id"] in loaded_ids, box["cargo_id"] in departed_ids]
        )
    return {
        "orders": orders,
        "vehicles": vehicles,
        "allocations": [],
        "placements": placements,
        "daily": daily,
        "closes": closes,
        "counts": ledger["counts"],
        "missing_quantity_orders": 0,
        "observations": reader.manifest["cutoff_seq"],
        "profile": {"scope": "保存的原CAL计划仿真", "quantity_basis": "模拟装卸单元"},
        "method": "原CAL已保存配载及装卸事实",
        "reference_sha256": None,
        "dispatch_audit": ledger.get(
            "dispatch_audit",
            {
                "status": "NOT_RECORDED",
                "summary": None,
                "plans": [],
                "terminal_search_diagnostics": [],
            },
        ),
    }


def _table(headers, rows):
    return (
        "<table><thead><tr>"
        + "".join("<th>" + escape(str(v)) + "</th>" for v in headers)
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>"
            + "".join("<td>" + escape(str(v) if v is not None else "—") + "</td>" for v in row)
            + "</tr>"
            for row in rows
        )
        + "</tbody></table>"
    )


def _html(summary, *, complete):
    identity = [
        ["运行名称", summary.get("version_label")],
        ["任务ID", summary["job_id"]],
        ["运行ID", summary["run_id"]],
        ["保存状态", summary["status"]],
        [
            "观察区间",
            (summary.get("observation_start") or "")
            + " — "
            + (summary.get("observation_end") or ""),
        ],
        ["报告生成时间", summary["generated_at"]],
    ]
    html = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>运行结果报告</title><style>
    @page{size:A4;margin:14mm}body{font-family:'Microsoft YaHei',Arial,sans-serif;font-size:11px;color:#18324c;line-height:1.6}
    h1{font-size:23px}h2{font-size:15px;border-bottom:2px solid #2563eb;margin-top:20px}table{border-collapse:collapse;width:100%;margin:10px 0}
    th,td{border:1px solid #d3dde7;padding:6px;text-align:left;overflow-wrap:anywhere}th{background:#edf3fa}tr{break-inside:avoid}
    .notice{background:#fff3d8;padding:12px}.hash{font-size:9px;overflow-wrap:anywhere}.page{break-before:page}</style><body>"""
    html += "<h1>" + ("运行结果汇总报告" if complete else "运行状态与诊断报告") + "</h1>"
    html += "<p class=notice>SIMULATION_ONLY · 本报告读取该次运行保存事实，不重新求解。仿真参数、结果与企业现场批准及收益证明分开。</p>"
    html += _table(["项目", "值"], identity)
    if complete:
        counts = summary["terminal_counts"]
        html += "<h2>完整观察区间与终点结果</h2>"
        html += _table(
            ["项目", "保存结果"],
            [
                ["模型", summary["method"]],
                ["票数", summary["orders"]],
                ["已知件数 / 模拟单元", counts["arrived"]],
                ["缺件数隔离票数", summary["missing_quantity_orders"]],
                ["模拟累计到场车辆", summary["vehicles"]],
                ["观察点", summary["observations"]],
                *[
                    [label, counts[key]]
                    for label, key in (
                        ("待配", "pending"),
                        ("排队待装", "queued"),
                        ("在装未完成", "loading"),
                        ("已装未离场", "loaded"),
                        ("已离场", "departed"),
                    )
                ],
            ],
        )
        html += "<p>数量守恒：待配＋排队待装＋在装未完成＋已装未离场＋已离场＝累计到场。计算完成不等于全部发运。</p>"
        audit = summary.get("dispatch_audit") or {}
        if audit.get("order_transport_policy") == "WHOLE_ORDER_SAME_VEHICLE_V1":
            html += "<p>订单规则：整票同车，禁止自动拆单；整单不等于一单一车，多票兼容订单可合装。此前拆单结果不能直接用于本规则下的收益或服务率比较。</p>"
        else:
            html += "<p>该归档未声明整单同车规则，保留其历史装载事实；不能作为当前整单口径的收益或服务率证据。</p>"
        html += "<h2>发运例外与搜索证据</h2>"
        if audit.get("status") == "RECORDED":
            values = audit["summary"]
            html += _table(
                ["统计口径", "方案数"],
                [
                    ["已分配配载方案", values["assigned_plan_count"]],
                    ["其中到期例外方案", values["deadline_exception_assigned_plan_count"]],
                    ["其中模拟负效益方案", values["negative_benefit_assigned_plan_count"]],
                    ["所有关联车辆已模拟离场的方案", values["fully_departed_plan_count"]],
                    ["其中到期例外方案", values["deadline_exception_fully_departed_plan_count"]],
                    ["其中模拟负效益方案", values["negative_benefit_fully_departed_plan_count"]],
                ],
            )
        else:
            html += "<p>该归档未记录发运例外审计字段，不能按零例外解释。</p>"
        html += "<p>到期强制可例外于经济及利用率门槛，安全规则不可绕过。超时表示搜索未完成，未找到布局不等于已证明不可行。效益来自模拟方案，不是企业净利润；方案分配不等于车辆已离场。</p>"
        html += "<div class=page><h2>参数、来源与解释边界</h2>"
        html += _table(
            ["参数", "值"],
            [
                [key, json.dumps(value, ensure_ascii=False)]
                for key, value in summary["profile"].items()
            ],
        )
        html += "<p>完整逐票、逐车、分配、逐日指标和异常保留在配套Excel/CSV；缺失件数保持为空并隔离。统一包装模式不等同异构3D求解器。模拟箱规、车池、重量与装卸速度未经企业实测校准。</p>"
        if summary.get("reference_sha256"):
            html += (
                "<p>当前企业有效参考不等同全部源订单；未进入该参考的订单不会在报告中被补造。</p>"
            )
        html += "</div>"
    else:
        html += "<h2>诊断</h2>" + _table(
            ["项目", "值"],
            [["错误代码", summary.get("error_code")], ["原因", summary.get("error_reason")]],
        )
        html += "<p>尚无完整已发布归档，仅导出保存状态与诊断；不把工作目录前缀标成完整结果。</p>"
    html += (
        "<p class=hash>归档SHA256："
        + escape(str(summary.get("artifact_fingerprint") or "无完整归档"))
        + "<br>输入指纹："
        + escape(str(summary.get("plan_fingerprint") or "未提供"))
        + "</p></body></html>"
    )
    return html.encode("utf-8")


def _pdf(html):
    from src.loadagent.exports.playwright_pdf_runtime import reusable_chromium

    browser = reusable_chromium()
    page = browser.new_page()
    try:
        page.set_content(html.decode("utf-8"), wait_until="load")
        page.evaluate("document.fonts.ready")
        return page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
    finally:
        page.close()


def _workbook(tables):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook(write_only=True)
    header_font = Font(name="Arial", bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="18324C")
    body_font = Font(name="Arial", size=10)
    for name, headers, rows in tables:
        sheet = workbook.create_sheet(name)
        sheet.freeze_panes = "A2"
        for column in range(1, len(headers) + 1):
            sheet.column_dimensions[get_column_letter(column)].width = 26 if column <= 3 else 20
        heading = []
        for value in headers:
            cell = WriteOnlyCell(sheet, value=value)
            cell.font = header_font
            cell.fill = header_fill
            heading.append(cell)
        sheet.append(heading)
        count = 1
        for row in rows:
            cells = []
            for value in row:
                cell = WriteOnlyCell(sheet, value=value)
                if isinstance(value, str):
                    cell.data_type = "s"
                cell.font = body_font
                cells.append(cell)
            sheet.append(cells)
            count += 1
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{count}"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_precompute_reports(tasks, job_id, *, expected_status, expected_fingerprint):
    row = tasks.store.get(job_id)
    if (
        row["job_id"] != job_id
        or row["status"] != expected_status
        or row.get("artifact_fingerprint") != expected_fingerprint
    ):
        raise ValueError("运行状态或归档身份已变化，请刷新后重新生成报告")
    if row["status"] not in {"REPLAY_READY", "FAILED", "CANCELLED", "INTERRUPTED"}:
        raise ValueError("运行尚未结束，请完成或取消后导出该次运行报告")
    fields = (
        "job_id",
        "run_id",
        "version_label",
        "business_date",
        "status",
        "created_at",
        "observation_start",
        "observation_end",
        "plan_fingerprint",
        "parameters_fingerprint",
        "code_fingerprint",
        "artifact_fingerprint",
        "error_code",
        "error_reason",
    )
    summary = {key: row.get(key) for key in fields}
    summary.update(
        contract=CONTRACT,
        generated_at=datetime.now(LOCAL_TZ).isoformat(),
        physical_execution_allowed=False,
    )
    files = {}
    tables = []
    archive = None
    complete = row["status"] == "REPLAY_READY"
    if complete:
        archive = tasks.replay_directory(job_id)
        manifest = json.loads((archive / "manifest.json").read_text("utf-8"))
        if (
            manifest.get("run_id") != row["run_id"]
            or manifest["start"] != row["observation_start"]
            or manifest["end"] != row["observation_end"]
            or manifest.get("input_fingerprint", manifest.get("plan_fingerprint"))
            != row["plan_fingerprint"]
        ):
            raise ValueError("报告归档与任务身份、输入或观察区间不一致")
        if manifest["contract"] == "loadagent-enterprise-simulation-replay-v1":
            from src.loadagent.application.simulation.enterprise_simulation_replay import (
                EnterpriseReplayReader,
            )

            data = _enterprise(EnterpriseReplayReader(archive))
        elif manifest["contract"] == "loadagent-candidate-replay-v1":
            from src.loadagent.application.simulation.precompute_replay import ReplayReader

            data = _calendar(ReplayReader(archive))
        else:
            raise ValueError("报告归档合同版本不支持")
        exceptions = []
        for order in data["orders"]:
            if order[3] is None:
                exceptions.append(
                    ["缺件数隔离", order[0], order[1], "未知数量保持为空，不填数", *([None] * 5)]
                )
            elif sum(order[4:8]):
                exceptions.append(
                    [
                        "终点未全部离场",
                        order[0],
                        order[1],
                        "保存观察终点的剩余状态",
                        order[3],
                        *order[4:8],
                    ]
                )
        daily = []
        for date in sorted(data["closes"]):
            daily.append([date, *data["daily"][date][:6], *data["closes"][date]])
        summary.update(
            report_scope="COMPLETE_SAVED_RUN",
            method=data["method"],
            orders=len(data["orders"]),
            vehicles=len(data["vehicles"]),
            terminal_counts=data["counts"],
            missing_quantity_orders=data["missing_quantity_orders"],
            observations=data["observations"],
            profile=data["profile"],
            reference_sha256=data["reference_sha256"],
            dispatch_audit=data.get(
                "dispatch_audit",
                {
                    "status": "NOT_RECORDED",
                    "summary": None,
                    "plans": [],
                    "terminal_search_diagnostics": [],
                },
            ),
            source_contract=manifest["contract"],
            report_time_scope="COMPLETE_OBSERVATION_WINDOW_REGARDLESS_OF_UI_CURSOR",
        )
        tables = [
            ("订单结果", ORDER_HEADERS, data["orders"]),
            ("车辆装载", VEHICLE_HEADERS, data["vehicles"]),
            ("分配明细", ALLOCATION_HEADERS, data["allocations"]),
            ("逐日指标", DAILY_HEADERS, daily),
            ("异常清单", EXCEPTION_HEADERS, exceptions),
        ]
        audit = summary["dispatch_audit"]
        files["发运审计.json"] = _json(audit)
        files["整单待配原因.json"] = _json(
            {
                "order_transport_policy": audit.get("order_transport_policy"),
                "constraints": audit.get("whole_order_constraints"),
                "terminal_candidate_rejections": audit.get("terminal_search_diagnostics"),
            }
        )
        tables.append(
            (
                "发运与例外",
                [
                    "线路",
                    "方案ID",
                    "模拟作业状态",
                    "分配件数",
                    "分配车辆数",
                    "已离场车辆数",
                    "到期例外",
                    "发运原因",
                    "方案模拟效益元",
                    "例外标记",
                    "搜索状态",
                    "未装可行性结论",
                ],
                [
                    [
                        p.get("lane"),
                        p.get("dispatch_id"),
                        p.get("operation_state"),
                        p.get("assigned_piece_count"),
                        p.get("assigned_vehicle_count"),
                        p.get("departed_vehicle_count"),
                        p.get("deadline_exception"),
                        p.get("dispatch_reason"),
                        p.get("benefit"),
                        ",".join(p["exception_flags"])
                        if p.get("exception_flags") is not None
                        else None,
                        p.get("search_status"),
                        p.get("unplaced_feasibility"),
                    ]
                    for p in audit.get("plans", [])
                ],
            )
        )
        if "placements" in data:
            tables.append(
                (
                    "终点已保存坐标",
                    [
                        "车辆ID",
                        "货物ID",
                        "订单ID",
                        "装序",
                        "x/cm",
                        "y/cm",
                        "z/cm",
                        "长/cm",
                        "宽/cm",
                        "高/cm",
                        "终点已装",
                        "终点已离场",
                    ],
                    data["placements"],
                )
            )
        for name, headers, rows in tables:
            files[name + ".csv"] = _csv(headers, rows)
        files["异常清单.json"] = _json(
            {
                "job_id": job_id,
                "run_id": row["run_id"],
                "headers": EXCEPTION_HEADERS,
                "items": exceptions,
            }
        )
    else:
        summary["report_scope"] = "DIAGNOSTICS_ONLY"
        files["失败诊断.json"] = _json(summary)
    tables.insert(
        0,
        (
            "运行摘要",
            ["项目", "保存值"],
            [
                [
                    key,
                    json.dumps(value, ensure_ascii=False)
                    if isinstance(value, (dict, list))
                    else value,
                ]
                for key, value in summary.items()
            ],
        ),
    )
    files["运行汇总.json"] = _json(summary)
    files["运行汇总.html"] = _html(summary, complete=complete)
    files["运行汇总.pdf"] = _pdf(files["运行汇总.html"])
    files["运行明细.xlsx"] = _workbook(tables)
    files["使用说明.txt"] = (
        "本包只读该JOB保存事实，不包含原始企业资料、原始私有输入、活跃数据库或运行目录。\n"
        "PDF是摘要，Excel及CSV为完整逐票/逐车/逐日结果。Excel是冻结结果快照，无可重算业务公式。\n"
        "CSV使用UTF-8 BOM；公式形式字符串加单引号防执行，Excel以显式文本保留标识。时间为北京时间，空件数表示未知。\n"
        "各日统计按本地日期归类，日末使用当日最后保存观察点；午夜终点单独一行，不补造中间帧。\n"
        "原CAL坐标仅导出终点画面实际保存的货物，不据此声称含全部历史车辆几何；其分配区间表为空。统一箱模式按箱序/格位区间保存。计划装完/离场可晚于终点，不代表已完成。\n"
        "本报告不证明现场安全、企业真实车池或收益；生成与下载不改变历史，不重新求解。\n"
    ).encode("utf-8")
    if archive is not None:
        tasks.replay_directory(job_id)
        for name, digest in manifest["files"].items():
            if sha256((archive / name).read_bytes()).hexdigest() != digest:
                raise ValueError("报告生成期间源归档改变，下载已阻断")
    current = tasks.store.get(job_id)
    if any(
        current.get(key) != row.get(key) for key in ("status", "run_id", "artifact_fingerprint")
    ):
        raise ValueError("生成期间任务状态改变，请刷新后重新生成")
    report_manifest = {
        "contract": CONTRACT,
        "job_id": job_id,
        "run_id": row["run_id"],
        "report_scope": summary["report_scope"],
        "exporter_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "artifact_fingerprint": row.get("artifact_fingerprint"),
        "generated_at": summary["generated_at"],
        "files": {
            name: {"bytes": len(blob), "sha256": sha256(blob).hexdigest()}
            for name, blob in files.items()
        },
        "manifest_self_excluded": True,
        "physical_execution_allowed": False,
    }
    files["报告清单.json"] = _json(report_manifest)
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
        for name, blob in sorted(files.items()):
            bundle.writestr(name, blob)
    blob = output.getvalue()
    if len(blob) > 64 * 1024**2:
        raise ValueError("运行报告ZIP超过64MiB，未截断明细，下载已阻断")
    return (
        blob,
        "precompute-" + job_id + "-reports.zip",
        {"manifest": report_manifest, "sha256": sha256(blob).hexdigest()},
    )
