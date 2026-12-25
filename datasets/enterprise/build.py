"""Build aggregate CSVs from five field-restricted R32/R33 derivatives (Python 3.10+)."""
from __future__ import annotations

import argparse
import csv
from bisect import bisect_right
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path

K = 10
# Intervals use inclusive lower bounds. A tuple of strings means a categorical field.
AXES = {
    "clock": ("小时", (6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23)),
    "day": ("日型", ("weekday", "weekend")),
    "gap": ("秒", (1, 5, 10, 20, 30, 60, 120, 300, 600, 1800)),
    "kg": ("千克", (25, 50, 100, 200, 500, 1000, 2000, 5000)),
    "cube": ("立方米", (0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20)),
    "items": ("件", (2, 5, 10, 25, 50, 100)),
    "inlag": ("秒", (0, 15, 30, 60, 120, 300, 600, 1800, 3600, 10800, 86400)),
    "loadlag": ("小时", (-24, -12, -6, -2, 0, 0.5, 1, 2, 4, 8, 12, 16, 20, 24, 36, 48)),
    "reported": ("小时", (0, 0.1, 12, 24, 36, 48, 60, 72, 96, 120)),
    "revenue": ("元", (10, 25, 50, 75, 100, 200, 400, 800, 1500, 3000)),
    "margin": ("元", (-100, -25, 0, 0.01, 10, 25, 50, 100, 200, 500)),
    "link": ("归批", ("direct", "candidate", "unresolved")),
    "veh_kg": ("千克", (1000, 7500, 15000, 25000)),
    "veh_cube": ("立方米", (5, 20, 60, 90, 120)),
    "tickets": ("票", (2, 5, 10, 20, 40, 60, 80, 100)),
    "pieces": ("件", (10, 50, 100, 250, 500, 1000, 1500)),
    "request": ("需求车型", ("standard", "other", "na")),
    "length": ("米", (13.5,)),
    "planlag": ("秒", (1, 30, 60, 180, 600, 1800, 3600, 7200, 14400, 28800)),
    "linehaul": ("小时", (36, 48, 60, 72)),
    "vehicle_fee": ("元", (5000, 7000, 9000)),
    "total_freight": ("元", (7000, 10000, 15000)),
    "status": ("票时序", ("ordered", "conflict")),
    "departlag": ("小时", (1, 2, 4, 8, 16, 24, 48)),
    "ratio": ("可见票占比", (0.5, 0.75, 0.9)),
    "sequence": ("整批时序", ("ordered", "conflict")),
    "four": ("四项货量", ("equal", "other")),
    "fee": ("元", (4500, 6500, 8500, 10500)),
    "payload": ("千克", (20000, 30000)),
    "actual": ("元", (5000, 10000, 15000)),
    "volume": ("立方米", (50, 100)),
    "batch_margin": ("元", (0, 1000, 2000, 3000, 4000, 5000)),
    "reconcile": ("承运分项", ("matched", "unavailable")),
}
VIEWS = {
    "opened": ("main", "clock"),
    "warehouse": ("main", "day clock"),
    "same_day_gap": ("main", "gap"),
    "loaded": ("main", "clock"),
    "cargo": ("main", "kg cube items"),
    "open_to_in": ("main", "inlag"),
    "in_to_load": ("main", "loadlag"),
    "ticket_transit": ("main", "reported"),
    "ticket_freight": ("main", "revenue"),
    "ticket_margin": ("main", "margin"),
    "extra_cargo": ("extra", "kg cube"),
    "extra_items": ("extra", "items"),
    "extra_freight": ("extra", "revenue"),
    "extra_margin": ("extra", "margin"),
    "linkage": ("orders", "link"),
    "truck_load": ("early", "request veh_kg veh_cube"),
    "truck_units": ("early", "tickets pieces"),
    "departure": ("early", "clock"),
    "departure_vs_plan": ("early", "planlag"),
    "truck_length": ("late", "length"),
    "late_load": ("late", "payload volume"),
    "linehaul": ("late", "linehaul"),
    "vehicle_fee": ("late", "vehicle_fee"),
    "total_freight": ("late", "total_freight"),
    "loaded_to_departure": ("member", "status departlag"),
    "coverage": ("chain", "sequence ratio"),
    "quantities": ("chain", "four"),
    "fee_by_payload": ("chain", "fee payload reconcile"),
    "actual_by_volume": ("chain", "actual volume"),
    "reported_margin": ("chain", "batch_margin"),

}


def cuts(axis):
    values = AXES[axis][1]
    return tuple(Decimal(str(v)) for v in values) if not isinstance(values[0], str) else ()


CUTS = {axis: cuts(axis) for axis in AXES}


def encode(axis, value):
    if value is None or value == "":
        return "na"
    bounds = CUTS[axis]
    if not bounds:
        if value not in AXES[axis][1]:
            raise ValueError("Unexpected category")
        return value
    number = Decimal(value)
    if not number.is_finite():
        raise ValueError("Nonfinite value")
    return f"b{bisect_right(bounds, number):02d}"


def time(s):
    return datetime.fromisoformat(s) if s else None


def diff(end, start, scale=1):
    if end is None or start is None:
        return None
    return Decimal(int((end - start).total_seconds())) / scale


def read(folder, name, columns):
    with (folder / f"{name}.csv").open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        indices = [header.index(col) for col in columns.split()]
        for row in reader:
            if len(row) != len(header):
                raise ValueError("Malformed CSV")
            yield tuple(row[i] for i in indices)


def aggregate(r32, r33):
    tables = {view: Counter() for view in VIEWS}

    def count(view, *values):
        axes = VIEWS[view][1].split()
        key = tuple(encode(a, v) for a, v in zip(axes, values, strict=True))
        tables[view][key] += 1

    instants = []
    fields = "opened warehouse_in loaded kg m3 pieces ticket_freight ticket_margin reported_transit_hours"
    for op, wh, ld, kg, m3, pieces, rev, margin, transit in read(r32, "Orders", fields):
        start, warehouse, loaded = map(time, (op, wh, ld))
        if op.startswith("2025-07-"):
            if warehouse is None:
                raise ValueError("Missing main event")
            instants.append(warehouse)
            count("opened", start.hour)
            count("warehouse", "weekday" if warehouse.weekday() < 5 else "weekend", warehouse.hour)
            count("loaded", loaded.hour if loaded else None)
            count("cargo", kg, m3, pieces)
            count("open_to_in", diff(warehouse, start))
            count("in_to_load", diff(loaded, warehouse, 3600))
            count("ticket_transit", transit)
            count("ticket_freight", rev)
            count("ticket_margin", margin)
        elif op.startswith(("2025-12-", "2026-04-")) and warehouse is None and loaded is None:
            count("extra_cargo", kg, m3)
            count("extra_items", pieces)
            count("extra_freight", rev)
            count("extra_margin", margin)
        else:
            raise ValueError("Unexpected order window")

    previous = None
    for current in sorted(instants):
        same = previous is not None and previous.date() == current.date()
        count("same_day_gap", diff(current, previous) if same else None)
        previous = current

    for (grade,) in read(r32, "TripOrders", "grade"):
        count("linkage", {"A": "direct", "C": "candidate", "D": "unresolved"}[grade])

    fields = ("planned_departure departure arrival requested_model vehicle_length "
              "kg m3 tickets pieces vehicle_fee total_freight")
    for pl, dep, arr, model, length, kg, m3, n, pieces, fee, total in read(r32, "VehicleTrips", fields):
        plan, depart, arrival = map(time, (pl, dep, arr))
        if plan and dep.startswith("2025-07-"):
            request = "standard" if model == "普通货车" else ("other" if model else "na")
            count("truck_load", request, kg, m3)
            count("truck_units", n, pieces)
            count("departure", depart.hour)
            count("departure_vs_plan", diff(depart, plan))
        elif not plan and (not dep or dep.startswith(("2026-03-", "2026-04-"))) and total:
            count("truck_length", length)
            count("late_load", kg, m3)
            count("linehaul", diff(arrival, depart, 3600))
            count("vehicle_fee", fee)
            count("total_freight", total)
        else:
            raise ValueError("Unexpected vehicle window")

    bool_label = {"True": "ordered", "False": "conflict"}
    for ordered, ld, dep in read(r33, "ManifestMembers", "chronological loaded departure"):
        count("loaded_to_departure", bool_label[ordered], diff(time(dep), time(ld), 3600))

    fields = ("all_chronological tickets_header tickets_visible four_totals_equal "
              "kg_header m3_header transport_fee actual_freight reported_trip_margin component_reconciled")
    member_count = 0
    for seq, n, seen, eq, kg, m3, fee, actual, margin, check in read(r33, "ChainEvidence", fields):
        member_count += int(seen)
        if not 0 < int(seen) <= int(n):
            raise ValueError("Coverage outside expected range")
        count("coverage", bool_label[seq], Decimal(seen) / Decimal(n))
        count("quantities", {"True": "equal", "False": "other"}[eq])
        state = {"MATCH": "matched", "NOT_COMPARABLE": "unavailable"}[check]
        count("fee_by_payload", fee, kg, state)
        count("actual_by_volume", actual, m3)
        count("reported_margin", margin)


    if member_count != tables["loaded_to_departure"].total() or member_count != tables["linkage"]["direct",]:
        raise ValueError("Member count mismatch")
    return tables


def protect(raw):
    # A pool has no retained dimensions, even if its constituents share a label.
    safe = {key: n for key, n in raw.items() if n >= K}
    pooled = raw.total() - sum(safe.values())
    if pooled:
        if pooled < K:
            smallest = min(safe, key=lambda k: (safe[k], k))
            pooled += safe.pop(smallest)
        safe[("pool",)] = pooled
    if sum(safe.values()) != raw.total() or min(safe.values()) < K:
        raise ValueError("Insufficient support")
    # Largest remainders with a common cohort total rounded down to tens.
    rounded = {key: n // 10 * 10 for key, n in safe.items()}
    extra = (raw.total() - sum(rounded.values())) // 10
    for key in sorted(safe, key=lambda k: (-(safe[k] % 10), k))[:extra]:
        rounded[key] += 10
    return rounded


def write(folder, name, header, rows):
    with (folder / name).open("x", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(header.split())
        writer.writerows(rows)


def build(r32, r33, out):
    raw = aggregate(r32, r33)
    rows, views, bins = [], [], []
    cohorts = Counter()
    for view, (cohort, axes) in VIEWS.items():
        n = raw[view].total()
        if cohort in cohorts and cohorts[cohort] != n:
            raise ValueError("Different denominators")
        cohorts[cohort] = n
        for key, value in sorted(protect(raw[view]).items()):
            rows.append((view, *key, *([""] * (3 - len(key))), value))
        axis_list = axes.split()
        views.append((view, cohort, *axis_list, *([""] * (3 - len(axis_list)))))
    if cohorts["orders"] != cohorts["main"] + cohorts["extra"]:
        raise ValueError("Order denominator mismatch")
    for axis, (unit, values) in AXES.items():
        if CUTS[axis]:
            for i in range(len(values) + 1):
                bins.append((axis, unit, f"b{i:02d}", values[i-1] if i else "",
                             values[i] if i < len(values) else ""))
        else:
            bins.extend((axis, unit, v, "", "") for v in values if v != "na")
    out.mkdir(parents=True, exist_ok=True)
    write(out, "views.csv", "view cohort x y z", views)
    write(out, "bins.csv", "axis unit code lower upper", bins)
    write(out, "histograms.csv", "view x y z n10", rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("r32", "r33", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    build(args.r32, args.r33, args.out)
