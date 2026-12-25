"""Run all arms on the same inputs. No observed outcomes pass to the scheduler."""
from collections import Counter
from itertools import combinations
import json
from math import ceil

from experiments.linyi_public_fifo.inputs import ROOT, require
from experiments.linyi_public_fifo.run import write
from experiments.linyi_rolling_v1.panel import _public, _timing
from experiments.linyi_six_recheck.run import execution_order
from . import effects, replay
from .policy import ARMS, simple_early


def describe(values):
    data = sorted(values)
    if not data:
        return None
    return dict(n=len(data), mean=sum(data)/len(data), minimum=data[0], maximum=data[-1],
                **{"p"+str(p):data[ceil(p*len(data)/100)-1] for p in (10,50,95)})


def _evidence(events):
    opportunities, changed = [], {}
    for arm, rows in events.items():
        for e in rows:
            b = e.get("base",e)
            if b["forecast"]:
                r = simple_early(b)
                strict = r and bool(b["screen"]["bounds"])
                opportunities.append(dict(arm=arm, slot=e["slot"], original=b["why"], ready=b["ready"],
                    left_ready=b["ready"]-len(b["certified"]), simple=r, strict=strict, action=e["action"],
                    quota=e["budget"], first=b["certified"], permit=b["forecast"]))
    for a,b in combinations(ARMS,2):
        j = replay.first_change(events[a],events[b])
        if j is None:
            continue
        left, right = events[a][j], events[b][j]
        if (a,b) in (("G1","G2"),("E1","E2")):
            require(left["action"] == right["action"] == "SEND" and not right["forecast"]
                    and right["choice"] == "S1" and len(left["sent"]) == len(right["sent"])
                    and left["sent"] != right["sent"], "first unexplained swap")
        if (a,b) in (("G1","R"),("G1","E1"),("G2","E2")):
            require(left["action"] == "WAIT" and right["action"] == "SEND"
                    and right["sent"] == left["certified"] and left["forecast"], "first unexplained timing")
        if (a,b) == ("R","E1"):
            require(left["action"] == "SEND" and right["action"] == "WAIT" and right["forecast"],
                    "E1 must imply the simple rule at a common state")
        def detail(e):
            return dict(action=e["action"], sent=e["sent"], original=e.get("base",e)["why"],
                        extra=e.get("exchange",{}).get("reason","BASE"))
        changed[a+"_"+b] = dict(slot=j, before=detail(left), after=detail(right))
    return dict(changed=changed, opportunities=opportunities)


def _summary(rows, utilization):
    values = [v for e in rows for v in [e.get("exchange",{})]]
    query = Counter()
    for e in rows:
        query.update(e["meter"])
    return dict(all=_timing([e["ns"] for e in rows]),
                active=_timing([e["ns"] for e in rows if e["action"] in ("SEND","WAIT")]),
                query=dict(query), peak_extra=max((e["meter"].get("extra",0) for e in rows),default=0),
                examined=sum(bool(x.get("trials")) for x in values),
                trial_lists=sum(len(x.get("trials",[])) for x in values),
                reasons=dict(Counter(x.get("reason","BASE") for x in values)),
                utilization={name:describe([z[i] for z in utilization])
                             for i,name in enumerate(("mass","volume","floor"))})


def compute(out, items, cfg, base, budget, stage, log, mark):
    out.mkdir()
    (out/"traces").mkdir()
    prior = (ROOT/cfg["base_run"]).parent
    arms = list(ARMS) if stage != "dev" else ["R","G2","E2"]
    groups, differences, registry, schedule = {}, {}, {}, {}
    c = base["clock"]
    times = {a:[] for a in arms}
    utilization = {a:[] for a in arms}
    keys = sorted(items)
    numbers = sorted({k[:-1] for k in keys})
    with (out/"progress.jsonl").open("x", encoding="utf8", newline="\n") as stream:
        for i, key in enumerate(keys,1):
            data = items[key]
            case, scans, days = data
            require(len(scans) == cfg["customers"] and sum(b[0] for b in case.ledger.values()) == cfg["boxes"],
                    "input changed")
            scores, events = {}, {}
            schedule[key] = execution_order(arms, numbers.index(key[:-1]), int(key[-1]=="B"))
            for a in schedule[key]:
                mark(out.name+" "+key+" "+a)
                rows,stat = replay.one(out,key,a,data,c,budget,cfg["cap"],registry)
                scores[a],events[a] = stat,rows
                times[a].extend(rows)
                utilization[a].extend(replay.utilization(case,rows))
                stream.write(json.dumps(dict(key=key,arm=a,**_public(stat)),sort_keys=True)+"\n")
                stream.flush()
            if stage in ("dev","pilot"):
                for a in ("G1","E1"):
                    mark("reconcile "+key+" "+a)
                    rows,stat = replay.legacy_control(prior,key,a,data,c,budget,cfg["cap"],registry)
                    if stage == "dev":
                        scores[a],events[a] = stat,rows
                    else:
                        replay.match_old(rows,events[a])
            groups[key] = {a:scores[a] for a in ARMS}
            require(all(s["used_boxes"] + s["left_boxes"] == cfg["boxes"] and
                        len(s["waits"]) == cfg["customers"] and s["trips"]+s["remaining"] == case.count
                        and not s["late"] for s in scores.values()), "material or calendar discrepancy")
            differences[key] = _evidence({a:events[a] for a in ARMS})
            log(f"{out.name} {i}/{len(items)} | {key} audited | {len(registry)} distinct manifests")
    mark(out.name+" paired accounting")
    write(out/"order.json",schedule)
    write(out/"results.json",{k:{a:_public(s) for a,s in v.items()} for k,v in groups.items()})
    write(out/"differences.json",differences)
    n = len(list((out/"traces").glob("*.jsonl.gz")))
    require(n == len(arms)*len(items), "missing traces")
    summary = dict(fresh=n, audited_legacy=2*len(items) if stage in ("pilot","dev") else 0,
                   combinations=len(items), distinct_manifests=len(registry),
                   timing={a:_summary(times[a],utilization[a]) for a in arms})
    if stage == "pilot":
        require(groups["381A"]["G1"]["full"] and not groups["366A"]["G1"]["full"],"legacy polarity")
    else:
        report = out/"analysis"
        report.mkdir()
        result = effects.analyze(groups,report)
        summary["gates"] = result["all"]["gates"]
        summary["service"] = result["all"]["service_by_method"]
        if stage == "dev":
            p = result["all"]["pairs"]["G1_E1"]["all"]
            require(len(p["combinations"]) == 40 and p["trips_by_method"] == {"G1":384,"E1":384}
                    and p["metrics"]["ticket_wait_s"]["total"] == 1213680, "legacy calculation drift")
    write(out/"summary.json",summary)
    return summary
