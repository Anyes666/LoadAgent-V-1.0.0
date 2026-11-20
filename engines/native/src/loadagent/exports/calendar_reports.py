"""Export frozen calendar evidence through existing PDF and 3D runtimes."""

from hashlib import sha256
from html import escape
from io import BytesIO
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from src.loadagent.application.realtime.calendar_evidence import canonical_bytes, verify_evidence
from src.loadagent.exports.loading_visualization import visualization_html_bytes
from src.loadagent.exports.playwright_pdf_runtime import reusable_chromium, close_reusable_chromium


def loading_rows(evidence):
    rows = []
    for vehicle in evidence["facts"]["vehicles"]:
        op = vehicle["operation"]
        loaded = set(op.get("loaded_cargo_ids") or [])
        for r in sorted(vehicle["planned_records"], key=lambda r: r.get("load_seq", 0)):
            cid = f"{op['lane']}/{r['cargo_id']}"
            rows.append(
                [
                    op["vehicle_id"],
                    vehicle["dispatch_id"],
                    cid,
                    vehicle["cargo_orders"].get(cid) or "未提供",
                    r.get("load_seq"),
                    *[r.get(k) for k in ("x", "y", "z", "dim_x", "dim_y", "dim_z")],
                    "模拟已装" if cid in loaded else "仅计划未装",
                    op["state"],
                    op.get("cargo_timing", {}).get(cid, {}).get("duration_seconds"),
                    op.get("cargo_timing", {}).get(cid, {}).get("tier", "历史记录未提供"),
                ]
            )
    return rows


LOADING_HEADERS = [
    "到场车辆",
    "计算批次",
    "货物",
    "订单",
    "装序",
    "x/cm",
    "y/cm",
    "z/cm",
    "长/cm",
    "宽/cm",
    "高/cm",
    "模拟装载事实",
    "车辆状态",
    "仿真耗时秒/件",
    "耗时档位",
]


def risk_rows(evidence):
    return [
        [
            b["lane"],
            b["dispatch_id"],
            r["rule_id"],
            r["rule_name"],
            r["status"],
            r["raw_status"],
            json.dumps(r["evidence"], ensure_ascii=False),
            r.get("recommended_action", ""),
            "整计算批次（非单车独立复检）",
        ]
        for b in evidence["facts"]["risk_batches"]
        for r in b["rules"]
    ]


RISK_HEADERS = [
    "专线",
    "计算批次",
    "规则",
    "名称",
    "标准状态",
    "原始状态",
    "证据",
    "建议",
    "规则范围",
]


STRATEGY_HEADERS = [
    "\u7ebf\u8def",
    "\u5f71\u5b50\u72b6\u6001",
    "\u5019\u9009\u52a8\u4f5c",
    "\u5019\u9009\u7f16\u53f7",
    "\u7b49\u5f85\u5206\u949f",
    "\u7ecf\u6d4e\u8bc1\u636e",
    "\u76f8\u5bf9\u5f53\u524d\u5229\u6da6(P50/\u5143)",
    "SLA\u8fdd\u7ea6\u6982\u7387",
    "\u53ef\u884c\u6027",
    "\u539f\u56e0\u7801",
]


def strategy_rows(evidence):
    """Flatten read-only SMART alternatives for a frozen report snapshot."""
    rows = []
    for lane, state in (evidence.get("facts", {}).get("lane_status", {}) or {}).items():
        shadow = state.get("shadow_advice") or {}
        payload = shadow.get("advice") or {}
        for alternative in payload.get("alternatives", []) or []:
            rows.append(
                [
                    lane,
                    shadow.get("status", ""),
                    alternative.get("action", ""),
                    alternative.get("alternative_id", ""),
                    alternative.get("wait_minutes"),
                    alternative.get("cost_completeness", ""),
                    alternative.get("incremental_profit_vs_now_p50_yuan"),
                    alternative.get("sla_breach_probability"),
                    alternative.get("feasibility_scope", ""),
                    ", ".join(str(x) for x in (alternative.get("reason_codes") or [])),
                ]
            )
    return rows


BUSINESS_ORDER_HEADERS = [
    "原订单",
    "实际目的网点",
    "入库扫描",
    "最晚发车",
    "整票运费/元",
    "金额依据",
    "实物件数",
    "已发件数",
    "48h状态",
]
BUSINESS_VEHICLE_HEADERS = [
    "车辆",
    "作业状态",
    "实际目的网点",
    "分摊运费/元",
    "含司机油费高速的车费/元",
    "运费减车费/元",
    "门槛/元",
    "经营门禁",
    "最早截止",
    "时效例外",
]
BUSINESS_ALLOCATION_HEADERS = [
    "车辆",
    "原订单",
    "货物单元",
    "分摊运费/元",
    "分摊依据",
    "实际目的网点",
    "继承截止",
]


def business_order_rows(business):
    return [
        [
            r.get(k)
            for k in (
                "order_id",
                "actual_destination",
                "warehouse_scan_at",
                "dispatch_deadline_at",
                "order_freight_yuan",
                "freight_status",
                "quantity",
                "departed_quantity",
                "deadline_status",
            )
        ]
        for r in business.get("orders", [])
    ]


def business_vehicle_rows(business):
    return [
        [
            r.get(k)
            for k in (
                "vehicle_id",
                "state",
                "actual_destination",
                "allocated_freight_yuan",
                "vehicle_cost_yuan",
                "spread_yuan",
                "minimum_spread_yuan",
                "status",
                "earliest_deadline_at",
                "is_deadline_exception",
            )
        ]
        for r in business.get("vehicles", [])
    ]


def business_allocation_rows(business):
    return [
        [
            v["vehicle_id"],
            a["order_id"],
            a["cargo_id"],
            None if a["allocated_cents"] is None else a["allocated_cents"] / 100,
            a["allocation_basis"],
            a["actual_destination"],
            a["dispatch_deadline_at"],
        ]
        for v in business.get("vehicles", [])
        for a in v.get("allocation_rows", [])
    ]


def report_html(evidence):
    f = evidence["facts"]

    def table(headers, rows):
        return (
            "<table><thead><tr>"
            + "".join("<th>" + escape(str(x)) + "</th>" for x in headers)
            + "</tr></thead><tbody>"
            + "".join(
                "<tr>"
                + "".join("<td>" + escape(str(x if x is not None else "—")) + "</td>" for x in row)
                + "</tr>"
                for row in rows
            )
            + "</tbody></table>"
        )

    vehicles = [
        [
            v["operation"]["vehicle_id"],
            v["operation"]["state"],
            v["dispatch_id"] or "未分配方案",
            len(v["planned_records"]),
            len(v["operation"].get("loaded_cargo_ids") or []),
            v["operation"].get("arrived_at"),
            v["operation"].get("departed_at"),
        ]
        for v in f["vehicles"]
    ]
    active_risks = [r for r in risk_rows(evidence) if r[4] not in {"pass", "not_applicable"}]
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><style>
    body{font-family:'Microsoft YaHei',Arial,sans-serif;color:#18324c;font-size:11px}h1{font-size:24px}h2{border-bottom:2px solid #2563eb;padding-top:14px}
    table{width:100%;border-collapse:collapse;margin:12px 0}th,td{padding:5px;border:1px solid #d3dde7;overflow-wrap:anywhere}th{background:#edf3fa}tr{break-inside:avoid}
    .notice{background:#fff3d8;padding:12px} .identity{font-size:10px;overflow-wrap:anywhere}</style><body><h1>实时运行 · 配载与风险证据报告</h1>""" + (
        '<p class="identity">运行：'
        + escape(f["run_id"])
        + " · 车辆范围："
        + escape(f["vehicle_id"] or "本次运行全部到场车辆")
        + "<br>冻结时刻："
        + escape(evidence["observed_at"])
        + "<br>证据 SHA-256："
        + evidence["fingerprint"]
        + "</p>"
        + '<p class="notice">SIMULATION_ONLY：1 秒对应现实 1 秒。本报告是所示时刻的冻结快照，不会随后台继续运行自动更新。配载方案、模拟已装事实与现场批准严格分开；本报告不允许现场放行，不作为企业收益结论。3D HTML 显示完整计算方案，不代表全部已经装车。</p>'
        + "<h2>车辆状态与模拟装载事实</h2>"
        + table(["车辆", "状态", "批次", "计划件", "模拟已装件", "到场时间", "发车时间"], vehicles)
        + "<h2>入库48小时与逐车经营账</h2><p>"
        + (
            "V2：起点临沂；整票运费按单元分摊，车费已含司机/油费/高速。低收益时效例外单独记录。金额为输入与模拟分配事实，不代表已到账、现场发车或企业净利润。"
            if f.get("business", {}).get("enabled")
            else "旧版计划未启用48h/3000元新业务契约；不能将演示估价视为新门槛通过。"
        )
        + "</p>"
        + table(BUSINESS_ORDER_HEADERS, business_order_rows(f.get("business", {})))
        + table(BUSINESS_VEHICLE_HEADERS, business_vehicle_rows(f.get("business", {})))
        + table(BUSINESS_ALLOCATION_HEADERS, business_allocation_rows(f.get("business", {})))
        + "<h2>当前风险与未评估项</h2><p>规则为原始计算批次后检，不在导出时重新计算。未分配车辆没有可借用的规则通过结论。</p>"
        + table(RISK_HEADERS, active_risks)
        + "<h2>SMART\u5019\u9009\u7b56\u7565\uff08\u53ea\u8bfb\u5f71\u5b50\uff0c\u4e0d\u6539\u53d8S1\uff09</h2><p>\u5019\u9009\u52a8\u4f5c\u4e0d\u662f\u6700\u7ec8\u53d1\u8f66\u6279\u51c6\uff1b\u7ecf\u6d4e\u8bc1\u636e\u4e0d\u5b8c\u6574\u65f6\uff0c\u7cfb\u7edf\u5fc5\u987b\u4fdd\u6301\u4e0d\u53ef\u786e\u5b9a\u5e76\u8f6c\u4eba\u5de5\u590d\u6838\u3002</p>"
        + table(STRATEGY_HEADERS, strategy_rows(evidence))
        + "<h2>待配与后端阻断记录</h2>"
        + "".join(
            "<h3>"
            + escape(lane)
            + "</h3><pre style='white-space:pre-wrap'>"
            + escape(json.dumps(status, ensure_ascii=False, indent=2))
            + "</pre>"
            for lane, status in f["lane_status"].items()
            if status.get("pool", {}).get("pending_pieces", 0)
        )
        + "<h2>仿真装车耗时规则（非企业实测）</h2><p>车旁已备货的单件取放/就位假设，不是叉车完整往返周期或设备作业批准。运行采用的设置：</p><pre>"
        + escape(json.dumps(f.get("operation_settings", {}), ensure_ascii=False))
        + "</pre><h2>原方案装车顺序（坐标单位 cm）</h2>"
        + table(LOADING_HEADERS, loading_rows(evidence))
        + "</body></html>"
    )


def write_calendar_bundle(evidence, output_root, *, bundle_directory=None):
    if not verify_evidence(evidence):
        raise ValueError("evidence_fingerprint_mismatch")
    # UUID prevents overwrites, even two exports of the same frozen version.
    directory = (
        Path(bundle_directory)
        if bundle_directory is not None
        else Path(output_root) / "calendar" / (evidence["fingerprint"][:16] + "-" + uuid4().hex)
    )
    directory.mkdir(parents=True, exist_ok=False)
    try:
        (directory / "evidence.json").write_bytes(canonical_bytes(evidence))
        html = report_html(evidence)
        (directory / "report.html").write_text(html, encoding="utf-8")
        browser = reusable_chromium()
        page = browser.new_page()
        try:
            page.set_content(html, wait_until="load")
            page.pdf(
                path=str(directory / "report.pdf"),
                format="A4",
                landscape=True,
                print_background=True,
                margin={"top": "12mm", "bottom": "12mm", "left": "10mm", "right": "10mm"},
            )
        finally:
            page.close()
            close_reusable_chromium()
        wb = Workbook()
        wb.remove(wb.active)
        op_rows = [
            [
                v["operation"]["vehicle_id"],
                v["operation"]["state"],
                len(v["planned_records"]),
                len(v["operation"].get("loaded_cargo_ids") or []),
            ]
            for v in evidence["facts"]["vehicles"]
        ]
        sheets = [
            (
                "运行身份",
                ["项目", "值"],
                [
                    ["run_id", evidence["facts"]["run_id"]],
                    ["fingerprint", evidence["fingerprint"]],
                    ["observed_at", evidence["observed_at"]],
                    ["车辆范围", evidence["facts"]["vehicle_id"] or "全部到场车辆"],
                    ["范围", "SIMULATION_ONLY，非现场批准"],
                    ["坐标单位", "cm"],
                ],
            ),
            ("车辆状态", ["车辆", "状态", "计划件", "模拟已装件"], op_rows),
            (
                "仿真耗时假设",
                ["项目", "值"],
                [
                    [
                        "性质",
                        "SIMULATION_ONLY：车旁备货后的取放/就位假设，不是企业实测或叉车完整往返周期",
                    ],
                    [
                        "运行规则设置",
                        json.dumps(
                            evidence["facts"].get("operation_settings", {}), ensure_ascii=False
                        ),
                    ],
                ],
            ),
            ("\u7b56\u7565\u5019\u9009", STRATEGY_HEADERS, strategy_rows(evidence)),
            (
                "入库48h与订单运费",
                BUSINESS_ORDER_HEADERS,
                business_order_rows(evidence["facts"].get("business", {})),
            ),
            (
                "逐车3000元门槛",
                BUSINESS_VEHICLE_HEADERS,
                business_vehicle_rows(evidence["facts"].get("business", {})),
            ),
            (
                "订单分摊账",
                BUSINESS_ALLOCATION_HEADERS,
                business_allocation_rows(evidence["facts"].get("business", {})),
            ),
            ("原方案装序", LOADING_HEADERS, loading_rows(evidence)),
            ("规则风险", RISK_HEADERS, risk_rows(evidence)),
        ]
        for name, headers, rows in sheets:
            ws = wb.create_sheet(name)
            ws.append(headers)
            for row in rows:
                ws.append(row)
                # Imported identifiers are text, never spreadsheet formulas.
                for cell in ws[ws.max_row]:
                    if isinstance(cell.value, str):
                        cell.data_type = "s"
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for cell in ws[1]:
                cell.font = Font(name="Arial", bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="18324C")
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(
                    65, max(16, max(len(str(c.value or "")) for c in col) + 2)
                )
        wb.save(directory / "details.xlsx")
        model = evidence["facts"]["model"]
        if model["vehicles"]:
            identity = {
                "task_id": evidence["facts"]["run_id"],
                "decision_fingerprint": evidence["fingerprint"],
                "execution_scope": "SIMULATION_ONLY",
                "release_allowed": False,
                "observed_at": evidence["observed_at"],
            }
            (directory / "loading-3d.html").write_bytes(
                visualization_html_bytes(model, report_identity=identity, include_all_vehicles=True)
            )
        manifest = {
            "run_id": evidence["facts"]["run_id"],
            "vehicle_id": evidence["facts"]["vehicle_id"],
            "fingerprint": evidence["fingerprint"],
            "observed_at": evidence["observed_at"],
            "files": {
                p.name: sha256(p.read_bytes()).hexdigest()
                for p in directory.iterdir()
                if p.is_file()
            },
        }
        (directory / "manifest.json").write_bytes(canonical_bytes(manifest))
        stream = BytesIO()
        with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
            for path in sorted(directory.iterdir()):
                archive.write(path, path.name)
        return {"directory": str(directory), "manifest": manifest, "data": stream.getvalue()}
    except Exception as exc:
        (directory / "EXPORT_FAILED.json").write_bytes(
            canonical_bytes({"status": "FAILED", "error_type": type(exc).__name__})
        )
        raise
