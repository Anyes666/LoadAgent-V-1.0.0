"""Read-only reconciliation of the frozen F11 cohort against the other eleven exports."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal

import openpyxl

from .inputs import CONTRACT, PRIVATE, ROOT, check, digest, read


R32 = ROOT / "research/r32_real_data_audit"
INVENTORY_SHA256 = "7814e58ce0e24ff3c2cbe43b9d3e94c1ed2abadc87de4bcd97306974264aeceb"
TRIPS = {"F08", "F09", "F10"}
KEYS = {"F%02d" % i for i in range(1, 13)}
# Only explicit fields qualify. Arrival check-in, planned departure, vehicle length
# and warehouse entry records cannot establish an individual parcel's scan or shape.
FIELDS = {
    "packaging": ("包装", "包装方式", "包装类型"),
    "dimensions": ("长", "宽", "高"),
    "scan": ("扫描时间", "入库扫描时间"),
    "loading": ("装车时间",),
    "departure": ("发车时间",),
}


def _pin_sources(pinned):
    inventory = R32 / "Data_Inventory.md"
    manifest = R32 / "manifests/inventory.json"
    check(pinned["inventory"] == (inventory, digest(inventory)), "source inventory changed")
    check(digest(manifest) == INVENTORY_SHA256, "R32 inventory changed")
    records = read(manifest)
    frozen = {r["source"]: r for r in records}
    check(set(frozen) == KEYS and len(records) == len(KEYS), "R32 workbook coverage")
    paths = {}
    for line in inventory.read_text(encoding="utf-8-sig").splitlines():
        cells = [s.strip() for s in line.split("|")]
        if len(cells) < 3 or cells[1] not in KEYS or not cells[2].endswith(".xlsx"):
            continue
        source, name = cells[1:3]
        path = PRIVATE / name
        check(source not in paths and name == frozen[source]["file"]
              and path.resolve().is_relative_to(PRIVATE.resolve()), "source inventory mismatch " + source)
        check(path.is_file() and digest(path) == frozen[source]["sha256"], "workbook mismatch " + source)
        paths[source] = (path, frozen[source]["sha256"])
    check(set(paths) == KEYS and paths["F11"] == pinned["F11"], "F11 or source coverage changed")
    paths["r32_inventory"] = (manifest, INVENTORY_SHA256)
    check(all(pinned.get(k, v) == v for k, v in paths.items()), "conflicting workbook pins")
    pinned.update(paths)
    return frozen


def _text(value):
    return "" if value is None else str(value).strip()


def _signature(record, source):
    # Compare waybill quantities, never the load quantities on F12.
    quantity = ("件数", "重量(KG)", "体积")
    if source == "F11":
        quantity = ("件数", "重量", "体积")
    elif source == "F12":
        quantity = ("运单件数", "运单重量(KG)", "运单体积")
    opened, station, name, *values = (_text(record[k]) for k in ("开单时间", "到站", "货物名称", *quantity))
    if not all((opened, station, name, *values)):
        return None
    return datetime.fromisoformat(opened), station, name, *(Decimal(v) for v in values)


def _cohort(rows, refs):
    header = next(rows)
    selected = {ref["row"] for ref in refs.values()}
    signatures, cargo = defaultdict(set), {}
    blank_cells = check_in = 0
    for i, row in enumerate(rows, 2):
        if i not in selected:
            continue
        record = dict(zip(header, row))
        bill, code = _text(record["运单号"]), _text(record["货号"])
        check(code and bill and code not in cargo, "invalid F11 key")
        cargo[code] = bill
        signature = _signature(record, "F11")
        if signature is not None:
            signatures[signature].add(bill)
        blank_cells += sum(bool(_text(v)) for k, v in zip(header, row) if not k)
        check_in += bool(_text(record["货到打卡"]))
    bills = set(cargo.values())
    check(len(refs) == len(selected) == len(cargo) == len(bills), "F11 reference coverage")
    stats = dict(waybills=len(bills), cargo_codes=len(cargo), check_in_nonempty=check_in,
                 unnamed_columns=sum(not k for k in header), unnamed_cells_nonempty=blank_cells,
                 batch_key_columns=sum(k in header for k in ("干线批次", "发站干线批次", "发车批次", "任务号")),
                 complete_signatures=sum(map(len, signatures.values())), unique_signatures=len(signatures),
                 field_columns={k: sum(c in header for c in cols) for k, cols in FIELDS.items()})
    return stats, bills, cargo, signatures


def _sheet(rows, source, frozen, bills, cargo, signatures):
    """Retain only sets of matched F11 keys in memory for deduplication across sources."""
    hits = {label: set() for label in ("waybill_cell", "cargo_code_cell", "exact_waybill",
                                       "strong_signature", "direct", *FIELDS)}
    header = None
    detail = waybill_cells = cargo_cells = incomplete = 0
    for i, row in enumerate(rows, 1):
        # Includes metadata above the header, unnamed columns and totals. A full
        # cell hit outside a waybill column is a lead only, never a link.
        for value in row:
            if value is None:
                continue
            token = _text(value)
            if token in bills:
                waybill_cells += 1
                hits["waybill_cell"].add(token)
            if token in cargo:
                cargo_cells += 1
                hits["cargo_code_cell"].add(cargo[token])
        if i == frozen["header"]:
            header = row
            check(header.count("运单号") == int(source not in TRIPS), "waybill schema " + source)
        if i <= frozen["header"] or i in frozen["nonrecord_rows"] or i in frozen["blank_rows"]:
            continue
        detail += 1
        if source in TRIPS:
            continue
        record = dict(zip(header, row))
        bill = _text(record["运单号"])
        if bill in bills:
            hits["exact_waybill"].add(bill)
        signature = _signature(record, source)
        incomplete += signature is None
        candidates = signatures.get(signature, set())
        hits["strong_signature"].update(candidates)
        if bill not in candidates:
            continue
        hits["direct"].add(bill)
        for kind, cols in FIELDS.items():
            present = [bool(_text(record.get(k))) for k in cols]
            if (all(present) if kind == "dimensions" else any(present)):
                hits[kind].add(bill)
    check(header and i == frozen["rows"] and detail == frozen["valid"], "row coverage " + source)
    summary = dict(sheets=1, rows=i, detail_rows=detail, waybill_column="运单号" in header,
                   field_columns={k: sum(c in header for c in cols) for k, cols in FIELDS.items()},
                   incomplete_signatures=None if source in TRIPS else incomplete,
                   waybill_cells=waybill_cells, cargo_code_cells=cargo_cells, **_counts(hits))
    return summary, hits


def _counts(hits):
    return {**{k + "_orders": len(v) for k, v in hits.items() if k not in FIELDS},
            "recovered_orders": {k: len(hits[k]) for k in FIELDS}}


def file_audit(inputs, pinned):
    """Audit only the acquired F11 row identities. Return aggregate counts and extend source pins."""
    frozen = _pin_sources(pinned)
    refs = inputs["refs"]
    check(len(refs) == CONTRACT["sample"] and refs.keys() == inputs["orders"].keys()
          and all(r["sha256"] == pinned["F11"][1] and r["sheet"] == frozen["F11"]["sheet"]
                  and r["workbook"] == "F11" and r["source_key"] == key for key, r in refs.items()),
          "F11 cohort mismatch")
    sources, totals = {}, defaultdict(set)
    for source in ["F11", *sorted(KEYS - {"F11"})]:
        book = openpyxl.load_workbook(pinned[source][0], read_only=True, data_only=True)
        try:
            # Each frozen export has one worksheet. Reject any additional or hidden sheet.
            info = frozen[source]
            check(book.sheetnames == [info["sheet"]] and book.worksheets[0].sheet_state == info["sheet_state"],
                  "worksheet coverage " + source)
            rows = book.worksheets[0].values
            if source == "F11":
                cohort, bills, cargo, signatures = _cohort(rows, refs)
                continue
            sources[source], hits = _sheet(rows, source, info, bills, cargo, signatures)
            for label, keys in hits.items():
                totals[label].update(keys)
        finally:
            book.close()
    return dict(sample=len(refs), workbooks=len(frozen), sheets=1 + sum(s["sheets"] for s in sources.values()),
                cohort=cohort, sources=sources, totals=_counts(totals))
