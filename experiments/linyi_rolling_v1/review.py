"""Independent LY-ROLL-1.0 replay. Consume witnesses in order, without a new search."""
from collections import Counter
from itertools import combinations
from math import prod

from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_loading_check.checker import Result
from experiments.linyi_loading_check.integration import audit_result
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_public_fifo.verify import check_layout


class _Exhausted(Exception):
    """An otherwise admissible extra query would cross the per-slot limit."""


def _groups(pool):
    for size in range(len(pool), 0, -1):
        for group in combinations(pool[:size+1], size):
            if group[0] == pool[0]:
                yield group


class _Review:
    def __init__(self, case, clock, arm, candidates, budget, cap):
        self.case, self.clock, self.arm = case, clock, arm
        self.budget, self.cap = budget, cap
        self.records = iter(candidates)
        self.cache = {}
        self.registered = {}

    def _certificate(self, group, scope, extra):
        if extra:
            if self.meter["extra"] == self.cap:
                raise _Exhausted
            self.meter["extra"] += 1
        self.meter["logical"] += 1
        key = scope, group
        if key in self.cache:
            self.meter["hits"] += 1
            return self.cache[key]
        row = next(self.records, None)
        require(type(row) is dict and row.keys() == {"scope", "tickets", "ns", "result"}
                and row["scope"] == scope and _same_record(row["tickets"], list(group))
                and type(row["ns"]) is int, "candidate order, scope or coverage")
        try:
            result = Result(**row["result"])
        except TypeError as exc:
            raise ValueError("candidate evidence schema") from exc
        audit_result(self.case, group, result, self.budget)
        self.cache[key] = result
        self.meter["checks"] += 1
        self.meter["unknown"] += int(result.verdict == "UNRESOLVED")
        return result

    def _dock(self, tick, free):
        return max(free, tick+self.clock["response"]+self.clock["gate"])

    def _exit(self, tick, free, group):
        boxes = sum(self.case.ledger[i][0] for i in group)
        return self._dock(tick, free) + self.clock["work"] + boxes*self.clock["each"]

    def _accept(self, group, tick, free, scope, extra):
        self.meter["candidates"] += 1
        vehicle = self.case.vehicle
        if self._exit(tick, free, group) > min(self.registered[i] for i in group)+self.clock["due"]:
            reason = "DEADLINE"
        elif sum(self.case.ledger[i][1] for i in group) > vehicle.payload100:
            reason = "MASS"
        elif sum(self.case.ledger[i][2] for i in group) > prod(vehicle[:3]):
            reason = "VOLUME"
        else:
            reason = self._certificate(group, scope, extra).reason
            if reason == "PLACED":
                return True
        self.rejected[scope+"_"+reason] += 1
        return False

    def _second_list(self, rest, anchor, tick, free, scope):
        # Resume the enumeration immediately after S0, stopping at the first smaller size.
        for group in rest:
            if len(group) != len(anchor):
                break
            if self._accept(group, tick, free, scope, True):
                return group
        return ()

    def _later(self, left, tick, free, quota, swap):
        if not left or not quota:
            return [("EMPTY" if not left else "NO_BUDGET", ())]
        groups = _groups(left)
        for group in groups:
            if self._accept(group, tick, free, "look", True):
                options = [("S0", group)]
                if swap:
                    other = self._second_list(groups, group, tick, free, "look")
                    if other:
                        options.append(("S1", other))
                return options
        return [("BLOCKED", ())]

    def _compare(self, event, options, visible, tick, free, peak):
        """Each branch records departures by ticket. Future registrations are absent."""
        event["worlds"] = 1
        step = self.clock["step"]
        scores = {}
        for first_rank, (label, first) in enumerate(options):
            after = self._exit(tick, free, first) if first else free
            quota = event["budget"] - int(bool(first))
            outstanding = [i for i in visible if i not in first]
            second_choices = self._later(outstanding, tick+step, after, quota, self.arm in ("P", "J0"))
            for second_rank, (second_label, second) in enumerate(second_choices):
                route = [[label, list(first)], [second_label, list(second)]]
                departures = dict.fromkeys(first, after)
                end = self._exit(tick+step, after, second) if second else after
                departures.update(dict.fromkeys(second, end))
                left = [i for i in outstanding if i not in second]
                trips = event["budget"] - quota + int(bool(second))
                while left and trips < event["budget"]:
                    when = tick + step*len(route)
                    name, tail = self._later(left, when, end, 1, False)[0]
                    route.append([name, list(tail)])
                    if not tail:
                        break
                    end = self._exit(when, end, tail)
                    departures.update(dict.fromkeys(tail, end))
                    left = [i for i in left if i not in tail]
                    trips += 1
                path = dict(world=0, first=label, second=second_label, route=route, trips=trips, left=left)
                if not left:
                    waits = [departures[i]-self.registered[i] for i in visible]
                    path["exit_sum_from_call"] = sum(t-tick for t in departures.values())
                    scores[len(event["paths"])] = (trips, sum(waits), max(peak, max(waits)),
                                                   first_rank, second_rank)
                event["paths"].append(path)
        if not scores:
            event["fallback"] = "INCOMPLETE"
            return None
        peaks = sorted({s[2] for s in scores.values()})
        for index, score in scores.items():
            event["paths"][index]["peak_rank"] = peaks.index(score[2])
        winner = min(scores, key=scores.get)
        event["selected"] = [winner]
        return options[scores[winner][3]]

    def _choose(self, event, visible, ready, tick, free, delayed, peak):
        if not ready or not event["budget"]:
            return ("EMPTY" if not ready else "NO_BUDGET"), ()
        groups = _groups(ready)
        first = next((g for g in groups if self._accept(g, tick, free, "real", False)), ())
        if not first:
            return "BLOCKED", ()
        event["certified"] = list(first)
        pending = set(visible).difference(ready)
        if self.arm in ("G1", "T0", "J0") and pending and ready[0] not in delayed:
            anchor = set(first)
            for union in _groups(visible):
                if anchor.issubset(union) and pending.intersection(union):
                    if self._accept(union, tick+self.clock["step"], free, "real", False):
                        event["forecast"] = list(union)
                        break
        base = ("WAIT", ()) if event["forecast"] else ("S0", first)
        if self.arm in ("G0", "G1"):
            return base
        options = [("S0", first)]
        try:
            if self.arm in ("P", "J0"):
                other = self._second_list(groups, first, tick, free, "real")
                if other:
                    event["alt"] = list(other)
                    options.append(("S1", other))
            if event["forecast"]:
                options.append(("WAIT", ()))
            if len(options) > 1:
                return self._compare(event, options, visible, tick, free, peak) or base
        except _Exhausted:
            event["fallback"] = "CAP"
        return base

    def slot(self, tick, free, quota, sent, delayed, peak, recorded):
        self.meter, self.rejected = Counter(), Counter()
        visible = [i for i in self.registered if i not in sent]
        ready = [i for i in visible if self.registered[i]+self.clock["ready"] <= tick]
        slot = tick//self.clock["step"]
        expected = dict(slot=slot, ready=len(ready), pending=len(visible)-len(ready),
                        head=ready[0] if ready else None, budget=quota, certified=[], forecast=[],
                        alt=[], paths=[], selected=[], worlds=0, fallback=None, drop_wave=False)
        label, group = self._choose(expected, visible, ready, tick, free, delayed, peak)
        require(type(recorded) is dict and type(recorded.get("ns")) is int
                and type(recorded.get("meter")) is dict, "slot record or timing")
        if self.meter["checks"]:
            ns = recorded["meter"].get("geometry_ns")
            require(type(ns) is int, "geometry timing")
            self.meter["geometry_ns"] = ns
        expected.update(choice=label, action="SEND" if group else label, sent=list(group),
                        ns=recorded["ns"], meter=dict(self.meter), rejected=dict(self.rejected))
        if group:
            witness = self.cache["real", group]
            require(witness.verdict == "PLACED" and quota > 0 and set(group).issubset(ready),
                    "invalid release")
            check_layout(self.case, group, witness.layout)
            end = self._exit(tick, free, group)
            require(all(end <= self.registered[i]+self.clock["due"] for i in group), "late release")
            expected.update(dock=self._dock(tick, free), exit=end, stats=witness.stats, layout=witness.layout)
        require(recorded.keys() == expected.keys(), f"slot {slot} fields")
        for key, value in expected.items():
            require(_same_record(recorded[key], value), f"slot {slot} {key}")
        return expected


def validate(case, scans, days, clock, arm, events, candidates, budget, cap=None):
    """Return private ticket waits to the caller only. No absolute waits in diagnostics."""
    require(arm in ("G0", "G1", "P", "T0", "J0"), "arm")
    require(cap is None or type(cap) is int and cap >= 0, "query cap")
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
    review = _Review(case, clock, arm, candidates, budget, cap)
    delayed, waits = set(), {}
    trips = free = peak = unknown = fallback = 0
    for tick, recorded in zip(calendar, events):
        for i in ids:
            if scans[i-1] > tick:
                break
            if i not in review.registered:
                q = case.customers[i]
                totals = (sum(q.values()), sum(n*case.kinds[k].mass100 for k, n in q.items()),
                          sum(n*prod(case.kinds[k][:3]) for k, n in q.items()))
                require(q and all(type(n) is int and n > 0 for n in q.values())
                        and _same_record(list(case.ledger[i]), list(totals)), "ticket ledger")
                review.registered[i] = scans[i-1]
        event = review.slot(tick, free, case.count-trips, waits, delayed, peak, recorded)
        unknown += event["meter"].get("unknown", 0)
        fallback += int(event["fallback"] == "CAP")
        if event["action"] == "WAIT":
            delayed.add(event["head"])
        elif event["sent"]:
            trips += 1
            free = event["exit"]
            for i in event["sent"]:
                waits[i] = free-review.registered[i]
                peak = max(peak, waits[i])
    require(not any(True for _ in review.records), "surplus candidate")
    return dict(trips=trips, waits=[waits.get(i) for i in ids], late=0, unknown=unknown, fallback=fallback)
