"""Describe same-name declarations in pinned 2025 waybill exports."""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from io import BytesIO
from pathlib import Path

import openpyxl

from experiments.linyi_v21.inputs import ROOT, check


PRIVATE = ROOT.parent / "企业数据"
MIN_REFERENCE = 20
COHORT_SIZE = 1399
SOURCE_DAY_LIMITS = {
    "F01": (1, 4), "F02": (5, 8), "F03": (9, 12), "F04": (13, 16),
    "F05": (17, 20), "F06": (21, 24), "F07": (25, 27),
}
EXCLUDED_STATES = frozenset({"取消", "已取消", "作废", "已作废", "撤销", "已撤销", "删除", "已删除"})
FIELDS = ("序号", "运单号", "运单状态", "货物名称", "件数", "重量(KG)", "体积", "开单时间")
STATUSES = ("IN_RANGE_BOTH", "OUTSIDE_EITHER", "LOW_SUPPORT", "NO_REFERENCE", "INVALID_CURRENT")
POSITIONS = ("BELOW", "IN_RANGE", "ABOVE")


def _text(value):
    return "" if value is None else str(value).strip()


def _name(value):
    return re.sub(r"\s+", "", str(value)) if value is not None else ""


def _number(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _positive_finite(value):
    return value is not None and 0 < float(value) < math.inf


def _per_piece(pieces, weight, volume):
    if not _positive_finite(pieces) or pieces != pieces.to_integral_value():
        return None
    if not all(_positive_finite(value) for value in (weight, volume)):
        return None
    pair = (Fraction(weight) / Fraction(pieces), Fraction(volume) / Fraction(pieces))
    return pair if all(_positive_finite(value) for value in pair) else None


def _opened_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.fromisoformat(_text(value)).date()
    except ValueError:
        return None


def _read_source(source, path, sha, counts):
    path = Path(path).resolve()
    check(path.parent == PRIVATE.resolve() and path.suffix.lower() == ".xlsx", "invalid location " + source)
    data = path.read_bytes()
    check(hashlib.sha256(data).hexdigest() == sha, "history hash mismatch " + source)
    start, end = (date(2025, 7, day) for day in SOURCE_DAY_LIMITS[source])

    with BytesIO(data) as stream:
        book = openpyxl.load_workbook(stream, read_only=True, data_only=True)
        try:
            check(book.sheetnames == ["运单列表"], "invalid sheet " + source)
            sheet = book["运单列表"]
            header = next(sheet.values, ())
            check(all(header.count(label) == 1 for label in FIELDS), "invalid header " + source)
            indices = [header.index(label) for label in FIELDS]
            for row in sheet.iter_rows(min_row=2, max_col=max(indices) + 1, values_only=True):
                counts["rows_after_header"] += 1
                serial, bill, status, name, pieces, weight, volume, opened = (row[i] for i in indices)
                bill = _text(bill)
                if not bill or _text(serial) == "合计":
                    counts["non_waybill_rows"] += 1
                    continue
                opened = _opened_date(opened)
                if opened is None or not start <= opened <= end:
                    counts["outside_source_date_or_invalid"] += 1
                    continue
                counts["waybill_rows"] += 1
                status = _text(status)
                if status in EXCLUDED_STATES:
                    counts["cancelled_rows"] += 1
                yield bill, (_name(name), status in EXCLUDED_STATES, _number(pieces), _number(weight), _number(volume))
        finally:
            book.close()


def _waybills(pinned):
    seen = {}
    conflicts = set()
    source_counts = {}
    for source in SOURCE_DAY_LIMITS:
        path, sha = pinned[source]
        counts = dict.fromkeys(("rows_after_header", "non_waybill_rows", "outside_source_date_or_invalid",
                                "waybill_rows", "cancelled_rows"), 0)
        for bill, fields in _read_source(source, path, sha, counts):
            previous = seen.setdefault(bill, fields)
            if fields != previous:
                conflicts.add(bill)
        source_counts[source] = counts
    duplicate_rows = sum(c["waybill_rows"] for c in source_counts.values()) - len(seen)
    valid = [fields for bill, fields in seen.items() if bill not in conflicts and not fields[1]]
    return valid, source_counts, duplicate_rows, len(conflicts)


def _interval(values):
    ordered = sorted(values)
    bounds = []
    for percentile in (5, 95):
        index, remainder = divmod((len(ordered) - 1) * percentile, 100)
        lower = ordered[index]
        if remainder:
            upper = ordered[index + 1]
            lower += (upper - lower) * Fraction(remainder, 100)
        bounds.append(lower)
    return bounds


def _reference_groups(waybills):
    same_name = Counter()
    pairs = defaultdict(list)
    for name, _, pieces, weight, volume in waybills:
        if not name:
            continue
        same_name[name] += 1
        pair = _per_piece(pieces, weight, volume)
        if pair is not None:
            pairs[name].append(pair)
    intervals = {
        name: [_interval(metric) for metric in zip(*observations)]
        for name, observations in pairs.items()
        if len(observations) >= MIN_REFERENCE
    }
    return same_name, {name: len(rows) for name, rows in pairs.items()}, intervals


def _position(value, bounds):
    low, high = bounds
    if value < low:
        return "BELOW"
    if value > high:
        return "ABOVE"
    return "IN_RANGE"


def _compare(order, same_name, usable, intervals):
    name = _name(order["name_for_rules"])
    total, count = same_name.get(name, 0), usable.get(name, 0)
    weight_bounds, volume_bounds = intervals.get(name, (None, None))
    weight_position = volume_position = None
    values = _per_piece(*(_number(order[field]) for field in ("pieces", "weight_raw", "volume_raw")))
    if values is None:
        status = "INVALID_CURRENT"
    elif count == 0:
        status = "NO_REFERENCE"
    elif count < MIN_REFERENCE:
        status = "LOW_SUPPORT"
    else:
        weight_position = _position(values[0], weight_bounds)
        volume_position = _position(values[1], volume_bounds)
        status = "IN_RANGE_BOTH" if weight_position == volume_position == "IN_RANGE" else "OUTSIDE_EITHER"
    return {
        "same_name_waybills": total,
        "usable_reference_waybills": count,
        "weight_kg_per_piece_p05_p95": [float(x) for x in weight_bounds] if weight_bounds is not None else None,
        "volume_m3_per_piece_p05_p95": [float(x) for x in volume_bounds] if volume_bounds is not None else None,
        "weight_position": weight_position,
        "volume_position": volume_position,
        "status": status,
    }


def analyze_history(inputs, pinned):
    """Return aggregate evidence and an alias-only restricted detail table."""
    orders, aliases = inputs["orders"], inputs["alias"]
    expected_aliases = {f"C{i:04d}" for i in range(1, COHORT_SIZE + 1)}
    check(len(orders) == COHORT_SIZE and orders.keys() == aliases.keys()
          and set(aliases.values()) == expected_aliases, "wrong history comparison cohort")
    check(all(source in pinned for source in SOURCE_DAY_LIMITS), "history source not pinned")
    waybills, source_counts, duplicate_rows, conflicting_ids = _waybills(pinned)
    same_name, usable, intervals = _reference_groups(waybills)

    details = {
        aliases[key]: _compare(orders[key], same_name, usable, intervals)
        for key in sorted(orders, key=aliases.__getitem__)
    }
    values = details.values()
    status_counts = Counter(row["status"] for row in values)
    pos_counts = {measure: Counter(row[measure + "_position"] for row in values) for measure in ("weight", "volume")}
    summary = {
        "cohort_waybills": len(details),
        "history_opened_dates": ["2025-07-01", "2025-07-27"],
        "source_counts": source_counts,
        "historical_waybills_after_deduplication_and_status_filter": len(waybills),
        "historical_waybills_with_name": sum(same_name.values()),
        "historical_waybills_with_name_and_both_valid_measures": sum(usable.values()),
        "duplicate_waybill_rows_beyond_first": duplicate_rows,
        "conflicting_waybill_ids_excluded": conflicting_ids,
        "threshold": MIN_REFERENCE,
        "quantile_definition": "Use zero-based h=(n-1)p and linear interpolation at p=0.05 and p=0.95. Both bounds are inclusive. Each waybill has equal weight.",
        "status_counts": {status: status_counts[status] for status in STATUSES},
        "position_counts": {
            measure: {position: counts[position] for position in POSITIONS}
            for measure, counts in pos_counts.items()
        },
        "interpretation": {
            "reference": "Use original historical waybill declarations. Remove Unicode whitespace from names and match exactly.",
            "validity": "Use nonblank waybill IDs on the source date range, excluding the total row and explicit cancelled states. Keep one row per identical analysis signature and exclude conflicting IDs.",
            "units": "Divide declared total kg and m3 by positive integer pieces. Use both positive, finite measures together. The m3 unit and F11 kg follow the existing field dictionary and experiment contract.",
            "support": "NO_REFERENCE means zero usable historical waybills. LOW_SUPPORT means 1–19 usable historical waybills. INVALID_CURRENT takes precedence and yields no position.",
            "development": "Historical exports are not asserted to be independent of prior development data. The comparison is descriptive and does not train or tune the cargo model.",
            "limitations": "Same names can cover different items, packaging or declaration practices. Historical intervals describe declarations. Use flags to describe deviations from that distribution, with physical error and compatibility still undetermined.",
        },
    }
    return summary, details
