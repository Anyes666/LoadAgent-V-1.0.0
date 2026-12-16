"""Independent mechanical review of a LY-AUTO-2 warehouse event export.

Millimetres and simulation seconds. Each supplied path is reconstructed from the
actual device or cargo's own ledger. The motion law has acceleration, cruise and
braking phases. Interior overlap is forbidden, contact on a supporting face is
allowed. No Java model, renderer or schedule generator is called by this module.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
from math import copysign, floor, isfinite, sqrt


EPS = 1e-6
Point = tuple[float, float, float]


class MechanicalError(ValueError):
    """An observed or required mechanical relation fails."""


def require(condition, message):
    if not condition:
        raise MechanicalError(message)


def phase(u):
    if u <= 0:
        return 0.
    if u >= 1:
        return 1.
    if u < .15:
        return u * u / .255
    if u > .85:
        return 1 - (1 - u) ** 2 / .255
    return (u - .075) / .85


def same(a, b):
    return all(abs(x-y) <= EPS for x, y in zip(a, b, strict=True))


@dataclass(frozen=True, slots=True)
class Leg:
    key: str
    t0: float
    t1: float
    p: Point
    q: Point
    kind: str
    ref: str

    def position(self, t):
        u = phase((t-self.t0) / (self.t1-self.t0))
        return tuple(a + (b-a)*u for a, b in zip(self.p, self.q))

    def breaks(self):
        dt = self.t1 - self.t0
        return self.t0, self.t0 + .15*dt, self.t0 + .85*dt, self.t1


def stationary(key, left, right, p):
    return Leg(key, left, right, tuple(p), tuple(p), "AT_REST", "")


def read_leg(r):
    require(isinstance(r, (list, tuple)) and len(r) == 11, f"轨迹格式错误 {str(r)[:80]}")
    key, t0, t1, x, y, z, xx, yy, zz, kind, ref = r
    require(isinstance(key, str) and key and kind and
            all(type(v) in (int,float) and isfinite(v) for v in r[1:9]) and t1 > t0 >= 0, f"轨迹数值错误 {key} {t0}")
    return Leg(key, t0, t1, (x, y, z), (xx, yy, zz), kind, ref)


class Track:
    def __init__(self, key, legs, default=None):
        self.key = key
        self.rows = sorted(legs, key=lambda p: p.t0)
        self.starts = [p.t0 for p in self.rows]
        self.default = tuple(default) if default is not None else None
        last = self.default
        t = 0
        for p in self.rows:
            require(t <= p.t0 and (last is None or same(last, p.p)),
                    f"{key} 轨迹重叠或接续跳跃，{p.t0:g}秒 {p.kind}，{last} → {p.p}")
            t, last = p.t1, p.q

    def position(self, t):
        i = bisect_right(self.starts, t) - 1
        if i < 0:
            require(self.default is not None, f"{self.key} 在{t:g}秒无初始位置")
            return self.default
        return self.rows[i].position(t)

    def intersecting(self, left, right):
        i = max(0, bisect_right(self.starts, left)-1)
        return (p for p in self.rows[i:bisect_left(self.starts, right)] if p.t1 > left)

    def knots(self, left, right):
        return {t for p in self.intersecting(left, right) for t in p.breaks() if left < t < right}

    def window(self, left, right):
        """Fill stationary gaps; yield only after the object's appearance."""
        t, last = left, self.default
        i = bisect_right(self.starts, left) - 1
        if i >= 0:
            last = self.position(left)
        for p in self.intersecting(left, right):
            require(p.t0 >= left and p.t1 <= right, f"{self.key} 生命周期截断运动 {p.kind}")
            if t < p.t0 and last is not None:
                yield stationary(self.key, t, p.t0, last)
            yield p
            last, t = p.q, p.t1
        if t < right and last is not None:
            yield stationary(self.key, t, right, last)


def quadratic_roots(a, b, c):
    # Each polynomial acts on local time [0,1]. Use a stable quadratic formula.
    if abs(a) <= 1e-10:
        return [] if abs(b) <= 1e-10 else [-c/b]
    d = b*b - 4*a*c
    if d < -1e-9:
        return []
    q = -.5*(b + copysign(sqrt(max(0., d)), b))
    return [-b/(2*a)] if abs(q) < 1e-12 else [q/a, c/q]


def solid_collision(a, b, size_a, size_b):
    """Return a witness time of positive-volume overlap, or None.

    Split at acceleration changes, solve the quadratic relative displacement
    against both faces on every axis, and test each resulting open interval.
    AABB origins denote horizontal centres and bottom faces.
    """
    t0, t1 = max(a.t0, b.t0), min(a.t1, b.t1)
    if t0 >= t1:
        return None
    bounds = [(sa+sb)/2 - EPS for sa, sb in zip(size_a, size_b)]
    offset = (0., 0., (size_a[2]-size_b[2])/2)
    for i in range(3):
        if (min(a.p[i], a.q[i])-max(b.p[i], b.q[i])+offset[i] >= bounds[i] or
                max(a.p[i], a.q[i])-min(b.p[i], b.q[i])+offset[i] <= -bounds[i]):
            return None
    if a.p == a.q and b.p == b.q:
        return .5*(t0+t1)
    pins = sorted({t0, t1, *(t for p in (a, b) for t in p.breaks() if t0 < t < t1)})
    for left, right in zip(pins, pins[1:]):
        samples = []
        for t in (left, .5*(left+right), right):
            samples.append(tuple(i-j+o for i, j, o in zip(a.position(t), b.position(t), offset)))
        cuts, coeffs = {0., 1.}, []
        for i, width in enumerate(bounds):
            c, middle, end = (r[i] for r in samples)
            aa = 2*(end+c-2*middle)
            bb = end-c-aa
            coeffs.append((aa, bb, c))
            for edge in (-width, width):
                cuts.update(r for r in quadratic_roots(aa, bb, c-edge) if 0 < r < 1)
        xs = sorted(cuts)
        for lo, hi in zip(xs, xs[1:]):
            t = .5*(lo+hi)
            if all(abs((aa*t+bb)*t+c) < width for (aa, bb, c), width in zip(coeffs, bounds)):
                return left + (right-left)*t
    return None


def require_pose(track, t, expected, task):
    actual = track.position(t)
    require(same(actual, expected), f"{task}，{track.key} 在{t:g}秒实际{actual}，应为{tuple(expected)}")


def paired(cargo, carrier, left, right, offset=(0, 0, 0)):
    """Reference equality over the entire coupling, including stationary gaps."""
    knots = sorted({left, right} | cargo.knots(left, right) | carrier.knots(left, right))
    probes = [*knots, *((a+b)/2 for a, b in zip(knots, knots[1:]))]
    for t in probes:
        point = carrier.position(t)
        require_pose(cargo, t, [v+d for v, d in zip(point, offset)], f"{carrier.key} 承托脱离")
    return len(probes)


def fixed(track, left, right, xyz, why):
    require(left <= right, f"{why} 占用时间倒置")
    require_pose(track, left, xyz, why)
    for leg in track.intersecting(left, right):
        require_pose(track, max(left, leg.t0), xyz, why)
        require_pose(track, min(right, leg.t1), xyz, why)
    require_pose(track, right, xyz, why)


def one(rows, kind, label):
    chosen = [p for p in rows if p.kind == kind]
    require(len(chosen) == 1, f"{label} 应有1段{kind}，实际{len(chosen)}段")
    return chosen[0]


def ordered(rows, kinds, label):
    selected = [one(rows, kind, label) for kind in kinds]
    require(all(a.t1 <= b.t0 for a, b in zip(selected, selected[1:])), f"{label} 机械动作顺序错误 {kinds}")
    return selected


def track_or_fail(tracks, key):
    require(key in tracks, f"缺少实体轨迹 {key}")
    return tracks[key]


def span_matches(rows, left, right, actor):
    require(rows and rows[0].t0 == left and rows[-1].t1 == right and
            all(a.t1 == b.t0 for a, b in zip(rows, rows[1:])), f"{actor} 承托区间与实际运动不符")


def minimum_geometry(g):
    require(tuple(g["pallet"]) == (1000, 1200, 150), "审核模型限定标准托盘1000×1200×150毫米")
    require(g["underDeck"] == 115 and 0 < g["insertClearance"] < 115-48-20 and
            0 < g["pocket"] < 115-48-20, "开口高度不足以在离开顶板后抽叉")
    # Three transverse bottom boards, nine blocks, and the continuous top board.
    # Front/rear access between blocks centred at x=0,+/-416 (width 120).
    fork_lateral = min(230-115/2-60, 416-60-(230+115/2))
    # Two side fingers per jaw between blocks centred at y=0,+/-500 (depth 140).
    side_lateral = min(280-115/2-70, 500-70-(280+115/2))
    require(min(fork_lateral, side_lateral) > 0 and g["jawOut"]-g["tip"] > 500 and
            0 < g["jawIn"]-g["tip"] < 500 and g["jawIn"]-35 > 500, "侧叉/正叉的叉孔或张开间隙不足")
    require(g["cartWidth"]+1 <= 2*g["strand"]-104 and g["cartDeck"]+1 <= 2*g["strand"]-104,
            "接驳台两轨之间无法插入车身和顶升盘")
    require(g["cartLow"] < g["deck"] < g["cartLift"] < g["craneCarry"] < g["cranePark"],
            "接驳下降与起升行程未形成承托交接")
    return {"positive_bearing_engagement_mm": 500-(g["jawIn"]-g["tip"]),
            "open_jaw_clearance_mm": g["jawOut"]-g["tip"]-500,
            "fork_block_side_clearance_mm": fork_lateral, "side_fork_block_clearance_mm": side_lateral,
            "side_fork_lower_clearance_mm": 115-48-g["pocket"]-20,
            "front_fork_lower_clearance_mm": 115-48-g["insertClearance"]-20}


def crane_handoff(g, tracks, link, operation, slot, bay, inbound):
    load, actor, left, right, origin, dest, _ = link
    key = f"G{bay+1}"
    cart, landing = f"C{bay+1}", f"LAND{bay+1}"
    x0 = g["shuttle"][bay] if inbound else slot[0]
    x1 = slot[0] if inbound else g["dock"][bay]
    z0 = g["cartLift"] if inbound else g["seat"]
    z1 = g["seat"] if inbound else 0
    y, dz = slot[1], g["pocket"]
    required_ends = (cart, f"B{load}") if inbound else (f"B{load}", landing)
    require((origin, dest) == required_ends and actor == key, f"{load} 龙门交接端点或设备错误")
    tool, jaws, unit = tracks[key], tracks[key+".J"], tracks[load]
    rows = list(tool.intersecting(operation[2], operation[3]))
    kinds = ("G_ALIGN", "G_DOWN", "G_CLOSE", "G_TOUCH", "G_PROVE", "G_HOIST", "G_CROSS",
             "G_SET", "G_SEATED", "G_UNWEIGHT", "G_OPEN", "G_RAISE")
    align, down, close, touch, prove, hoist, cross, place, seated, slack, release, rise = ordered(rows, kinds, load)
    require(left == hoist.t0 == prove.t1 and right == place.t1 == seated.t0, f"{load} 取货或释放时点错误")
    for p, coords in ((align, (x0, y, g["cranePark"])), (down, (x0, y, z0-dz)),
                      (close, (x0, y, z0-dz)), (touch, (x0, y, z0)), (prove, (x0, y, z0)),
                      (hoist, (x0, y, g["craneCarry"])), (cross, (x1, y, g["craneCarry"])),
                      (place, (x1, y, z1)), (seated, (x1, y, z1)), (slack, (x1, y, z1-dz)),
                      (release, (x1, y, z1-dz)), (rise, (x1, y, g["cranePark"]))):
        require(same(p.q, coords), f"{load} {p.kind} 机械位置不符 {p.q} 应为{coords}")
    jawsteps = list(jaws.intersecting(operation[2], operation[3]))
    grip, lock, opened = ordered(jawsteps, ("G_CLOSE", "G_LOCKED", "G_OPEN"), load)
    require(grip.t0 == close.t0 and grip.t1 == close.t1 and opened.t0 == release.t0 and
            opened.t1 == release.t1, f"{load} 龙门动作与左右侧叉错拍")
    fixed(jaws, operation[2], close.t0, (g["jawOut"], 0, 0), "空叉未张开")
    fixed(jaws, close.t1, release.t0, (g["jawIn"], 0, 0), "侧叉承重时未锁定")
    fixed(jaws, release.t1, operation[3], (g["jawOut"], 0, 0), "侧叉撤离时未张开")
    fixed(unit, close.t0, left, (x0, y, z0), "建立侧叉接触前，货物离开原承托")
    fixed(unit, right, rise.t1, (x1, y, z1), "目的支承未坐实就解除侧叉")
    span_matches([hoist, cross, place], left, right, key)
    return paired(unit, tool, left, right)


def cart_handoff(g, tracks, link, cart_op, transfer_op, slot, bay):
    load, actor, left, right, src, dst, _ = link
    key = f"C{bay+1}"
    require(actor == key and src == "PAD" and dst == f"G{bay+1}", f"{load} 搬运车交接主体错误")
    tool, unit, pad = tracks[key], tracks[load], tracks["PAD"]
    rows = list(tool.intersecting(cart_op[2], cart_op[3]))
    dock, touch, pick, brake = ordered(rows, ("CART_DOCK", "CART_TOUCH", "AGV_PICK", "CART_BRAKE"), load)
    x, y = g["handoff"]
    seat, high, low = g["deck"], g["cartLift"], g["cartLow"]
    require(left == touch.t1 == pick.t0 and cart_op[3] <= right <= transfer_op[3], f"{load} 搬运车接货时序")
    require(same(dock.p, (x, y, low)) and same(dock.q, dock.p) and
            same(touch.q, (x, y, seat)) and same(pick.q, (x, y, high)), f"{load} 搬运车未停车顶升")
    fixed(pad, dock.t0, pick.t1, (x, y, seat), "搬运车接货前接驳台支撑")
    fixed(unit, dock.t0, left, (x, y, seat), "搬运车接货前货物位置")
    fixed(tool, brake.t0, right, (g["shuttle"][bay], slot[1], high), "龙门未承重前车辆离开")
    home = one(list(tool.intersecting(transfer_op[2], transfer_op[3])), "DECK_HOME", load)
    require(home.t0 >= right and same(home.q, (g["shuttle"][bay], slot[1], low)), f"{load} 车台未在脱离后下降")
    # Not just a positive time difference; the load must have physically cleared the plate.
    require(unit.position(home.t0)[2] > high + EPS, f"{load} 车台下降时货物尚未离开台面")
    reset = one([p for p in pad.rows if p.ref == load], "PAD_RESET", load)
    require(reset.t0 >= pick.t1 and same(reset.q, (x, y, g["chain"])) and
            (abs(tool.position(reset.t0)[0]-x) >= 500+g["cartDeck"]/2 or
             abs(tool.position(reset.t0)[1]-y) >= 600+970/2), f"{load} 接驳台复位与运输体冲突")
    pad_drop = one([p for p in pad.rows if p.ref == load], "PAD_LOWER", load)
    require(pad_drop.t1 <= left and same(pad_drop.p, (x,y,g["chain"])) and
            same(pad_drop.q, (x,y,seat)), f"{load} 接驳台未完成带载下降")
    fixed(unit,pad_drop.t1,left,(x,y,seat),"接驳台至搬运车的待取托盘移位")
    for step in tool.intersecting(pick.t1,right):
        require(step.p[2]==step.q[2]==high, f"{load} 搬运车运输中顶升盘高度异常")
    return paired(unit, tool, left, right) + paired(unit, pad, pad_drop.t0, pad_drop.t1)


def fork_handoff(g, tracks, link, operation, position, present, trip, unit_cfg):
    load, actor, left, right, origin, dest, _ = link
    bay = trip["bay"]
    key = f"F{bay+1}"
    require((actor, origin, dest) == (key, f"LAND{bay+1}", trip["id"]), f"{load} 装车承接记录错误")
    depth, width, ceiling = trip["box"]
    doorway, clear_h = trip["door"]
    x, py, _ = unit_cfg["place"]
    dx = g["dock"][bay]
    y = unit_cfg["slot"][1]
    roof = unit_cfg["envelope"][2]
    require(abs(x-dx)+500 < min(width,doorway)/2 and 0 < -py-600 and -py+600 < depth and
            roof+g["forkLift"] < min(ceiling,clear_h), f"{load} 货物载入/落位穿过车厢边界")
    f, u = tracks[key], tracks[load]
    staging = list(f.intersecting(position[2], position[3]))
    fetch,park = ordered(staging,("FORK_FETCH","FORK_PARK"),load)
    behind = (dx,y+g["forkReach"],0)
    require(fetch.t0==position[2] and park.t1==position[3] <= present[2] and
            present[3]<=operation[2] and same(fetch.q,behind),f"{load} 叉车未在地面接货位为空时提前绕至托盘后方")
    fixed(f,fetch.t1,operation[2],behind,"叉车在龙门就位期间保持等待")
    pieces = list(f.intersecting(operation[2], operation[3]))
    sequence = ("ALIGN", "PALLET_SCAN", "INSERT", "CONTACT", "FORK_PROVE",
                "FORK_PICK", "FORK_CARRY", "SIDE_SHIFT", "INSIDE", "FORK_SET",
                "DEPOSIT_CHECK", "DISENGAGE", "CLEAR_DOOR", "CENTER", "FORK_HOME")
    phases = dict(zip(sequence, ordered(pieces, sequence, load), strict=True))
    start = g["insertClearance"]
    locations = {
        "ALIGN": (dx,y+g["forkReach"],-start),
        "PALLET_SCAN": (dx,y+g["forkReach"],-start), "INSERT": (dx,y,-start),
        "CONTACT": (dx,y,0), "FORK_PROVE": (dx,y,0), "FORK_PICK": (dx,y,g["forkLift"]),
        "FORK_CARRY": (dx,g["homeY"],g["forkLift"]), "SIDE_SHIFT": (x,g["homeY"],g["forkLift"]),
        "INSIDE": (x,py-g["truckGap"],g["forkLift"]), "FORK_SET": (x,py-g["truckGap"],0),
        "DEPOSIT_CHECK": (x,py-g["truckGap"],0), "DISENGAGE": (x,py-g["truckGap"],-start),
        "CLEAR_DOOR": (x,g["homeY"],-start), "CENTER": (dx,g["homeY"],-start), "FORK_HOME": (dx,g["homeY"],0)}
    for name, xyz in locations.items():
        require(same(phases[name].q, xyz), f"{load} 装车叉 {name} 终点{phases[name].q} 应为{xyz}")
    require(phases["FORK_PICK"].t0 == left and phases["FORK_SET"].t1 == right and
            g["forkReach"]-553 > 600, f"{load} 正叉尚未入位/已经卸重")
    fixed(u, phases["PALLET_SCAN"].t0, left, (dx,y,0), "地面接货点失去托盘")
    fixed(u, right, operation[3], locations["FORK_SET"], "车辆承托后托盘随退叉移动")
    return paired(u, f, left, right)


def check_dock(g, tracks, trip, ops, cut, safety):
    k, bay = trip["id"], trip["bay"]
    prep = [o for o in ops if o[0] == k and o[1] == "PREPARE"]
    local = [o for o in ops if o[0] == k and o[1] == "LOAD"]
    if not prep:
        require(not local, f"{k} 未建桥已装车")
        return 0
    require(len(prep) == 1, f"{k} 重复靠台")
    x, y = g["dock"][bay], -g["truckGap"]
    truck = track_or_fail(tracks, k)
    door, bridge, clamp = (track_or_fail(tracks, f"N{bay+6}."+s) for s in ("DOOR", "LIP", "LOCK"))
    actuators = [*door.rows, *bridge.rows, *clamp.rows]
    relevant = sorted((p for p in actuators if p.ref == k), key=lambda p:p.t0)
    sequence = ["DOCK_CLAMP","SHUTTER_OPEN","BRIDGE_DEPLOY"]
    if not safety:
        sequence += ["BRIDGE_CLOSE","SHUTTER_CLOSE","DOCK_RELEASE"]
    require([p.kind for p in relevant] == sequence, f"{k} 月台开闭、互锁或安全扣车顺序错误")
    require(all(a.t1 <= b.t0 for a,b in zip(relevant,relevant[1:])), f"{k} 车锁/卷门/桥板联锁抢先")
    gate, lift, lip = relevant[:3]
    require(same(gate.q, (x,-650,-520)) and same(lift.q,(x,0,3250)) and same(lip.q,(x,y,0)) and
            prep[0][2] <= gate.t0 < lip.t1 <= prep[0][3], f"{k} 装车空间未准备完毕")
    for r in local:
        require(lip.t1 <= r[2], f"{k} 接车前车辆已装货")
        fixed(door,r[2],r[3],(x,0,3250),"装车期间卷门移动")
        fixed(bridge,r[2],r[3],(x,y,0),"装车期间桥板未跨过车台缝")
        fixed(clamp,r[2],r[3],(x,-650,-520),"装车期间车辆锁定失效")
    exit_rows = [p for p in truck.rows if p.kind=="EXIT"]
    if safety:
        require(not exit_rows, f"{k} 固定复核失败仍驶离")
        fixed(clamp,gate.t1,cut,(x,-650,-520),"安全扣车时车锁松脱")
        fixed(truck,prep[0][2],cut,(x,y,0),"安全扣车时车体移动")
    else:
        release = relevant[-1]
        require(len(exit_rows)==1 and release.t1 <= exit_rows[0].t0 and
                all(o[3] <= relevant[3].t0 for o in local), f"{k} 装车、收桥、放行时序重叠")
        fixed(truck,prep[0][2],exit_rows[0].t0,(x,y,0),"靠台锁车时车厢移动")
    return len(local)


@dataclass(slots=True)
class Solid:
    key: str
    legs: list
    dims: tuple
    material: str
    extent: tuple

    @classmethod
    def make(cls, key, rows, dims, material, offset=(0,0,0), pin_x=None, pin_z=None):
        parts = []
        for p in rows:
            def shifted(v):
                x,y,z = v
                return ((x if pin_x is None else pin_x)+offset[0], y+offset[1],
                        (z if pin_z is None else pin_z)+offset[2])
            parts.append(Leg(key,p.t0,p.t1,shifted(p.p),shifted(p.q),p.kind,p.ref))
        require(parts, f"{key} 缺少碰撞轨迹")
        pad = (dims[0]/2, dims[1]/2, 0)
        upper = (dims[0]/2, dims[1]/2, dims[2])
        extent = tuple((min(min(p.p[i],p.q[i]) for p in parts)-pad[i],
                        max(max(p.p[i],p.q[i]) for p in parts)+upper[i]) for i in range(3))
        return cls(key,parts,tuple(dims),material,extent)


def conflict(a, b, *, allow=None):
    if any(x[1] <= y[0]+EPS or y[1] <= x[0]+EPS for x,y in zip(a.extent,b.extent)):
        return 0
    i = j = checked = 0
    while i < len(a.legs) and j < len(b.legs):
        p,q = a.legs[i], b.legs[j]
        if q.t0 < p.t1 and p.t0 < q.t1:
            checked += 1
            t = solid_collision(p,q,a.dims,b.dims)
            if t is not None and not (allow and allow(p,q)):
                raise MechanicalError(
                    f"实体相交 {a.key}/{b.key}，{t:.4f}秒（{p.kind}/{q.kind}），"
                    f"中心/底标高 {tuple(round(d,2) for d in p.position(t))} "
                    f"与 {tuple(round(d,2) for d in q.position(t))}")
        if p.t1 <= q.t1: i += 1
        if q.t1 <= p.t1: j += 1
    return checked


def jaw_rows(head, jaws, cut, side):
    # Only the jaw drive or the crane axes can move in a given interval. This
    # makes the transformed world path exactly the original scalar motion law.
    head_rows, jaw = list(head.window(0,cut)), list(jaws.window(0,cut))
    out = []
    i = j = 0
    while i < len(head_rows) and j < len(jaw):
        p, q = head_rows[i], jaw[j]
        a,b = max(p.t0,q.t0), min(p.t1,q.t1)
        if a < b:
            require(not (p.p != p.q and q.p != q.q), f"{head.key} 合叉与行车同时移动")
            for s in (p,q):
                require(s.p == s.q or (s.t0==a and s.t1==b), f"{head.key} 夹叉移动被中段截断")
            def pt(t):
                x,y,z = p.position(t)
                return (x+side*q.position(t)[0],y,z)
            out.append(Leg(head.key,a,b,pt(a),pt(b),q.kind if q.p!=q.q else p.kind,p.ref))
        if p.t1 <= q.t1: i+=1
        if q.t1 <= p.t1: j+=1
    return out


def payload_parts(unit):
    # Local AABBs. Contact with pocket openings is resolved against actual wood.
    yield ((0,0,115), (1000,1200,35))
    for y in (-500, 0, 500):
        yield ((0,y,0), (1000,140,20))
    for x in (-416,0,416):
        for y in (-500,0,500):
            yield ((x,y,20), (120,140,95))
    # Conservatively bound the stack above the pallet with its full envelope.
    if unit["envelope"][2] > 150:
        yield ((0,0,150), (1000,1200,unit["envelope"][2]-150))


def carton_position(g, unit, index, source):
    length,width,height=unit["article"]
    cols,rows=1000//width,1200//length
    cx,cy = g["feed"] if source else g["pack"]
    return (cx+(index%cols)*width-((cols-1)*width)//2,
            cy+(index//cols%rows)*length-((rows-1)*length)//2,
            g["conveyor"]+150+(index//(cols*rows))*height)


def pack_contacts(g, u, work, paths, links):
    k=u["id"]
    build=work["ASSEMBLE"]
    head, src, pallet = paths["GRIP"],paths[k+"/tray"],paths[k]
    fixed(src,build[2],build[3],(*g["feed"],g["conveyor"]),"码托时来料底盘未定位")
    fixed(pallet,build[2],build[3],(*g["pack"],g["conveyor"]),"码托时空出料托未定位")
    all_boxes=[]
    poses=0
    for j in range(u["pieces"]):
        key=f"{k}#{j}"
        require(key in paths and "VACUUM" in links[key],f"缺少吸盘承接箱件{key}")
        crate=paths[key]
        steps=ordered(crate.rows,("LIFT_CASE","CARRY_CASE","SET_CASE"),key)
        require(len(crate.rows)==3,f"箱件额外运动{key}")
        left,right=steps[0].t0,steps[-1].t1
        require(build[2]<left<right<build[3] and links[key]["VACUUM"]==
                [key,"GRIP",left,right,k+"/tray",k,"VACUUM"], f"{key} 吸盘载荷或时间范围错误")
        before=carton_position(g,u,u["pieces"]-1-j,True)
        after=carton_position(g,u,j,False)
        require(same(crate.rows[0].p,before) and same(crate.rows[-1].q,after),f"{key} 未按顶层取、底层放")
        height=u["article"][2]
        local=[r for r in head.intersecting(build[2],build[3]) if r.ref==key]
        engage,lift,move,down,release=ordered(local,("ENGAGE","LIFT_CASE","CARRY_CASE","SET_CASE","OPEN_GRIP"),key)
        require(engage.t1==left and release.t0==right and same(engage.q,(*before[:2],before[2]+height)),
                f"{key} 吸盘未接触上表面")
        require(all(a.ref==key for a in (lift,move,down)),f"{key} 吸盘关联箱件错误")
        poses+=paired(crate,head,left,right,(0,0,-height))
        full=[stationary(key,build[2],left,before),*crate.rows,stationary(key,right,build[3],after)]
        all_boxes.append(Solid.make(key,full,(u["article"][1],u["article"][0],height),"case"))
    collisions=sum(conflict(a,b) for a,b in combinations(all_boxes,2))
    return poses,collisions


def balance_hypothesis(scene, models):
    # Each carton of a lot has the same simulated mass. Assign the remainder of
    # gross minus net to a centred pallet. This is a static level-ground test.
    g=scene["geom"]
    observed={}
    def part(d, expected, name):
        require(any(all(abs(a-b)<=1 for a,b in zip(r[:6],expected)) for r in models[d]),
                f"显示模板{name} 未实现经复核的接触面{expected}")
    for offset,dims in payload_parts({"envelope":[1000,1200,150]}):
        part("pallet",(*offset,*dims),"托盘木构件")
    for x in (-230,230):
        part("carriage",(x,88,67,115,1282,48),"叉臂")
    for name,face in (("left",1),("right",-1)):
        for y in (-280,280):
            part(name,(face*127,y,67,254,115,48),"龙门侧叉")
    for row,depth in ((-456,56),(0,150),(456,56)):
        part("deck",(0,row,-2,628,depth,2),"车台接触带")
    # Half extents of each contact hull in the pallet frame. For the positive
    # and negative sides assume a rigid undamaged top/bottom board.
    hulls={"cart":(314,484),"side_forks":(500,337.5),"front_forks":(287.5,553),
           "nest":(500,552.5)}
    for u in scene["lots"]:
        length,width,h=u["article"]
        n=u["pieces"]
        require(n>0 and u["gross"]>=u["net"]>0 and min(length,width,h)>0,"质量或箱体几何缺失")
        centres=[carton_position(g,u,j,False) for j in range(n)]
        fraction=u["net"]/u["gross"]
        cx=(sum(q[0] for q in centres)/n-g["pack"][0])*fraction
        cy=(sum(q[1] for q in centres)/n-g["pack"][1])*fraction
        for name,(ex,ey) in hulls.items():
            margin=min(ex-abs(cx),ey-abs(cy))
            require(margin>0,f"{u['id']} 模拟静态重心投影不在{name}支承多边形内")
            if name not in observed or margin<observed[name]["margin_mm"]:
                observed[name]={"margin_mm":round(margin,3),"unit":u["id"]}
    return {"assumption":"同托箱件等重，余重居中；只检验水平静置时合重心投影。","minimum_support_margins":observed}


def support_areas(scene, plant, models):
    """Intersect actual upward-facing support footprints and pallet material."""
    g=scene["geom"]
    def rect(x,y,w,d):
        return (x-w/2,x+w/2,y-d/2,y+d/2)
    def faces(parts, plane, shift=(0,0)):
        return [rect(x+shift[0],y+shift[1],w,d) for x,y,z,w,d,h,*_ in parts if z+h==plane]
    # Union sweep avoids double counting overlapping coplanar trim.
    def area(left,right):
        overlaps=[]
        for a in left:
            for b in right:
                x0,x1=max(a[0],b[0]),min(a[1],b[1])
                y0,y1=max(a[2],b[2]),min(a[3],b[3])
                if x1>x0 and y1>y0:
                    overlaps.append((x0,x1,y0,y1))
        if not overlaps:
            return 0.
        xs=sorted({v for r in overlaps for v in r[:2]})
        total=0.
        for x0,x1 in zip(xs,xs[1:]):
            yy=sorted((a[2],a[3]) for a in overlaps if a[0]<x1 and a[1]>x0)
            if not yy:
                continue
            lo,hi=yy[0]
            for a,b in yy[1:]:
                if a<=hi:
                    hi=max(hi,b)
                else:
                    total+=(x1-x0)*(hi-lo)
                    lo,hi=a,b
            total+=(x1-x0)*(hi-lo)
        return total
    pallet=models["pallet"]
    underside=[rect(x,y,w,d) for x,y,z,w,d,h,*_ in pallet if z==0]
    deck_bottom=[rect(x,y,w,d) for x,y,z,w,d,h,*_ in pallet if z==115 and h==35]
    forks=faces(models["carriage"],115)
    jawspans=faces(models["left"],115,(-g["jawIn"],0))+faces(models["right"],115,(g["jawIn"],0))
    def four_sided(base,support,x,y,label):
        for sx,sy in ((-1,-1),(-1,1),(1,-1),(1,1)):
            sub=[]
            for a,b,c,d in base:
                aa,bb=(max(a,x),b) if sx==1 else (a,min(b,x))
                cc,dd=(max(c,y),d) if sy==1 else (c,min(d,y))
                if aa<bb and cc<dd:
                    sub.append((aa,bb,cc,dd))
            require(area(sub,support)>0,f"{label} 显示图元在托板象限({sx},{sy})没有面支承")
        return area(base,support)
    out={}
    for key,base,device in (("AMR_mm2",underside,faces(models["deck"],0)),
                            ("PAD_mm2",underside,faces(models["pad"],0)),
                            ("G_mm2",deck_bottom,jawspans),("F_mm2",deck_bottom,forks)):
        out[key]=four_sided(base,device,0,0,key)
    seats=faces([p for p in plant if p[-1]=="stage"],g["seat"])
    values=[]
    for x in g["slot"]:
        for y0 in g["slotY"]:
            for i in range(g["slotLimit"]):
                y=y0+g["slotPitch"]*i
                board=[(a+x,b+x,c+y,d+y) for a,b,c,d in underside]
                values.append(four_sided(board,seats,x,y,f"托位({x},{y})"))
    out["least_staging_mm2"]=min(values)
    out["staging_positions"]=len(values)
    return out


def tool_interference(tool, cargo, unit):
    """If the broad payload has overlap with a tine, test wood and stack."""
    intersects = []
    conflict(tool,cargo,allow=lambda p,q: intersects.append((p,q)) is None)
    for p,q in intersects:
        for offset,dims in payload_parts(unit):
            q2 = Leg(q.key,q.t0,q.t1,tuple(v+d for v,d in zip(q.p,offset)),
                     tuple(v+d for v,d in zip(q.q,offset)),q.kind,q.ref)
            t = solid_collision(p,q2,tool.dims,dims)
            require(t is None, f"叉具与实体材料相交 {tool.key}/{cargo.key}（{p.kind}/{q.kind}），"
                    f"区间 {max(p.t0,q.t0):g}..{min(p.t1,q.t1):g}，局部件{offset} {dims}，时间{t}")
    return len(intersects)


def resource_custody(ledger):
    """Verify lease intervals independently of geometric contact."""
    leases=defaultdict(list)
    for key,owner,left,right in ledger["holds"]:
        require(key and owner and 0 <= left < right <= ledger["cut"], f"{key} 设备占用期无效")
        leases[key].append((left,right,owner))
    for key,rows in leases.items():
        rows.sort()
        require(all(a[1]<=b[0] for a,b in zip(rows,rows[1:])), f"{key} 被两个任务同时占用")
    def reserved(key,owner,left,right):
        require(any(begin<=left and right<=end and who==owner for begin,end,who in leases[key]),
                f"{key} 在{left}..{right}没有由{owner}独占")
    for op in ledger["ops"]:
        owner,label,left,right,resources,*_ = op
        if left==right:
            continue
        for key in filter(None,resources.split(",")):
            reserved(key,owner,left,right)
        if label in ("REVIEW","SECURE"):
            reserved("P1",owner,left,right)
        elif "P1" in resources.split(","):
            raise MechanicalError(f"集中值守人员承担非登记的无人作业 {label}")
    return reserved


class FixedGrid:
    """Spatial index for boxes in the actual structural and handling layouts."""
    pitch = 2600.

    def __init__(self, boxes, cut):
        self.tiles = defaultdict(list)
        self.obstacles = []
        self.indexed_pairs = 0
        for idx,(x,y,z,w,d,h,color,kind) in enumerate(boxes):
            if kind in ("yard","floor","paint","floor_detail","zone"):
                continue
            ref=f"{kind}.{idx}"
            self.obstacles.append((stationary(ref,0,cut,(x,y,z)),(w,d,h)))
            for tile in self.cover(x-w/2,y-d/2,x+w/2,y+d/2):
                self.tiles[tile].append(len(self.obstacles)-1)

    def cover(self, x0, y0, x1, y1):
        for x in range(floor(x0/self.pitch),floor(x1/self.pitch)+1):
            for y in range(floor(y0/self.pitch),floor(y1/self.pitch)+1):
                yield (x,y)

    def check(self, shape):
        tests = 0
        w,d,h = shape.dims
        for p in shape.legs:
            x,y,z = p.p
            xx,yy,zz = p.q
            x0,x1 = min(x,xx)-w/2, max(x,xx)+w/2
            y0,y1 = min(y,yy)-d/2, max(y,yy)+d/2
            z0,z1 = min(z,zz), max(z,zz)+h
            nearby = set()
            for tile in self.cover(x0,y0,x1,y1):
                nearby.update(self.tiles[tile])
            self.indexed_pairs+=len(nearby)
            for idx in nearby:
                q,size = self.obstacles[idx]
                ox,oy,oz = q.p
                if (ox+size[0]/2<=x0+EPS or ox-size[0]/2>=x1-EPS or
                    oy+size[1]/2<=y0+EPS or oy-size[1]/2>=y1-EPS or
                    oz+size[2]<=z0+EPS or oz>=z1-EPS):
                    continue
                tests += 1
                t = solid_collision(p,q,shape.dims,size)
                require(t is None, f"{shape.key} {p.kind} 与固定构件 {q.key} "
                        f"{q.p} 尺寸{tuple(size)}相交，时间{t}")
        return tests


def volumes(scene, ledger, tracks):
    from .building import building, templates
    g, cut = scene["geom"], ledger["cut"]
    exits = {r[0]:r[3] for r in ledger["ops"] if r[1]=="EXIT"}
    emptied = {r[0]:r[3] for r in ledger["ops"] if r[1]=="ASSEMBLE"}
    loads, mobiles, trucks, tools, seats = [], [], [], [], []
    by_id = {}
    for u in scene["lots"]:
        k = u["id"]
        tr = scene["trips"][u["trip"]]["id"]
        if k in tracks:
            rows = tracks[k].window(tracks[k].rows[0].t0, exits.get(tr,cut))
            loads.append(Solid.make(k,rows,u["envelope"],"pallet"))
            by_id[k] = u
        tray = k+"/tray"
        if tray in tracks:
            end = tracks[tray].rows[-1].t1
            # If still on site at the study horizon, retain it there unless the
            # empty tray has actually crossed the west exit.
            if tracks[tray].rows[-1].kind!="TRAY_BRIDGE":
                end = cut
            start = tracks[tray].rows[0].t0
            full_end = min(end,emptied.get(k,end))
            loads.append(Solid.make(tray,tracks[tray].window(start,full_end),
                                    (1000,1200,u["envelope"][2]),"tray"))
            if full_end < end:
                loads.append(Solid.make(tray+"/空",tracks[tray].window(full_end,end),(1000,1200,150),"tray"))
    # Independent outlines of material-handling devices. Plate is on a lifting
    # mechanism; the rolling chassis is always on the floor.
    for bay in range(2):
        suffix = str(bay+1)
        cart_key, fork_key, head_key = (m+suffix for m in ("C","F","G"))
        cart = list(tracks[cart_key].window(0,cut))
        fork = list(tracks[fork_key].window(0,cut))
        head = list(tracks[head_key].window(0,cut))
        mobiles += [Solid.make(cart_key+".底盘",cart,(g["cartWidth"],980,140),"base",pin_z=0),
                    Solid.make(cart_key+".升降台",cart,(g["cartDeck"],970,30),"deck",(0,0,-30)),
                    Solid.make(fork_key+".底盘",fork,(1040,1730,2200),"base",(0,1515,0),
                               pin_x=g["dock"][bay],pin_z=0),
                    Solid.make(head_key+".吊头",head,(1900,650,200),"head",(0,0,1810))]
        tools.append(Solid.make(fork_key+".靠背",fork,(970,138,1250),"tool",(0,681,72)))
        for sign in (-1,1):
            tools.append(Solid.make(fork_key+".叉臂"+str(sign),fork,(115,1283,48),"tool",(sign*230,88.5,67)))
            jaw = jaw_rows(tracks[head_key],tracks[head_key+".J"],cut,sign)
            for front in (-1,1):
                name = head_key+f".侧叉{sign}.{front}"
                tools.append(Solid.make(name,jaw,(g["tip"],115,48),"tool",
                                        (-sign*g["tip"]/2,front*280,67)))
                tools.append(Solid.make(name+".竖臂",jaw,(70,115,1810-115),"tool",(0,front*280,115)))
    seat_sites = {tuple(u["slot"]) for u in scene["lots"]}
    for x,y in sorted(seat_sites):
        seats.append(Solid.make(f"托位({x},{y})",[stationary("",0,cut,(x,y,0))],
                                (1100,1280,g["seat"]),"station"))
    for t in scene["trips"]:
        k = t["id"]
        if k not in tracks:
            continue
        length=t["box"][0]+2850
        path=tracks[k].window(tracks[k].rows[0].t0,exits.get(k,cut))
        trucks.append(Solid.make(k,path,(2650,length,3280),"truck",(0,-length/2,-1100)))
    checks = Counter()
    for a,b in combinations(loads,2):
        checks["load_load_intervals"] += conflict(a,b)
    for cargo in loads:
        for body in mobiles+seats:
            checks["load_body_station_intervals"] += conflict(cargo,body)
        if cargo.material=="pallet":
            for tool in tools:
                checks["fork_material_narrowphase_pairs"] += tool_interference(tool,cargo,by_id[cargo.key])
    for a,b in combinations(mobiles,2):
        if a.key.split(".")[0] != b.key.split(".")[0]:
            checks["machine_machine_intervals"] += conflict(a,b)
    for a in tools:
        for b in mobiles:
            if a.key.split(".")[0] != b.key.split(".")[0]:
                checks["tool_machine_intervals"] += conflict(a,b)
    for a,b in combinations(tools,2):
        if a.key.split(".")[0] != b.key.split(".")[0]:
            checks["tool_tool_intervals"] += conflict(a,b)
    for a in mobiles+tools:
        for b in seats:
            checks["machine_station_intervals"] += conflict(a,b)
    for a,b in combinations(trucks,2):
        checks["truck_truck_intervals"] += conflict(a,b)
    checks["payload_entities"] = len({b.key.removesuffix("/空") for b in loads})
    checks["seat_supports"] = len(seats)
    # Actual fine-LOD architecture and passive equipment, including the ten
    # unused seats and all rail columns and cross passages.
    plant=building(scene,detail=True)
    grid = FixedGrid(plant,cut)
    for solid in [*loads,*mobiles,*tools]:
        checks["plant_broadphase_candidates"] += grid.check(solid)
    checks["plant_indexed_pairs"]=grid.indexed_pairs
    models = templates(scene,detail=True)
    for t in scene["trips"]:
        k=t["id"]
        if k not in tracks:
            continue
        rows=list(tracks[k].window(tracks[k].rows[0].t0,exits.get(k,cut)))
        for i,(x,y,z,w,d,h,col,kind) in enumerate(models["truck_"+k]):
            body=Solid.make(k+f".{i}",rows,(w,d,h),"truck",(x,y,z))
            checks["truck_plant_broadphase_candidates"] += grid.check(body)
            for item in [*loads,*mobiles,*tools]:
                checks["truck_components_intervals"] += conflict(item,body)
    checks["fixed_boxes"] = len(grid.obstacles)
    checks["truck_plant_indexed_pairs"]=grid.indexed_pairs-checks["plant_indexed_pairs"]
    checks["level_balance_model"] = balance_hypothesis(scene,models)
    checks["template_bearing_areas"]=support_areas(scene,plant,models)
    return dict(checks)


def review(scene, ledger):
    """Audit one native case. A failed check raises MechanicalError under -O too."""
    g, cut, ops = scene["geom"], ledger["cut"], ledger["ops"]
    case = next((c for c in scene["cases"] if c["id"]==ledger["id"]),None)
    require(case is not None and cut > 0, "情景未登记或时窗无效")
    clearance = minimum_geometry(g)
    by_key = defaultdict(list)
    for r in ledger["legs"]:
        p = read_leg(r)
        by_key[p.key].append(p)
    defaults = {"PAD":(*g["handoff"],g["chain"]), "GRIP":(*g["feed"],2640)}
    for n in range(2):
        suffix = str(n+1)
        defaults.update({f"C{suffix}":(*g["cartHome"][n],g["cartLow"]),
                         f"F{suffix}":(g["dock"][n],g["homeY"],0),
                         f"G{suffix}":(g["slot"][n],g["portalY"],g["cranePark"]),
                         f"G{suffix}.J":(g["jawOut"],0,0)})
        door = f"N{6+n}"
        defaults.update({door+".LOCK":(g["dock"][n],-650,-1050),door+".LIP":(g["dock"][n],0,0),
                         door+".DOOR":(g["dock"][n],0,0)})
    for tr in scene["trips"]:
        defaults[tr["id"]+".ROLL"]=(0,0,0)
    ids = set(defaults)
    for u in scene["lots"]:
        ids.update([u["id"],u["id"]+"/tray"])
        if not u["full"]:
            ids.update(f"{u['id']}#{i}" for i in range(u["pieces"]))
    ids.update(t["id"] for t in scene["trips"] if t["id"] in by_key)
    paths = {key:Track(key,by_key[key],defaults.get(key)) for key in ids if key in by_key or key in defaults}
    links = defaultdict(dict)
    for link in ledger["couplings"]:
        require(len(link)==7 and link[2] < link[3], f"承托变更格式错误 {link}")
        ident, reason = link[0], link[-1]
        require(reason not in links[ident], f"{ident} 重复交接 {reason}")
        links[ident][reason] = link
    counts = Counter()
    reserved=resource_custody(ledger)
    for tr in scene["trips"]:
        is_locked = case.get("safety")==tr["id"]
        counts["dock_interlocked_loads"] += check_dock(g,paths,tr,ops,cut,is_locked)
        local = [o for o in ops if o[0]==tr["id"] and o[1]=="LOAD"]
        trailer = paths[tr["id"]+".ROLL"]
        if local:
            opening = one(trailer.rows,"TRAILER_OPEN",tr["id"])
            require(opening.ref == tr["id"] and opening.q == (0,0,tr["door"][1]), f"{tr['id']} 车厢门未开足")
            for op in local:
                fixed(trailer,op[2],op[3],(0,0,tr["door"][1]),"装车时厢门阻塞")
            exited = [o for o in ops if o[0]==tr["id"] and o[1]=="EXIT"]
            if exited:
                closing = one(trailer.rows,"TRAILER_CLOSE",tr["id"])
                require(closing.t0>=local[-1][3] and closing.t1<=exited[0][2] and closing.q==(0,0,0),
                        f"{tr['id']} 车辆离台时厢门未闭锁")
    for unit in scene["lots"]:
        k = unit["id"]
        tr = scene["trips"][unit["trip"]]
        bay = tr["bay"]
        source = k if unit["full"] else k+"/tray"
        incoming = track_or_fail(paths,source)
        require(incoming.rows and incoming.rows[0].t0==unit["at"], f"{k} 缺少起始扫描")
        if case.get("hold") == unit["order"]:
            require(len(incoming.rows)==1 and incoming.rows[0].kind=="QUARANTINE" and
                    incoming.rows[0].t1==cut and not links[k], f"{k} 隔离托批未经放行已经移动")
            counts["quarantined_pallets"]+=1
            continue
        unitpath = track_or_fail(paths,k)
        work = {r[1]:r for r in ops if r[0]==k}
        if not unit["full"]:
            poses, pairs = pack_contacts(g,unit,work,paths,links)
            counts["vacuum_pose_evaluations"]+=poses
            counts["carton_carton_intervals"]+=pairs
            counts["vacuum_cases"]+=unit["pieces"]
        outbound = {r[1]:r for r in ops if r[0]==tr["id"] and r[7]==k}
        require("CART" in work and "TRANSFER" in work, f"{k} 缺少搬运/暂存动作")
        required = {"CART","INBOUND"}
        if "PRESENT" in outbound:
            required.update(("OUTBOUND","LOAD"))
        exit_op = next((r for r in ops if r[0]==tr["id"] and r[1]=="EXIT"),None)
        if exit_op:
            required.add("EXIT")
        actual = set(links[k]) & {"CART","INBOUND","OUTBOUND","LOAD","EXIT"}
        require(actual==required, f"{k} 应有交接{sorted(required)}，实际{sorted(actual)}")
        basket = links[k]
        counts["pose_evaluations"] += cart_handoff(g,paths,basket["CART"],work["CART"],work["TRANSFER"],unit["slot"],bay)
        counts["pose_evaluations"] += crane_handoff(g,paths,basket["INBOUND"],work["TRANSFER"],unit["slot"],bay,True)
        reserved(f"C{bay+1}",k,basket["CART"][2],basket["CART"][3])
        reserved(f"G{bay+1}",k,basket["INBOUND"][2],basket["INBOUND"][3])
        reserved("B"+k,k,basket["INBOUND"][3],basket["OUTBOUND"][2] if "OUTBOUND" in actual else cut)
        require(basket["CART"][3]==basket["INBOUND"][2], f"{k} 搬运车和龙门之间有承托空档或冲突")
        left = basket["INBOUND"][3]
        right = basket["OUTBOUND"][2] if "OUTBOUND" in actual else cut
        fixed(unitpath,left,right,(*unit["slot"],g["seat"]),"托位静态支承")
        if "OUTBOUND" in actual:
            require("LOAD" in outbound, f"{k} 未执行正叉作业")
            counts["pose_evaluations"] += crane_handoff(g,paths,basket["OUTBOUND"],outbound["PRESENT"],unit["slot"],bay,False)
            require("POSITION" in outbound, f"{k} 缺少叉车从空接货位经过的独立就位操作")
            for key in (f"F{bay+1}",f"LAND{bay+1}"):
                reserved(key,tr["id"],outbound["POSITION"][2],outbound["LOAD"][3])
            if bay==0 and unit["slot"][1]+g["forkReach"]+2380>=g["main"][1]-1470:
                reserved("EAST_X",tr["id"],outbound["POSITION"][2],outbound["LOAD"][3])
            counts["pose_evaluations"] += fork_handoff(g,paths,basket["LOAD"],outbound["LOAD"],outbound["POSITION"],outbound["PRESENT"],tr,unit)
            fixed(unitpath,basket["OUTBOUND"][3],basket["LOAD"][2],(g["dock"][bay],unit["slot"][1],0),"地面接货点")
            stop = exit_op[2] if exit_op else cut
            x,y,_ = unit["place"]
            fixed(unitpath,basket["LOAD"][3],stop,(x,y-g["truckGap"],0),"车厢底板")
            if exit_op:
                link = basket["EXIT"]
                require((link[1],link[2],link[3],link[4],link[5])==
                        (tr["id"],exit_op[2],exit_op[3],f"N{6+bay}","ROAD"),f"{k} 离场承托记错车")
                counts["pose_evaluations"]+=paired(unitpath,paths[tr["id"]],link[2],link[3],
                                                  (x-g["dock"][bay],y,0))
        for step in actual:
            counts[step.lower()+"_couplings"]+=1
    collision = volumes(scene,ledger,paths)
    return {"case":ledger["id"],"units":"second / mm","status":"PASS","clearances":clearance,
            "handoffs":dict(counts),"continuous_volumes":collision,
            "scope":"分段二次轴向运动、承托叉孔、台面、车厢与主要移动包络。急刹载荷、刚度、摩擦和实机误差另需数据。"}


def check_native_mesh(scene, ledger, observations):
    """Compare native scene-group observations with independently evaluated paths.

    The audit experiment probes its Normal scene after clock completion. These
    five interior/endpoint-near reads per movement are not live camera frames.
    """
    require(ledger["id"]=="NORMAL","五相位显示核对限定正常班次")
    g=scene["geom"]
    lots={u["id"]:u for u in scene["lots"]}
    grouped=defaultdict(list)
    expected={}
    phases={"AGV_PICK","CARRY","WEST_X","CART_BRAKE","G_HOIST","G_CROSS","G_SET","FORK_PICK",
            "FORK_CARRY","SIDE_SHIFT","INSIDE","FORK_SET","ON_BOARD","PAD_LOWER","RETURN_LIFT_UP",
            "CHAIN_UP","CHAIN_DOWN","LIFT_CASE","CARRY_CASE","SET_CASE"}
    for row in ledger["legs"]:
        seg=read_leg(row)
        grouped[seg.key].append(seg)
        k=seg.key.split("#")[0].split("/")[0]
        if k not in lots or seg.kind not in phases:
            continue
        for u in (0,.25,.5,.75,.9999):
            t=seg.t0+u*(seg.t1-seg.t0)
            key=(seg.key,round(t,7))
            require(key not in expected,f"{seg.key} 重叠显示采样时点{t}")
            expected[key]=seg
    require(expected and len(observations)==len(expected), f"原生接触观察数期望{len(expected)}，实得{len(observations)}")
    paths={}
    maxima=Counter()
    count=Counter()
    for t,k,tool,tag,cargo_pos,tool_pos,delta,gap,jaw_l,jaw_r in observations:
        row=expected.pop((k,round(t,7)),None)
        require(row is not None and row.kind==tag, f"{k} 原生观察重复/缺失 {t} {tag}")
        unit=lots[k.split("#")[0].split("/")[0]]
        correct_tool="GRIP" if tag.endswith("_CASE") else row.ref
        require(tool==correct_tool, f"{k} 原生显示承托错配 {tool}")
        if tool not in paths:
            paths[tool]=Track(tool,grouped[tool])
        cp,dp=row.position(t),paths[tool].position(t)
        offset=(0,0,-unit["article"][2]) if tool=="GRIP" else (0,0,0)
        if tag=="ON_BOARD":
            tr=scene["trips"][unit["trip"]]
            offset=(unit["place"][0]-g["dock"][tr["bay"]],unit["place"][1],0)
        jaw=g["jawIn"] if tool in ("G1","G2") else 0
        require(same(delta,offset), f"{k} 未按叉具实体基准换算")
        errors={"cargo_mm":max(abs(x-y) for x,y in zip(cp,cargo_pos)),
                "device_mm":max(abs(x-y) for x,y in zip(dp,tool_pos)),
                "attachment_mm":max(abs(x-y-z) for x,y,z in zip(cargo_pos,tool_pos,offset)),
                "jaw_mm":max(abs(jaw_l-jaw),abs(jaw_r-jaw)), "model_reported_gap_mm":abs(gap)}
        for label,err in errors.items():
            require(isfinite(err) and err<.001,f"{k} {tool} 原生图元{label}偏离{err}毫米，{t}秒")
            maxima[label]=max(maxima[label],err)
        count[tag]+=1
    require(not expected, f"缺少{len(expected)}个规定原生观察时点")
    return {"cases":["NORMAL"],"samples":sum(count.values()),"by_action":dict(count),"maximum_errors":dict(maxima)}


def empty_fork_witnesses(scene, ledger):
    """Compare historical and revised positioning by measured swept occupancy."""
    relations=defaultdict(dict)
    for k,tool,start,end,source,dest,reason in ledger["couplings"]:
        relations[k][reason]=(start,end)
    units={u["id"]:u for u in scene["lots"]}
    found=[]
    for row in ledger["legs"]:
        p=read_leg(row)
        if p.kind!="FORK_FETCH":
            continue
        k=p.ref
        if "LOAD" not in relations[k] or "OUTBOUND" not in relations[k]:
            continue
        unit=units[k]
        x=scene["geom"]["dock"][scene["trips"][unit["trip"]]["bay"]]
        parked=stationary(k,relations[k]["OUTBOUND"][1],relations[k]["LOAD"][0],(x,unit["slot"][1],0))
        body=Solid.make(p.key,[p],(1040,1730,2200),"base",(0,1515,0),pin_x=x,pin_z=0)
        when=solid_collision(parked,body.legs[0],unit["envelope"],body.dims)
        if when is not None:
            found.append({"unit":k,"fork":p.key,"time":round(when,5),"pose_mm":parked.p})
    return found


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path
    parser = argparse.ArgumentParser(description="独立机械轨迹和承托复核")
    parser.add_argument("scene",type=Path)
    parser.add_argument("ledger",nargs="+",type=Path)
    parser.add_argument("--native-contact",type=Path,help="可选的正常班次原生图元观察文件")
    parser.add_argument("--native-building",type=Path,help="校对该次运行实际嵌入的建筑和设备模板")
    args=parser.parse_args()
    def load(path):
        return json.loads(path.read_text("utf-8-sig"))
    scene=load(args.scene)
    if args.native_building:
        from .building import assets
        require(load(args.native_building)==assets(scene,detail=False),"当前模板和原生运行的建筑、设备或输送线版本不符")
    documents=[]
    for file in args.ledger:
        ledger=load(file)
        audited=review(scene,ledger)
        if args.native_contact and ledger["id"]=="NORMAL":
            audited["native_group_reads"]=check_native_mesh(scene,ledger,load(args.native_contact))
        documents.append(audited)
    print(json.dumps(documents,ensure_ascii=False,indent=2))
