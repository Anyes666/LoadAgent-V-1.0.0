"""Verify exactly three supplied booking layouts from the archived BASE prefix."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[3]
RUN = ROOT / "artifacts/four-lane-task-plan/RUN_20261119_201332_f075"
ENGINE = ROOT / "warehouse_execution/competition_docks/economic_20h"
T = 156900
FIRST_LINE = 377
SELECTED = "V2-03"
ALTERNATE = "V1-04"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check_prefix():
    world = RUN / "raw/world"
    config = read_json(world / "config.json")
    recorded_hashes = read_json(RUN / "raw/execution.json")["code_hashes"]
    matched = {}
    for name in ("constraints.py", "loading_sequence.py", "fleet.py", "pricing_gate.py"):
        matched[name] = digest(ENGINE / name)
        require(matched[name] == recorded_hashes[name], f"SOURCE_HASH_MISMATCH_{name}")
    current_engine = digest(ENGINE / "shared_sim.py")
    require(config["engine_sha256"] == recorded_hashes["shared_sim.py"], "ARCHIVE_ENGINE_HASH_MISMATCH")

    sys.path[:0] = [str(ENGINE), str(ROOT)]
    from constraints import VERSION, Rejected, digest as layout_digest, metrics, ordered_check
    from fleet import QUOTES, TARIFF_VERSION, truck_for
    from pricing_gate import decision
    from workbench.competition.input import orders, parse_workbook

    workbook_path, = (RUN / "inputs").glob("*.xlsx")
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    try:
        source_rows, _ = orders(None, parse_workbook(workbook_path.read_bytes(), workbook_path.name, workbook))
    finally:
        workbook.close()
    source_hash = sha256(json.dumps(source_rows, ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    require(source_hash == config["order_sha256"], "RECONSTRUCTED_SOURCE_HASH_MISMATCH")
    require(config["scenario"] == "BASE" and config["vehicles_per_home"] == 4, "WRONG_FLEET")
    require(VERSION == config["layout_version"], "CONTRACT_MISMATCH")
    require(TARIFF_VERSION == config["tariff"]["version"], "TARIFF_VERSION_MISMATCH")

    events_path = world / "events.jsonl"
    prefix = []
    observed_calls = {}
    with events_path.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            event = json.loads(line)
            if line_no < FIRST_LINE:
                prefix.append(event)
                continue
            if event["kind"] == "CALLED" and event["vehicle_id"] in (SELECTED, ALTERNATE):
                observed_calls.setdefault(event["vehicle_id"], (line_no, event))
                if len(observed_calls) == 2:
                    break
    prefix_kinds = Counter(event["kind"] for event in prefix)
    require(set(prefix_kinds) == {"ORDER_OPEN", "ORDER_READY", "RESOURCE_BLOCK"}, "PREFIX_LIFECYCLE")
    require(all(e["t"] <= T and "vehicle_id" not in e for e in prefix), "PREFIX_VEHICLE_STATE")
    call_line, call = observed_calls[SELECTED]
    require(call_line == FIRST_LINE and call["t"] == T, "WRONG_FIRST_CALL")
    route = call["demand_route"]
    booked_ids = call["booking_order_ids"]
    ready_events = {e["order_id"]: e["t"] for e in prefix if e["kind"] == "ORDER_READY" and e["route"] == route}
    selected_rows = [row for row in source_rows if row["id"] in booked_ids]
    require(
        [row["id"] for row in selected_rows] == booked_ids
        and {row["id"]: row["ready"] for row in selected_rows} == ready_events
        and all(row["route"] == route for row in selected_rows),
        "PREFIX_WHOLE_ORDER_MISMATCH",
    )
    hus = {hu["id"]: hu for row in selected_rows for hu in row["hus"]}
    oldest_ready = min(ready_events.values())
    require(
        len(selected_rows) == call["observed_ready_count"] == 40
        and len(hus) == call["observed_ready_hus"] == 50
        and oldest_ready == call["oldest_ready"],
        "PREFIX_COUNT_MISMATCH",
    )
    require(
        call["call_mode"] == config["call_mode"] == "near_start"
        and call["call_reason"] == "NEAR_TICKET_COUNT"
        and len(selected_rows) >= config["near_start_min_orders"],
        "CALL_THRESHOLD_MISMATCH",
    )

    truck_profiles, roster = {}, {}
    ring = config["route_ring"]
    lead = config["response_seconds"]
    for vehicle_id in (SELECTED, ALTERNATE):
        home_index = int(vehicle_id.split("-")[0][1:]) - 1
        slot = int(vehicle_id.split("-")[1])
        require(1 <= slot <= config["vehicles_per_home"], "MISSING_INITIAL_VEHICLE")
        eligible = [ring[home_index]]
        if slot % 2 == 0:
            eligible.append(ring[(home_index + 1) % len(ring)])
        line_no, observed = observed_calls[vehicle_id]
        truck = truck_for(vehicle_id)
        quote = QUOTES[route][truck["type"]]
        gate = decision(selected_rows, route, T, truck=truck, lead=lead)
        require(
            route in eligible and eligible == observed["eligible"]
            and truck == config["truck_specs"][observed["vehicle_type"]]
            and quote == config["tariff"]["quotes_cents"][route][truck["type"]]
            and observed["cycle"] == 1 and observed["t"] >= T and observed["demand_route"] == route
            and quote == observed["offered_quote_cents"] and gate == "AGED_SERVICE",
            "FLEET_QUOTE_OR_GATE_MISMATCH",
        )
        truck_profiles[vehicle_id] = truck
        roster[vehicle_id] = {
            "pre_call_state_reconstructed": "MARKET", "pre_call_cycle": 0,
            "eligible_routes": eligible, "vehicle_type": truck["type"],
            "vehicle_size_cm": [truck[n] for n in ("length_cm", "width_cm", "height_cm")],
            "lead_seconds": lead, "quote_cents": quote, "gate": gate,
            "first_observed_call": {"line": line_no, "t": observed["t"], "cycle": observed["cycle"]},
        }

    original = call["booking_placements"]
    from_truck, to_truck = truck_profiles[SELECTED], truck_profiles[ALTERNATE]
    dx = (to_truck["length_cm"] - from_truck["length_cm"]) / 2
    dy = (to_truck["width_cm"] - from_truck["width_cm"]) / 2
    shifted = [dict(p, x=p["x"] + dx, y=p["y"] + dy) for p in original]
    cases = (
        ("archived_on_selected", SELECTED, (0, 0), original),
        ("archived_on_alternate", ALTERNATE, (0, 0), original),
        ("center_delta_on_alternate", ALTERNATE, (dx, dy), shifted),
    )
    checks = {}
    for name, vehicle_id, shift, layout in cases:
        result = {
            "vehicle_id": vehicle_id, "shift_xy_cm": list(shift), "layout_sha256": layout_digest(layout),
            "sequence_sha256": layout_digest([(p["load_seq"], p["cargo_id"]) for p in layout]),
        }
        checks[name] = result
        truck = truck_profiles[vehicle_id]
        try:
            steps = ordered_check(layout, hus, truck, details=True)
        except Rejected as exc:
            result.update(passed=False, reason=str(exc).split(":", 1)[0])
            continue
        measure = metrics(layout, hus, truck)
        result.update(
            passed=True,
            far_xyz_cm=[max(p[axis] + p["dim_" + axis] for p in layout) for axis in "xyz"],
            cargo_cg_cm=[round(value, 6) for value in measure["cargo_cg_cm"]],
            cg_allowed_xy_cm=[[round(truck["length_cm"] * f, 6) for f in (.3, .7)],
                              [round(truck["width_cm"] * f, 6) for f in (.2, .8)]],
            support_sha256=layout_digest([(s["hu"], s["support_id"], s["supported_kg"]) for s in steps]),
            depth_counts=Counter(s["depth"] for s in steps),
            max_supported_kg=max(s["supported_kg"] for s in steps),
            min_used_support_margin_kg=min(s["bearing_limit_kg"] - s["supported_kg"] for s in steps if s["supported_kg"] > 0),
            front_gap_cm=measure["Gf_cm"],
        )

    return {
        "scope": "archived BASE first booking; no native menu reconstruction or World run",
        "source": {
            "xlsx_sha256": digest(workbook_path), "normalized_orders_sha256": source_hash,
            "raw_order_rows_sha256": digest(RUN / "inputs/order_rows.json"),
            "events_sha256": digest(events_path), "config_sha256": digest(world / "config.json"),
            "matched_modules_sha256": matched, "archived_shared_sim_sha256": config["engine_sha256"],
            "current_shared_sim_sha256": current_engine, "booking_validator": VERSION,
        },
        "prefix": {
            "t": T, "line": FIRST_LINE, "route": route, "prior_event_counts": prefix_kinds,
            "ticket_count": len(selected_rows), "hu_count": len(hus),
            "whole_ticket_set_sha256": layout_digest(booked_ids), "source_hu_sha256": layout_digest(hus),
            "dim_pattern_count": len({(hu["l"], hu["w"], hu["h"]) for hu in hus.values()}),
            "mass_kg": sum(hu["kg"] for hu in hus.values()),
            "oldest_ready": oldest_ready, "oldest_at_projected_arrival_s": T + lead - oldest_ready,
            "scheduled_arrival": call["scheduled_arrival"],
        },
        "vehicles": roster, "checks": checks,
        "alternate_minus_selected_quote_cents": roster[ALTERNATE]["quote_cents"] - roster[SELECTED]["quote_cents"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Default: write the certificate summary to stdout")
    args = parser.parse_args()
    output = json.dumps(check_prefix(), ensure_ascii=True, sort_keys=True, indent=2) + "\n"
    if args.output:
        args.output.write_bytes(output.encode("utf-8"))
    else:
        print(output, end="")
