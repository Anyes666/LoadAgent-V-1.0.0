"""Independently replay self-operated dispatch and reconstruct its load plans."""

from collections import defaultdict
from typing import NamedTuple

from experiments.linyi_continuous.loading import plan


class _Ticket(NamedTuple):
    template: dict
    ready: int
    call: int
    exit: int
    trip: int
    scan: int


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _integer(value, field, minimum=None):
    _check(type(value) is int and (minimum is None or value >= minimum),
           f"{field} must be an integer in range")
    return value


def _tickets(data, arm, result, clock):
    stream, templates, rules = data["stream"], data["templates"], data["rules"]
    events = result["events"]
    _check(len(stream) == len(events), "ticket count differs from stream")
    window = _integer(rules["window"], "window", 1)
    delay = _integer(rules["delay"], "delay", 0)
    tickets, pending = [], []
    previous_arrival = 0
    for i, ((arrival, base), row) in enumerate(zip(stream, events, strict=True)):
        _integer(arrival, "order arrival", previous_arrival)
        _check(arrival < data["horizon"], "order outside observation window")
        previous_arrival = arrival
        _integer(base, "template index", 0)
        template, workload = templates[base], arm["plans"][base]
        jobs = workload["jobs"]
        _check(len(jobs) >= 3 and len(row) == len(jobs) + 5, "ticket event shape")
        _check(jobs[1]["op"] == "SCAN" and jobs[1]["seconds"] == 8
               and jobs[-1]["op"] == "HANDOFF", "ticket clock recipe")
        ready, call, exit_s, trip, slot, *starts = row
        _check(all(type(t) is int for t in row), "ticket event must use integers")
        _check(trip >= -1 and arrival <= ready <= call <= exit_s, "ticket event chronology")
        bulk = workload["bulk"]
        if trip >= 0:
            _check(arm["full"] and bulk and slot == starts[-1] == -1,
                   "ineligible self-operated ticket or unexpected handoff")
        ends, last = [], arrival
        for job, start in zip(jobs if trip == -1 else jobs[:-1],
                              starts if trip == -1 else starts[:-1], strict=True):
            _check(start >= last, "ticket operations overlap or precede arrival")
            last = start + _integer(job["seconds"], "job seconds", 1)
            _check(start in clock and last in clock, "ticket operation missing from clock")
            ends.append(last)
        scan = starts[1] + 8
        _check(ready == ends[len(jobs) - 2], "ready differs from preparation finish")
        if trip == -1:
            _check(call == starts[-1] and slot == (last // window + 1) * window
                   and exit_s == slot + delay, "purchase handoff or departure mismatch")
            _check(slot in clock, "purchase wave missing from clock")
        _check(arrival in clock and exit_s in clock, "ticket arrival or exit missing from clock")
        tickets.append(_Ticket(template, ready, call, exit_s, trip, scan))
        if bulk and arm["full"]:
            _check(template["stop"] is not None, "bulk ticket has no destination")
            pending.append((ready, i))
    return tickets, sorted(pending)


def _checked_trip(trip, j, ids, now, token, load, tickets, truck, rules, clock):
    expected = dict(call=now, token=token,
                    arrival=now + _integer(truck["response_s"], "vehicle response", 0),
                    load=load["load_s"], mass=load["mass_g"], cube=load["volume_mm3"],
                    area=load["area_mm2"], cycles=load["cycles"])
    _check(all(type(trip[k]) is int and trip[k] == expected[k] for k in expected),
           "self-operated trip summary differs from dispatch or load plan")
    _check(type(trip["ids"]) is list and all(type(i) is int for i in trip["ids"])
           and trip["ids"] == ids, "self-operated trip differs from complete queue prefix")
    gate, dock, exit_s = (_integer(trip[k], f"trip {k}", 0) for k in ("gate", "dock", "exit"))
    gate_end = gate + _integer(rules["gate"], "gate seconds", 1)
    _check(gate >= trip["arrival"] and dock >= gate_end
           and exit_s == dock + _integer(rules["dock"], "dock seconds", 1) + load["load_s"],
           "self-operated trip gate, dock or exit mismatch")
    times = (now, trip["arrival"], gate, gate_end, dock, exit_s)
    _check(all(t in clock for t in times), "self-operated trip missing from clock")
    _check(all((tickets[i].trip, tickets[i].call, tickets[i].exit) == (j, now, exit_s) for i in ids),
           "self-operated ticket disagrees with its trip")
    return exit_s


def _replay(data, arm, result, clock, tickets, pending, last):
    trucks, truck, rules = result["trips"], data["truck"], data["rules"]
    duration = _integer(rules["decision"], "decision seconds", 1)
    age = _integer(rules["age"], "fallback age", 0)
    target = _integer(rules["target"], "margin target", 0)
    cost = _integer(truck["cost_fen"], "vehicle fee", 0)
    quantity = _integer(truck["quantity"], "vehicle quantity", 0) if arm["full"] else 0
    turn = _integer(truck["turn_s"], "vehicle turnaround", 0)
    free_at = [0] * quantity
    queues = defaultdict(list)
    refused = dict(no_token=0, geometry=0, below_target=0)
    audited = []
    cursor = 0
    for now in range(duration, last + 1, duration):
        while cursor < len(pending) and pending[cursor][0] <= now:
            _, i = pending[cursor]
            queues[tickets[i].template["stop"]].append(i)
            cursor += 1
        if not queues and cursor == len(pending):
            break
        for queue in queues.values():
            queue.sort()
        for stop in sorted(queues, key=lambda stop: queues[stop][0]):
            _check(now in clock, "active dispatch decision missing from clock")
            queue = queues[stop]
            token = next((k for k, t in enumerate(free_at) if t <= now), None)
            if token is None:
                refused["no_token"] += 1
                continue
            load = plan([dict(tickets[i].template, id=str(i)) for i in queue], truck)
            if load is None:
                refused["geometry"] += 1
                continue
            ids = queue[:load["count"]]
            net = sum(_integer(tickets[i].template["netFreightFen"], "net freight") for i in ids)
            if net - cost < target:
                refused["below_target"] += 1
                continue
            gross = sum(_integer(tickets[i].template["freightFen"], "total freight") for i in ids)
            j = len(audited)
            _check(j < len(trucks), "expected self-operated trip is missing")
            trip = trucks[j]
            exit_s = _checked_trip(trip, j, ids, now, token, load, tickets, truck, rules, clock)
            free_at[token] = exit_s + turn
            del queue[:len(ids)]
            audited.append(dict(trip, load_plan=load, token_free_s=free_at[token],
                                vehicle_cost_fen=cost, net_margin_fen=net - cost,
                                gross_margin_fen=gross - cost,
                                scan_to_exit_s=[exit_s - tickets[i].scan for i in ids]))
        for stop, queue in list(queues.items()):
            retained = []
            for i in queue:
                ticket = tickets[i]
                if now - ticket.ready >= age:
                    _check(ticket.trip == -1 and ticket.call >= now, "bulk handoff before fallback release")
                else:
                    retained.append(i)
            if retained:
                queues[stop] = retained
            else:
                del queues[stop]
    _check(cursor == len(pending) and not queues, "bulk ticket disposed before first valid decision")
    _check(len(audited) == len(trucks), "unexpected self-operated trip")
    return audited, refused


def _summary(values):
    return dict(count=len(values), sum=sum(values),
                min=min(values, default=None), max=max(values, default=None))


def _aggregate(data, trips, refused, deadline):
    rules, truck = data["rules"], data["truck"]
    target = rules["target"]
    net = [t["net_margin_fen"] for t in trips]
    gross = [t["gross_margin_fen"] for t in trips]
    elapsed = [s for t in trips for s in t["scan_to_exit_s"]]
    on_time = sum(s <= deadline for s in elapsed)
    net_below = sum(v < target for v in net)
    gross_below = sum(v < target for v in gross)
    utilization = {k: _summary([]) for k in ("payload_bp", "volume_bp", "floor_bp")}
    if trips:
        length, width, _ = truck["mm"]
        for key, field, capacity in [
            ("payload_bp", "mass", truck["payload_g"]),
            ("volume_bp", "cube", truck["limit_mm3"]),
            ("floor_bp", "area", length * width),
        ]:
            utilization[key] = _summary([t[field] * 10000 // capacity for t in trips])
    public = dict(self_trips=len(trips), self_tickets=len(elapsed), refused_decisions=refused,
                  net_margin_fen=dict(_summary(net), below_target=net_below),
                  gross_margin_fen=dict(_summary(gross), below_target=gross_below),
                  load_utilization=utilization,
                  timeliness=dict(on_time=on_time, late=len(elapsed) - on_time,
                                  scan_to_exit_s=_summary(elapsed)))
    return public, dict(trips=trips, net_below_target=net_below, gross_below_target=gross_below)


def audit(data, arm, result, clock):
    """Validate calibrated dispatch, returning anonymous aggregates and private trip details."""
    try:
        _check(all(type(t) is int and t >= 0 for t in clock)
               and all(a < b for a, b in zip(clock, clock[1:])), "clock must be increasing integer seconds")
        instants = set(clock)
        tickets, pending = _tickets(data, arm, result, instants)
        last = _integer(result["last"], "last exit", 0)
        deadline = _integer(data["rules"]["deadline"], "deadline seconds", 0)
        _check(last == max((t.exit for t in tickets), default=0), "last differs from latest ticket exit")
        trips, refused = _replay(data, arm, result, instants, tickets, pending, last)
        own = sum(t.trip >= 0 for t in tickets)
        external = len(tickets) - own
        for key, expected in dict(own=own, external=external, delivered=external,
                                  onTime=sum(t.exit - t.scan <= deadline for t in tickets)).items():
            if key in result:
                _check(_integer(result[key], key, 0) == expected, "arm summary differs from tickets")
        return _aggregate(data, trips, refused, deadline)
    except (KeyError, TypeError, IndexError) as e:
        raise ValueError("invalid dispatch audit input") from e
