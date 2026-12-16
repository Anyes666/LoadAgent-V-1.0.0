"""Independent upstream kinematics checks for the LY-AUTO-2 scene.

All distances are millimetres and time is seconds.  Bounds and part motion are
checked against independently read ledger rows.  This is a rigid geometry and
event-order audit.  It makes no claim about rated loads, gripping force, motor
torque, deformation, collision response or real-world safety.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import copysign, sqrt
import re

TOL = 1e-6
MOVING_LINE = {
    "STEP_UP", "INFEED", "CHAIN_DOWN", "CHAIN_UP", "MERGE", "RECEIVE", "INDEX",
    "BELT", "CHAIN", "SORT", "MAG_FEED", "TRAY_OUT", "RETURN_LIFT_UP",
    "TRAY_BRIDGE", "ROLLER", "OUTFEED", "PAD_IN", "PAD_LOWER", "MAG_ADVANCE",
}
LINE_TOOLS = {"PAD", "TRAY_LIFT", "GRIP", "SPLIT", "FILM", "LABEL"}
POP_ID = re.compile(r"L-?\d+\.-?\d+$")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def ease(u):
    u = min(1.0, max(0.0, u))
    if u < 0.15:
        return u * u / .255
    if u > .85:
        return 1 - (1 - u) * (1 - u) / .255
    return (u - .075) / .85


@dataclass(frozen=True)
class Span:
    key: str
    begin: float
    end: float
    p0: tuple
    p1: tuple
    action: str = ""
    ref: str = ""

    def at(self, time):
        f = ease((time - self.begin) / (self.end - self.begin))
        return tuple(a + (b - a) * f for a, b in zip(self.p0, self.p1))

    def cuts(self):
        dt = self.end - self.begin
        return (self.begin, self.begin + dt * .15, self.begin + dt * .85, self.end)

    def bounds(self, size):
        return tuple((min(a, b) - (size[j] / 2 if j < 2 else 0),
                      max(a, b) + (size[j] / 2 if j < 2 else size[j]))
                     for j, (a, b) in enumerate(zip(self.p0, self.p1)))


def span(row):
    require(len(row) == 11, "line malformed trajectory row")
    require(row[2] > row[1], f"line nonpositive duration {row[0]} {row[1]}")
    return Span(row[0], row[1], row[2], tuple(row[3:6]), tuple(row[6:9]), row[9], row[10])


class Tracks:
    def __init__(self, rows):
        self.paths = defaultdict(list)
        for row in rows:
            self.paths[row[0]].append(span(row))
        for values in self.paths.values():
            values.sort(key=lambda x: x.begin)
        self.starts = {key: [s.begin for s in seq] for key, seq in self.paths.items()}

    def at(self, key, time, default=None):
        seq = self.paths.get(key)
        if not seq:
            return default
        i = bisect_right(self.starts[key], time) - 1
        return seq[i].at(time) if i >= 0 else default

    def continuous(self, key):
        seq = self.paths[key]
        for left, right in zip(seq, seq[1:]):
            require(left.end <= right.begin,
                    f"line overlapping trajectory {key} at {right.begin}")
            require(left.p1 == right.p0,
                    f"line teleport {key} at {right.begin}: {left.p1} -> {right.p0}")

    def between(self, key, begin, end):
        """Include stationary gaps. The first declared appearance is the boundary."""
        result = []
        seq = self.paths.get(key, [])
        for i, current in enumerate(seq):
            if current.begin >= end:
                break
            if current.end > begin:
                result.append(current)
            until = min(seq[i + 1].begin if i + 1 < len(seq) else end, end)
            if until > max(current.end, begin):
                result.append(Span(key, max(current.end, begin), until,
                                   current.p1, current.p1, "WAIT", current.ref))
        return result


def roots(a, b, c):
    if abs(a) < 1e-9:
        return [] if abs(b) < 1e-11 else [-c / b]
    d = b * b - 4 * a * c
    if d < -1e-9:
        return []
    q = -.5 * (b + copysign(sqrt(max(0.0, d)), b))
    if abs(q) < 1e-15:
        return [-b / (2 * a)]
    return [q / a, c / q]


def collision(a, sa, b, sb, start=None, stop=None):
    """Continuous overlap of two eased axis-aligned rigid envelopes.

    The ease is piecewise quadratic. Each pair of polynomial pieces is divided
    at every exact contact root, so a short collision between samples is found.
    Returns one interior collision time, or None. Surface contact is permitted.
    """
    lo = max(a.begin, b.begin, start if start is not None else -float("inf"))
    hi = min(a.end, b.end, stop if stop is not None else float("inf"))
    if hi <= lo:
        return None
    ba, bb = a.bounds(sa), b.bounds(sb)
    if any(min(ba[j][1], bb[j][1]) - max(ba[j][0], bb[j][0]) <= TOL for j in range(3)):
        return None
    limits = [(sa[j] + sb[j]) / 2 for j in range(3)]
    boundaries = sorted({lo, hi, *(p for s in (a, b) for p in s.cuts() if lo < p < hi)})

    def delta(time):
        aa, ab = a.at(time), b.at(time)
        return [aa[0] - ab[0], aa[1] - ab[1],
                aa[2] + sa[2] / 2 - ab[2] - sb[2] / 2]

    for left, right in zip(boundaries, boundaries[1:]):
        d0, dm, d1 = delta(left), delta((left + right) / 2), delta(right)
        polynomials = []
        local = {0.0, 1.0}
        for j in range(3):
            aa = 2 * (d1[j] + d0[j] - 2 * dm[j])
            bb = d1[j] - d0[j] - aa
            cc = d0[j]
            polynomials.append((aa, bb, cc))
            for level in (-limits[j] + TOL, limits[j] - TOL):
                local.update(r for r in roots(aa, bb, cc - level) if 0 < r < 1)
        times = sorted(local)
        for start_u, end_u in zip(times, times[1:]):
            u = (start_u + end_u) / 2
            if all(abs(aa * u * u + bb * u + cc) < lim - TOL
                   for (aa, bb, cc), lim in zip(polynomials, limits)):
                return left + (right - left) * u
    return None


def _carriers(scene, ledger, tracks):
    """Incoming carrier and outbound pallet, ending before mobile-carrier pickup."""
    result = []
    ops = defaultdict(dict)
    for r in ledger["ops"]:
        if r[0].startswith("S"):
            ops[r[0]][r[1]] = (r[2], r[3])
    for lot in scene["lots"]:
        key = lot["id"]
        p = tracks.paths.get(key, [])
        packing = ops.get(key, {}).get("ASSEMBLE", (float("inf"), float("inf")))
        recycling = ops.get(key, {}).get("RECYCLE", (float("inf"), float("inf")))
        cutoff = min((s.begin for s in p if s.action == "AGV_PICK"), default=ledger["cut"])
        if p:
            for s in tracks.between(key, p[0].begin, cutoff):
                if s.begin < cutoff:
                    height = lot["envelope"][2] if lot["full"] or s.end > packing[0] else 150
                    result.append((s, (1000, 1200, height), cutoff))
        if not lot["full"]:
            tray = key + "/tray"
            p = tracks.paths.get(tray, [])
            if p:
                stop = min((s.end for s in p if s.action == "TRAY_BRIDGE"), default=ledger["cut"])
                for s in tracks.between(tray, p[0].begin, stop):
                    if s.begin < stop:
                        height = lot["envelope"][2] if s.begin < recycling[0] else 150
                        result.append((s, (1000, 1200, height), stop))
    return result


def carrier_collisions(scene, ledger, tracks=None):
    tracks = tracks or Tracks(ledger["legs"])
    seq = sorted(_carriers(scene, ledger, tracks), key=lambda r: r[0].begin)
    active = []
    pairs = 0
    for current, dims, cutoff in seq:
        active = [p for p in active if min(p[0].end, p[2]) > current.begin]
        for prior, prior_dims, prior_cutoff in active:
            if prior.key == current.key:
                continue
            pairs += 1
            when = collision(prior, prior_dims, current, dims, stop=min(cutoff, prior_cutoff))
            require(when is None, "line carrier collision "
                    f"{prior.key}/{prior.action} with {current.key}/{current.action}"
                    f" at {when:.6f}" if when is not None else "")
        active.append((current, dims, cutoff))
    return dict(carrier_segments=len(seq), carrier_pair_tests=pairs)


def _continuous_tools(tracks):
    count = 0
    for key in tracks.paths:
        if key in LINE_TOOLS or POP_ID.fullmatch(key) or key.startswith("MAG") or re.fullmatch(r"E\d+", key):
            tracks.continuous(key)
            count += 1
    return count


def _interval_covered(lo, hi, intervals, gap=25):
    cursor = lo
    for a, b in sorted(intervals):
        if b < cursor:
            continue
        if a > cursor + gap:
            return False
        cursor = max(cursor, b)
        if cursor >= hi - TOL:
            return True
    return cursor >= hi - TOL


def drive_checks(scene, ledger, tracks):
    from .building import conveyor_plan
    plan = conveyor_plan(scene)
    g = scene["geom"]
    table = {r[0]: (r[1], r[2], r[3]) for r in plan["tables"]}
    expected = []
    for row in ledger["legs"]:
        if row[9] in MOVING_LINE and row[3:6] != row[6:9] and row[0] not in LINE_TOOLS and not POP_ID.fullmatch(row[0]):
            expected.append((row[10], *row[1:10], row[0]))
    actual = [tuple(row) for row in ledger["drives"]]
    require(Counter(expected) == Counter(actual), "line drive ledger does not cover physical moving loads")
    lifts = 0
    for r in actual:
        key, begin, end = r[:3]
        p, q, action = r[3:6], r[6:9], r[9]
        changed = [j for j in range(3) if p[j] != q[j]]
        require(len(changed) == 1, f"line ambiguous drive axis {key} at {begin}")
        axis = changed[0]
        if axis < 2:
            letter = "X" if axis == 0 else "Y"
            cross = p[1 - axis]
            require(key == f"{letter}{cross}.{p[2]}", f"line drive name/datum mismatch {key}")
            available = [(r0[2], r0[3]) for r0 in plan["lines"]
                         if r0[0] == letter and r0[1] == cross and r0[4] == p[2]]
            if axis == 1 and p[2] == g["chain"]:
                available.extend((y - 640, y + 640) for _, x, y, _ in plan["tables"] if x == cross)
                if cross == g["handoff"][0]:
                    available.append((g["handoff"][1] - 640, g["handoff"][1] + 640))
            if axis == 0 and cross == g["returns"][1] and p[2] in (g["overpass"], g["conveyor"]):
                available.append((g["returns"][0] - 570, g["returns"][0] + 570))
            require(_interval_covered(min(p[axis], q[axis]), max(p[axis], q[axis]), available),
                    f"line route lacks equipment {r[10]} {action} {p} -> {q}")
        else:
            require(key in table or key in ("PAD", "TRAY_LIFT"), f"line unknown lift {key}")
            mounting = table[key][:2] if key in table else tuple(g["handoff" if key == "PAD" else "returns"])
            require(tuple(p[:2]) == mounting and tuple(q[:2]) == mounting,
                    f"line lift is away from its fixed mount {key}")
            carrier = r[10]
            prove_relation(tracks, carrier, key, begin, end, (0, 0, 0))
            lifts += 1
    return dict(driven_moves=len(actual), lifted_moves=lifts)


def prove_relation(tracks, load, tool, begin, end, offset):
    """Both actors must have their own tracks throughout the attachment interval."""
    require(end > begin and tool != load, f"line invalid support relation {load}/{tool}")
    for key in (load, tool):
        require(tracks.at(key, begin) is not None, f"line missing independent support {key} for {load}")
    cuts = {begin, end}
    for key in (load, tool):
        for s in tracks.paths.get(key, []):
            if s.end < begin or s.begin > end:
                continue
            cuts.update(t for t in s.cuts() if begin < t < end)
    ordered = sorted(cuts)
    tests = sorted(cuts | {(a + b) / 2 for a, b in zip(ordered, ordered[1:])})
    for t in tests:
        a, b = tracks.at(load, t), tracks.at(tool, t)
        require(a is not None and b is not None, f"line missing pose {load}/{tool} at {t}")
        require(all(abs(x - y - z) < 1e-5 for x, y, z in zip(a, b, offset)),
                f"line load lost support {load}/{tool} at {t:.6f}: {a}/{b}")
    return len(tests)


def _center(g, lot, index, source):
    dx, dy, dz = lot["article"]
    columns, rows = 1000 // dy, 1200 // dx
    x, y = g["feed"] if source else g["pack"]
    return (x + (index % columns) * dy - (columns - 1) * dy / 2,
            y + (index // columns % rows) * dx - (rows - 1) * dx / 2,
            g["conveyor"] + 150 + (index // (columns * rows)) * dz)


def grasp_checks(scene, ledger, tracks):
    by_lot = {lot["id"]: lot for lot in scene["lots"]}
    ops = {(r[0], r[1]): r for r in ledger["ops"]}
    grips = [r for r in ledger["couplings"] if r[6] == "VACUUM"]
    seen = set()
    samples = 0
    for load, tool, begin, end, source, dest, reason in grips:
        require(tool == "GRIP" and "#" in load, f"line unknown box gripper {load}/{tool}")
        owner, index = load.split("#")
        lot, j = by_lot[owner], int(index)
        require(not lot["full"] and 0 <= j < lot["pieces"] and load not in seen, f"line duplicate or foreign box {load}")
        require(source == owner + "/tray" and dest == owner, f"line box custody {load}")
        seq = tracks.paths.get(load, [])
        require([p.action for p in seq] == ["LIFT_CASE", "CARRY_CASE", "SET_CASE"], f"line box operation sequence {load}")
        require(seq[0].begin == begin and seq[-1].end == end, f"line attachment duration {load}")
        require(seq[0].p0 == _center(scene["geom"], lot, lot["pieces"] - 1 - j, True),
                f"line source box indexing {load}")
        require(seq[-1].p1 == _center(scene["geom"], lot, j, False), f"line destination box indexing {load}")
        require(seq[0].p0[:2] == seq[0].p1[:2] and seq[2].p0[:2] == seq[2].p1[:2]
                and seq[1].p0[2] == seq[1].p1[2], f"line box lift/carry axes {load}")
        samples += prove_relation(tracks, load, tool, begin, end, (0, 0, -lot["article"][2]))
        require(seq[1].p0[2] >= scene["geom"]["conveyor"] + lot["envelope"][2],
                f"line carry clearance over stacked cartons {load}")
        seen.add(load)
    expected = {lot["id"] + "#" + str(i) for lot in scene["lots"]
                if (lot["id"], "ASSEMBLE") in ops for i in range(lot["pieces"])}
    require(seen == expected, "line carton count does not match assembled lots")
    for lot in scene["lots"]:
        key = lot["id"]
        op = ops.get((key, "ASSEMBLE"))
        if op is None:
            continue
        require(op[3] <= ops[(key, "RECYCLE")][2], f"line early tray disposal {key}")
        last = tracks.paths[key + "#" + str(lot["pieces"] - 1)][-1]
        require(last.end <= op[3], f"line gripper operation outlives assembly {key}")
        home = tracks.at("GRIP", op[3])
        require(home == (scene["geom"]["feed"][0], scene["geom"]["feed"][1], 2640),
                f"line gripper has not returned {key}")
    return dict(vacuum_cases=len(seen), attachment_samples=samples)


def stock_checks(scene, ledger, tracks):
    g = scene["geom"]
    stock = ledger["stock"]
    require(stock and stock[0] == [0, scene["sec"]["emptyLot"], "OPEN", "", g["sparePallets"]],
            "line initial empty-pallet stock")
    onhand, reserve, issued = stock[0][1], stock[0][4], 0
    total = onhand + reserve
    ops = {(r[0], r[1]): r for r in ledger["ops"]}
    for time, count, action, key, spare in stock[1:]:
        if action == "ISSUE":
            require(onhand > 0 and count == onhand - 1 and spare == reserve,
                    f"line illegal empty pallet issue {key}")
            op = ops.get((key, "ISSUE"))
            require(op is not None and op[2] == time, f"line issue event has no activity {key}")
            begin, end = op[2:4]
            load = tracks.paths[key]
            require(load[0].begin == begin and load[0].p0 == (g["magFirst"], g["magY"], g["conveyor"]),
                    f"line pallet spawned at wrong place {key}")
            blade = [s for s in tracks.paths["SPLIT"] if s.begin >= begin and s.end <= end]
            require(blade and blade[0].p0[0] == g["jawOut"], f"line splitter did not start open {key}")
            if count:
                names = [s.action for s in blade]
                require(names == ["SPLIT_IN", "SPLIT_CONTACT", "SPLIT_LIFT", "SPLIT_RETAIN",
                                  "SPLIT_LOWER", "SPLIT_RELEASE", "SPLIT_OUT", "SPLIT_RESET"],
                        f"line incomplete retained stack operation {key}")
                retained = tracks.paths.get("E" + str(issued + 1), [])
                lift = next((s for s in retained if s.action == "STACK_LIFT" and begin <= s.begin < end), None)
                lower = next((s for s in retained if s.action == "STACK_LOWER" and begin <= s.begin < end), None)
                require(lift is not None and lower is not None, f"line retained stack has no independent trace {key}")
                for j in range(count):
                    pallet = "E" + str(issued + 1 + j)
                    # Each retained pallet is stacked 150 mm above the lowest one.
                    for t in (lift.begin, lift.end, lower.begin, lower.end, (lower.begin + lower.end) / 2):
                        pose, support = tracks.at(pallet, t), tracks.at("SPLIT", t)
                        require(pose is not None and support is not None
                                and pose[:2] == (g["magFirst"], g["magY"])
                                and abs(pose[2] - support[2] - 150 * j) < TOL
                                and abs(support[0] - g["jawIn"]) < TOL,
                                f"line retained stack lost support {pallet} at {t}")
                require(lower.p1[2] == g["conveyor"], f"line retained stack not seated {key}")
                leaving = next((s for s in load if s.action == "MAG_FEED"), None)
                require(leaving is not None and leaving.end <= lower.begin,
                        f"line stack descends onto outgoing pallet {key}")
            else:
                require([s.action for s in blade] == ["SPLIT_LAST"], f"line last-pallet operation {key}")
            issued += 1
        elif action == "SUPPLY":
            n = scene["sec"]["emptyLot"]
            require(onhand == 0 and count == n and spare == reserve - n, f"line illegal replenishment {key}")
            op = ops.get((key, "SUPPLY"))
            require(op is not None and op[3] == time, f"line replenishment has no operation {key}")
            moves = [s for kk, pp in tracks.paths.items() if kk.startswith("MAG") for s in pp
                     if s.action == "MAG_ADVANCE" and op[2] <= s.begin < time]
            require(len(moves) == reserve // n, f"line reserve magazine movement count {key}")
            for s in moves:
                require(s.p0[0] - s.p1[0] == g["magPitch"], f"line magazine did not advance one pitch {key}")
                for t in (s.begin, s.end, (s.begin + s.end) / 2):
                    splitter = tracks.at("SPLIT", t)
                    require(splitter and splitter[2] + 67 > g["conveyor"] + n * 150,
                            f"line incoming stack strikes splitter {key} at {t}")
        else:
            raise ValueError(f"line unknown stock transition {action}")
        onhand, reserve = count, spare
        require(onhand >= 0 and reserve >= 0 and onhand + reserve + issued == total,
                "line empty-pallet conservation")
    require(issued == sum(1 for r in ledger["ops"] if r[1] == "ISSUE"), "line issue count mismatch")
    return dict(pallets_issued=issued, empty_remaining=onhand + reserve)


def _grid_keys(bounds, pitch=2400):
    from math import floor
    for x in range(floor(bounds[0][0] / pitch), floor(bounds[0][1] / pitch) + 1):
        for y in range(floor(bounds[1][0] / pitch), floor(bounds[1][1] / pitch) + 1):
            yield (x, y)


def structure_checks(scene, ledger, tracks, detail=False):
    """Check actual exported solid parts, including low/high detail discrepancies."""
    from .building import building
    fixed = []
    grid = defaultdict(set)
    for i, r in enumerate(building(scene, detail)):
        if r[7] in ("floor", "yard", "paint", "zone"):
            continue
        static = Span(f"fixed[{i}]/{r[7]}", 0, ledger["cut"], tuple(r[:3]), tuple(r[:3]), r[7])
        dims = tuple(r[3:6])
        bounds = static.bounds(dims)
        index = len(fixed)
        fixed.append((static, dims, bounds))
        for cell in _grid_keys(bounds):
            grid[cell].add(index)
    probes = 0
    carriers = _carriers(scene, ledger, tracks)
    for lot in scene["lots"]:
        for i in range(lot["pieces"]):
            for s in tracks.paths.get(lot["id"] + "#" + str(i), []):
                carriers.append((s, (lot["article"][1], lot["article"][0], lot["article"][2]), ledger["cut"]))
    for moving, dims, cutoff in carriers:
        if moving.action == "QUARANTINE":
            continue
        bounds = moving.bounds(dims)
        candidates = set()
        for cell in _grid_keys(bounds):
            candidates.update(grid.get(cell, ()))
        for i in candidates:
            still, size, b = fixed[i]
            if any(min(bounds[j][1], b[j][1]) - max(bounds[j][0], b[j][0]) <= TOL for j in range(3)):
                continue
            probes += 1
            when = collision(moving, dims, still, size, stop=cutoff)
            require(when is None, f"line carrier crosses structure {moving.key}/{moving.action}"
                    f" against {still.key} at {when:.6f}" if when is not None else "")
    return dict(static_components=len(fixed), static_narrow_tests=probes)


def table_checks(scene, ledger, tracks):
    from .building import conveyor_plan
    lines = []
    cutoff = ledger["cut"]
    g = scene["geom"]
    for key, x, y, z in conveyor_plan(scene)["tables"]:
        seq = tracks.paths.get(key, [])
        initial_end = seq[0].begin if seq else cutoff
        initial = Span(key, 0, initial_end, (x, y, z), (x, y, z), "REST")
        path = ([initial] if initial_end else []) + tracks.between(key, initial_end, cutoff)
        for s in path:
            for sign in (-1, 1):
                p0 = (s.p0[0] + sign * g["strand"], s.p0[1], s.p0[2] - 26)
                p1 = (s.p1[0] + sign * g["strand"], s.p1[1], s.p1[2] - 26)
                lines.append(Span(s.key, s.begin, s.end, p0, p1, s.action, s.ref))
    cargo = _carriers(scene, ledger, tracks)
    probes = 0
    for moving, dims, end in cargo:
        bb = moving.bounds(dims)
        for table in lines:
            if min(table.end, moving.end, end) <= max(table.begin, moving.begin):
                continue
            tb = table.bounds((94, 1280, 26))
            if any(min(bb[j][1], tb[j][1]) - max(bb[j][0], tb[j][0]) <= TOL for j in range(3)):
                continue
            probes += 1
            when = collision(moving, dims, table, (94, 1280, 26), stop=end)
            require(when is None, f"line transfer table hits carrier {moving.key}/{moving.action}"
                    f" against {table.key}/{table.action} at {when:.6f}" if when is not None else "")
    return dict(table_phases=len(lines), table_narrow_tests=probes)


def _review(scene, ledger):
    tracks = Tracks(ledger["legs"])
    lots = {lot["id"] for lot in scene["lots"]}
    for key in tracks.paths:
        if key in lots or key.endswith("/tray"):
            tracks.continuous(key)
    result = dict(scenario=ledger["id"], scope="rigid upstream geometry and event order",
                  engineering_safety_verified=False, continuous_tools=_continuous_tools(tracks))
    result.update(drive_checks(scene, ledger, tracks))
    result.update(grasp_checks(scene, ledger, tracks))
    result.update(stock_checks(scene, ledger, tracks))
    result.update(carrier_collisions(scene, ledger, tracks))
    result["structure_low"] = structure_checks(scene, ledger, tracks, False)
    result["structure_high"] = structure_checks(scene, ledger, tracks, True)
    result.update(table_checks(scene, ledger, tracks))
    return result


def review(scene, ledger):
    """Audit one actual native or independently replayed ledger. Raise on failure."""
    try:
        return _review(scene, ledger)
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"line incomplete or malformed input {exc}") from exc


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path
    cli = argparse.ArgumentParser(description="Audit the upstream rigid kinematics of one LY-AUTO-2 ledger")
    cli.add_argument("--scene", type=Path, required=True)
    cli.add_argument("--ledger", type=Path, required=True)
    args = cli.parse_args()
    cfg = json.loads(args.scene.read_text(encoding="utf-8-sig"))
    record = json.loads(args.ledger.read_text(encoding="utf-8-sig"))
    print(json.dumps(review(cfg, record), ensure_ascii=False, indent=2))


