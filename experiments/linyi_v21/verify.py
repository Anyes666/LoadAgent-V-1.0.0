"""Independent, small-case verifiers. No claim about real operability."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import combinations
from math import prod

from .inputs import check


def verify_piece(order, item):
    check((item["id"], item["stop"], item["lane"]) ==
          (order["id"], order["candidate_stop_id"], order["lane_id"]), "identity")
    check(item["pieces"] == order["pieces"] and all(type(i) is int and i > 0 for i in item["mm"]), "shape")
    groups = item["mass_groups"]
    check(all(x["count"] > 0 and x["grams"] > 0 for x in groups), "nonpositive mass")
    check(sum(x["count"] for x in groups) == order["pieces"], "units")
    check(sum(x["count"]*x["grams"] for x in groups) == item["weight_g"] ==
          Decimal(order["weight_raw"])*1000, "mass")
    check(item["declared_mm3"] == Decimal(order["volume_raw"])*10**9, "volume")
    check(prod(item["mm"])*order["pieces"] == item["outer_mm3"] ==
          item["declared_mm3"] + item["residual_mm3"] and item["residual_mm3"] >= 0, "rounding")
    check(item["scan_proxy"] == order["scan_proxy"] and
          datetime.fromisoformat(item["deadline_proxy"])-datetime.fromisoformat(item["scan_proxy"])
          == timedelta(days=2), "clock")
    check(not item["measured"] and not item["physical_execution_allowed"], "authority")


def verify_layout(cargo, layout, spec):
    dims = {c["id"]: c["mm"] for c in cargo}
    expected = {(c["id"], i) for c in cargo for i in range(c["pieces"])}
    check(len(dims) == len(cargo) and len(layout) == len(expected) and
          {(r[0], r[1]) for r in layout} == expected, "piece continuity")
    check(sum(c["weight_g"] for c in cargo) <= spec["payload_g"], "payload")
    check(sum(prod(c["mm"])*c["pieces"] for c in cargo) <= spec["limit_mm3"], "volume")
    boxes = []
    for ident, _, x, y, z in layout:
        l, w, h = dims[ident]
        check(x >= 0 and y >= 0 and z == 0 and x+l <= spec["mm"][0] and
              y+w <= min(spec["mm"][1], spec["door_mm"][0]) and
              h <= min(spec["mm"][2], spec["door_mm"][1]), "envelope")
        boxes.append((x, y, x+l, y+w))
    for a, b in combinations(boxes, 2):
        if max(a[1], b[1]) < min(a[3], b[3]):
            check(a[0] >= b[2], "overlap or blocked straight loading path")


def verify_bookings(rows, cargo, vehicles, cfg):
    intervals = defaultdict(list)
    seen_orders, seen_offers = set(), set()
    for row in rows:
        if row["status"] != "SHADOW_RESERVED":
            continue
        check(not row["dispatch_authorized"] and not row["physical_execution_allowed"], "release")
        ids = {k for k, *_ in row["layout"]}
        check(not ids.intersection(seen_orders) and row["offer"] not in seen_offers, "double reservation")
        seen_orders.update(ids)
        seen_offers.add(row["offer"])
        items = [cargo[key] for key in ids]
        check(len({(c["lane"],c["stop"]) for c in items}) == 1, "stop")
        verify_layout(items, row["layout"], vehicles[row["model"]])
        start, load, end, depart = (row[k] for k in ["start", "load", "finish", "depart"])
        check(row["request"] <= row["confirmed"] <= row["eta"] <= row["entered"] <= start, "arrival")
        check(row["request"] <= row["staged"] <= start, "staging")
        check((load-start, end-load, depart-end) ==
              (cfg["prepare_s"], cfg["per_unit_s"]*len(row["layout"]), cfg["seal_s"]), "duration")
        lo, hi = cfg["shift_s"]
        if (lo,hi) != (0,86400):
            check(lo <= start%86400 and depart-(start//86400)*86400 <= hi, "shift")
        check(len(set(row["slots"])) == len(row["slots"]) == len(row["layout"]), "slots")
        for c in items:
            ready = (datetime.fromisoformat(c["scan_proxy"])-datetime(1970,1,1)).total_seconds()
            check(row["request"] >= ready and row["overdue_s"][c["id"]] == max(0, depart-ready-172800), "deadline")
            check(max(g["grams"] for g in c["mass_groups"]) <= cfg["lift_g"], "lift")
        for key, i, a, b in [("docks",row["dock"],start,depart), ("crews",row["crew"],start,depart),
                             ("forklifts",row["lift"],load,end), ("yard",row["yard"],row["entered"],start),
                             *(("staging_units",s,row["staged"],end) for s in row["slots"])]:
            check(0 <= i < cfg[key], "resource id")
            if b > a:
                intervals[key,i].append((a,b))
    for group in intervals.values():
        pairs = sorted(group)
        check(all(a[1] <= b[0] for a,b in zip(pairs,pairs[1:])), "resource overlap")
    return len(seen_orders)
