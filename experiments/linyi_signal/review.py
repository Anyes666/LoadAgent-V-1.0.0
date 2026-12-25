"""Replay LY-SIGNAL from the two certificate streams, without calling a planner."""
from itertools import combinations
from math import prod
from typing import NamedTuple

from experiments.linyi_early_dispatch.replay import verify_times
from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_loading_check.checker import Result
from experiments.linyi_loading_check.integration import audit_result
from experiments.linyi_public_fifo.inputs import DAY, Case, require
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_transfer.review import _Transfer


_OFFSET = 10**9


class _Pledge(NamedTuple):
    tick: int
    group: tuple
    proof: Result
    deadline: int


class _Abort(Exception):
    """An extra query either ran out of allowance or returned no decision."""


def _totals(case, i):
    demand = case.customers[i]
    require(demand and all(type(k) is int and k > 0 and k in case.kinds
                           and type(n) is int and n > 0 for k, n in demand.items()), "demand")
    totals = (sum(demand.values()), sum(n*case.kinds[k].mass100 for k, n in demand.items()),
              sum(n*prod(case.kinds[k][:3]) for k, n in demand.items()))
    require(_same_record(list(case.ledger[i]), list(totals)), "ticket ledger")
    return totals


class _Slot:
    """Only registered, unshipped tickets can enter the local audit case."""

    def __init__(self, replay, base, tick, free, waits, queries):
        self.r, self.base = replay, base
        self.tick, self.free = tick, free
        self.clock = replay.clock
        self.next_tick = tick + self.clock["step"]
        self.peak = max(waits.values(), default=0)
        self.scans = {i: t for i, t in replay.registered.items() if i not in waits}
        self.queue = tuple(self.scans)
        self.ready = tuple(i for i in self.queue if self.scans[i]+self.clock["ready"] <= tick)
        case = replay.case
        self.cargo = Case(case.vehicle, 1, case.kinds, {i: case.customers[i] for i in self.queue},
                          {i: case.ledger[i] for i in self.queue})
        self.limit = replay.cap - base["meter"].get("extra", 0)
        require(type(queries) is list and 0 <= len(queries) <= self.limit, "query budget")
        self.records = iter(queries)
        self.used = self.query_ns = 0
        self.details = {}
        self.promise = None

    def _query(self, scope, group):
        if self.used == self.limit:
            raise _Abort("CAP")
        q = next(self.records, None)
        require(type(q) is dict and q.keys() == {"scope", "tickets", "result", "ns"}
                and q["scope"] == scope and _same_record(q["tickets"], list(group))
                and type(q["ns"]) is int and q["ns"] >= 0 and type(q["result"]) is dict,
                "extra certificate order, scope, timing or coverage")
        self.used += 1
        self.query_ns += q["ns"]
        result = Result(**q["result"])
        audit_result(self.cargo, group, result, self.r.budget)
        if result.method == "CP_SAT" and self.r.budget.deterministic_limit:
            require(result.solver.keys() == {"status", "branches", "conflicts", "deterministic"},
                    "solver fields")
        if result.verdict == "UNRESOLVED":
            raise _Abort("UNKNOWN")
        return result

    def _capacity(self, group):
        truck = self.cargo.vehicle
        _, mass, volume = map(sum, zip(*(self.cargo.ledger[i] for i in group)))
        return mass <= truck.payload100 and volume <= prod(truck[:3])

    def _predict(self, arm):
        require(list(self.ready) == self.base["certified"], "forecast must cover all ready")
        step = self.clock["step"]
        recent = [i for i in self.ready if self.scans[i]+step > self.tick]
        self.details["copy"] = recent
        if not recent:
            return "NO_RECENT", None
        for i in recent:
            j = i + _OFFSET
            self.scans[j] = self.scans[i]+step
            require(self.tick < self.scans[j] <= self.next_tick-self.clock["ready"], "copy window")
            self.cargo.customers[j] = dict(self.cargo.customers[i])
            self.cargo.ledger[j] = _totals(self.cargo, i)
        union = tuple(self.scans)
        tail = tuple(i for i in union if i not in self.ready)
        if arm == "V":
            fits = self._capacity(union)
        else:
            fits = self._query("together", union).verdict == "PLACED"
        if fits:
            return "PROJECT_ONE", None
        first_end = self.r._exit(self.tick, self.free, self.ready)
        n = sum(self.cargo.ledger[i][0] for i in tail)
        leave = self.r._dock(self.next_tick, first_end) + self.clock["work"] + n*self.clock["each"]
        if any(leave - self.scans[i] > self.clock["due"] for i in tail):
            return "PROJECT_LATE", None
        if arm == "V":
            if not self._capacity(tail):
                return "PROJECT_HEAVY", None
        elif self._query("projected_tail", tail).verdict != "PLACED":
            return "PROJECT_BLOCK", None
        return "ADVANCE", (self.ready, self.r.cache["real", self.ready])

    def _options(self, old, rest):
        # Compute the conditional lower bound by per-ticket departure times.
        end = self.base["exit"]
        third = self.next_tick + self.clock["step"]
        bound = max(self.peak, max(end-self.scans[i] for i in old),
                    max(self.r._exit(self.next_tick, end, [i])-self.scans[i] for i in rest),
                    min(self.r._exit(third, end, [i])-self.scans[i] for i in rest))
        due = self.clock["due"]
        for n in (len(old)-1, len(old)):
            for others in combinations(self.ready[1:n+1], n-1):
                group = (self.ready[0], *others)
                if old.issuperset(group):
                    continue
                tail = tuple(i for i in self.queue if i not in group)
                if not self._capacity(group) or not self._capacity(tail):
                    continue
                a = self.r._exit(self.tick, self.free, group)
                b = self.r._exit(self.next_tick, a, tail)
                limits = [self.scans[i] + min(bound, due) for i in tail]
                limits.extend(end + self.clock["step"] for i in tail if i in old)
                deadline = min(limits)
                waits = [(a if i in group else b) - self.scans[i] for i in self.queue]
                peak = max(self.peak, max(waits))
                if b <= deadline and max(waits) <= due and peak <= bound:
                    yield (sum(waits), peak, group), tail, deadline

    def _switch(self):
        old = set(self.base["sent"])
        rest = tuple(i for i in self.queue if i not in old)
        options = sorted(self._options(old, rest))
        self.details["options"] = len(options)
        if not options:
            return "NO_OPTION", None
        if self._query("old_tail", rest).verdict != "INFEASIBLE":
            return "OLD_FITS", None
        for (_, _, group), tail, deadline in options:
            proof = self._query("replace", group)
            if proof.verdict == "PLACED":
                second = self._query("protected", tail)
                if second.verdict == "PLACED":
                    self.details["protected"] = list(tail)
                    self.promise = _Pledge(self.next_tick, tail, second, deadline)
                    reason = "REPLACE" if len(group) == len(old) else "REDUCE"
                    return reason, (group, proof)
        return "NO_PAIR", None

    def _decision(self, arm, pledge):
        base = self.base
        if pledge:
            tick, group, proof, deadline = pledge
            require(tick == self.tick and self.ready[:len(group)] == group and base["budget"] > 0,
                    "protected prefix")
            self.details["protected"] = list(group)
            if set(group).issubset(base["sent"]) and base["exit"] <= deadline:
                return "KEEP_PLEDGE", None
            require(self.r._exit(tick, self.free, group) <= deadline, "protected deadline")
            return "HONOR_PLEDGE", (group, proof)
        if base["budget"] >= 2 and not base["meter"].get("touches"):
            if (arm in ("V", "D", "J") and base["action"] == "WAIT"
                    and self.ready and len(self.ready) == len(base["certified"])):
                return self._predict(arm)
            if (arm in ("L", "J") and not base["forecast"]
                    and 2 <= len(base["sent"]) < len(self.ready)):
                return self._switch()
        return "R", None

    def verify(self, arm, pledge, row):
        base = self.base
        try:
            reason, change = self._decision(arm, pledge)
        except _Abort as exc:
            reason, change = str(exc), None
        require(not any(True for _ in self.records), "surplus extra certificate")
        require(type(row["ns"]) is int and row["ns"] >= base["ns"] + self.query_ns, "decision time")
        expected = {k: base[k] for k in ("slot", "head", "ready", "pending", "budget",
                                         "action", "sent", "fallback")}
        expected.update(why=reason, details=self.details,
                        unknown=base["meter"].get("unknown", 0) + int(reason == "UNKNOWN"))
        if reason == "CAP":
            expected["fallback"] = "CAP"
        if change or base["sent"]:
            if change:
                group, proof = change
            else:
                group = tuple(base["sent"])
                proof = self.r.cache["real", group]
            require(base["budget"] > 0 and proof.verdict == "PLACED" and group[0] == self.ready[0]
                    and tuple(sorted(set(group))) == group and set(group) <= set(self.ready[:len(group)+1]),
                    "quota, proof, head or one-skip rule")
            end = self.r._exit(self.tick, self.free, group)
            require(all(end-self.scans[i] <= self.clock["due"] for i in group), "late departure")
            check_layout(self.r.case, group, proof.layout)
            expected.update(action="SEND", sent=list(group), layout=proof.layout, stats=proof.stats, exit=end)
        require(row.keys() == expected.keys() | {"ns", "original", "queries"}, "event fields")
        for key, value in expected.items():
            require(_same_record(row[key], value), f"slot {self.r.index} {key}")
        return expected


def validate(case, scans, days, clock, arm, events, candidates, budget, cap=128):
    """Check complete coverage and return service for real tickets in public order."""
    require(arm in ("R", "V", "D", "L", "J") and type(cap) is int and 0 <= cap <= 128, "arm or cap")
    require(type(days) is int and days > 0 and type(case.count) is int and case.count >= 0, "limits")
    require(all(type(clock.get(k)) is int and clock[k] >= 0 for k in
                ("ready", "due", "step", "response", "gate", "work", "each"))
            and 0 < clock["ready"] <= clock["step"] and clock["due"] > 0, "clock")
    ticks = range(0, days*DAY+clock["due"], clock["step"])
    scans, candidates = list(scans), list(candidates)
    ids = range(1, len(scans)+1)
    require(len(events) == len(ticks) and len(scans) < _OFFSET
            and case.customers.keys() == case.ledger.keys() == set(ids)
            and all(type(i) is int for i in (*case.customers, *case.ledger)), "calendar or coverage")
    require(all(type(t) is int and 0 <= t < days*DAY and t <= ticks[-1] for t in scans)
            and scans == sorted(scans), "registrations")
    replay = _Transfer(case, clock, "G1", candidates, budget, cap)
    delayed, waits = set(), {}
    trips = free = unknown = fallback = 0
    pledge = None
    try:
        for tick, row in zip(ticks, events):
            while len(replay.registered) < len(scans) and scans[len(replay.registered)] <= tick:
                i = len(replay.registered) + 1
                _totals(case, i)
                replay.registered[i] = scans[i-1]
            require(type(row) is dict, "event schema")
            base = replay.actual("R", tick, free, case.count-trips, waits, delayed, row["original"])
            slot = _Slot(replay, base, tick, free, waits, row["queries"])
            event = slot.verify(arm, pledge, row)
            pledge = slot.promise
            unknown += event["unknown"]
            fallback += int(event["fallback"] == "CAP")
            if event["action"] == "WAIT":
                delayed.add(event["head"])
            elif event["sent"]:
                trips += 1
                free = event["exit"]
                for i in event["sent"]:
                    waits[i] = free-replay.registered[i]
        require(not pledge and len(replay.registered) == len(scans), "incomplete calendar")
        require(replay._exit(0, 0, ids) < clock["step"], "dock bound")
        require(not any(True for _ in replay.records), "surplus candidate")
        verify_times([row["original"]["base"] for row in events], candidates)
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("signal evidence schema") from exc
    return dict(trips=trips, waits=[waits.get(i) for i in ids], late=0, unknown=unknown, fallback=fallback)
