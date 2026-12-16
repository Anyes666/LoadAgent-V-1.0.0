"""静态复核具内质量假设。件重按登记总重分摊，单件与皮重各自居中。"""
from math import hypot

from experiments.linyi_service import strip
from . import pack
from .archive import check


def _scope():
    return dict(assumption="APPORTIONED_MASS_AT_PIECE_CENTERS_AND_CENTERED_TARE",
                actualShape="UNKNOWN", actualStrength="UNKNOWN", actualMassDistribution="UNKNOWN",
                safetyCertified=False)


def _offsets(bill):
    """相对各具外廓中心的二倍静矩，单位 g·mm。未平移到车厢坐标。"""
    pack.verify(bill)
    result = []
    for u in bill["units"]:
        a, b, _ = u["mm"]
        dx, dy, _ = u["articleMm"]
        mass = u["tareG"]
        mx, my = mass*a, mass*b
        for _, g, _, x, y, _ in pack.pieces(bill, u):
            mass += g
            mx += g*(2*x+dx)
            my += g*(2*y+dy)
        check(mass == u["grossG"] and all(type(v) is int for v in (mass, mx, my)),
              "invalid unit moments")
        result.append((mx-mass*a, my-mass*b))
    return result


def _unit_stats(units, offsets):
    shifts = [hypot(x, y)/(2*u["grossG"]) for u, (x, y) in zip(units, offsets, strict=True)]
    return dict(checkedUnits=len(units), checkedPieces=sum(u["pieces"] for u in units),
                offsetUnits=sum(s > 0 for s in shifts), maxUnitShiftMm=max(shifts, default=None))


def _project(units, offsets, positions, truck):
    baseline = strip.projected(units, truck, positions)
    uniform = {k: baseline[k] for k in ("xMm", "yMm", "dxMm", "dyMm", "centered")}
    length, width, _ = truck["mm"]
    mass = mx = my = delta_x = delta_y = 0
    for u, (sx, sy), (_, x, y, _) in zip(units, offsets, positions, strict=True):
        g = u["grossG"]
        mass += g
        mx += g*(2*x + u["mm"][0]) + sx
        my += g*(2*y + u["mm"][1]) + sy
        delta_x += sx
        delta_y += sy
    # 纵向 20% 至 80%，横向偏移至多 200 mm。判定前不取整。
    den = 2*mass
    centered = (length*den <= 5*mx <= 4*length*den and abs(my-width*mass) <= 200*den)
    piece = dict(xMm=mx/den, yMm=my/den, dxMm=(mx-length*mass)/den,
                 dyMm=(my-width*mass)/den, centered=centered)
    return dict(beforeUnits=len(units), aboardG=mass, uniform=uniform, piece=piece,
                shiftMm=hypot(delta_x, delta_y)/den, flipped=centered != uniform["centered"])


def summary(bills, truck):
    """每个源模板仅计一次。排位失败的票保留装具统计，不进入投影比较。"""
    seen = set()
    units, offsets, shifts = [], [], []
    no_recipe = form = rejected = checked = shifted = 0
    uniform_pass = piece_pass = lost = gained = 0
    for bill in bills:
        check(bill["id"] not in seen, "duplicate template")
        seen.add(bill["id"])
        cargo = bill["units"]
        if not cargo or bill["kind"] == "FORM":
            pack.verify(bill)
            no_recipe += not cargo
            form += bool(cargo)
            continue
        delta = _offsets(bill)
        checked += 1
        shifted += any(x or y for x, y in delta)
        units.extend(cargo)
        offsets.extend(delta)
        # loading.plan 会丢弃投影未通过的单票，必须还原被筛掉之前的固定排位。
        raw = strip.pack(cargo, truck)
        if raw is None:
            check(not bill["solo"], "solo layout mismatch")
            rejected += 1
            continue
        pos = strip.center_block(cargo, truck, raw["placements"])
        leg = _project(cargo, delta, pos, truck)
        before, after = leg["uniform"]["centered"], leg["piece"]["centered"]
        check(before == bill["solo"], "solo projection mismatch")
        uniform_pass += before
        piece_pass += after
        lost += before and not after
        gained += after and not before
        shifts.append(leg["shiftMm"])
    return dict(**_scope(), **_unit_stats(units, offsets), bills=len(seen),
                noRecipeBills=no_recipe, formBills=form, checkedBills=checked,
                billsWithOffsetUnits=shifted, layoutRejectedBills=rejected,
                projectedBills=len(shifts), uniformPassBills=uniform_pass,
                piecePassBills=piece_pass, passToFailBills=lost, failToPassBills=gained,
                maxSoloShiftMm=max(shifts, default=None))


def verify_trip(bills, placements, truck):
    """按 D1 装车顺序绑定模板和事件。逐段用到站卸货前原位前缀，不计算空车。"""
    stops = [b["stop"] for b in bills]
    check(stops and None not in stops and stops == sorted(stops, reverse=True)
          and len({b["lane"] for b in bills}) == 1, "invalid stop order or lane")
    check(len({b["id"] for b in bills}) == len(bills), "duplicate template")
    check(len(placements) == sum(len(b["units"]) for b in bills), "placement count")
    units, offsets, positions, ends = [], [], [], []
    orders = set()
    for i, bill in enumerate(bills):
        check(bill["units"] and bill["kind"] != "FORM", "no verifiable piece recipe")
        offsets.extend(_offsets(bill))
        # D1 的 order_id 使用流序号，原模板可由 template_id 独立核对。
        order = placements[len(units)]["order_id"]
        check(isinstance(order, str) and order.strip() and order not in orders, "invalid order")
        orders.add(order)
        for j, u in enumerate(bill["units"], 1):
            p = placements[len(units)]
            check(p["order_id"] == order and p["unit_id"] == f"{order}:{j}"
                  and p["template_id"] == u["id"] and p["mm"] == u["mm"]
                  and p["carrier"] == u["carrier"] and p["mass_g"] == u["grossG"]
                  and p["first"] == u["first"] and p["last"] == u["last"]
                  and p["lift_mm"] == u["liftMm"], "placement identity")
            units.append(u)
            positions.append([u["id"], p["x_mm"], p["y_mm"], p["z_mm"]])
        if i+1 == len(stops) or stops[i+1] != stops[i]:
            ends.append(len(units))
    raw = strip.pack(units, truck)
    check(raw and positions == strip.center_block(units, truck, raw["placements"]),
          "fixed layout mismatch")
    legs = [_project(units[:n], offsets[:n], positions[:n], truck) for n in reversed(ends)]
    return dict(**_scope(), **_unit_stats(units, offsets), bills=len(bills),
                legCount=len(legs), legs=legs, flippedLegs=sum(s["flipped"] for s in legs),
                allUniformCentered=all(s["uniform"]["centered"] for s in legs),
                allPieceCentered=all(s["piece"]["centered"] for s in legs),
                maxLegShiftMm=max(s["shiftMm"] for s in legs))
