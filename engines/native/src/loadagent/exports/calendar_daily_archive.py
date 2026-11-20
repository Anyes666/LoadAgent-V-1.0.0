"""Immutable daily departed-vehicle archives, from frozen simulation facts only."""

from copy import deepcopy
from datetime import date
from hashlib import sha256
from html import escape
from pathlib import Path
import re
import json
import os
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook

from src.loadagent.application.realtime.calendar_evidence import canonical_bytes, verify_evidence
from src.loadagent.application.realtime.calendar_plan import LOCAL_TZ, timestamp
from src.loadagent.exports.calendar_reports import write_calendar_bundle


def archive_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("归档日期必须为 YYYY-MM-DD")
    return date.fromisoformat(value)


def departed_on(operation, day, cutoff):
    departed = operation.get("departed_at")
    if not departed:
        if operation.get("state") == "DISPATCHED":
            raise ValueError("已发车车辆缺少发车时间，不能生成完整日档")
        return False
    instant = timestamp(departed)
    if instant > cutoff or instant.astimezone(LOCAL_TZ).date() != day:
        return False
    if operation.get("state") != "DISPATCHED":
        raise ValueError("发车时间与车辆状态不一致")
    return True


def _sheet(path, headers, rows):
    book = Workbook()
    ws = book.active
    ws.title = "清单"
    ws.append(headers)
    for row in rows:
        ws.append(row)
        for cell in ws[ws.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"  # IDs and cargo names cannot become formulas.
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = 24
    book.save(path)
    book.close()


def _single_vehicle(evidence, vehicle):
    one = deepcopy(evidence)
    facts = one["facts"]
    op = vehicle["operation"]
    facts["vehicle_id"] = op["vehicle_id"]
    facts["vehicles"] = [deepcopy(vehicle)]
    facts["model"]["vehicles"] = [
        v for v in facts["model"]["vehicles"] if v["vehicle_id"] == op["vehicle_id"]
    ]
    facts["model"]["drawn_count"] = sum(len(v.get("boxes", [])) for v in facts["model"]["vehicles"])
    facts["risk_batches"] = [
        b
        for b in facts["risk_batches"]
        if b["lane"] == op["lane"] and b["dispatch_id"] == vehicle["dispatch_id"]
    ]
    # Batch rules remain labelled as batch evidence; do not claim individual rechecking.
    one["fingerprint"] = sha256(canonical_bytes(facts)).hexdigest()
    return one


def _cargo_rows(evidence, vehicle):
    op = vehicle["operation"]
    payloads = {
        f"{row['lane']}/{row['payload']['order_id']}": row["payload"]
        for row in evidence["facts"]["rows"]
        if row["kind"] == "ORDER_ARRIVAL" and row.get("accepted_at")
    }
    rows = []
    for record in sorted(vehicle["planned_records"], key=lambda r: r["load_seq"]):
        cid = f"{op['lane']}/{record['cargo_id']}"
        oid = vehicle["cargo_orders"].get(cid)
        payload = payloads.get(oid, {})
        rows.append(
            [
                op["vehicle_id"],
                oid or "未提供",
                cid,
                payload.get("cargo_name", "未提供"),
                1,
                payload.get("unit_weight_kg", "未提供"),
                record["dim_x"],
                record["dim_y"],
                record["dim_z"],
                record["dim_x"] * record["dim_y"] * record["dim_z"] / 1_000_000,
                record["load_seq"],
                record["x"],
                record["y"],
                record["z"],
                record.get("orientation", "未提供"),
                "模拟已装并发车",
                op.get("cargo_timing", {}).get(cid, {}).get("duration_seconds", "未提供"),
            ]
        )
    return rows


CARGO_HEADERS = [
    "车辆编号",
    "订单编号",
    "货物编号",
    "货物名称",
    "件数",
    "单件重量kg",
    "放置长cm",
    "放置宽cm",
    "放置高cm",
    "几何体积m³",
    "装车顺序",
    "x/cm",
    "y/cm",
    "z/cm",
    "方向",
    "状态",
    "仿真取放秒数",
]
SUMMARY_HEADERS = [
    "运行编号",
    "车辆编号",
    "专线",
    "车型",
    "到场时间",
    "开始装车时间",
    "发车时间",
    "装载件数",
    "资料目录",
]


def write_daily_archive(evidences, day_text, output_root, *, captured_at, scanned_runs=None):
    """All supplied run snapshots are fixed BEFORE any PDF/file generation starts.

    Same vehicle ID in different runs represents separate simulated trips. Never
    overwrite, silently deduplicate or fill missing packing geometry.
    """
    day = archive_day(day_text)
    cutoff = timestamp(captured_at)
    if day > cutoff.astimezone(LOCAL_TZ).date():
        raise ValueError("不能归档未来日期")
    selected, seen, sources = [], set(), []
    for evidence in evidences:
        if not verify_evidence(evidence):
            raise ValueError("evidence_fingerprint_mismatch")
        facts = evidence["facts"]
        if facts.get("vehicle_id") is not None:
            raise ValueError("日档必须使用完整运行快照，不能受单车筛选影响")
        sources.append(
            {
                "run_id": facts["run_id"],
                "fingerprint": evidence["fingerprint"],
                "observed_at": evidence["observed_at"],
            }
        )
        for vehicle in facts["vehicles"]:
            op = vehicle["operation"]
            if not departed_on(op, day, cutoff):
                continue
            key = (facts["run_id"], op["vehicle_id"])
            if key in seen:
                raise ValueError("duplicate_run_vehicle")
            seen.add(key)
            ids = [f"{op['lane']}/{r['cargo_id']}" for r in vehicle["planned_records"]]
            loaded = op.get("loaded_cargo_ids") or []
            if (
                not ids
                or len(set(ids)) != len(ids)
                or set(ids) != set(loaded)
                or len(loaded) != len(ids)
            ):
                raise ValueError("已发车车辆的原方案与已装货物不一致，归档已阻断")
            models = [v for v in facts["model"]["vehicles"] if v["vehicle_id"] == op["vehicle_id"]]
            if len(models) != 1 or {b["cargo_id"] for b in models[0]["boxes"]} != set(ids):
                raise ValueError("已发车车辆缺少一致的3D模型")
            selected.append((evidence, vehicle))
    selected.sort(
        key=lambda pair: (
            timestamp(pair[1]["operation"]["departed_at"]),
            pair[0]["facts"]["run_id"],
            pair[1]["operation"]["vehicle_id"],
        )
    )
    if not selected:
        raise ValueError("所选日期截至归档时刻没有已发车车辆，不生成空档案")
    archive_id = cutoff.astimezone(LOCAL_TZ).strftime("%H%M%S") + "-" + uuid4().hex[:12]
    directory = Path(output_root) / "daily-departures" / day_text / archive_id
    # Chromium file:// navigation on Windows can reject long paths even when
    # Python writes them successfully. Fail before creating a misleading archive.
    if os.name == "nt":
        for index, (evidence, vehicle) in enumerate(selected, 1):
            label = (
                re.sub(
                    r"[^A-Za-z0-9\u4e00-\u9fff._-]+", "_", vehicle["operation"]["vehicle_id"]
                ).strip(" ._")[:48]
                or "vehicle"
            )
            candidate = (
                directory / "vehicles" / f"{index:04d}-{label}-{'0' * 12}" / "loading-guide.html"
            )
            if len(str(candidate.resolve())) >= 250:
                raise ValueError(
                    "归档目录过深，Windows浏览器可能无法打开单车资料；请将LOADAGENT_OUTPUT_ROOT设置为较短目录后重试"
                )
    directory.mkdir(parents=True, exist_ok=False)
    try:
        rows, links = [], []
        for index, (evidence, vehicle) in enumerate(selected, 1):
            op = vehicle["operation"]
            suffix = sha256(
                canonical_bytes([evidence["facts"]["run_id"], op["vehicle_id"]])
            ).hexdigest()[:12]
            # No untrusted identifier is ever used as a filesystem path.
            label = (
                re.sub(r"[^A-Za-z0-9\u4e00-\u9fff._-]+", "_", op["vehicle_id"]).strip(" ._")[:48]
                or "vehicle"
            )
            relative = f"vehicles/{index:04d}-{label}-{suffix}"
            target = directory / relative
            one = _single_vehicle(evidence, vehicle)
            write_calendar_bundle(one, output_root, bundle_directory=target)
            cargo = _cargo_rows(evidence, vehicle)
            _sheet(target / "cargo-list.xlsx", CARGO_HEADERS, cargo)
            steps = "".join(
                "<li>第"
                + escape(str(r[10]))
                + "步：取货物 <b>"
                + escape(str(r[2]))
                + "</b>（"
                + escape(str(r[3]))
                + "），按原方案方向 "
                + escape(str(r[14]))
                + " 放至车厢坐标 x="
                + escape(str(r[11]))
                + "、y="
                + escape(str(r[12]))
                + "、z="
                + escape(str(r[13]))
                + " cm；放置尺寸 "
                + " × ".join(escape(str(v)) for v in r[6:9])
                + " cm。</li>"
                for r in cargo
            )
            guide = (
                '<!doctype html><meta charset="utf-8"><title>装车指导</title><h1>原方案装车指导</h1><p>车辆：'
                + escape(op["vehicle_id"])
                + "</p><p>SIMULATION_ONLY：按原求解器装序与车厢坐标展示。抓取点、现场取货位置和设备路径未接入，不能作为机器人指令或现场放行批准。此车已模拟发车，以下为留存的原装序，不是要求重新装车。</p><ol>"
                + steps
                + '</ol><p><a href="loading-3d.html">查看本车3D</a> · <a href="cargo-list.xlsx">货物清单</a> · <a href="report.pdf">报告PDF（含装序）</a></p>'
            )
            (target / "loading-guide.html").write_text(guide, encoding="utf-8")
            metadata = {
                "run_id": evidence["facts"]["run_id"],
                "vehicle_id": op["vehicle_id"],
                "departed_at": op["departed_at"],
                "source_fingerprint": evidence["fingerprint"],
                "vehicle_fingerprint": one["fingerprint"],
                "scope": "SIMULATION_ONLY",
            }
            (target / "vehicle.json").write_bytes(canonical_bytes(metadata))
            vehicle_manifest_path = target / "manifest.json"
            if vehicle_manifest_path.exists():
                vehicle_manifest = json.loads(vehicle_manifest_path.read_text(encoding="utf-8"))
                vehicle_manifest["files"] = {
                    p.name: sha256(p.read_bytes()).hexdigest()
                    for p in target.iterdir()
                    if p.is_file() and p != vehicle_manifest_path
                }
                vehicle_manifest_path.write_bytes(canonical_bytes(vehicle_manifest))
            model = one["facts"]["model"]["vehicles"][0]
            row = [
                evidence["facts"]["run_id"],
                op["vehicle_id"],
                op["lane"],
                op.get("vehicle_type_id", model.get("vehicle_type", "未提供")),
                op.get("arrived_at"),
                op.get("loading_started_at"),
                op["departed_at"],
                len(cargo),
                relative,
            ]
            rows.append(row)
            links.append(
                "<tr>"
                + "".join("<td>" + escape(str(v or "")) + "</td>" for v in row[:-1])
                + '<td><a href="'
                + relative
                + '/loading-3d.html">3D</a> · <a href="'
                + relative
                + '/cargo-list.xlsx">货物清单</a> · <a href="'
                + relative
                + '/loading-guide.html">装车指导</a></td></tr>'
            )
        _sheet(directory / "vehicles.xlsx", SUMMARY_HEADERS, rows)
        notice = "按北京时间实际模拟发车日期及各运行冻结快照，汇总当前后台成功载入的全部运行；同车编号跨运行分别列示，不按车型合并。只包含截至本次采集时刻已发车的车辆，当天后续发车需再次归档。不是企业现场发车证明。"
        index = (
            '<!doctype html><meta charset="utf-8"><title>每日发车归档</title><style>body{font-family:Arial,sans-serif;padding:24px}td,th{border:1px solid #ddd;padding:8px}table{border-collapse:collapse}</style><h1>'
            + escape(day_text)
            + " 发车资料归档</h1><p>"
            + notice
            + "</p><p>采集截止："
            + escape(captured_at)
            + "；已发车 "
            + str(len(rows))
            + " 辆次。</p><table><tr>"
            + "".join("<th>" + escape(h) + "</th>" for h in SUMMARY_HEADERS)
            + "</tr>"
            + "".join(links)
            + "</table>"
        )
        (directory / "index.html").write_text(index, encoding="utf-8")
        manifest = {
            "contract_version": "calendar-daily-archive-v1",
            "status": "COMPLETE",
            "scope": "SIMULATION_ONLY",
            "date": day_text,
            "timezone": "Asia/Shanghai",
            "captured_at": captured_at,
            "vehicle_count": len(rows),
            "sources": sources,
            "scanned_runs": scanned_runs if scanned_runs is not None else sources,
            "vehicles": [dict(zip(SUMMARY_HEADERS, r)) for r in rows],
            "coverage": notice,
            "files": {
                p.relative_to(directory).as_posix(): sha256(p.read_bytes()).hexdigest()
                for p in sorted(directory.rglob("*"))
                if p.is_file()
            },
        }
        (directory / "manifest.json").write_bytes(canonical_bytes(manifest))
        zip_path = directory / "daily-archive.zip"
        partial_zip = directory / "daily-archive.zip.partial"
        with ZipFile(partial_zip, "x", ZIP_DEFLATED) as archive:
            for path in sorted(directory.rglob("*")):
                if path.is_file() and path not in (zip_path, partial_zip):
                    archive.write(path, path.relative_to(directory).as_posix())
        partial_zip.rename(zip_path)
        digest = sha256(zip_path.read_bytes()).hexdigest()
        (directory / "SHA256SUMS.txt").write_text(
            digest + "  daily-archive.zip\n", encoding="utf-8"
        )
        return {
            "directory": str(directory.resolve()),
            "manifest": manifest,
            "filename": f"daily-{day_text}-{archive_id}.zip",
            "sha256": digest,
            "data": zip_path.read_bytes(),
        }
    except Exception as exc:
        if (directory / "manifest.json").exists():
            failed_manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
            failed_manifest["status"] = "FAILED"
            (directory / "manifest.json").write_bytes(canonical_bytes(failed_manifest))
        (directory / "EXPORT_FAILED.json").write_bytes(
            canonical_bytes({"status": "FAILED", "error_type": type(exc).__name__})
        )
        raise
