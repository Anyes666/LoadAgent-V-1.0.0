"""Verify named finite truck cycles against a separately frozen initial fleet contract."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path


EVENTS = {"CALLED", "VEHICLE_ARRIVED", "START_LOADING", "LOADING_COMPLETED",
          "DISPATCH", "VEHICLE_RETURN"}


class EvidenceError(ValueError):
    """The supplied event ledger conflicts with the independent fleet contract."""


def require(condition, code, identity):
    if not condition:
        raise EvidenceError(f"{code}: {identity}")


def require_fields(record, fields, code, identity):
    require(all(key in record and type(record[key]) is type(value) and record[key] == value
                for key, value in fields.items()), code, identity)


def validate_fleet(contract, config, events, terminal, trips, initial):
    """Check a fresh finite World. Unfinished cycles are reported separately."""
    roster = contract["roster"]
    horizon = contract["horizon_seconds"]
    require_fields(config, {k: contract[k] for k in ("scenario", "route_ring", "vehicles_per_home",
                   "horizon_seconds", "response_seconds", "return_seconds")}, "CONFIG", "fleet")
    require(config["service_deadline_seconds"] == horizon, "HORIZON", "fleet")
    require(set(initial) == set(roster) == set(terminal), "ROSTER", "initial or terminal")
    for vid, profile in roster.items():
        require_fields(initial[vid], dict(id=vid, home=profile["home"], eligible=profile["eligible"],
                       status="MARKET", cycle=0, called=None, arrived=None, trip_id=None),
                       "INITIAL_BINDING", vid)
    required_specs = {"type", "length_cm", "width_cm", "height_cm", "max_kg", "rated_m3", "max_m3"}
    for name in {profile["model"] for profile in roster.values()}:
        spec = contract["truck_specs"].get(name, {})
        require(required_specs <= spec.keys(), "INCOMPLETE_MODEL_CONTRACT", name)
        require_fields(config["truck_specs"][name], spec, "MODEL_LIMIT", name)
    vehicles = {vid: dict(stage="MARKET", cycle=0, called=None, arrived=None, trip=None, due=None)
                for vid in roster}
    by_trip = {t["trip_id"]: t for t in trips}
    require(len(by_trip) == len(trips), "DUPLICATE_TRIP", "trips.csv")
    bound_trips = set()
    cycles = []
    counts = Counter()
    last_time = -1
    end_record = None
    for e in events:
        require(end_record is None, "EVENT_AFTER_HORIZON_END", e["kind"])
        t = e["t"]
        require(type(t) is int and 0 <= t <= horizon and t >= last_time, "EVENT_TIME", t)
        last_time = t
        kind = e["kind"]
        if kind == "HORIZON_END":
            require(t == horizon, "HORIZON_END_TIME", t)
            end_record = e
            continue
        if kind not in EVENTS:
            continue
        vid = e["vehicle_id"]
        require(vid in roster, "UNKNOWN_VEHICLE", vid)
        profile, state = roster[vid], vehicles[vid]
        counts[kind] += 1
        if kind == "CALLED":
            require(state["stage"] == "MARKET", "TRUCK_UNAVAILABLE", vid)
            route = e["demand_route"]
            require(route in profile["eligible"], "CALL_INELIGIBLE", vid)
            require_fields(e, dict(eligible=profile["eligible"], vehicle_type=profile["model"],
                           cycle=state["cycle"]+1, scheduled_arrival=t+contract["response_seconds"],
                           offered_quote_cents=contract["quotes_cents"][route][profile["model"]]),
                           "CALL_CONTRACT", vid)
            state.update(stage="CALLED", cycle=e["cycle"], called=t, arrived=None, trip=None,
                         due=t+contract["response_seconds"])
        elif kind == "VEHICLE_ARRIVED":
            require(state["stage"] == "CALLED" and t == state["due"], "ARRIVAL_CLOCK", vid)
            require_fields(e, dict(cycle=state["cycle"], eligible=profile["eligible"]), "ARRIVAL_BINDING", vid)
            state.update(stage="YARD", arrived=t, due=None)
        elif kind == "START_LOADING":
            tid, route = e["trip_id"], e["route"]
            require(state["stage"] == "YARD" and route in profile["eligible"], "START_INELIGIBLE", vid)
            require(tid in by_trip and tid not in bound_trips, "TRIP_ID", tid)
            require_fields(e, dict(cycle=state["cycle"], locked_quote_cents=contract["quotes_cents"][route][profile["model"]]),
                           "START_CONTRACT", vid)
            row = by_trip[tid]
            require_fields(row, dict(vehicle_id=vid, cycle=str(state["cycle"]), route=route,
                           vehicle_type=profile["model"], called=str(state["called"]), arrived=str(state["arrived"]),
                           start=str(t), locked_quote_cents=str(e["locked_quote_cents"])), "TRIP_BINDING", tid)
            bound_trips.add(tid)
            state.update(stage="LOADING", trip=tid)
        elif kind == "LOADING_COMPLETED":
            tid = e["trip_id"]
            require(state["stage"] == "LOADING" and state["trip"] == tid, "LOAD_CYCLE", vid)
            require(by_trip[tid]["load_end"] == str(t), "LOAD_END", tid)
            state["stage"] = "LOADED"
        elif kind == "DISPATCH":
            tid = e["trip_id"]
            require(state["stage"] == "LOADED" and state["trip"] == tid, "DISPATCH_CYCLE", vid)
            due = t + contract["return_seconds"]
            require_fields(e, dict(cycle=state["cycle"], route=by_trip[tid]["route"], return_due=due),
                           "TURNAROUND", tid)
            require_fields(by_trip[tid], dict(depart=str(t), return_due=str(due), status="DEPARTED"),
                           "TRIP_RETURN_DUE", tid)
            state.update(stage="IN_TRANSIT", due=due)
            cycles.append(dict(vehicle_id=vid, cycle=state["cycle"], route=e["route"], trip_id=tid,
                               called=state["called"], arrived=state["arrived"], depart=t, return_due=due))
        else:
            require(state["stage"] == "IN_TRANSIT" and t == state["due"], "RETURN_CLOCK", vid)
            require_fields(e, dict(cycle=state["cycle"], trip_id=state["trip"]), "RETURN_BINDING", vid)
            state.update(stage="MARKET", trip=None, arrived=None, due=None)
    require(set(by_trip) == bound_trips, "UNBOUND_TRIP", sorted(set(by_trip) - bound_trips))
    require(end_record is not None, "MISSING_HORIZON_END", horizon)
    require(end_record.get("vehicle_state") == {vid: row["status"] for vid, row in terminal.items()},
            "HORIZON_FLEET_STATE", horizon)
    outstanding = {}
    for vid, state in vehicles.items():
        require(state["due"] is None or state["due"] > horizon, "MISSING_DUE_EVENT", vid)
        profile = roster[vid]
        final_status = "LOADING" if state["stage"] == "LOADED" else state["stage"]
        require_fields(terminal[vid], dict(id=vid, home=profile["home"], eligible=profile["eligible"],
                       status=final_status, cycle=state["cycle"], called=state["called"],
                       arrived=state["arrived"], trip_id=state["trip"]), "TERMINAL_BINDING", vid)
        if state["stage"] != "MARKET":
            outstanding[vid] = dict(state)
    status = "FULL_FLEET_CLEARED" if not outstanding else "OPEN_AT_CUTOFF"
    return dict(status=status, roster_size=len(roster), counts=dict(counts), cycles=cycles,
                observed_return_count=counts["VEHICLE_RETURN"], outstanding=outstanding)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def world_data(world):
    with (world/"trips.csv").open(encoding="utf-8-sig", newline="") as stream:
        trips = list(csv.DictReader(stream))
    with (world/"events.jsonl").open(encoding="utf-8-sig") as stream:
        events = [json.loads(line) for line in stream]
    return (read_json(world/"config.json"), events, read_json(world/"terminal_vehicles.json"),
            trips, read_json(world/"initial-fleet.json"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("contract", type=Path)
    cli.add_argument("world", type=Path)
    args = cli.parse_args()
    print(json.dumps(validate_fleet(read_json(args.contract), *world_data(args.world)),
                     ensure_ascii=False, indent=2))
