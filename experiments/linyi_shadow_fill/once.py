"""T applies the first guarded advance only. Its R scheduler runs on T's own queue."""
from time import perf_counter_ns

from experiments.linyi_early_dispatch.replay import verify_times
from experiments.linyi_guarded.policy import Guard, states
from experiments.linyi_guarded.review import _Guarded
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_signal.review import _OFFSET, _Slot, _totals
from experiments.linyi_transfer.review import _Transfer


def _continue_r(anchor, state):
    """Keep the active R caches and package the actual decision without a guard query."""
    start = perf_counter_ns()
    base = anchor.decide(state)
    row = {k: base[k] for k in ("slot", "head", "ready", "pending", "budget", "action",
                                "sent", "fallback")}
    if base["sent"]:
        row.update({k: base[k] for k in ("exit", "layout", "stats")})
    row.update(original=base, why="R", details={}, queries=[], unknown=base["meter"].get("unknown", 0))
    row["ns"] = perf_counter_ns() - start
    return row


def simulate(case, scans, days, clock, arm, emit, reference, budget, cap):
    """Run every slot from scratch. Only states sees the audited reference calendar."""
    controller = Guard(arm, case.vehicle, case.kinds, clock, emit, budget, cap)
    traffic = states(case, scans, days, clock, reference)
    events = []
    previous = None
    advanced = False
    while True:
        try:
            index, state, lead = traffic.send(previous)
        except StopIteration:
            return events
        emit("slot_start", index)
        if advanced:
            previous = _continue_r(controller.anchor, state)
        else:
            previous = controller.decide(state, lead)
            advanced = previous["why"] == "ADVANCE"
        emit("event", previous)
        events.append(previous)


def validate(case, scans, days, clock, arm, events, candidates, budget, cap, reference):
    """Replay certificates without planning. Switch only on an independently verified advance."""
    require(arm in ("V1", "C1", "A1", "D1", "U1") and type(cap) is int and 0 <= cap <= 128,
            "arm or cap")
    require(type(days) is int and days > 0 and type(case.count) is int and case.count >= 0, "limits")
    require(all(type(clock.get(k)) is int and clock[k] >= 0 for k in
                ("ready", "due", "step", "response", "gate", "work", "each"))
            and 0 < clock["ready"] <= clock["step"] and clock["due"] > 0, "clock")
    ticks = range(0, days * DAY + clock["due"], clock["step"])
    scans, candidates = list(scans), list(candidates)
    ids = range(1, len(scans) + 1)
    require(len(events) == len(ticks) == len(reference) and len(scans) < _OFFSET
            and case.customers.keys() == case.ledger.keys() == set(ids)
            and all(type(i) is int for i in (*case.customers, *case.ledger)), "calendar or coverage")
    require(all(type(t) is int and 0 <= t < days * DAY and t <= ticks[-1] for t in scans)
            and scans == sorted(scans), "registrations")

    replay = _Transfer(case, clock, "G1", candidates, budget, cap)
    delayed, waits = set(), {}
    trips = prior_trips = free = unknown = fallback = 0
    advanced = False
    try:
        for index, (tick, row) in enumerate(zip(ticks, events, strict=True)):
            while len(replay.registered) < len(scans) and scans[len(replay.registered)] <= tick:
                i = len(replay.registered) + 1
                _totals(case, i)
                replay.registered[i] = scans[i - 1]
            require(type(row) is dict, "event schema")
            base = replay.actual("R", tick, free, case.count - trips, waits, delayed, row["original"])
            if advanced:
                slot = _Slot(replay, base, tick, free, waits, row["queries"])
                event = slot.verify("R", None, row)
            else:
                slot = _Guarded(replay, base, tick, free, waits, row["queries"], trips - prior_trips)
                event = slot.verify(arm, None, row)
                advanced = event["why"] == "ADVANCE"
            unknown += event["unknown"]
            fallback += int(event["fallback"] == "CAP")
            if event["action"] == "WAIT":
                delayed.add(event["head"])
            elif event["sent"]:
                trips += 1
                free = event["exit"]
                for i in event["sent"]:
                    waits[i] = free - replay.registered[i]
            # No current reference decision can influence this slot's validation.
            control = reference[index]
            require(type(control["slot"]) is int and control["slot"] == index
                    and type(control["sent"]) is list, "reference calendar")
            prior_trips += int(bool(control["sent"]))
        require(len(replay.registered) == len(scans), "incomplete calendar")
        require(replay._exit(0, 0, ids) < clock["step"], "dock bound")
        require(not any(True for _ in replay.records), "surplus candidate")
        verify_times([row["original"]["base"] for row in events], candidates)
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("T evidence schema") from exc
    return dict(trips=trips, waits=[waits.get(i) for i in ids], late=0, unknown=unknown, fallback=fallback)
