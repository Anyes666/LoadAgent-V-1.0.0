"""Independently reconcile the frozen development cohort with its original F11 export."""

from collections import Counter
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import openpyxl
from openpyxl.utils import column_index_from_string, get_column_letter

from experiments.linyi_cargo_fit.inputs import lines, unique
from experiments.linyi_cargo_fit.verify import audit_index
from experiments.linyi_operations.income import DEDUCT, PAY
from experiments.linyi_service import archive as old, clues
from experiments.linyi_warehouse.batch import ENTERPRISE, FIT, FIT_PIN, ROOT
from experiments.linyi_warehouse.money import _fen
from experiments.linyi_warehouse.road import INVENTORY, _point_map, _registration_clock


INPUT_RUN = "RUN_20261215_122001_inputs"
INPUT_PIN = "059a16fa52bbeccae6b9db0d5b589707688bc74dd71c6145dee89d70c4e14678"
COHORT_SIZE = 1399
COLUMNS = {
    "运单号": "C", "开单时间": "E", "目的网点": "G", "货物名称": "J",
    "件数": "K", "重量": "L", "体积": "M", "合计运费": "T", "单票毛利": "AE",
    "净运费": "AN", "代收运费": "AP", "结算干线费": "AR",
}
QUANTITIES = (("件数", 1, "pieces", "pieces"), ("重量", 1000, "weightG", "weight_g"),
              ("体积", 10**9, "declaredMm3", "declared_mm3"))
FEES = {"合计运费": "freightFen", "净运费": "netFreightFen",
        "结算干线费": "settledLineFen", "单票毛利": "reportedTicketFen"}
OLD_CARGO = {"kind": "oldKind", "reason": "oldReason", "signals": "oldSignals",
             "route": "oldRoute", "hint": "oldHint"}


def _pin(alias, path, expected, origin=None):
    old.check(old.digest(path) == expected, "资料版本不符 " + alias)
    return path


def _controlled(path):
    path = path.resolve()
    old.check(path.is_relative_to(ENTERPRISE.resolve()), "F11 资料须位于受控企业数据目录")
    return path


def _header(head):
    fields = (*COLUMNS, *PAY, *DEDUCT)
    old.check(all(head.count(field) == 1 for field in fields), "F11 表头缺列或重复")
    columns = {field: head.index(field) for field in fields}
    old.check(all(get_column_letter(columns[field] + 1) == col for field, col in COLUMNS.items())
              and not {"入库时间", "入库扫描时间"}.intersection(head), "F11 字段位置或时钟定义不符")
    return columns


def _amounts(raw, expected):
    values = {field: _fen(raw[field], field) for field in (*FEES, *PAY, *DEDUCT)}
    for field, alias in FEES.items():
        observed = values[field]
        old.check(type(observed) is type(expected[alias]) and observed == expected[alias],
                  "F11 冻结票侧金额不符 " + field)
    gross, net = values["合计运费"], values["净运费"]
    payments = [values[field] for field in PAY if values[field] is not None]
    deductions = sum(values[field] or 0 for field in DEDUCT)
    old.check(gross is not None and net is not None and gross >= 0 and net >= 0
              and bool(payments) and gross == sum(payments) and net == gross - deductions,
              "F11 票侧金额分项未勾稽")
    return values


def _quantities(raw, bill, record):
    for field, scale, alias, archived in QUANTITIES:
        try:
            amount = Decimal(str(raw[field]))
        except InvalidOperation:
            raise ValueError("F11 票侧申报数量无效 " + field) from None
        old.check(amount.is_finite() and type(bill[alias]) is int and bill[alias] > 0
                  and amount * scale == bill[alias] == record[archived], "F11 申报数量不符 " + field)


def _workbook(source, spec, refs, points, cohort, frozen, keys, study_day):
    by_row = unique(refs.values(), "row")
    identifiers, names, private_index = set(), {}, {}
    days, quantities, amounts, present = Counter(), Counter(), Counter(), Counter()
    with closing(openpyxl.load_workbook(source, read_only=True, data_only=True)) as book:
        old.check(len(book.worksheets) == 1, "F11 应只有一张原始表")
        sheet = book.worksheets[0]
        old.check(sheet.title == spec["sheet"], "F11 原始工作表不符")
        rows = sheet.values
        columns = _header(next(rows, ()))
        unused = tuple(column_index_from_string(c) - 1 for c in ("N", "O", "P"))
        for row_number, row in enumerate(rows, 2):
            waybill = str(row[columns["运单号"]] or "").strip()
            if not waybill:
                continue
            old.check(waybill not in identifiers, "F11 原表运单身份重复")
            identifiers.add(waybill)
            opened = _registration_clock(row[columns["开单时间"]])
            old.check(opened is not None, "F11 开单时间缺失或格式不符")
            days[opened.date().isoformat()] += 1
            stop = points.get(row[columns["目的网点"]])
            selected = opened.date() == study_day and stop is not None
            old.check(selected == (row_number in by_row), "F11 研究日与冻结目的点的筛选结果不符")
            if not selected:
                continue

            ref = by_row[row_number]
            ticket = ref["ticket"]
            bill, record = cohort[ticket], frozen[ticket]
            raw = {field: row[index] for field, index in columns.items()}
            old.check(opened.microsecond == 0 and opened == datetime.fromisoformat(record["opened"])
                      and stop == bill["stop"] == record["stop"] and bill["lane"] == record["lane"],
                      "F11 开单时间或目的点与冻结记录不符")
            old.check(all(row[index] is None for index in unused), "F11 冻结范围 N 至 P 列应为空")
            _quantities(raw, bill, record)
            for _, _, alias, _ in QUANTITIES:
                quantities[alias] += bill[alias]
            values = _amounts(raw, keys[ticket]["fees"])
            for field in FEES:
                if values[field] is not None:
                    amounts[field] += values[field]
                    present[field] += 1
            names[ticket] = raw["货物名称"]
            private_index[ticket] = dict(source="F11", row=row_number, source_sha256=ref["sha256"],
                                         opened_s=opened.hour * 3600 + opened.minute * 60 + opened.second)

    old.check(len(identifiers) == spec["valid"] and private_index.keys() == refs.keys(), "F11 复核范围不完整")
    _, tags = clues.inspect_names(names, list(cohort.values()))
    for ticket, tag in tags.items():
        archived, bill, record = keys[ticket], cohort[ticket], frozen[ticket]
        old.check(all(archived[k] == value for k, value in tag.items())
                  and all(archived[k] == bill[field] for field, k in OLD_CARGO.items())
                  and archived["ref"] == record["history"]["status"]
                  and all(record[k] == bill[k] for k in ("flags", "route", "hint")),
                  "F11 品名线索或冻结货形分类不符")
        private_index[ticket]["name_group"] = tag["group"]
    fee_totals = {field: dict(n=present[field], sum_fen=amounts[field] if present[field] else None) for field in FEES}
    return private_index, dict(sorted(days.items())), dict(quantities), fee_totals


def audit(payload, keys):
    """Return aggregate source checks and a private index for in-memory use only."""
    public_dir, private_dir, _ = old.parent(INPUT_RUN, "inputs")
    manifest = old.read(_pin("LY-SVC-1.0 manifest", public_dir / "manifest.json", INPUT_PIN))
    key_path = _controlled(private_dir / "keys.json")
    archived_keys = old.read(_pin("LY-SVC-1.0 keys", key_path, manifest["private_hashes"]["keys.json"]))
    old.check(old.canonical(payload) == manifest["inputIdentity"] and old.canonical(keys) == old.canonical(archived_keys),
              "LY-SVC-1.0 输入与冻结版本不符")
    income = old.read(_pin("LY-SVC-1.0 income", public_dir / "income.json", manifest["outputs"]["income.json"]))

    fit = old.read(_pin("LY-CARGO-FIT-1.2 manifest", FIT / "manifest.json", FIT_PIN))
    hashes = fit["data_hash"]
    index_sha = fit["private_hashes"]["row_index.jsonl"]
    declarations_sha = fit["private_hashes"]["tickets.jsonl"]
    old.check(fit["status"] == "SUCCESS" and all(manifest["data_hash"][k] == h for k, h in {
        "history_fit": FIT_PIN, "sem_row_index": index_sha, "declarations": declarations_sha,
        "inc_F11": hashes["F11"], "hist_road_point_map": hashes["stop_mapping"],
    }.items()), "F11 冻结来源证据不一致")
    vault = _controlled(ROOT.parent / fit["private_output"])
    refs = unique(lines(_pin("F11 row index", _controlled(vault / "row_index.jsonl"), index_sha)), "ticket")
    frozen = unique(lines(_pin("F11 declarations", _controlled(vault / "tickets.jsonl"), declarations_sha)), "ticket")
    entries = old.read(_pin("F11 registry", ROOT / INVENTORY, hashes["r32_inventory"]))
    spec = unique((r for r in entries if r["source"] == "F11"), "source")["F11"]
    cohort = unique(payload["legacy"]["variants"]["return"])
    old.check(spec["sha256"] == hashes["F11"] and len(refs) == COHORT_SIZE == fit["checks"]["reference_rows"]
              and refs.keys() == frozen.keys() == cohort.keys() == keys.keys()
              and all(ref["workbook"] == "F11" and ref["sheet"] == spec["sheet"]
                      and ref["sha256"] == hashes["F11"] and ref["waybill_unique"] is True
                      and ref["linked_by"] == "sha256+sheet+row" and type(ref["row"]) is int and ref["row"] >= 2
                      for ref in refs.values()), "F11 冻结来源行身份不符")
    audit_index(refs)
    source = _pin("F11 workbook", _controlled(ENTERPRISE / spec["file"]), hashes["F11"])
    study_day = date.fromisoformat(payload["day"])
    index, days, quantities, fees = _workbook(
        source, spec, refs, _point_map(_pin, hashes), cohort, frozen, keys, study_day)
    balances = fit["checks"]["balances"]
    old.check(quantities == {alias: balances[archived] for _, _, alias, archived in QUANTITIES}
              and fees == {k: income["f11"]["amounts"][k] for k in FEES}
              and income["f11_all"]["n"] == sum(days.values())
              and days == {study_day.isoformat(): spec["valid"]}, "F11 原表合计或日期覆盖与冻结来源不符")

    public = dict(
        source="F11", source_sha256=hashes["F11"], verified=len(index), columns=dict(COLUMNS),
        upstream=dict(run=INPUT_RUN, inputs_manifest_sha256=INPUT_PIN, row_index_sha256=index_sha,
                      declarations_sha256=declarations_sha, point_map_sha256=hashes["stop_mapping"],
                      cargo_fit_manifest_sha256=FIT_PIN),
        totals=dict(tickets=len(index), **quantities, freightFen=fees["合计运费"]["sum_fen"],
                    netFreightFen=fees["净运费"]["sum_fen"], fee_fields=fees,
                    points=len({b["stop"] for b in cohort.values()}), lanes=len({b["lane"] for b in cohort.values()})),
        timestamps=dict(opened_column="E", opened_verified=len(index), timezone="Asia/Shanghai",
                        actual_warehouse_scans=0, ap_heading="代收运费", extra_empty_columns="N:P"),
        date_coverage=dict(opened_by_date=days, workbook_tickets=sum(days.values()),
                           same_day_outside_cohort=days[study_day.isoformat()] - len(index),
                           prior_full_workbook_income_review=True, independent_holdout_dates=0),
        cargo=dict(outward_class_checked=len(index), name_groups=dict(sorted(Counter(
            v["name_group"] for v in index.values()).items())), measured_shapes=0,
            provenance="沿用 LY-CARGO-FIT-1.2 与 LY-SVC-1.0 的冻结申报分类并重跑 F11 品名筛查，仅用于复核。"),
        limits=["E 列开单时刻可追溯至 F11。AP 为代收运费，F11 缺实际入库扫描时刻。",
                "F11 仅覆盖一个开单日。队列外记录同日且已纳入前轮全表金额核对，不能作为独立日期留出。",
                "票侧登记运费用于仿真金额代理。企业实收、承运关系、实际货形、服务工时和交接均待核。",
                "原始票号、货名、部门、司乘、车牌及私有行索引限受控查验。"])
    return public, index
