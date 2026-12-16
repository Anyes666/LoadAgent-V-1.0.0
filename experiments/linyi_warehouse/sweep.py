"""LY-WH-1.0 单排刚性外廓沿门法线进出。只读台账，无仿真、求解或文件依赖。

x 从门口指向车头。居中且落地的所有外廓在 y、z 方向必有正交叠。
从厢外平移到 [x, x+长] 期间，厢内扫过 [0, x+长]，退出时相同。
对每个留车单元，只须比较其近门面与这段区间的深端。负值表示
沿路径存在阻挡，绝对值是需要退让的行程，不是两个终态箱的穿透深度。
"""
from collections import defaultdict


CARRIERS = ("PALLET", "BAG", "DRUM", "LONG", "PANEL", "COIL", "ODD")
# 独立单因素试算，单位毫米。68 来自教学车 150 名义端距减去 82 净距
# (test_linyi_warehouse_dockcycle.py)，不据此填补台账的实车端壁未知值。
PROBES = {
    "sideEach": (100, 200, 250, 500),
    "liftPlusTop": (100, 500, 1000, 1200),
    "forward": (25, 50, 51, 100, 150),
    "nominalFront": (68, 100, 150, 151),
}


def _need(ok, why):
    if not ok:
        raise ValueError(why)


def _index(rows):
    index = {}
    for row in rows:
        key = row["id"]
        _need(isinstance(key, str) and key.strip() and key not in index, "编号缺失或重复")
        index[key] = row
    return index


def _dimensions(values, n):
    _need(len(values) == n and all(type(v) is int and v > 0 for v in values), "需要正整数毫米")
    return values


def _manifest(payload, run):
    """Resolve ordered whole tickets and pair each slot with its ordinal LOAD interval."""
    tickets, orders, trips = (_index(rows) for rows in (payload["tickets"], run["orders"], run["trips"]))
    _need(tickets.keys() == orders.keys(), "票集合不相符")
    units = _index(unit for t in tickets.values() for unit in t["units"])
    assigned = set()
    for key, order in orders.items():
        if order["kind"] == "HOLD":
            _need(order["trip"] is None, "留置票有车次")
        else:
            _need(order["kind"] == tickets[key]["kind"] in ("AUTO", "FORM")
                  and order["trip"] in trips, "发运票无对应车次或类型不符")
            assigned.add(key)
    loads = defaultdict(list)
    for owner, step, _, start, end, _ in run["ops"]:
        if step in ("LOAD", "FORM_LOAD"):
            _need(owner in trips and type(start) is type(end) is int and 0 <= start < end, "装车作业无效")
            loads[owner].append((start, end, step))
    for key, trip in trips.items():
        family = trip["carrier"]
        _need(family in CARRIERS, "载具类型无效")
        ids = []
        for bill in trip["orders"]:
            _need(bill in assigned and orders[bill]["trip"] == key, "票车映射缺失或重复")
            assigned.remove(bill)
            t = tickets[bill]
            _need(t["stop"] and t["stop"] == trip["stop"] and t["units"] and
                  (t["kind"] == "AUTO") == (family == "PALLET") and
                  all(u["carrier"] == family for u in t["units"]), "同站同族或整票约束失败")
            ids.extend(u["id"] for u in t["units"])
        ops = sorted(loads[key])
        step = "LOAD" if family == "PALLET" else "FORM_LOAD"
        _need(ids == trip["units"] and 0 < len(ids) <= payload["params"]["truck"]["maxUnits"]
              and len(trip["placements"]) == len(ops) == len(ids), "车内单元清单、位数或作业数不符")
        _need(all(s == step for _, _, s in ops) and
              all(a[1] <= b[0] for a, b in zip(ops, ops[1:])), "装车工序类型或时序不符")
        yield trip, [units[i] for i in ids], ops
    _need(not assigned, "发运票未列入车次")


def _sweep(rows, unloading):
    # 反序退出时先移走本位，再与仍留车的每一位比较。两次计算各自维护障碍集。
    occupied = {r["unit"]: r["x"] for r in rows} if unloading else {}
    gaps = {}
    for r in reversed(rows) if unloading else rows:
        key = r["unit"]
        if unloading:
            del occupied[key]
        gaps[key] = {other: x - r["far"] for other, x in occupied.items()}
        if not unloading:
            occupied[key] = r["x"]
    return gaps


def _positions(truck, trip, units, ops):
    length, width, height = truck["mm"]
    door_w, door_h = truck["door_mm"]
    end, gap = truck["endMm"], truck["gapMm"]
    inset = truck.get("frontInsetMm")
    rows = []
    cursor = length - end
    for i, (u, placement, op) in enumerate(zip(units, trip["placements"], ops, strict=True), 1):
        key, x, y, z = placement
        dx, dy, dz = _dimensions(u["mm"], 3)
        _need(key == u["id"] and type(x) is int and type(y) in (int, float)
              and 2*y == width-dy and type(z) is int and z == 0, "非居中单排落地或装载身份不符")
        front = length - (x+dx)
        mm = dict(doorSideEach=(door_w-dy)/2, bodySideEach=y, doorTop=door_h-dz,
                  bodyTop=height-dz, floor=z, nominalFront=front, rear=x,
                  frontAfterInset=None if inset is None else front-inset,
                  sideEach=min(door_w, width)/2-dy/2, liftPlusTop=min(door_h, height)-dz)
        issues = []
        if x+dx != cursor:
            issues.append("ROW_SEQUENCE")
        if min(x, front) < end:
            issues.append("END_RESERVE")
        if min(mm["sideEach"], mm["liftPlusTop"]) < 0:
            issues.append("APERTURE")
        if inset is not None and front < inset:
            issues.append("FRONT_INTRUSION")
        rows.append(dict(trip=trip["id"], carrier=trip["carrier"], unit=key, loadRank=i,
                         unloadRank=len(units)+1-i, loadIntervalS=list(op[:2]), x=x, far=x+dx,
                         envelopeMm=list(u["mm"]), marginsMm=mm, issues=issues))
        cursor -= dx+gap
    incoming, outgoing = _sweep(rows, False), _sweep(rows, True)
    for r in rows:
        key, mm = r["unit"], r["marginsMm"]
        r["loadGapsMm"], r["unloadGapsMm"] = incoming[key], outgoing[key]
        _need(incoming[key] == outgoing[key], "反序卸出障碍集合不一致")
        mm["prior"] = min(incoming[key].values(), default=None)
        mm["forward"] = min([mm["nominalFront"]-(inset or 0), *incoming[key].values()])
        if mm["prior"] is not None and mm["prior"] < gap:
            r["issues"].append("PATH_BLOCKED" if mm["prior"] < 0 else "GAP_RESERVE")
    return rows


def _counts(rows):
    return dict(units=len(rows), trips=len({r["trip"] for r in rows}))


def _summary(rows):
    failed = [r for r in rows if r["issues"]]
    minimum = {k: min((r["marginsMm"][k] for r in rows if r["marginsMm"][k] is not None), default=None)
               for k in rows[0]["marginsMm"]} if rows else {}
    return dict(**_counts(rows), failed=_counts(failed), minimumMm=minimum,
                pairChecksPerDirection=sum(len(r["loadGapsMm"]) for r in rows))


def _probe(rows, axis, extra):
    # 各位独立试算。某车可能同时有临界位和越界位，越界车按唯一车号统计。
    gaps = [r["marginsMm"][axis]-extra for r in rows]
    return dict(extraMm=extra, minimumMm=min(gaps, default=None), touchingUnits=gaps.count(0),
                exceeded=_counts([r for r, g in zip(rows, gaps) if g < 0]))


def audit(payload, run):
    """Return (aggregate, controlled) for one whole result. No identifiers in aggregate.

    Invalid ledger joins or unsupported axes raise ValueError. A FAIL is a local
    geometry/row violation, not an estimate of subsequent reachable operations.
    """
    p = payload["params"]
    truck = p["truck"]
    length, _, _ = _dimensions(truck["mm"], 3)
    _dimensions(truck["door_mm"], 2)
    _need(length == 9600 and type(truck["maxUnits"]) is int and truck["maxUnits"] > 0
          and all(type(truck[k]) is int and truck[k] >= 0 for k in ("endMm", "gapMm"))
          and truck["endMm"] == p["endClearanceMm"], "9.6 米车型或留量配置不符")
    inset = truck.get("frontInsetMm")
    _need(inset is None or (type(inset) is int and 0 <= inset < length), "端壁内伸配置无效")
    rows = [r for args in _manifest(payload, run) for r in _positions(truck, *args)]
    summary = _summary(rows)
    summary.update(
        status=("FAIL" if summary["failed"]["units"] else "PASS") if rows else "NO_LOAD",
        scope="CENTERED_RIGID_ENVELOPE_NECESSARY_ONLY", release=False,
        truckMm=list(truck["mm"]), doorMm=list(truck["door_mm"]), frontInsetMm=inset,
        endMm=truck["endMm"], gapMm=truck["gapMm"],
        byCarrier={c: _summary([r for r in rows if r["carrier"] == c]) for c in CARRIERS},
        sensitivity={k: [_probe(rows, k, extra) for extra in values] for k, values in PROBES.items()},
        limits=[
            "按车上装载序号对应 LOAD 或 FORM_LOAD，卸出是假设反序，未观察实卸。",
            "仅检居中刚性物料外廓沿门法线平移，地板平齐，门全开，落位 z=0。接触计临界。",
            "sideEach 为单侧外扩，liftPlusTop 为抬升加上方附加高度，底部下伸不得超过抬升量。",
            "forward 为朝车头前伸，计已装货与端壁。未知内伸时仅给名义值。后端留量只检落位。",
            "敏感性逐项耗用几何净空，不保留额外安全间隙。nominalFront 试算总内伸，68 mm 仅教学参照。",
            "未验证实机、叉取、转弯、桥板、受力、稳定或固定，不能放行。"
        ])
    return summary, dict(positions=rows)
