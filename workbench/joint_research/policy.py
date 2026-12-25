"""Causal line proposals for the four-line joint study. Time is simulation minutes."""
from __future__ import annotations

import math
import json
import time
from collections import defaultdict

from .packing import pack


def cube(hu):
    return hu["l"] * hu["w"] * hu["h"]


def _usable(hu):
    return all(isinstance(hu.get(k), (int, float)) and hu[k] > 0 for k in ("l","w","h","kg")) and all(
        hu.get(k) is not None for k in ("rotate","can_stack","top_load_kg","group"))


def line_priority(request, method, config):
    """Only visible obligations participate in inter-line contention."""
    now, line = request["now"], request["line"]
    visible = request["orders"]
    due = min((o["due"] for o in visible.values()), default=math.inf)
    oldest = min((h.get("available_at", now) for h in request["hus"]), default=now)
    if method in ("P0D0", "P1D0"):
        return oldest, due, str(line["id"])
    return due - sum(line["travel"]), oldest, str(line["id"])


def _price(vehicle, line):
    return line.get("prices", {}).get(vehicle["id"], vehicle["price"])


def _expense(hus, vehicle, line):
    return max(sum(h["kg"] for h in hus) / vehicle["kg"], sum(cube(h) for h in hus) / cube(vehicle))


def _blocks(request, advanced):
    """One block per original order. Split only at an intact-HU boundary."""
    observed = defaultdict(list)
    for h in request["hus"]:
        if _usable(h):
            observed[h["order_id"]].append(h)
    rows = []
    vehicles = request["vehicles"]
    if not vehicles:
        return []
    largest = max(vehicles, key=lambda v:v["kg"])
    for oid, cargo in observed.items():
        o = request["orders"][oid]
        cargo.sort(key=lambda h:(h.get("available_at",request["now"]), h["id"]))
        remaining = o.get("remaining_hus", o["total_hus"])
        if remaining <= 0:
            continue
        parts = o.get("parts", 0)
        policy = o.get("split")
        may_split = policy == "allowed" or (policy == "necessary" and bool(o.get("necessary_proof")))
        slots = o.get("max_parts", 1) - parts
        if slots <= 0:
            continue
        unit = max(1, o.get("min_qty", 1))
        if slots == 1 or not may_split:
            if len(cargo) != remaining:
                continue
        elif len(cargo) < unit or (0 < remaining-len(cargo) < unit and remaining < unit*2):
            continue
        at = min(h.get("available_at",request["now"]) for h in cargo)
        rank = (o["due"], at, oid) if advanced else (at, o["due"], oid)
        rows.append(dict(oid=oid, cargo=cargo, remaining=remaining, parts=parts, slots=slots,
                         unit=unit, split=may_split and slots>1, rank=rank,
                         size=_expense(cargo, largest, request["line"])))
    return sorted(rows, key=lambda b:b["rank"])


def _take(block, vehicle, used_kg, used_cube, limit):
    src = block["cargo"]
    if not block["split"]:
        if len(src) != block["remaining"] or len(src)>limit:
            return []
        if used_kg + sum(h["kg"] for h in src) > vehicle["kg"] or used_cube + sum(cube(h) for h in src)>cube(vehicle):
            return []
        return src
    selected = []
    for h in src:
        if len(selected) == limit:
            break
        if used_kg+h["kg"] <= vehicle["kg"] and used_cube+cube(h)<=cube(vehicle):
            selected.append(h)
            used_kg += h["kg"]
            used_cube += cube(h)
    unit = block["unit"]
    while selected and 0 < block["remaining"]-len(selected) < unit:
        selected.pop()
    if len(selected) < unit and len(selected) != block["remaining"]:
        return []
    return selected


def _manifest(blocks, vehicle, bound, max_groups=None):
    chosen, weight, volume = [], 0, 0
    count = 0
    for block in blocks:
        left = bound - len(chosen)
        if not chosen and not block["split"]:
            left = max(left, len(block["cargo"]))
        cargo = _take(block, vehicle, weight, volume, left)
        if not cargo:
            continue
        chosen.extend(cargo)
        weight += sum(h["kg"] for h in cargo)
        volume += sum(cube(h) for h in cargo)
        count += 1
        if len(chosen) >= bound or count == max_groups:
            break
    return chosen


def _options(blocks, vehicles, bound, advanced):
    # All proposals of a one-way method are fixed before querying the packing module.
    first = blocks[0]
    for v in vehicles:
        yield v, _manifest(blocks, v, bound), "pool"
    for v in vehicles:
        yield v, _manifest([first], v, bound), "anchor"
    if advanced:
        compact = [first, *sorted(blocks[1:], key=lambda b:(
            b["cargo"][0]["node"] != first["cargo"][0]["node"], b["size"], b["rank"]))]
        for v in vehicles:
            yield v, _manifest(compact, v, bound, 3), "same-node"
    for count in (2, 3):
        for v in vehicles:
            yield v, _manifest(blocks, v, bound, count), "prefix-"+str(count)
    # An intrinsically unserviceable oldest order must not starve other obligations.
    for offset in range(1, min(4,len(blocks))):
        for v in vehicles:
            yield v, _manifest(blocks[offset:], v, bound, 1), "other-order"


def _score(cargo, vehicle, blocks, request, advanced, config):
    order_ids = {h["order_id"] for h in cargo}
    nodes = {h["node"] for h in cargo}
    first_served = min(i for i,b in enumerate(blocks) if b["oid"] in order_ids)
    line = request["line"]
    price = _price(vehicle,line)
    count = len(cargo)
    if not advanced:
        return (first_served, -count, price, str(vehicle["id"]))
    # Visible remaining work and first-stop consolidation enter the proxy, never the cash ledger.
    orders = request["orders"]
    served_by_order = defaultdict(int)
    for h in cargo:
        served_by_order[h["order_id"]] += 1
    split = sum(n < orders[o].get("remaining_hus",orders[o]["total_hus"]) for o,n in served_by_order.items())
    settings = request.get("settings", {})
    proxy = price + (len(nodes)-1)*settings.get("stop_cents",1500) + split*settings.get("split_cents",2000)
    # Whole-order urgency comes first. Afterwards price per unit of visible work discourages expensive isolated trips.
    scarcity = request.get("resources",{}).get("free_staging",float("inf"))
    if config.get("cost_mode") == "congestion" and scarcity <= .35*settings.get("staging_slots",0):
        return (first_served, -count, proxy, split, str(vehicle["id"]))
    work = count + sum(h["kg"] for h in cargo)/3500 + sum(cube(h) for h in cargo)/5e9
    return (first_served, proxy / max(work,.01), split, -count, str(vehicle["id"]))


def _repair(failure, blocks, vehicles, bound, index, targeted):
    vehicle, cargo, diagnostic, culprit = failure
    if not cargo:
        return None
    orders = list(dict.fromkeys(h["order_id"] for h in cargo))
    original = {h["id"] for h in cargo}
    if len(orders) >= 2:
        # Keep the oldest selected obligation. Remove a whole conflicting or obstructing order.
        anchor_groups = {h["group"] for h in cargo if h["order_id"] == orders[0]}
        incompatible = [o for o in orders[1:] if any(
            {h["group"],g} == {"food","odor"} for h in cargo if h["order_id"] == o for g in anchor_groups)]
        removed = incompatible[-1] if incompatible else orders[-1-index%max(1,len(orders)-1)]
        if targeted and not incompatible:
            suspects = {h["order_id"] for h in cargo if h["id"] in culprit} & set(orders[1:])
            choices = suspects or set(orders[1:])
            removed = max(choices, key=lambda o:(sum(h["l"]*h["w"] for h in cargo if h["order_id"]==o),o))
        keep = [b for b in blocks if b["oid"] in orders and b["oid"] != removed]
        alternatives = [b for b in blocks if b["oid"] not in orders]
        if targeted and diagnostic == "incompatible_groups":
            accepted = {h["group"] for b in keep for h in b["cargo"]}
            alternatives = [b for b in alternatives if not any(
                {h["group"],old} == {"food","odor"} for h in b["cargo"] for old in accepted)]
        trial = _manifest(keep + alternatives, vehicle, bound, len(keep) + (1 if index==0 else 0))
        if trial and {h["id"] for h in trial} != original:
            return vehicle, trial, "change order set after "+diagnostic
    # A failed single-order fit can change vehicle or use a licensed, integral HU split.
    for v in vehicles:
        if v["id"] != vehicle["id"] and v["l"]*v["w"] > vehicle["l"]*vehicle["w"]:
            return v, cargo, "change vehicle after "+diagnostic
    if len(orders) == 1:
        b = next(b for b in blocks if b["oid"] == orders[0])
        if b["split"] and len(cargo)>b["unit"]:
            reduced = _take(b,vehicle,0,0,len(cargo)-1)
            if reduced:
                return vehicle, reduced, "change legal split after "+diagnostic
    return None


def decide(request, method, config=None):
    if method not in ("P0D0","P1D0","P0D1","P1D1","J"):
        raise ValueError("未知方法 " + str(method))
    cfg = config if config is not None else {}
    state = cfg.setdefault("_state", {})
    state.setdefault("pack_calls",0)
    cache = state.setdefault("pack_cache",{})
    start = time.perf_counter()
    now, line = request["now"], request["line"]
    budget = int(cfg.get("call_cap",12))
    deadline = start + cfg.get("line_budget_s",.4)
    advanced = method in ("P0D1","P1D1","J")
    joint = method == "J" and cfg.get("feedback",True)
    p_method = "P0" if method.startswith("P0") else "P1"
    blocks = _blocks(request, advanced)
    settings = request.get("settings",{})
    interval = max(1, settings.get("review_min",15))
    diagnostics = dict(proposals=[], feedback=[], pack_calls=0,cache_hits=0,timeout_count=0,
                       feedback_calls=0, method=method, candidate_count=0)
    def wait(reason):
        return dict(action="WAIT",next_review=now+interval,reason=reason,diagnostics=diagnostics)
    if not blocks:
        return wait("no released serviceable obligation")
    vehicles = sorted(request["vehicles"], key=lambda v:(_price(v,line), str(v["id"])))
    oldest = min(h.get("available_at",now) for b in blocks for h in b["cargo"])
    cargo = [h for b in blocks for h in b["cargo"]]
    stops = line["nodes"]
    earliest = request.get("resources",{}).get("earliest_load",now)
    if not isinstance(earliest,(int,float)):
        earliest = now
    due_margin = min(request["orders"][b["oid"]]["due"] -
                     sum(line["travel"][:stops.index(b["cargo"][0]["node"])+1]) for b in blocks)
    d0 = cfg.get("d0_min",100)
    threshold = cfg.get("d1_min",125) if advanced else d0
    urgent = due_margin <= max(now+settings.get("lead_min",20),earliest)+35+2*len(cargo)
    fill = _expense(cargo, vehicles[-1], line)
    trigger = .72 if advanced else .50
    if advanced and settings.get("staging_slots"):
        scarce = request.get("resources",{}).get("free_staging",9999) <= max(2,settings["staging_slots"]*.13)
        if scarce:
            enough = now-oldest >= 55 or (len(blocks) >= 2 and fill >= .35)
            urgent |= cfg.get("pressure_mode","immediate") == "immediate" or enough
    if now-oldest < threshold and not urgent and fill < trigger:
        return wait("active consolidation window")
    bound = cfg.get("hu_cap",16)
    variants = list(_options(blocks,vehicles,bound,advanced))
    seen, failures = set(), []
    best = None
    def attempt(v, hs, label):
        nonlocal best
        if not hs:
            return None
        ids = tuple(h["id"] for h in hs)
        proposal_key = (v["id"], tuple(sorted(ids)))
        if proposal_key in seen:
            return None
        if time.perf_counter() >= deadline:
            diagnostics["timeout_count"] += 1
            return "limit"
        seen.add(proposal_key)
        chosen_stops = [n for n in stops if any(h["node"]==n for h in hs)]
        # An observation can change admissibility even when its envelope and weight stay fixed.
        hu_key = tuple(json.dumps(h,sort_keys=True,separators=(",",":"),ensure_ascii=False) for h in hs)
        v_key = tuple((k,repr(value)) for k,value in sorted(v.items()))
        key = (p_method,tuple(chosen_stops),v_key,hu_key)
        if key in cache:
            ans = cache[key]
            diagnostics["cache_hits"] += 1
        else:
            if time.perf_counter() >= deadline or state["pack_calls"] >= cfg.get("trajectory_cap",40000):
                diagnostics["timeout_count"] += 1
                return "limit"
            state["pack_calls"] += 1
            diagnostics["pack_calls"] += 1
            ans = pack(hs,v,chosen_stops,p_method,deadline=deadline)
            if ans["status"] == "timeout":
                diagnostics["timeout_count"] += 1
            else:
                if len(cache)>=512:
                    cache.pop(next(iter(cache)))
                cache[key] = ans
        item = dict(vehicle=v["id"],hu_ids=list(ids),tag=label,status=ans["status"],reason=ans.get("reason",""))
        diagnostics["proposals"].append(item)
        diagnostics["candidate_count"] += 1
        if ans["status"] == "feasible":
            rank = _score(hs,v,blocks,request,advanced,cfg)
            if best is None or rank < best[0]:
                best = (rank,dict(action="RELEASE",vehicle_id=v["id"],hu_ids=list(ids),stops=chosen_stops,
                                  packing=ans, next_review=now+interval, reason=label, diagnostics=diagnostics))
        else:
            failures.append((v,hs,str(ans.get("reason") or ans["status"]),set(ans.get("culprit_ids",[]))))
        return item
    reserve = min(2, cfg.get("feedback_cap",2)) if joint else 0
    limit = max(0,budget-reserve)
    for v,hs,label in variants:
        if diagnostics["candidate_count"] >= limit or not budget:
            break
        if attempt(v,hs,label) == "limit":
            break
    if joint and failures and reserve:
        targeted = cfg.get("feedback_mode") == "targeted"
        if targeted:
            failures.sort(key=lambda item:(-len(item[1]),_price(item[0],line),item[0]["id"]))
        for i, failure in enumerate(failures[:reserve]):
            change = _repair(failure, blocks, vehicles, bound, i, targeted)
            if change is None or diagnostics["candidate_count"]>=budget:
                continue
            v,hs,why = change
            result = attempt(v,hs,"feedback")
            if isinstance(result,dict):
                diagnostics["feedback_calls"] += 1
                diagnostics["feedback"].append(dict(old_vehicle=failure[0]["id"],old_hus=[h["id"] for h in failure[1]],
                    diagnosis=failure[2],changed=why,new_proposal=result))
    # Unused feedback slots can score the remaining predeclared proposals.
    if joint:
        for v,hs,label in variants:
            if diagnostics["candidate_count"] >= budget or time.perf_counter() >= deadline:
                break
            if attempt(v,hs,label) == "limit":
                break
    if best is not None:
        return best[1]
    return wait("no validated candidate in this decision budget")

