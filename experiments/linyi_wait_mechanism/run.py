"""Replay one hold at a time under the pinned G1 checker. No training or tuning."""
from collections import Counter
import json
from pathlib import Path
import platform
import shutil
import sys
import traceback

import ortools

from experiments.linyi_public_fifo.inputs import ROOT, digest, require
from experiments.linyi_public_fifo.run import files, git, now, write
from experiments.linyi_floor_check.inputs import protected
from experiments.linyi_floor_check.review import _same_record
from experiments.linyi_six_recheck.journal import journal
from experiments.linyi_six_recheck.run import check_queries

from .inputs import DESIGN, HERE, PROTOCOL, category, inputs, pin, verify_reference
from .replay import replay
from .review import read_branch, validate

COMMAND = "python -B -X utf8 -m experiments.linyi_wait_mechanism.run"


def snapshot(out, previous):
    names = set(previous["source_hashes"])
    names.update((HERE/p).relative_to(ROOT).as_posix() for p in (
        "__init__.py", "design.json", "protocol.md", "inputs.py", "replay.py", "review.py", "run.py"))
    names.update(["tests/test_linyi_wait_mechanism.py", "tests/test_linyi_wait_review.py"])
    folder = out/"source"
    for path in sorted(names):
        target = folder/path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT/path, target)
    hashes = files(folder)
    require(all(digest(ROOT/f) == h for f,h in hashes.items()) and
            all(hashes[f] == h for f,h in previous["source_hashes"].items()), "incorrect snapshot")
    return hashes


def schedule(stats, reference, limits):
    plan = []
    classes = Counter()
    waited = set()
    for k in sorted(stats):
        label = category(stats[k]["G0"], stats[k]["G1"])
        classes[label] += 1
        holds = [e["slot"] for e in reference[k] if e["action"] == "WAIT"]
        require(len(holds) == stats[k]["G1"]["holds"], "unverified wait count")
        for j,t in enumerate(holds, 1):
            plan.append(dict(key=k, ordinal=j, cut=t, label=label, trace=f"{k}_t{t:02d}"))
            waited.add(k)
    require(len(stats) == limits["cases"] and len(waited) == limits["waited_cases"], "case totals")
    require(classes == dict(saving=limits["less_trips"], same_trips=limits["more_wait_same_trips"],
                            unchanged=limits["no_change"], restored=limits["recovered"],
                            both_open=limits["incomplete"]), "baseline classes")
    counts = Counter(row["label"] for row in plan)
    require(len(plan) == len({r["trace"] for r in plan}) == limits["waits"] and
            counts["restored"] == limits["protected_waits"] and
            counts["saving"] + counts["same_trips"] == limits["main_waits"], "intervention coverage")
    return plan, dict(classes)


def main():
    require(Path.cwd() == ROOT and len(sys.argv) == 1, "run at root, without overrides")
    cfg = pin()
    start = now()
    tag = start.strftime("RUN_%Y%m%d_%H%M%S_one_hold")
    out, i = ROOT/"artifacts"/HERE.name/tag, 1
    while out.exists():
        i += 1
        out = out.parent/f"{tag}_{i:02d}"
    (out/"traces").mkdir(parents=True)
    m = dict(run_id=out.name, started_at=start.isoformat(), mode="DIAGNOSTIC_ONE_WAIT_AT_A_TIME",
             git_commit=git("rev-parse","HEAD"), git_branch=git("branch","--show-current"),
             git_dirty=bool(git("status","--porcelain")), command=COMMAND, cwd=str(ROOT),
             parameters=cfg, algorithm_version=cfg["version"], strategy_id="G1",
             strategy_version=cfg["source_design"], business_rules=cfg["rule"], checker=cfg["checker"],
             supply="same one dock, original file K and one call per 4h. Only the selected slot cannot wait.",
             config_hash=DESIGN, protocol_hash=PROTOCOL, random_seed=cfg["budget"]["seed"],
             solver={**cfg["solver"],**cfg["budget"]},
             environment=dict(os=platform.platform(),python=platform.python_version(),ortools=ortools.__version__),
             data_hash={}, source_hashes={}, stage="inputs", status="PARTIAL", exit_code=None,
             verified_original=0, verified_cuts=0, formal_optimization=False, business_accepted=False,
             enterprise_or_live_changes=False, privacy="public ticket sequence and simulated time only, no raw scans")

    def mark(stage):
        m["stage"] = stage
        write(out/"manifest.json", m, "w")

    def log(note):
        with (out/"run.log").open("a", encoding="utf-8") as f:
            f.write(now().isoformat()+" "+note+"\n")
        print(note, flush=True)

    try:
        mark("inputs")
        log(out.name)
        cases,clocks,budget,stats,folder,parent = inputs(cfg, m["data_hash"])
        require(parent["environment"] == m["environment"], "execution environment drift")
        m["vehicles"] = parent["vehicles"]
        m["source_hashes"] = snapshot(out, parent)
        clock, reference, fingerprints = cfg["clock"], {}, {}
        req = cfg["panels"]
        mark("audit originals")
        for k in sorted(stats):
            num, profile = int(k[:3]), k[-1]
            for arm in ("G0","G1"):
                events,candidates = verify_reference(cases[num],clocks[profile],k,arm,cfg,folder,stats,budget)
                check_queries(num, candidates, fingerprints)
                m["verified_original"] += 1
                if arm == "G1":
                    reference[k] = events
        require(m["verified_original"] == req["controls"], "missing reference")
        plan, m["baseline_classes"] = schedule(stats, reference, req)
        m["reference_unique"] = len(fingerprints)
        m["planned"] = len(plan)
        write(out/"plan.json",plan)
        log(f"Audited {m['verified_original']} control traces. Locked {len(plan)} single-occasion replays.")
        tally, distinct, results = Counter(), set(), {}
        with (out/"progress.jsonl").open("x",encoding="utf-8",newline="\n") as progress:
            for j,row in enumerate(plan, 1):
                k, cut, tid = row["key"],row["cut"],row["trace"]
                num, profile = int(k[:3]), k[-1]
                lo, hi = clock["windows"][profile]
                days = hi-lo+1
                case, scans = cases[num], clocks[profile]
                mark("replay "+tid)
                with journal(out/"traces"/(tid+".jsonl.gz")) as emit:
                    new, raw = replay(case,scans,days,clock,cut,budget,emit)
                mark("review "+tid)
                ev, logs, slots = read_branch(out/"traces"/(tid+".jsonl.gz"),scans,clock["step"])
                require(_same_record(ev,new) and _same_record(logs,raw), "journal round trip")
                record = validate(case, scans, days, clock, cut, ev, logs, budget, reference[k], slots)
                require(record["trips"] <= case.count and not record["late"] and
                        record["ontime"]+len(record["unsent"]) == 60 and
                        record["used_boxes"]+sum(case.ledger[t][0] for t in record["unsent"]) == 400, "ledger")
                checked = check_queries(num, logs, fingerprints)
                distinct.update((num,tuple(x["tickets"])) for x in logs)
                results[tid] = protected(record)
                tally.update(traces=1, slots=len(ev), tickets=60, boxes=400, departures=record["trips"],
                             shipped=record["ontime"],unsent=len(record["unsent"]),shipped_boxes=record["used_boxes"],
                             holds=record["holds"],full=int(record["full"]),queries=len(logs),
                             unresolved=checked["verdicts"].get("UNRESOLVED",0))
                progress.write(json.dumps(dict(**row,stats=results[tid],checks=checked,verified_at=now().isoformat()))+"\n")
                progress.flush()
                m["verified_cuts"] = j
                m["tally"] = dict(tally)
                log(f"Verified {tid} | {j}/{len(plan)} | {tally['queries']} geometric queries")
        mark("end checks")
        require(len(results) == len(list((out/"traces").glob("*.jsonl.gz"))) == req["waits"], "incomplete")
        require(tally["tickets"] == tally["shipped"]+tally["unsent"] and tally["boxes"] == 400*req["waits"],
                "summary balance")
        end = {}
        inputs(cfg,end)
        require(end == m["data_hash"] and files(out/"source") == m["source_hashes"] and
                all(digest(ROOT/p) == h for p,h in m["source_hashes"].items()), "input or source drift")
        write(out/"results.json",results)
        m.update(status="SUCCESS", exit_code=0, stage="verified", distinct_checks=len(distinct),
                 distinct_not_in_controls=len(fingerprints)-m["reference_unique"])
        log("All original and single-occasion traces verified. No policy search or adoption.")
    except BaseException as exc:
        m.update(status="FAILED",exit_code=1,error=type(exc).__name__,missing="unverified cuts or final checks",
                 frames=[(Path(v.filename).name,v.lineno) for v in traceback.extract_tb(exc.__traceback__)])
        log(f"Stopped at {m['stage']}: {m['error']} {m['frames']}")
        raise
    finally:
        m["finished_at"] = now().isoformat()
        m["outputs"] = {p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*"))
                        if p.is_file() and p != out/"manifest.json" and out/"source" not in p.parents}
        write(out/"manifest.json",m,"w")


if __name__ == "__main__":
    main()
