"""Check sample coverage and two recorded margin measures of the linked F08 batches."""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import linked_timing as timing


TICKET_COLUMNS = {7: "目的网点", 9: "干线批次", 16: "件数", 17: "重量(KG)", 18: "体积"}
BATCH_COLUMNS = {14: "运输费合计", 15: "实际运费", 16: "单车毛利", 17: "装车件数", 18: "装车重量",
                 19: "装车体积", 20: "总单数"}
LOAD_FIELDS = ("T_waybills", "Q_pieces", "R_weight", "S_volume")
MONEY_FIELDS = ("N_transport_fee", "O_actual_freight", "P_reported_margin", "O_minus_N")
RELATIONS = ("equal", "short", "exceeds", "missing")
THRESHOLD = 3000
CELLS = {(True, True): "both_ge", (True, False): "only_O_minus_N_ge",
         (False, True): "only_P_ge", (False, False): "neither_ge"}


def _numeric(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _comparison(ticket_values, registered):
    if registered is None or any(value is None for value in ticket_values):
        return "missing"
    total = sum(ticket_values)
    if total == registered:
        return "equal"
    return "short" if total < registered else "exceeds"


def _linked_loads(tickets, departures):
    by_key = defaultdict(list)
    for departure in departures:
        if timing._nonblank(departure.batch_key):
            by_key[departure.batch_key].append(departure)

    loads = defaultdict(list)
    for destination, batch, *fields in tickets:
        candidates = by_key.get(batch, ())
        if len(candidates) == 1 and timing._nonblank(destination) and destination == candidates[0].destination:
            loads[candidates[0].row].append(tuple(map(_numeric, fields)))
    return loads


def _summarize(loads, registered):
    timing.check(loads.keys() == registered.keys(), "linked F08 source row coverage mismatch")
    comparisons = {field: Counter(dict.fromkeys(RELATIONS, 0)) for field in LOAD_FIELDS}
    money_coverage = {field: {"nonmissing": 0, "zero": 0} for field in MONEY_FIELDS}
    four_cells = dict.fromkeys(CELLS.values(), 0)
    all_four_equal = 0
    for row, sample in loads.items():
        transport, freight, reported, pieces, weight, volume, count = map(_numeric, registered[row])
        sample_columns = ([len(sample)], *zip(*sample, strict=True))
        results = [_comparison(values, value) for values, value in
                   zip(sample_columns, (count, pieces, weight, volume), strict=True)]
        for field, relation in zip(LOAD_FIELDS, results, strict=True):
            comparisons[field][relation] += 1
        all_four_equal += all(result == "equal" for result in results)

        difference = None if transport is None or freight is None else freight - transport
        for field, amount in zip(MONEY_FIELDS, (transport, freight, reported, difference), strict=True):
            money_coverage[field]["nonmissing"] += amount is not None
            money_coverage[field]["zero"] += amount == 0
        if difference is not None and reported is not None:
            four_cells[CELLS[difference >= THRESHOLD, reported >= THRESHOLD]] += 1

    common = sum(four_cells.values())
    return {
        "linked_waybills": sum(map(len, loads.values())),
        "linked_f08_batches": len(loads),
        "sample_vs_f08_batches": {field: dict(counts) for field, counts in comparisons.items()},
        "batches_equal_on_all_four_fields": all_four_equal,
        "money": {
            "threshold_yuan": THRESHOLD,
            "field_coverage_batches": money_coverage,
            "common_denominator_batches": common,
            "missing_either_measure_batches": len(loads) - common,
            "at_or_above_threshold_common_batches": four_cells,
        },
    }


def build() -> tuple[dict, dict[str, tuple[Path, str]]]:
    """Return only aggregate counts and pinned input identities for the frozen scope."""
    baseline, pins = timing.build()
    linkage = baseline["linkage"]
    timing.check(linkage["waybills"]["uniquely_linked_same_destination"] == 928
                 and linkage["linked_f08_batches"] == 51, "unexpected frozen F08 linkage")

    row_map, expected = pins["linked_frozen_row_map"]
    data = row_map.read_bytes()
    timing.check(hashlib.sha256(data).hexdigest() == expected, "frozen original row map changed")
    selected = defaultdict(set)
    for line in data.decode("utf-8-sig").splitlines():
        record = json.loads(line)
        if record["source"] in timing.WAYBILL_SOURCES:
            selected[record["source"]].add(record["row"])
    tickets = []
    for source in timing.WAYBILL_SOURCES:
        path, sha = pins["linked_" + source]
        tickets.extend(values for _, values in timing._selected_columns(
            source, path, sha, "运单列表", TICKET_COLUMNS, selected[source]
        ))
    timing.check(len(tickets) == baseline["cohort_waybills"] == timing.COHORT_WAYBILLS,
                 "frozen waybill count mismatch")

    path, sha = pins["linked_F08"]
    departures = []
    for row, values in timing._selected_columns("F08", path, sha, "车辆配载", timing.DEPARTURE_COLUMNS):
        serial, destination, batch, _ = values
        if serial != "合计" and any(map(timing._nonblank, values)):
            departures.append(timing.Departure(row, batch, destination, None))
    loads = _linked_loads(tickets, departures)
    timing.check(sum(map(len, loads.values())) == 928 and len(loads) == 51,
                 "recomputed frozen F08 linkage mismatch")
    registered = dict(timing._selected_columns("F08", path, sha, "车辆配载", BATCH_COLUMNS, loads.keys()))
    summary = _summarize(loads, registered)
    summary.update({
        "cohort_waybills": len(tickets),
        "scope": baseline["scope"],
        "method": {
            "association": baseline["method"]["association"],
            "load": "Compare sampled waybill count and P/Q/R sums with F08 T/Q/R/S by matched F08 source row. "
                    "Equality is exact in decimal values. Any missing operand makes that comparison missing.",
            "money": "Compute O minus N and preserve P independently, once per matched F08 source row. "
                     "Missing or nonnumeric values stay missing. Numeric zero is observed. "
                     "The four cells share the denominator with both measures available.",
            "interpretation": "The comparisons describe sample coverage of F08 totals and a historical "
                              "comparison of recorded amounts. Complete vehicle contents, final deductions, "
                              "realized profit, and contractual lateness remain unverified.",
        },
    })
    return summary, pins
