"""Restore and rerun one commitment chain on the archived factorial-C engine."""
import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from copy import deepcopy
import csv
import hashlib
import heapq
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .independent_certificate import check_geometry

ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / "artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock"
ENGINE = OLD / "trial_engine"
SOURCE = OLD / "factorial/1/C"
R02 = ROOT / "artifacts/research-initiative/RUN_20261201_231000_serviceability"
PROOF = R02 / "simulation/booking-challenge-01/original-39-selected-before-comparison.json"
LANE = "兰州"
TARGET = ("T00111", "T00112", "T00115")
T0, T1 = 1665900, 1695120
CHECKPOINT = 1641600
TARIFF_MODEL = "13.75米"
MARKER = "R02-BOOKING-SCREEN-v1|"
os.environ["LA_FACTORS"] = "C"
os.environ["LA_BRANCH"] = ""
sys.path.insert(0, str(ENGINE))
import shared_sim as sim
from s1_policy import Policy


class ReplayStop(Exception):
    """Preserve the observed partial chain at its frozen experiment boundary."""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    return sha(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def redacted(oid):
    return sha((MARKER + oid).encode())


def read_json(path):
    return json.loads(path.read_bytes())


def read_rows(path):
    if path.suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def fare_fields(event):
    return {name: event[name] for name in ("vehicle_id", "cycle", "trip_id", "component", "start", "end", "amount_cents")}


def projection(w, e, *, external=False):
    """Rebuild state using facts already emitted at an event boundary."""
    kind = e["kind"]
    w.t = e["t"]
    t = w.t
    v_id, trip_id = e.get("vehicle_id"), e.get("trip_id")
    if trip_id is not None and external and (
            trip_id not in w.trips or f"EX-{trip_id}" in w.trips or w.trips[trip_id]["route"] == LANE):
        trip_id = f"EX-{trip_id}"
    if kind == "ORDER_OPEN":
        o = w.pool[e["order_id"]]
        w.announced[o["route"]][o["id"]] = o
    elif kind == "ORDER_READY":
        o = w.pool[e["order_id"]]
        w.announced[o["route"]].pop(o["id"])
        w.ready[o["route"]][o["id"]] = o
        w.arrival_history[o["route"]].append(t)
        w.order_status[o["id"]] = "READY"
    elif kind == "CALLED":
        assert v_id not in w.vehicles
        w.vehicles[v_id] = dict(id=v_id, home=e["demand_route"], eligible=e["eligible"], status="CALLED",
                                cycle=e["cycle"], arrived=None, trip_id=None, called=t)
        assert set(e["booking_order_ids"]) <= w.ready[e["demand_route"]].keys()
        type(w.reservations).book(w.reservations, (v_id, e["cycle"]), e["booking_order_ids"])
    elif kind == "VEHICLE_ARRIVED":
        assert w.vehicles[v_id]["status"] == "CALLED"
        w.vehicles[v_id].update(status="YARD", arrived=t)
    elif kind == "RESOURCE_ACQUIRED":
        owner = w.held[e["pool"]].get(e["unit"])
        if owner is not None:
            raise ReplayStop(f"FIXED_EXTERNAL_RESOURCE_COLLISION:{e['pool']}:{e['unit']}:{e['t']}:{owner}")
        w.held[e["pool"]][e["unit"]] = trip_id
    elif kind == "RESOURCE_RELEASED":
        assert w.held[e["pool"]].pop(e["unit"]) == trip_id
    elif kind == "START_LOADING":
        route = e["route"]
        orders = e["order_ids"]
        v = w.vehicles[v_id]
        assert v["status"] == "YARD" and trip_id not in w.trips
        assert e["hu_count"] == sum(len(w.pool[o]["hus"]) for o in orders)
        planned_load_end = t + sim.FEED_SEC + e["hu_count"] * sim.HU_SEC
        w.trips[trip_id] = dict(trip_id=trip_id, decision_id=e["decision_id"], route=route,
            vehicle_id=v_id, cycle=e["cycle"], called=v["called"], arrived=v["arrived"], start=t,
            planned_load_end=planned_load_end, planned_depart=planned_load_end + sim.CLOSE_SEC,
            hu_count=e["hu_count"], orders_json=json.dumps(orders, ensure_ascii=False), placed=0,
            status="LOADING", depart=None, load_end=None,
            locked_quote_cents=e["locked_quote_cents"], vehicle_type=sim.truck_for(v_id)["type"])
        w.reservations.finish((v_id, e["cycle"]), orders)
        v.update(status="LOADING", trip_id=trip_id)
        w.alloc_count += 1
        if external:
            # Each external START in this particular window has one archived policy call.
            w.decision_count += 1
            w.policy.sequence += 1
            w.comp_id += 1
        for oid in orders:
            del w.ready[route][oid]
            w.order_status[oid] = "LOADING"
            w.order_trip[oid] = trip_id
    elif kind == "CARGO_PLACED":
        trip = w.trips[trip_id]
        trip["placed"] += 1
        assert trip["placed"] == e["seq"]
    elif kind == "LOADING_COMPLETED":
        trip = w.trips[trip_id]
        assert trip["hu_count"] == trip["placed"] and trip["planned_load_end"] == t
        trip.update(status="LOADED", load_end=t)
    elif kind == "DISPATCH":
        trip = w.trips[trip_id]
        assert trip["status"] == "LOADED" and trip["planned_depart"] == t
        assert json.loads(trip["orders_json"]) == e["order_ids"]
        trip.update(status="DEPARTED", depart=t)
        for oid in e["order_ids"]:
            w.order_status[oid] = "DEPARTED"
        w.vehicles[v_id]["status"] = "DISPATCHED"
    elif kind == "COST_BOOKED":
        w.costs.append({**fare_fields(e), "trip_id": trip_id})
    elif kind == "RESOURCE_BLOCK":
        facts = {k: v for k, v in e.items() if k not in ("t", "kind", "route", "reason")}
        w.last_block[e["route"]] = (e["reason"], str(facts))
    else:
        raise ReplayStop(f"UNSUPPORTED_ARCHIVE_EVENT:{kind}")
    w.event_cursor += 1
    w.audit_counts[kind] += 1


def restore(w, events, decisions, competitions, native, checkpoint):
    for e in events:
        if e["t"] <= CHECKPOINT:
            projection(w, e)
    restored = dict(orders_by_state=dict(Counter(w.order_status.values())),
        nondeparted={r: sorted(w.ready[r]) for r in sim.ROUTES}, vehicle_state=w.vehicles, holds=w.held,
        cost_cents_to_date=sum(c["amount_cents"] for c in w.costs))
    # JSON normalizes held resource keys to strings, as in the original midnight record.
    actual = json.loads(json.dumps(restored, ensure_ascii=False))
    parity = {key: value == checkpoint[key] for key, value in actual.items()}
    if not all(parity.values()):
        raise ReplayStop(f"PREFIX_MIDNIGHT_STATE_DIFF:{parity}")
    for e in events:
        if CHECKPOINT < e["t"] < T0:
            projection(w, e)
    local = [d for d in decisions if d["t"] < T0]
    old_decisions = [d for d in local if d["route"] == LANE]
    w.decision_count = int(local[-1]["decision_id"][1:])
    w.policy.sequence = int(local[-1]["native_id"].split("-")[1])
    w.comp_id = local[-1]["competition_id"]
    latest = old_decisions[-1]
    competition = competitions[latest["competition_id"]]
    queue, supply = competition["queue"], competition["supply"]
    w.prior[LANE] = (latest["vehicle_id"], latest["cycle"], tuple(latest["visible_ready_ids"]),
        tuple(latest["forecast_ids"]), latest["t"] // 1800, tuple(competition["available_resources"].items()),
        queue["ready_count"], queue["arrivals_24h"], queue["arrivals_48h"],
        tuple((k, tuple(v) if isinstance(v, list) else v) for k, v in supply.items()))
    w.queue = [item for item in w.queue if T0 <= item[0] <= T1]
    heapq.heapify(w.queue)
    latest_native = native[latest["decision_id"]]
    if latest_native["action"] == "WAIT":
        oldest = latest_native["native_evidence"]["candidate"]["oldest_ready"]
        review = oldest + 43200
        if T0 <= review <= T1:
            token = (review, latest["decision_id"])
            w.reviews[LANE] = token
            w.push(review, "NATIVE_REVIEW", (LANE, token))
    pending = [v for v in w.vehicles.values() if LANE in v["eligible"] and v["status"] != "DISPATCHED"]
    if pending:
        raise ReplayStop("PREWINDOW_LANZHOU_COMMITMENT_WITH_UNRECONSTRUCTED_PLACEMENT_QUEUE")
    return dict(midnight_parity=parity, prefix_receipts_cents=sum(c["amount_cents"] for c in w.costs),
                vehicles_by_status=dict(Counter(v["status"] for v in w.vehicles.values())),
                ready_total={r: len(w.ready[r]) for r in sim.ROUTES},
                open_unready_total={r: len(w.announced[r]) for r in sim.ROUTES},
                active_holds=deepcopy(w.held), active_reservations=len(w.reservations.bookings),
                event_cursor=w.event_cursor, allocation_count=w.alloc_count)


@contextmanager
def lane_only_calls(w):
    original = w.ready
    w.ready = {route: original[route] if route == LANE else {} for route in sim.ROUTES}
    try:
        yield
    finally:
        w.ready = original


def lane_step(w, tick, fixed, callbacks):
    kinds = set()
    w.t = tick
    w.now_triggers.clear()
    while w.queue and w.queue[0][0] == tick:
        _, _, _, kind, obj = heapq.heappop(w.queue)
        kinds.add(kind)
        w.process(kind, obj)
    for e in fixed:
        projection(w, e, external=True)
    trigger = kinds.intersection({"CLOCK", "ARRIVE", "RETURN", "LOAD_END", "DEPART"}) or w.now_triggers
    external_trigger = any(e["kind"] in {"VEHICLE_ARRIVED", "LOADING_COMPLETED", "DISPATCH"} for e in fixed)
    if not trigger and not external_trigger:
        return
    with lane_only_calls(w):
        w.vehicle_calls()
    while w.ready[LANE] and w.decide_route(LANE):
        pass
    with lane_only_calls(w):
        w.vehicle_calls()
    callbacks.append(tick)


def terminal_state(w):
    available = [v for v in w.vehicles.values() if v["status"] != "DISPATCHED"]
    supply = {
        route: dict(Counter(v["status"] for v in w.vehicles.values() if route in v["eligible"]))
        for route in sim.ROUTES
    }
    return dict(order_status_sha256=digest(sorted(w.order_status.items())),
        ready_digests={r: digest(sorted(w.ready[r])) for r in sim.ROUTES},
        announced_digests={r: digest(sorted(w.announced[r])) for r in sim.ROUTES},
        ready_counts={r: len(w.ready[r]) for r in sim.ROUTES},
        announced_counts={r: len(w.announced[r]) for r in sim.ROUTES},
        arrival_history_digests={r: digest(w.arrival_history[r]) for r in sim.ROUTES},
        current_resource_holds=w.held, pending_non_dispatched_vehicles=available,
        fixed_return_schedule=[{"vehicle_id": v["id"], "return_due": w.trips[v["trip_id"]].get("return_due")}
                               for v in available if v["status"] == "IN_TRANSIT"],
        active_reservation_orders_sha256=digest(sorted(w.reservations.owner.items())),
        active_reservation_count=len(w.reservations.bookings), vehicle_status_counts_by_route=supply,
        next_market_serial=len(w.vehicles) + 1,
        native_review_routes=list(w.reviews), pending_internal_window_events=len(w.queue),
        dispatched_ids=sorted(v["id"] for v in w.vehicles.values() if v["status"] == "DISPATCHED"))


def run_arm(label, orders, inputs, fixed):
    result = dict(label=label, stop=None, boundary=T1, prefix=None, offer_probe=[],
                  policy_observation=[], completed_review_ticks=0)
    with TemporaryDirectory(prefix="loadagent-c-chain-") as scratch:
        dest = Path(scratch)
        w = sim.World(deepcopy(orders), Policy(inputs["native_root"], dest), inputs["scenario"],
                      inputs["strategy"], dest, end=inputs["engine_end"], call_mode=inputs["call_mode"])
        target_calls = []
        ticks = []
        try:
            result["prefix"] = restore(w, *inputs["restore"])
            offer = w.offers
            reserve = w.reservations.book
            decide = w.policy.decide

            def offers(route, vehicles, ready, lead):
                found = offer(route, vehicles, ready, lead)
                if w.t != T0 or route != LANE or lead != sim.RESP or target_calls or not found:
                    return found
                original_ids = found[0][2]
                alternate = next((f for f in found if sim.truck_for(f[1]["id"])["type"] == TARIFF_MODEL), None)
                if not alternate or digest(original_ids) != inputs["original_booking_hash"] or (
                        digest(alternate[2]) != inputs["alternative_booking_hash"]):
                    raise ReplayStop("FROZEN_FIRST_OFFER_OR_36_TICKET_SUBSET_DIFF")
                selected = alternate if label == "changed" else found[0]
                result["offer_probe"].append(dict(clock=w.t, disclosed_ready=len(ready),
                    visible_at_call_all_ready=all(o["ready"] <= w.t and o["open"] <= w.t for o in ready),
                    offers=[dict(vehicle=f[1]["id"], model=sim.truck_for(f[1]["id"])["type"], tickets=len(f[2]),
                                 count_hu=len(f[3]), booking_hash=digest(f[2])) for f in found],
                    chosen=selected[1]["id"]))
                return [selected, *(f for f in found if f is not selected)]

            def book(key, ids):
                if len(target_calls) == 3:
                    del w.vehicles[key[0]]
                    raise ReplayStop("FOURTH_LANZHOU_CALL_WOULD_EXCEED_FROZEN_SCOPE")
                assert all(w.pool[oid]["ready"] <= w.t and w.pool[oid]["open"] <= w.t for oid in ids)
                reserve(key, ids)
                target_calls.append((w.t, key, tuple(ids)))

            def consult(observation):
                now = observation["now"]
                assert all(o["open"] <= now and o["ready"] <= now for o in observation["ready"])
                assert all(o["open"] <= now and o["ready"] == o["open"] + 120
                           for o in observation["forecasts"])
                result["policy_observation"].append(dict(t=now, observed_ready=len(observation["ready"]),
                    observed_forecast=len(observation["forecasts"]), actuals_open_and_ready=True,
                    forecasts_use_fixed_open_delay=True, observation_sha256=digest(observation)))
                return decide(observation)

            fixed_times = iter(sorted(fixed))
            following = next(fixed_times, None)
            with (patch.object(w, "offers", offers), patch.object(w.reservations, "book", book),
                  patch.object(w.policy, "decide", consult)):
                while w.queue or following is not None:
                    candidates = ([w.queue[0][0]] if w.queue else []) + ([following] if following is not None else [])
                    tick = min(candidates)
                    if tick > T1:
                        break
                    evs = () if tick != following else fixed[following]
                    if tick == following:
                        following = next(fixed_times, None)
                    lane_step(w, tick, evs, ticks)
            result["last_reached_second"] = T1
        except (ReplayStop, ValueError, AssertionError) as exc:
            result.update(stop=f"{type(exc).__name__}:{exc}", last_reached_second=w.t)
        finally:
            w.close()
        result["completed_review_ticks"] = len(ticks)
        result["target_calls"] = [dict(t=t, vehicle_id=key[0], cycle=key[1], ids=list(ids)) for t, key, ids in target_calls]
        result["events"] = read_rows(dest / "events.jsonl")
        result["factor"] = read_rows(dest / "factor.jsonl")
        result["competition"] = read_rows(dest / "competition.jsonl")
        result["decisions"] = read_rows(dest / "decisions.jsonl")
        result["trips"] = [deepcopy(t) for t in w.trips.values() if t["route"] == LANE and t["called"] >= T0]
        result["remaining_ready"] = sorted(w.ready[LANE])
        result["terminal_state"] = terminal_state(w)
        result["remaining_reservations"] = [dict(vehicle=key[0], ids=sorted(ids)) for key, ids in
            w.reservations.bookings.items() if LANE in w.vehicles[key[0]]["eligible"]]
        result["all_known_order_status"] = {oid: w.order_status[oid] for oid, o in w.pool.items()
                                            if o["route"] == LANE and o["ready"] <= result["last_reached_second"]}
        result["costs"] = [c for c in w.costs if c["vehicle_id"].startswith("SOC1-") and c["start"] >= T0]
    return result


def baseline_checks(result, archive_trips, archived_events, archived_costs, decisions, competitions):
    actual = {t["trip_id"]: t for t in result["trips"]}
    integer_fields = ("called", "arrived", "start", "load_end", "depart", "cycle", "hu_count", "locked_quote_cents")
    text_fields = ("vehicle_id", "vehicle_type", "status")
    compare = {}
    kind_ids = {"RESOURCE_ACQUIRED", "RESOURCE_RELEASED", "START_LOADING", "DISPATCH",
                "LOADING_COMPLETED", "CARGO_PLACED"}
    for tid, t in archive_trips.items():
        got = actual.get(tid, {})
        compare[tid] = {k: got.get(k) == (int(t[k]) if k in integer_fields else t[k])
                        for k in (*integer_fields, *text_fields)}
        compare[tid]["tracked_order_sequence"] = bool(got) and json.loads(got["orders_json"]) == json.loads(t["orders_json"])
        expected = [e for e in archived_events if e.get("trip_id") == tid and e["kind"] in kind_ids]
        recorded = [e for e in result["events"] if e.get("trip_id") == tid and e["kind"] in kind_ids]
        compare[tid]["physical_and_resource_events"] = expected == recorded
    expected_calls = [e for e in archived_events if T0 <= e["t"] <= T1 and e["kind"] == "CALLED" and e["demand_route"] == LANE]
    reconstructed_calls = [e for e in result["events"] if e["kind"] == "CALLED"]
    cost_expected = [{**c, **{k: int(c[k]) for k in ("start", "end", "cycle", "amount_cents")}}
                     for c in archived_costs if c["trip_id"] in archive_trips]
    expected_decisions = [d for d in decisions if d["route"] == LANE and T0 <= d["t"] <= T1]
    obs = lambda r: {k: v for k, v in r.items() if k != "event_cursor"}
    return dict(per_trip=compare, all_target_trips_found=set(actual) == set(archive_trips),
        all_calls_exact_layout_included=expected_calls == reconstructed_calls,
        cash_entries_exact=cost_expected == result["costs"],
        decisions_exact=expected_decisions == result["decisions"],
        public_competition_state_exact=[obs(competitions[d["competition_id"]]) for d in expected_decisions] ==
            [obs(c) for c in result["competition"]],
        no_boundary_failure=result["stop"] is None)


def summarize(result, obligations, pool, baseline_departures):
    departed = {}
    rows = []
    for t in result["trips"]:
        ids = json.loads(t["orders_json"])
        positions = [e["placement"] for e in result["events"] if e["kind"] == "CARGO_PLACED"
                     and e.get("trip_id") == t["trip_id"]]
        if t["depart"] is not None:
            for oid in ids:
                assert oid not in departed
                departed[oid] = t["depart"]
        proof = (check_geometry([pool[oid] for oid in ids], positions, sim.truck_for(t["vehicle_id"]))
                 if len(positions) == t["hu_count"] else None)
        rows.append(dict(trip_id=t["trip_id"], vehicle_id=t["vehicle_id"], model=t["vehicle_type"],
            called=t["called"], arrival=t["arrived"], start=t["start"], load_end=t["load_end"],
            depart=t["depart"], status=t["status"], handling_units=t["hu_count"], locked_quote_cents=t["locked_quote_cents"],
            ticket_count=len(ids), tickets=[redacted(oid) for oid in ids],
            first_call_unopened=[redacted(oid) for oid in ids if pool[oid]["open"] > T0],
            first_call_unready=[redacted(oid) for oid in ids if pool[oid]["ready"] > T0],
            own_call_unopened=[redacted(oid) for oid in ids if pool[oid]["open"] > t["called"]],
            own_call_unready=[redacted(oid) for oid in ids if pool[oid]["ready"] > t["called"]],
            independent_geometry=proof["status"] if proof is not None else None,
            resources=[dict(t=e["t"], kind=e["kind"], pool=e["pool"], unit=e["unit"]) for e in result["events"]
                       if e.get("trip_id") == t["trip_id"] and e["kind"] in {"RESOURCE_ACQUIRED", "RESOURCE_RELEASED"}]))
    tickets = [dict(ticket=redacted(oid), ready=pool[oid]["ready"], base_depart=baseline_departures.get(oid),
                    observed_depart=departed.get(oid), terminal_state=result["all_known_order_status"].get(oid, "NOT_READY"))
               for oid in sorted(obligations)]
    paid = Counter()
    for cost in result["costs"]:
        paid[cost["component"]] += cost["amount_cents"]
    reservations = [{k: [redacted(oid) for oid in v] if k in ("ids", "actual", "released") else v
                    for k, v in e.items()} for e in result["factor"] if e["kind"] in {"C_BOOK", "C_CONFIRM"}]
    decisions = [{k: [redacted(oid) for oid in v] if k in ("visible_ready_ids", "forecast_ids", "order_ids",
                      "immediate_alternative_order_ids") else v for k, v in e.items()} for e in result["decisions"]]
    return {k: result[k] for k in ("label", "stop", "boundary", "last_reached_second", "prefix", "offer_probe",
                                  "policy_observation", "terminal_state", "completed_review_ticks")} | dict(
        calls=[{**c, "ids": [redacted(oid) for oid in c["ids"]]} for c in result["target_calls"]],
        reservation_trace=reservations, local_policy_decisions=decisions,
        trips=rows, paid_cents_by_component=dict(paid), paid_cents=sum(paid.values()),
        itemized_cash_cents=result["costs"], original_obligation_tickets=tickets,
        completed_original=sum(t["observed_depart"] is not None for t in tickets),
        original_completed_within_24h=sum(t["observed_depart"] is not None
                                          and t["observed_depart"] <= t["ready"] + 86400 for t in tickets),
        original_completed_no_later=sum(t["observed_depart"] is not None
                                        and t["observed_depart"] <= t["base_depart"] for t in tickets),
        other_dispatched_count=len(departed.keys() - obligations),
        other_dispatched_tickets={redacted(oid): ts for oid, ts in departed.items() if oid not in obligations},
        remaining_ready=[redacted(oid) for oid in result["remaining_ready"]],
        remaining_reservations=[{**r, "ids": [redacted(oid) for oid in r["ids"]]} for r in result["remaining_reservations"]])


def compare_arms(base, changed, old, new):
    receipt_changes = {k: old["paid_cents_by_component"].get(k, 0) - new["paid_cents_by_component"].get(k, 0)
                       for k in sorted(old["paid_cents_by_component"].keys() | new["paid_cents_by_component"].keys())}
    row_equal = lambda t, u: all(t[key] == u[key] for key in (
        "called", "arrival", "start", "load_end", "depart", "status", "tickets", "resources"))
    booked = [x for x in new["reservation_trace"] if x["kind"] == "C_CONFIRM"]
    original = [x for x in old["reservation_trace"] if x["kind"] == "C_CONFIRM"]
    old_end, new_end = old["terminal_state"], new["terminal_state"]
    old_dispatched, new_dispatched = [set(x["dispatched_ids"]) for x in (old_end, new_end)]
    return dict(
        full_obligation_count=len(old["original_obligation_tickets"]),
        all_obligation_timing_equal=new["original_obligation_tickets"] == old["original_obligation_tickets"],
        same_first_candidate_menu=base["offer_probe"][0]["offers"] == changed["offer_probe"][0]["offers"],
        later_decisions_identical=base["decisions"][1:] == changed["decisions"][1:],
        later_policy_observations_identical=base["policy_observation"][1:] == changed["policy_observation"][1:],
        later_appointment_lists_and_vehicles_identical=base["target_calls"][1:] == changed["target_calls"][1:],
        terminal_ready_identical=base["remaining_ready"] == changed["remaining_ready"],
        terminal_reservations_identical=base["remaining_reservations"] == changed["remaining_reservations"],
        terminal_state_parity={k: value == new_end[k] for k, value in old_end.items() if k != "dispatched_ids"},
        retired_vehicle_aliases=dict(baseline_only=sorted(old_dispatched - new_dispatched),
                                     changed_only=sorted(new_dispatched - old_dispatched)),
        local_trip_workload_and_resource_use=[row_equal(t, u) for t, u in zip(old["trips"], new["trips"])],
        first_confirmed_tickets={arm: len(data[0]["actual"]) for arm, data in (("baseline", original), ("changed", booked)) if data},
        first_released_reservations={arm: len(data[0]["released"]) for arm, data in (("baseline", original), ("changed", booked)) if data},
        cash_difference_cents=old["paid_cents"] - new["paid_cents"],
        cash_difference_components_cents=receipt_changes)


def main(out):
    world = SOURCE / "world"
    config = read_json(world / "config.json")
    assert config["experiment_factors"] == "C" and sim.factor.FLAGS == "C"
    assert config["engine_sha256"] == sha((ENGINE / "shared_sim.py").read_bytes())
    assert config["policy_sha256"] == sha((ENGINE / "s1_policy.py").read_bytes())
    assert config["order_sha256"] == sha((SOURCE / "orders.json").read_bytes())
    orders = read_json(SOURCE / "orders.json")
    pool = {o["id"]: o for o in orders}
    events, decisions, costs = (read_rows(world / key) for key in ("events.jsonl", "decisions.jsonl", "costs.csv"))
    comps = {e["id"]: e for e in read_rows(world / "competition.jsonl")}
    native = {e["decision_id"]: e for e in read_rows(world / "native.jsonl")}
    checkpoint, = [x for x in read_rows(world / "midnight.jsonl") if x["t"] == CHECKPOINT]
    trips = {t["trip_id"]: t for t in read_rows(world / "trips.csv")}
    target = {tid: trips[tid] for tid in TARGET}
    assert set(target) == {tid for tid, t in trips.items()
                           if t["route"] == LANE and T0 <= int(t["called"]) <= T1}
    previous = read_json(PROOF)
    other_trips = {tid for tid, t in trips.items() if t["route"] != LANE
                   and int(t["called"]) <= T1 and int(t["depart"]) >= T0}
    other_vehicles = {trips[tid]["vehicle_id"] for tid in other_trips}
    fixed = defaultdict(list)
    for e in events:
        if not T0 <= e["t"] <= T1:
            continue
        route = e.get("route", e.get("demand_route"))
        if route != LANE and (e.get("trip_id") in other_trips or e.get("vehicle_id") in other_vehicles
                             or (e["kind"] == "RESOURCE_BLOCK" and route in sim.ROUTES)):
            fixed[e["t"]].append(e)
    external_decisions = [e for e in decisions if T0 <= e["t"] <= T1 and e["route"] != LANE]
    assert all(e["action"] == "START" and e["trip_id"] in other_trips for e in external_decisions)
    assert len(external_decisions) == sum(e["kind"] == "START_LOADING" for group in fixed.values() for e in group)
    inputs = dict(native_root=Path(config["native_root"]), scenario=config["scenario"], strategy=config["strategy"],
                  engine_end=config["horizon_seconds"], call_mode=config["call_mode"],
                  original_booking_hash=previous["booking_order_sha256"],
                  alternative_booking_hash=previous["picked_order_sha256"],
                  restore=(events, decisions, comps, native, checkpoint))
    assert inputs["native_root"].is_dir()
    obligations = {oid: int(t["depart"]) for t in target.values() for oid in json.loads(t["orders_json"])}
    archive_orders = {o["id"]: o for o in read_rows(world / "orders.csv")}
    assert all(int(archive_orders[oid]["depart"]) == ts for oid, ts in obligations.items())
    out.mkdir(parents=True, exist_ok=False)
    native_domain = inputs["native_root"] / "snapshots/S1_CROSS_DAY_V1/src/loadagent/domain"
    paths = [SOURCE / "orders.json", PROOF, Path(__file__).resolve(),
             Path(__file__).with_name("independent_certificate.py"), OLD / "frozen-config.json",
             *sorted((native_domain / "rules").rglob("*.py")), native_domain / "packing/loading_sequence.py",
             *sorted(ENGINE.glob("*.py")), *[world / k for k in (
                        "events.jsonl", "trips.csv", "orders.csv", "costs.csv", "config.json", "decisions.jsonl",
                        "competition.jsonl", "native.jsonl", "midnight.jsonl")]]
    save(out / "design-freeze.json", dict(t0=T0, t1=T1, midnight=CHECKPOINT, target_trips=TARGET,
        external_trips=sorted(other_trips), unchanged_full_service_horizon=config["service_deadline_seconds"],
        intervention="choose existing alternate 13.75m offer once, exact original ready group and returned whole-ticket hash",
        boundary="maximum three local calls; fixed non-Lanzhou resource events applied before local decisions",
        source_sha256={str(p.relative_to(ROOT)): sha(p.read_bytes()) for p in paths}))
    base = run_arm("baseline", orders, inputs, fixed)
    checks = baseline_checks(base, target, events, costs, decisions, comps)
    same = all(v for k, v in checks.items() if k != "per_trip") and all(all(t.values()) for t in checks["per_trip"].values())
    old = summarize(base, set(obligations), pool, obligations)
    save(out / "baseline.json", old)
    save(out / "baseline-parity.json", checks | {"pass": same})
    if not same:
        save(out / "status.json", dict(status="BASELINE_PARITY_FAILED", counterfactual_executed=False))
        return
    changed = run_arm("changed", orders, inputs, fixed)
    data = summarize(changed, set(obligations), pool, obligations)
    save(out / "changed.json", data)
    save(out / "comparison.json", compare_arms(base, changed, old, data))
    save(out / "status.json", dict(status="BOUNDED_REPLAY_COMPLETE" if changed["stop"] is None else "BOUNDED_REPLAY_STOPPED",
                                   counterfactual_executed=True, stop=changed["stop"],
                                   completed_original=data["completed_original"],
                                   original_obligations=len(obligations)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    main(parser.parse_args().out.resolve())
