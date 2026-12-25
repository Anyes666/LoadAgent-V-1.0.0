"""Isolated 472B smoke test. The public policy methods are inherited unchanged."""
from dataclasses import asdict
from time import perf_counter_ns
from types import FunctionType

from experiments.linyi_floor_check.inputs import protected
from experiments.linyi_floor_check.review import review, _same_record
from experiments.linyi_joint_check.policy import Rule, Ticket, ids
from experiments.linyi_public_fifo.inputs import DAY, Order, require
from experiments.linyi_public_fifo.verify import check_layout, reproduce

from .checker import check, Result


def audit_result(case, seq, result, budget):
    """Compare with legacy arithmetic and independently check all reported positions."""
    status, stats, positions = reproduce(case, seq)
    require(_same_record(result.stats, stats), "changed cargo totals")
    code, _, boxes = result.contract()
    phases = result.stages
    require(type(phases) is dict and all(key in ("BLOCKS", "SKYLINE", "RESTART", "DEEP")
            and type(n) is int and n >= 0 for key, n in phases.items()), "invalid search stages")
    require(type(result.nodes) is int and sum(phases.values()) == result.nodes <= budget.max_nodes
            and phases.get("BLOCKS", 0) <= 65536 and phases.get("SKYLINE", 0) <= 34816
            and phases.get("RESTART", 0) <= 81920 and phases.get("DEEP", 0) <= 262144
            and (stats["columns"] > 10 or result.nodes <= 8192), "node budget")
    require(type(result.solver) is dict, "solver details")
    if result.method == "CP_SAT":
        require(status == "UNRESOLVED", "solver on old conclusive result")
        allowed = {"PLACED": ("FEASIBLE", "OPTIMAL"), "INFEASIBLE": ("INFEASIBLE",),
                   "UNRESOLVED": ("UNKNOWN",)}
        if budget.deterministic_limit == 0:
            require(result.verdict == "UNRESOLVED" and result.solver == {"status": "DISABLED"},
                    "solver disabled")
        else:
            detail = result.solver
            require(detail.get("status") in allowed[result.verdict]
                    and all(type(detail.get(k)) is int and detail[k] >= 0 for k in ("branches", "conflicts"))
                    and type(detail.get("deterministic")) is float and 0 <= detail["deterministic"] < float("inf"),
                    "missing or inconsistent solver evidence")
    else:
        require(not result.solver, "spurious solver evidence")
    if status != "UNRESOLVED":
        require(code == status and _same_record(positions, boxes), "original decision or placement changed")
        require(result.verdict == ("PLACED" if status == "PLACED" else "INFEASIBLE")
                and result.method == ("ORIGINAL" if status == "PLACED" else "BOUND")
                and not phases, "unexpected retry")
    elif result.method != "CP_SAT":
        require(result.verdict == "PLACED" and phases and next(reversed(phases)) == result.method
                and phases[result.method] > 0, "invalid constructive witness")
    elif result.verdict == "INFEASIBLE":
        require(result.reason == "NO_PACKING", "negative without evidence")
    if result.verdict == "PLACED":
        check_layout(case, seq, boxes)
        require(len(boxes) == stats["boxes"] and sum(p[5] == 0 for p in boxes) == stats["columns"]
                and sum(p[6]*p[7] for p in boxes if p[5] == 0) == stats["floor"], "floor or count")
    else:
        require(code != "PLACED" and boxes is None, "release without coordinates")
    return status


def trial(case, seq, budget):
    jobs = [Order(i, 0, case.customers[i]) for i in seq]
    start = perf_counter_ns()
    result = check(jobs, case.kinds, case.vehicle, budget)
    elapsed = perf_counter_ns()-start
    return dict(tickets=seq, before=audit_result(case, seq, result, budget), result=asdict(result), ns=elapsed)


class CheckedG1(Rule):
    def __init__(self, truck, kinds, clock, budget, journal):
        super().__init__("G1", truck, kinds, clock)
        self.limit = budget
        self.log = []
        self.journal = journal

    def geometry(self, jobs):
        key = ids(jobs)
        if key not in self.trials:
            self.journal("candidate_start", list(key))
            start = perf_counter_ns()
            answer = check(jobs, self.kinds, self.truck, self.limit)
            self.log.append(dict(tickets=list(key), ns=perf_counter_ns()-start, result=asdict(answer)))
            self.journal("candidate", self.log[-1])
            self.trials[key] = answer.contract()
        return self.trials[key]


def validate(case, scans, days, clock, events, log, budget):
    """Supply only prechecked results to an isolated copy of the frozen independent reviewer.

    Its original decision reconstruction, time checks and comparisons are unchanged.
    No global replacement, no policy method calls and no solver calls in this review.
    """
    lookup = {}
    for record in log:
        seq = tuple(record["tickets"])
        require(seq not in lookup and type(record["ns"]) is int and record["ns"] >= 0, "cache journal")
        result = Result(**record["result"])
        audit_result(case, seq, result, budget)
        lookup[seq] = result.contract()
    seen = []

    def recorded(same_case, order):
        require(same_case is case and tuple(order) in lookup, "missing candidate check")
        seen.append(tuple(order))
        return lookup[tuple(order)]

    independent = FunctionType(review.__code__, {**review.__globals__, "reproduce": recorded})
    stats = independent(case, scans, days, clock, "G1", events)
    require(seen == list(lookup), "candidate order or coverage changed")
    return protected(stats)


def replay(case, scans, days, clock, budget, journal):
    require(len(scans) == len(case.customers) and list(scans) == sorted(scans), "clock")
    policy = CheckedG1(case.vehicle, case.kinds, clock, budget, journal)
    queue, events = [], []
    seen = dock_free = 0
    remaining = case.count
    for tick in range(0, days*DAY+clock["due"], clock["step"]):
        while seen < len(scans) and scans[seen] <= tick:
            i = seen+1
            queue.append(Ticket(i, scans[seen], case.customers[i], *case.ledger[i]))
            seen += 1
        journal("slot_start", tick//clock["step"])
        start = perf_counter_ns()
        event = policy.decide(queue, tick, remaining, dock_free)
        event["ns"] = perf_counter_ns()-start
        if event["sent"]:
            remaining -= 1
            dock_free = event["exit"]
            sent = set(event["sent"])
            queue = [job for job in queue if job.number not in sent]
        events.append(event)
        journal('event', event)
    require(seen == len(scans), "clock truncation")
    stats = validate(case, scans, days, clock, events, policy.log, budget)
    slots = {job: e["slot"] for e in events for job in e["sent"]}
    target = [slots.get(i) for i in range(31, 37)]
    unknown = [row["tickets"] for row in policy.log if row["result"]["verdict"] == "UNRESOLVED"]
    counts = {k: sum(r["result"]["verdict"] == k for r in policy.log)
              for k in ("PLACED", "INFEASIBLE", "UNRESOLVED")}
    return dict(events=events, candidates=policy.log, stats=stats, slot_31_to_36=target,
                same_trip_31_to_36=None not in target and len(set(target)) == 1,
                unique_candidates=counts, unresolved_lists=unknown,
                unresolved_attempts=sum(e[k].get("UNRESOLVED", 0) for e in events
                                        for k in ("rejected", "forecast_rejections")))
