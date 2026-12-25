"""Counterfactual of one G1 decision. All other calls use the original visible queue rule."""
from time import perf_counter_ns

from experiments.linyi_joint_check.policy import Ticket
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_six_recheck.policy import make_rule


def replay(case, scans, days, clock, cut, budget, record):
    step = clock["step"]
    epochs = range(0, days*DAY+clock["due"], step)
    require(type(cut) is int and 0 <= cut < len(epochs), "one nonnegative cut")
    require(len(scans) == len(case.customers) and list(scans) == sorted(scans), "registration order")
    # No reference events, future target or old placements are given to the rule.
    rule = make_rule("G1", case.vehicle, case.kinds, clock, budget, record)
    events = []
    queue = []
    left = case.count
    seen = dock = 0
    for slot, now in enumerate(epochs):
        while seen < len(scans) and scans[seen] <= now:
            number = seen+1
            queue.append(Ticket(number, scans[seen], case.customers[number], *case.ledger[number]))
            seen += 1
        record("slot_start", slot)
        rule.can_wait = slot != cut
        t0 = perf_counter_ns()
        e = rule.decide(queue, now, left, dock)
        e["ns"] = perf_counter_ns()-t0
        if slot == cut:
            require(e["action"] == "SEND" and e["sent"] and not e["forecast"], "nothing certified at cut")
        if e["sent"]:
            left -= 1
            dock = e["exit"]
            sent = set(e["sent"])
            queue = [ticket for ticket in queue if ticket.number not in sent]
        events.append(e)
        record("event", e)
    require(seen == len(scans), "not all tickets observed")
    return events, rule.log
