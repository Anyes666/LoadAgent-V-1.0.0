"""Append-only transcripts with independent replay and per-manifest consistency checks."""
from collections import Counter
from math import prod
import gzip
import json

from experiments.linyi_early_dispatch import replay as legacy
from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_rolling_v1.hands import public_action
from experiments.linyi_rolling_v1.panel import _record
from experiments.linyi_six_recheck.journal import journal, parse
from experiments.linyi_six_recheck.run import check_queries
from .policy import simulate
from .review import validate


def _records(f):
    slot = None
    for line in f:
        tag, data = json.loads(line)
        if tag == "slot_start":
            slot = data
        if tag == "candidate":
            require(type(data["slot"]) is int and data["slot"] == slot and data["phase"] in
                    (*legacy.QUERY_PHASES, "exchange"), "certificate boundary")
        yield tag, data


def one(out, key, arm, inputs, c, budget, cap, registry=None, *, replay=False):
    case, scans, days = inputs
    path = out/"traces"/f"{key}_{arm}.jsonl.gz"
    if not replay:
        with journal(path) as emit:
            original = simulate(case, scans, days, c, arm, emit, budget, cap)
    with gzip.open(path, "rt", encoding="utf8") as f:
        events, records = parse(_records(f), scans, c["step"])
    if not replay:
        require(_same_record(events, original), "event stream changed")
    check = validate(case, scans, days, c, arm, events, records, budget, cap)
    stats = _record(case, scans, days, c, events, records)
    require(all(_same_record(stats[k], v) for k,v in check.items())
            and stats["extra_peak"] <= cap and not stats["late"] and stats["trips"] <= case.count,
            "independent ledger disagreement")
    if registry is not None:
        check_queries(int(key[:-1]), records, registry)
    stats.update(eligible=sum(bool(e["forecast"]) for e in events),
                 touches=sum(e["meter"].get("touches", 0) for e in events),
                 branches=sum(bool(e["exchange"]["trials"]) or bool(e["base"]["paths"]) for e in events),
                 alternative=sum(len(e["exchange"]["trials"]) > 1 for e in events),
                 exchanged=dict(Counter(e["exchange"]["reason"] for e in events)),
                 exchange_lookups=sum(e["exchange"]["meter"].get("checks", 0) for e in events),
                 base_why=dict(Counter(e["base"]["why"] for e in events)))
    return events, stats


def legacy_control(root, key, arm, inputs, c, budget, cap, registry):
    return legacy.one(root, key, arm, inputs, c, budget, cap, registry, readonly=True)


def match_old(old, new):
    require(_same_record([public_action(e) for e in old], [public_action(e) for e in new]),
            "archived baseline release drift")


def first_change(left, right):
    require(len(left) == len(right), "calendar mismatch")
    for a,b in zip(left, right):
        if not _same_record(public_action(a), public_action(b)):
            require(all(_same_record(a[k], b[k]) for k in (
                "slot","head","budget","ready","pending","certified","forecast")), "divergent shared state")
            return a["slot"]
    return None


def utilization(case, events):
    for e in events:
        if e["sent"]:
            stats = e["stats"]
            yield [stats["mass100"]/case.vehicle.payload100, stats["volume"]/prod(case.vehicle[:3]),
                   stats["floor"]/prod(case.vehicle[:2])]
