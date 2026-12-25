"""Single-process event executor for the isolated multi-line joint research entry point."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from copy import deepcopy
from heapq import heappop, heappush
from itertools import count
from time import perf_counter

from .execution_rules import (
    Calendar, COST_RULES, DEFAULTS, PHYSICAL, active_pricing, cost_row,
    duration_for_load, duration_for_unload, event_peak, exact_split_basis,
    percentiles, pool_choice, split_check,
)

RANK = {
    "HANDOFF": 0, "DEPART": 1, "REWORK_END": 2, "ARRIVAL": 3,
    "INFO": 4, "READY": 4, "KNOWN": 5, "TRUCK_ARRIVE": 6, "YARD_ENTER": 7,
    "LOAD_START": 8, "NODE_ARRIVE": 9, "UNLOAD_START": 10,
    "REVIEW": 11, "CUTOFF": 12,
}


def indexed(rows, what):
    out = {r["id"]: r for r in rows}
    if len(rows) != len(out):
        raise ValueError(f"{what} 含重复 ID")
    return out


def physical_known(hu):
    for key in PHYSICAL:
        if hu.get(key) is None:
            return False
    return all(isinstance(hu[k], (int, float)) and hu[k] > 0 for k in ("l", "w", "h", "kg"))


class Execution:
    def __init__(self, world, method, config):
        from .packing import check_layout
        from . import policy
        self.settings = {**DEFAULTS, **world.get("settings", {})}
        self.method = method
        self.config = {**(config or {}), "_state": {}}
        self.decide = self.config.pop("decision_fn", None) or policy.decide
        self.line_priority = self.config.pop("line_priority_fn", None) or getattr(policy, "line_priority", None)
        self.check_layout = self.config.pop("check_fn", None) or check_layout
        self.lines = indexed(world["lines"], "专线")
        self.orders = indexed(world["orders"], "订单")
        self.hus = indexed(world["hus"], "HU")
        self.vehicles = indexed(world["vehicles"], "车型")
        if len(set(l["dock"] for l in self.lines.values())) != len(self.lines):
            raise ValueError("当前模型要求每条线一个专属月台，月台不能跨线重复")
        self.environment = world.get("environment", {})
        self.by_order = defaultdict(list)
        self.state = {h: "expected" for h in self.hus}
        self.arrivals = {}
        self.entered = {}
        self.exited = {}
        self.released = {}
        self.available_since = {}
        self.successful_load_start = {}
        self.failed_at = {}
        self.delivered = {}
        self.departed_at = {}
        self.errors = {}
        self.observed = {}
        self.info_at = {}
        self.announced = defaultdict(set)
        self.seen = defaultdict(dict)
        self.ready = defaultdict(dict)
        self.external = deque()
        self.staged = 0
        self.peak_staged = self.peak_external = 0
        self.line_version = Counter()
        self.resource_version = 0
        self.booked_parts = defaultdict(set)
        self.sent_parts = Counter()
        self.handoff_times = defaultdict(list)
        self.split_proof = {}
        self.bookings = set()
        self.assigned = {}
        self.trips = {}
        self.idempotence = {}
        self.events = []
        self.allocations = []
        self.decisions = []
        self.plans = []
        self.costs = []
        self.cycle_ms = []
        self.queue = []
        self.seq = count()
        self.clock = 0
        self.calendar = Calendar()
        self.review_at = {}
        self.dirty = set()
        self.closed = False
        self.forks = [f"fork:{i+1}" for i in range(self.settings["forklifts"])]
        self.crews = [f"crew:{i+1}" for i in range(self.settings["crews"])]
        self.yards = [f"yard:{i+1}" for i in range(self.settings["yard_slots"])]
        self.slots = [f"purchase:{i+1}" for i in range(self.settings["booking_slots"])]
        for row in self.hus.values():
            if row["order_id"] not in self.orders:
                raise ValueError(f"HU {row['id']} 引用未知订单")
            self.by_order[row["order_id"]].append(row["id"])
            self.push(row["arrival"], "ARRIVAL", row["id"])
            self.push(row["known"], "INFO", row["id"])
        for oid, order in self.orders.items():
            if order.get("total_hus") != len(self.by_order[oid]):
                raise ValueError(f"输入原始HU清单与原票申报数量不一致 {oid}")
        self.cutoff = max((r["arrival"] for r in self.hus.values()), default=0) + self.settings["tail_minutes"]
        self.push(self.cutoff, "CUTOFF", "")

    def push(self, at, kind, key):
        if type(at) is not int or at < self.clock:
            raise ValueError(f"{kind}/{key} 的分钟时点非法 {at}")
        heappush(self.queue, (at, RANK[kind], str(key), next(self.seq), kind, key))

    def event(self, kind, **fields):
        self.events.append({"at": self.clock, "kind": kind, **fields})

    def bill(self, category, obj, start, end, qty, line, event, rate=None, free=0):
        if rate is None:
            rate = self.settings[COST_RULES[category][1]]
        self.costs.append(cost_row(category, obj, start, end, qty, rate, line, event, free=free))

    def resource(self, obj, resources, start, end, purpose):
        spans = [(r, start, end) for r in resources]
        self.calendar.put(spans)
        for r in resources:
            self.event("RESOURCE_RESERVED", object_id=obj, resource=r, start=start, end=end, purpose=purpose)
        self.resource_version += 1

    def alloc(self, state, trip, hid):
        h = self.hus[hid]
        self.allocations.append({"at": self.clock, "state": state, "trip_id": trip,
                                 "order_id": h["order_id"], "hu_id": hid, "qty": 1,
                                 "node": self.orders[h["order_id"]].get("node"),
                                 "subtask_id": f"{trip}/{h['order_id']}"})

    def admission(self):
        while self.staged < self.settings["staging_slots"] and self.external:
            hid = self.external.popleft()
            row = self.hus[hid]
            self.entered[hid] = self.clock
            self.staged += 1
            self.peak_staged = max(self.staged, self.peak_staged)
            self.state[hid] = "processing"
            line = self.orders[row["order_id"]]["line"]
            self.event("STAGE_IN", hu_id=hid, line=line)
            self.bill("overflow", hid, row["arrival"], self.clock, self.clock - row["arrival"], line, "STAGE_IN")
            ready = self.clock + max(0, row["ready"] - row["arrival"])
            self.push(ready, "READY", hid)
            self.push(max(ready, row["known"]), "KNOWN", hid)

    def fail_hu(self, hid, reason):
        if self.state[hid] in ("handed", "exception"):
            return
        row = self.hus[hid]
        line = self.orders[row["order_id"]]["line"]
        self.ready[line].pop(hid, None)
        self.announced[line].discard(hid)
        if hid in self.entered and hid not in self.exited:
            self.staged -= 1
            self.exited[hid] = self.clock
        self.state[hid] = "exception"
        self.errors[hid] = reason
        self.failed_at[hid] = self.clock
        trip = self.assigned.get(hid)
        if trip:
            self.alloc("EXCEPTION", trip, hid)
        self.event("HU_EXCEPTION", hu_id=hid, order_id=row["order_id"], trip_id=trip, line=line, reason=reason)
        self.line_version[line] += 1

    def announce(self, hid):
        h = self.hus[hid]
        order = self.orders[h["order_id"]]
        line = order["line"]
        obs = self.observed.get(hid)
        if obs is None:
            declaration = h.get("observed") or {}
            spec = {k: declaration.get(k) for k in PHYSICAL}
            obs = {"id": hid, "order_id": h["order_id"], "node": order.get("node"),
                   "arrival": h["arrival"], "ready": self.released[hid], "known": self.info_at.get(hid, self.clock),
                   "available_at": self.clock, "dimensions_certified": h.get("dimensions_certified", False),
                   "mass_certified": h.get("mass_certified", False),
                   "template_id": h.get("template_id"), "template_version": h.get("template_version"),
                   **{k: declaration[k] for k in ("fragile", "can_be_upper", "special_class", "shape")
                      if k in declaration},
                   **spec}
            self.observed[hid] = obs
        self.seen[h["order_id"]][hid] = obs
        self.announced[line].discard(hid)
        self.event("KNOWN", hu_id=hid, line=line, order_id=h["order_id"])
        if (line not in self.lines or order.get("node") not in self.lines[line]["nodes"]
                or line not in order.get("eligible_line_ids", [line]) or h.get("node") != order.get("node")):
            self.fail_hu(hid, "unknown_or_ineligible_target_node")
        elif h.get("special_class") != "normal" or order.get("special_class", "normal") != "normal":
            self.fail_hu(hid, "special_class_manual")
        elif not physical_known(obs):
            self.fail_hu(hid, "missing_or_invalid_physical_declaration")
        else:
            self.state[hid] = "available"
            self.ready[line][hid] = obs
            self.available_since.setdefault(hid, self.clock)
            self.line_version[line] += 1
            self.dirty.add(line)

    def vehicle_options(self, line):
        return [active_pricing(v, line, self.clock) for v in self.vehicles.values()
                if v["id"] in line.get("vehicle_ids", line.get("eligible_vehicle_ids", self.vehicles))
                and line["id"] in v.get("eligible_lines", self.lines)
                and v.get("valid_from", 0) <= self.clock <= v.get("valid_to", 10**10)]

    def order_view(self, oid, vehicles):
        order = self.orders[oid]
        parts = self.booked_parts[oid]
        total = order["total_hus"]
        allocated = sum(len(self.trips[trip]["order_hus"][oid]) for trip in parts)
        remaining = total - allocated
        basis = self.split_proof.get(oid)
        if not basis and order.get("split") == "necessary":
            basis = exact_split_basis(self.seen[oid].values(), vehicles)
        times = self.handoff_times[oid]
        return {
            "id": oid, "line": order["line"], "node": order.get("node"), "due": order["due"],
            "split": order.get("split") or "never", "min_qty": order.get("min_qty", 1),
            "max_parts": order.get("max_parts", total), "max_gap": order.get("max_gap"),
            "total_hus": total, "remaining_hus": remaining, "parts": len(parts),
            "necessary_proof": basis, "first_handoff": min(times, default=None),
            "last_handoff": max(times, default=None), "observed_hus": len(self.seen[oid]),
        }

    def request(self, line_id):
        line = self.lines[line_id]
        hus = list(self.ready[line_id].values())
        vehicles = self.vehicle_options(line)
        orders = {h["order_id"]: None for h in hus}
        orders = {oid: self.order_view(oid, vehicles) for oid in orders}
        groups = [[f"dock:{line['dock']}"], self.forks, self.crews]
        window = (self.settings["shift_open"], self.settings["shift_close"])
        earliest = {}
        for v in vehicles:
            at = self.clock + v.get("lead_min", self.settings["lead_min"])
            slot = pool_choice(self.calendar, groups, at, 1, window)
            earliest[v["id"]] = slot[0] if slot else None
        resources = {"earliest_by_vehicle": earliest,
                     "earliest_load": min((v for v in earliest.values() if v is not None), default=None),
                     "active_bookings": len(self.bookings), "free_staging": self.settings["staging_slots"] - self.staged,
                     "available_booking_slots": self.settings["booking_slots"] - len(self.bookings)}
        # The request remains an observation at issue time, including the effective quote.
        return {"now": self.clock, "line": deepcopy(line), "hus": deepcopy(hus),
                "orders": deepcopy(orders), "vehicles": deepcopy(vehicles),
                "resources": resources, "settings": dict(self.settings),
                "announced_unavailable_hus": sorted(self.announced[line_id]),
                "snapshot": [line_id, self.line_version[line_id], self.resource_version]}

    def validate_proposal(self, req, cand):
        line = req["line"]
        ids = cand.get("hu_ids", [])
        if not ids or len(ids) != len(set(ids)):
            return "invalid_hu_set"
        if any(h not in self.ready[line["id"]] for h in ids):
            return "hu_unavailable"
        if len(self.bookings) >= len(self.slots):
            return "procurement_capacity"
        v = next((v for v in self.vehicle_options(self.lines[line["id"]]) if v["id"] == cand.get("vehicle_id")), None)
        prior_vehicle = next((old for old in req["vehicles"] if old["id"] == cand.get("vehicle_id")), None)
        if v is None or prior_vehicle != v or cand.get("quote_version", v["quote_version"]) != v["quote_version"]:
            return "quote_or_vehicle_expired"
        if req["line"] != self.lines[line["id"]] or req["settings"] != self.settings:
            return "stale_dependencies"
        past = {h["id"]:h for h in req["hus"]}
        if any(past.get(h) != self.observed[h] for h in ids):
            return "stale_dependencies"
        current_vehicles = self.vehicle_options(self.lines[line["id"]])
        for oid in {self.hus[h]["order_id"] for h in ids}:
            if req["orders"].get(oid) != self.order_view(oid,current_vehicles):
                return "stale_dependencies"
        max_kg = max(self.observed[h]["kg"] for h in ids)
        if not self.capable_forks(max_kg) or max_kg > self.settings["node_lift_max_kg"]:
            return "forklift_max_kg"
        actual_nodes = {self.observed[h]["node"] for h in ids}
        stops = [node for node in line["nodes"] if node in actual_nodes]
        if cand.get("stops") != stops or set(stops) != actual_nodes:
            return "illegal_stop_sequence"
        counts = Counter(self.hus[h]["order_id"] for h in ids)
        for oid, n in counts.items():
            problem = split_check(req["orders"][oid], n)
            if problem:
                return problem
        packing = cand.get("packing", {})
        if packing.get("status") != "feasible":
            return "packing_status"
        checks = self.check_layout([self.observed[h] for h in ids], v, stops, packing["placements"])
        if not checks["ok"]:
            return "planning_check:" + str(checks.get("reason"))
        # Commit dependency checks precede any reservation, event, or monetary effect.
        return (v, stops, checks)

    def capable_forks(self, mass):
        if mass > self.settings["forklift_max_kg"]:
            return []
        if mass > self.settings["standard_forklift_max_kg"]:
            return self.forks[:self.settings["heavy_forklifts"]]
        return self.forks

    def commit(self, req, cand):
        line = req["line"]["id"]
        token = cand.get("idempotency_key", (line, self.clock, tuple(cand.get("hu_ids", [])), cand.get("vehicle_id")))
        if token in self.idempotence:
            previous, existing = self.idempotence[token]
            signature = (line, tuple(cand.get("hu_ids", [])), cand.get("vehicle_id"), tuple(cand.get("stops", [])),
                         tuple(tuple(sorted(p.items())) for p in cand.get("packing", {}).get("placements", [])))
            return (existing, None) if previous == signature else (None, "idempotency_payload_conflict")
        current = [line, self.line_version[line], self.resource_version]
        if cand.get("snapshot", req["snapshot"]) != current or req["snapshot"] != current:
            return None, "stale_dependencies"
        checked = self.validate_proposal(req, cand)
        if isinstance(checked, str):
            return None, checked
        v, stops, checks = checked
        ids = list(cand["hu_ids"])
        trip = f"TR{len(self.trips)+1:06d}"
        occupied = {self.trips[t]["procurement_slot"] for t in self.bookings}
        slot = next(s for s in self.slots if s not in occupied)
        planned_arrival = self.clock + v.get("lead_min", self.settings["lead_min"])
        row = {"trip_id": trip, "line": line, "dock": req["line"]["dock"], "vehicle_id": v["id"],
               "vehicle": v, "procurement_slot": slot, "book": self.clock, "eta": planned_arrival,
               "quote_version": v["quote_version"], "rule_version": "EXEC-1", "snapshot": current,
               "route_version": req["line"].get("route_version"),
               "templates": {h: [self.observed[h].get("template_id"), self.observed[h].get("template_version")] for h in ids},
               "hu_ids": ids, "stops": stops, "placements": cand["packing"]["placements"], "planning_checks": checks,
               "order_hus": {}, "stops_actual": [], "resource_spans": [], "status": "booked"}
        for hid in ids:
            oid = self.hus[hid]["order_id"]
            row["order_hus"].setdefault(oid, []).append(hid)
            self.ready[line].pop(hid)
            self.state[hid] = "booked"
            self.assigned[hid] = trip
            self.booked_parts[oid].add(trip)
            if req["orders"][oid].get("necessary_proof"):
                self.split_proof[oid] = req["orders"][oid]["necessary_proof"]
            self.alloc("LOCK", trip, hid)
        self.trips[trip] = row
        self.plans.append(row)
        self.bookings.add(trip)
        signature = (line, tuple(ids), v["id"], tuple(stops), tuple(tuple(sorted(p.items())) for p in row["placements"]))
        self.idempotence[token] = signature, trip
        self.line_version[line] += 1
        self.resource_version += 1
        self.event("BOOK", trip_id=trip, line=line, eta=planned_arrival, resource=slot, hu_ids=ids, vehicle_id=v["id"])
        self.bill("booking", trip, self.clock, self.clock, 1, line, "BOOK")
        delay = self.environment.get("vehicle_delay_by_line", {}).get(line, self.environment.get("vehicle_delay_min", 0))
        self.push(planned_arrival + delay, "TRUCK_ARRIVE", trip)
        return trip, None

    def schedule_review(self, line, at):
        if self.closed or self.review_at.get(line, at + 1) <= at:
            return
        self.review_at[line] = at
        self.push(at, "REVIEW", line)

    def dispatch(self):
        lines = [k for k in self.dirty if self.ready[k]]
        self.dirty.clear()
        if not lines or self.closed:
            return
        begin = perf_counter()
        if self.line_priority:
            lines.sort(key=lambda line: (self.line_priority(self.request(line), self.method, self.config), line))
        else:
            lines.sort(key=lambda line: (min(self.orders[h["order_id"]]["due"] for h in self.ready[line].values()), line))
        for line in lines:
            start = perf_counter()
            req = self.request(line)
            if len(self.bookings) >= self.settings["booking_slots"]:
                self.decisions.append({"at": self.clock, "line": line, "action": "PASSIVE_WAIT",
                                       "reason": "procurement_capacity", "snapshot": req["snapshot"],
                                       "visible_hus": [h["id"] for h in req["hus"]], "ms": 0.0})
                continue
            cand = self.decide(req, self.method, self.config)
            action = cand.get("action", "WAIT")
            reason = None
            trip = None
            if action == "RELEASE":
                trip, reason = self.commit(req, cand)
            if not trip and self.ready[line]:
                when = min(self.clock + self.settings["review_min"], cand.get("next_review") or self.clock + self.settings["review_min"])
                self.schedule_review(line, max(self.clock + 1, int(when)))
            elif self.ready[line]:
                self.schedule_review(line, self.clock + 1)
            self.decisions.append({"at": self.clock, "line": line, "action": "REJECT" if reason else action,
                                   "reason": reason or cand.get("reason"), "trip_id": trip,
                                   "snapshot": req["snapshot"], "visible_hus": [h["id"] for h in req["hus"]],
                                   "next_review": self.review_at.get(line), "vehicle_id": cand.get("vehicle_id"),
                                   "hu_ids": cand.get("hu_ids", []), "diagnostics": cand.get("diagnostics", {}),
                                   "ms": (perf_counter()-start)*1000})
        self.cycle_ms.append({"at": self.clock, "ms": (perf_counter()-begin)*1000})


    def truck_arrival(self, trip):
        p = self.trips[trip]
        p["arrived"] = self.clock
        self.event("TRUCK_ARRIVE", trip_id=trip, line=p["line"])
        duration = duration_for_load(p["placements"], self.settings)
        max_kg = max(self.observed[h]["kg"] for h in p["hu_ids"])
        slot = pool_choice(self.calendar, [[f"dock:{p['dock']}"], self.capable_forks(max_kg), self.crews], self.clock,
                           duration, (self.settings["shift_open"], self.settings["shift_close"]))
        if slot is None:
            self.cancel(trip, "no_origin_shift_capacity", correct=False)
            return
        start, resources = slot
        end = start + duration
        p.update(load_start=start, load_end=end, status="queue")
        self.resource(trip, resources, start, end, "origin_load_or_failed_attempt")
        p["resource_spans"].extend([[r, start, end] for r in resources])
        if start > self.clock:
            choices = [(self.calendar.gap([r], self.clock, start - self.clock), r) for r in self.yards]
            # A vacancy must remain clear up to the actual dock service. If no such vacancy
            # exists the truck waits outside the gate for the entire interval.
            usable = next((r for first, r in choices if first == self.clock), None)
            if usable is None:
                self.event("YARD_FULL", trip_id=trip, line=p["line"], start=self.clock, end=start)
            else:
                self.resource(trip, [usable], self.clock, start, "yard_queue")
                p["resource_spans"].append([usable, self.clock, start])
                self.event("YARD_ENTER", trip_id=trip, line=p["line"], resource=usable, until=start)
        self.push(start, "LOAD_START", trip)

    def release_slot(self, trip):
        p = self.trips[trip]
        self.bookings.remove(trip)
        p["resource_spans"].append([p["procurement_slot"], p["book"], self.clock])
        self.event("PROCUREMENT_RELEASE", trip_id=trip, resource=p["procurement_slot"],
                   start=p["book"], end=self.clock, line=p["line"])
        self.resource_version += 1
        self.dirty.update(line for line, entries in self.ready.items() if entries)

    def start_load(self, trip):
        p = self.trips[trip]
        ids = p["hu_ids"]
        self.event("LOAD_START", trip_id=trip, line=p["line"], hu_ids=ids)
        free = self.settings["origin_free_min"]
        self.bill("origin_wait", trip, p["arrived"], self.clock, max(0, self.clock-p["arrived"]-free),
                  p["line"], "LOAD_START", free=free)
        true_hus = [self.hus[h] for h in ids]
        unknown = [h["id"] for h in true_hus if not physical_known(h)]
        actual = []
        if unknown:
            result = {"ok": False, "reason": "unknown_physical_truth", "ids": unknown}
        else:
            for place in p["placements"]:
                h = self.hus[place["id"]]
                rotated = place.get("rotated", False)
                dims = (h["w"], h["l"], h["h"]) if rotated else (h["l"], h["w"], h["h"])
                actual.append({**place, "l": dims[0], "w": dims[1], "h": dims[2]})
            result = self.check_layout(true_hus, p["vehicle"], p["stops"], actual)
            capable = self.capable_forks(max(h["kg"] for h in true_hus))
            if (not any(r in capable for r, _, _ in p["resource_spans"])
                    or any(h["kg"] > self.settings["node_lift_max_kg"] for h in true_hus)):
                result = {"ok": False, "reason": "actual_forklift_capacity"}
        p.update(actual_placements=actual, execution_checks=result)
        if not result["ok"]:
            p["status"] = "rework"
            self.event("LOAD_REJECT", trip_id=trip, line=p["line"], reason=result["reason"])
            self.push(p["load_end"], "REWORK_END", trip)
        else:
            p["status"] = "loading"
            self.successful_load_start.update({h: self.clock for h in ids})
            self.push(p["load_end"], "DEPART", trip)

    def remeasure(self, p):
        """A failed trial permits scale/envelope readings, not hidden handling declarations."""
        trip = p["trip_id"]
        manual = set()
        for hid in p["hu_ids"]:
            h = self.hus[hid]
            oid = h["order_id"]
            measured = {k: h.get(k) for k in ("l", "w", "h", "kg")}
            public = {**self.observed[hid], **measured, "known": self.clock,
                      "dimensions_certified": True, "mass_certified": True}
            self.observed[hid] = self.seen[oid][hid] = public
            self.event("MEASURED", hu_id=hid, order_id=oid, trip_id=trip, line=p["line"],
                       physical_fields=measured, observed_at=self.clock)
            if (not physical_known(public) or not self.capable_forks(public["kg"])
                    or public["kg"] > self.settings["node_lift_max_kg"]):
                manual.add(hid)

        failed = p["execution_checks"]
        # A heavier measured unit may be safely replanned on a suitable heavy forklift.
        if failed["reason"] != "actual_forklift_capacity":
            # actual_placements uses the original coordinates/orientations and only the
            # four quantities just released by measurement. The recheck uses public HU rules.
            replay = self.check_layout([self.observed[h] for h in p["hu_ids"]], p["vehicle"],
                                       p["stops"], p["actual_placements"])
            p["measurement_recheck"] = {"ok": replay["ok"], "reason": replay["reason"]}
            if replay["ok"] or replay["reason"] != failed["reason"]:
                implicated = failed.get("culprit_ids") or failed.get("ids") or p["hu_ids"]
                manual.update(implicated)
        if manual:
            self.event("MANUAL_REVIEW", trip_id=trip, line=p["line"], hu_ids=sorted(manual),
                       reason=failed["reason"], source="failed_trial_and_paid_measurement")
        return manual

    def cancel(self, trip, reason, correct):
        p = self.trips[trip]
        p.update(status="cancelled", cancelled_at=self.clock, cancel_reason=reason)
        self.event("CANCEL", trip_id=trip, line=p["line"], reason=reason)
        self.bill("cancel", trip, p.get("arrived", self.clock), self.clock, 1, p["line"], "CANCEL")
        manual = set()
        if correct:
            self.bill("rework", trip, p["load_start"], self.clock, len(p["hu_ids"]), p["line"], "CANCEL")
            manual = self.remeasure(p)
        for oid, ids in p["order_hus"].items():
            self.booked_parts[oid].remove(trip)
            line = p["line"]
            for hid in ids:
                self.alloc("CANCEL", trip, hid)
                self.assigned.pop(hid, None)
                if self.closed or hid in manual:
                    self.fail_hu(hid, "tail_after_cancel" if self.closed else "manual_after_measurement")
                else:
                    self.state[hid] = "available"
                    self.ready[line][hid] = self.observed[hid]
                    self.dirty.add(line)
                    self.line_version[line] += 1
        self.release_slot(trip)

    def next_node(self, trip, index):
        p = self.trips[trip]
        line = self.lines[p["line"]]
        chain = line["nodes"]
        prev = chain.index(p["stops"][index-1]) if index else -1
        target = chain.index(p["stops"][index])
        arrive = self.clock
        for leg in range(prev + 1, target + 1):
            # A separate environment path supplies realized minute-of-day traffic.
            # It is not exposed in requests or in candidates.
            delays = self.environment.get("traffic_delay_by_hour", {})
            extra = delays.get(str((arrive % 1440)//60), 0)
            arrive += line["travel"][leg] + extra
        node = p["stops"][index]
        self.event("LEG_DEPART", trip_id=trip, line=p["line"], destination=node)
        self.push(arrive, "NODE_ARRIVE", (trip, index))

    def depart(self, trip):
        p = self.trips[trip]
        p.update(status="transit", depart=self.clock)
        self.event("LOAD_END", trip_id=trip, line=p["line"])
        self.event("DEPART", trip_id=trip, line=p["line"], hu_ids=p["hu_ids"])
        for oid, ids in p["order_hus"].items():
            if self.sent_parts[oid]:
                self.bill("split", f"{trip}/{oid}", self.clock, self.clock, 1, p["line"], "DEPART")
            self.sent_parts[oid] += 1
            for hid in ids:
                self.state[hid] = "transit"
                self.exited[hid] = self.clock
                self.departed_at[hid] = self.clock
                self.staged -= 1
                self.alloc("DEPART", trip, hid)
        self.bill("procurement", trip, p["book"], self.clock, 1, p["line"], "DEPART", rate=p["vehicle"]["price"])
        self.bill("loading", trip, p["load_start"], self.clock, len(p["hu_ids"]), p["line"], "LOAD_END")
        self.release_slot(trip)
        self.next_node(trip, 0)

    def node_arrival(self, trip, index):
        p = self.trips[trip]
        line = self.lines[p["line"]]
        node = p["stops"][index]
        here = [q for q in p["actual_placements"] if self.hus[q["id"]]["node"] == node]
        duration = duration_for_unload(here, self.settings)
        window = line.get("node_windows", {}).get(node, (self.settings["node_open"], self.settings["node_close"]))
        servers = [f"node:{node}:{i+1}" for i in range(self.settings["node_servers"])]
        slot = pool_choice(self.calendar, [servers], self.clock, duration, window)
        self.event("NODE_ARRIVE", trip_id=trip, line=p["line"], node=node)
        self.bill("stop", f"{trip}/{node}", self.clock, self.clock, 1, p["line"], "NODE_ARRIVE")
        if slot is None:
            for hid in p["hu_ids"]:
                if self.state[hid] == "transit":
                    self.fail_hu(hid, "node_service_unavailable")
            p.update(status="node_exception", closed_at=self.clock)
            self.event("TRIP_CLOSE", trip_id=trip, line=p["line"], reason="node_service_unavailable")
            return
        start, resources = slot
        end = start + duration
        self.resource(trip, resources, start, end, "node_unload")
        p["resource_spans"].append([resources[0], start, end])
        checked = p["execution_checks"]["stops"][index]
        p["stops_actual"].append({"node": node, "arrive": self.clock, "start": start, "end": end,
                                  "resource": resources[0], "hu_ids": [q["id"] for q in here],
                                  "after_unload": checked})
        self.push(start, "UNLOAD_START", (trip, index))
        self.push(end, "HANDOFF", (trip, index))

    def unload_start(self, trip, index):
        p = self.trips[trip]
        stop = p["stops_actual"][index]
        free = self.settings["node_free_min"]
        self.event("UNLOAD_START", trip_id=trip, line=p["line"], node=stop["node"], hu_ids=stop["hu_ids"])
        self.bill("node_wait", f"{trip}/{stop['node']}", stop["arrive"], self.clock,
                  max(0, self.clock-stop["arrive"]-free), p["line"], "UNLOAD_START", free=free)

    def handoff(self, trip, index):
        p = self.trips[trip]
        stop = p["stops_actual"][index]
        ids = stop["hu_ids"]
        self.bill("unloading", f"{trip}/{stop['node']}", stop["start"], self.clock, len(ids),
                  p["line"], "HANDOFF")
        self.event("UNLOAD_END", trip_id=trip, line=p["line"], node=stop["node"], hu_ids=ids,
                   remaining=stop["after_unload"]["remaining"])
        for hid in ids:
            h = self.hus[hid]
            oid = h["order_id"]
            gap = self.orders[oid].get("max_gap")
            prior = self.handoff_times[oid]
            if gap is not None and prior and self.clock - min(prior) > gap:
                self.fail_hu(hid, "handoff_gap_exceeded")
                continue
            self.alloc("HANDOFF", trip, hid)
            self.delivered[hid] = self.clock
            self.state[hid] = "handed"
            prior.append(self.clock)
            self.event("HANDOFF", hu_id=hid, order_id=oid, trip_id=trip, node=stop["node"], line=p["line"])
            if len(prior) == self.orders[oid]["total_hus"]:
                self.event("ORDER_COMPLETE", order_id=oid, line=p["line"], node=stop["node"],
                           due=self.orders[oid]["due"], on_time=self.clock <= self.orders[oid]["due"])
        self.line_version[p["line"]] += 1
        self.event("NODE_DEPART", trip_id=trip, line=p["line"], node=stop["node"])
        if index + 1 < len(p["stops"]):
            self.next_node(trip, index+1)
        else:
            p.update(status="closed", closed_at=self.clock)
            self.event("TRIP_CLOSE", trip_id=trip, line=p["line"])

    def process(self, kind, key):
        if kind == "ARRIVAL":
            self.state[key] = "external"
            self.arrivals[key] = self.clock
            self.external.append(key)
            self.event("ARRIVAL", hu_id=key, order_id=self.hus[key]["order_id"])
        elif kind == "INFO":
            self.info_at[key] = self.clock
            oid = self.hus[key]["order_id"]
            if self.state[key] not in ("exception", "handed"):
                self.announced[self.orders[oid]["line"]].add(key)
            self.event("INFO_RECEIVED", hu_id=key, order_id=oid, line=self.orders[oid]["line"])
        elif kind == "READY":
            if self.state[key] != "exception":
                self.released[key] = self.clock
                self.event("READY", hu_id=key, order_id=self.hus[key]["order_id"])
        elif kind == "KNOWN":
            if self.state[key] != "exception":
                self.announce(key)
        elif kind == "REVIEW":
            if self.review_at.get(key) == self.clock:
                del self.review_at[key]
                self.dirty.add(key)
        elif kind == "TRUCK_ARRIVE":
            self.truck_arrival(key)
        elif kind == "LOAD_START":
            self.start_load(key)
        elif kind == "REWORK_END":
            self.cancel(key, self.trips[key]["execution_checks"]["reason"], correct=True)
        elif kind == "DEPART":
            self.depart(key)
        elif kind == "NODE_ARRIVE":
            self.node_arrival(*key)
        elif kind == "UNLOAD_START":
            self.unload_start(*key)
        elif kind == "HANDOFF":
            self.handoff(*key)
        elif kind == "CUTOFF":
            self.closed = True
            self.event("TAIL_CUTOFF")
            for hid in self.hus:
                if self.state[hid] not in ("booked", "transit", "handed", "exception"):
                    if self.state[hid] == "external":
                        row = self.hus[hid]
                        self.bill("overflow", hid, row["arrival"], self.clock, self.clock-row["arrival"],
                                  self.orders[row["order_id"]]["line"], "TAIL_CUTOFF")
                    self.fail_hu(hid, "uncommitted_at_tail_cutoff")

    def run(self):
        while self.queue:
            self.clock = self.queue[0][0]
            while True:
                while self.queue and self.queue[0][0] == self.clock:
                    _, _, _, _, kind, key = heappop(self.queue)
                    self.process(kind, key)
                if not self.closed:
                    self.admission()
                    self.peak_external = max(self.peak_external, len(self.external))
                if not self.queue or self.queue[0][0] != self.clock:
                    break
            self.dispatch()
            if all(s in ("handed", "exception") for s in self.state.values()):
                break
        return self.finish()

    def finish(self):
        results = []
        by_line = {line: {"orders": 0, "complete": 0, "on_time": 0, "cash_cents": 0} for line in self.lines}
        for oid, order in self.orders.items():
            ids = self.by_order[oid]
            done = [h for h in ids if h in self.delivered]
            complete = len(done) == len(ids) and bool(ids)
            ends = [self.delivered[h] for h in done]
            finished = max(ends) if complete else None
            on_time = complete and finished <= order["due"]
            reason = [self.errors[h] for h in ids if h in self.errors]
            line = order["line"]
            if complete:
                late = max(0, finished - order["due"])
                self.bill("late", oid, min(order["due"], finished), finished, late, line, "ORDER_CLOSE")
            else:
                self.bill("exception", oid, self.clock, self.clock, 1, line, "ORDER_CLOSE")
            row = {"order_id": oid, "line": line, "node": order.get("node"), "due": order["due"],
                   "total_hus": len(ids), "delivered_hus": len(done), "complete_at": finished,
                   "first_handoff": min(ends, default=None), "on_time": bool(on_time),
                   "parts": self.sent_parts[oid], "exception": sorted(set(reason)),
                   "split_policy": order.get("split") or "never",
                   "earned_revenue_cents": order.get("revenue_cents") if complete else None}
            results.append(row)
            self.event("ORDER_CLOSE", **row)
            line_metrics = by_line.setdefault(line, {"orders": 0, "complete": 0, "on_time": 0, "cash_cents": 0})
            line_metrics["orders"] += 1
            line_metrics["complete"] += int(complete)
            line_metrics["on_time"] += int(on_time)
        costs = Counter()
        for row in self.costs:
            costs[row["category"]] += row["amount_cents"]
            by_line[row["line"]]["cash_cents"] += row["amount_cents"]
        cycles = Counter()
        for row in self.cycle_ms:
            cycles[row["at"]] += row["ms"]
        p50, p95, largest = percentiles(cycles.values())
        # A failed trial does not stop the physical-ready clock. End it at the first
        # successful load start or at the explicit exception time for an unshipped HU.
        waits = [self.successful_load_start.get(h, self.failed_at.get(h, self.clock)) - start
                 for h, start in self.released.items()]
        failed_ready_wait = sum(self.failed_at[h] - start for h, start in self.released.items()
                                if h not in self.successful_load_start and h in self.failed_at)
        known_depart = [self.departed_at.get(h, self.failed_at.get(h, self.clock)) - start
                        for h, start in self.available_since.items()]
        dwell = [self.departed_at.get(h, self.failed_at.get(h, self.clock)) - start
                 for h, start in self.arrivals.items()]
        stage_minutes = sum(self.exited.get(h, self.clock) - start for h, start in self.entered.items())
        departures = [p for p in self.plans if "depart" in p]
        used_kg = sum(self.hus[h]["kg"] for p in departures for h in p["hu_ids"])
        used_volume = sum(self.hus[h]["l"]*self.hus[h]["w"]*self.hus[h]["h"]
                          for p in departures for h in p["hu_ids"])
        vehicle_kg = sum(p["vehicle"]["kg"] for p in departures)
        vehicle_vol = sum(p["vehicle"]["l"]*p["vehicle"]["w"]*p["vehicle"]["h"] for p in departures)
        yards = [(e["start"], e["end"]) for e in self.events
                 if e["kind"] == "RESOURCE_RESERVED" and e["purpose"] == "yard_queue"]
        dx = [d.get("diagnostics") or {} for d in self.decisions]
        stats = self.config["_state"]
        total_done = sum(r["complete_at"] is not None for r in results)
        metrics = {"orders": len(self.orders), "hus": len(self.hus), "delivered_hus": len(self.delivered),
                   "completed_orders": total_done, "partial_orders": sum(0 < r["delivered_hus"] < r["total_hus"] for r in results),
                   "exception_orders": len(results) - total_done, "on_time_orders": sum(r["on_time"] for r in results),
                   "cash_cents": sum(costs.values()), "cost_by_category": dict(sorted(costs.items())),
                   "trips": len(departures), "bookings": len(self.plans), "per_line": by_line,
                   "max_wait_min": max(waits, default=0), "ready_wait_hu_min": sum(waits),
                   "ready_metric_hus": len(waits), "never_ready_hus": len(self.hus) - len(waits),
                   "unshipped_ready_wait_hu_min": failed_ready_wait,
                   "known_to_depart_hu_min": sum(known_depart), "max_known_to_depart_min": max(known_depart, default=0),
                   "arrival_dwell_hu_min": sum(dwell), "stage_slot_min": stage_minutes,
                   "peak_staging": self.peak_staged, "peak_yard": event_peak(yards), "peak_external": self.peak_external,
                   "max_arrival_dwell_min": max(dwell, default=0),
                   "truck_wait_min": sum(c["end"]-c["start"] for c in self.costs if c["category"] == "origin_wait"),
                   "node_queue_min": sum(c["end"]-c["start"] for c in self.costs if c["category"] == "node_wait"),
                   "max_vehicle_wait_min": max((c["end"]-c["start"] for c in self.costs if c["category"]=="origin_wait"), default=0),
                   "volume_utilization": used_volume/vehicle_vol if vehicle_vol else 0.0,
                   "weight_utilization": used_kg/vehicle_kg if vehicle_kg else 0.0,
                   "cycle_ms_p50": p50, "cycle_ms_p95": p95, "cycle_ms_max": largest,
                   "decision_cycles": len(cycles), "decision_calls": len(self.decisions),
                   "packing_calls": sum(d.get("pack_calls", 0) for d in dx),
                   "feedback_calls": sum(d.get("feedback_calls", len(d.get("feedback", []) or [])) for d in dx),
                   "timeout_count": sum(d.get("timeout_count", 0) for d in dx),
                   "cache_hits": sum(d.get("cache_hits", 0) for d in dx),
                   "candidate_count": sum(d.get("candidate_count", 0) for d in dx),
                   "clock_end": self.clock, "model": "SIMULATION_ONLY"}
        for k in ("feedback_calls", "timeout_count", "cache_hits"):
            if isinstance(stats.get(k), int):
                metrics[k] = stats[k]
        metrics["packing_calls"] = stats.get("pack_calls", metrics["packing_calls"])
        return {"events": self.events, "allocations": self.allocations, "decisions": self.decisions,
                "plans": self.plans, "costs": self.costs, "metrics": metrics, "order_results": results,
                "cycles": [{"at": at, "ms": ms} for at, ms in sorted(cycles.items())],
                "rules": self.settings}


def simulate(world, method, config=None):
    """Evaluate one method on one immutable external trace in an independent in-memory world."""
    return Execution(world, method, config).run()

