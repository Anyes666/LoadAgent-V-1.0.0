"""Fixed-rule execution for two committed trips sharing a B2 position."""

from math import ceil

from .admission import require, seconds
from .dual_admission import CORRIDOR, HUB
from .engine import FixtureEngine, apply, checksum, conservation, initial_view

STAGE = "P1-B"
SCHEMA = "warehouse-execution-p1-b-v1"


def record(kind, data, pid=None, task=None, source="WAREHOUSE_EXECUTION"):
    return {"kind": kind, "data": data, "piece_id": pid, "task_id": task, "source": source}


def lease(kind, resource, owner, task=None):
    return record(kind, {"resource_id": resource, "owner": owner}, task=task, source="RESOURCE_CALENDAR")


def movement(kind, pid, task, before, origin, after, destination):
    return record(kind, {"from_state": before, "from_position": origin,
                         "to_state": after, "to_position": destination}, pid, task)


class DualDockEngine(FixtureEngine):
    stage = STAGE

    def __init__(self, scenario, design, slots, paths, admission):
        self.scenario, self.design, self.slots, self.paths = scenario, design, slots, paths
        self.loader = admission
        self.eq = scenario["equipment"]
        self.pieces = {piece["id"]: piece for piece in scenario["pieces"]}
        self.vehicles = {vehicle["id"]: vehicle for vehicle in scenario["vehicles"]}
        self.manifests = {vid: [p["id"] for p in scenario["pieces"] if p["vehicle"] == vid]
                          for vid in self.vehicles}
        self.shift_end = seconds(scenario["horizon_at"])

    def new_state(self):
        state = {"now": seconds(self.scenario["start_at"]), "queue": [], "next_sequence": 0,
                 "step": 0, "status": "RUNNING", "reason": None, "view": initial_view()}
        for pid, piece in self.pieces.items():
            self.confirm(state, seconds(piece["arrival_at"]), 1,
                         record("ARRIVAL_RECORDED", {"manual": piece.get("manual", False),
                                                     "source_event_id": f"FIXTURE-ARRIVAL:{pid}"},
                                pid, source="INPUT_RECEIPT"))
        for vid, vehicle in self.vehicles.items():
            self.confirm(state, seconds(vehicle["arrival_at"]), 1,
                         record("VEHICLE_ARRIVED", {"vehicle_id": vid}, source="VEHICLE_FEEDBACK"))
        return state

    def confirm(self, state, at, phase, *events):
        self.push(state, at, phase, "CONFIRM", list(events))

    def route_for(self, pid):
        return self.loader["loaders"][self.vehicles[self.pieces[pid]["vehicle"]]["dock"]]

    def feeder_offsets(self, pid):
        bay, lift = self.bay_travel(pid), self.lift(pid)
        b2 = self.travel("b2", "feeder")
        pickup = bay + lift + self.eq["pick_seconds"]
        drop = pickup + lift + bay + b2 + self.eq["handoff_seconds"]
        return pickup, drop, drop + b2

    def loader_offsets(self, pid):
        route = self.route_for(pid)
        speed = self.eq["loader_mps"]
        distance = route["handoff_path_m"] + route["pickup_path_m"]
        pickup = ceil(distance / speed) + self.eq["pick_seconds"]
        handoff = pickup + ceil(distance / speed) + self.eq["handoff_seconds"]
        piece = self.pieces[pid]
        final_center = 42.5 + piece["placement_m"][0] + piece["size_m"][0] / 2
        transfer_distance = final_center - route["handoff_cargo_xz"][0]
        transfer_distance += abs(route["vehicle_floor_y"] - route["handoff_contact_y"])
        return pickup, handoff, handoff + ceil(transfer_distance / speed) + self.eq["place_seconds"]

    def ready_to_commit(self, view):
        return (not view.get("trips") and
                all(view["vehicles"].get(vid, {}).get("status") == "ARRIVED" for vid in self.vehicles) and
                all(view["pieces"].get(pid, {}).get("physical") == "STORED" for pid in self.pieces) and
                "FL-01" not in view["leases"])

    def commit(self, state):
        now, view = state["now"], state["view"]
        serial_finish = now + sum(self.feeder_offsets(pid)[-1] + self.loader_offsets(pid)[-1]
                                  for pids in self.manifests.values() for pid in pids)
        serial_finish += self.eq["departure_check_seconds"]
        if any(serial_finish > seconds(vehicle["cutoff_at"]) for vehicle in self.vehicles.values()):
            state.update(status="BLOCKED", reason="NO_TIME_FOR_BOTH_COMPLETE_TRIPS")
            return []
        events = []
        for vid, pids in self.manifests.items():
            vehicle = self.vehicles[vid]
            plan = {"trip_id": "TRIP:" + vid, "vehicle_id": vid, "dock": vehicle["dock"], "piece_ids": pids,
                    "orders": sorted({self.pieces[pid]["order"] for pid in pids}),
                    "placements": {pid: self.pieces[pid]["placement_m"] for pid in pids},
                    "estimated_departure_upper_bound": serial_finish,
                    "cutoff_at": seconds(vehicle["cutoff_at"]), "projection_revision": state["step"]}
            plan["projection_id"] = checksum(plan)
            dock = f"DOCK:{vehicle['dock']}"
            require(dock not in view["leases"], "DOCK_NOT_AVAILABLE")
            events.extend((lease("RESOURCE_ACQUIRED", dock, vid), record("TRIP_COMMITTED", plan, source="DISPATCH_COMMIT")))
        return events

    def start_putaway(self, state, pid):
        now = state["now"]
        task, slot = f"PUTAWAY:{pid}", self.pieces[pid]["slot"]
        receiving, bay, lift = self.travel("receiving", "feeder"), self.bay_travel(pid), self.lift(pid)
        pickup = now + self.eq["unload_seconds"] + receiving + self.eq["pick_seconds"]
        drop = pickup + receiving + bay + lift + self.eq["handoff_seconds"]
        end = drop + lift + bay
        self.confirm(state, pickup, 0, movement("PUTAWAY_PICKED", pid, task, "RECEIVING", "RECEIVING", "MOVING", "FL-01"),
                     lease("RESOURCE_RELEASED", "RECEIVING", pid, task))
        self.confirm(state, drop, 1, movement("PUTAWAY_PLACED", pid, task, "MOVING", "FL-01", "STORED", slot))
        self.confirm(state, end, 0, *self.finish(pid, task, "FL-01", (CORRIDOR, HUB)))
        return [lease("RESOURCE_ACQUIRED", "RECEIVING", pid, task), lease("RESOURCE_ACQUIRED", "SLOT:" + slot, pid, task),
                record("HANDOFF_WAITING", {}, pid, task), record("RECEIVED", {}, pid, task),
                self.started(pid, task, "FL-01", "PUTAWAY", end, ["receiving", self.slots[slot]["bay"]])]

    def start_feed(self, state, pid):
        now = state["now"]
        task, slot = f"FEED:{pid}", self.pieces[pid]["slot"]
        pickup, drop, end = (now + offset for offset in self.feeder_offsets(pid))
        estimated_pickup = end + self.loader_offsets(pid)[0]
        self.confirm(state, pickup, 0, movement("OUTBOUND_PICKED", pid, task, "STORED", slot, "MOVING", "FL-01"),
                     lease("RESOURCE_RELEASED", "SLOT:" + slot, pid, task), record("B2_IN_TRANSIT", {}, pid, task))
        self.confirm(state, drop, 1, movement("B2_DROPPED", pid, task, "MOVING", "FL-01", "IN_B2", "B2"),
                     record("B2_OCCUPIED", {}, pid, task))
        self.confirm(state, end, 0, *self.finish(pid, task, "FL-01", (CORRIDOR, HUB)))
        return [lease("RESOURCE_ACQUIRED", "B2", pid, task),
                record("B2_RESERVED", {"reservation_id": "B2:" + pid, "planned_start": now,
                                       "expected_arrival_at": drop, "planned_end": estimated_pickup}, pid, task),
                self.started(pid, task, "FL-01", "FEED", end, [self.slots[slot]["bay"], "b2"])]

    def start_load(self, state, pid):
        now = state["now"]
        route = self.route_for(pid)
        device, safe = route["device"], route["safe_wait_id"]
        vid, task = self.pieces[pid]["vehicle"], f"LOAD:{pid}"
        pickup, handoff, placed = (now + offset for offset in self.loader_offsets(pid))
        transfer = f"DOCK-{route['dock']}:TRANSFER"
        self.confirm(state, pickup, 0, movement("B2_PICKED", pid, task, "IN_B2", "B2", "MOVING", device),
                     record("B2_RELEASED", {}, pid, task), lease("RESOURCE_RELEASED", "B2", pid, task))
        self.confirm(state, handoff, 0,
                     movement("DOCK_TRANSFER_RECEIVED", pid, task, "MOVING", device, "MOVING", transfer),
                     lease("RESOURCE_RELEASED", CORRIDOR, task, task))
        self.confirm(state, placed, 0, movement("CARGO_PLACED", pid, task, "MOVING", transfer, "ON_VEHICLE", vid),
                     *self.finish(pid, task, device, (safe,)))
        if pid == self.scenario["delay"]["piece"]:
            pose = self.loader["delay_pose_xz"]
            stop = pickup + ceil((route["pickup_base_xz"][0] - pose[0]) / self.eq["loader_mps"])
            self.push(state, stop, 1, "DELAY", pid)
        if pid == self.manifests[vid][-1]:
            depart = placed + self.eq["departure_check_seconds"]
            self.push(state, depart, 0, "DEPART", vid)
        return [self.started(pid, task, device, "LOAD", placed, [device + "/empty-approach",
                                                                device + "/loaded-reverse", transfer],
                             planned_corridor_exit=handoff)]

    def started(self, pid, task, device, operation, end, route, **extra):
        return record("TASK_STARTED", {"device": device, "operation": operation, "planned_end": end,
                                       "route": route, **extra}, pid, task)

    def finish(self, pid, task, device, resources):
        return [record("TASK_COMPLETED", {"device": device}, pid, task),
                *(lease("RESOURCE_RELEASED", resource, task, task) for resource in (*resources, device))]

    def delay(self, state, pid):
        task = "LOAD:" + pid
        current = state["view"]["tasks"][task]
        delay_seconds = self.scenario["delay"]["seconds"]
        for entry in state["queue"]:
            if entry[3] == "CONFIRM" and any(event["task_id"] == task for event in entry[4]):
                entry[0] += delay_seconds
            elif entry[3:] == ["DEPART", self.pieces[pid]["vehicle"]]:
                entry[0] += delay_seconds
        data = {"conflict_group": CORRIDOR, "device": current["device"], "seconds": delay_seconds,
                "loaded_stop_xz": self.loader["delay_pose_xz"],
                "original_corridor_exit": current["planned_corridor_exit"],
                "revised_corridor_exit": current["planned_corridor_exit"] + delay_seconds}
        self.confirm(state, state["now"] + delay_seconds, 1, record("DEVICE_DELAY_ENDED", data, pid, task))
        return [record("DEVICE_DELAY_STARTED", data, pid, task, "FIXTURE_DISTURBANCE")]

    def depart(self, state, vid):
        now, view = state["now"], state["view"]
        pids = self.manifests[vid]
        cutoff = seconds(self.vehicles[vid]["cutoff_at"])
        if now > cutoff:
            state.update(status="BLOCKED", reason=f"VEHICLE_CUTOFF:{vid}")
            return []
        require(all(view["pieces"][pid]["physical"] == "ON_VEHICLE" and
                    view["pieces"][pid]["vehicle_id"] == vid for pid in pids), "INCOMPLETE_TRIP")
        dock = f"DOCK:{self.vehicles[vid]['dock']}"
        return [*(movement("PIECE_DEPARTED", pid, f"DEPART:{vid}", "ON_VEHICLE", vid, "DEPARTED", vid) for pid in pids),
                record("VEHICLE_DEPARTED", {"vehicle_id": vid, "cutoff_at": cutoff}, source="VEHICLE_FEEDBACK"),
                lease("RESOURCE_RELEASED", dock, vid)]

    def requests(self, view):
        for vid, trip in view.get("trips", {}).items():
            for index, pid in enumerate(trip["piece_ids"]):
                physical = view["pieces"][pid]["physical"]
                if physical in {"ON_VEHICLE", "DEPARTED"}:
                    continue
                if physical == "STORED":
                    yield index, trip["cutoff_at"], pid, "FEED", "FL-01", HUB, ("B2",)
                if physical == "IN_B2":
                    route = self.route_for(pid)
                    yield index, trip["cutoff_at"], pid, "LOAD", route["device"], route["safe_wait_id"], ()
                break
        if not view.get("trips"):
            pending = sorted((pid for pid, piece in view["pieces"].items() if piece["external"] == "EXTERNAL_PENDING"),
                             key=lambda pid: (seconds(self.pieces[pid]["arrival_at"]), pid))
            if pending:
                pid = pending[0]
                yield 0, self.shift_end, pid, "PUTAWAY", "FL-01", HUB, ("RECEIVING", "SLOT:" + self.pieces[pid]["slot"])

    def task_key(self, operation, pid, view):
        return f"{operation}:{pid}"

    def completion_leases(self, view):
        return {}

    def scheduled_events(self, state, action, payload):
        if action == "CONFIRM":
            return payload
        if action == "DELAY":
            return self.delay(state, payload)
        require(action == "DEPART", "UNKNOWN_DUAL_ACTION")
        return self.depart(state, payload)

    def dispatch(self, state, emit):
        now, view = state["now"], state["view"]
        def priority(request):
            index, cutoff, pid, operation, *_ = request
            requested = view.get("b2_requests", {}).get(pid, {}).get("at", now)
            return index, cutoff, requested, f"{operation}:{pid}"

        requests=sorted(self.requests(view), key=priority)
        for index, cutoff, pid, operation, _, _, _ in requests:
            if operation=="FEED" and pid not in view.get("b2_requests",{}):
                emit(record("B2_REQUESTED", {"vehicle_id": self.pieces[pid]["vehicle"], "load_index": index,
                                             "cutoff_at": cutoff}, pid, f"FEED:{pid}", "RESOURCE_CALENDAR"))

        for _, _, pid, operation, device, safe, extra in requests:
            task = self.task_key(operation, pid, view)
            common = (device, CORRIDOR, safe)
            blocking = {resource: view["leases"][resource] for resource in (*extra, *common)
                        if resource in view["leases"]}
            existing = view.get("waits", {}).get(task)
            # A busy device cannot start a second task or report waiting at its parking pose.
            if device in blocking:
                continue
            if blocking:
                delay_of_holder = view["tasks"].get(blocking.get(CORRIDOR), {}).get("delay", {})
                data = {"blocking": blocking, "device": device, "safe_wait_id": safe,
                        "safe_wait_xz": list(self.loader["safe_wait_points"][safe])}
                if delay_of_holder:
                    data["holder_revised_corridor_exit"] = delay_of_holder["revised_corridor_exit"]
                if existing is None or any(existing.get(key) != value for key, value in data.items()):
                    kind = "SAFE_WAIT_UPDATED" if existing else "SAFE_WAIT_STARTED"
                    emit(record(kind, data, pid, task, "RESOURCE_CALENDAR"))
                continue
            if existing:
                emit(record("SAFE_WAIT_CLEARED", {"safe_wait_id": safe, "seconds": now - existing["started_at"]},
                            pid, task, "RESOURCE_CALENDAR"))
            start = {"PUTAWAY": self.start_putaway, "FEED": self.start_feed, "LOAD": self.start_load}[operation]
            for resource in common:
                emit(lease("RESOURCE_ACQUIRED", resource, task, task))
            for event in start(state, pid):
                emit(event)

    def step(self, state):
        view, now = state["view"], state["now"]
        emitted = []
        phase = 3

        def emit(event):
            pid = event["piece_id"]
            row = {**event, "at": now, "phase": phase, "order_id": self.pieces[pid]["order"] if pid else None}
            apply(view, row)
            emitted.append(row)

        queue = state["queue"]
        queue.sort()
        if queue and queue[0][0] == now:
            _, phase, _, action, payload = queue.pop(0)
            for event in self.scheduled_events(state, action, payload):
                emit(event)
            if all(view["vehicles"].get(vid, {}).get("status") == "DEPARTED" for vid in self.vehicles):
                require(view["leases"] == self.completion_leases(view) and not view.get("waits") and not queue,
                        "OPEN_WORK_AT_SHIFT_END")
                state["status"] = "COMPLETE"
        elif now >= self.shift_end:
            state.update(status="BLOCKED", reason="LOGICAL_HORIZON")
        elif self.ready_to_commit(view):
            for event in self.commit(state):
                emit(event)
        else:
            self.dispatch(state, emit)
            if not emitted:
                if queue:
                    state["now"] = min(self.shift_end, queue[0][0])
                else:
                    state.update(status="BLOCKED", reason="NO_RELEASING_TASK_OR_FUTURE_INPUT")
        conservation(view)
        return emitted
