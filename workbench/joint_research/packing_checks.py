"""Recompute load feasibility from HU and placement records, in mm and kg."""
from __future__ import annotations

from math import isfinite
from time import perf_counter

EPS = 1e-6  # mm or kg; used only for numerical roundoff at touching surfaces
RULE_VERSION = "joint-rear-door-unload-v1"
DEFAULT_GROUPS = (("food", "odor"),)


class LayoutIssue(ValueError):
    def __init__(self, reason, *ids, status="not_found"):
        super().__init__(reason)
        self.reason = reason
        self.ids = list(ids)
        self.status = status


def check_time(deadline):
    if deadline is not None and perf_counter() >= deadline:
        raise LayoutIssue("packing_deadline", status="timeout")


def _number(value, minimum=0, *, positive=False):
    return (isinstance(value, (float, int)) and not isinstance(value, bool)
            and isfinite(value) and (value > minimum if positive else value >= minimum))


def _pair(value, *, ordered=False, proportions=False):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return False
    return (all(_number(v) for v in value) and (not ordered or value[0] < value[1])
            and (not proportions or all(v <= 1 for v in value)))


def _identifier(value):
    return isinstance(value, str) and value.strip().lower() not in ("", "unknown", "unverified")


def rules_for(vehicle):
    """The defaults are versioned simulated policy for ordinary rear-door box trucks."""
    rules = {"version": RULE_VERSION, "door": "rear_center_straight",
             "cg_x": vehicle.get("cg_x", [0.15, 0.85]), "cg_y": vehicle.get("cg_y", [0.10, 0.90]),
             "max_layers": vehicle.get("max_layers", 3),
             "incompatible_groups": vehicle.get("incompatible_groups", DEFAULT_GROUPS),
             "axles": vehicle.get("axles"), "floor_max_kg_m2": vehicle.get("floor_max_kg_m2")}
    if not _pair(rules["cg_x"], ordered=True, proportions=True) or not _pair(rules["cg_y"], ordered=True, proportions=True):
        raise LayoutIssue("unverified_vehicle_cg", status="unknown")
    if type(rules["max_layers"]) is not int or rules["max_layers"] < 1:
        raise LayoutIssue("unverified_layer_limit", status="unknown")
    pairs = rules["incompatible_groups"]
    if not isinstance(pairs, (tuple, list)) or any(not isinstance(p, (tuple, list)) or
            len(p) != 2 or not all(_identifier(v) for v in p) for p in pairs):
        raise LayoutIssue("unverified_compatibility", status="unknown")
    if rules["floor_max_kg_m2"] is not None and not _number(rules["floor_max_kg_m2"], positive=True):
        raise LayoutIssue("unverified_floor_limit", status="unknown")
    axles = rules["axles"]
    if axles is not None:
        if (not isinstance(axles, dict) or not _pair(axles.get("x_mm"), ordered=True)
                or not _pair(axles.get("tare_kg")) or not _pair(axles.get("limits_kg"))
                or not _pair(axles.get("minimum_kg", [0, 0]))
                or any(lo > hi for lo, hi in zip(axles.get("minimum_kg", [0, 0]), axles["limits_kg"]))):
            raise LayoutIssue("unverified_axle_profile", status="unknown")
    return rules


def orientations(hu):
    yield hu["l"], hu["w"], False
    if hu["rotate"] and hu["l"] != hu["w"]:
        yield hu["w"], hu["l"], True


def prepare(hus, vehicle, stops):
    if not isinstance(vehicle, dict) or not _identifier(vehicle.get("id")):
        raise LayoutIssue("unverified_vehicle", status="unknown")
    if any(not _number(vehicle.get(k), positive=True) for k in ("l", "w", "h", "door_w", "door_h", "kg")):
        raise LayoutIssue("unverified_vehicle_envelope_or_payload", status="unknown")
    if vehicle.get("door_position", "rear_x0") != "rear_x0":
        raise LayoutIssue("unsupported_door_position", status="unknown")
    if vehicle["door_w"] > vehicle["w"] or vehicle["door_h"] > vehicle["h"]:
        raise LayoutIssue("invalid_door_envelope", status="unknown")
    if any(k in vehicle and not _number(vehicle[k], positive=True) for k in ("max_m3", "effective_m3")):
        raise LayoutIssue("unverified_volume_capacity", status="unknown")
    rules = rules_for(vehicle)
    if not hus or not stops or any(not _identifier(n) for n in stops) or len(stops) != len(set(stops)):
        raise LayoutIssue("invalid_hu_or_stop_list", status="unknown")
    by_id = {}
    groups = {}
    for h in hus:
        if not isinstance(h, dict) or not _identifier(h.get("id")) or h["id"] in by_id:
            raise LayoutIssue("invalid_or_duplicate_hu", status="unknown")
        hid = h["id"]
        if any(not _identifier(h.get(k)) for k in ("order_id", "node", "group")):
            raise LayoutIssue("unknown_order_node_or_group", hid, status="unknown")
        if h["node"] not in stops:
            raise LayoutIssue("node_outside_proposed_stops", hid, status="proven_infeasible")
        if any(not _number(h.get(k), positive=True) for k in ("l", "w", "h", "kg")):
            raise LayoutIssue("unverified_hu_envelope_or_mass", hid, status="unknown")
        if (type(h.get("rotate")) is not bool or type(h.get("can_stack")) is not bool
                or not _number(h.get("top_load_kg")) or type(h.get("can_be_upper", True)) is not bool
                or type(h.get("fragile", False)) is not bool):
            raise LayoutIssue("unverified_orientation_or_stacking", hid, status="unknown")
        if (h.get("category", "general") not in ("general", "ordinary")
                or h.get("special_class", "normal") != "normal"
                or h.get("shape", "box") != "box"
                or any(h.get(k, False) is not False for k in ("hazardous", "temperature_controlled", "oversize"))):
            raise LayoutIssue("special_or_unverified_cargo_admission", hid, status="unknown")
        if h["h"] > min(vehicle["h"], vehicle["door_h"]) + EPS or not any(
                l <= vehicle["l"] + EPS and w <= vehicle["door_w"] + EPS for l, w, _ in orientations(h)):
            raise LayoutIssue("single_hu_or_door_envelope", hid, status="proven_infeasible")
        groups.setdefault(h["group"], []).append(hid)
        by_id[hid] = h
    for one, two in rules["incompatible_groups"]:
        if one in groups and two in groups and (one != two or len(groups[one]) > 1):
            raise LayoutIssue("incompatible_groups", groups[one][0], groups[two][-1], status="proven_infeasible")
    if sum(h["kg"] for h in hus) > vehicle["kg"] + EPS:
        raise LayoutIssue("payload_limit", status="proven_infeasible")
    capacity = min(vehicle.get("max_m3", float("inf")), vehicle.get("effective_m3", float("inf")),
                   vehicle["l"] * vehicle["w"] * vehicle["h"] / 1e9)
    if sum(h["l"] * h["w"] * h["h"] for h in hus) / 1e9 > capacity + 1e-12:
        raise LayoutIssue("volume_limit", status="proven_infeasible")
    return by_id, rules


def _overlap(p, q, axis, size):
    return min(p[axis] + p[size], q[axis] + q[size]) - max(p[axis], q[axis]) > EPS


def _contains(base, upper, axis, size):
    return base[axis] <= upper[axis] + EPS and base[axis] + base[size] >= upper[axis] + upper[size] - EPS


def _geometry(by_id, vehicle, placements, deadline):
    if len(placements) != len(by_id) or any(not isinstance(p, dict) or not _identifier(p.get("id")) for p in placements):
        raise LayoutIssue("changed_hu_set")
    positions = {p["id"]: p for p in placements}
    if set(positions) != set(by_id):
        raise LayoutIssue("changed_hu_set")
    door_y = (vehicle["w"] - vehicle["door_w"]) / 2
    parents = {}
    blockers = {hid: set() for hid in by_id}
    for index, p in enumerate(placements):
        check_time(deadline)
        hid = p["id"]
        h = by_id[hid]
        if any(not _number(p.get(k), minimum=-EPS) for k in ("x", "y", "z")) or any(
                not _number(p.get(k), positive=True) for k in ("l", "w", "h")):
            raise LayoutIssue("invalid_coordinates", hid)
        rotated = p.get("rotated")
        if rotated is not None and (type(rotated) is not bool or (rotated and not h["rotate"])):
            raise LayoutIssue("illegal_orientation", hid)
        if rotated is None:
            expected = [(l, w) for l, w, _ in orientations(h)]
        else:
            expected = [(h["w"], h["l"]) if rotated else (h["l"], h["w"])]
        if abs(h["h"] - p["h"]) > EPS or not any(
                abs(l - p["l"]) <= EPS and abs(w - p["w"]) <= EPS for l, w in expected):
            raise LayoutIssue("illegal_orientation_or_dimensions", hid)
        if (p["x"] + p["l"] > vehicle["l"] + EPS or p["y"] < door_y - EPS
                or p["y"] + p["w"] > door_y + vehicle["door_w"] + EPS
                or p["z"] + p["h"] > vehicle["door_h"] + EPS):
            raise LayoutIssue("body_or_straight_door_sweep", hid)
        for q in placements[:index]:
            ox, oy, oz = (_overlap(p, q, a, d) for a, d in (("x", "l"), ("y", "w"), ("z", "h")))
            if ox and oy and oz:
                raise LayoutIssue("overlap", hid, q["id"])
            if oy and oz:
                rear, deep = (p, q) if p["x"] < q["x"] else (q, p)
                blockers[deep["id"]].add(rear["id"])
            if ox and oy:
                lower, upper = (q, p) if p["z"] >= q["z"] else (p, q)
                if abs(lower["z"] + lower["h"] - upper["z"]) <= EPS:
                    blockers[lower["id"]].add(upper["id"])
                    if _contains(lower, upper, "x", "l") and _contains(lower, upper, "y", "w"):
                        if upper["id"] in parents:
                            raise LayoutIssue("multiple_full_supports", upper["id"])
                        parents[upper["id"]] = lower["id"]
    return positions, parents, blockers


def _state(ids, positions, by_id, parents, vehicle, rules):
    mass = sum(by_id[k]["kg"] for k in ids)
    cg = ([sum(by_id[k]["kg"] * (positions[k][a] + positions[k][d] / 2) for k in ids) / mass
           for a, d in (("x", "l"), ("y", "w"), ("z", "h"))] if mass else None)
    ratio = [cg[i] / vehicle[k] for i, k in enumerate(("l", "w", "h"))] if cg else None
    above = {k: 0.0 for k in ids}
    maximum_depth = 0
    for hid in ids:
        current = hid
        depth = 1
        while positions[current]["z"] > EPS:
            if not by_id[current].get("can_be_upper", True):
                raise LayoutIssue("floor_only_hu_raised", current)
            lower = parents.get(current)
            if lower not in above:
                raise LayoutIssue("missing_full_footprint_support", current)
            depth += 1
            if depth > rules["max_layers"]:
                raise LayoutIssue("layer_limit", hid)
            above[lower] += by_id[hid]["kg"]
            base = by_id[lower]
            if not base["can_stack"] or base.get("fragile", False) or above[lower] > base["top_load_kg"] + EPS:
                raise LayoutIssue("forbidden_stack_or_bearing", lower, hid)
            current = lower
        maximum_depth = max(maximum_depth, depth)
    floor_load = max(((by_id[k]["kg"] + above[k]) * 1e6 / (positions[k]["l"] * positions[k]["w"])
                      for k in ids if positions[k]["z"] <= EPS), default=0)
    axle_load = None
    if rules["axles"] is not None:
        axles = rules["axles"]
        rear, front = axles["x_mm"]
        front_share = mass * (cg[0] - rear) / (front - rear) if cg else 0
        axle_load = [axles["tare_kg"][0] + mass - front_share, axles["tare_kg"][1] + front_share]
    state = {"remaining": list(ids), "mass_kg": mass, "cg_mm": cg, "cg_ratio": ratio, "max_layers": maximum_depth,
             "floor_count": sum(positions[k]["z"] <= EPS for k in ids),
             "raised_count": sum(positions[k]["z"] > EPS for k in ids), "peak_floor_kg_m2": floor_load,
             "axle_load_kg": axle_load}
    violation = None
    if ratio and any(not (rules[k][0] - EPS <= ratio[i] <= rules[k][1] + EPS)
                     for i, k in enumerate(("cg_x", "cg_y"))):
        violation = "remaining_cg_range"
    if rules["floor_max_kg_m2"] is not None and floor_load > rules["floor_max_kg_m2"] + EPS:
        violation = "floor_load_limit"
    if axle_load is not None and any(actual < lo - EPS or actual > hi + EPS for actual, lo, hi in
            zip(axle_load, axles.get("minimum_kg", [0, 0]), axles["limits_kg"])):
        violation = "axle_reaction_limit"
    return state, violation


def check_layout(hus, vehicle, stops, placements, *, deadline=None):
    """Check straight extraction, full single support and load state after each stop."""
    result = {"ok": False, "reason": "", "status": "not_found", "phase": "input", "culprit_ids": [],
              "initial": None, "stops": [], "load_sequence": []}
    try:
        check_time(deadline)
        by_id, rules = prepare(hus, vehicle, stops)
        result["rules"] = rules
        result["phase"] = "origin"
        pos, parents, blockers = _geometry(by_id, vehicle, placements, deadline)
        remaining = set(pos)
        state, violation = _state(sorted(remaining), pos, by_id, parents, vehicle, rules)
        result["initial"] = state
        if violation:
            raise LayoutIssue(violation)
        unloaded = []
        for node in stops:
            check_time(deadline)
            result["phase"] = node
            pending = {k for k in remaining if by_id[k]["node"] == node}
            actions = []
            while pending:
                accessible = [k for k in pending if not (blockers[k] & remaining)]
                if not accessible:
                    target = min(pending)
                    raise LayoutIssue("unload_blocked_without_rehandling", target, *sorted(blockers[target] & remaining))
                key = min(accessible, key=lambda k: (-pos[k]["z"], pos[k]["x"], k))
                actions.append(key)
                pending.remove(key)
                remaining.remove(key)
            state, violation = _state(sorted(remaining), pos, by_id, parents, vehicle, rules)
            result["stops"].append({"node": node, "unloaded": actions, **state})
            if violation:
                raise LayoutIssue(violation)
            unloaded.extend(actions)
        if remaining:
            raise LayoutIssue("unserved_hu", *sorted(remaining))
        # Reverse each legal removal. The lower support is then installed before each raised HU.
        result.update(ok=True, reason="ok", status="feasible", phase="complete", load_sequence=list(reversed(unloaded)))
    except LayoutIssue as issue:
        result.update(reason=issue.reason, status=issue.status, culprit_ids=issue.ids)
    return result
