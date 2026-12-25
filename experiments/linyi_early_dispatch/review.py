"""Independent LY-EARLY-1.0 replay from ordered certificates, without a solver run."""
from collections import Counter
from math import prod

from experiments.linyi_floor_check.review import _column_limits, _same_record
from experiments.linyi_loading_check.checker import Result
from experiments.linyi_loading_check.integration import audit_result
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_rolling_v1.review import _Exhausted, _groups, _Review


def _counts(counter, observed):
    # An actual check may take zero clock ticks. All other zero entries are absent.
    counts = dict(+counter)
    if counter["checks"] and isinstance(observed, dict) and "geometry_ns" in observed:
        counts["geometry_ns"] = counter["geometry_ns"]
    return counts


class _Replay(_Review):
    def __init__(self, case, clock, arm, candidates, budget, cap):
        super().__init__(case, clock, arm, candidates, budget, cap)
        self.limits = _column_limits(case)

    def _certificate(self, group, scope, extra):
        # _accept has already charged the candidate, including the one stopped here.
        if extra:
            if self.parts["early"]["extra"] + self.parts["hold"]["extra"] >= self.cap:
                raise _Exhausted
            self.meter["extra"] += 1
        self.meter["logical"] += 1
        key = scope, group
        if key in self.cache:
            self.meter["hits"] += 1
            result = self.cache[key]
        else:
            row = next(self.records, None)
            require(type(row) is dict and row.keys() == {"scope", "tickets", "ns", "result", "slot", "phase"}
                    and row["scope"] == scope and _same_record(row["tickets"], list(group))
                    and _same_record(row["slot"], self.index) and row["phase"] == self.phase
                    and type(row["ns"]) is int and row["ns"] >= 0 and type(row["result"]) is dict,
                    "candidate order, slot, phase, scope or coverage")
            try:
                result = Result(**row["result"])
                audit_result(self.case, group, result, self.budget)
            except (KeyError, IndexError, TypeError) as exc:
                raise ValueError("candidate evidence schema") from exc
            if result.method == "CP_SAT" and self.budget.deterministic_limit:
                require(result.solver.keys() == {"status", "branches", "conflicts", "deterministic"},
                        "solver fields")
            self.cache[key] = result
            self.meter["checks"] += 1
            self.meter["geometry_ns"] += row["ns"]
            self.meter["unknown"] += int(result.verdict == "UNRESOLVED")
        if result.verdict == "UNRESOLVED":
            self.meter["touches"] += 1
        return result

    def _first(self, phase, pool, tick, free, anchor=(), pending=()):
        self.phase, self.meter = phase, self.parts[phase]
        trial = phase in ("early", "hold")
        for group in _groups(pool):
            if phase == "permit" and (not set(anchor).issubset(group) or set(pending).isdisjoint(group)):
                continue
            if self._accept(group, tick, free, "look" if trial else "real", trial):
                return group
        return ()

    def _floor(self, tickets):
        counts = Counter()
        for i in tickets:
            counts.update(self.case.customers[i])
        total = 0
        for k, n in counts.items():
            area, layers = self.limits[k]
            total += area * ((n + layers - 1) // layers)
        return total

    def _screen(self, visible, ready, pending, first, permit, tick, free):
        step = self.clock["step"]

        def slack(group, when):
            due = min(self.registered[i] for i in group) + self.clock["due"]
            return min(2, (due - self._exit(when, free, group)) // step)

        left = [i for i in visible if i not in first]
        held = [i for i in visible if i not in permit]
        truck = self.case.vehicle
        mass = sum(self.case.ledger[i][1] for i in ready)
        volume = sum(self.case.ledger[i][2] for i in ready)
        floor = self._floor(ready)
        bounds = [name for name, excess in (("MASS", mass > truck.payload100),
                  ("VOLUME", volume > prod(truck[:3])), ("FLOOR", floor > prod(truck[:2]))) if excess]
        return dict(ready_ids=ready, pending_ids=pending, left_ids=left, hold_left_ids=held,
                    ready_floor=floor, first_floor=self._floor(first), permit_floor=self._floor(permit),
                    left_floor=self._floor(left), hold_left_floor=self._floor(held),
                    ready_mass100=mass, ready_volume=volume, bounds=bounds,
                    first_slack=slack(first, tick), permit_slack=slack(permit, tick+step))

    def _path(self, phase, visible, first, tick, free):
        left, loads, exits = list(visible), [], []
        for offset in ((0, 1) if phase == "early" else (1, 2)):
            if not left:
                break
            when = tick + offset*self.clock["step"]
            group = first if offset == 0 else self._first(phase, left, when, free)
            if not group:
                break
            free = self._exit(when, free, group)
            loads.append(list(group))
            exits.append(free)
            left = [i for i in left if i not in group]
        return dict(loads=loads, exits=exits, left=left)

    def _reason(self, event, visible, first, tick, free):
        if self.arm == "G1":
            return "BASE"
        if any(c["touches"] for c in self.parts.values()):
            return "UNKNOWN"
        if event["budget"] < 2:
            return "QUOTA"
        if not event["screen"]["bounds"]:
            return "NO_BOUND"
        if event["ready"] - len(first) != 1:
            return "NOT_ONE"
        try:
            paths = {name: self._path(name, visible, first, tick, free) for name in ("early", "hold")}
        except _Exhausted:
            event["fallback"] = "CAP"
            return "CAP"
        event["paths"] = paths
        if any(c["touches"] for c in self.parts.values()):
            return "UNKNOWN"
        if any(p["left"] or len(p["loads"]) != 2 for p in paths.values()):
            return "INCOMPLETE"
        arrival = tick + 3*self.clock["step"] + self.clock["response"] + self.clock["gate"]
        if any(p["exits"][-1] > arrival for p in paths.values()):
            return "DOCK"
        early, hold = ({i: end for group, end in zip(p["loads"], p["exits"]) for i in group}
                       for p in (paths["early"], paths["hold"]))
        if any(early[i] > hold[i] for i in visible):
            return "LATER"
        return "EARLY" if any(early[i] < hold[i] for i in visible) else "NO_GAIN"

    def _decision(self, event, visible, ready, tick, free, delayed):
        if not ready or not event["budget"]:
            return ("EMPTY" if not ready else "NO_BUDGET"), ()
        first = self._first("primary", ready, tick, free)
        if not first:
            return "BLOCKED", ()
        event["certified"] = list(first)
        pending = [i for i in visible if i not in ready]
        if pending and ready[0] not in delayed:
            permit = self._first("permit", visible, tick+self.clock["step"], free, first, pending)
            if permit:
                event["forecast"] = list(permit)
                event["screen"] = self._screen(visible, ready, pending, first, permit, tick, free)
                event["why"] = self._reason(event, visible, first, tick, free)
                if event["why"] != "EARLY":
                    return "WAIT", ()
        return "S0", first

    def slot(self, tick, free, quota, sent, delayed, recorded):
        self.index = tick // self.clock["step"]
        self.parts = {name: Counter() for name in ("primary", "permit", "early", "hold")}
        self.rejected = Counter()
        visible = [i for i in self.registered if i not in sent]
        ready = [i for i in visible if self.registered[i] + self.clock["ready"] <= tick]
        expected = dict(slot=self.index, budget=quota, ready=len(ready), pending=len(visible)-len(ready),
                        head=ready[0] if ready else None, certified=[], forecast=[], why="NO_PERMIT",
                        screen=None, paths={}, fallback=None)
        label, group = self._decision(expected, visible, ready, tick, free, delayed)
        require(type(recorded) is dict and type(recorded.get("ns")) is int and recorded["ns"] >= 0
                and "timing" in recorded and type(recorded.get("phase_counts")) is dict, "slot record")
        # Detailed wall-clock accounting is verified separately. Geometry is summed from witnesses.
        parts = {k: _counts(c, recorded["phase_counts"].get(k)) for k, c in self.parts.items()}
        expected.update(choice=label, sent=list(group), action="SEND" if group else label,
                        phase_counts=parts, meter=_counts(sum(self.parts.values(), Counter()), recorded.get("meter")),
                        rejected=dict(self.rejected), ns=recorded["ns"], timing=recorded["timing"])
        if group:
            witness = self.cache["real", group]
            require(witness.verdict == "PLACED" and quota > 0 and set(group).issubset(ready), "invalid release")
            check_layout(self.case, group, witness.layout)
            end = self._exit(tick, free, group)
            require(all(end <= self.registered[i]+self.clock["due"] for i in group), "late release")
            expected.update(dock=self._dock(tick, free), exit=end, layout=witness.layout, stats=witness.stats)
        require(recorded.keys() == expected.keys(), f"slot {self.index} fields")
        for key, value in expected.items():
            require(_same_record(recorded[key], value), f"slot {self.index} {key}")
        return expected


def validate(case, scans, days, clock, arm, events, candidates, budget, cap=128):
    """Return waits in memory only. Validation messages never include registration times."""
    require(arm in ("G1", "E1") and type(cap) is int and cap >= 0, "arm or query cap")
    require(type(case.count) is int and case.count >= 0 and type(days) is int and days >= 0, "limits")
    require(all(type(clock.get(k)) is int and clock[k] >= 0 for k in
                ("ready", "due", "step", "response", "gate", "work", "each"))
            and 0 < clock["ready"] <= clock["step"] and clock["due"] > 0, "clock")
    calendar = range(0, days*DAY+clock["due"], clock["step"])
    require(len(events) == len(calendar), "event coverage")
    scans = list(scans)
    ids = range(1, len(scans)+1)
    require(case.customers.keys() == case.ledger.keys() == set(ids), "ticket coverage")
    require(all(type(t) is int and 0 <= t < days*DAY and t <= calendar[-1] for t in scans)
            and scans == sorted(scans), "registrations")
    replay = _Replay(case, clock, arm, candidates, budget, cap)
    delayed, waits = set(), {}
    trips = free = unknown = fallback = 0
    for tick, recorded in zip(calendar, events):
        while len(replay.registered) < len(scans) and scans[len(replay.registered)] <= tick:
            i = len(replay.registered) + 1
            q = case.customers[i]
            require(q and all(type(n) is int and n > 0 and k in case.kinds for k, n in q.items()), "demand")
            totals = [sum(q.values()), sum(n*case.kinds[k].mass100 for k, n in q.items()),
                      sum(n*prod(case.kinds[k][:3]) for k, n in q.items())]
            require(_same_record(list(case.ledger[i]), totals), "ticket ledger")
            replay.registered[i] = scans[i-1]
        event = replay.slot(tick, free, case.count-trips, waits, delayed, recorded)
        unknown += event["meter"].get("unknown", 0)
        fallback += int(event["fallback"] == "CAP")
        if event["action"] == "WAIT":
            delayed.add(event["head"])
        elif event["sent"]:
            trips += 1
            free = event["exit"]
            for i in event["sent"]:
                waits[i] = free - replay.registered[i]
    require(not any(True for _ in replay.records), "surplus candidate")
    return dict(trips=trips, waits=[waits.get(i) for i in ids], late=0, unknown=unknown, fallback=fallback)
