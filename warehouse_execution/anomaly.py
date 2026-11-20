"""P1-C fixed-rule exception scenario on the verified dual-dock execution engine."""

from math import isfinite

from .admission import require, seconds, validate_fixture
from .dual import DualDockEngine, lease, movement, record
from .dual_admission import CORRIDOR, HUB, preflight_dual
from .engine import checksum

SCHEMA = "warehouse-execution-p1-c-v1"


def preflight_anomalies(scenario, p0):
    c = scenario["anomalies"]
    extras = [c["quarantine"], c["incomplete_present"], c["overweight"]]
    freight = scenario["pieces"]
    require(len({p["id"] for p in freight + extras}) == len(freight) + 3 and
            len({p["slot"] for p in freight + extras}) == len(freight) + 3 and
            len({p["order"] for p in extras}) == 3 and
            not set(p["order"] for p in extras) & set(p["order"] for p in freight),
            "ANOMALY_FIXTURE_DUPLICATE")
    require(c["missing_piece_id"] not in {p["id"] for p in freight + extras} and c["missing_piece_id"],
            "MISSING_PIECE_ID_NOT_DISTINCT")
    valid = {p["id"] for p in freight}
    require({c["cancel_piece"], c["late_pickup_piece"], scenario["delay"]["piece"]} <= valid
            and len({c["cancel_piece"], c["late_pickup_piece"], scenario["delay"]["piece"]}) == 3
            and type(c["late_pickup_seconds"]) is int and c["late_pickup_seconds"] > 0,
            "INVALID_DISTURBANCE_FIXTURE")
    validate_fixture({**scenario, "vehicle": scenario["vehicles"][0], "pieces": extras[:2]},
                     p0, scenario["vehicles"][0]["dock"])
    slots, loader = preflight_dual(scenario, p0, additional_pieces=extras[:2])
    carrier = p0[0]["layout"]["carrier"]["tare_kg"]
    limit = min(p0[0]["equipment"]["modeled_payload_kg"], scenario["equipment"]["loader_max_gross_kg"],
                slots[c["overweight"]["slot"]]["max_gross_kg"])
    require(isfinite(c["overweight"]["kg"]) and c["overweight"]["kg"] + carrier > limit,
            "OVERWEIGHT_CONTROL_NOT_OVERWEIGHT")
    require(any(p["kg"] == 180 for p in freight) and limit == 200 and carrier == 20,
            "PAYLOAD_BOUNDARY_MISSING")
    start, end = seconds(scenario["start_at"]), seconds(scenario["horizon_at"])
    require(start <= seconds(c["overweight"]["arrival_at"]) < end, "OVERWEIGHT_OUTSIDE_SHIFT")
    loader["exception_routes"] = {
        "cancel": {"piece": c["cancel_piece"], "via": HUB, "destination": "original reserved rack slot",
                   "basis": "Reverse the admitted loaded rack approach after reaching its verified hub."},
        "quarantine": {"piece": c["quarantine"]["id"], "destination": c["quarantine"]["slot"],
                       "basis": "Hold the confirmed occupied rack position under quarantine."},
        "payload": {"carrier_kg": carrier, "gross_limit_kg": limit},
    }
    return slots, loader


class AnomalyEngine(DualDockEngine):
    stage = "P1-C"

    def __init__(self, scenario, design, slots, paths, admission):
        super().__init__(scenario, design, slots, paths, admission)
        self.controls = scenario["anomalies"]
        for name in ("quarantine", "incomplete_present", "overweight"):
            piece = self.controls[name]
            self.pieces[piece["id"]] = piece

    def new_state(self):
        state = super().new_state()
        for entry in state["queue"]:
            event = entry[4][0]
            if event["kind"] != "ARRIVAL_RECORDED":
                continue
            pid, data = event["piece_id"], event["data"]
            entry[3] = "C_INPUT"
            entry[4] = {"piece_id": pid, "source_event_id": data["source_event_id"],
                        "occurred_at": entry[0], "net_kg": self.pieces[pid]["kg"]}
        pid = self.scenario["pieces"][0]["id"]
        original = next(entry[4] for entry in state["queue"] if entry[3] == "C_INPUT" and entry[4]["piece_id"] == pid)
        at = original["occurred_at"]
        self.push(state, at + 1, 1, "C_INPUT", original.copy())
        self.push(state, at + 2, 1, "C_INPUT", {**original, "net_kg": original["net_kg"] + 1})
        self.push(state, at + 3, 1, "C_INPUT", {**original, "source_event_id": "C-LATE-FEEDBACK"})
        return state

    def input_events(self, state, input_record):
        view, now = state["view"], state["now"]
        pid, key = input_record["piece_id"], input_record["source_event_id"]
        digest = checksum(input_record)
        data = {"source_event_id": key, "input_sha256": digest, "occurred_at": input_record["occurred_at"]}
        previous = view.get("source_inputs", {}).get(key)
        if previous is not None:
            kind = "INPUT_DUPLICATE" if previous == digest else "INPUT_CONFLICT"
            return [record(kind, data, pid, source="INPUT_RECEIPT")]
        if input_record["occurred_at"] < now:
            return [record("INPUT_LATE", data, pid, source="INPUT_RECEIPT")]
        payload = self.loader["exception_routes"]["payload"]
        gross = input_record["net_kg"] + payload["carrier_kg"]
        limit = min(payload["gross_limit_kg"], self.slots[self.pieces[pid]["slot"]]["max_gross_kg"])
        manual = gross > limit
        events = [record("ARRIVAL_RECORDED", {**data, "manual": manual}, pid, source="INPUT_RECEIPT")]
        if manual:
            events.append(record("INTAKE_HELD", {"reason":"GROSS_PAYLOAD_EXCEEDED",
                                                 "gross_kg":gross, "limit_kg":limit}, pid))
        elif (holder := view["leases"].get("RECEIVING")) is not None:
            events.append(record("RECEIVING_WAIT", {"holder": holder}, pid, source="RESOURCE_CALENDAR"))
        return events

    def scheduled_events(self, state, action, payload):
        if action == "C_INPUT":
            return self.input_events(state, payload)
        return super().scheduled_events(state, action, payload)

    def ready_to_commit(self, view):
        complete = [pid for manifest in self.manifests.values() for pid in manifest]
        quarantine = view["pieces"].get(self.controls["quarantine"]["id"], {})
        incomplete = view["pieces"].get(self.controls["incomplete_present"]["id"], {})
        return (not view.get("trips") and "FL-01" not in view["leases"] and
                quarantine.get("physical") == "ISOLATED" and incomplete.get("physical") == "STORED" and
                all(view["pieces"].get(pid, {}).get("physical") == "STORED" for pid in complete) and
                all(view["vehicles"].get(vid, {}).get("status") == "ARRIVED" for vid in self.vehicles))

    def commit(self, state):
        events = super().commit(state)
        if not events:
            return events
        pid = self.controls["incomplete_present"]["id"]
        return [record("ORDER_INCOMPLETE", {"missing_piece_ids": [self.controls["missing_piece_id"]],
                                             "reason":"PHYSICAL_PIECE_NOT_ARRIVED"}, pid), *events]

    def start_putaway(self, state, pid):
        events = super().start_putaway(state, pid)
        if pid == self.controls["quarantine"]["id"]:
            for _, _, _, kind, batch in state["queue"]:
                if kind == "CONFIRM" and any(e["kind"] == "PUTAWAY_PLACED" and e["piece_id"] == pid for e in batch):
                    batch.append(record("STORAGE_QUARANTINED", {"position":self.pieces[pid]["slot"],
                                        "reason":"DAMAGE_CONFIRMED"}, pid, f"PUTAWAY:{pid}"))
                    break
        return events

    def completion_leases(self, view):
        return {"SLOT:" + self.pieces[pid]["slot"]: pid
                for pid in (self.controls["quarantine"]["id"], self.controls["incomplete_present"]["id"])
                if view["pieces"][pid]["physical"] in {"STORED", "ISOLATED"}}

    def task_key(self, operation, pid, view):
        if operation == "FEED" and pid == self.controls["cancel_piece"] and pid not in view["b2"]:
            return f"FEED-ABORT:{pid}"
        return super().task_key(operation, pid, view)

    def start_feed(self, state, pid):
        task = self.task_key("FEED", pid, state["view"])
        if not task.startswith("FEED-ABORT:"):
            return super().start_feed(state, pid)
        now, slot = state["now"], self.pieces[pid]["slot"]
        lift, bay = self.lift(pid), self.bay_travel(pid)
        pickup_offset, drop_offset, _ = self.feeder_offsets(pid)
        pickup = now + pickup_offset
        hub = pickup + lift + bay
        put_back = hub + bay + lift + self.eq["handoff_seconds"]
        returned = put_back + lift + bay
        details = {"slot": slot, "corridor": CORRIDOR, "via": HUB}
        self.confirm(state, pickup, 0, movement("OUTBOUND_PICKED", pid, task, "STORED", slot, "MOVING", "FL-01"),
                     record("B2_IN_TRANSIT", {}, pid, task))
        self.confirm(state, hub, 1, record("B2_CANCEL_REQUESTED", details, pid, task),
                     record("B2_REDIRECT_CONFIRMED", details, pid, task))
        self.confirm(state, put_back, 1, movement("PUTAWAY_PLACED", pid, task, "MOVING", "FL-01", "STORED", slot))
        self.confirm(state, returned, 0, record("B2_ABORT_CONFIRMED", details, pid, task),
                     record("TASK_ABORTED", details, pid, task),
                     lease("RESOURCE_RELEASED", "B2", pid, task),
                     *(lease("RESOURCE_RELEASED", resource, task, task) for resource in (CORRIDOR, HUB, "FL-01")))
        return [lease("RESOURCE_ACQUIRED", "B2", pid, task),
                record("B2_RESERVED", {"reservation_id":"B2-ABORT:" + pid, "planned_start":now,
                                        "expected_arrival_at":now + drop_offset}, pid, task),
                self.started(pid, task, "FL-01", "FEED_ABORT", returned, [self.slots[slot]["bay"], "b2"])]

    def start_load(self, state, pid):
        events = super().start_load(state, pid)
        if pid != self.controls["late_pickup_piece"]:
            return events
        task = f"LOAD:{pid}"
        original = state["now"] + self.loader_offsets(pid)[0]
        delay = self.controls["late_pickup_seconds"]
        for entry in state["queue"]:
            _, _, _, action, batch = entry
            if (action == "CONFIRM" and any(e["task_id"] == task for e in batch) or
                    action == "DEPART" and pid == self.manifests[batch][-1]):
                entry[0] += delay
        for event in events:
            if event["kind"] == "TASK_STARTED":
                event["data"]["planned_end"] += delay
                event["data"]["planned_corridor_exit"] += delay
        return [*events, record("B2_PICKUP_DELAYED", {"holder":pid, "original_pickup":original,
                                "revised_pickup":original + delay}, pid, task)]

    def dispatch(self, state, emit):
        view = state["view"]
        holder = view["leases"].get("B2")
        if holder is not None:
            for _, _, pid, operation, _, _, _ in self.requests(view):
                if operation == "FEED" and pid != holder and f"B2_CAPACITY_WAIT:{pid}" not in view.get("anomalies", {}):
                    emit(record("B2_CAPACITY_WAIT", {"holder":holder, "status":view["b2"][holder]["status"]},
                                pid, source="RESOURCE_CALENDAR"))
        super().dispatch(state, emit)

