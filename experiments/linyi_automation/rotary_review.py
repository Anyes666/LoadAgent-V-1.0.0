"""Independent moving-tool review for the automated warehouse demonstration.

Full-angle radial bounds prove many rotary clearances. Remaining rotary pairs
are sampled at <= 1 degree peak angular advance, <= 2 mm vertical advance and
<= 0.05 s. The split forks and the vacuum head use continuous piecewise quadratic
translation checks against explicit pallet members, cartons and fixed geometry.
No contact force, suction force, material deformation or strength is solved.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from math import ceil, cos, floor, hypot, pi, sin, sqrt

from .building import building, templates
from .line_review import Span, Tracks, collision, require

EPS = 1e-6
ANGLE_STEP = pi / 180
TIME_STEP = .05
RISE_STEP = 2.0


@dataclass(frozen=True)
class Box:
    name: str
    x: float
    y: float
    z: float
    w: float
    d: float
    h: float
    angle: float = 0.0

    @cached_property
    def bounds(self):
        c, s = abs(cos(self.angle)), abs(sin(self.angle))
        rx, ry = c * self.w / 2 + s * self.d / 2, s * self.w / 2 + c * self.d / 2
        return ((self.x - rx, self.x + rx), (self.y - ry, self.y + ry), (self.z, self.z + self.h))

    def radial(self, origin=(0, 0)):
        # Called for unrotated component boxes or fixed world AABBs.
        x, y = self.x - origin[0], self.y - origin[1]
        lo = hypot(max(0, abs(x) - self.w / 2), max(0, abs(y) - self.d / 2))
        hi = hypot(abs(x) + self.w / 2, abs(y) + self.d / 2)
        return lo, hi

    def placed(self, pose, angle=0):
        c, s = cos(angle), sin(angle)
        return Box(self.name, pose[0] + c * self.x - s * self.y,
                   pose[1] + s * self.x + c * self.y, pose[2] + self.z,
                   self.w, self.d, self.h, angle)

    def moving(self, path):
        return Span(self.name, path.begin, path.end,
                    (path.p0[0] + self.x, path.p0[1] + self.y, path.p0[2] + self.z),
                    (path.p1[0] + self.x, path.p1[1] + self.y, path.p1[2] + self.z),
                    path.action, path.ref)

    @property
    def size(self):
        return self.w, self.d, self.h


def obb_intersects(a, b):
    """Separating-axis test for two horizontal oriented boxes."""
    if min(a.z + a.h, b.z + b.h) - max(a.z, b.z) <= EPS:
        return False
    dx, dy = b.x - a.x, b.y - a.y
    ac, ass, bc, bs = cos(a.angle), sin(a.angle), cos(b.angle), sin(b.angle)
    ax, ay = (ac, ass), (-ass, ac)
    bx, by = (bc, bs), (-bs, bc)
    for ux, uy in (ax, ay, bx, by):
        ca = abs(ux * ax[0] + uy * ax[1]) * a.w / 2 + abs(ux * ay[0] + uy * ay[1]) * a.d / 2
        cb = abs(ux * bx[0] + uy * bx[1]) * b.w / 2 + abs(ux * by[0] + uy * by[1]) * b.d / 2
        if ca + cb - abs(dx * ux + dy * uy) <= EPS:
            return False
    return True


def _parts(rows, prefix):
    return [Box(f"{prefix}[{j}]", *r[:6]) for j, r in enumerate(rows)]


def _translated(path, name, x=lambda p: p[0], y=lambda p: p[1], z=lambda p: p[2]):
    return Span(name, path.begin, path.end, (x(path.p0), y(path.p0), z(path.p0)),
                (x(path.p1), y(path.p1), z(path.p1)), path.action, path.ref)


def _path(tracks, name, begin, end, default):
    cuts = {begin, end}
    for s in tracks.paths.get(name, []):
        if s.begin < end and s.end > begin:
            cuts.update(t for t in (s.begin, s.end) if begin < t < end)
    # Keep original eased spans. Use explicit holds before the first appearance.
    answer = []
    current = tracks.at(name, begin, default)
    cursor = begin
    for s in tracks.paths.get(name, []):
        if s.end <= begin:
            continue
        if s.begin >= end:
            break
        if s.begin > cursor:
            answer.append(Span(name, cursor, min(s.begin, end), current, current, "WAIT"))
        answer.append(s)
        cursor = s.end
        current = s.p1
    if cursor < end:
        answer.append(Span(name, cursor, end, current, current, "WAIT"))
    return answer


def _pair_paths(a, apart, b, bpart, begin, end, label):
    checked = 0
    for p in a:
        for q in b:
            if min(p.end, q.end, end) <= max(p.begin, q.begin, begin):
                continue
            x, y = apart.moving(p), bpart.moving(q)
            time = collision(x, apart.size, y, bpart.size, start=begin, stop=end)
            checked += 1
            require(time is None, f"rotary {label} {apart.name} / {bpart.name} at {time:.6f}"
                    if time is not None else "")
    return checked


class Obstacles(list):
    """Spatial index for fixed components. This only removes disjoint boxes."""
    def __init__(self, entries):
        super().__init__(entries)
        self.cells = defaultdict(set)
        for i, p in enumerate(self):
            for key in self.keys(p.bounds):
                self.cells[key].add(i)

    @staticmethod
    def keys(bounds):
        for x in range(floor(bounds[0][0] / 2400), floor(bounds[0][1] / 2400) + 1):
            for y in range(floor(bounds[1][0] / 2400), floor(bounds[1][1] / 2400) + 1):
                for z in range(floor(bounds[2][0] / 1200), floor(bounds[2][1] / 1200) + 1):
                    yield x, y, z

    def nearby(self, bounds):
        ids = set()
        for key in self.keys(bounds):
            ids.update(self.cells.get(key, ()))
        return (self[i] for i in ids)


def _fixed_candidates(parts, bounds):
    nearby = parts.nearby(bounds) if isinstance(parts, Obstacles) else parts
    return [p for p in nearby if all(min(p.bounds[j][1], bounds[j][1]) >
                                  max(p.bounds[j][0], bounds[j][0]) + EPS for j in range(3))]


def _path_bounds(seq, local):
    bounds = [local.moving(s).bounds(local.size) for s in seq]
    return tuple((min(p[j][0] for p in bounds), max(p[j][1] for p in bounds)) for j in range(3))


def fixed_tools(tracks, fixed, models, cutoff):
    probes = 0
    for key, template in (("GRIP", "vacuum"), ("LABEL", "press")):
        seq = tracks.paths.get(key, [])
        if not seq:
            continue
        for part in models[template]:
            bounds = _path_bounds(seq, part)
            for obstacle in _fixed_candidates(fixed, bounds):
                static = Span(obstacle.name, 0, cutoff, (obstacle.x, obstacle.y, obstacle.z),
                              (obstacle.x, obstacle.y, obstacle.z))
                origin = Box(obstacle.name, 0, 0, 0, *obstacle.size)
                probes += _pair_paths(seq, part, [static], origin, 0, cutoff, "tool strikes fixed structure")
    return probes


def rotary_clearance(scene, ledger, tracks, fixed, models):
    g = scene["geom"]
    origin = tuple(g["wrap"])
    film = tracks.paths.get("FILM", [])
    require(film, "rotary missing film actuator")
    min_z = min(min(s.p0[2], s.p1[2]) for s in film)
    max_z = max(max(s.p0[2], s.p1[2]) for s in film)
    all_angle = 0
    candidates = []
    moving = []
    for template, low, high in (("rotArm", 2750, 2750), ("filmRoll", min_z, max_z)):
        for local in models[template]:
            radius = local.radial()
            zlo, zhi = low + local.z, high + local.z + local.h
            for obstacle in fixed:
                r = obstacle.radial(origin)
                if min(zhi, obstacle.z + obstacle.h) - max(zlo, obstacle.z) <= EPS:
                    all_angle += 1
                    continue
                if min(radius[1], r[1]) - max(radius[0], r[0]) <= EPS:
                    all_angle += 1
                    continue
                candidates.append((template, local, obstacle))
            moving.append((template, local))
    maximum_height = max(u["envelope"][2] for u in scene["lots"])
    load = Box("wrapped load", 0, 0, g["conveyor"], 1000, 1200, maximum_height)
    for template, local in moving:
        low, high = (2750, 2750) if template == "rotArm" else (min_z, max_z)
        zlo, zhi = low + local.z, high + local.z + local.h
        radius = local.radial()
        if min(zhi, load.z + load.h) - max(zlo, load.z) <= EPS or radius[0] >= load.radial()[1] - EPS:
            all_angle += 1
        else:
            candidates.append((template, local, load.placed((*origin, 0))))
    frames = 0
    sampled = 0
    max_step_time = max_step_angle = max_step_rise = 0.0
    # Only unresolved swept annuli need temporal sampling.
    for s in film if candidates else ():
        n = max(1, ceil((s.end - s.begin) / TIME_STEP),
                ceil(abs(s.p1[0] - s.p0[0]) * pi / 500 / (.85 * ANGLE_STEP)),
                ceil(abs(s.p1[2] - s.p0[2]) / (.85 * RISE_STEP)))
        max_step_time = max(max_step_time, (s.end - s.begin) / n)
        max_step_angle = max(max_step_angle, abs(s.p1[0] - s.p0[0]) * pi / 500 / (.85 * n))
        max_step_rise = max(max_step_rise, abs(s.p1[2] - s.p0[2]) / (.85 * n))
        for j in range(n + 1):
            t = s.begin + (s.end - s.begin) * j / n
            p = s.at(t)
            angle = p[0] * pi / 500
            frames += 1
            for template, local, fixed_box in candidates:
                z = 2750 if template == "rotArm" else p[2]
                body = local.placed((*origin, z), angle)
                sampled += 1
                require(not obb_intersects(body, fixed_box),
                        f"rotary swept collision {local.name} / {fixed_box.name} at {t:.6f}")
    return dict(full_angle_separation_proofs=all_angle, unresolved_rotary_pairs=len(candidates),
                rotary_sampled_frames=frames, rotary_sampled_pairs=sampled,
                maximum_sample_seconds=max_step_time,
                maximum_sample_degrees=max_step_angle * 180 / pi,
                maximum_sample_rise_mm=max_step_rise)


def _case(lot, index, base):
    length, width, height = lot["article"]
    columns, rows = 1000 // width, 1200 // length
    x = base[0] + index % columns * width - (columns - 1) * width / 2
    y = base[1] + (index // columns % rows) * length - (rows - 1) * length / 2
    z = base[2] + 150 + index // (columns * rows) * height
    return Box(lot["id"] + "#" + str(index), x, y, z, width, length, height)


def label_contact(scene, ledger, tracks, models):
    by_key = {u["id"]: u for u in scene["lots"]}
    ops = [r for r in ledger["ops"] if r[1] == "FILM"]
    samples = pairs = 0
    minimum_contact_area = float("inf")
    for op in ops:
        lot = by_key[op[0]]
        seq = [s for s in tracks.paths.get("LABEL", []) if s.ref == lot["id"]]
        require([s.action for s in seq] == ["LABEL_INDEX", "LABEL_APPROACH", "PRINT_PRESS",
                                          "LABEL_RETRACT", "LABEL_HOME"],
                f"rotary incomplete print/apply cycle {lot['id']}")
        spin = [s for s in tracks.paths.get("FILM", []) if s.ref == lot["id"] and s.p0[0] != s.p1[0]]
        require(spin and seq[0].begin >= spin[-1].end,
                f"rotary label mechanism entered before wrapper stopped {lot['id']}")
        pressure = seq[2]
        require(pressure.p0 == pressure.p1, f"rotary print/apply target is moving {lot['id']}")
        pallet = tracks.at(lot["id"], pressure.begin)
        require(pallet is not None and tuple(pallet[:2]) == tuple(scene["geom"]["wrap"]),
                f"rotary carton not at label station {lot['id']}")
        cases = [_case(lot, j, pallet) for j in range(lot["pieces"])]
        target = cases[0]
        face = max(models["press"], key=lambda b: b.y + b.d / 2)
        at = face.placed(pressure.p0)
        require(abs(at.y + at.d / 2 - (target.y - target.d / 2)) < EPS,
                f"rotary label face fails to contact carton {lot['id']}")
        x_overlap = min(at.x + at.w / 2, target.x + target.w / 2) - max(at.x - at.w / 2, target.x - target.w / 2)
        z_overlap = min(at.z + at.h, target.z + target.h) - max(at.z, target.z)
        require(x_overlap > 0 and z_overlap > 0, f"rotary label is outside carton face {lot['id']}")
        minimum_contact_area = min(minimum_contact_area, x_overlap * z_overlap)
        samples += 1
        for part in models["press"]:
            for box in cases:
                position = (box.x, box.y, box.z)
                stationary = Span(box.name, op[2], op[3], position, position)
                zero = Box(box.name, 0, 0, 0, *box.size)
                pairs += _pair_paths(seq, part, [stationary], zero, seq[0].begin, seq[-1].end,
                                     "label penetrates carton")
    return dict(label_cycles=samples, label_continuous_pairs=pairs,
                minimum_nominal_label_contact_mm2=minimum_contact_area)


def splitter_clearance(scene, ledger, tracks, models, fixed):
    g = scene["geom"]
    stock = [r for r in ledger["stock"] if r[2] == "ISSUE"]
    serial_by_lot = {r[3]: (i, r[1]) for i, r in enumerate(stock)}
    phases = pairs = structure_pairs = 0
    for op in [r for r in ledger["ops"] if r[1] in ("ISSUE", "SUPPLY")]:
        key, action, begin, end = op[:4]
        split = [s for s in tracks.paths.get("SPLIT", []) if s.ref == key and s.begin < end and s.end > begin]
        require(split, f"rotary no split-fork motion for {key}")
        left = [_translated(s, "XL", x=lambda p: g["magFirst"] - p[0]) for s in split]
        right = [_translated(s, "XR", x=lambda p: g["magFirst"] + p[0]) for s in split]
        pallets = []
        if action == "ISSUE":
            serial, retained = serial_by_lot[key]
            pallets.append((key, _path(tracks, key, begin, end, (g["magFirst"], g["magY"], g["conveyor"]))))
            for j in range(1, retained + 1):
                name = "E" + str(serial + j)
                pallets.append((name, _path(tracks, name, begin, end,
                                          (g["magFirst"], g["magY"], g["conveyor"] + 150 * j))))
        else:
            magazines = [(name, seq) for name, seq in tracks.paths.items() if name.startswith("MAG")
                         and any(s.begin >= begin and s.end <= end and s.action == "MAG_ADVANCE" for s in seq)]
            for name, seq in magazines:
                route = [s for s in seq if begin <= s.begin < end]
                for j in range(scene["sec"]["emptyLot"]):
                    pallets.append((name + "/" + str(j),
                                    [_translated(s, name + "/" + str(j), z=lambda p, offset=j * 150: p[2] + offset)
                                     for s in route]))
        for symbol, path in (("splL", left), ("splR", right)):
            for arm in models[symbol]:
                for pallet_name, pallet_path in pallets:
                    for wood in models["pallet"]:
                        # The exact board/foot geometry leaves the actual side-entry slots empty.
                        named_wood = Box(pallet_name + "/" + wood.name, wood.x, wood.y, wood.z, *wood.size)
                        pairs += _pair_paths(path, arm, pallet_path, named_wood, begin, end,
                                             "split fork intersects pallet material")
                for obstacle in _fixed_candidates(fixed, _path_bounds(path, arm)):
                    pos = (obstacle.x, obstacle.y, obstacle.z)
                    static = Span(obstacle.name, begin, end, pos, pos)
                    zero = Box(obstacle.name, 0, 0, 0, *obstacle.size)
                    structure_pairs += _pair_paths(path, arm, [static], zero, begin, end,
                                                   "split fork intersects fixed structure")
        phases += len(split)
    return dict(splitter_activity_phases=phases, splitter_material_pairs=pairs,
                splitter_structure_pairs=structure_pairs)


def grip_boxes(scene, ledger, tracks, models, fixed):
    by_key = {u["id"]: u for u in scene["lots"]}
    pairs = motions = 0
    for op in [r for r in ledger["ops"] if r[1] == "ASSEMBLE"]:
        key, _, begin, end = op[:4]
        lot = by_key[key]
        arms = [s for s in tracks.paths.get("GRIP", []) if begin <= s.begin < end]
        require(arms, f"rotary no vacuum-head operation {key}")
        cartons = []
        for j in range(lot["pieces"]):
            name = key + "#" + str(j)
            parts = tracks.paths.get(name, [])
            require(parts, f"rotary missing case path {name}")
            source = _case(lot, lot["pieces"] - 1 - j, (*scene["geom"]["feed"], scene["geom"]["conveyor"]))
            path = _path(tracks, name, begin, end, (source.x, source.y, source.z))
            cartons.append((Box(name, 0, 0, 0, source.w, source.d, source.h), path))
        for head in models["vacuum"]:
            for box, path in cartons:
                pairs += _pair_paths(arms, head, path, box, begin, end, "vacuum head penetrates carton")
        motions += len(arms)
    return dict(vacuum_head_phases=motions, vacuum_head_carton_pairs=pairs)


def mounted_tools(scene, ledger, tracks, models, fixed):
    """Include the actual linear slide, piston, X/Y bridge and telescoping Z rod.

    An extending rod is conservatively enclosed by its maximum extent during
    each single-axis segment. Passing this superset proves the real rod clear.
    Internal attachment interfaces between the Z rod, its head and trolley
    are separately identified and are not treated as free-moving collisions.
    """
    g = scene["geom"]
    checks = 0
    groups = []
    grip = tracks.paths.get("GRIP", [])
    label = tracks.paths.get("LABEL", [])
    groups.extend([
        ("GUIDE", models["pressGuide"],
         [_translated(s, "GUIDE", y=lambda p: 19367) for s in label]),
        ("ARM", models["pickBridge"],
         [_translated(s, "ARM", y=lambda p: g["pack"][1], z=lambda p: 3505) for s in grip]),
        ("SLIDE", models["pickSlide"],
         [_translated(s, "SLIDE", z=lambda p: 3824) for s in grip]),
    ])
    for s in label:
        depth = max(s.p0[1], s.p1[1]) - 19460 - 142
        require(depth > 0, "rotary print piston has negative length")
        part = Box("PISTON", 0, depth / 2, -15, 48, depth, 30)
        groups.append(("PISTON", [part], [_translated(s, "PISTON", y=lambda p: 19460)]))
    for s in grip:
        bottom = min(s.p0[2], s.p1[2]) + 221
        require(bottom < 3825, "rotary vacuum Z slide has negative length")
        part = Box("MAST", 0, 0, 0, 112, 128, 3825 - bottom)
        groups.append(("MAST", [part], [_translated(s, "MAST", z=lambda p, bottom=bottom: bottom)]))
    for s in tracks.paths.get("SPLIT", []):
        bottom = min(s.p0[2], s.p1[2]) + 318
        require(bottom < 2200, "rotary splitter slide has negative length")
        for sign in (-1, 1):
            key = "XS" + str(sign)
            part = Box(key, 0, 0, 0, 54, 136, 2200 - bottom)
            path = _translated(s, key, x=lambda p, sign=sign: g["magFirst"] + sign * p[0],
                               z=lambda p, bottom=bottom: bottom)
            groups.append((key, [part], [path]))
    for _, parts, path in groups:
        if not path:
            continue
        for part in parts:
            for obstacle in _fixed_candidates(fixed, _path_bounds(path, part)):
                pos = (obstacle.x, obstacle.y, obstacle.z)
                stationary = Span(obstacle.name, 0, ledger["cut"], pos, pos)
                zero = Box(obstacle.name, 0, 0, 0, *obstacle.size)
                checks += _pair_paths(path, part, [stationary], zero, 0, ledger["cut"],
                                      "mounted tool strikes fixed structure")
    # The narrow guide carriage touches its rear rail and the ram touches both
    # the guide face and the back of the applicator. No floating join is accepted.
    body = models["pressGuide"][0]
    require(abs(19367 - body.d / 2 - 19274) < EPS, "rotary print guide does not meet its rail")
    require(abs(19367 + body.d / 2 - 19460) < EPS, "rotary piston starts away from print guide")
    back = min(p.y - p.d / 2 for p in models["press"])
    require(abs(back + 142) < EPS, "rotary piston no longer meets the print head")
    for s in label:
        for p in (s.p0, s.p1):
            end = 19460 + (p[1] - 19460 - 142)
            require(abs(end - (p[1] + back)) < EPS, "rotary printer piston detached")
    return dict(mounted_tool_structure_pairs=checks, print_drive_join_gap_mm=0.0,
                telescopic_check="conservative maximum extension per declared segment")


def entry_and_label_interlock(scene, ledger, tracks, models):
    """The wrapper parks while conveyors and the print mechanism enter its space."""
    g = scene["geom"]
    lots = {u["id"]: u for u in scene["lots"]}
    pairs = 0
    rotors = [(p, p.placed((*g["wrap"], 2750))) for p in models["rotArm"]]
    rotors += [(p, p.placed((*g["wrap"], tracks.paths["FILM"][0].p0[2]))) for p in models["filmRoll"]]
    rotating = [s for s in tracks.paths["FILM"] if s.p0[0] != s.p1[0]]
    for key, path in tracks.paths.items():
        for s in path:
            if key in lots and s.action in ("ROLLER", "OUTFEED"):
                for turn in rotating:
                    require(min(turn.end, s.end) <= max(turn.begin, s.begin),
                            f"rotary conveyor moves through live wrapper {key}")
                pallet = Box(key, 0, 0, 0, 1000, 1200, lots[key]["envelope"][2])
                for _, rotor in rotors:
                    pos = (rotor.x, rotor.y, rotor.z)
                    still = Span(rotor.name, s.begin, s.end, pos, pos)
                    zero = Box(rotor.name, 0, 0, 0, *rotor.size)
                    pairs += _pair_paths([s], pallet, [still], zero, s.begin, s.end,
                                         "entry load intersects parked wrapper")
    for s in tracks.paths.get("LABEL", []):
        for turn in rotating:
            require(min(turn.end, s.end) <= max(turn.begin, s.begin),
                    f"rotary print mechanism moves during wrap rotation at {s.begin}")
        for part in models["press"]:
            for _, rotor in rotors:
                pos = (rotor.x, rotor.y, rotor.z)
                still = Span(rotor.name, s.begin, s.end, pos, pos)
                zero = Box(rotor.name, 0, 0, 0, *rotor.size)
                pairs += _pair_paths([s], part, [still], zero, s.begin, s.end,
                                     "print head intersects parked wrapper")
    return dict(wrapper_entry_and_print_pairs=pairs)




def _union(bounds):
    require(bool(bounds), "rotary empty swept envelope")
    return tuple((min(b[j][0] for b in bounds), max(b[j][1] for b in bounds)) for j in range(3))


def _separation(a, b, description):
    gaps = [max(a[j][0] - b[j][1], b[j][0] - a[j][1]) for j in range(3)]
    require(max(gaps) >= -EPS, "rotary equipment envelopes overlap " + description)
    return max(gaps)


def inter_device_clearance(scene, tracks, models):
    """Whole-run bounds prove noninterference between independent operating cells."""
    g = scene["geom"]
    head = tracks.paths["GRIP"]
    box_bounds = []
    for part in models["vacuum"]:
        box_bounds.append(_path_bounds(head, part))
    for symbol, paths in [
        ("pickBridge", [_translated(s, "ARM", y=lambda p: g["pack"][1], z=lambda p: 3505) for s in head]),
        ("pickSlide", [_translated(s, "SLIDE", z=lambda p: 3824) for s in head]),
    ]:
        box_bounds.extend(_path_bounds(paths, p) for p in models[symbol])
    lo_x = min(min(s.p0[0], s.p1[0]) for s in head)
    hi_x = max(max(s.p0[0], s.p1[0]) for s in head)
    lo_y = min(min(s.p0[1], s.p1[1]) for s in head)
    hi_y = max(max(s.p0[1], s.p1[1]) for s in head)
    lo_z = min(min(s.p0[2], s.p1[2]) for s in head)
    box_bounds.append(((lo_x - 56, hi_x + 56), (lo_y - 64, hi_y + 64), (lo_z + 221, 3825)))
    gripping = _union(box_bounds)
    split = tracks.paths["SPLIT"]
    bounds = []
    for sign, symbol in ((-1, "splL"), (1, "splR")):
        path = [_translated(s, symbol, x=lambda p, sign=sign: g["magFirst"] + sign * p[0]) for s in split]
        bounds.extend(_path_bounds(path, p) for p in models[symbol])
    splitting = _union(bounds)
    labels = tracks.paths["LABEL"]
    bounds = [_path_bounds(labels, p) for p in models["press"]]
    guide = [_translated(s, "GUIDE", y=lambda p: 19367) for s in labels]
    bounds.extend(_path_bounds(guide, p) for p in models["pressGuide"])
    printing = _union(bounds)
    # The piston lies entirely between the guide's front face and the head's rear face.
    require(printing[1][0] <= 19460 <= printing[1][1], "rotary unbounded print ram")
    radius = max(p.radial()[1] for name in ("rotArm", "filmRoll") for p in models[name])
    wrapper = ((g["wrap"][0] - radius, g["wrap"][0] + radius),
               (g["wrap"][1] - radius, g["wrap"][1] + radius), (0, 4000))
    park = [p.placed((*g["wrap"], 2750)).bounds for p in models["rotArm"]]
    park += [p.placed((*g["wrap"], tracks.paths["FILM"][0].p0[2])).bounds for p in models["filmRoll"]]
    gaps = {
        "grip_splitter": _separation(gripping, splitting, "gripper/splitter"),
        "grip_wrapper": _separation(gripping, wrapper, "gripper/wrapper"),
        "grip_printer": _separation(gripping, printing, "gripper/printer"),
        "parked_wrapper_printer": _separation(_union(park), printing, "parked wrapper/printer"),
    }
    # In the bridge coordinate system the Z rod runs through the open space
    # between the two beams. Both actors share x, so their relative x is exact.
    mast = Box("Z rod", 0, 0, lo_z + 221, 112, 128, 3825 - lo_z - 221)
    for part in models["pickBridge"]:
        relative = Box(part.name, part.x, part.y + g["pack"][1] - (lo_y + hi_y) / 2,
                       part.z + 3505, part.w, part.d + hi_y - lo_y, part.h)
        require(not obb_intersects(mast, relative), "rotary Z rod crosses moving bridge " + part.name)
    return dict(whole_run_cell_axis_separations_mm=gaps, mast_bridge_members_checked=len(models["pickBridge"]))


def _review(scene, ledger):
    require(ledger.get("id") in {p["id"] for p in scene["cases"]}, "unknown rotation scenario")
    tracks = Tracks(ledger["legs"])
    models = {key: _parts(value, key) for key, value in templates(scene, False).items()}
    # Include the full 24 mm jaw stroke on the rotating film carriage, not just its end states.
    for part in models["filmNip"]:
        models["filmRoll"].append(Box(part.name+" sweep",228+part.x,802+part.y,part.z,
                                       part.w,part.d+24,part.h))
    result = dict(scenario=ledger["id"], engineering_safety_verified=False,
                  contact_basis="full nominal carton dimensions shared by the corrected native and React views",
                  internal_attachment_interfaces_not_tested=["vacuum head/Z rod", "Z rod/trolley"],
                  geometric_tolerance_mm=EPS)
    for detail in (False, True):
        fixed = _parts(building(scene, detail), "fixed")
        # At rest the applicator and its guide are part of the surrounding equipment.
        fixed.extend(p.placed((scene["geom"]["wrap"][0], scene["geom"]["wrap"][1] - 1180, 740))
                     for p in models["press"])
        fixed.extend(p.placed((scene["geom"]["wrap"][0], 19367, 740)) for p in models["pressGuide"])
        rotary = rotary_clearance(scene, ledger, tracks, fixed, models)
        # The applicator's own rest image must not be included in its motion test.
        surroundings = Obstacles(_parts(building(scene, detail), "fixed"))
        rotary["head_fixed_pairs"] = fixed_tools(tracks, surroundings, models, ledger["cut"])
        rotary.update(mounted_tools(scene, ledger, tracks, models, surroundings))
        result["high_detail" if detail else "low_detail"] = rotary
    result.update(label_contact(scene, ledger, tracks, models))
    result.update(splitter_clearance(scene, ledger, tracks, models,
                                      _parts(building(scene, False), "fixed")))
    result.update(grip_boxes(scene, ledger, tracks, models,
                             _parts(building(scene, False), "fixed")))
    result.update(entry_and_label_interlock(scene, ledger, tracks, models))
    result.update(inter_device_clearance(scene, tracks, models))
    return result


def review(scene, ledger):
    """Return a serializable review of declared moving-tool geometry, or fail."""
    try:
        return _review(scene, ledger)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError(f"rotary incomplete input {exc}") from exc


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path
    cli = argparse.ArgumentParser(description="Independently check rotating and translating upstream equipment")
    cli.add_argument("--scene", type=Path, required=True)
    cli.add_argument("--ledger", type=Path, required=True)
    args = cli.parse_args()
    scene = json.loads(args.scene.read_text(encoding="utf-8-sig"))
    ledger = json.loads(args.ledger.read_text(encoding="utf-8-sig"))
    print(json.dumps(review(scene, ledger), ensure_ascii=False, indent=2))



