"""Run three paired online booking arms on six already-sealed synthetic streams."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from copy import deepcopy
import csv
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

from .independent_certificate import check_geometry, check_schedule
from .dispatch_manifest import check_dispatch_manifest
from .manifest_run import adapt_world
from .prospective_worlds import OLD, ROOT, SETTINGS, checksum, save, utc

ENGINE = OLD / "trial_engine"
SOURCE_CONFIG = OLD / "factorial/1/C/world/config.json"
ARMS = ("current", "lowest_oldest", "forecast_guard")
PER_WORLD_TIMEOUT = 120
os.environ["LA_FACTORS"] = "C"
os.environ["LA_BRANCH"] = ""
sys.path.insert(0, str(ENGINE))
import shared_sim as sim
import s1_policy
import batch_pack
import freight_selection


def load(path):
    return json.loads(path.read_bytes())


def rows(path):
    if path.suffix == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def hash_object(value):
    return checksum(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def write_jsonl(file, value):
    file.write(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")


def menu_snapshot(found):
    return [dict(model=sim.truck_for(v["id"])["type"], vehicle_id=v["id"], cycle=v["cycle"],
                 vehicle_status=v["status"], order_ids=ids, hu_count=len(plan), oldest_ready=rank[0],
                 oldest_ticket=rank[1]) for rank, v, ids, plan in found]


def live_state(w):
    """Fingerprint the actual state that forecast instruments are allowed to read."""
    return hash_object(dict(now=w.t, ready={r: list(t) for r,t in w.ready.items()},
        announced={r: sorted(t) for r,t in w.announced.items()}, vehicles=w.vehicles,
        resources=w.held, reservation_owner=w.reservations.owner,
        active_bookings=sorted((key, sorted(v)) for key, v in w.reservations.bookings.items()),
        prior=w.prior, reviews=w.reviews, trial_cache=w.trial_cache, native_sequence=w.policy.sequence,
        decision_count=w.decision_count, allocation_count=w.alloc_count,
        costs=len(w.costs), trips=w.trips, queue_length=len(w.queue)))


def pending_slot_release(w, route):
    active_id = w.held["dock"].get(sim.DOCK_BY_ROUTE[route])
    return w.trips[active_id]["planned_depart"] if active_id else None


def detached_public_world(w, route):
    """Provide effective engine methods with only presently disclosed state."""
    public = object.__new__(type(w))
    for name in ("t", "end", "unlimited", "strategy", "call_mode"):
        setattr(public, name, getattr(w, name))
    public.ready = {route: deepcopy(w.ready[route])}
    public.announced = {route: {oid: {"id": oid, "open": o["open"], "ready": o["open"] + 120}
                               for oid, o in w.announced[route].items()}}
    public.vehicles = deepcopy(w.vehicles)
    public.held = deepcopy(w.held)
    active_trips = set().union(*(set(p.values()) for p in w.held.values()))
    public.trips = {tid: {name: w.trips[tid][name] for name in ("planned_depart", "planned_load_end")}
                    for tid in active_trips}
    public.reservations = deepcopy(w.reservations)
    public.policy = type(w.policy)(w.policy.native_root, w.out)
    assert not hasattr(public, "pool") and not hasattr(public, "queue")
    return public


def recordable_trigger(w, ready):
    assert w.call_mode == "near_start"
    if len(ready) >= sim.NEAR_TICKETS:
        return "NEAR_TICKET_COUNT"
    if sum(len(o["hus"]) for o in ready) >= sim.NEAR_HUS:
        return "NEAR_HU_COUNT"
    if w.t - min(o["ready"] for o in ready) >= sim.NEAR_AGE:
        return "NEAR_AGE_LIMIT"
    if w.end - w.t <= sim.BATCH_HOURS:
        return "CUTOFF_SOON"
    return None


def alternative_index(offers, item):
    indices = [i for i, original in enumerate(offers) if original[1]["id"] == item[1]["id"]]
    assert len(indices) == 1 and item[2] == offers[indices[0]][2]
    return indices[0]


class Instrument:
    def __init__(self, w, arm, method, out):
        self.w, self.arm, self.method = w, arm, method
        self.out = out
        self.phase = "natural"
        self.counts = Counter()
        self.wall_ns = Counter()
        self.cpu_ns = Counter()
        self.trace_id = 0
        self.offer_id = 0
        self.raw_offers = out.joinpath("quotation.jsonl").open("x", encoding="utf-8")
        self.operators = out.joinpath("operators.jsonl").open("x", encoding="utf-8")
        self.tests = out.joinpath("forecast.jsonl").open("x", encoding="utf-8")

    def count_call(self, module, attribute):
        actual = getattr(module, attribute)
        name = f"{module.__name__}.{attribute}"

        def observe(*args, **kwargs):
            phase = self.phase
            wall, cpu = time.perf_counter_ns(), time.process_time_ns()
            status = "RETURNED"
            try:
                return actual(*args, **kwargs)
            except Exception as err:
                status = type(err).__name__
                raise
            finally:
                delta_wall, delta_cpu = time.perf_counter_ns()-wall, time.process_time_ns()-cpu
                self.counts[phase, name] += 1
                self.wall_ns[phase, name] += delta_wall
                self.cpu_ns[phase, name] += delta_cpu
                write_jsonl(self.operators, dict(t=self.w.t, phase=phase, incident=self.trace_id if phase=="shadow" else None,
                    operation=name, status=status, wall_ns=delta_wall, cpu_ns=delta_cpu))
        return patch.object(module, attribute, observe)

    def observe_offers(self, actual):
        def observe(evaluation_world, route, fleet, ready, lead):
            self.offer_id += 1
            instance_trace = self.offer_id
            key = tuple(o["id"] for o in sorted(ready, key=lambda r: (r["ready"], r["id"])))
            prior = evaluation_world.trial_cache.get(route, (None, {}))
            before = sorted(prior[1]) if prior[0] == key else []
            potential_cache = set(before)
            hit_count = 0
            for vehicle in fleet:
                profile = sim.truck_for(vehicle["id"])
                if sim.econ_gate(ready, route, evaluation_world.t, truck=profile, lead=lead):
                    hit_count += int(profile["type"] in potential_cache)
                    potential_cache.add(profile["type"])
            found = actual(evaluation_world, route, fleet, ready, lead)
            after = sorted(evaluation_world.trial_cache.get(route, (None, {}))[1])
            write_jsonl(self.raw_offers, dict(id=instance_trace, t=self.w.t, evaluate_at=evaluation_world.t, route=route,
                lead_seconds=lead, phase=self.phase, all_input_tickets=list(key),
                all_considered_vehicle_ids=[v["id"] for v in fleet],
                candidate_model_count=len({sim.truck_for(v["id"])["type"] for v in fleet}),
                cache_populated_models_before=before, cache_populated_models_after=after, cache_hits=hit_count,
                current_menu=menu_snapshot(found)))
            return found
        return observe

    def choose(self, raw_picker):
        def choose(w, route, offers, ready):
            offers = raw_picker(w, route, offers, ready)
            trigger = recordable_trigger(w, ready)
            if not trigger or offers[0][1]["status"] != "MARKET":
                return offers
            primary = offers[0][0][:2]
            eligible = [f for f in offers if f[0][:2] == primary and f[1]["status"] == "MARKET"]
            if len(eligible) < 2:
                return offers
            self.trace_id += 1
            assert all(o["open"] <= w.t and o["ready"] <= w.t for o in ready)
            initial = live_state(w)
            source_offer_id = self.offer_id
            public = detached_public_world(w, route)
            wall = time.perf_counter_ns()
            cpu = time.process_time_ns()
            self.phase = "shadow"
            try:
                proposed, evidence = self.method.choose_offer(public, route, deepcopy(offers), deepcopy(ready),
                                                              native_root=w.policy.native_root)
            finally:
                self.phase = "natural"
            elapsed_wall, elapsed_cpu = time.perf_counter_ns()-wall, time.process_time_ns()-cpu
            assert live_state(w) == initial, "FORECAST_MODIFIED_LIVE_WORLD"
            assert proposed and set(f[1]["id"] for f in proposed) == set(f[1]["id"] for f in offers)
            index = alternative_index(offers, proposed[0])
            # Use the normal dispatch quote table, preserving the original candidate and FIFO rank.
            cheapest = min(eligible, key=lambda f: (sim.QUOTES[route][sim.truck_for(f[1]["id"])["type"]], f[0]))
            if self.arm == "lowest_oldest":
                chosen = cheapest
            elif self.arm == "forecast_guard":
                chosen = offers[index]
            else:
                chosen = offers[0]
            selected = alternative_index(offers, chosen)
            announced = [{"id": o["id"], "open_s": o["open"], "fixed_estimated_ready_s": o["open"] + 120}
                         for o in w.announced[route].values()]
            write_jsonl(self.tests, dict(quote_id=self.trace_id, observed_offer_call_id=source_offer_id, t=w.t, route=route,
                trigger=trigger, arm=self.arm, ready_open_known_ids=[o["id"] for o in ready],
                whole_ready_ids=list(w.ready[route]), announced_open_known=announced,
                future_estimate=[row for row in announced if row["fixed_estimated_ready_s"] > w.t],
                menu=[{**item, "quote_cents": sim.QUOTES[route][item["model"]]} for item in menu_snapshot(offers)],
                same_oldest_market_models=len(eligible), available=w.free(route), all_lane_ready={r: len(t) for r,t in w.ready.items()},
                current_physical_resource_holds=w.held, next_scheduled_dock_release=pending_slot_release(w, route),
                choice_model=sim.truck_for(chosen[1]["id"])["type"], selected_menu_index=selected,
                candidate_menu_index=index, nearest_lowest_menu_index=alternative_index(offers, cheapest),
                observation_sha256=initial, shadow_wall_ns=elapsed_wall, shadow_cpu_ns=elapsed_cpu,
                candidate_evidence=evidence))
            return [chosen, *(f for f in offers if f is not chosen)]
        return choose

    def install(self, exits):
        operators = {
            sim: ("pack_orders", "certify_orders", "ordered_check", "refine_front_layout", "top_up"),
            s1_policy: ("pack_orders", "certify_orders"),
            freight_selection: ("_layout", "solve_mix", "certify_orders", "ordered_check"),
            batch_pack: ("_layout", "ordered_check"),
        }
        for module, attributes in operators.items():
            for attribute in attributes:
                exits.enter_context(self.count_call(module, attribute))
        exits.enter_context(patch.object(sim.World, "offers", self.observe_offers(sim.World.offers)))
        exits.enter_context(patch.object(sim.factor, "booking_offers", self.choose(sim.factor.booking_offers)))

    def close(self):
        for f in (self.raw_offers, self.operators, self.tests):
            f.close()
        save(self.out / "operator-summary.json", [
            dict(phase=k[0], operation=k[1], count=n, inclusive_wall_ns=self.wall_ns[k],
                 inclusive_cpu_ns=self.cpu_ns[k]) for k, n in sorted(self.counts.items())])


def held_pressure(config, events, competitions, trips, end):
    timers = defaultdict(Counter)
    tenders_at = defaultdict(set)
    starts = {(t["vehicle_id"], int(t["cycle"])): int(t["start"]) for t in trips}
    for e in events:
        if e["kind"] == "CALLED":
            t, route = e["t"], e["demand_route"]
            tenders_at[t].add(route)
            s = starts.get((e["vehicle_id"], e["cycle"]), end)
            timers[t][route] += 1
            timers[s][route] -= 1
    pending = Counter()
    previous = min(timers, default=0)
    overlap = 0
    for t, kinds in sorted(timers.items()):
        if sum(x > 0 for x in pending.values()) >= 2:
            overlap += t - previous
        pending.update(kinds)
        previous = t
    blockers = [e for e in events if e["kind"] == "RESOURCE_BLOCK"]
    return dict(two_or_more_routes_called_before_loading_overlap_s=overlap,
        maximum_actual_same_clock_tenders=max(map(len, tenders_at.values()), default=0),
        observed_decisions_staging_less_than_52=sum(e["available_resources"]["staging"] < config["staging_hu"]
                                                    for e in competitions),
        stage_whole_ticket_resource_blocks=sum(e["reason"]=="STAGING_NO_WHOLE_ORDER_FITS" for e in blockers),
        stage_zero_check_blocks=sum(e.get("free", {}).get("staging") == 0 for e in blockers),
        exhausted_crew_blocks=sum(e.get("free", {}).get("crew") == 0 for e in blockers),
        dock_busy_blocks=sum(e.get("free", {}).get("dock") == 0 for e in blockers),
        arrived_to_loading_seconds=sum(int(t["start"])-int(t["arrived"]) for t in trips),
        maximum_arrived_to_loading_seconds=max((int(t["start"])-int(t["arrived"]) for t in trips), default=0),
        route_block_codes=dict(Counter(e["reason"] for e in blockers)))


def audit(out, orders, config, design_end, runtime_wall_ns, runtime_cpu_ns):
    wpath = out / "world"
    inspections = rows(wpath / "orders.csv")
    trips = rows(wpath / "trips.csv")
    actual_costs = rows(wpath / "costs.csv")
    events = rows(wpath / "events.jsonl")
    competing = rows(wpath / "competition.jsonl")
    discoveries = rows(out / "forecast.jsonl")
    queries = rows(out / "quotation.jsonl")
    quotes = [q for q in queries if q["phase"] == "natural"]
    shadow_quotes = [q for q in queries if q["phase"] == "shadow"]
    pool = {o["id"]: o for o in orders}
    assert set(pool) == {r["id"] for r in inspections}
    spend = Counter()
    for c in actual_costs:
        spend[c["component"]] += int(c["amount_cents"])
    costs_by_trip = defaultdict(list)
    for c in actual_costs:
        costs_by_trip[c["trip_id"]].append(c)
    loaded = defaultdict(list)
    holds = defaultdict(lambda: {k: [] for k in ("dock", "crew", "fork", "staging")})
    called = {}
    for e in events:
        if e["kind"] == "CARGO_PLACED":
            loaded[e["trip_id"]].append(e["placement"])
        elif e["kind"] == "RESOURCE_ACQUIRED":
            holds[e["trip_id"]][e["pool"]].append(e["unit"])
        elif e["kind"] == "CALLED":
            called[(e["vehicle_id"], e["cycle"])] = e
    trip_views = []
    geometries = {}
    booked_nonfinal = []
    amount_locked_open = 0
    used_orders = Counter()
    exact_wait_transport = True
    for t in trips:
        tid = t["trip_id"]
        ids = json.loads(t["orders_json"])
        context = called[t["vehicle_id"], int(t["cycle"])]
        if t["status"] != "DEPARTED":
            amount_locked_open += int(t["locked_quote_cents"])
            continue
        used_orders.update(ids)
        ordered = check_geometry([pool[i] for i in ids], loaded[tid], sim.truck_for(t["vehicle_id"]))
        geometries[tid] = ordered
        to_int = {k: int(t[k]) for k in ("cycle", "called", "arrived", "start", "load_end", "depart", "hu_count")}
        trip_views.append(dict(id=tid, vehicle_id=t["vehicle_id"], route=t["route"], order_ids=ids,
                               eligible_routes=context["eligible"], resources=holds[tid], **to_int))
        cash = Counter({c["component"]: int(c["amount_cents"]) for c in costs_by_trip[tid]})
        exact_wait_transport &= (len(costs_by_trip[tid]) == 2 and cash["TRANSPORT"] == int(t["locked_quote_cents"])
                                 and cash["TRANSPORT"] == config["tariff"]["quotes_cents"][t["route"]][t["vehicle_type"]]
                                 and cash["VEHICLE_WAIT"] == sim.wait_fee(to_int["arrived"], to_int["start"]))
    scheduled = check_schedule(trip_views,
        {"dock":4, "fork":8, "staging":52, "crew":[(0, 2)] + [
            (d * 86400 + h * 3600, c) for d in range(design_end // 86400 + 1) for h,c in ((7,4),(19,2))]},
        deadline=design_end, dock_by_route=sim.DOCK_BY_ROUTE,
        forklifts_by_dock={dock: sim.dock_pair(route) for route, dock in sim.DOCK_BY_ROUTE.items()})
    issued = {t["vehicle_id"] for t in trips}
    for e in called.values():
        if e["vehicle_id"] not in issued:
            booked_nonfinal.append(dict(vehicle_id=e["vehicle_id"], called=e["t"], quote_cents=e["offered_quote_cents"]))
            amount_locked_open += e["offered_quote_cents"]
    terminal_vehicles = load(wpath / "terminal_vehicles.json")
    reservation_log = rows(wpath / "factor.jsonl")
    reservation_keys = {(e["vehicle"],e["cycle"]) for e in reservation_log if e["kind"] == "C_BOOK"} - {
        (e["vehicle"],e["cycle"]) for e in reservation_log if e["kind"] == "C_CONFIRM"}
    last = events[-1]
    assert last["kind"]=="HORIZON_END" and last["t"]==design_end
    vehicle_states = Counter(v["status"] for v in terminal_vehicles.values())
    settled = (amount_locked_open == 0 and not any(last["active_holds"].values()) and not reservation_keys
               and all(v["status"] == "DISPATCHED" for v in terminal_vehicles.values()))
    for cost in actual_costs:
        if cost["component"] == "VEHICLE_WAIT_AT_CUTOFF":
            exact_wait_transport &= int(cost["amount_cents"]) == sim.wait_fee(int(cost["start"]), design_end)
    record_by_ticket = {}
    for r in inspections:
        o = pool[r["id"]]
        t = int(r["depart"]) if r["depart"] else None
        record_by_ticket[r["id"]] = dict(route=o["route"], open_s=o["open"], ready_s=o["ready"],
            departure_s=t, vehicle_id=r["vehicle_id"], trip_id=r["trip_id"], status=r["status"],
            delay_to_departure_s=t-o["ready"] if t is not None else None,
            within_24h=t is not None and t-o["ready"]<=86400,
            within_48h=t is not None and t-o["ready"]<=172800)
    waits = sorted(t["delay_to_departure_s"] for t in record_by_ticket.values() if t["delay_to_departure_s"] is not None)
    calls_by_model = Counter(e["vehicle_type"] for e in called.values())
    try:
        manifest_verdict = check_dispatch_manifest(**adapt_world(wpath, orders))
    except ValueError as exc:
        manifest_verdict = dict(status="UNBOUND_OR_INCOMPLETE_DEPARTURE_MANIFEST", reason=str(exc))
    save(out/"manifest-certificate.json", manifest_verdict)
    return dict(total_orders=len(orders), departed_orders=len(waits), cash_cents=sum(spend.values()),
        cash_cents_by_component=dict(spend), cost_receipts_exact=exact_wait_transport,
        all_tickets=record_by_ticket, duplicate_departed_tickets=sorted(o for o, n in used_orders.items() if n != 1),
        departures_without_ticket=sum(not json.loads(t["orders_json"]) for t in trips if t["status"]=="DEPARTED"),
        active_unpaid_locked_quote_cents=amount_locked_open, bookings_without_started_trip=booked_nonfinal,
        all_events_fire_before_cutoff=all(e["t"]<=design_end for e in events),
        geometry=geometries, schedule=scheduled, full_departure_manifest=manifest_verdict["status"], trips=trip_views,
        score_complete_hard_rules=bool(waits) and len(waits)==len(orders)
            and scheduled["status"]=="SCHEDULE_CERTIFIED" and all(v["status"]=="GEOMETRY_CERTIFIED" for v in geometries.values())
            and manifest_verdict["status"] == "DEPARTURE_MANIFEST_CERTIFIED"
            and exact_wait_transport and settled and not any(n>1 for n in used_orders.values()),
        terminal=dict(ready_status=last["orders_by_state"], held=last["active_holds"],
                      vehicles_by_status=dict(vehicle_states), currently_reserved_vehicle_cycles=sorted(reservation_keys),
                      pending_unpaid_cents=amount_locked_open, settled=settled),
        tail=dict(p90_ready_to_departure_s=waits[max(0,(9*len(waits)+9)//10-1)] if waits else None,
                  worst_ready_to_departure_s=max(waits,default=None)),
        pressure=held_pressure(config, events, competing, trips, design_end),
        budget=dict(actual_quote_calls=len(quotes), quoted_candidate_slots=sum(len(q["all_considered_vehicle_ids"]) for q in quotes),
                    actual_quote_cache_hits=sum(q["cache_hits"] for q in quotes),
                    projected_quote_calls=len(shadow_quotes), projected_quote_cache_hits=sum(q["cache_hits"] for q in shadow_quotes),
                    actual_candidates_returned=sum(len(q["current_menu"]) for q in quotes),
                    actual_repeated_quote_queries=len(quotes)-len({(q["route"], q["lead_seconds"], tuple(q["all_input_tickets"]),
                      tuple(q["all_considered_vehicle_ids"])) for q in quotes}),
                    shadows=len(discoveries),
                    shadow_projected_models=sum(len(q["candidate_evidence"]["forecasts"]) for q in discoveries),
                    shadow_reason_counts=dict(Counter(q["candidate_evidence"]["reason"] for q in discoveries)),
                    shadow_choices_distinct_from_current=sum(q["candidate_menu_index"]!=0 for q in discoveries),
                    actual_choices_distinct_from_current=sum(q["selected_menu_index"]!=0 for q in discoveries),
                    actual_choices_when_two_routes_ready=sum(sum(n>0 for n in q["all_lane_ready"].values())>=2 for q in discoveries),
                    shadow_wall_ns=sum(q["shadow_wall_ns"] for q in discoveries), shadow_cpu_ns=sum(q["shadow_cpu_ns"] for q in discoveries),
                    arm_wall_ns=runtime_wall_ns, arm_cpu_ns=runtime_cpu_ns, operations=load(out/"operator-summary.json")),
        tenders=[dict(clock=e["t"], route=e["demand_route"], model=e["vehicle_type"],
            quote=e["offered_quote_cents"], orders=e["booking_order_ids"]) for e in called.values()],
        calls_by_model=dict(calls_by_model), amount_currencies="CNY cents", cutoff_s=design_end,
        ontime_24h=sum(v["within_24h"] for v in record_by_ticket.values()),
        ontime_48h=sum(v["within_48h"] for v in record_by_ticket.values()))


def verify_frozen(frozen, expected_hash, method):
    manifest = frozen / "input-manifest.json"
    assert checksum(manifest.read_bytes())==expected_hash
    manifest = load(manifest)
    design = frozen / "design-freeze.json"
    assert manifest["design_sha256"]==checksum(design.read_bytes())
    seal = load(design)
    assert seal["source_sha256"][method.relative_to(ROOT).as_posix()] == checksum(method.read_bytes())
    assert all(checksum((ROOT / p).read_bytes())==digest for p,digest in seal["source_sha256"].items())
    assert set(manifest["worlds"])==set(SETTINGS) and len(manifest["worlds"])==6
    assert all(checksum((frozen/row["input"]).read_bytes())==row["sha256"] for row in manifest["worlds"].values())
    return manifest


def arm_run(frozen, manifest, method_path, scenario, arm, out):
    cfg = load(SOURCE_CONFIG)
    assert cfg["engine_sha256"]==checksum((ENGINE/"shared_sim.py").read_bytes())
    assert cfg["policy_sha256"]==checksum((ENGINE/"s1_policy.py").read_bytes())
    assert sim.factor.FLAGS=="C" and sim.factor.FORCE==""
    root = Path(cfg["native_root"])
    assert root.is_dir()
    input_manifest = manifest["worlds"][scenario]
    case = load(frozen / input_manifest["input"])
    end = input_manifest["common_end_s"]
    candidate = importlib.import_module(f"experiments.serviceability.{method_path.stem}")
    assert Path(candidate.__file__).resolve() == method_path.resolve()
    out.mkdir(parents=True, exist_ok=False)
    dest=out/"world"
    dest.mkdir()
    operational = cfg | dict(horizon_seconds=end, service_deadline_seconds=end, order_sha256=input_manifest["sha256"],
                             prospective_window=scenario, prospective_arm=arm,
                             method_sha256=checksum(method_path.read_bytes()))
    save(dest/"config.json", operational)
    policy = s1_policy.Policy(root, dest)
    w = sim.World(case, policy, cfg["scenario"], cfg["strategy"], dest, end=end, call_mode=cfg["call_mode"])
    instrument = Instrument(w, arm, candidate, out)
    save(out/"metadata.json", dict(world=scenario, arm=arm, input_sha256=input_manifest["sha256"],
        method_sha256=checksum(method_path.read_bytes()), engine_sha256=cfg["engine_sha256"], cutoff_s=end,
        start_utc=utc(), mode="full bounded arrival world; not archived full run"))
    t0, c0 = time.perf_counter_ns(), time.process_time_ns()
    try:
        with ExitStack() as exits:
            instrument.install(exits)
            result = w.run()
        save(out/"world-return.json", result)
        save(dest/"run_status.json", result)
    except Exception as exc:
        failure = f"{type(exc).__name__}:{exc}"
        save(dest/"run_status.json", dict(status="FAILED", error=failure, clock=w.t))
        save(out/"error.json", dict(reason=failure, clock=w.t,
             order_status=w.order_status, holds=w.held, costs=w.costs,
             outstanding_booking_count=len(w.reservations.bookings)))
        w.export()
        raise
    finally:
        instrument.close()
        w.close()
    runtime_wall_ns, runtime_cpu_ns = time.perf_counter_ns()-t0, time.process_time_ns()-c0
    checked = audit(out, case, cfg, end, runtime_wall_ns, runtime_cpu_ns)
    save(out/"score.json", checked)


def first_divergence(reference, other, paths):
    common = 0
    for old, new in zip(reference["tenders"], other["tenders"]):
        if old != new:
            break
        common += 1
    if common==len(reference["tenders"])==len(other["tenders"]):
        return None
    old = reference["tenders"][common] if len(reference["tenders"]) > common else None
    new = other["tenders"][common] if len(other["tenders"]) > common else None
    contexts = {}
    for label, decision in (("current", old), ("other", new)):
        if decision is None:
            continue
        matching = [q for q in rows(paths[label] / "forecast.jsonl")
                    if q["t"]==decision["clock"] and q["route"]==decision["route"]]
        contexts[label] = matching
    return dict(shared_first_tenders=common, baseline_next=old, challenger_next=new, forecast_contexts=contexts)


def compare(runpath):
    composite = {}
    for window in SETTINGS:
        paths = {a: runpath / window / a for a in ARMS}
        scores = {a: (load(p/"score.json") if (p/"score.json").is_file() else None) for a,p in paths.items()}
        base = scores["current"]
        found = {}
        for arm in ARMS:
            now = scores[arm]
            if base is None or now is None:
                found[arm] = dict(status="FAILED_ARM", reference_score_present=base is not None,
                                  arm_score_present=now is not None)
                continue
            names = base["all_tickets"]
            assert names.keys()==now["all_tickets"].keys()
            incomplete_on_either = []
            timing = {}
            for name in names:
                oldest = names[name]["departure_s"]
                new = now["all_tickets"][name]["departure_s"]
                if oldest is None or new is None:
                    incomplete_on_either.append(name)
                else:
                    timing[name]=new-oldest
            found[arm] = dict(status="COMPLETE_REPORT", cash_cents=now["cash_cents"],
                savings_cents=base["cash_cents"]-now["cash_cents"], trips=len(now["trips"]),
                completed=now["departed_orders"], due_24h=now["ontime_24h"], due_48h=now["ontime_48h"],
                strict_late={key:delay for key,delay in timing.items() if delay>0},
                tickets_incomplete_on_either_arm=incomplete_on_either,
                maximum_departure_difference_s=max(timing.values(),default=None),
                tail=now["tail"], hard_rules_complete=now["score_complete_hard_rules"],
                terminal=now["terminal"], pressure=now["pressure"], budget=now["budget"],
                divergence=first_divergence(base,now,{"current":paths["current"],"other":paths[arm]}))
        composite[window] = found
    main = {}
    for arm in ARMS:
        scorecards = [composite[window][arm] for window in SETTINGS]
        all_scorecards_exist = all(q["status"]=="COMPLETE_REPORT" for q in scorecards)
        main[arm] = dict(all_scorecards_exist=all_scorecards_exist,
            completed_micro_worlds=sum(q["status"]=="COMPLETE_REPORT" for q in scorecards),
            signed_net_savings_cents=sum(q["savings_cents"] for q in scorecards) if all_scorecards_exist else None,
            worlds_with_positive_savings=sum(q.get("savings_cents", 0)>0 for q in scorecards),
            worlds_with_negative_savings=sum(q.get("savings_cents", 0)<0 for q in scorecards),
            worlds_with_any_strict_late_tickets=sum(bool(q.get("strict_late")) for q in scorecards),
            hard_rules_complete_micro_worlds=sum(q.get("hard_rules_complete",False) for q in scorecards),
            world_count=len(SETTINGS))
    save(runpath / "comparison.json", dict(summary=main, per_world=composite))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--frozen", type=Path, required=True)
    ap.add_argument("--input-manifest-sha256", required=True)
    ap.add_argument("--method", type=Path, required=True)
    ap.add_argument("--review-note", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--one", nargs=2)
    opt=ap.parse_args()
    frozen, method, review, out=[p.resolve() for p in (opt.frozen,opt.method,opt.review_note,opt.out)]
    reviewed=load(review)
    assert reviewed["input_manifest_sha256"]==opt.input_manifest_sha256
    assert reviewed["opened_scores"] is False and reviewed["exact_seed_regenerations"]==6
    manifest=verify_frozen(frozen,opt.input_manifest_sha256,method)
    if opt.one:
        scenario, arm=opt.one
        assert scenario in SETTINGS and arm in ARMS
        arm_run(frozen, manifest, method, scenario, arm, out)
        return
    out.mkdir(parents=True,exist_ok=False)
    save(out/"run-design.json",dict(registered_at_utc=utc(),registered_windows=list(SETTINGS),arms=ARMS,
         input_manifest_sha256=opt.input_manifest_sha256,method_sha256=checksum(method.read_bytes()),
         independent_review_file=review.relative_to(ROOT).as_posix(),independent_review_sha256=checksum(review.read_bytes()),
         fail_mode="retain terminal evidence and denominator, no replacement or retries",
         per_world_wall_limit_s=PER_WORLD_TIMEOUT, maximum_runs=len(SETTINGS)*len(ARMS), command=sys.argv))
    runner=[sys.executable,"-B","-X","utf8","-m","experiments.serviceability.prospective_runner"]
    start = time.time()
    for window in SETTINGS:
        path=out/window
        path.mkdir()
        for arm in ARMS:
            argv=runner+["--frozen",str(frozen),"--input-manifest-sha256",opt.input_manifest_sha256,
                        "--method",str(method),"--review-note",str(review),"--out",str(path/arm),"--one",window,arm]
            with (path/f"{arm}-console.log").open("x",encoding="utf-8") as logged:
                t0=time.perf_counter()
                try:
                    ran=subprocess.run(argv, cwd=ROOT, stdout=logged, stderr=subprocess.STDOUT,timeout=PER_WORLD_TIMEOUT)
                    status=dict(status="FINISHED" if ran.returncode==0 else "FAILED",exit_code=ran.returncode)
                except subprocess.TimeoutExpired:
                    status=dict(status="HARD_PROCESS_TIMEOUT", timeout_s=PER_WORLD_TIMEOUT)
                save(path/f"{arm}-execution.json",status|dict(wall_seconds=time.perf_counter()-t0))
    compare(out)
    save(out/"completed.json",dict(elapsed_s=time.time()-start,attempted=len(SETTINGS)*len(ARMS),completed_at_utc=utc()))


if __name__=="__main__":
    main()
