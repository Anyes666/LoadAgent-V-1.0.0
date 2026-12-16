"""Independent LY-ECO cash witness for the frozen 30-day EXT and LOCAL exports.

Only Python's standard library is needed. Event timestamps and job declarations
are inputs. This checks their accounting implications, without replaying queues,
establishing physical feasibility or valuing unknown penalties.
"""
from math import prod


_DAY = 86400
_SHIFT = 28800
_WAIT = ("preWait", "readyWait", "postWait")
_SUM = ("qty", "grams", "cube", "net", "gross", "paidS", "packing", "transfer",
        *_WAIT, "price")
_MATERIAL = {"LOOSE": 300, "BUNDLE": 500, "SKID": 3500, "FRAME": 3500}
_ROLES = {"REVIEW", "TECH", "INSPECTOR", "PORTER", "EXPERT", "ISOTECH", "HAND", "CARRIER"}


def _check(condition, label):
    if not condition:
        raise ValueError(label)


def _equal(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(_equal(a, e) for a, e in zip(actual, expected))
    return actual == expected


def _fields(record, label, **expected):
    for field, value in expected.items():
        _check(_equal(record[field], value), f"{label}.{field}")


def _natural(value, label, minimum=0):
    _check(type(value) is int and value >= minimum, label)
    return value


def _quote(cube, grams, rate):
    # Compare volume and mass at 3.2 m³/t before rounding this ticket.
    whole, remainder = divmod(max(cube, 3200 * grams) * rate[0], rate[1] * 3_200_000_000)
    return whole + int(2 * remainder >= rate[1] * 3_200_000_000)


def _wait(seconds):
    return -(-_natural(seconds, "wait") // 18)  # 200 fen per hour, separately per stage


def _recipe(route, p, template, prepared, rate):
    raw = [_natural(p["declaredMm3"], "volume", 1), _natural(p["weightG"], "weight", 1), 1]
    _fields(p, "profile", raw=raw)
    _natural(p["pieces"], "pieces", 1)
    _fields(template, "template", net=p["netFreightFen"], stop=p["stop"])
    book, packing = raw, 0
    if prepared:
        units = p["units"]
        _check(bool(units), "empty packaging")
        for unit in units:
            _check(len(unit["mm"]) == 3, "package dimensions")
            for side in unit["mm"]:
                _natural(side, "package dimension", 1)
            _fields(unit, "package", grossG=_natural(unit["netG"], "net mass") +
                    _natural(unit["tareG"], "tare"))
        _fields(p, "package total", pieces=sum(u["pieces"] for u in units),
                weightG=sum(u["netG"] for u in units))
        book = [sum(prod(u["mm"]) for u in units), sum(u["grossG"] for u in units), 1]
        _fields(p, "profile", packed=book)
        packing = len(units) * _MATERIAL[p["kind"]]
        _fields(template, "template", v=book[0], g=book[1], pack=packing)
    _fields(route, "job plan", book=book, raw=raw)
    jobs = route["jobs"]
    _check([j["op"] for j in jobs[:2]] == ["UNLOAD", "SCAN"] and
           jobs[-1]["op"] == "HANDOFF", "job sequence")
    paid = sum(_natural(j["seconds"], "job duration", 1) * sum(r in _ROLES for r in j["roles"])
               for j in jobs)
    handoff = jobs[-1]["seconds"]
    if prepared:
        _fields(template, "template", paid=paid - handoff)
    charges = dict(book=book, price=_quote(*book[:2], rate), packing=packing, paidS=paid, work=handoff)
    return charges, sum(j["seconds"] for j in jobs[:2]), sum(j["seconds"] for j in jobs[2:-1])


def _ticket(row, index, when, profile, first, prepared, recipe):
    label = f"ticket {index}"
    charges, inbound, processing = recipe
    day = when // _DAY
    _check(0 <= day < 30, "arrival day")
    for k in ("unload", "scan", "ready", "call", "bus", "pool"):
        _natural(row[k], label + "." + k)
    for k in ("net", "gross"):
        _check(type(row[k]) is int, label + "." + k)
    _check(when <= row["unload"] and row["unload"] + inbound <= row["scan"] and
           row["scan"] + processing <= row["ready"] <= row["call"], label + ".clock")
    if prepared:
        _check(row["call"] >= day * _DAY + 100800, label + ".call")
    handover = row["call"] + charges["work"]
    cutoff = handover - handover % 14400 + 14400
    departure = cutoff + 7200
    limit = row["scan"] + 172800
    _fields(row, label, i=index, arrival=when, day=day, first=first, prepared=prepared,
            base=profile["id"], lane=profile["lane"], point=profile["stop"], kind=profile["kind"],
            channel=profile["channel"], risk=profile["risk"], qty=profile["pieces"],
            grams=profile["weightG"], cube=profile["declaredMm3"], gross=profile["freightFen"],
            net=profile["netFreightFen"], handover=handover, cutoff=cutoff, exit=departure,
            limit=limit, late=departure > limit, penalty=None, trip=-1, transfer=2000,
            preWait=_wait(row["unload"] - when), readyWait=_wait(row["call"] - row["ready"]),
            postWait=_wait(departure - handover), **charges)


def _buses(rows, other, buses):
    """Keep each manifest and its work fixed. Substitute only ticket prices."""
    seen = bytearray(len(rows))
    floors = dict(topup=0, topup60=0, topup0=0)
    crossed = 0
    for index, bus in enumerate(buses):
        label = f"bus {index}"
        stop, channel, tier = bus["poolKey"].split("/")
        _check(bool(bus["ids"]) and tier in ("N", "L"), label)
        cut = _natural(bus["cut"], label + ".cut")
        start = cut + 415
        grams = cube = net = gross = qty = price = alternative = 0
        for i in bus["ids"]:
            _check(type(i) is int and 0 <= i < len(rows) and not seen[i], label + ".membership")
            seen[i] = 1
            row = rows[i]
            _fields(row, label, bus=index, pool=bus["pool"], point=stop, cutoff=cut,
                    loadStart=start, loadEnd=start + row["work"])
            _check(channel == (row["risk"] if row["channel"] == "ISO" else row["channel"]),
                   label + ".channel")
            start += row["work"]
            grams += row["book"][1]
            cube += row["book"][0]
            net += row["net"]
            gross += row["gross"]
            qty += row["qty"]
            price += row["price"]
            alternative += other[i]["price"]
        work = start - cut - 415
        load = [grams, cube, len(bus["ids"]), work, 0]
        _check(len(bus["cap"]) == 5 and all(v <= _natural(c, label + ".cap")
                                            for v, c in zip(load, bus["cap"])), label + ".load")
        labor = 2 * (45 + work)
        extra = labor + 12000
        margin = price - extra
        fee = 730000 if tier == "L" else 823048
        _fields(bus, label, bus=index, departure=cut + 7200, load=load, qty=qty, net=net, gross=gross,
                purchase=price, labor=labor, vehicleWait=12000, extra=extra, inc=margin,
                topup=max(0, -margin), fullFee=fee, minBase=max(0, 300000 - margin),
                minOther=max(0, 300000 + fee - margin), requiredPrior=max(0, 300000 - max(0, margin)))
        for name, waiting in (("topup", 12000), ("topup60", 6000), ("topup0", 0)):
            floors[name] += max(0, labor + waiting - price)
        crossed += max(0, extra - alternative)
    _check(all(seen), "unassigned ticket")
    return floors, crossed


def _payroll(last_handover):
    end = max(30 * _DAY, last_handover)
    shifts = -(-end // _SHIFT)
    return dict(lastLocal=end, shifts=shifts, salary=shifts * _SHIFT * 29)


def _account(rows, buses, floors):
    totals = {k: sum(row[k] for row in rows) for k in _SUM}
    totals.update(n=len(rows), prepared=sum(row["prepared"] for row in rows), buses=len(buses),
                  **floors, **_payroll(max(row["handover"] for row in rows)))
    _check(totals["paidS"] <= totals["salary"], "labor exceeds payroll")
    waits = sum(totals[k] for k in _WAIT)
    fixed = totals["salary"] + totals["packing"] + totals["transfer"]
    cost = fixed + waits + totals["price"] + floors["topup"]
    profit = totals["net"] - cost
    _check(profit == sum(b["net"] - max(b["purchase"], b["extra"]) for b in buses) - fixed - waits,
           "cash mismatch")
    p0 = profit + floors["topup"] - floors["topup0"]
    return dict(totals, cost=cost, profit=profit, directOnly=profit + totals["salary"] - totals["paidS"],
                noPost=profit + totals["postWait"], noTicketWait=profit + waits, noWait=p0 + waits,
                profit60=profit + floors["topup"] - floors["topup60"], profit0=p0)


def _split(base, changed, first_only, second_only):
    # Sum both orders of change. Each resulting integer counts half-fen.
    return (first_only - base + changed - second_only, second_only - base + changed - first_only)


def _verify(ext, local, ext_buses, local_buses, model, ps, rate):
    n = len(ps)
    _check(len(ext) == len(local) == len(model["stream"]) > 0, "stream size")
    _check(len(model["plain"]) == n * 2 and len(model["templates"]) == n > 0, "template size")
    _check(len(rate) == 2 and all(type(v) is int and v > 0 for v in rate), "rate")
    _fields(model["rules"], "rules", window=14400, delay=7200, deadline=172800, target=300000,
            gate=45, dock=415)
    _check(set(model["rules"]["roles"]) == _ROLES and
           sum(model["resources"]["pools"][r] for r in _ROLES) == 29, "roles")
    out = {group + "_" + k: 0 for group in ("prepared", "others") for k in _WAIT}
    orders = set()
    recipes = {}
    weight_only = volume_only = 0
    for i, (arrival, t) in enumerate(model["stream"]):
        _natural(arrival, "arrival")
        _check(_natural(t, "template index") < 2 * n, "template index")
        p, template = ps[t % n], model["templates"][t % n]
        prepared = str(t) in model["bulk"]
        _check(prepared == (t < n and template["eligible"] is True), "eligibility")
        a, b = ext[i], local[i]
        order = a["order"]
        _check(isinstance(order, str) and order and order == b["order"] and order not in orders,
               "order identity")
        orders.add(order)
        for row, made in ((a, False), (b, prepared)):
            key = (t, made)
            if key not in recipes:
                plan = model["bulk"][str(t)] if made else model["plain"][t]
                recipes[key] = _recipe(plan, p, template, made, rate)
            _ticket(row, i, arrival, p, t < n, made, recipes[key])
        for k in _WAIT:
            out[("prepared_" if prepared else "others_") + k] += b[k] - a[k]
        weight_only += _quote(a["book"][0], b["book"][1], rate)
        volume_only += _quote(b["book"][0], a["book"][1], rate)
    e_floor, e_l = _buses(ext, local, ext_buses)
    l_floor, l_e = _buses(local, ext, local_buses)
    e, l = _account(ext, ext_buses, e_floor), _account(local, local_buses, l_floor)
    for prefix, ledger in (("ext_", e), ("local_", l)):
        out.update({prefix + k: value for k, value in ledger.items()})
    out["grams2"], out["cube2"] = _split(e["price"], l["price"], weight_only, volume_only)
    out["price2"], out["group2"] = _split(e["topup"], l["topup"], e_l, l_e)
    out.update(topupExtGroupLocalPrice=e_l, topupLocalGroupExtPrice=l_e,
               profitDelta=l["profit"] - e["profit"], costDelta=l["cost"] - e["cost"])
    _check(out["profitDelta"] == -out["costDelta"], "income mismatch")
    return out


def verify_ledger(ext, local, ext_buses, local_buses, model, ps, rate):
    """Verify the complete DEV pair, raising ValueError on mismatch.

    ext_/local_ amounts are fen. Deltas are LOCAL minus EXT. grams2 and cube2
    split the purchase delta, price2 and group2 the top-up delta, in half-fen.
    noPost removes post-handover ticket wait, noTicketWait all ticket wait,
    noWait also removes the vehicle waiting allowance from the carrier floor.
    """
    try:
        _check(len(ext) == 41334 and len(ps) == 1399 and len(model["bulk"]) == 197, "DEV scope")
        _check(_equal(rate, [753730100000, 32905377]), "DEV rate")
        return _verify(ext, local, ext_buses, local_buses, model, ps, rate)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("invalid ledger structure") from exc
