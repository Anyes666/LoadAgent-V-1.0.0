"""Independent single-layer fixture audit for the LY-WH-1.0 integer piece model."""
from collections import Counter
from itertools import combinations
import json
from math import prod
from pathlib import Path


_CONFIG = Path(__file__).resolve().parents[1] / "linyi_warehouse" / "carriers.json"
_SPECS = json.loads(_CONFIG.read_text(encoding="utf-8"))["carriers"]
_PI_NUM, _PI_DEN = 3_141_592, 4_000_000  # Lower bound of pi/4 for solid cylinders.


def _positive(*values):
    return all(type(value) is int and value > 0 for value in values)


def _vector(values, size, minimum):
    return (isinstance(values, (list, tuple)) and len(values) == size
            and all(type(value) is int and value >= minimum for value in values))


def _piece_share(total, count, index):
    quotient, remainder = divmod(total, count)
    return quotient + int(index <= remainder)


def _box_capacity(carrier, article):
    volume = prod(article)
    if carrier == "DRUM":
        return volume * _PI_NUM // _PI_DEN if article[0] == article[1] else None
    if carrier == "COIL":
        return volume * _PI_NUM // _PI_DEN if article[0] == article[2] else None
    return volume


def _intersects(first, second, length, width):
    # Touching edges are excluded from intersection; minimum spacing is checked separately.
    return abs(first[0] - second[0]) < length and abs(first[1] - second[1]) < width


def _project(placements, deck, tare, cols):
    # The aggregate fixture tare, including any extra hardware, is present at the bottom centre.
    length, width = deck
    moments = [tare * length, tare * width, 0]  # Twice each first moment, in g mm.
    mass = tare
    steps = []
    for i, piece in enumerate(placements, 1):
        mass += piece["weightG"]
        for axis, coordinate in enumerate(piece["centerTimes2Mm"]):
            moments[axis] += piece["weightG"] * coordinate
        divisor = 2 * mass
        margins = [moments[0], divisor * length - moments[0],
                   moments[1], divisor * width - moments[1]]
        steps.append(dict(placed=i, partialRow=i % cols != 0, grossG=mass,
                          centroidMm=[value / divisor for value in moments],
                          transverseOffsetMm=(moments[1] - mass * width) / divisor,
                          minMarginMm=min(margins) / divisor,
                          insideDeckProjection=min(margins) > 0))
    return steps


def _unit(ticket, unit, ticket_issues):
    carrier = unit.get("carrier")
    spec = _SPECS.get(carrier) if isinstance(carrier, str) else None
    issues = list(ticket_issues)
    piece_count = unit.get("pieces")
    result = dict(carrier=carrier if spec else "UNKNOWN", pieces=piece_count if _positive(piece_count) else 0,
                  issues=issues, placements=[],
                  projectionSteps=[], finalProjection=None)
    if spec is None:
        issues.append("UNKNOWN_CARRIER")
        return result

    first, last = unit.get("first"), unit.get("last")
    tare, net, gross, declared = (unit.get(key) for key in ("tareG", "netG", "grossG", "declaredMm3"))
    quantities_ok = _positive(piece_count, first, last, tare, net, gross, declared)
    if not quantities_ok:
        issues.append("UNIT_QUANTITIES")
    if quantities_ok and net + tare != gross:
        issues.append("GROSS_CONSERVATION")
    if quantities_ok and max(gross, net + tare) > spec["max_gross_g"]:
        issues.append("UNIT_GROSS_LIMIT")

    outer, article = unit.get("mm"), unit.get("articleMm")
    origin, pitch, cols = (unit.get(key) for key in ("gridOriginMm", "gridPitchMm", "gridCols"))
    geometry_ok = _vector(outer, 3, 1) and _vector(article, 3, 1)
    grid_ok = _vector(origin, 2, 0) and _vector(pitch, 2, 1) and _positive(cols)
    if not geometry_ok:
        issues.append("ENVELOPE_FIELDS")
    if not grid_ok:
        issues.append("GRID_FIELDS")
    if _positive(piece_count) and piece_count > spec["max_pieces"]:
        issues.append("CARRIER_PIECE_CAPACITY")
    if not (quantities_ok and geometry_ok and grid_ok):
        return result

    length, width, height = outer
    piece_length, piece_width, piece_height = article
    base = spec["deck_mm"][2]
    edge, gap = spec["edge_mm"], spec["gap_mm"]
    net_height = height - base - spec["cap_mm"]
    capacity = _box_capacity(carrier, article)
    clearances = [max(0, 1 + (side - edge - size - start) // step)
                  for side, size, start, step in zip(outer[:2], article[:2], origin, pitch, strict=True)]
    grid_capacity = clearances[0] * min(cols, clearances[1])
    result.update(articleMm=list(article), deckMm=[length, width],
                  netHeightMm=net_height, gridCapacity=grid_capacity, pieceCapacityMm3=capacity)
    if height > spec["max_height_mm"] or piece_height > net_height:
        issues.append("NET_HEIGHT")
    if capacity is None:
        issues.append("EQUIVALENT_SHAPE")
    if any(step < size + gap for step, size in zip(pitch, article[:2], strict=True)):
        issues.append("GRID_PITCH")
    if cols > piece_count or ((piece_count - 1) // cols >= clearances[0]
                              or min(cols, piece_count) > clearances[1]):
        issues.append("GRID_CAPACITY")
    n = ticket.get("pieces")
    if not (_positive(n) and first <= last <= n and last - first + 1 == piece_count):
        issues.append("PIECE_RANGE")
        return result
    if "TICKET_QUANTITIES" in issues or "CARRIER_PIECE_CAPACITY" in issues:
        return result

    placements = result["placements"]
    for offset, idx in enumerate(range(first, last + 1)):
        row, col = divmod(offset, cols)
        x, y = (origin[0] + row * pitch[0], origin[1] + col * pitch[1])
        placements.append(dict(piece=idx, row=row + 1, column=col + 1, originMm=[x, y, base],
                               centerTimes2Mm=[2 * x + piece_length, 2 * y + piece_width,
                                                2 * base + piece_height],
                               weightG=_piece_share(ticket["weightG"], n, idx),
                               declaredMm3=_piece_share(ticket["declaredMm3"], n, idx)))
    bounds = [min(x, y, length - x - piece_length, width - y - piece_width)
              for x, y, _ in (p["originMm"] for p in placements)]
    result["minEdgeMm"] = min(bounds)
    if result["minEdgeMm"] < edge:
        issues.append("EDGE_CLEARANCE")
    if any(_intersects(a["originMm"], b["originMm"], piece_length, piece_width)
           for a, b in combinations(placements, 2)):
        issues.append("PIECE_OVERLAP")
    if any(p["weightG"] > spec["max_piece_g"] for p in placements):
        issues.append("PIECE_MASS_LIMIT")
    if capacity is not None and any(p["declaredMm3"] > capacity for p in placements):
        issues.append("PIECE_VOLUME_CAPACITY")
    expected_net = sum(p["weightG"] for p in placements)
    if expected_net != net or sum(p["declaredMm3"] for p in placements) != declared:
        issues.append("PIECE_ALLOCATION")
    if expected_net + tare > spec["max_gross_g"] and "UNIT_GROSS_LIMIT" not in issues:
        issues.append("UNIT_GROSS_LIMIT")

    steps = _project(placements, (length, width), tare, cols)
    if any(not step["insideDeckProjection"] for step in steps):
        issues.append("DECK_PROJECTION")
    result.update(projectionSteps=steps, finalProjection=steps[-1], partialRow=steps[-1]["partialRow"],
                  minProjectedMarginMm=min(step["minMarginMm"] for step in steps),
                  maxTransverseOffsetMm=max(abs(step["transverseOffsetMm"]) for step in steps),
                  maxPartialRowTransverseOffsetMm=max((abs(step["transverseOffsetMm"]) for step in steps
                                                      if step["partialRow"]), default=None))
    return result


def _ticket_issues(ticket, units):
    n, weight, volume = (ticket.get(key) for key in ("pieces", "weightG", "declaredMm3"))
    if not _positive(n, weight, volume) or min(weight, volume) < n:
        return ["TICKET_QUANTITIES"]
    issues = []
    ranges = [(u.get("first"), u.get("last"), u.get("pieces")) for u in units]
    if not _partition(ranges, n):
        issues.append("TICKET_PIECE_SEQUENCE")
    for key, expected in (("pieces", n), ("netG", weight), ("declaredMm3", volume)):
        values = [u.get(key) for u in units]
        if not _positive(*values) or sum(values) != expected:
            issues.append("TICKET_TOTALS")
            break
    shapes = {}
    for u in units:
        carrier, article = u.get("carrier"), u.get("articleMm")
        if isinstance(carrier, str) and carrier in _SPECS and _vector(article, 3, 1):
            shapes.setdefault(carrier, set()).add(tuple(article))
    if any(len(equal_shapes) > 1 for equal_shapes in shapes.values()):
        issues.append("TICKET_EQUIVALENT_SHAPE")
    return issues


def _partition(ranges, pieces):
    if any(not _positive(first, last, count) or last - first + 1 != count
           for first, last, count in ranges):
        return False
    cursor = 1
    for first, last, _ in sorted(ranges):
        if first != cursor:
            return False
        cursor = last + 1
    return cursor == pieces + 1


def _aggregate(details):
    projected = [u for u in details if u["finalProjection"] is not None]
    partial_offsets = [u["maxPartialRowTransverseOffsetMm"] for u in projected
                       if u["maxPartialRowTransverseOffsetMm"] is not None]
    failed = sum(bool(u["issues"]) for u in details)
    return dict(units=len(details), pieces=sum(u["pieces"] for u in details),
                passedUnits=len(details) - failed, failedUnits=failed,
                issueCounts=dict(Counter(issue for u in details for issue in u["issues"])),
                projectedUnits=len(projected), partialRowUnits=sum(u["partialRow"] for u in projected),
                minProjectedMarginMm=min((u["minProjectedMarginMm"] for u in projected), default=None),
                maxTransverseOffsetMm=max((u["maxTransverseOffsetMm"] for u in projected), default=None),
                maxFinalTransverseOffsetMm=max((abs(u["finalProjection"]["transverseOffsetMm"])
                                                for u in projected), default=None),
                maxPartialRowTransverseOffsetMm=max(partial_offsets, default=None))


def review(tickets):
    """Return anonymous totals and unit-ID keyed details for simulated fixture geometry.

    Coordinates are local to each fixture, L/W/H in mm. The rectangular deck is the projection
    reference. Actual support, restraints, structural strength and dynamics require separate evidence.
    """
    details = {}
    ticket_count = failed_tickets = skipped = 0
    ticket_issue_counts = Counter()
    for ticket in tickets:
        units = ticket.get("units")
        if ticket.get("route") != "FORM" or "hint" not in ticket or not units:
            continue
        fixtures = [u for u in units if u.get("carrier") != "PALLET"]
        skipped += len(units) - len(fixtures)
        if not fixtures:
            continue
        ticket_count += 1
        issues = _ticket_issues(ticket, units)
        ticket_issue_counts.update(issues)
        ticket_results = []
        for u in fixtures:
            unit_id = u.get("id")
            if not isinstance(unit_id, str) or not unit_id or unit_id in details:
                raise ValueError("专用载具单元 id 必须为非空且唯一的字符串")
            detail = _unit(ticket, u, issues)
            details[unit_id] = detail
            ticket_results.append(detail)
        failed_tickets += any(u["issues"] for u in ticket_results)

    rows = list(details.values())
    return (dict(_aggregate(rows), tickets=ticket_count, failedTickets=failed_tickets,
                 skippedPalletUnits=skipped, ticketIssueCounts=dict(ticket_issue_counts),
                 byCarrier={carrier: _aggregate([u for u in rows if u["carrier"] == carrier])
                            for carrier in dict.fromkeys(u["carrier"] for u in rows)},
                 measured=False, supportVerified=False, release=False), details)
