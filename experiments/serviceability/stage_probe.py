"""Inspect competition serviceability on bounded synthetic decision snapshots."""
import argparse
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from importlib.metadata import version
from io import BytesIO
import hashlib
import heapq
import json
import math
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "warehouse_execution/competition_docks/economic_20h"
FIRST = ROOT / "artifacts/research-initiative/RUN_20261201_224127_first-round-audit/raw/boundary"
sys.path[:0] = [str(ENGINE), str(ROOT)]

import batch_pack
from backend import parse
from constraints import ordered_check
from fleet import QUOTES, TRUCKS, market_terms, truck_for
import freight_selection
from loading_sequence import sequence
from pricing_gate import HOURS, MARGIN, TARGET, decision, freight_cents
from shared_sim import (BATCH_HOURS, CLOSE_SEC, FEED_SEC, FREE, HU_SEC, NEAR_AGE,
                        NEAR_HUS, NEAR_TICKETS, PUBLIC_LIMIT, RATE, RESP, STAGING,
                        TURN, World, wait_fee)
from s1_policy import Policy, THRESHOLDS
from workbench.competition.input import FIELDS, NATIVE, SHEET, orders
from openpyxl import Workbook

LANE, OTHER = "兰州", "哈尔滨"
VEHICLE = "V1-01"
TRUCK = truck_for(VEHICLE)
NOW = 21 * 3600
END = NOW + 3600
DEFAULT_REVENUE = 18000
CUBE = (30, 30, 30)
ONE_TRIP = FEED_SEC + HU_SEC + CLOSE_SEC
SIZE_ROWS = ((160, 240, 50), (320, 160, 50), (400, 80, 50))
WITNESS_ORIGINS = ((20, 2), (181, 2), (181, 163))


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def iso_now():
    return datetime.now(timezone.utc).isoformat()


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def order(oid, *, dims=(CUBE,), kg=100, route=LANE, revenue=DEFAULT_REVENUE,
          ready=0, opened=0):
    units = [dict(id=f"{oid}-{i:02}", packaging_kind="parcel", pieces=1, kg=kg,
                  l=x / 100, w=y / 100, h=z / 100, dimension_source="构造示例",
                  category="general", shape="box", fragile=False, can_stack=False,
                  max_top_load_kg=0, unload_seq=1)
             for i, (x, y, z) in enumerate(dims)]
    return dict(id=oid, route=route, open=opened, ready=ready, revenue=revenue,
                hu_rule="EXPLICIT_HANDLING_UNITS_V3", hus=units, pieces=len(units),
                kg=sum(h["kg"] for h in units),
                m3=math.fsum(h["l"] * h["w"] * h["h"] for h in units))


def specification():
    return {
        "book52": [order("A", dims=(CUBE,) * 52)],
        "book53": [order("A", dims=(CUBE,) * 53)],
        "candidates": [order("A", kg=5200), order("B", kg=4900)],
        "scalar_over": [order("S", kg=40001)],
        "scalar_control": [order("S", kg=100)],
        "width_over": [order("G", dims=((30, 246, 30),))],
        "width_control": [order("G", dims=((30, 244, 30),))],
        "miss": [order("MISS", dims=SIZE_ROWS)],
        "staged_49": [order("A", dims=(CUBE,) * 4),
                      order("B", dims=(CUBE,) * 49, route=OTHER)],
        "vehicle_shared": [order("A"), order("B", route=OTHER)],
        "dock_shared": [order("A", dims=(CUBE,) * 52, kg=190), order("B", kg=200)],
        "finance_at": [order("E", kg=6000, revenue=(QUOTES[LANE][TRUCK["type"]] + MARGIN) / 100,
                             ready=NOW - 16 * 3600)],
        "finance_below": [order("E", kg=6000, revenue=(QUOTES[LANE][TRUCK["type"]] + MARGIN - 1) / 100,
                                ready=NOW - 16 * 3600)],
        "age_at": [order("E", ready=NOW - HOURS * 3600)],
        "age_below": [order("E", ready=NOW - HOURS * 3600 + 1)],
        "deadline": [order("H")],
        "top80": [order("A", dims=(CUBE,) * 52), order("B", dims=(CUBE,) * 28)],
        "top81": [order("A", dims=(CUBE,) * 52), order("B", dims=(CUBE,) * 29)],
        "top53": [order("B"), order("A", dims=(CUBE,) * 53)],
        "prefix_a": [order("P"), order("ANN", opened=NOW - 60, ready=NOW + 150),
                     order("HIDDEN-A", opened=NOW + 600, ready=NOW + 600)],
        "prefix_b": [order("P"), order("ANN", opened=NOW - 60, ready=NOW + 240),
                     order("HIDDEN-B", dims=(CUBE,) * 2, opened=NOW + 700, ready=NOW + 800)],
    }


def write_workbook(path, length):
    book = Workbook()
    sheet = book.active
    sheet.title = SHEET
    sheet.append(FIELDS)
    stamp = datetime(2026, 1, 6, 8)
    sheet.append(["D", "D-00", "纸箱", length, 30, 30, 100, 1, "否", "否", 0, 1,
                  LANE, stamp, stamp, DEFAULT_REVENUE, "构造示例", "普货", "长方体"])
    buffer = BytesIO()
    book.save(buffer)
    book.close()
    path.write_bytes(buffer.getvalue())


@contextmanager
def world(out, name, fixture, *, end=END, roster=(VEHICLE,), eligibility=None):
    dest = out / "worlds" / name
    dest.mkdir(parents=True)
    active = World(deepcopy(fixture), Policy(NATIVE, dest), "BASE", "S1", dest,
                   end=end, call_mode="near_start")
    existing = active.vehicles
    active.vehicles = {}
    for vid in roster:
        if vid in existing:
            active.vehicles[vid] = existing[vid]
        else:
            active.vehicles[vid] = {**existing[VEHICLE], "id": vid}
        if eligibility is not None:
            active.vehicles[vid]["eligible"] = list(eligibility[vid])
    try:
        yield active
    finally:
        active.close()


def advance(active, until):
    assert active.t <= until <= active.end
    while active.queue and active.queue[0][0] <= until:
        active.t, _, _, kind, target = heapq.heappop(active.queue)
        active.process(kind, target)
    active.t = until


def arrival(active, at=NOW):
    advance(active, at - RESP)
    active.vehicle_calls()
    advance(active, at)


def snapshot(active, route):
    available = list(active.ready[route])
    free = active.free(route)
    visible, estimates = active.visible(route, min(free["staging"], max(0, (active.end - active.t
                                       - FEED_SEC - CLOSE_SEC) // HU_SEC)))
    return deepcopy(dict(now=active.t, end=active.end, ready=available,
                         visible=[r["id"] for r in visible], forecast=estimates, free=free,
                         holds=active.held, vehicles=active.vehicles, trips=active.trips,
                         order_status=active.order_status, quotes=QUOTES[route]))


def trace_pack(fixture, truck=TRUCK):
    with patch.object(batch_pack, "_layout", wraps=batch_pack._layout) as trace:
        selected, placements = batch_pack.pack_orders(fixture, truck=truck)
    return dict(selected=selected, placements=placements,
                attempted_hus=[[b["cid"] for b in ca.args[0]] for ca in trace.call_args_list])


def ordered_placement(fixture, origins):
    units = {h["id"]: h for o in fixture for h in o["hus"]}
    placed = [dict(cargo_id=hid, x=x, y=y, z=0, dim_x=h["l"] * 100,
                   dim_y=h["w"] * 100, dim_z=h["h"] * 100, orientation=0)
              for (hid, h), (x, y) in zip(units.items(), origins, strict=True)]
    return units, sequence(placed, units)


def certificate(fixture, origins, *, truck=TRUCK):
    units, placed = ordered_placement(fixture, origins)
    replay = ordered_check(placed, units, truck, details=True)
    _, native = batch_pack.certify_orders(fixture, placed, VEHICLE, NATIVE, truck)
    return dict(order_ids=[o["id"] for o in fixture], truck=truck, placements=placed, ordered=replay,
                native={rule["rule_id"]: rule["status"] for rule in native})


def grid_origins(count):
    return [(180 + (i // 6) * 31, 30 + (i % 6) * 31) for i in range(count)]


def booking(out, data):
    results = {}
    for name in ("book52", "book53"):
        fixture = data[name]
        verified = certificate(fixture, grid_origins(fixture[0]["pieces"]))
        matrix = []
        with world(out, name, fixture) as active:
            advance(active, NOW)
            v = active.vehicles[VEHICLE]
            for slots in (52, 53):
                for supply_certificate in (False, True):
                    active.trial_cache.clear()
                    with patch.object(batch_pack, "_layout", wraps=batch_pack._layout) as trace:
                        if supply_certificate:
                            with patch("shared_sim.pack_orders",
                                       return_value=(verified["order_ids"], verified["placements"])):
                                offers = active.offers(LANE, [v], fixture, RESP)
                        else:
                            offers = active.offers(LANE, [v], fixture, RESP)
                    visible, _ = active.visible(LANE, slots)
                    native = active.policy.decide(dict(now=active.t, end=active.end, route=LANE,
                        ready=visible, vehicle=dict(id=VEHICLE, profile=TRUCK, arrived=active.t,
                        kg=TRUCK["max_kg"], m3=TRUCK["max_m3"]), resources={"staging": slots},
                        hu_seconds=HU_SEC, close_seconds=CLOSE_SEC + FEED_SEC))
                    matrix.append(dict(slots_argument=slots, certificate_supplied=supply_certificate,
                        offer_order_ids=[item[2] for item in offers],
                        layout_attempts=len(trace.call_args_list), visible_ids=[o["id"] for o in visible],
                        native_action=native["action"], native_evidence=native["native_evidence"]))
            results[name] = dict(state=snapshot(active, LANE), matrix=matrix, certificate=verified,
                                 booking_gate=decision(fixture, LANE, NOW, truck=TRUCK, lead=RESP))
    return results


def field_probe(inputs):
    observations = {}
    for name in ("valid", "missing_length"):
        path = inputs / f"{name}.xlsx"
        try:
            parsed, _ = orders(None, parse(path.read_bytes(), path.name))
            observations[name] = dict(orders=parsed)
        except ValueError as exc:
            observations[name] = dict(exception_type=type(exc).__name__, exception=str(exc))
    return observations


def packing(data):
    result = {}
    for name in ("candidates", "miss", "width_control", "width_over", "scalar_over", "scalar_control"):
        fixture = data[name]
        result[name] = trace_pack(fixture)
        result[name]["capacity"] = {
            label: dict(weight_delta_kg=truck["max_kg"] - sum(o["kg"] for o in fixture),
                        volume_delta_m3=truck["max_m3"] - sum(o["m3"] for o in fixture),
                        minimum_width_clearance_cm=min(truck["width_cm"] - h["w"] * 100
                            for o in fixture for h in o["hus"]))
            for label, truck in TRUCKS.items()
        }
    result["candidates"]["singleton_traces"] = {o["id"]: trace_pack([o]) for o in data["candidates"]}
    result["candidates"]["singleton_certificates"] = {
        o["id"]: certificate([o], [(325, 107.5)]) for o in data["candidates"]}
    result["candidates"]["full_trial_order_ids"] = [o["id"] for o in data["candidates"]]
    result["miss"]["witness"] = certificate(data["miss"], WITNESS_ORIGINS)
    result["width_control"]["witness"] = certificate(data["width_control"], [(325, .5)])
    return result


def resources(out, data):
    result = {}
    with world(out, "vehicle_shared", data["vehicle_shared"], end=NOW + TURN + 3600,
               roster=("V1-02",)) as w:
        advance(w, NOW - RESP)
        w.vehicle_calls()
        result["called"] = snapshot(w, OTHER)
        result["called_accepted"] = w.decide_route(OTHER)
        result["called_last_block"] = w.last_block.get(OTHER)
        advance(w, NOW)
        result["yard"] = snapshot(w, OTHER)
        _, supply = w.public_context(OTHER, w.vehicles["V1-02"], list(w.ready[OTHER].values()))
        result["yard_supply"] = supply
        result["yard_eligible_offer"] = [o[2] for o in w.offers(OTHER, [w.vehicles["V1-02"]],
                                                    list(w.ready[OTHER].values()), 0)]
        result["first_accepted"] = w.decide_route(LANE)
        result["loading"] = snapshot(w, OTHER)
        result["loading_accepted"] = w.decide_route(OTHER)
        result["loading_last_block"] = w.last_block.get(OTHER)
        advance(w, NOW + ONE_TRIP)
        result["transit"] = snapshot(w, OTHER)
        result["transit_accepted"] = w.decide_route(OTHER)
        result["transit_last_block"] = w.last_block.get(OTHER)
        _, supply = w.public_context(OTHER, w.vehicles["V1-02"], list(w.ready[OTHER].values()))
        result["transit_supply"] = supply
        advance(w, NOW + ONE_TRIP + TURN)
        result["returned"] = snapshot(w, OTHER)
    with world(out, "dock_shared", data["dock_shared"], roster=(VEHICLE, "V1-05")) as w:
        arrival(w)
        result["dock_first_accepted"] = w.decide_route(LANE)
        w.vehicle_calls()
        advance(w, NOW + RESP)
        result["dock_occupied"] = snapshot(w, LANE)
        result["dock_blocked_accepted"] = w.decide_route(LANE)
        depart = next(iter(w.trips.values()))["planned_depart"]
        advance(w, depart)
        result["dock_released"] = snapshot(w, LANE)
        result["dock_released_accepted"] = w.decide_route(LANE)
        advance(w, depart + ONE_TRIP)
        result["dock_terminal"] = snapshot(w, LANE)
    with world(out, "staged_49", data["staged_49"], roster=(VEHICLE, "V2-01")) as w:
        arrival(w)
        result["staging_idle"] = snapshot(w, OTHER)
        result["staging_first_accepted"] = w.decide_route(LANE)
        result["staging_held"] = snapshot(w, OTHER)
        result["staging_held_accepted"] = w.decide_route(OTHER)
        depart = next(iter(w.trips.values()))["planned_depart"]
        advance(w, depart)
        result["staging_released"] = snapshot(w, OTHER)
        result["staging_released_accepted"] = w.decide_route(OTHER)
    for name in ("vehicle_shared", "dock_shared", "staged_49"):
        result[name + "_blocks"] = [e for e in rows(out / "worlds" / name / "events.jsonl")
                                     if e["kind"] == "RESOURCE_BLOCK"]
    return result


def release_probes(out, data):
    finance = {}
    for name in ("finance_at", "finance_below", "age_at", "age_below"):
        fixture = data[name]
        finance[name] = dict(gate=decision(fixture, LANE, NOW, truck=TRUCK),
                            gate_at_call=decision(fixture, LANE, NOW, truck=TRUCK, lead=RESP),
                            age_seconds=NOW - fixture[0]["ready"],
                            fill=max(fixture[0]["kg"] / TRUCK["max_kg"],
                                     fixture[0]["m3"] / TRUCK["max_m3"]),
                            contribution_cents=freight_cents(fixture[0]) - QUOTES[LANE][TRUCK["type"]])
    for fee_seconds in (FREE, FREE + 1):
        name = f"waiting_fee_{fee_seconds}"
        fixture = data["finance_at"]
        with world(out, name, fixture) as w:
            arrival(w, at=NOW - fee_seconds)
            advance(w, NOW)
            finance[name] = dict(state=snapshot(w, LANE),
                                 wait_cents=wait_fee(w.vehicles[VEHICLE]["arrived"], NOW),
                                 accepted=w.decide_route(LANE))
        for table in ("decisions", "financial"):
            finance[name][table] = rows(out / "worlds" / name / (table + ".jsonl"))
    deadline = {}
    for remaining in (ONE_TRIP - 1, ONE_TRIP):
        name = f"deadline_{remaining}"
        fixture = data["deadline"]
        with world(out, name, fixture, end=NOW + remaining) as w:
            arrival(w)
            deadline[str(remaining)] = dict(state=snapshot(w, LANE), accepted=w.decide_route(LANE))
            advance(w, w.end)
            deadline[str(remaining)]["terminal"] = snapshot(w, LANE)
        deadline[str(remaining)]["events"] = rows(out / "worlds" / name / "events.jsonl")
    return finance, deadline


def topup_probes(out, data):
    result = {}
    for name in ("top80", "top81", "top53"):
        fixture = data[name]
        with world(out, name, fixture) as w:
            arrival(w)
            result[name] = dict(state=snapshot(w, LANE), accepted=w.decide_route(LANE))
            result[name]["result"] = snapshot(w, LANE)
        result[name]["topups"] = rows(out / "worlds" / name / "topups.jsonl")
        result[name]["decisions"] = rows(out / "worlds" / name / "decisions.jsonl")
    fixture = data["top81"]
    units, placed = ordered_placement(fixture, grid_origins(81))
    result["top81"]["count_only_relaxed_ordered_recheck"] = ordered_check(
        placed, units, {**TRUCK, "trip_hu_limit": 81}, details=True)
    result["top81"]["count_only_relaxed_placements"] = placed
    try:
        ordered_check(placed, units, TRUCK)
    except ValueError as exc:
        result["top81"]["fixed_combination_ordered_recheck"] = str(exc)
    try:
        batch_pack.certify_orders(fixture, placed, VEHICLE, NATIVE, TRUCK)
    except ValueError as exc:
        result["top81"]["fixed_combination_native_recheck"] = str(exc)
    return result


def solver_probe(data):
    base, addon = data["top80"]
    original_solver = freight_selection.cp_model.CpSolver
    result = {}
    for name, limit in (("default", None), ("budget_zero", 0.0)):
        trace = {}

        class TracedSolver(original_solver):
            def Solve(self, model, *args, **kwargs):
                trace["original_parameters"] = str(self.parameters)
                if limit is not None:
                    self.parameters.max_deterministic_time = limit
                trace["effective_parameters"] = str(self.parameters)
                status = super().Solve(model, *args, **kwargs)
                trace["solver_response"] = self.ResponseStats()
                return status

        with patch.object(freight_selection.cp_model, "CpSolver", TracedSolver):
            picked, status = freight_selection.solve_mix([base], [addon], 80, NOW, 0, TRUCK,
                                                        QUOTES[LANE][TRUCK["type"]])
        result[name] = dict(status=status, selected=[o["id"] for o in picked], **trace)
    return result


def prefix(out, data):
    result = {}
    for name in ("prefix_a", "prefix_b"):
        fixture = data[name]
        with world(out, name, fixture) as w:
            arrival(w)
            before = snapshot(w, LANE)
            with patch.object(w.policy, "decide", wraps=w.policy.decide) as trace:
                picked = w.decide_route(LANE)
            observation = trace.call_args.args[0]
        directory = out / "worlds" / name
        native = rows(directory / "native.jsonl")
        result[name] = dict(complete_input_sha256=digest(fixture), private_world_before=before,
                            observed_policy_request=observation,
                            observation_sha256=digest(observation), accepted=picked, native=native,
                            decisions=rows(directory / "decisions.jsonl"),
                            events_sha256=digest(rows(directory / "events.jsonl")))
    return result


def is_native_pass(certificate_row):
    return Counter(certificate_row["native"].values()) == {"pass": 13, "report_only": 1}


def read_existing():
    outcomes = load(FIRST / "outcomes.json")
    witnesses = load(FIRST / "witnesses.json")
    evidence = {}
    for name, row in outcomes.items():
        target = FIRST / name
        replay = load(target / "replay.json")
        state = load(target / "state.json")
        saved_hashes = replay["business"]["competition"]["source_sha256"]
        same_economic_files = {p.name: sha(p) == saved_hashes[p.name] for p in ENGINE.glob("*.py")}
        assert sha(target / "input.xlsx") == row["input_sha256"] and all(same_economic_files.values())
        assert state["new_task"]["strategy"] == "S1_BATCH_V2" and state["summary"] == row["summary"]
        lane_events = [e for e in replay["events"] if e.get("route") == LANE]
        lane_departures = [e for e in lane_events if e["kind"] == "DEPARTURE"]
        lane_vehicles = [v for v in replay["vehicles"] if v["lane"] == LANE and v["departure"] is not None]
        assert {(e["vehicle_id"], e["at"]) for e in lane_departures} == {
            (v["id"], v["departure"]) for v in lane_vehicles}
        units = Counter(load_row["cargo_id"] for v in replay["vehicles"] for load_row in v["loads"])
        assert dict(units) == row["loaded_units"]
        evidence[name] = dict(input_sha256=row["input_sha256"], loaded_units=dict(units),
            ready_state=state["state"], active_new_task=state["new_task"],
            lane_departures=lane_departures,
            lane_dispatches=len(lane_departures),
            lane_calls=[e for e in lane_events if e["kind"] == "CALLED"],
            lane_economics=[v["dispatch_economics"] for v in lane_vehicles],
            lane_resource_block_event_count=sum(e["kind"] == "RESOURCE_BLOCK" for e in lane_events),
            source_sha256=saved_hashes, compared_economic_sources=same_economic_files)
    return dict(outcomes=evidence, witnesses=witnesses)


def summarize(result):
    packed, resource = result["packing"], result["resources"]
    booked, cash = result["booking"], result["finance"]
    stages = ("booking", "staging", "solver")
    booking_items = [booked[key]["matrix"][0] for key in ("book52", "book53")]
    block_codes = {key: [e["reason"] for e in resource[key + "_blocks"]]
                   for key in ("vehicle_shared", "dock_shared", "staged_49")}
    combine = result["top_up"]

    def count(topic, unit, grade, observed, unobserved=None, supplemental=None):
        return dict(failure=topic, unit=unit, evidence=grade, detected=sum(observed.values()),
                    denominator=len(observed), observed=observed, unobserved=unobserved,
                    supplemental=supplemental)

    return [
        count("data", "workbook import", "A: actual parser", {
            name: "exception" in item for name, item in result["fields"].items()},
            "True operational measurement error has no paired independent reference."),
        count(stages[0], "whole ticket × natural trial offer at fixed quote",
              "A: actual offer, frozen HTTP readback and injected certificate contrast", {
            name: bool(booked[name]["booking_gate"] and not item["offer_order_ids"]
                       and item["layout_attempts"] == 0 and is_native_pass(booked[name]["certificate"]))
            for name, item in zip(("book52", "book53"), booking_items)}),
        count("candidate_coverage", "target ticket × common ready-set × same truck",
              "B: actual greedy constructor and certified singleton alternative", {
            oid: oid not in packed["candidates"]["selected"]
            and oid in packed["candidates"]["singleton_traces"][oid]["selected"]
            and is_native_pass(packed["candidates"]["singleton_certificates"][oid])
            for oid in packed["candidates"]["full_trial_order_ids"]}),
        count("scalar", "whole ticket × profile set, plus fixed combined trip",
              "B: arithmetic bound and actual constructor or trip checker", {
            name: all(v["weight_delta_kg"] < 0 for v in packed[name]["capacity"].values())
            and not packed[name]["selected"] and not packed[name]["attempted_hus"]
            for name in ("scalar_over", "scalar_control")} | {
            name: item["topups"][0]["available_ids"] != item["topups"][0]["final_ids"]
                  and item.get("fixed_combination_native_recheck") == "CAPACITY_FAILED"
            for name, item in combine.items() if name in ("top80", "top81")}),
        count("geometry_impossible", "whole ticket × four-profile width bound",
              "B: upright side lower bound with in-capacity control", {
            name: all(v["minimum_width_clearance_cm"] < 0 and v["weight_delta_kg"] >= 0
                      and v["volume_delta_m3"] >= 0 for v in packed[name]["capacity"].values())
            and not packed[name]["selected"] and bool(packed[name]["attempted_hus"])
            for name in ("width_over", "width_control")}),
        count("search_miss", "whole ticket × fixed truck with a certified coordinate witness",
              "B: actual constructor and an externally supplied witness", {
            name: bool(packed[name]["attempted_hus"]) and not packed[name]["selected"]
            and is_native_pass(packed[name]["witness"]) for name in ("miss", "width_control")}),
        count(stages[2], "CP-SAT attempt with default deterministic budget",
              "B: instrumented actual solver, original parameter values", {
            "default": result["solver"]["default"]["status"] == "UNKNOWN"},
            "HTTP subprocess timeout (1200 wall seconds) has no monitored attempt in this run.",
            dict(unit="deliberately exhausted deterministic budget attempt",
                detected=int(result["solver"]["budget_zero"]["status"] == "UNKNOWN"),
                denominator=1, evidence="C: real solver with intentionally zero allowance")),
        count(stages[1], "target ticket × actual visible-window query with fixed declared free slots",
              "B: actual visibility, plus two committed-world snapshots", {
            name: not item["visible_ids"] for name, item in zip(("book52", "book53"), booking_items)}
            | {key: "B" not in resource[name]["visible"] for key, name in
               (("concurrent_hold", "staging_held"), ("actual_release_control", "staging_released"))}),
        count("fleet_or_dock", "target ticket × opportunity for current departure",
              "B: genuine committed-world event, reduced synthetic BASE roster", {
            stage: not resource[stage + "_accepted"] and
            resource[stage + "_last_block"][0] == "NO_ELIGIBLE_ARRIVED_VEHICLE"
            and all(v["status"] != "YARD" for v in resource[stage]["vehicles"].values())
            for stage in ("called", "loading", "transit")} | {
            "yard_control": not resource["yard_eligible_offer"],
            "occupied_dock": not resource["dock_blocked_accepted"] and
            "WAREHOUSE_RESOURCE_BUSY" in block_codes["dock_shared"] and resource["dock_occupied"]["free"]["dock"] == 0,
            "released_dock_control": not resource["dock_released_accepted"]}),
        count("economics", "ticket × test of the observed pricing stage",
              "B: actual economic gate and final waiting-fee audit", {
            name: not cash[name]["gate"] for name in ("finance_at", "finance_below", "age_at", "age_below")}
            | {name: any(item["reason"] == "WAIT" for item in cash[name]["financial"])
               for name in (f"waiting_fee_{FREE}", f"waiting_fee_{FREE + 1}")}),
        count("departure_deadline", "ticket × whole-load feasibility at common departure horizon",
              "B: actual event clock, with exact-boundary dispatch control", {
            key: any(e.get("reason") == "HORIZON_REMAINING" for e in item["events"])
            for key, item in result["deadline"].items()},
            "Customer handover deadline is absent from this competition contract."),
    ]


def freeze(out, data):
    inputs = out / "inputs"
    inputs.mkdir()
    start = iso_now()
    write_workbook(inputs / "valid.xlsx", 30)
    write_workbook(inputs / "missing_length.xlsx", None)
    save(inputs / "orders.json", data)
    config = dict(strategy="S1_BATCH_V2", rule="ECONOMIC_20H_V1", api_fleet="UNLIMITED_SOCIAL",
        probe_fleet="BASE subset; dock contention adds a second equivalent 6.8m market vehicle",
        probe_clock="only selected events stepped; normal world handlers; no full run",
        now_seconds=NOW, standard_end_seconds=END, baseline_staging=STAGING,
        public_tickets=PUBLIC_LIMIT, native_thresholds=THRESHOLDS, initial_default_hus=52, trip_hus=80,
        market=market_terms(), prices_cents=QUOTES, truck_specs=TRUCKS, age_hours=HOURS,
        minimum_contribution_cents=MARGIN, fill_threshold=TARGET,
        free_vehicle_wait_seconds=FREE, vehicle_wait_cents_per_hour=RATE,
        load_feed_seconds=FEED_SEC, load_seconds_per_hu=HU_SEC, close_seconds=CLOSE_SEC,
        response_seconds=RESP, finite_fleet_return_seconds=TURN,
        near_start=dict(orders=NEAR_TICKETS, hus=NEAR_HUS, age_seconds=NEAR_AGE, cutoff_seconds=BATCH_HOURS),
        cp_sat=dict(default_deterministic_time=.15, disrupted_deterministic_time=0, seed=0, workers=1),
        fixed_geometry_witness_origins_cm=WITNESS_ORIGINS,
        observed_zero="only for a queried denominator", unobserved="no denominator for missing evidence channel")
    save(inputs / "config.json", config)
    source_snapshot = inputs / "source"
    source_snapshot.mkdir()
    effective = [*sorted(ENGINE.glob("*.py")), Path(__file__).resolve()]
    for p in effective:
        shutil.copyfile(p, source_snapshot / p.name)
    native = NATIVE / "snapshots/S1_CROSS_DAY_V1/src/loadagent/domain"
    sources = [*effective, ROOT / "backend.py", ROOT / "workbench/competition/input.py",
        ROOT / "workbench/competition/service.py", ROOT / "workbench/competition/replay.py",
        *sorted((native / "rules").rglob("*.py")), native / "packing/loading_sequence.py"]
    old = [FIRST / "outcomes.json", FIRST / "witnesses.json"]
    old.extend(FIRST / case / f for case in ("single52", "single53", "split53")
               for f in ("input.xlsx", "state.json", "replay.json"))
    return dict(run_id=out.name, start_utc=start,
        git_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        git_dirty=bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)),
        data_hash={str(p.relative_to(ROOT)): sha(p) for p in old}
                  | {p.name: sha(p) for p in (inputs / "orders.json", *inputs.glob("*.xlsx"))},
        source_sha256={str(p.relative_to(ROOT)): sha(p) for p in sources},
        config_hash=sha(inputs / "config.json"),
        algorithm_version=dict(strategy=config["strategy"], rule=config["rule"],
                               tariff=config["market"]["version"], cp_sat=config["cp_sat"]),
        random_seed=0, command=dict(cwd=str(ROOT), argv=sys.argv),
        environment=dict(platform=platform.platform(), python=sys.version,
                         dependencies={lib: version(lib) for lib in ("numpy", "pandas", "ortools", "openpyxl")}),
        status="RUNNING")


def verify(result, counts):
    replay = result["api_readback"]["outcomes"]
    assert [replay[name]["lane_dispatches"] for name in ("single52", "single53", "split53")] == [1, 0, 1]
    r = result["resources"]
    b = result["booking"]["book53"]["matrix"]
    assert [(row["offer_order_ids"], row["visible_ids"], row["native_action"]) for row in b] == [
        ([], [], "NO_PLAN"), ([["A"]], [], "NO_PLAN"),
        ([], ["A"], "NO_PLAN"), ([["A"]], ["A"], "NO_PLAN")]
    assert r["first_accepted"] and r["dock_first_accepted"] and r["dock_released_accepted"]
    assert r["staging_first_accepted"] and r["staging_released_accepted"]
    raw = result["prefix"]
    assert raw["prefix_a"]["complete_input_sha256"] != raw["prefix_b"]["complete_input_sha256"]
    for key in ("observation_sha256", "accepted", "native", "decisions", "events_sha256"):
        assert raw["prefix_a"][key] == raw["prefix_b"][key]
    assert raw["prefix_a"]["observed_policy_request"]["forecasts"][0]["ready"] == NOW + 60
    assert result["top_up"]["top81"]["fixed_combination_ordered_recheck"] == "CAPACITY"
    assert result["solver"]["budget_zero"]["status"] == "UNKNOWN"
    assert result["top_up"]["top53"]["topups"][0]["final_ids"] == ["B", "A"]
    assert result["top_up"]["top80"]["topups"][0]["final_ids"] == ["A", "B"]
    assert result["top_up"]["top81"]["topups"][0]["final_ids"] == ["A"]
    assert result["deadline"][str(ONE_TRIP)]["terminal"]["order_status"]["H"] == "DEPARTED"
    assert [row["detected"] for row in counts] == [1, 1, 1, 2, 1, 1, 0, 2, 4, 3, 1]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    target = cli.parse_args().out.resolve()
    target.mkdir(parents=True, exist_ok=False)
    data = specification()
    run = freeze(target, data)
    save(target / "design-freeze.json", run)
    raw = target / "raw" / "stage-results.json"
    result = {}
    try:
        result["api_readback"] = read_existing()
        result["fields"] = field_probe(target / "inputs")
        result["booking"] = booking(target, data)
        result["packing"] = packing(data)
        result["resources"] = resources(target, data)
        result["finance"], result["deadline"] = release_probes(target, data)
        result["top_up"] = topup_probes(target, data)
        result["solver"] = solver_probe(data)
        result["prefix"] = prefix(target, data)
        counts = summarize(result)
        save(target / "tables" / "counts.json", counts)
        verify(result, counts)
        run.update(status="SUCCESS", exit_code=0, checks="all passed")
        print(json.dumps({row["failure"]: [row["detected"], row["denominator"]]
                          for row in counts}, ensure_ascii=False))
    except Exception as exc:
        run.update(status="FAILED", exit_code=1, error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        save(raw, result)
        run["end_utc"] = iso_now()
        run["artifact_sha256"] = {str(p.relative_to(target)): sha(p) for p in sorted(target.rglob("*"))
                                  if p.is_file()}
        save(target / "manifest.json", run)


if __name__ == "__main__":
    main()
