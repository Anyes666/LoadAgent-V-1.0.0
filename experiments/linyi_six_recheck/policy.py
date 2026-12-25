"""Two inherited shortlisting mechanisms. The only substitution is the final geometry call."""
from time import perf_counter_ns

from experiments.linyi_floor_check.policy import FloorRule
from experiments.linyi_joint_check.policy import Rule, Ticket
from experiments.linyi_loading_check.integration import CheckedG1
from experiments.linyi_public_fifo.inputs import DAY, require


class VerifiedRule(Rule):
    geometry = CheckedG1.geometry


class VerifiedFloor(FloorRule):
    geometry = CheckedG1.geometry


def make_rule(arm, vehicle, kinds, clock, budget, journal):
    require(arm in ("V0", "F0", "G0", "V1", "F1", "G1"), "unsupported rule")
    rule = (VerifiedFloor if arm[0] == "F" else VerifiedRule)(arm, vehicle, kinds, clock)
    rule.limit = budget
    rule.log = []
    rule.journal = journal
    return rule


def simulate(arm, case, scans, days, clock, budget, journal):
    """Only already registered shipments enter the online queue."""
    require(len(scans) == len(case.customers) and list(scans) == sorted(scans), "calendar")
    rule = make_rule(arm, case.vehicle, case.kinds, clock, budget, journal)
    remaining = case.count
    queue, events = [], []
    seen = dock_free = 0
    for tick in range(0, days*DAY+clock["due"], clock["step"]):
        while seen < len(scans) and scans[seen] <= tick:
            job = seen+1
            queue.append(Ticket(job, scans[seen], case.customers[job], *case.ledger[job]))
            seen += 1
        journal("slot_start", tick//clock["step"])
        before = perf_counter_ns()
        event = rule.decide(queue, tick, remaining, dock_free)
        event["ns"] = perf_counter_ns()-before
        if event["sent"]:
            remaining -= 1
            dock_free = event["exit"]
            sent = set(event["sent"])
            queue = [v for v in queue if v.number not in sent]
        events.append(event)
        journal("event", event)
    require(seen == len(scans), "short observation")
    return events, rule.log
