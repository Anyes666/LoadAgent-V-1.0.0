"""Bounded upright packing on a fixed HU set, using the economic_20h floor/column kernels."""
from __future__ import annotations

from time import perf_counter

from warehouse_execution.competition_docks.economic_20h import batch_pack as legacy

from .packing_checks import EPS, LayoutIssue, check_layout, check_time, orientations, prepare

PACK_VERSION = "joint-packed-columns-v1"
HU_SEARCH_LIMIT = 52  # The admitted batch size of the historical construction.
GAP_MM = legacy.CLEARANCE * 10


def _boxes(by_id, vehicle, ranks):
    boxes = []
    for h in by_id.values():
        l, w, rotated = next((l, w, r) for l, w, r in orientations(h)
                             if l <= vehicle["l"] + EPS and w <= vehicle["door_w"] + EPS)
        boxes.append({"cid": h["id"], "x": l / 10, "y": w / 10, "z": h["h"] / 10, "kg": h["kg"],
                      "stop": ranks[h["node"]], "stack": h["can_stack"], "fragile": h.get("fragile", False),
                      "bearing": h["top_load_kg"], "rotated": rotated, "can_rotate": h["rotate"],
                      "can_be_upper": h.get("can_be_upper", True)})
    return boxes


def _columns(boxes, levels, height):
    columns = []
    for column in legacy.columns_for(boxes, levels, "area", height):
        # A floor-only package may carry another package. Split the native stack at that level.
        start = 0
        for i in range(1, len(column)):
            if not column[i]["can_be_upper"]:
                columns.append(column[start:i])
                start = i
        columns.append(column[start:])
    return columns


def _emit(column, x, y, turn=False):
    base = column[0]
    bl, bw = ((base["y"], base["x"]) if turn else (base["x"], base["y"]))
    z = 0.0
    placed = []
    for box in column:
        l, w = (box["y"], box["x"]) if turn else (box["x"], box["y"])
        # A square piece can retain its original orientation while the column turns.
        rotated = box["rotated"] ^ (turn and box["x"] != box["y"])
        placed.append({"id": box["cid"], "x": x + 5 * (bl - l), "y": y + 5 * (bw - w), "z": z,
                       "l": l * 10, "w": w * 10, "h": box["z"] * 10, "rotated": rotated})
        z += box["z"] * 10
    return placed


def _banded(boxes, vehicle, rules, deadline):
    """Same-stop columns and legacy best-short-side floor rectangles in station bands."""
    offset = 0.0
    placed = []
    for stop in sorted({b["stop"] for b in boxes}):
        check_time(deadline)
        group = [b for b in boxes if b["stop"] == stop]
        cols = [{"boxes": col} for col in _columns(group, rules["max_layers"], vehicle["door_h"] / 10)]
        if not legacy._place_floor(cols, (vehicle["l"] - offset) / 10, vehicle["door_w"] / 10):
            raise LayoutIssue("no_complete_native_station_band", *(b["cid"] for b in group))
        end = 0
        for col in cols:
            x, y = col["where"]
            placed.extend(_emit(col["boxes"], offset + x * 10, y * 10))
            end = max(end, (x + col["boxes"][0]["x"]) * 10)
        offset += end + GAP_MM
    return placed


def _corridors(boxes, vehicle, rules, deadline):
    """Let stations share parallel rear-door approaches; rotate columns only when every HU permits it."""
    width = vehicle["door_w"]
    length = vehicle["l"]
    columns = _columns(boxes, rules["max_layers"], vehicle["door_h"] / 10)
    columns.sort(key=lambda c: (min(b["stop"] for b in c), max(b["stop"] for b in c),
                                -c[0]["x"] * c[0]["y"], -c[0]["kg"], c[0]["cid"]))
    floor = []
    placed = []
    for column in columns:
        check_time(deadline)
        base = column[0]
        first = min(b["stop"] for b in column)
        last = max(b["stop"] for b in column)
        turns = [False]
        if base["x"] != base["y"] and all(b["can_rotate"] or b["x"] == b["y"] for b in column):
            turns.append(True)
        fits = []
        for turn in turns:
            l, w = (10 * base["y"], 10 * base["x"]) if turn else (10 * base["x"], 10 * base["y"])
            lanes = {0.0, width - w}
            for _, y, _, other_w, _ in floor:
                lanes.update((y + other_w + GAP_MM, y - w - GAP_MM))
            for y in lanes:
                if y < -EPS or y + w > width + EPS:
                    continue
                ahead = [a for a in floor if min(y + w, a[1] + a[3]) - max(y, a[1]) > EPS]
                if any(a[4] > first for a in ahead):
                    continue
                x = max((a[0] + a[2] + GAP_MM for a in ahead), default=0.0)
                if x + l <= length + EPS:
                    fits.append((x + l, x, y, turn, l, w))
        if not fits:
            raise LayoutIssue("no_complete_shared_corridor", *(b["cid"] for b in column))
        _, x, y, turn, l, w = min(fits)
        floor.append((x, y, l, w, last))
        placed.extend(_emit(column, x, y, turn))
    return placed


def _align(placed, by_id, vehicle, stops, rules):
    # Intersect permitted translations over every loaded travel leg. No HU moves en route.
    ranks = {node: i for i, node in enumerate(stops)}
    for axis, dimension in (("x", "l"), ("y", "w")):
        extent = vehicle[dimension]
        door_margin = (extent - vehicle["door_w"]) / 2 if axis == "y" else 0.0
        left = door_margin - min(p[axis] for p in placed)
        right = extent - door_margin - max(p[axis] + p[dimension] for p in placed)
        fractions = rules["cg_" + axis]
        preferred = 0.0
        for i in range(len(stops)):
            remaining = [p for p in placed if ranks[by_id[p["id"]]["node"]] >= i]
            if not remaining:
                break
            mass = sum(by_id[p["id"]]["kg"] for p in remaining)
            cg = sum(by_id[p["id"]]["kg"] * (p[axis] + p[dimension] / 2) for p in remaining) / mass
            if i == 0:
                preferred = extent / 2 - cg
            left = max(left, fractions[0] * extent - cg)
            right = min(right, fractions[1] * extent - cg)
            axles = rules["axles"]
            if axis == "x" and axles is not None:
                a, b = axles["x_mm"]
                t0, t1 = axles["tare_kg"]
                u0, u1 = axles["limits_kg"]
                m0, m1 = axles.get("minimum_kg", (0, 0))
                share_min = max(m1 - t1, mass - (u0 - t0))
                share_max = min(u1 - t1, mass - (m0 - t0))
                left = max(left, a + share_min * (b - a) / mass - cg)
                right = min(right, a + share_max * (b - a) / mass - cg)
        if left > right + EPS:
            raise LayoutIssue("no_common_legal_translation_" + axis)
        shift = min(right, max(left, preferred))
        for p in placed:
            p[axis] += shift


def pack(hus, vehicle, stops, method="P0", *, deadline=None):
    """Fit every supplied HU on this one proposal. deadline is an absolute perf_counter timestamp."""
    start = perf_counter()
    diagnostics = []
    result = {"status": "not_found", "reason": "", "placements": [], "checks": {}, "culprit_ids": [],
              "kg": None, "m3": None, "method": method, "version": PACK_VERSION, "construction": None,
              "trials": diagnostics}
    try:
        check_time(deadline)
        if method not in ("P0", "P1"):
            raise LayoutIssue("unknown_packing_method", status="unknown")
        by_id, rules = prepare(hus, vehicle, stops)
        result.update(kg=sum(h["kg"] for h in hus), m3=sum(h["l"] * h["w"] * h["h"] for h in hus) / 1e9)
        if len(hus) > HU_SEARCH_LIMIT:
            raise LayoutIssue("constructive_hu_limit")
        ranks = {node: i for i, node in enumerate(stops)}
        boxes = _boxes(by_id, vehicle, ranks)
        branches = [("station_bands", _banded)]
        if method == "P1":
            branches.insert(0, ("shared_corridors", _corridors))
        for name, build in branches:
            check_time(deadline)
            try:
                placements = build(boxes, vehicle, rules, deadline)
                _align(placements, by_id, vehicle, stops, rules)
                checks = check_layout(hus, vehicle, stops, placements, deadline=deadline)
                if not checks["ok"]:
                    result["checks"] = checks
                    raise LayoutIssue(checks["reason"], *checks["culprit_ids"], status=checks["status"])
                check_time(deadline)
                diagnostics.append({"construction": name, "status": "feasible"})
                result.update(status="feasible", reason="ok", placements=placements, checks=checks,
                              culprit_ids=[], construction=name)
                break
            except LayoutIssue as issue:
                diagnostics.append({"construction": name, "status": issue.status, "reason": issue.reason,
                                    "culprit_ids": issue.ids})
                if issue.status == "timeout":
                    raise
                result.update(status=issue.status, reason=issue.reason, culprit_ids=issue.ids)
    except LayoutIssue as issue:
        result.update(status=issue.status, reason=issue.reason, culprit_ids=issue.ids)
    result["elapsed_ms"] = (perf_counter() - start) * 1000
    return result
