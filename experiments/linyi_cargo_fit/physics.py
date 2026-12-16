"""One ticket at a time. Fixed orientation and sequence. No stacking, routing or optimization."""
from __future__ import annotations
from math import prod

from experiments.linyi_v21.resources import screen
from .inputs import check
from .reference import press_error, services, wrapper

SUPPORT = {"cart": (314,484), "side_forks": (500,337.5), "front_forks": (287.5,553), "nest": (500,552.5)}
OLD_STOPS = {f"L{i:02}-P01" for i in range(1,9)}


def legacy(c, spec):
    d,w,h = c["mm"]
    depth,width,base = spec["base_mm"]
    total = c["weight_g"]+spec["pallet_g"]+spec["wrap_g"]
    if c["basis"] != "generic_list" or c["review_rounding"]:
        return "outside_generic_or_review"
    if (total>spec["gross_g"] or c["pieces"]>(depth//d)*(width//w) or base+h>spec["max_height_mm"]
            or max(g["grams"] for g in c["mass_groups"])>spec["carton_max_g"]):
        return "outside_handling_envelope"
    return "included" if c["stop"] in OLD_STOPS else "outside_selected_stops"


def quantity(total, n, start, stop):
    """Mass (g) or analytical declared volume (mm3) on a contiguous zero-indexed range."""
    check(0 <= start < stop <= n and total > 0, "invalid piece range")
    q, extra = divmod(total, n)
    return q*(stop-start) + max(0, min(extra,stop)-start)


def pose(d,w,j):
    cols,rows = 1000//w,1200//d
    return (j%cols*w - ((cols-1)*w)//2, j//cols*d - ((rows-1)*d)//2)


def support(mm, masses, pallet, wrap):
    d,w,h = mm
    mx = my = load = 0
    interim = float("inf")
    on_deck = True
    for j, grams in enumerate(masses):
        x,y = pose(d,w,j)
        on_deck &= abs(x)+w/2 <= 500 and abs(y)+d/2 <= 600
        mx += x*grams
        my += y*grams
        load += grams
        # The centred pallet is present throughout packing. Film is only added at completion.
        interim = min(interim, 500-abs(mx)/(load+pallet), 552.5-abs(my)/(load+pallet))
    gross = load+pallet+wrap
    cx,cy = mx/gross, my/gross
    margins = {k:min(x-abs(cx), y-abs(cy)) for k,(x,y) in SUPPORT.items()}
    return dict(cx_mm=round(cx,4), cy_mm=round(cy,4), min_margin_mm=round(min(margins.values()),5),
                margins_mm={k:round(m,5) for k,m in margins.items()}, nest_partial_mm=round(interim,5),
                deck_fit=bool(on_deck), final_support=min(margins.values())>0, partial_support=interim>0)


def face_ok(d,w,h):
    # Four nominal 59 mm circles at (+/-63,+/-72). Require complete top containment
    # and a 150 by 90 mm side patch. No edge clearance, force or leakage is inferred.
    return w >= max(2*63+59,150) and d >= 2*72+59 and h >= 90


def split(c, spec):
    depth,width,base = spec["base_mm"]
    d,w,h = c["mm"]
    n = c["pieces"]
    mass = c["weight_g"]
    vol = c["declared_mm3"]
    check([depth,width,base] == [1200,1000,150] and min(d,w,h,n,vol) > 0 and mass >= n, "base data")
    check(prod(c["mm"])*n >= vol, "negative cuboid slack")
    q,extra = divmod(mass,n)
    mx = q + int(extra>0)
    check(mx == max(g["grams"] for g in c["mass_groups"]), "weight profile disagreement")
    slots = (depth//d)*(width//w)
    tare = spec["pallet_g"] + spec["wrap_g"]
    issues = []
    if not slots:
        issues.append("BASE")
    if base+h > spec["max_height_mm"]:
        issues.append("HEIGHT")
    if mx+tare > spec["gross_g"]:
        issues.append("UNIT_MASS")
    if issues:
        return [], issues
    result = []
    index = 0
    while index < n:
        initial = index
        masses = []
        total = 0
        while index < n and len(masses)<slots:
            grams = q+int(index<extra)
            if total+grams+tare > spec["gross_g"]:
                break
            total += grams
            masses.append(grams)
            index += 1
        check(initial < index and total == quantity(mass,n,initial,index), "invalid partition")
        assigned = quantity(vol,n,initial,index)
        st = support((d,w,h), masses, spec["pallet_g"], spec["wrap_g"])
        result.append(dict(
            unit=len(result)+1, first=initial+1, last=index, pieces=index-initial, net_g=total,
            declared_mm3=assigned, piece_box_mm3=(index-initial)*d*w*h, wrap_assumed_g=spec["wrap_g"],
            pallet_assumed_g=spec["pallet_g"], gross_g=total+tare, outer_mm3=depth*width*(base+h),
            gross_height_mm=base+h, seat_mm2=depth*width, service_pack_s=services(len(masses)),
            service_ready_s=services(len(masses), True), **st))
    check(sum(u["pieces"] for u in result) == n and sum(u["declared_mm3"] for u in result) == vol
          and sum(u["net_g"] for u in result) == mass, "pallet conservation")
    return result, issues


def assess(c, spec, vehicles, slot_limit):
    d,w,h = c["mm"]
    n = c["pieces"]
    depth,width,base = spec["base_mm"]
    units, issues = split(c,spec)
    raw_screen = {name:screen([c],v) for name,v in vehicles.items()}
    peak = max(g["grams"] for g in c["mass_groups"])
    def gate(condition, name):
        if not condition:
            issues.append(name)
        return condition
    mass = gate(peak<=spec["carton_max_g"], "PIECE_MASS")
    face = gate(face_ok(d,w,h), "FACE")
    film = gate(wrapper(base+h), "FILM_LOW" if base+h<353 else "FILM_HIGH")
    offset = press_error(d) if units else None
    if units:
        deck = gate(all(u["deck_fit"] for u in units), "DECK_EDGE")
        final = gate(all(u["final_support"] for u in units), "SUPPORT")
        partial = gate(all(u["partial_support"] for u in units), "NEST_PARTIAL")
        whole = gate(len(units)<=slot_limit, "SLOTS")
        # The native pickup reference is integer-centred. The audit centre keeps half millimetres.
        dx = ((width//w-1)*w % 2)/2
        dy = ((depth//d-1)*d % 2)/2
        label_ok = gate(offset==0, "PRECISION")
        index_ok = gate(dx==0 and dy==0, "INDEX")
        precise = label_ok and index_ok
        grouped = [dict(weight_g=u["gross_g"], outer_mm3=u["outer_mm3"], mm=[depth,width,base+h], pieces=1)
                   for u in units]
        vehicle_reasons = {name:screen(grouped,v) for name,v in vehicles.items()}
        truck = gate(any(not x for x in vehicle_reasons.values()), "NO_VEHICLE_SCREEN")
    else:
        deck = final = partial = whole = precise = truck = None
        label_ok = index_ok = dx = dy = None
        vehicle_reasons = None
    can_use = bool(units) and deck and final and whole and truck
    nominal = can_use and partial and mass and face and film
    packed = nominal and precise
    generic = c["basis"]=="generic_list" and not c["review_rounding"]
    old = legacy(c,spec)
    check((old in ("included","outside_selected_stops")) == (generic and mass and len(units)==1),
          "one-layer reference disagreement")
    return dict(built=bool(units), issues=issues, unit_count=len(units) or None,
                slot_capacity=(depth//d)*(width//w), max_piece_g=peak, gross_height_mm=base+h,
                raw_screen=raw_screen, grouped_screen=vehicle_reasons, legacy=old,
                deck_ok=deck, mass_ok=mass, face_ok=face, film_ok=film, label_error_mm=offset,
                label_ok=label_ok, index_ok=index_ok, center_x_mm=dx, center_y_mm=dy,
                precision_ok=precise, support_ok=(deck and final and partial) if units else None,
                final_ok=final, partial_ok=partial, group_ok=(whole and truck) if units else None,
                slots_ok=whole, truck_ok=truck, min_margin_mm=min((u["min_margin_mm"] for u in units),default=None),
                nominal_pack=nominal, strict_pack=packed, hypothetical_ready=can_use,
                seat_mm2=sum(u["seat_mm2"] for u in units) or None,
                gross_mm3=sum(u["outer_mm3"] for u in units) or None,
                gross_g=sum(u["gross_g"] for u in units) or None,
                pack_multi=generic and mass and bool(units), point8=c["stop"] in OLD_STOPS,
                unbuilt_pieces=0 if units else n, unbuilt_weight_g=0 if units else c["weight_g"],
                unbuilt_mm3=0 if units else c["declared_mm3"]),units


def work(units, ref, ready=False):
    """Arithmetic service demand on a single route. Excludes waiting and shared vehicle time."""
    check(units,"no path to cost")
    path = "PREPALLET" if ready else "PACK"
    typ = "service_ready_s" if ready else "service_pack_s"
    seconds = {key:sum(u[typ][key] for u in units) for key in units[0][typ]}
    base = sum(seconds.values())
    return dict(path=path, fixed_s=seconds, fixed_total_s=base,
                ref_min_s=base+len(units)*ref["motion"][path]["min_s"],
                ref_max_s=base+len(units)*ref["motion"][path]["max_s"],
                pallets=len(units), seat_mm2=sum(u["seat_mm2"] for u in units),
                elapsed_s=None, waiting_s=None, execution_permission=False)
