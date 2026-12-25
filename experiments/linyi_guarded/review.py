"""Replay guarded departures from R certificates and a previously audited R calendar."""
from collections import Counter

from experiments.linyi_early_dispatch.replay import verify_times
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_signal.review import _OFFSET, _Slot, _totals
from experiments.linyi_transfer.review import _Transfer


def _floor_possible(cargo, group):
    """Necessary dimension and floor tests only. Combine same-kind boxes across tickets."""
    truck = cargo.vehicle
    counts = Counter()
    for ticket in group:
        counts.update(cargo.customers[ticket])
    space = truck.length * truck.width
    for key, count in counts.items():
        box = cargo.kinds[key]
        upright = box.length <= truck.length and box.width <= truck.width
        rotated = box.length <= truck.width and box.width <= truck.length
        if box.height > truck.height or not (upright or rotated):
            return False
        area = box.length * box.width
        if 2 * box.height <= truck.height and box.mass100 * 100_000 <= area * box.bearing7:
            count = (count + 1) // 2
        space -= count * area
    return space >= 0


class _Guarded(_Slot):
    def __init__(self, replay, base, tick, free, waits, queries, lead):
        super().__init__(replay, base, tick, free, waits, queries)
        self.lead = lead

    def _possible(self, group):
        return self._capacity(group) and _floor_possible(self.cargo, group)

    def _together(self, arm, union, copies):
        if arm in ("V1", "C1"):
            return self._capacity(union)
        if arm == "D1":
            return self._query("together", union).verdict == "PLACED"
        if arm == "A1":
            return self._possible(union)
        # One passing deletion is enough to veto U1. Never remove a real ticket.
        return any(self._possible(tuple(i for i in union if i != omit)) for omit in copies)

    def _decision(self, arm, pledge):
        b = self.base
        if (b["budget"] < 2 or b["meter"].get("touches") or b["action"] != "WAIT"
                or not b["certified"] or len(b["certified"]) != b["ready"]):
            return "R", None
        self.details["lead"] = self.lead
        if self.lead > 0:
            return "LEAD", None
        return self._predict(arm)

    def _predict(self, arm):
        require(self.ready == tuple(self.base["certified"]), "incomplete ready certificate")
        step = self.clock["step"]
        recent = [i for i in self.ready if self.scans[i] > self.tick - step]
        self.details["copy"] = recent
        if not recent:
            return "NO_RECENT", None
        copies = tuple(i + _OFFSET for i in recent)
        for i, j in zip(recent, copies):
            scan = self.scans[i] + step
            require(self.tick < scan <= self.next_tick - self.clock["ready"], "copy window")
            self.scans[j] = scan
            self.cargo.customers[j] = dict(self.cargo.customers[i])
            self.cargo.ledger[j] = _totals(self.cargo, i)

        union = self.queue + copies
        if self._together(arm, union, copies):
            return "PROJECT_ONE", None
        tail = union[len(self.ready):]
        first_end = self.r._exit(self.tick, self.free, self.ready)
        boxes = sum(self.cargo.ledger[i][0] for i in tail)
        end = self.r._dock(self.next_tick, first_end) + self.clock["work"] + boxes * self.clock["each"]
        if end > min(self.scans[i] for i in tail) + self.clock["due"]:
            return "PROJECT_LATE", None
        if arm == "V1":
            if not self._capacity(tail):
                return "PROJECT_HEAVY", None
        elif self._query("projected_tail", tail).verdict != "PLACED":
            return "PROJECT_BLOCK", None
        return "ADVANCE", (self.ready, self.r.cache["real", self.ready])


def validate(case, scans, days, clock, arm, events, candidates, budget, cap, reference):
    """Verify one complete trace. Only prior departure counts cross from the audited reference."""
    require(arm in ("V1", "C1", "A1", "U1", "D1") and type(cap) is int and 0 <= cap <= 128,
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
    try:
        for index, (tick, row) in enumerate(zip(ticks, events, strict=True)):
            if index:
                previous = reference[index - 1]
                require(type(previous["slot"]) is int and previous["slot"] == index - 1
                        and type(previous["sent"]) is list, "reference calendar")
                prior_trips += int(bool(previous["sent"]))
            while len(replay.registered) < len(scans) and scans[len(replay.registered)] <= tick:
                i = len(replay.registered) + 1
                _totals(case, i)
                replay.registered[i] = scans[i - 1]
            require(type(row) is dict, "event schema")
            base = replay.actual("R", tick, free, case.count - trips, waits, delayed, row["original"])
            slot = _Guarded(replay, base, tick, free, waits, row["queries"], trips - prior_trips)
            event = slot.verify(arm, None, row)
            unknown += event["unknown"]
            fallback += int(event["fallback"] == "CAP")
            if event["action"] == "WAIT":
                delayed.add(event["head"])
            elif event["sent"]:
                trips += 1
                free = event["exit"]
                for i in event["sent"]:
                    waits[i] = free - replay.registered[i]
        require(len(replay.registered) == len(scans), "incomplete calendar")
        require(replay._exit(0, 0, ids) < clock["step"], "dock bound")
        require(not any(True for _ in replay.records), "surplus candidate")
        verify_times([row["original"]["base"] for row in events], candidates)
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("guarded evidence schema") from exc
    return dict(trips=trips, waits=[waits.get(i) for i in ids], late=0, unknown=unknown, fallback=fallback)
