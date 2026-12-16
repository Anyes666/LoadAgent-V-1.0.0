"""Frozen base groups, two paired fixture assumptions and an isolated recheck cohort."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from math import prod
from pathlib import Path


HERE = Path(__file__).resolve().parent
CONFIG = json.loads((HERE / "frames.json").read_text(encoding="utf-8"))
_source = (HERE.parent / "linyi_warehouse/carriers.json").read_bytes()
if sha256(_source).hexdigest() != CONFIG["carrierSha256"]:
    raise ValueError("FORM-CARRIER-1 source changed")
SPECS = json.loads(_source)["carriers"]
BRANCHES = ("old", "trim", "scaled", "recheck")


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _positive(values):
    return all(type(x) is int and x > 0 for x in values)


def _up(n, d):
    return (n + d - 1) // d


def _special(key, hint, part):
    """Recreate the old special() fields from archived parts, including unshipped groups."""
    spec = SPECS[hint]
    sec = spec["seconds"]
    setup, present = sec["setup"] * 2 // 3, sec["load"] // 3
    times = dict(FORM_SETUP=setup, FORM_PICK=part["pieces"] * sec["per_piece"],
                 FORM_FIX=sec["setup"] - setup, FORM_TRANSFER=sec["transfer"],
                 POSITION=8, FORM_PRESENT=present, FORM_LOAD=sec["load"] - present)
    return dict(id=f"{key}.{part['unit']}", carrier=hint, fixture=spec["carrier"],
                pieces=part["pieces"], first=part["first"], last=part["last"],
                netG=part["net_g"], tareG=part["tare_g"], grossG=part["gross_g"],
                declaredMm3=part["declared_mm3"], mm=list(part["mm"]),
                articleMm=list(part["article_mm"]), gridOriginMm=list(part["grid_origin_mm"]),
                gridPitchMm=list(part["grid_pitch_mm"]), gridCols=part["grid_cols"],
                times=times, proof="HYPOTHETICAL_FIXTURE", gauge=None,
                staticMarginMm=None, stagedMarginMm=None)


def _conserve(ticket, units):
    cursor = 1
    for i, u in enumerate(units, 1):
        _check(_positive([u[k] for k in ("first", "last", "pieces", "netG", "tareG",
                                         "grossG", "declaredMm3")]) and len(u["mm"]) == 3
               and _positive(u["mm"]) and _positive(u["times"].values()), "unit quantity or timing")
        _check(u["id"] == f"{ticket['id']}.{i}" and u["first"] == cursor
               and u["last"] == cursor + u["pieces"] - 1, "piece sequence")
        _check(u["netG"] + u["tareG"] == u["grossG"], "gross mass")
        cursor = u["last"] + 1
    for field, total in (("pieces", "pieces"), ("netG", "weightG"), ("declaredMm3", "declaredMm3")):
        _check(sum(u[field] for u in units) == ticket[total], "whole-ticket conservation")


def _resize(unit):
    """Fit the existing grid without rotating, stacking, splitting or filling vacant slots."""
    spec = SPECS[unit["carrier"]]
    length, width, thickness = spec["deck_mm"]
    edge, gap = spec["edge_mm"], spec["gap_mm"]
    article, cols = unit["articleMm"], unit["gridCols"]
    _check(len(article) == 3 and _positive([*article, cols]) and cols <= unit["pieces"]
           and unit["pieces"] <= spec["max_pieces"], "article grid")
    _check(unit["mm"] == [length, width, thickness + article[2] + spec["cap_mm"]]
           and unit["mm"][2] <= spec["max_height_mm"] and unit["tareG"] == spec["tare_g"]
           and unit["grossG"] <= spec["max_gross_g"]
           and _up(unit["netG"], unit["pieces"]) <= spec["max_piece_g"], "original carrier")
    pitch = [d + gap for d in article[:2]]
    _check(unit["gridPitchMm"] == pitch, "grid pitch")
    counts = [_up(unit["pieces"], cols), cols]
    used = [count * step - gap for count, step in zip(counts, pitch, strict=True)]
    deck = unit["mm"][:2]
    origin = [(d - span) // 2 for d, span in zip(deck, used, strict=True)]
    _check(min(origin) >= edge and unit["gridOriginMm"] == origin, "original edge clearance")
    step = CONFIG["stepMm"]
    new = [min(d, step * _up(max(span + 2 * edge, floor), step))
           for d, span, floor in zip(deck, used, CONFIG["floorMm"], strict=True)]
    offset = [(d - span) // 2 for d, span in zip(new, used, strict=True)]
    _check(min(offset) >= edge, "trimmed edge clearance")
    trim = deepcopy(unit)
    trim.update(mm=[*new, unit["mm"][2]], gridOriginMm=offset)
    old_area, area, q = prod(deck), prod(new), CONFIG["stepG"]
    tare = {str(p): q * _up(unit["tareG"] * (p * old_area + (100 - p) * area),
                           100 * old_area * q) for p in CONFIG["fixedPct"]}
    _check(0 < tare["0"] <= tare["50"] <= tare["100"] == unit["tareG"], "tare sensitivity")
    scaled = deepcopy(trim)
    scaled.update(tareG=tare["50"], grossG=trim["netG"] + tare["50"])
    return trim, scaled, dict(id=unit["id"], oldMm=unit["mm"].copy(), newMm=trim["mm"].copy(),
                              usedMm=used, edgeMm=edge, oldAreaMm2=old_area, areaMm2=area,
                              tareGByFixedPct=tare)


def _vehicle(units):
    c = CONFIG["truck"]
    length, width, height = c["mm"]
    door_w, door_h = c["doorMm"]
    demand = sum(u["mm"][0] for u in units) + c["gapMm"] * (len(units) - 1) + 2 * c["endMm"]
    return [why for why, failed in (
        ("SLOTS", len(units) > c["maxUnits"]), ("ROW_LENGTH", demand > length),
        ("WIDTH", any(u["mm"][1] > min(width, door_w) for u in units)),
        ("LIFT_HEIGHT", any(u["mm"][2] + c["liftMm"] > min(height, door_h) for u in units)),
        ("PAYLOAD", sum(u["grossG"] for u in units) > c["payloadG"]),
        ("VOLUME", sum(prod(u["mm"]) for u in units) > c["limitMm3"]),
    ) if failed]


def _record(ticket, profiles):
    key, kind = ticket["id"], ticket["kind"]
    row = dict(old=[], trim=[], scaled=[], recheck=[], why=[], trace=[])
    _check(kind in ("HOLD", "AUTO", "FORM"), "unexpected ticket kind")
    if kind == "HOLD":
        _check(not ticket["units"], "hold with executable units")
        if ticket["reason"] != "FORM_LIMIT" or ticket["route"] != "FORM":
            row["why"] = ["OUTSIDE_FORM_LIMIT"]
            return row
        if ticket["flags"] != []:
            row["why"] = ["REVIEW_FLAG"]
            return row
    else:
        _check(ticket["flags"] == [] and ticket["units"], "unresolved active ticket")
        _conserve(ticket, ticket["units"])
        row["old"] = deepcopy(ticket["units"])
        if kind == "AUTO":
            _check(all(u["carrier"] == "PALLET" for u in row["old"]), "non-pallet AUTO")
            row.update(trim=deepcopy(row["old"]), scaled=deepcopy(row["old"]))
            return row

    _check(ticket["route"] == "FORM" and ticket["hint"] in SPECS, "invalid fixture route")
    base = profiles[key]["base"]
    screen, parts = base["screen"], base["parts"]
    _check(screen["profile"] == "base" and base["eligible96"] is (kind == "FORM")
           and screen["built"] is bool(parts) and screen["unit_count"] == len(parts),
           "inconsistent frozen screen")
    if not parts:
        _check(kind == "HOLD", "missing original units")
        row["why"] = ["BASE_UNBUILT", *screen["issues"]]
        return row
    source = [_special(key, ticket["hint"], part) for part in parts]
    _conserve(ticket, source)
    _check(kind == "HOLD" or source == row["old"], "base profile differs from original")
    trim, scaled = [], []
    for u in source:
        smaller, lighter, trace = _resize(u)
        trim.append(smaller)
        scaled.append(lighter)
        row["trace"].append(trace)
    _conserve(ticket, trim)
    _conserve(ticket, scaled)
    if kind == "FORM":
        _check(not _vehicle(source) and not _vehicle(trim) and not _vehicle(scaled), "common cohort drift")
        row.update(trim=trim, scaled=scaled)
    else:
        _check(_vehicle(source), "original limit not reproduced")
        row["why"] = _vehicle(scaled)
        if not row["why"]:
            row["recheck"] = scaled
            row["why"] = ["CONDITIONAL_REMEASURE_ONLY"]
    return row


def _totals(groups):
    units = [u for group in groups for u in group]
    return dict(tickets=len(groups), units=len(units), pieces=sum(u["pieces"] for u in units),
                netG=sum(u["netG"] for u in units), tareG=sum(u["tareG"] for u in units),
                grossG=sum(u["grossG"] for u in units), declaredMm3=sum(u["declaredMm3"] for u in units),
                outerMm3=sum(prod(u["mm"]) for u in units), lengthMm=sum(u["mm"][0] for u in units),
                tareAboveNetTickets=sum(sum(u["tareG"] - u["netG"] for u in g) > 0 for g in groups))


def build(tickets, profiles):
    """Return a private ledger and aggregates. Recheck excludes all previously active tickets."""
    ledger = {}
    for ticket in tickets:
        _check(ticket["id"] not in ledger, "duplicate ticket")
        ledger[ticket["id"]] = _record(ticket, profiles)
    totals, families, sensitivity = {}, {}, {}
    for branch in BRANCHES:
        groups = [r[branch] for r in ledger.values() if r[branch]]
        totals[branch] = _totals(groups)
        families[branch] = {name: _totals([g for g in groups if g[0]["carrier"] == name])
                            for name in ("PALLET", *SPECS)}
    for branch in ("scaled", "recheck"):
        traces = [x for r in ledger.values() if r[branch] for x in r["trace"]]
        pallet = families[branch]["PALLET"]["tareG"]
        sensitivity[branch] = {str(p): pallet + sum(x["tareGByFixedPct"][str(p)] for x in traces)
                               for p in CONFIG["fixedPct"]}
        _check(sensitivity[branch]["50"] == totals[branch]["tareG"], "sensitivity total")
    return ledger, dict(version=CONFIG["version"], totals=totals, families=families,
                        tareGByFixedPct=sensitivity, reasons=dict(Counter(
                            reason for r in ledger.values() for reason in r["why"])),
                        measured=False, strengthVerified=False, release=False)
