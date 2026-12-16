"""Independently check one successful LY-LOAD-1.0 coordinate receipt."""
from math import prod
from typing import NamedTuple


_STACK = {"D60": (2, 60_000), "D120": (2, 120_000),
          "T120": (3, 120_000), "RT": (3, 120_000)}


def _check(ok, reason):
    if not ok:
        raise ValueError("layout witness: " + reason)


def _ints(values, minimum=1):
    return all(type(x) is int and x >= minimum for x in values)


class _Unit(NamedTuple):
    ticket: int
    seq: int
    x: int
    y: int
    z: int
    a: int
    b: int
    h: int
    g: int
    row: int
    # Doubled mass moments relative to the centre of the support face.
    dx: int
    dy: int
    mz: int
    stackable: bool
    pieces: int
    seconds: int


def _contents(obj, recipe, quotient, remainder):
    """Walk occupied grid cells, including a partial last row or layer."""
    a, b, h = obj["mm"]
    l, w, d = obj["articleMm"]
    nx, ny, nz = obj["grid"]
    n, tare = obj["pieces"], obj["tareG"]
    _check(_ints((a, b, h, l, w, d, nx, ny, nz, n, tare, obj["netG"], obj["grossG"],
                  obj["first"], obj["last"], obj["declaredMm3"], obj["liftMm"],
                  recipe["baseMm"], recipe["tareG"], *recipe["grid"], *recipe["mm"])),
           "unit measurements")
    bottom = recipe["baseMm"] - 20
    _check(obj["articleMm"] == recipe["mm"] and obj["grid"][:2] == recipe["grid"][:2]
           and nz <= recipe["grid"][2] and (nz - 1) * nx * ny < n <= nz * nx * ny
           and 0 <= bottom <= h - nz * d and nx * l <= a and ny * w <= b
           and tare == recipe["tareG"] and obj["liftMm"] == 85, "grid, tare or lift")
    # Tare is centred. Horizontal offsets from the centre cancel on a full
    # uniform layer. The first remainder pieces of the *ticket* weigh 1 g more.
    x = y = z = net = dx = dy = 0
    mz = tare * h
    for ordinal in range(obj["first"], obj["last"] + 1):
        grams = quotient + (ordinal <= remainder)
        net += grams
        dx += grams * l * (2 * x + 1 - nx)
        dy += grams * w * (2 * y + 1 - ny)
        mz += grams * (2 * bottom + (2 * z + 1) * d)
        x += 1
        if x == nx:
            x = 0
            y += 1
            if y == ny:
                y = 0
                z += 1
    _check(net == obj["netG"] and net + tare == obj["grossG"], "piece allocation")
    return dx, dy, mz


def _read(lines, positions, mode):
    seen = set()
    cursor = 0
    for ticket, p, record in lines:
        kind, recipe, units = p["kind"], p["recipe"], p["units"]
        count, weight = p["pieces"], p["weightG"]
        _check(_ints((ticket,), 0) and ticket not in seen and units
               and _ints((count, weight, p["declaredMm3"])) and weight >= count,
               "ticket identity or quantity")
        seen.add(ticket)
        single = count == len(units) == 1
        gate = {"LOOSE": "L1" if single else "LM", "BUNDLE": "B1" if single else "BM",
                "SKID": "K", "FRAME": "F"}[kind]
        _check(_ints((record["units"], record["pieces"], record["weightG"],
                      record["declaredMm3"], record["tareG"])) and _ints(p["packed"])
               and record["cohort"] == "STRICT" and record["gate"] == gate
               and record["kind"] == kind and record["units"] == len(units)
               and record["pieces"] == count and record["weightG"] == weight
               and record["declaredMm3"] == p["declaredMm3"], "ticket evidence")
        _check(recipe["orientation"] == "XYZ" and recipe["crossUnitStack"] is False
               and recipe["crossOrderStack"] is False and p["actualRestraint"] is None
               and record["topProhibited"] is recipe["topProhibited"] is (recipe["grid"][2] == 1),
               "recipe scope")
        bare = (mode["box"] == "C36" and gate == "L1"
                or mode["box"] == "C65" and gate in ("L1", "B1"))
        stackable = not bare and kind in ("LOOSE", "BUNDLE") and not recipe["topProhibited"]
        quotient, remainder = divmod(weight, count)
        consumed = declared = packed = tare = 0
        for seq, obj in enumerate(units):
            n = obj["pieces"]
            _check(obj["first"] == consumed + 1 and obj["last"] == consumed + n <= count
                   and obj["carrier"] == kind, "ticket continuity or carrier")
            dx, dy, mz = _contents(obj, recipe, quotient, remainder)
            consumed += n
            declared += obj["declaredMm3"]
            packed += prod(obj["mm"])
            tare += obj["tareG"]
            a, b, h = obj["mm"]
            g = obj["grossG"]
            if bare:
                a, b, h = obj["articleMm"]
                _check(declared <= a * b * h < packed, "bare carton volume")
                g = weight
                dx, dy, mz = 0, 0, g * h
            if mode["turn"]:
                a, b, dx, dy = b, a, -dy, dx
            pos = positions[cursor]
            cursor += 1
            _check(isinstance(pos, list) and len(pos) == 10 and _ints(pos, 0)
                   and pos[:2] == [ticket, seq] and pos[5:9] == [a, b, h, g], "unit log")
            times = obj["times"].values()
            _check(times and _ints(times, 0), "unit work")
            yield _Unit(*pos, dx, dy, mz, stackable, n, sum(times))
        _check(consumed == count and declared == p["declaredMm3"] <= packed
               and p["packed"] == [packed, weight + tare, 1] and record["tareG"] == tare,
               "whole ticket totals")
    _check(cursor == len(positions) > 0, "missing or extra units")


def _columns(units, mode, ceiling):
    """Read adjacent observed contacts. A floor break must be justified."""
    pile = []
    for u in units:
        if pile:
            floor, top = pile[0], pile[-1]
            height = top.z + top.h
            fits = (floor.ticket == u.ticket and floor.stackable and u.stackable
                    and (floor.a, floor.b) == (u.a, u.b) and len(pile) < mode["layers"]
                    and height + u.h <= min(ceiling - 85, 3 * min(u.a, u.b))
                    and sum(v.g for v in pile[1:]) + u.g <= mode["topG"])
            if u.z:
                _check(fits and u.z == height and (u.x, u.y, u.row) == (floor.x, floor.y, floor.row),
                       "stack contact or capacity")
            else:
                _check(not fits, "skipped feasible stack")
                yield pile
                pile = []
        else:
            _check(u.z == 0, "floating first unit")
        _check(u.z + u.h <= 3 * min(u.a, u.b) and u.z + u.h + 85 <= ceiling,
               "column ratio or door height")
        pile.append(u)
    if pile:
        yield pile


def _floor(floor, length, width, edge, start, parallel):
    """Check clear swept paths and infer row breaks directly from coordinates."""
    area = expanded = rows = 0
    lane = width - 2 * edge
    for i, u in enumerate(floor):
        _check(150 <= u.x and u.x + u.a <= length - 150
               and edge <= u.y and u.y + u.b <= width - edge, "end or door side clearance")
        # When u moves in, and when it comes out in reverse order, only the
        # prefix and the preloaded block remain. The rear door is at x=0.
        for j in range(i):
            old = floor[j]
            _check(u.x + u.a + 50 <= old.x or u.y + u.b + 50 <= old.y
                   or old.y + old.b + 50 <= u.y, "swept path")
        if i == 0 or u.x != head.x:
            if i:
                _check(width - end - head.y in (0, 1) and u.x + u.a + 50 == head.x,
                       "row spacing or centring")
                _check(not parallel or u.a > head.a or end - head.y + 50 + u.b > lane,
                       "premature row break")
            head = u
            rows += 1
        else:
            _check(parallel and u.a <= head.a and u.y == end + 50, "row geometry")
        _check(u.row == rows - 1, "row index")
        end = u.y + u.b
        area += u.a * u.b
        expanded += (u.a + 50) * (u.b + 50)
    _check(width - end - head.y in (0, 1), "last row centring")
    far, near = floor[0].x + floor[0].a, floor[-1].x
    _check(length - far - near in (0, 1) if start is None else far + 50 == start,
           "longitudinal centring or preload gap")
    _check(expanded <= (length - 250) * (lane + 50), "expanded footprint")
    return far - near, rows, area


def _balance(g, x, y, length, width):
    _check(5 * abs(x - g * length) <= 3 * g * length and abs(y - g * width) <= 400 * g,
           "centre of mass outside allowed band")


def _audit(lines, mode, truck, summary, positions, base):
    code = mode["code"]
    _check(code in ("S", "P", "R", "C36", "C65", *_STACK) and _ints((mode["layers"], mode["topG"]), 0)
           and mode["parallel"] is (code != "S") and mode["turn"] is (code in ("R", "RT"))
           and mode["box"] == (code if code in ("C36", "C65") else "OLD")
           and (mode["layers"], mode["topG"]) == _STACK.get(code, (1, 0)), "scenario")
    _check(summary["code"] == "OK" and summary["restraint"] == "UNKNOWN"
           and summary["operational"] is False, "receipt scope")
    length, width, roof = truck["mm"]
    door, ceiling = truck["door_mm"]
    _check(truck["source"] == "CONTRACT" and _ints((length, width, roof, door, ceiling,
               truck["payload_g"], truck["limit_mm3"])) and door <= width and ceiling <= roof
           and (width - door) % 2 == 0, "vehicle")
    edge = (width - door) // 2 + 50
    start = None
    mass = cube = mx = my = 0
    if base is not None:
        start, y, z = base["xyz"]
        a, b, h = base["mm"]
        mass = base["grams"]
        _check(_ints((start, y, z), 0) and _ints((a, b, h, mass)) and z == 0
               and start >= 150 and start + a <= length - 150 and edge <= y
               and y + b <= width - edge and h <= ceiling, "preload envelope")
        cube = a * b * h
        mx, my = mass * (2 * start + a), mass * (2 * y + b)
        _balance(mass, mx, my, length, width)

    floor = []
    pieces = seconds = dx = dy = levels = 0
    exceeded = critical = floor_alert = upper_alert = heaviest = 0
    for pile in _columns(_read(lines, positions, mode), mode, ceiling):
        bottom = pile[0]
        floor.append(bottom)
        g = ex = ey = mz = 0
        for u in reversed(pile):
            # Descend one contact at a time, translating everything above it.
            _check(g <= mode["topG"], "total mass above interface")
            mz += u.mz + 2 * g * u.h
            g += u.g
            ex += u.dx
            ey += u.dy
            front = 5 * (g * u.a - ex) - 4 * mz
            other = 2 * min(g * u.a + ex, g * u.b - abs(ey)) - mz
            # Signs alone distinguish unstable, critical and positive margins.
            sign = min(front, other)
            if sign <= 0:
                exceeded += sign < 0
                critical += sign == 0
                floor_alert += u.z == 0
                upper_alert += u.z > 0
            levels += 1
            pieces += u.pieces
            seconds += u.seconds
            cube += u.a * u.b * u.h
        heaviest = max(heaviest, g)
        mass += g
        mx += g * (2 * bottom.x + bottom.a)
        my += g * (2 * bottom.y + bottom.b)
        dx += ex
        dy += ey
    _check(mass <= truck["payload_g"] and cube <= truck["limit_mm3"], "vehicle capacity")
    depth, rows, area = _floor(floor, length, width, edge, start, mode["parallel"])
    _balance(mass, mx, my, length, width)
    _balance(mass, mx + dx, my + dy, length, width)
    # Front acceleration dominates. All masses are positive, so each column
    # reaches its greatest sliding demand at the floor. Base restraint is unknown.
    forces = [-(-heaviest * 981 * k // 500_000) for k in (3, 2, 1)]
    pressure = [levels, exceeded, critical, floor_alert, upper_alert, *forces]
    cg = [mass, mx, my, mx + dx, my + dy]
    _check(summary["cg"] == cg and _ints(summary["cg"]), "mass moments")
    _check(summary["pressure"] == pressure and _ints(summary["pressure"], 0), "interface demand")
    expected = dict(depth=depth, rows=rows, columns=len(floor), stacked=levels - len(floor),
                    turned=levels if mode["turn"] else 0, units=levels, mass=mass, cube=cube,
                    seconds=seconds, area=area)
    for key, value in expected.items():
        _check(type(summary[key]) is int and summary[key] == value, key)
    return pieces


def audit(lines, mode, truck, summary, positions, base=None) -> int:
    """Return the checked piece count, excluding the optional uniform preload."""
    try:
        return _audit(lines, mode, truck, summary, positions, base)
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("layout witness: incomplete or malformed receipt") from exc
