"""Verify the portable synthetic trace and recompute the finite-fleet results."""

from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


class Invalid(ValueError):
    pass


def require(condition, detail):
    if not condition:
        raise Invalid(detail)


def indexed(rows, field):
    by_id = {r[field]: r for r in rows}
    require(len(by_id) == len(rows), f"duplicate {field}")
    return by_id


def only(rows, name):
    require(len(rows) == 1, f"expected a unique {name}")
    return rows[0]


def selected(row, keys):
    return {key: row[key] for key in keys}


def digest_ok(value):
    return bool(re.fullmatch(r"[0-9a-f]{64}", value))


def verify_package(directory):
    manifest = directory / "PAYLOAD.sha256"
    members = set()
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        require(digest_ok(expected) and re.fullmatch(r"[A-Za-z0-9_.-]+", name) and name not in members, "invalid payload manifest entry")
        require(sha256((directory / name).read_bytes()).hexdigest() == expected, f"payload SHA-256 mismatch: {name}")
        members.add(name)
    require(members == {"README.md", "extract.py", "ledger.json", "provenance.json", "recount.py", "probes.py"}, "incomplete payload manifest")


def load_duration(contract, pieces):
    return contract["feed_seconds"] + pieces * contract["loading_seconds_per_hu"] + contract["departure_seconds"]


def model_fits(contract, vehicle, orders):
    model = contract["models"][vehicle["model"]]
    return (all(order["route"] in vehicle["eligible"] for order in orders)
            and sum(order["kg"] for order in orders) <= model["max_kg"]
            and sum(order["volume_cm3"] for order in orders) <= model["max_volume_cm3"])


def inspect_initial(contract, world):
    roster = contract["roster"]
    require(set(world["fleet_initial"]) == set(roster) == set(world["fleet_terminal"]), "roster set differs")
    require(Counter(v["home"] for v in roster.values()) == {r: contract["vehicles_per_home"] for r in contract["route_ring"]}, "home vehicle count")
    for vid, params in roster.items():
        for snapshot in (world["fleet_initial"][vid], world["fleet_terminal"][vid]):
            require(selected(snapshot, ("home", "eligible")) == selected(params, ("home", "eligible")), "roster home/eligibility mismatch")
        require(world["fleet_initial"][vid] == {"home": params["home"], "eligible": params["eligible"], "status": contract["initial_state"],
                                                 "cycle": 0, "arrived": None, "trip_id": None, "called": None}, "unclean initial state")


def check_trip(contract, fixture, row, call, arrival, start, completed, departed, returned, placed, acquired, released):
    vehicle = row["vehicle_id"]
    trip = row["trip_id"]
    params = contract["roster"][vehicle]
    quote = contract["quotes_cents"][row["route"]][params["model"]]
    orders = [fixture[key] for key in row["order_ids"]]
    hu = {u["id"]: (o["id"], u) for o in orders for u in o["units"]}
    require(orders and len(orders) == len(set(row["order_ids"])) and model_fits(contract, params, orders), "ineligible loaded trip")
    require(row["vehicle_type"] == params["model"] and row["locked_quote_cents"] == quote and row["status"] == "DEPARTED", "trip model or quote differs")
    require(row["hu_count"] == row["placed"] == len(placed) == len(hu), "placed HU count differs")
    require(row["pieces"] == sum(o["pieces"] for o in orders) and row["kg"] == sum(o["kg"] for o in orders), "trip weight/pieces differ")
    require(row["volume_cm3"] == row["envelope_cm3"] == sum(o["volume_cm3"] for o in orders), "trip volume differs")
    require(all(o["route"] == row["route"] and o["ready"] <= start["t"] for o in orders), "order not ready or wrong route")
    require(call["demand_route"] == row["route"] and call["vehicle_type"] == row["vehicle_type"]
            and call["offered_quote_cents"] == quote and call["booking_order_ids"] == row["order_ids"], "booking and trip journal differ")
    require(call["eligible"] == arrival["eligible"] == params["eligible"], "wrong vehicle eligibility in event")
    times = {"called": call["t"], "arrived": arrival["t"], "start": start["t"], "load_end": completed["t"],
             "depart": departed["t"], "return_due": returned["t"], "planned_load_end": completed["t"], "planned_depart": departed["t"]}
    require(selected(row, times) == times and departed["return_due"] == returned["t"], "trip times disagree with events")
    require(start["locked_quote_cents"] == quote and start["hu_count"] == len(hu), "opening quote/count differs")
    require(start["order_ids"] == departed["order_ids"] == row["order_ids"] and start["route"] == departed["route"] == row["route"], "trip order membership disagrees")
    require(call["scheduled_arrival"] == arrival["t"] == call["t"] + contract["response_seconds"], "response interval invalid")
    require(arrival["t"] <= start["t"] and departed["t"] == start["t"] + load_duration(contract, len(hu)), "load/depart chronology invalid")
    require(returned["t"] == departed["t"] + contract["return_seconds"], "return interval invalid")
    require(set(acquired) == set(released) and Counter(p for p, _ in acquired) == {"fork": 2, "crew": 1, "dock": 1, "staging": 4}, "trip resource ownership incomplete")
    for key, acquired_at in acquired.items():
        expected_end = completed["t"] if key[0] in ("fork", "crew") else departed["t"]
        require(acquired_at == start["t"] and released[key] == expected_end, "trip resource intervals disagree")
    found = indexed(placed, "hu_id")
    require(set(found) == set(hu), "placed HU membership differs")
    for seq, event in enumerate(placed, 1):
        oid, unit = hu[event["hu_id"]]
        t = start["t"] + contract["feed_seconds"] + seq * contract["loading_seconds_per_hu"]
        require(event["t"] == t and event["seq"] == seq and event["order_id"] == oid and event["vehicle_id"] == vehicle, "placement sequence not bound")
        require(event["kg"] == unit["kg"] and event["pieces"] == unit["pieces"], "HU physical figures differ")
        require(("staging", event["stage_cell"]) in acquired and ("fork", event["feeder_id"]) in acquired
                and ("fork", event["loader_id"]) in acquired and event["feeder_id"] != event["loader_id"], "placement uses unacquired resources")
        require(event["handoff"] == t - contract["loading_seconds_per_hu"]
                and event["feed_start"] == event["handoff"] - contract["feed_seconds"], "feed or handoff interval differs")
    require(placed[-1]["t"] == completed["t"], "load complete before/after last placement")
    wait = (max(0, start["t"] - arrival["t"] - contract["free_seconds"]) * contract["wait_cents_per_hour"] + 1800) // 3600
    key = {"vehicle_id": vehicle, "cycle": row["cycle"], "trip_id": trip}
    return [{**key, "component": "VEHICLE_WAIT", "start": arrival["t"], "end": start["t"], "amount_cents": wait},
            {**key, "component": "TRANSPORT", "start": departed["t"], "end": departed["t"], "amount_cents": quote}]


def inspect_world(contract, fixture_orders, world):
    inspect_initial(contract, world)
    roster = contract["roster"]
    orders = indexed(fixture_orders, "id")
    for order in orders.values():
        units = indexed(order["units"], "id")
        require(0 <= order["open"] <= order["ready"] < contract["horizon_seconds"], "fixture visibility dates invalid")
        require(sum(u["kg"] for u in units.values()) == order["kg"] and sum(u["pieces"] for u in units.values()) == order["pieces"], "fixture HU totals differ")
    trips = indexed(world["trips"], "trip_id")
    state = {v: dict(row) for v, row in world["fleet_initial"].items()}
    ready, opened, completed_orders = set(), set(), {}
    resource, acquired, released = {}, defaultdict(dict), defaultdict(dict)
    cycles, trip_events, positions = {}, defaultdict(dict), defaultdict(list)
    costs_from_events, stops = [], []
    last = (-1, -1)
    for event in world["events"]:
        t, kind = event["t"], event["kind"]
        require(t >= last[0] and event["source_line"] > last[1] and t <= contract["horizon_seconds"], "event clock/order invalid")
        last = t, event["source_line"]
        require(not stops, "events after horizon")
        vid, tid = event.get("vehicle_id"), event.get("trip_id")
        if vid is not None:
            require(vid in state, "unregistered vehicle")
        if kind in ("ORDER_OPEN", "ORDER_READY"):
            oid = event["order_id"]
            require(oid in orders and event["route"] == orders[oid]["route"], "order input event identity")
            if kind == "ORDER_OPEN":
                require(oid not in opened and t == orders[oid]["open"], "duplicate or mistimed OPEN")
                opened.add(oid)
            else:
                require(oid in opened and oid not in ready and t == orders[oid]["ready"] and event["pieces"] == orders[oid]["pieces"], "duplicate or mistimed READY")
                ready.add(oid)
        elif kind == "CALLED":
            v = state[vid]
            require(v["status"] == "MARKET" and event["cycle"] == v["cycle"] + 1, "call before return or cycle mismatch")
            require(set(event["booking_order_ids"]) <= ready - completed_orders.keys(), "call used unseen or dispatched ticket")
            require(event["booking_order_ids"] and event["demand_route"] in roster[vid]["eligible"], "call for ineligible route")
            v.update(status="CALLED", cycle=event["cycle"], called=t)
            cycles[(vid, v["cycle"])] = {"CALLED": event}
        elif kind == "VEHICLE_ARRIVED":
            v = state[vid]
            require(v["status"] == "CALLED" and event["cycle"] == v["cycle"] and t == v["called"] + contract["response_seconds"], "arrival/cycle invalid")
            v.update(status="YARD", arrived=t)
            cycles[(vid, v["cycle"])][kind] = event
        elif kind in ("RESOURCE_ACQUIRED", "RESOURCE_RELEASED"):
            key = event["pool"], event["unit"]
            require(tid in trips, "resource event for unknown trip")
            if kind == "RESOURCE_ACQUIRED":
                require(key not in resource and key not in acquired[tid], "overlapping or duplicate resource hold")
                resource[key] = tid
                acquired[tid][key] = t
            else:
                require(resource.get(key) == tid, "resource release with wrong owner")
                del resource[key]
                released[tid][key] = t
        elif kind == "START_LOADING":
            v = state[vid]
            require(tid in trips and v["status"] == "YARD" and event["cycle"] == v["cycle"] and kind not in trip_events[tid], "invalid or duplicate START")
            v.update(status="LOADING", trip_id=tid)
            trip_events[tid][kind] = event
            trip_events[tid].update(cycles[(vid, v["cycle"])])
        elif kind == "CARGO_PLACED":
            require(state[vid]["status"] == "LOADING" and state[vid]["trip_id"] == tid, "placement outside loading")
            positions[tid].append(event)
        elif kind == "LOADING_COMPLETED":
            require(state[vid]["status"] == "LOADING" and state[vid]["trip_id"] == tid, "completion outside loading")
            state[vid]["status"] = "LOADED"
            trip_events[tid][kind] = event
        elif kind == "DISPATCH":
            v = state[vid]
            require(v["status"] == "LOADED" and v["trip_id"] == tid and v["cycle"] == event["cycle"], "invalid dispatch lifecycle")
            for oid in event["order_ids"]:
                require(oid in ready and oid not in completed_orders, "dispatch duplicate or not ready")
                completed_orders[oid] = event
            v.update(status="IN_TRANSIT")
            trip_events[tid][kind] = event
        elif kind == "VEHICLE_RETURN":
            v = state[vid]
            require(v["status"] == "IN_TRANSIT" and v["trip_id"] == tid and v["cycle"] == event["cycle"], "return outside active cycle")
            departed = trip_events[tid]["DISPATCH"]
            require(t == departed["return_due"] == departed["t"] + contract["return_seconds"], "return before or after contractual time")
            v.update(status="MARKET", trip_id=None, arrived=None)
            trip_events[tid][kind] = event
        elif kind == "COST_BOOKED":
            require(t == event["end"] and event["start"] <= event["end"], "cost booked timestamp invalid")
            costs_from_events.append(selected(event, ("vehicle_id", "cycle", "trip_id", "component", "start", "end", "amount_cents")))
        elif kind == "HORIZON_END":
            stops.append(event)
        else:
            raise Invalid("unsupported event kind")

    end = only(stops, "HORIZON_END")
    require(end["t"] == contract["horizon_seconds"] and end["orders_by_state"] == {"DEPARTED": len(orders)}, "terminal horizon/order status invalid")
    require(not resource and set(end["active_holds"]) == {"fork", "crew", "dock", "staging"} and not any(end["active_holds"].values()), "unreleased terminal resources")
    require(set(orders) == ready == opened == set(completed_orders) and set(trips) == set(trip_events), "orders or trips remain unfinished")
    require(all(v["status"] == "MARKET" for v in state.values()) and state == world["fleet_terminal"], "terminal market roster disagrees")
    require(end["vehicle_state"] == {v: s["status"] for v, s in state.items()}, "terminal event state differs")
    require(world["status"] == {"status": "COMPLETE", "horizon": end["t"], "orders": len(orders), "completed": len(orders), "trips": len(trips)}, "terminal summary differs")

    cost = []
    for tid, row in trips.items():
        e = trip_events[tid]
        require(row["vehicle_id"] == e["START_LOADING"]["vehicle_id"] and row["cycle"] == e["START_LOADING"]["cycle"], "trip CSV vehicle/cycle differs")
        cost.extend(check_trip(contract, orders, row, *(e[k] for k in ("CALLED", "VEHICLE_ARRIVED", "START_LOADING", "LOADING_COMPLETED", "DISPATCH", "VEHICLE_RETURN")),
                               positions[tid], acquired[tid], released[tid]))
    multiset = lambda rows: Counter(tuple(sorted(row.items())) for row in rows)
    require(multiset(cost) == multiset(costs_from_events) == multiset(world["costs"]), "cash events, tariff/wait recomputation and CSV differ")
    observed_orders = indexed(world["orders"], "id")
    require(set(observed_orders) == set(orders), "order CSV set differs")
    for oid, event in completed_orders.items():
        row = observed_orders[oid]
        require(selected(row, ("id", "route", "pieces", "kg", "volume_cm3", "open", "ready")) == {k: v for k, v in orders[oid].items() if k != "units"}, "order CSV fixture mismatch")
        require(selected(row, ("trip_id", "vehicle_id", "depart", "status")) == {**selected(event, ("trip_id", "vehicle_id")), "depart": event["t"], "status": "DEPARTED"}, "order terminal row differs")
    first = min(trips.values(), key=lambda r: r["called"])
    require(first["order_ids"] == ["A"] and first["vehicle_id"] == world["first"]["selected_vehicle"] and first["called"] == world["first"]["t"], "first action not bound to trace")
    waiting = {key: observed_orders[key]["depart"] - row["ready"] for key, row in orders.items()}
    transport = sum(c["amount_cents"] for c in cost if c["component"] == "TRANSPORT")
    wait = sum(c["amount_cents"] for c in cost if c["component"] == "VEHICLE_WAIT")
    windows = contract["absolute_service_seconds"]
    return {"first_vehicle": first["vehicle_id"], "departures_s": {o: e["t"] for o, e in completed_orders.items()},
            "trips": len(trips), "terminal_market_vehicles": len(state), "ready_to_departure_s": waiting,
            "max_wait_s": max(waiting.values()), "max_overdue_24_s": max(max(0, s - windows["primary"]) for s in waiting.values()),
            "late_24": sum(s > windows["primary"] for s in waiting.values()),
            "late_48": sum(s > windows["secondary"] for s in waiting.values()), "transport_cents": transport, "wait_cents": wait, "cash_cents": transport + wait}


def check_information(contract, worlds):
    runs = [run for w in worlds.values() for run in w["arms"].values()]
    first = runs[0]["first"]
    reveal = contract["reveal_seconds"]
    stable = lambda f: {k: v for k, v in f.items() if k not in ("selected_index", "selected_vehicle")}
    for run in runs:
        cur = run["first"]
        require(stable(cur) == stable(first) and run["prefix"] == runs[0]["prefix"], "public prefixes/menus before first choice differ")
        require(cur["t"] < reveal and cur["public_open_ready_ids"] == ["A"] and not cur["known_announced"], "future was revealed before first choice")
        require(cur["prefix_rows"] == len(run["prefix"]) and all(r["t"] <= cur["t"] and digest_ok(r["row_sha256"]) for r in run["prefix"]), "invalid public prefix")
        for r in run["prefix"] + run["pre_reveal_quotes"]:
            require(digest_ok(r["row_sha256"]), "invalid public row digest")
            if r["kind"] == "PUBLIC_EVENT":
                require(r["event"].get("order_id", "A") == "A", "future order appeared in public event")
            else:
                require(set(r["public_open_ready_ids"]) <= {"A"} and not r["known_announced"], "unknown order appeared in visible quote")
        require(all(r["t"] < reveal for r in run["pre_reveal_quotes"]), "quote is not pre-reveal")
        pre_events = run["pre_reveal_events"]
        require(all(t < reveal and digest_ok(h) for _, t, h in pre_events), "event is not pre-reveal")
        require({(r["source_line"], r["t"]) for r in run["events"] if r["t"] < reveal} <= {(i, t) for i, t, _ in pre_events}, "projected pre-reveal event missing descriptor")
        menu = indexed(cur["menu"], "index")
        require(cur["selected_index"] in menu and menu[cur["selected_index"]]["vehicle_id"] == cur["selected_vehicle"], "chosen option outside first menu")
    menu = first["menu"]
    require(len(menu) == 2, "benchmark requires two first options")
    shared_keys = ("model", "quote_cents", "route", "ticket_ids", "units", "layout_sha256", "stage")
    require(selected(menu[0], shared_keys) == selected(menu[1], shared_keys) and digest_ok(menu[0]["layout_sha256"]), "first offers are not matched")
    require(menu[0]["rank"][:-1] == menu[1]["rank"][:-1] and menu[0]["stage"] == "MARKET", "other rank field differs at first choice")
    same_action = {}
    for arm in ("normal", "alternate"):
        left, right = [w["arms"][arm] for w in worlds.values()]
        require(left["first"]["selected_vehicle"] == right["first"]["selected_vehicle"], "same arm chose different first vehicle before reveal")
        for field in ("pre_reveal_events", "pre_reveal_quotes"):
            require(left[field] == right[field], f"same action has different pre-reveal {field}")
        same_action[arm] = {"events": len(left["pre_reveal_events"]), "quotes": len(left["pre_reveal_quotes"])}
    return {"first_public_rows": len(runs[0]["prefix"]), "first_offer_vehicles": [s["vehicle_id"] for s in menu], "same_action_pre_reveal_rows": same_action}


def best_matching(neighbours, keys, used=frozenset()):
    if not keys:
        return 0
    choices = [best_matching(neighbours, keys[1:], used)]
    choices.extend(1 + best_matching(neighbours, keys[1:], used | {v}) for v in neighbours[keys[0]] - used)
    return max(choices)


def two_action_bound(cells, key):
    pairs = [(w["normal"][key], w["alternate"][key]) for w in cells.values()]
    require(len(pairs) == 2, "expected two futures")
    a, b = pairs[0]
    c, d = pairs[1]
    weights = {Fraction(0), Fraction(1)}
    if (a - b) != (c - d):
        intersection = Fraction(d - b, (a - b) - (c - d))
        if 0 <= intersection <= 1:
            weights.add(intersection)
    risk, weight = min((max(p * x + (1 - p) * y for x, y in pairs), p) for p in weights)
    return {"deterministic_minimax": min(max(a, c), max(b, d)), "oblivious_randomized_minimax_expected": str(risk),
            "weight_normal": str(weight), "adaptive_after_observing_first_action": min(max(a, c), max(b, d))}


def capacity_bound(contract, worlds, cells, info):
    all_orders = [o for world in worlds.values() for o in world["fixture_orders"]]
    first_orders = [indexed(world["fixture_orders"], "id")["A"] for world in worlds.values()]
    require(first_orders[0] == first_orders[1], "first ticket is not shared")
    first = first_orders[0]
    roster = contract["roster"]
    primary = contract["absolute_service_seconds"]["primary"]
    first_due = first["ready"] + primary
    reveal = contract["reveal_seconds"]
    require(first["open"] == first["ready"] == 0 and first_due < reveal, "first deadline not before suffix reveal")
    size = len(first["units"])
    require(all(o["kg"] == first["kg"] and len(o["units"]) == size for o in all_orders), "capacity witness requires equal-sized tickets")
    require(max(m["max_kg"] for m in contract["models"].values()) < 2 * first["kg"], "some vehicle could carry two tickets")
    first_candidates = {vid for vid, v in roster.items() if model_fits(contract, v, [first])}
    require(first_candidates == set(info["first_offer_vehicles"]), "first menu lacks an eligible roster vehicle")
    response_load = contract["response_seconds"] + load_duration(contract, size)
    earliest_first = first["ready"] + response_load
    earliest_reused = earliest_first + contract["return_seconds"] + response_load
    suffix_due = reveal + primary
    require(contract["return_seconds"] > primary and earliest_reused > suffix_due, "repeat capacity may invalidate the Hall bound")
    all_adjacency = {r: sorted(v for v, spec in roster.items() if model_fits(contract, spec, [{**first, "route": r}])) for r in contract["route_ring"]}
    branches = {}
    for world, data in worlds.items():
        suffix = [o for o in data["fixture_orders"] if o["id"] != first["id"]]
        require(len(suffix) == 2 and all(o["open"] == o["ready"] == reveal and o["route"] == world for o in suffix), "suffix visibility or route differs")
        branches[world] = {}
        for arm, result in cells[world].items():
            early_vehicle = result["first_vehicle"]
            possible = {o["id"]: {v for v, params in roster.items() if v != early_vehicle and model_fits(contract, params, [o])} for o in suffix}
            deficiency = len(suffix) - best_matching(possible, list(possible))
            require(result["departures_s"]["A"] <= first_due and deficiency == result["late_24"], "observed trace not tight against optimistic graph")
            branches[world][arm] = {"first_vehicle": early_vehicle, "suffix_neighbours": {o: sorted(v) for o, v in possible.items()}, "suffix_late_lower": deficiency}
    require({tuple(b[a]["suffix_late_lower"] for a in ("normal", "alternate")) for b in branches.values()} == {(1, 0), (0, 1)}, "nonmatching loss matrix")
    return {"eligible_without_prior_use": all_adjacency, "branches": branches, "initial_due_s": first_due, "reveal_s": reveal,
            "earliest_initial_depart_s": earliest_first, "earliest_first_vehicle_next_depart_s": earliest_reused,
            "suffix_due_s": suffix_due, "reused_vehicle_min_lateness_s": earliest_reused - suffix_due,
            "if_initial_missed_min_late_tickets": 1}


def recount(data):
    require(data["schema"] == "finite-fleet-ledger-v1", "unexpected ledger schema")
    contract, worlds = data["contract"], data["worlds"]
    require(contract["scenario"] == "LOW" and set(worlds) == {"L2", "L4"}, "unexpected archived design")
    require(all(set(w["arms"]) == {"normal", "alternate"} for w in worlds.values()), "missing arm")
    info = check_information(contract, worlds)
    cells = {w: {a: inspect_world(contract, box["fixture_orders"], run) for a, run in box["arms"].items()} for w, box in worlds.items()}
    capacity = capacity_bound(contract, worlds, cells, info)
    deltas = {w: v["alternate"]["cash_cents"] - v["normal"]["cash_cents"] for w, v in cells.items()}
    regrets = {w: {a: r["cash_cents"] - min(x["cash_cents"] for x in v.values()) for a, r in v.items()} for w, v in cells.items()}
    return {"status": "TRACE_RECOUNT_PASS", "scope": "archived traces; no geometry or engine execution",
            "information": info, "cells": cells, "availability_24h": capacity,
            "paired_alt_minus_normal_cents": deltas,
            "worst_absolute_paired_cash_difference_cents": max(map(abs, deltas.values())),
            "worst_same_future_cash_regret_cents": {a: max(v[a] for v in regrets.values()) for a in ("normal", "alternate")},
            "late_24_minimax": two_action_bound(cells, "late_24"), "late_48_minimax": two_action_bound(cells, "late_48")}


def main():
    directory = Path(__file__).resolve().parent
    try:
        verify_package(directory)
        result = recount(json.loads((directory / "ledger.json").read_text(encoding="utf-8")))
    except (Invalid, KeyError, TypeError, ValueError, OSError) as error:
        print(f"REJECTED: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
