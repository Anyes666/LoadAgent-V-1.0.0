"""Fixed-list audit after a sealed six-arm batch. Never choose a new departure."""
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
import platform
import shutil
import sys
import traceback

import ortools

from experiments.linyi_loading_check.integration import trial
from experiments.linyi_public_fifo.inputs import ROOT, digest, require, read
from experiments.linyi_public_fifo.run import files, git, now, write
from .inputs import HERE, pin, frozen
from .journal import read_trace

BATCH = "artifacts/linyi_six_recheck/RUN_20261217_020154_six"
PIN = "1c3869a2295654ffc062f4b1cedc2f6df9a3c7d82b1c2bdea5b85e02f2a3d796"
PLAN = dict(scope="all actual wait forecasts and the longest eligible consecutive prefix on each final booked call",
            limit="no other order sets, no dispatch, one 1.1 check per missing manifest",
            lookup="first reuse identical 1.1 results from frozen traces. Solve only unobserved diagnostic manifests.",
            timing="freeze all history through the final call time, no rebooking, no change to recorded outcomes")
COMMAND = "python -B -X utf8 -m experiments.linyi_six_recheck.diagnose"


def lookup_requests(events, case, scans, clock):
    """Generate diagnostic one-step questions. No actual decision is replaced."""
    used = set()
    for e in events:
        if e["action"] == "WAIT":
            require(e["forecast"] and not e["sent"], "missing wait target")
            yield "forecast", e, e["forecast"]
        if e["sent"] and e["budget"] == 1:
            tick = e["slot"]*clock["step"]
            ready = [i for i in sorted(case.customers) if i not in used and scans[i-1]+clock["ready"] <= tick]
            require(ready and set(e["sent"]) <= set(ready), "bad terminal call")
            yield "terminal", e, ready
        used.update(e["sent"])


def prefix(ready, case, scans, start, clock, find):
    """Longest prefix with a witness at the same slot. Unknown is never proof of an upper bound."""
    checked, uncertain = [], []
    for size in range(len(ready), 0, -1):
        order = ready[:size]
        finish = start+clock["work"]+clock["each"]*sum(case.ledger[i][0] for i in order)
        if finish > min(scans[i-1] for i in order)+clock["due"]:
            checked.append([size, "DEADLINE", "clock"])
            continue
        reason, source = find(order)
        checked.append([size, reason, source])
        if reason == "UNRESOLVED":
            uncertain.append(size)
        if reason == "PLACED":
            return dict(prefix=order, checks=checked, unknown_larger=uncertain, exit=finish)
    return dict(prefix=[], checks=checked, unknown_larger=uncertain, exit=None)


def main():
    require(Path.cwd() == ROOT and len(sys.argv) == 1, "run at workbench root without arguments")
    cfg = pin()
    prior = ROOT/BATCH
    start = now()
    tag = start.strftime("RUN_%Y%m%d_%H%M%S_diagnose")
    out, n = prior.parent/tag, 1
    while out.exists():
        n += 1
        out = prior.parent/f"{tag}_{n:02d}"
    out.mkdir(parents=True)
    print(out.name, flush=True)
    m = dict(run_id=out.name, started_at=start.isoformat(), mode="POSTHOC_FIXED_LISTS_ONLY",
             algorithm_version=cfg["geometry"], strategy_id=None, strategy_version=None, scheduling_runs=0,
             business_rules=cfg["rules"], supply="same history, same last slot, no extra trips",
             parameters=dict(plan=PLAN, frozen=cfg), protocol_hash=digest(HERE/"protocol.md"),
             config_hash=digest(HERE/"design.json"), audit_code_hash=digest(HERE/"diagnose.py"),
             git_commit=git("rev-parse", "HEAD"), git_branch=git("branch", "--show-current"),
             git_dirty=bool(git("status", "--porcelain")), command=COMMAND, cwd=str(ROOT),
             solver={**cfg["solver"], **cfg["budget"]}, random_seed=cfg["budget"]["seed"],
             data_hash={"six":dict(reference=BATCH+"/manifest.json", sha256=PIN, source="frozen replay")},
             environment=dict(python=platform.python_version(), os=platform.platform(), ortools=ortools.__version__),
             stage="snapshot", status="PARTIAL", exit_code=None, formal_optimization=False,
             business_accepted=False, enterprise_or_live_changes=False)
    write(out/"manifest.json",m)
    try:
        require(digest(prior/"manifest.json") == PIN, "parent changed")
        parent = read(prior/"manifest.json")
        require(parent["exit_code"] == 0 and parent["new_verified"] == 480 and parent["parameters"] == cfg
                and parent["status"] == "SUCCESS" and parent["environment"] == m["environment"], "batch status")
        require(all(digest(prior/p) == h for p,h in parent["outputs"].items())
                and files(prior/"source") == parent["source_hashes"], "parent integrity")
        source_paths = list(parent["source_hashes"])+[(HERE/"diagnose.py").relative_to(ROOT).as_posix(),
                                                       "tests/test_linyi_six_diagnose.py",
                                                       (HERE/"metrics.py").relative_to(ROOT).as_posix(),
                                                       "tests/test_linyi_six_metrics.py"]
        for p in source_paths:
            target = out/"source"/p
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT/p, target)
        m["source_hashes"] = files(out/"source")
        require(all(m["source_hashes"][p] == h for p,h in parent["source_hashes"].items()), "checker drift")
        m["stage"] = "inputs"
        inputs = {}
        cases, clocks, _, screen, _, _, budget = frozen(cfg, inputs)
        require(parent["data_hash"] == inputs and cfg["budget"] == asdict(budget), "data or budget drift")
        m["data_hash"].update(inputs)
        clock = cfg["clock"]
        known, tasks = {}, []
        for key in sorted(screen):
            num, scans = int(key[:3]), clocks[key[3]]
            for arm in cfg["display"]:
                events, log = read_trace(prior, key, arm, scans, clock["step"])
                for row in log:
                    k = num, tuple(row["tickets"])
                    reason = row["result"]["reason"]
                    require(known.setdefault(k,reason) == reason, "different frozen check")
                for label, event, order in lookup_requests(events, cases[num], scans, clock):
                    tasks.append((key, arm, label, event, order))
        require(len(known) == parent["distinct_queries"], "archive coverage")
        m.update(stage="diagnose", tasks=len(tasks), recorded_unique=len(known))
        write(out/"manifest.json", m, "w")
        added, tally = {}, Counter()
        with (out/"questions.jsonl").open("x", encoding="utf-8", newline="\n") as f, \
                (out/"supplement.jsonl").open("x", encoding="utf-8", newline="\n") as extra:
            for key, arm, kind, event, seq in tasks:
                num = int(key[:3])
                case, scans = cases[num], clocks[key[3]]

                def find(order):
                    k = num, tuple(order)
                    if k in known:
                        return known[k], "archived"
                    if k not in added:
                        row = trial(case, order, budget)
                        added[k] = row["result"]["reason"]
                        extra.write(json.dumps(dict(number=num, **row))+"\n")
                        extra.flush()
                    return added[k], "posthoc"

                q = dict(key=key, arm=arm, kind=kind, slot=event["slot"], tickets=seq)
                if kind == "forecast":
                    reason, origin = find(seq)
                    require(arm != "G1" or (reason, origin) == ("PLACED", "archived"), "G1 forecast")
                    q.update(reason=reason, origin=origin)
                else:
                    q.update(prefix(seq, case, scans, event["dock"], clock, find))
                f.write(json.dumps(q)+"\n")
                f.flush()
                tally[kind] += 1
        require(tally["forecast"] == parent["tally"]["holds"], "wait coverage")
        require(all(digest(ROOT/p) == h for p,h in m["source_hashes"].items()), "source drift")
        require(digest(prior/"manifest.json") == PIN, "parent drift")
        m.update(status="SUCCESS", exit_code=0, stage="verified", coverage=dict(tally),
                 additional_checks=len(added), additional_reasons=dict(Counter(added.values())))
        print(m["coverage"], m["additional_checks"], m["additional_reasons"])
    except BaseException as exc:
        m.update(status="FAILED", exit_code=1, error=type(exc).__name__,
                 missing="remaining diagnostic questions and/or integrity checks",
                 frames=[(Path(e.filename).name,e.lineno) for e in traceback.extract_tb(exc.__traceback__)])
        raise
    finally:
        m["finished_at"] = now().isoformat()
        m["outputs"] = {p.name:digest(p) for p in out.iterdir() if p.is_file() and p.name != "manifest.json"}
        write(out/"manifest.json", m, "w")


if __name__ == "__main__":
    main()
