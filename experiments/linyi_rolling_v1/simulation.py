"""Observation clock and independent service ledger. No business database or write-back."""
from time import perf_counter_ns
from collections import Counter
from math import prod

from experiments.linyi_joint_check.policy import Ticket
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_public_fifo.verify import check_layout
from .policy import State, Policy


def validate_input(case, scans, days):
    require(type(days) is int and days > 0 and list(scans) == sorted(scans)
            and all(type(t) is int and 0 <= t < days*DAY for t in scans), "calendar")
    require(set(case.customers) == set(case.ledger) == set(range(1, len(scans)+1))
            and type(case.count) is int and case.count >= 0, "order numbering or vehicle quota")
    for number, q in case.customers.items():
        totals = (sum(q.values()), sum(case.kinds[k].mass100*n for k, n in q.items()),
                  sum(prod(case.kinds[k][:3])*n for k, n in q.items()))
        require(q and all(type(n) is int and n > 0 for n in q.values())
                and totals == tuple(case.ledger[number]), "order quantities or totals")


def simulate(case, scans, days, clock, arm, emit, budget=Budget(), cap=None):
    """The rule receives no case, day count, final count, file ID, oracle or future clock."""
    validate_input(case, scans, days)
    agent = Policy(arm, case.vehicle, case.kinds, clock, limit=budget, journal=emit, cap=cap)
    queue = []
    waited = set()
    seen = dock = peak = 0
    left = case.count
    rows = []
    for slot, t in enumerate(range(0, days*DAY + clock["due"], clock["step"])):
        while seen < len(scans) and scans[seen] <= t:
            seen += 1
            queue.append(Ticket(seen, scans[seen-1], case.customers[seen], *case.ledger[seen]))
        emit("slot_start", slot)
        start = perf_counter_ns()
        item = agent.decide(State(tuple(queue), t, left, dock, frozenset(waited), peak))
        item["ns"] = perf_counter_ns()-start
        if item["sent"]:
            left -= 1
            send = set(item["sent"])
            dock = item["exit"]
            peak = max(peak, max(dock-i.scan for i in queue if i.number in send))
            queue = [j for j in queue if j.number not in send]
        elif item["action"] == "WAIT":
            waited.add(item["head"])
        emit("event", item)
        rows.append(item)
    require(seen == len(scans), "insufficient observation")
    return rows


def ledger(case, scans, days, c, events):
    """Use the real departures, not the branches, to reconstruct service and capacity."""
    ticks = range(0, days*DAY + c["due"], c["step"])
    require(len(ticks) == len(events), "wrong number of decision slots")
    waits = [None]*len(scans)
    dock = calls = boxes = 0
    waited = set()
    for slot, (t, e) in enumerate(zip(ticks, events)):
        ready = [i for i, a in enumerate(scans, 1) if waits[i-1] is None and a+c["ready"] <= t]
        open_count = sum(a <= t and waits[i] is None for i, a in enumerate(scans))
        require((slot, case.count-calls, len(ready), open_count-len(ready), ready[0] if ready else None)
                == tuple(e[k] for k in ("slot", "budget", "ready", "pending", "head")), "queue account")
        sent = e["sent"]
        if not sent:
            require(e["action"] in ("EMPTY", "BLOCKED", "NO_BUDGET", "WAIT")
                    and "exit" not in e and "layout" not in e, "non-dispatch")
            if e["action"] == "WAIT":
                require(ready and ready[0] not in waited and e["forecast"] and e["certified"]
                        and calls < case.count, "wait history")
                waited.add(ready[0])
            continue
        require(e["action"] == "SEND" and calls < case.count and sent == sorted(set(sent))
                and ready and sent[0] == ready[0] and set(sent) <= set(ready[:len(sent)+1]), "bad manifest")
        check_layout(case, sent, e["layout"])
        n = sum(case.ledger[i][0] for i in sent)
        begin = max(dock, t+c["response"]+c["gate"])
        dock = begin+c["work"]+c["each"]*n
        require(dock == e["exit"] and begin == e["dock"] and len(e["layout"]) == n, "departure time or boxes")
        for i in sent:
            require(waits[i-1] is None and dock <= scans[i-1]+c["due"], "duplicate or late")
            waits[i-1] = dock-scans[i-1]
        boxes += n
        calls += 1
    unsent = [i for i, w in enumerate(waits, 1) if w is None]
    missing = [sum(case.ledger[i][j] for i in unsent) for j in range(3)]
    require(boxes+missing[0] == sum(v[0] for v in case.ledger.values()), "missing box")
    return dict(trips=calls, waits=waits, late=0, unsent=unsent, remaining=case.count-calls,
                used_boxes=boxes, left_boxes=missing[0], left_mass100=missing[1], left_volume=missing[2],
                holds=sum(e["action"] == "WAIT" for e in events),
                actions=dict(Counter(e["action"] for e in events)), full=not unsent)


def score(summary):
    return None if summary["unsent"] else [summary["trips"], sum(summary["waits"]), max(summary["waits"], default=0)]
