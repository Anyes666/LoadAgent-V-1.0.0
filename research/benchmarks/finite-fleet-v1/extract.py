"""Project the frozen synthetic R09 files into a portable ledger. Never runs the simulator."""

import argparse
from collections import Counter
import csv
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


FUTURES = {"HB": "L2", "CC": "L4"}
EVENT_KEYS = {
    "ORDER_OPEN": ("order_id", "route"),
    "ORDER_READY": ("order_id", "route", "pieces"),
    "CALLED": ("vehicle_id", "cycle", "demand_route", "eligible", "scheduled_arrival", "vehicle_type", "offered_quote_cents", "booking_order_ids"),
    "VEHICLE_ARRIVED": ("vehicle_id", "cycle", "eligible"),
    "START_LOADING": ("trip_id", "vehicle_id", "cycle", "route", "order_ids", "hu_count", "locked_quote_cents"),
    "RESOURCE_ACQUIRED": ("trip_id", "pool", "unit"),
    "COST_BOOKED": ("vehicle_id", "cycle", "trip_id", "component", "start", "end", "amount_cents"),
    "CARGO_PLACED": ("trip_id", "vehicle_id", "order_id", "hu_id", "pieces", "kg", "seq", "stage_cell", "feeder_id", "loader_id", "feed_start", "handoff"),
    "RESOURCE_RELEASED": ("trip_id", "pool", "unit"),
    "LOADING_COMPLETED": ("trip_id", "vehicle_id"),
    "DISPATCH": ("trip_id", "vehicle_id", "cycle", "route", "order_ids", "return_due"),
    "VEHICLE_RETURN": ("vehicle_id", "cycle", "trip_id"),
    "HORIZON_END": ("orders_by_state", "active_holds", "vehicle_state"),
}
MENU_KEYS = ("index", "vehicle_id", "model", "quote_cents", "route", "ticket_ids", "units", "layout_sha256", "eligible_routes", "rank", "stage")
FLEET_KEYS = ("home", "eligible", "status", "cycle", "arrived", "trip_id", "called")
TRIP_TIMES = ("called", "arrived", "start", "load_end", "depart", "return_due", "planned_load_end", "planned_depart")
COST_TEXT = ("vehicle_id", "trip_id", "component")
COST_INT = ("cycle", "start", "end", "amount_cents")


def binary_sha(raw):
    return sha256(raw).hexdigest()


def canonical_sha(data):
    return binary_sha(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8"))


def pick(row, keys):
    return {key: row[key] for key in keys}


def integral(value):
    parsed = Decimal(str(value))
    if parsed != int(parsed):
        raise ValueError("Expected an integer in the frozen fixture")
    return int(parsed)


def volume_cm3(m3):
    return int((Decimal(str(m3)) * 1_000_000).quantize(Decimal(1), rounding=ROUND_HALF_UP))


class Archive:
    def __init__(self, root):
        self.root = root
        self.sources = {}
        self.labels = {}

    def text(self, path):
        data = (self.root / path).read_bytes()
        self.sources[path] = binary_sha(data)
        return data.decode("utf-8-sig")

    def object(self, path):
        return json.loads(self.text(path))

    def json_lines(self, path):
        return [json.loads(line) for line in self.text(path).splitlines() if line]

    def csv_rows(self, path):
        return list(csv.DictReader(StringIO(self.text(path), newline="")))

    def anonymize(self, value):
        if isinstance(value, str):
            return self.labels.get(value, value)
        if isinstance(value, list):
            return [self.anonymize(v) for v in value]
        if isinstance(value, dict):
            return {self.anonymize(k): self.anonymize(v) for k, v in value.items()}
        return value


def project_public(row):
    view = {"t": row["t"], "kind": row["kind"], "row_sha256": canonical_sha(row)}
    if row["kind"] == "PUBLIC_EVENT":
        event = row["event"]
        view["event"] = {k: event[k] for k in ("kind", "order_id", "route") if k in event}
    else:
        view.update(pick(row, ("route", "public_open_ready_ids", "known_announced")))
    return view


def project_order(row):
    return {
        **pick(row, ("id", "route", "open", "ready", "pieces")),
        "kg": integral(row["kg"]), "volume_cm3": volume_cm3(row["m3"]),
        "units": [{**pick(u, ("id", "pieces")), "kg": integral(u["kg"])} for u in row["hus"]],
    }


def project_csv_orders(rows):
    return [{**pick(r, ("id", "route", "status", "trip_id", "vehicle_id")),
             **{k: integral(r[k]) for k in ("pieces", "kg", "open", "ready", "depart")},
             "volume_cm3": volume_cm3(r["m3"])} for r in rows]


def project_csv_trips(rows):
    return [{**pick(r, ("trip_id", "route", "vehicle_id", "vehicle_type", "status")),
             **{k: integral(r[k]) for k in (*TRIP_TIMES, "cycle", "hu_count", "pieces", "kg", "locked_quote_cents", "placed")},
             "order_ids": json.loads(r["orders_json"]), "volume_cm3": volume_cm3(r["m3"]),
             "envelope_cm3": volume_cm3(r["hu_envelope_m3"])} for r in rows]


def project_run(source, path, reveal):
    initial = source.object(path + "/initial-fleet.json")
    terminal = source.object(path + "/terminal_vehicles.json")
    raw = source.json_lines(path + "/events.jsonl")
    rows = source.csv_rows(path + "/costs.csv")
    status = source.object(path + "/run_status.json")
    action = source.object(path + "/first-action.json")
    state = action["pre_action"]
    chosen = action["chosen"]
    quotes = source.json_lines(path + "/public-quotation.jsonl")
    return {
        "fleet_initial": {vid: pick(row, FLEET_KEYS) for vid, row in initial.items()},
        "fleet_terminal": {vid: pick(row, FLEET_KEYS) for vid, row in terminal.items()},
        "status": pick(status, ("status", "horizon", "orders", "completed", "trips")),
        "events": [{"source_line": i, **pick(e, ("t", "kind", *EVENT_KEYS[e["kind"]]))}
                   for i, e in enumerate(raw, 1) if e["kind"] in EVENT_KEYS],
        "orders": project_csv_orders(source.csv_rows(path + "/orders.csv")),
        "trips": project_csv_trips(source.csv_rows(path + "/trips.csv")),
        "costs": [{**pick(r, COST_TEXT), **{k: integral(r[k]) for k in COST_INT}} for r in rows],
        "prefix": [project_public(r) for r in source.object(path + "/first-public-prefix.json")],
        "pre_reveal_quotes": [project_public(r) for r in quotes if r["t"] < reveal],
        "pre_reveal_events": [[i, e["t"], canonical_sha(e)] for i, e in enumerate(raw, 1) if e["t"] < reveal],
        "first": {
            **pick(action, ("t", "observation_sha256", "full_prefix_sha256", "prefix_rows", "selected_index")),
            **pick(state, ("route", "public_open_ready_ids", "known_announced", "lead_seconds", "resources_available")),
            "menu": [pick(m, MENU_KEYS) for m in state["candidate_menu"]],
            "selected_vehicle": chosen["vehicle_id"],
        },
    }


def build(root):
    source = Archive(root)
    raw_contract = source.object("inputs/fleet-contract-v2.json")
    lanes = raw_contract["route_ring"]
    models = list(raw_contract["truck_specs"])
    source.labels = {**{lane: f"L{i}" for i, lane in enumerate(lanes, 1)},
                     **{model: f"M{i}" for i, model in enumerate(models, 1)}}
    frozen = "simulation/frozen-inputs"
    fx = "simulation/four-01"
    design = source.object(frozen + "/design-freeze.json")
    manifest = source.object(frozen + "/input-manifest.json")
    config = source.object(fx + "/HB/normal/config.json")
    theory = source.object("proof/theory-freeze.json")
    reveal = design["future_open_and_ready_s"]
    contract = {
        **pick(raw_contract, ("scenario", "vehicles_per_home", "horizon_seconds", "response_seconds", "return_seconds", "route_ring", "roster", "quotes_cents")),
        **pick(config, ("free_seconds", "wait_cents_per_hour", "feed_seconds", "loading_seconds_per_hu", "departure_seconds")),
        "absolute_service_seconds": theory["absolute_service_s"],
        "models": {k: {"max_kg": s["max_kg"], "max_volume_cm3": volume_cm3(s["max_m3"])} for k, s in raw_contract["truck_specs"].items()},
        "reveal_seconds": reveal, "initial_state": theory["initial_status"],
    }
    worlds = {}
    certificate_status = {}
    for raw_world, world in FUTURES.items():
        p = frozen + "/" + raw_world + ".json"
        orders = [project_order(o) for o in source.object(p)]
        if source.sources[p] != manifest["scenarios"][raw_world]["sha256"]:
            raise ValueError("Frozen order hash differs from the R09 input manifest")
        arms = {}
        for arm in ("normal", "alternate"):
            run = fx + "/" + raw_world + "/" + arm
            arms[arm] = project_run(source, run, reveal)
            certificate_status[world + "/" + arm] = source.object(run + "/departure-certificate.json")["status"]
        worlds[world] = {"fixture_orders": orders, "arms": arms}

    for original in (fx + "/comparison.json", fx + "/verification.json", fx + "/run-gate.json",
                     "reviewer/recount.json", "reviewer/named-fleet-confirmation.json",
                     "proof/verification.json", "proof/world-crosscheck.json"):
        source.object(original)

    data = source.anonymize({"schema": "finite-fleet-ledger-v1", "contract": contract, "worlds": worlds})
    provenance = {
        "original_batch": "RUN_20261202_003130_finite-fleet",
        "source_hashes_relative_to_original_batch": source.sources,
        "pseudonyms": {
            "lanes": "L1 through L4 follow the frozen route_ring sequence; the worlds are named by the eligible suffix lane.",
            "models": "M1 and M2 follow the order of the two truck_specs keys in the frozen contract.",
            "archived_worlds": {v: k for k, v in FUTURES.items()},
            "identifiers": "Order, unit, trip and vehicle identifiers are those of the constructed fixtures, not real identities.",
        },
        "projected_events_by_kind": {k: list(v) for k, v in EVENT_KEYS.items()},
        "row_digest": "SHA-256 of original row as UTF-8 JSON, sorted keys, no spaces, no ASCII escaping. Data with omitted fields cannot reproduce these row hashes.",
        "original_departure_certificate_status": certificate_status,
        "projection_counts": {w + "/" + a: dict(Counter(e["kind"] for e in r["events"]))
                              for w, wf in worlds.items() for a, r in wf["arms"].items()},
    }
    return data, provenance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="path to the archived R09 run directory")
    parser.add_argument("destination", type=Path, help="existing empty or working directory for projected files")
    args = parser.parse_args()
    data, provenance = build(args.source)
    for name, result in (("ledger.json", data), ("provenance.json", provenance)):
        (args.destination / name).write_bytes((json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
