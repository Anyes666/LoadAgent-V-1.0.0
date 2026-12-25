"""Carry the closed-loop queue, seal event boundaries and account for non-overlapping times."""
from collections import Counter
import gzip
import json

from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_joint_check.policy import Ticket
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import DAY, require
from experiments.linyi_rolling_v1.panel import _record
from experiments.linyi_rolling_v1.policy import State
from experiments.linyi_rolling_v1.simulation import validate_input
from experiments.linyi_six_recheck.journal import parse, journal
from experiments.linyi_six_recheck.run import check_queries
from .policy import Departure, PHASES, QUERY_PHASES, PARTS


def simulate(case, scans, days, clock, arm, emit, budget=Budget(), cap=128):
    """Expose only the registered, outstanding prefix. The full horizon stays with this driver."""
    validate_input(case, scans, days)
    method = Departure(arm, case.vehicle, case.kinds, clock, limit=budget, cap=cap, journal=emit)
    queue, waited, rows = [], set(), []
    free = seen = 0
    quota = case.count
    for slot, when in enumerate(range(0, days*DAY + clock["due"], clock["step"])):
        while seen < len(scans) and scans[seen] <= when:
            seen += 1
            queue.append(Ticket(seen, scans[seen-1], case.customers[seen], *case.ledger[seen]))
        emit("slot_start", slot)
        event = method.decide(State(tuple(queue), when, quota, free, frozenset(waited)))
        if event["sent"]:
            quota -= 1
            free = event["exit"]
            gone = set(event["sent"])
            queue = [q for q in queue if q.number not in gone]
        elif event["action"] == "WAIT":
            waited.add(event["head"])
        emit("event", event)
        rows.append(event)
    require(seen == len(scans), "clock coverage")
    return rows


def _framed(stream):
    """The old parser checks begin/end delimiters. Also bind each lookup to its source slot."""
    slot = None
    for line in stream:
        tag, data = json.loads(line)
        if tag == "slot_start":
            slot = data
        elif tag == "candidate":
            require(type(data["slot"]) is int and data["slot"] == slot and data["phase"] in QUERY_PHASES,
                    "misplaced geometry record")
        elif tag == "event":
            slot = None
        yield tag, data


def load(path, scans, step):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return parse(_framed(stream), scans, step)


def verify_times(events, records):
    """Check timing identities, not unobservable elapsed durations on a second machine."""
    def duration(t):
        return type(t) is int and t >= 0

    checked, nanos = Counter(), Counter()
    for q in records:
        require(type(q["slot"]) is int and 0 <= q["slot"] < len(events)
                and q["phase"] in QUERY_PHASES and duration(q["ns"]), "bad timing reference")
        key = (q["slot"], q["phase"])
        checked[key] += 1
        nanos[key] += q["ns"]
    for idx, event in enumerate(events):
        t = event["timing"]
        require(type(t) is dict and set(t) == {*PHASES,"overhead_ns"}
                and duration(event["ns"]) and duration(t["overhead_ns"])
                and event["slot"] == idx and set(event["phase_counts"]) == set(QUERY_PHASES),
                "missing phases")
        totals = Counter()
        for phase in PHASES:
            row = t[phase]
            require(set(row) == {*PARTS, "total_ns"} and all(duration(n) for n in row.values())
                    and sum(row[k] for k in PARTS) == row["total_ns"], "stage balance")
            if phase in QUERY_PHASES:
                counts = Counter(event["phase_counts"][phase])
                require(all(duration(n) for n in counts.values())
                        and counts["logical"] == counts["checks"] + counts["hits"]
                        and counts["unknown"] <= counts["touches"] <= counts["unknown"]+counts["hits"]
                        and counts["extra"] == (counts["logical"] if phase in ("early", "hold") else 0)
                        and counts["checks"] == checked[idx,phase]
                        and counts["geometry_ns"] == row["check_ns"] == nanos[idx,phase]
                        and (counts["checks"] or not row["log_ns"]), "per-stage trace")
                totals.update(counts)
            else:
                require(row["other_ns"] == row["total_ns"], "timing leakage")
        require(_same_record(dict(totals), event["meter"])
                and event["ns"] == sum(t[k]["total_ns"] for k in PHASES) + t["overhead_ns"],
                "per-decision balance")
        if not event["paths"] and event["fallback"] != "CAP":
            require(t["early"]["total_ns"] == t["hold"]["total_ns"] == 0, "unrecorded forecast")
    require(len(records) == sum(e["meter"].get("checks",0) for e in events), "query coverage")


def audit(case, scans, days, clock, arm, events, queries, budget, cap):
    from .review import validate
    verify_times(events, queries)
    independent = validate(case, scans, days, clock, arm, events, queries, budget, cap)
    stats = _record(case, scans, days, clock, events, queries)
    require(all(_same_record(stats[k],v) for k,v in independent.items())
            and not stats["late"] and stats["trips"] <= case.count and stats["extra_peak"] <= cap,
            "service discrepancy")
    stats.update(touches=sum(e["meter"].get("touches",0) for e in events),
                 eligible=sum(bool(e["forecast"]) for e in events),
                 decisions=dict(Counter(e["why"] for e in events)))
    return stats


def one(out, key, arm, inputs, clock, budget, cap, registry, *, readonly=False):
    case, scans, days = inputs
    path = out/"traces"/f"{key}_{arm}.jsonl.gz"
    if not readonly:
        with journal(path) as emit:
            original = simulate(case, scans, days, clock, arm, emit, budget, cap)
    events, queries = load(path, scans, clock["step"])
    if not readonly:
        require(_same_record(original, events), "trace serialization")
    stats = audit(case, scans, days, clock, arm, events, queries, budget, cap)
    if registry is not None:
        check_queries(int(key[:-1]), queries, registry)
    return events, stats
