"""Visible-queue decisions. Keep each prior scheduler and its real certificates intact."""
from collections import Counter
from dataclasses import asdict
from math import prod
from time import perf_counter_ns

from experiments.linyi_early_dispatch.policy import Departure
from experiments.linyi_floor_check.policy import minimum_area
from experiments.linyi_joint_check.policy import Ticket, ids
from experiments.linyi_loading_check.checker import Budget, check
from experiments.linyi_public_fifo.inputs import DAY, Case, require
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_rolling_v1.policy import State
from experiments.linyi_rolling_v1.simulation import validate_input

ARMS = ("G1", "R", "E1", "G2", "E2")


def simple_early(b):
    return bool(b["forecast"] and b["budget"] >= 2 and not b["meter"].get("touches")
                and b["ready"] > len(b["certified"]))


def _options(ready, first):
    """All equal-count eligible one-skip lists starting at the first certificate."""
    m = len(first)
    front = ready[:m+1]
    for omit in range(m, 0, -1):
        jobs = front[:omit] + front[omit+1:]
        if ids(jobs) >= first:
            yield jobs


class Dispatch:
    def __init__(self, arm, vehicle, kinds, clock, emit, budget=Budget(), cap=128):
        require(arm in ARMS and type(cap) is int and cap >= 0, "invalid policy or budget")
        self.arm, self.cap = arm, cap
        original = "E1" if arm in ("E1", "E2") else "G1"
        self.base = Departure(original, vehicle, kinds, clock, journal=emit, limit=budget, cap=cap)
        self.truck, self.kinds, self.emit = vehicle, kinds, emit
        self.c = self.base.c

    def _query(self, b, jobs, end, scope, meter):
        if end > jobs[0].scan + self.c["due"]:
            return "DEADLINE", None
        if sum(t.mass100 for t in jobs) > self.truck.payload100:
            return "MASS", None
        if sum(t.volume for t in jobs) > prod(self.truck[:3]):
            return "VOLUME", None
        if meter["extra"] + b["meter"].get("extra", 0) >= self.cap:
            return "CAP", None
        keys = list(ids(jobs))
        self.emit("candidate_start", keys)
        start = perf_counter_ns()
        result = check(jobs, self.kinds, self.truck, self.base.limit)
        elapsed = perf_counter_ns() - start
        self.emit("candidate", dict(tickets=keys, scope=scope, slot=b["slot"], phase="exchange",
                                    ns=elapsed, result=asdict(result)))
        meter.update(("logical", "extra", "checks"))
        meter["geometry_ns"] += elapsed
        if result.verdict == "UNRESOLVED":
            meter.update(("unknown", "touches"))
        return result.reason, result

    def _resources(self, group):
        return (sum(j.mass100 for j in group), sum(j.volume for j in group),
                minimum_area(group, self.kinds, self.truck))

    def _exchange(self, st, b, x, meter):
        """Try a two-vehicle partition, execute only the first load. Never reserve the tail."""
        current = tuple(b["sent"])
        ready = st.queue[:b["ready"]]
        incumbent = winner = None
        c = self.c
        next_arrival = st.time + c["step"] + c["response"] + c["gate"]
        for index, jobs in enumerate(_options(ready, current)):
            group = ids(jobs)
            gone = set(group)
            tail = tuple(job for job in st.queue if job.number not in gone)
            end = self.base._exit(st, jobs)
            entry = dict(first=list(group), tail=list(ids(tail)), exits=[end], result=[])
            x["trials"].append(entry)
            if index == 0:
                require(group == current and end == b["exit"], "lost anchor")
                code, evidence = "PLACED", None
            else:
                code, evidence = self._query(b, jobs, end, "swap", meter)
            entry["result"].append(code)
            if code == "PLACED":
                exit2 = max(end, next_arrival) + c["work"] + c["each"] * sum(t.boxes for t in tail)
                entry["exits"].append(exit2)
                code, _ = self._query(b, tail, exit2, "tail", meter)
                entry["result"].append(code)
            if code in ("CAP", "UNRESOLVED"):
                x["reason"] = "CAP" if code == "CAP" else "UNKNOWN"
                return None
            if code != "PLACED":
                continue
            waits = [end - j.scan for j in jobs] + [exit2 - j.scan for j in tail]
            total, peak = sum(waits), max(st.longest, max(waits))
            resources = self._resources(tail)
            if index == 0:
                incumbent = (total, peak, resources)
                continue
            if exit2 > next_arrival + c["step"]:
                continue
            if incumbent:
                old_total, old_peak, old_resources = incumbent
                if total >= old_total or peak > old_peak or any(a > b0 for a, b0 in zip(resources, old_resources)):
                    continue
            score = (total, peak, group)
            if winner is None or score < winner[0]:
                winner = (score, index, jobs, evidence)
        if winner is None:
            x["reason"] = "KEEP"
            return None
        x["chosen"] = winner[1]
        x["reason"] = "SAVE_WAIT" if incumbent else "RESCUE"
        return winner[2], winner[3]

    def decide(self, st):
        started = perf_counter_ns()
        b = self.base.decide(st)
        x = dict(reason="BASE", trials=[], chosen=0, meter={})
        extra = Counter()
        change = None
        if self.arm == "R" and simple_early(b):
            x["reason"] = "EARLY"
            first = tuple(b["certified"])
            change = (tuple(t for t in st.queue if t.number in first), self.base.caches["real"][first])
        if (self.arm in ("G2", "E2") and not b["forecast"] and 2 <= len(b["sent"]) < b["ready"]
                and st.budget >= 2 and not b["meter"].get("touches")):
            change = self._exchange(st, b, x, extra)
        x["meter"] = dict(+extra)
        item = {k:b[k] for k in ("slot", "head", "ready", "pending", "budget", "certified", "forecast",
                                 "choice", "action", "sent", "dock", "exit", "stats", "layout") if k in b}
        if change is not None:
            jobs, proof = change
            require(proof.verdict == "PLACED" and proof.layout, "missing release proof")
            sent = list(ids(jobs))
            check_layout(Case(self.truck, 1, self.kinds, {i.number:i.demand for i in jobs}, {}), sent, proof.layout)
            item.update(choice="S0" if self.arm == "R" else "S1", action="SEND", sent=sent,
                        dock=self.base._start(st), exit=self.base._exit(st, jobs),
                        stats=proof.stats, layout=proof.layout)
        item.update(base=b, exchange=x, meter=dict(Counter(b["meter"]) + extra),
                    fallback="CAP" if x["reason"] == "CAP" else b["fallback"])
        item["ns"] = perf_counter_ns() - started
        return item


def simulate(case, scans, days, clock, arm, emit, budget=Budget(), cap=128):
    """A fresh scheduler sees only registered tickets, its own past and current resources."""
    validate_input(case, scans, days)
    method = Dispatch(arm, case.vehicle, case.kinds, clock, emit, budget, cap)
    queue, waited, rows = [], set(), []
    free = seen = peak = 0
    left = case.count
    for slot, when in enumerate(range(0, days*DAY + clock["due"], clock["step"])):
        while seen < len(scans) and scans[seen] <= when:
            seen += 1
            queue.append(Ticket(seen, scans[seen-1], case.customers[seen], *case.ledger[seen]))
        emit("slot_start", slot)
        item = method.decide(State(tuple(queue), when, left, free, frozenset(waited), peak))
        if item["sent"]:
            left -= 1
            free = item["exit"]
            sent = set(item["sent"])
            peak = max(peak, max(free - t.scan for t in queue if t.number in sent))
            queue = [t for t in queue if t.number not in sent]
        elif item["action"] == "WAIT":
            waited.add(item["head"])
        emit("event", item)
        rows.append(item)
    require(seen == len(scans), "insufficient observation period")
    return rows
