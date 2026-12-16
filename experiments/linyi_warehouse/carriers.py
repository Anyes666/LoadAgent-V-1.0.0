"""Hypothetical FORM carriers. No ticket identification, vehicle assignment or release."""
from math import prod
from pathlib import Path

from experiments.linyi_cargo_fit.physics import quantity
from experiments.linyi_v21.cargo import dimensions
from experiments.linyi_v21.inputs import check, read
from experiments.linyi_v21.resources import screen

CONFIG = read(Path(__file__).with_suffix(".json"))
PROFILES = ("base", "squat", "slender")
# A lower bound for pi. Using it to determine capacity rounds against fitting.
PI_LOW, PI_SCALE = 3_141_592, 1_000_000


def _article(spec, profile, peak_mm3):
    """Return the enclosing box and a lower bound on the modelled piece volume."""
    ratio = tuple(spec["ratios"][profile])
    shape = spec["shape"]
    check(len(ratio) == 3 and all(type(x) is int and x > 0 for x in ratio), "invalid aspect ratio")
    check(shape == "BOX" or (shape == "UPRIGHT_CYLINDER" and ratio[0] == ratio[1])
          or (shape == "TRANSVERSE_CYLINDER" and ratio[0] == ratio[2]), "invalid cylinder axes")
    # Round the required box volume UP before solving for the common length scale.
    target = peak_mm3 if shape == "BOX" else (4 * PI_SCALE * peak_mm3 + PI_LOW - 1) // PI_LOW
    mm = list(dimensions(target, 1, ratio))
    capacity = prod(mm) if shape == "BOX" else prod(mm) * PI_LOW // (4 * PI_SCALE)
    check(capacity >= peak_mm3, "piece volume shortfall")
    return mm, capacity


def _layout(spec, mm, peak_g):
    length, width, base = spec["deck_mm"]
    edge, gap = spec["edge_mm"], spec["gap_mm"]
    check(min(edge, gap, spec["cap_mm"]) >= 0 and min(length - 2 * edge, width - 2 * edge,
          base, spec["tare_g"], spec["max_pieces"]) > 0, "invalid carrier limits")
    rows = (length - 2 * edge + gap) // (mm[0] + gap)
    cols = (width - 2 * edge + gap) // (mm[1] + gap)
    outer = [length, width, base + mm[2] + spec["cap_mm"]]
    issues = []
    if rows < 1:
        issues.append("DECK_LENGTH")
    if cols < 1:
        issues.append("DECK_WIDTH")
    if outer[2] > spec["max_height_mm"]:
        issues.append("HEIGHT")
    if peak_g > spec["max_piece_g"]:
        issues.append("PIECE_MASS")
    if peak_g + spec["tare_g"] > spec["max_gross_g"]:
        issues.append("UNIT_MASS")
    return outer, min(rows * cols, spec["max_pieces"]), cols, issues


def _units(ticket, spec, mm, outer, slots, cols):
    """Contiguous piece ranges. Residual grams and cubic millimetres go to the prefix."""
    n, weight, volume = ticket["pieces"], ticket["weight_g"], ticket["declared_mm3"]
    tare = spec["tare_g"]
    seconds = spec["seconds"]
    check(all(type(t) is int and t > 0 for t in seconds.values()), "invalid handling duration")
    units = []
    start = 0
    while start < n:
        stop = start
        while stop < min(start + slots, n):
            if quantity(weight, n, start, stop + 1) + tare > spec["max_gross_g"]:
                break
            stop += 1
        check(start < stop, "empty carrier")
        net = quantity(weight, n, start, stop)
        declared = quantity(volume, n, start, stop)
        used_cols = min(cols, stop - start)
        used_rows = (stop - start + used_cols - 1) // used_cols
        # Row-major, centred grid. All coordinates are local to the supporting deck.
        pitch = [d + spec["gap_mm"] for d in mm[:2]]
        origin = [(outer[i] - count * pitch[i] + spec["gap_mm"]) // 2
                  for i, count in enumerate((used_rows, used_cols))]
        check(min(origin) >= spec["edge_mm"], "deck edge violated")
        units.append(dict(unit=len(units) + 1, first=start + 1, last=stop, pieces=stop - start,
                          net_g=net, declared_mm3=declared, tare_g=tare, gross_g=net + tare,
                          article_mm=mm, mm=outer, outer_mm3=prod(outer), carrier=spec["carrier"],
                          process=spec["process"], grid_origin_mm=origin, grid_pitch_mm=pitch,
                          service_pack_s=seconds["setup"] + (stop - start) * seconds["per_piece"],
                          service_transfer_s=seconds["transfer"], service_load_s=seconds["load"],
                          grid_cols=used_cols, execution_permission=False))
        start = stop
    check(sum(u["net_g"] for u in units) == weight and sum(u["declared_mm3"] for u in units) == volume
          and sum(u["pieces"] for u in units) == n, "carrier allocation mismatch")
    return units


def _vehicle_screen(units, vehicles, required_length):
    # Each carrier is one indivisible vehicle load, regardless of its article count.
    cargo = [dict(mm=u["mm"], pieces=1, weight_g=u["gross_g"], outer_mm3=u["outer_mm3"]) for u in units]
    reasons, margins = {}, {}
    width = max(u["mm"][1] for u in units)
    height = max(u["mm"][2] for u in units)
    gross = sum(u["gross_g"] for u in units)
    volume = sum(u["outer_mm3"] for u in units)
    for name, vehicle in vehicles.items():
        issues = screen(cargo, vehicle)
        if required_length > vehicle["mm"][0]:
            issues.append("ROW_LENGTH")
        reasons[name] = issues
        length, box_width, box_height = vehicle["mm"]
        door_width, door_height = vehicle["door_mm"]
        margins[name] = dict(row_length_mm=length - required_length, box_width_mm=box_width - width,
                             box_height_mm=box_height - height, door_width_mm=door_width - width,
                             door_height_mm=door_height - height, payload_g=vehicle["payload_g"] - gross,
                             volume_mm3=vehicle["limit_mm3"] - volume)
        check(bool(issues) == (min(margins[name].values()) < 0), "inconsistent vehicle margins")
    return reasons, margins


def assess(ticket, vehicles, profile="base", *, config=None):
    """Return (screen, carriers) for one ticket. A screen passes only the modelled geometry.

    The caller owns the controlled ticket link. Never copy source rows or observed identifiers.
    A fully built group that fails transport still has zero unallocated quantities.
    """
    cfg = CONFIG if config is None else config
    check(profile in PROFILES, "unknown carrier profile")
    spec = cfg["carriers"].get(ticket.get("hint"))
    n, weight, volume = (ticket.get(k) for k in ("pieces", "weight_g", "declared_mm3"))
    result = dict(profile=profile, status="NOT_APPLICABLE", issues=[], built=False, unit_count=0,
                  vehicle_reasons=None, vehicle_margins=None, geometry_pass=False,
                  net_g=None, tare_g=None, gross_g=None, gross_mm3=None,
                  unbuilt_pieces=n, unbuilt_weight_g=weight, unbuilt_mm3=volume,
                  measured=False, actual_suitability=None, release=False, planned_vehicle=None,
                  ticket_one_vehicle=True, carrier=None, row_length_mm=None)
    if ticket.get("route") != "FORM" or spec is None:
        result["issues"].append("OUTSIDE_FORM" if ticket.get("route") != "FORM" else "UNKNOWN_HINT")
        return result, []
    result.update(carrier=spec["carrier"], shape=spec["shape"], process=spec["process"])
    if not all(type(x) is int and x > 0 for x in (n, weight, volume)) or min(weight, volume) < n:
        result.update(status="UNBUILDABLE", issues=["INVALID_QUANTITIES"])
        return result, []

    peak_g = (weight + n - 1) // n
    mm, capacity = _article(spec, profile, (volume + n - 1) // n)
    outer, slots, cols, issues = _layout(spec, mm, peak_g)
    result.update(article_mm=mm, piece_capacity_mm3=capacity, max_piece_g=peak_g,
                  unit_mm=outer, slot_capacity=slots, issues=issues, status="LIMIT_EXCEEDED")
    if issues:
        return result, []

    units = _units(ticket, spec, mm, outer, slots, cols)
    count = len(units)
    length = count * outer[0] + (count - 1) * cfg["between_units_mm"] + 2 * cfg["end_clearance_mm"]
    check(min(cfg["between_units_mm"], cfg["end_clearance_mm"]) >= 0
          and 1 <= cfg["slot_limit"] <= 7 and vehicles, "invalid row or fleet")
    reasons, margins = _vehicle_screen(units, vehicles, length)
    if count > cfg["slot_limit"]:
        issues.append("SLOTS")
    if all(reasons.values()):
        issues.append("NO_VEHICLE_SCREEN")
    result.update(built=True, unit_count=count, vehicle_reasons=reasons, row_length_mm=length,
                  vehicle_margins=margins, net_g=weight, tare_g=count * spec["tare_g"],
                  gross_g=sum(u["gross_g"] for u in units), gross_mm3=sum(u["outer_mm3"] for u in units),
                  unbuilt_pieces=0, unbuilt_weight_g=0, unbuilt_mm3=0)
    if not issues:
        result.update(status="GEOMETRY_PASS", geometry_pass=True)
    return result, units
