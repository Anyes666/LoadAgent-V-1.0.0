"""Paired, serial G1 and E1 decisions. T0 and all source labels stay outside the driver."""
from collections import Counter
import json

from experiments.linyi_public_fifo.inputs import ROOT, read, require
from experiments.linyi_public_fifo.run import write
from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_rolling_v1.hands import public_action
from experiments.linyi_rolling_v1.panel import _record, _public, _timing
from experiments.linyi_rolling_v1.review import validate as review_previous
from experiments.linyi_six_recheck.journal import read_trace
from experiments.linyi_six_recheck.run import execution_order, check_queries
from experiments.linyi_wait_mechanism.inputs import verify_reference
from . import effects
from .policy import PHASES, PARTS
from .replay import one


def check_prefix(g1, e1):
    require(len(g1)==len(e1), "uneven replay")
    for index, (g,e) in enumerate(zip(g1,e1)):
        require(g["slot"]==e["slot"]==index and
                all(_same_record(g[k],e[k]) for k in ("budget","ready","pending","head","certified",
                                                      "forecast","screen")), "different common history")
        if not _same_record(public_action(g), public_action(e)):
            require(g["action"]=="WAIT" and e["action"]=="SEND" and e["why"]=="EARLY"
                    and e["sent"]==e["certified"] and e["forecast"] and e["screen"]["bounds"]
                    and len(g["forecast"]) < g["ready"]+g["pending"], "invalid earliest deviation")
            return index
    return None


def verify_anchors(inputs, key, events, source, previous, budget, registry, results):
    case, scans, days = inputs
    old_cfg, stats, origin = source
    anchor, old_q = verify_reference(case, scans, key, "G1", old_cfg, origin, stats, budget)
    check_queries(int(key[:-1]),old_q,registry)
    require(_same_record(list(map(public_action,anchor)),list(map(public_action,events["G1"]))),
            "G1 historical control drift")
    clock = old_cfg["clock"]
    t0, q = read_trace(previous,key,"T0",scans,clock["step"])
    check_queries(int(key[:-1]),q,registry)
    checked = review_previous(case,scans,days,clock,"T0",t0,q,budget,None)
    score = _record(case,scans,days,clock,t0,q)
    require(_same_record(_public(score),results[key]["T0"])
            and all(_same_record(score[k],v) for k,v in checked.items()), "T0 historical control drift")
    return t0,score


def timing(events):
    phases = {name: {k:sum(e["timing"][name][k] for e in events) for k in (*PARTS,"total_ns")}
              for name in PHASES}
    extra = sum(e["timing"]["overhead_ns"] for e in events)
    shots = [e["ns"] for e in events]
    require(sum(shots)==extra+sum(z["total_ns"] for z in phases.values()), "time balance")
    counts = Counter()
    for e in events:
        counts.update(e["meter"])
    return dict(all_slots=_timing(shots), active=_timing([e["ns"] for e in events
                if e["action"] in ("WAIT","SEND")]), eligible=_timing([e["ns"] for e in events if e["forecast"]]),
                stages_ns=phases, overhead_ns=extra, calls=dict(counts),
                extra_peak=max(e["meter"].get("extra",0) for e in events),
                decisions=dict(Counter(e["why"] for e in events)))


def compute(out, cfg, panel, log, mark):
    items, old_cfg, old_stats, origin, budget = panel
    clock = old_cfg["clock"]
    previous = (ROOT/cfg["main"]).parent
    results = read(previous/"results.json")
    require(origin==(ROOT/cfg["g1"]).parent and set(items)==set(results), "reference scope")
    arms = cfg["arms"]
    groups, schedule, differences, registry = {}, {}, {}, {}
    files = sorted({k[:-1] for k in items})
    profiles = {a:[] for a in arms}
    (out/"traces").mkdir()
    with (out/"progress.jsonl").open("x",encoding="utf-8",newline="\n") as progress:
        for i, key in enumerate(sorted(items),1):
            mark("paired dispatch "+key)
            events, scores = {}, {}
            schedule[key] = execution_order(arms,files.index(key[:-1]),int(key.endswith("B")))
            for arm in schedule[key]:
                rows, stat = one(out,key,arm,items[key],clock,budget,cfg["cap"],registry)
                events[arm], scores[arm] = rows, stat
                require(stat["used_boxes"]+stat["left_boxes"]==400 and len(stat["waits"])==60,
                        "incomplete order account")
                profiles[arm].extend(rows)
                progress.write(json.dumps(dict(key=key,arm=arm,**_public(stat)),sort_keys=True)+"\n")
                progress.flush()
            t0, scores["T0"] = verify_anchors(items[key],key,events,(old_cfg,old_stats,origin),
                                              previous,budget,registry,results)
            first = check_prefix(events["G1"],events["E1"])
            differences[key] = dict(first=first, eligible=[e["slot"] for e in events["G1"] if e["forecast"]],
                early=[e["slot"] for e in events["E1"] if e["why"]=="EARLY"],
                first_t0=next((j for j,(e,z) in enumerate(zip(events["G1"],t0))
                               if not _same_record(public_action(e),public_action(z))),None))
            groups[key] = scores
            log(f"paired {i}/{len(items)} {key} | "+" ".join(
                f"{a}={scores[a]['trips']}/{len(scores[a]['unsent'])}" for a in arms)
                + " (trips/unsent) | distinct audited lists "+str(len(registry)))
    mark("paired service, timing and robustness")
    require(len(groups)==80 and len(list((out/"traces").glob("*.jsonl.gz")))==160
            and all(len(profiles[a])==2160 for a in arms)
            and Counter(o[0] for o in schedule.values())=={"G1":40,"E1":40}
            and sum(len(g["eligible"]) for g in differences.values())==71
            and sum(g["first_t0"] is not None for g in differences.values())==12,
            "scope or replay order")
    write(out/"order.json",schedule)
    write(out/"differences.json",differences)
    write(out/"results.json",{k:{a:_public(v) for a,v in record.items()} for k,record in groups.items()})
    folder = out/"analysis"
    folder.mkdir()
    evidence = effects.analyze(groups, folder)
    summary = dict(samples=len(groups),new_traces=160,old_anchors=160,distinct_manifests=len(registry),
                   timing={arm:timing(profiles[arm]) for arm in arms},
                   changed=[k for k,v in differences.items() if v["first"] is not None],
                   primary_service=evidence["all"]["service"]["G1_E1"],
                   primary_gate=evidence["all"]["gates"]["G1_E1"],
                   clean_gate=evidence["clean"]["gates"]["G1_E1"])
    write(out/"summary.json",summary)
    return summary
