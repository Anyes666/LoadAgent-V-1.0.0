"""Prescribed dispatch rules only. A decision sees the queue revealed so far."""
from collections import Counter
from time import perf_counter_ns
from typing import NamedTuple

from experiments.linyi_public_fifo.fifo import try_load
from experiments.linyi_public_fifo.inputs import DAY, require


class Ticket(NamedTuple):
    number: int
    scan: int
    demand: dict
    boxes: int
    mass100: int
    volume: int


def choices(rows):
    """Most orders first. At each size, offer earlier arrivals first, never skipping the head."""
    for size in range(len(rows), 0, -1):
        yield rows[:size]
        if size < len(rows):
            for omit in range(size-1, 0, -1):
                yield rows[:omit] + rows[omit+1:size+1]


def ids(rows):
    return tuple(q.number for q in rows)


class Rule:
    def __init__(self, mode, truck, kinds, clock):
        require(mode in ("V0", "V1", "G0", "G1"), "mode")
        self.check_first = mode[0] == "G"
        self.can_wait = mode[1] == "1"
        self.truck = truck
        self.kinds = kinds
        self.c = clock
        self.trials = {}  # key = only tickets previously revealed in this one trace
        self.waited_heads = set()

    def geometry(self, jobs):
        key = ids(jobs)
        if key not in self.trials:
            self.trials[key] = try_load(jobs, self.kinds, self.truck)
        return self.trials[key]

    def shortlist(self, rows, start, keep=(), new=()):
        rejected = Counter()
        for group in choices(rows):
            if keep:
                keys = set(ids(group))
                if len(group) <= len(keep) or not keys.issuperset(keep) or keys.isdisjoint(new):
                    continue
            if start+self.c["work"]+self.c["each"]*sum(q.boxes for q in group) > group[0].scan+self.c["due"]:
                rejected["DEADLINE"] += 1
                continue
            if sum(q.mass100 for q in group) > self.truck.payload100:
                rejected["MASS"] += 1
                continue
            if sum(q.volume for q in group) > self.truck.length*self.truck.width*self.truck.height:
                rejected["VOLUME"] += 1
                continue
            if self.check_first:
                reason = self.geometry(group)[0]
                if reason != "PLACED":
                    rejected[reason] += 1
                    continue
            return group, dict(rejected)
        return [], dict(rejected)

    def decide(self, visible, now, remaining, dock_free):
        c = self.c
        ready = [t for t in visible if t.scan+c["ready"] <= now]
        new = [t for t in visible if now < t.scan+c["ready"] <= now+c["step"]]
        event = dict(slot=now//c["step"], budget=remaining, ready=len(ready), pending=len(new),
                     head=ready[0].number if ready else None, action="EMPTY", proposed=[], rejected={},
                     returned=[], certified=[], forecast=[], forecast_rejections={}, sent=[])
        if not ready or not remaining:
            if ready:
                event["action"] = "NO_BUDGET"
            return event
        start = max(dock_free, now + c["response"] + c["gate"])
        group, event["rejected"] = self.shortlist(ready, start)
        event["proposed"] = list(ids(group))
        while group:
            # Identical physical release rule for all arms; a failed test only removes the tail.
            reason, stats, layout = self.geometry(group)
            if layout is not None:
                break
            event["returned"].append([group[-1].number, reason])
            group = group[:-1]
        if not group:
            event["action"] = "BLOCKED"
            return event
        event["certified"] = list(ids(group))
        head = group[0].number
        if self.can_wait and new and head not in self.waited_heads:
            next_start = max(dock_free, now+c["step"]+c["response"]+c["gate"])
            more, event["forecast_rejections"] = self.shortlist(ready+new, next_start, ids(group), ids(new))
            if more:
                self.waited_heads.add(head)
                event.update(action="WAIT", forecast=list(ids(more)))
                return event
        event.update(action="SEND", sent=list(ids(group)), dock=start, exit=start+c["work"]+c["each"]*stats["boxes"],
                     stats=stats, layout=layout)
        return event


def simulate(mode, case, scans, days, c):
    """Pass only released tickets to the policy. Times in returned events are synthetic slot times."""
    require(len(scans) == len(case.customers) and scans == sorted(scans), "clock")
    rule = Rule(mode, case.vehicle, case.kinds, c)
    queue, history = [], []
    seen = dock_free = 0
    remaining = case.count
    for now in range(0, days*DAY+c["due"], c["step"]):
        while seen < len(scans) and scans[seen] <= now:
            i = seen+1
            queue.append(Ticket(i, scans[seen], case.customers[i], *case.ledger[i]))
            seen += 1
        begin = perf_counter_ns()
        event = rule.decide(queue, now, remaining, dock_free)
        event["ns"] = perf_counter_ns()-begin
        if event["sent"]:
            remaining -= 1
            dock_free = event["exit"]
            used = set(event["sent"])
            queue = [t for t in queue if t.number not in used]
        history.append(event)
    require(seen == len(scans), "short observation")
    return history
