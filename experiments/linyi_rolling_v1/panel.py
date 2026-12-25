"""Run or audit the four-arm replay. Historical decisions never enter Policy."""
from collections import Counter
from hashlib import sha256
from math import ceil
import json

from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_public_fifo.run import write
from experiments.linyi_six_recheck.journal import journal, read_trace
from experiments.linyi_six_recheck.run import check_queries, execution_order
from experiments.linyi_wait_mechanism.inputs import verify_reference
from . import effects
from .hands import public_action
from .review import validate
from .simulation import ledger, simulate

INVARIANT_FIELDS = ("slot", "action", "head", "ready", "pending", "budget", "sent", "exit", "dock", "layout")


def identical_execution(a, b):
    return all(_same_record(a.get(name), b.get(name)) for name in INVARIANT_FIELDS)


def first_change(source, target):
    require(len(source) == len(target), "different clock")
    for x, y in zip(source, target):
        if not identical_execution(x, y):
            return dict(slot=x["slot"], before=x["action"], after=y["action"],
                        old_sent=x["sent"], new_sent=y["sent"])
    return None


def invariance(g1, t0):
    allowed = [e["slot"] for e in g1 if e["action"] == "WAIT" and len(e["forecast"]) < e["ready"]+e["pending"]]
    change = first_change(g1, t0)
    if change:
        require(change["slot"] in allowed and change["before"] == "WAIT"
                and change["after"] == "SEND", "T0 violates first-divergence theorem")
    return dict(openings=allowed, change=change)


def _record(case, scans, days, clock, rows, queries, is_archive=False):
    stats = ledger(case, scans, days, clock, rows)
    meter = Counter()
    for e in rows:
        meter.update(e.get("meter", {}))
    qtime = sum(q["ns"] for q in queries)
    unknown = sum(q["result"]["verdict"] == "UNRESOLVED" for q in queries)
    require(all(type(e["ns"]) is int and e["ns"] >= 0 for e in rows)
            and all(type(q["ns"]) is int and q["ns"] >= 0 for q in queries), "invalid times")
    if not is_archive:
        require(meter["checks"] == len(queries) and meter["geometry_ns"] == qtime
                and meter["logical"] == meter["hits"]+len(queries)
                and meter["unknown"] == unknown, "incorrect query journal")
    peak = max(e.get("meter", {}).get("extra", 0) for e in rows)
    stats.update(unknown=unknown, fallback=sum(e.get("fallback") == "CAP" for e in rows),
                 incomplete=sum(e.get("fallback") == "INCOMPLETE" for e in rows),
                 queries=len(queries), geometry_ns=qtime, decision_ns=sum(e["ns"] for e in rows),
                 extra_peak=peak, extra_total=meter["extra"], cached=meter["hits"], logical=meter["logical"],
                 alternative=sum(bool(e.get("alt")) for e in rows),
                 swaps=sum(e.get("choice") == "S1" for e in rows),
                 active=sum(e["action"] in ("SEND", "WAIT") for e in rows),
                 branches=sum(bool(e.get("paths")) for e in rows),
                 sent_manifest_sha256=sha256(json.dumps([(e["slot"], e["sent"], e.get("exit"))
                                              for e in rows if e["sent"]]).encode()).hexdigest())
    return stats


def _public(record):
    return {k:v for k,v in record.items() if k != "waits"}


def one(case, scans, days, clock, arm, key, limit, cap, folder, fingerprints, replay=False):
    if not replay:
        with journal(folder/"traces"/f"{key}_{arm}.jsonl.gz") as emit:
            events = simulate(case, scans, days, clock, arm, emit, limit, cap)
    ev, logs = read_trace(folder, key, arm, scans, clock["step"])
    if not replay:
        require(_same_record(events, ev), "journal round trip")
    check_queries(int(key[:-1]), logs, fingerprints)
    checked = validate(case, scans, days, clock, arm, ev, logs, limit, cap)
    stats = _record(case, scans, days, clock, ev, logs)
    require(all(stats[k] == v for k, v in checked.items()), "inconsistent service")
    require(not stats["late"] and stats["trips"] <= case.count and len(stats["waits"]) == 60
            and stats["used_boxes"]+stats["left_boxes"] == 400, "incomplete ledger")
    require(cap is None or stats["extra_peak"] <= cap, "cap exceeded")
    return ev, stats


def _timing(rows):
    if not rows:
        return None
    values = sorted(rows)
    n = len(values)
    return dict(slots=n, total_ns=sum(rows), mean_ns=sum(rows)/n,
                median_ns=(values[(n-1)//2]+values[n//2])/2, p95_ns=values[ceil(n*.95)-1], max_ns=max(values))


def _control_match(ev, old, arm):
    require(len(ev) == len(old), "historical coverage")
    for a, b in zip(ev, old):
        require(_same_record(public_action(a), public_action(b)), f"archived {arm} mismatch at {a['slot']}")


def _window(rolling, anchor, actions):
    result = invariance(anchor, rolling["T0"])
    result["comparisons"] = {a+"_"+b:first_change(rolling[a] if a != "G1" else anchor, rolling[b])
                             for a, b in (("G0","P"),("G0","T0"),("P","J0"),("T0","J0"),("G1","J0"))}
    for arm in ("G0", "P", "T0", "J0"):
        for e in rolling[arm]:
            actions[arm].update([e["choice"]])
    return result

def run_panel(inputs, old_cfg, prior, old_root, budget, cfg, mode, out, log, mark):
    pilot = mode == "pilot"
    require(pilot or mode == "main", "panel stage")
    keys = cfg["pilot"] if pilot else sorted(inputs)
    arms = cfg["pilot_arms"] if pilot else cfg["arms"]
    (out/"traces").mkdir()
    if not pilot:
        (out/"limited"/"traces").mkdir(parents=True)
    clock = cfg["clock"]
    cap = cfg["additional_checks_per_tick"]
    results, tables, bounded = {}, {}, {}
    changes, fingerprints = {}, {}
    actions = {a:Counter() for a in cfg["arms"]}
    times = {a:[] for a in arms}
    active = {a:[] for a in arms}
    affected = []
    files = sorted({key[:-1] for key in inputs})
    expected = {}
    with (out/"progress.jsonl").open("x", encoding="utf-8", newline="\n") as progress:
        for index, key in enumerate(keys, 1):
            case, scans, days = inputs[key]
            ordered = execution_order(arms, files.index(key[:-1]), int(key.endswith("B")))
            rolls, scores = {}, {}
            expected[key] = ordered
            for arm in ordered:
                mark("compute and independently review "+key+" "+arm)
                rows, stats = one(case, scans, days, clock, arm, key, budget, None, out, fingerprints)
                rolls[arm], scores[arm] = rows, stats
                times[arm].extend(e["ns"] for e in rows)
                active[arm].extend(e["ns"] for e in rows if e["action"] in ("SEND", "WAIT"))
                progress.write(json.dumps(dict(key=key, arm=arm, **_public(stats)), sort_keys=True)+"\n")
                progress.flush()
            # No policy has access to the source judgments or verdict registry.
            mark("reconcile controls "+key)
            for ref in ("G0", "G1"):
                events, trial = verify_reference(case, scans, key, ref, old_cfg, old_root, prior, budget)
                check_queries(int(key[:-1]), trial, fingerprints)
                if ref in rolls:
                    _control_match(rolls[ref], events, ref)
                if ref == "G1":
                    anchor = events
                    if not pilot:
                        scores["G1"] = _record(case, scans, days, clock, anchor, trial, True)
            changes[key] = _window(rolls, anchor, actions)
            tables[key] = scores
            if not pilot:
                bounded[key] = scores.copy()
                for arm in ordered:
                    if scores[arm]["extra_peak"] > cap:
                        mark("supplemental cap "+key+" "+arm)
                        lim, alt = one(case, scans, days, clock, arm, key, budget,
                                       cap, out/"limited", fingerprints)
                        require(alt["fallback"] > 0, "missing binding cap")
                        affected.append(dict(key=key, arm=arm, first_change=first_change(rolls[arm], lim),
                                             counts=_public(alt)))
                        bounded[key][arm] = alt
            results[key] = {k:_public(v) for k, v in scores.items()}
            log(f"{mode} {index}/{len(keys)} {key} | "
                + " ".join(a+"="+str(scores[a]["trips"])+"/"+str(len(scores[a]["unsent"])) for a in (*cfg["arms"],"G1"))
                + " (trips/unsent) | distinct audited manifests "+str(len(fingerprints)))
    mark("panel accounting")
    write(out/"results.json", results)
    write(out/"first_changes.json", changes)
    write(out/"order.json", expected)
    invariants = [k for k,v in changes.items() if not v["openings"]]
    displaced = [k for k,v in changes.items() if v["change"]]
    ntraces = len(list((out/"traces").glob("*.jsonl.gz")))
    summary = dict(new_traces=ntraces, controls=2*len(keys), distinct_manifests=len(fingerprints),
                   combinations=len(keys), actions=actions, must_unmodified=invariants,
                   t0_diverged=displaced, timing={a:dict(all_slots=_timing(times[a]), active=_timing(active[a]))
                                                 for a in arms}, cap_runs=len(affected))
    require(ntraces == len(keys)*len(arms), "wrong panel size")
    if pilot:
        require(ntraces == 25 and {"413A","444B","366A"} <= set(invariants)
                and "475A" not in invariants, "pilot invariance controls")
        require(results["413A"]["G1"]["trips"] == 8 and results["444B"]["G1"]["full"]
                and results["444B"]["G1"]["trips"] == 10 and results["444B"]["G0"]["unsent"]
                and not results["366A"]["G0"]["full"], "legacy positive/negative witnesses")
    else:
        require(ntraces == cfg["main_trajectories"] and len(keys) == cfg["anchor_trajectories"]
                and sum(map(len,times.values())) == 8640 and len(invariants) == 68
                and sum(len(v["openings"]) for v in changes.values()) == 13, "scope/invariance")
        require({k for k in keys if results[k]["G0"]["full"]} == effects.HISTORICAL_COMMON
                and {k for k in keys if results[k]["G1"]["full"]} == effects.HISTORICAL_G1, "changed controls")
        write(out/"limited"/"affected.json", affected)
        require(len(list((out/"limited"/"traces").glob("*.jsonl.gz"))) == len(affected), "cap coverage")
        for name, panel in (("analysis",tables), ("cap_analysis",bounded)):
            (out/name).mkdir()
            effects_summary = effects.analyze(panel, out/name)
            summary[name] = dict(gates=effects_summary["all"]["gates"],
                                 services=effects_summary["all"]["service_by_method"])
    write(out/"summary.json", summary)
    return summary
