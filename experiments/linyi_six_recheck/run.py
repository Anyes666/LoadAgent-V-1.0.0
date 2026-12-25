"""One pre-registered six-arm replay. All archive and source checks are read-only."""
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
import json
import platform
import shutil
import sys
import traceback

import ortools
from experiments.linyi_floor_check.inputs import protected, trace
from experiments.linyi_floor_check.review import review, _same_record
from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_public_fifo.run import files, git, now, write
from .inputs import HERE, DESIGN, PROTOCOL, frozen, pin
from .journal import journal, read_trace
from .policy import simulate
from .review import validate

COMMAND = "python -B -X utf8 -m experiments.linyi_six_recheck.run"


def execution_order(arms, i, j):
    first = (i+j) % len(arms)
    return arms[first:]+arms[:first]


def without_time(rows):
    return [{k: value for k, value in row.items() if k != "ns"} for row in rows]


def check_reference(cfg, events, log):
    source = read((ROOT/cfg["source"]).parent/"integration.json")
    require(_same_record(without_time(events), without_time(source["events"])) and
            _same_record(without_time(log), without_time(source["candidates"])), "472B G1 identity")


def check_queries(number, log, archive):
    # Post-run only. The archive contains fingerprints, never geometry for a future call.
    counts, methods = Counter(), Counter()
    for row in log:
        key = (number, tuple(row["tickets"]))
        r = row["result"]
        fingerprint = sha256(json.dumps(r, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        require(archive.setdefault(key, fingerprint) == fingerprint, "different answer to identical manifest")
        counts[r["verdict"]] += 1
        methods[r["method"]] += 1
    return dict(verdicts=dict(counts), methods=dict(methods), total=len(log))


def snapshot(out, cfg):
    path = ROOT/cfg["repeat"]
    require(digest(path) == cfg["repeat_sha256"], "source archive")
    paths = set(read(path)["source_hashes"])
    paths.update(p.relative_to(ROOT).as_posix() for p in HERE.iterdir() if p.suffix in (".py", ".md", ".json"))
    paths.update(("tests/test_linyi_six_recheck.py", "tests/test_linyi_six_review.py"))
    for name in sorted(paths):
        target = out/"source"/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT/name, target)
    snapshot_hash = files(out/"source")
    require(all(digest(ROOT/p) == h for p,h in snapshot_hash.items()), "snapshot drift")
    return snapshot_hash


def main():
    require(Path.cwd() == ROOT and len(sys.argv) == 1, "no parameters, use workbench root")
    cfg = pin()
    start = now()
    tag = start.strftime("RUN_%Y%m%d_%H%M%S_six")
    base = ROOT/"artifacts"/HERE.name
    out, n = base/tag, 1
    while out.exists():
        n += 1
        out = base/f"{tag}_{n:02d}"
    (out/"traces").mkdir(parents=True)
    m = dict(run_id=out.name, started_at=start.isoformat(), status="PARTIAL", mode=cfg["mode"],
             git_commit=git("rev-parse","HEAD"), git_dirty=bool(git("status","--porcelain")),
             git_branch=git("branch","--show-current"), command=COMMAND, cwd=str(ROOT), parameters=cfg,
             config_hash=DESIGN, protocol_hash=PROTOCOL, algorithm_version=cfg["version"], strategy_id=cfg["display"],
             strategy_version=cfg["version"], checker=cfg["geometry"], business_rules=cfg["rules"],
             supply="one dock, original file K, one call per four hours, no return",
             random_seed=cfg["budget"]["seed"], solver={**cfg["solver"],**cfg["budget"]},
             environment=dict(os=platform.platform(), python=platform.python_version(), ortools=ortools.__version__),
             data_hash={}, source_hashes={}, stage="snapshot", exit_code=None, archived_verified=0,
             new_verified=0, reference_checked=False, formal_optimization=False, business_accepted=False,
             enterprise_or_live_changes=False, privacy="Controlled paths and clock parameters. No raw IDs or scans. "
             "Only simulated relative slots, public tickets and layouts in trace files.")

    def mark(stage):
        m["stage"] = stage
        write(out/"manifest.json", m, "w")

    def log(note):
        with (out/"run.log").open("a", encoding="utf-8") as f:
            f.write(now().isoformat()+" "+note+"\n")
        print(note, flush=True)

    try:
        mark("snapshot")
        log(out.name)
        m["source_hashes"] = snapshot(out, cfg)
        mark("inputs")
        cases, clocks, old, screen, reference, tags, budget = frozen(cfg, m["data_hash"])
        require(asdict(budget) == cfg["budget"], "checker parameters")
        write(out/"screen.json", screen)
        write(out/"previous_feasibility.json", tags)
        m["vehicles"] = {str(k):dict(vehicle=list(v.vehicle), calls=v.count) for k,v in cases.items()}
        arms, c = cfg["display"], cfg["clock"]
        previous = (ROOT/cfg["original"]).parent
        counts, fingerprints, results = Counter(), {}, {}
        log("Input data, six original rules and 1.1 source hashes verified")
        with (out/"progress.jsonl").open("x", encoding="utf-8", newline="\n") as progress:
            for i,(number,case) in enumerate(sorted(cases.items())):
                for j,profile in enumerate(cfg["profiles"]):
                    key = str(number)+profile
                    results[key] = {}
                    scans = clocks[profile]
                    lo, hi = c["windows"][profile]
                    days = hi-lo+1
                    for arm in execution_order(arms, i, j):
                        mark(f"archived {key} {arm}")
                        old_stats = review(case, scans, days, c, arm, trace(previous, old, key, arm))
                        require(_same_record(protected(old_stats), reference[key][arm]), "archived result drift")
                        m["archived_verified"] += 1
                        mark(f"simulate {key} {arm}")
                        with journal(out/"traces"/f"{key}_{arm}.jsonl.gz") as record:
                            events, queries = simulate(arm, case, scans, days, c, budget, record)
                        mark(f"verify {key} {arm}")
                        saved_events, saved_queries = read_trace(out, key, arm, scans, c["step"])
                        require(_same_record(saved_events, events) and _same_record(saved_queries, queries),
                                "round-trip changed record")
                        stats = validate(case, scans, days, c, arm, saved_events, saved_queries, budget)
                        if key == "472B" and arm == "G1":
                            check_reference(cfg, saved_events, saved_queries)
                            m["reference_checked"] = True
                        require(not screen[key]["hard"] or not stats["full"], "contradicts necessary bound")
                        require(stats["ontime"]+len(stats["unsent"]) == len(case.customers) and stats["late"] == 0,
                                "ticket ledger")
                        require(not stats["full"] or screen[key]["lower"] <= stats["trips"] <=
                                min(case.count, screen[key]["slots"]), "capacity bound")
                        total = sum(v[0] for v in case.ledger.values())
                        require(stats["used_boxes"] + sum(case.ledger[q][0] for q in stats["unsent"]) == total,
                                "box ledger")
                        checks = check_queries(number, saved_queries, fingerprints)
                        results[key][arm] = protected(stats)
                        counts.update(dict(traces=1, slots=len(events), tickets=len(case.customers), boxes=total,
                                           departures=stats["trips"], shipped=stats["ontime"], unsent=len(stats["unsent"]),
                                           shipped_boxes=stats["used_boxes"], holds=stats["holds"], queries=len(queries),
                                           unknown=checks["verdicts"].get("UNRESOLVED",0)))
                        progress.write(json.dumps(dict(key=key, arm=arm, stats=protected(stats), checks=checks,
                                                       verified_at=now().isoformat()),ensure_ascii=False)+"\n")
                        progress.flush()
                        m["new_verified"] += 1
                        m["tally"] = dict(counts)
                    require(set(results[key]) == set(arms), "incomplete arm set")
                    log(f"Verified {key} | {m['new_verified']}/480 traces | {counts['queries']} geometric queries")
        mark("integrity")
        v = cfg["validation"]
        require(m["reference_checked"] and m["archived_verified"] == m["new_verified"] == v["traces"]
                and len(list((out/"traces").glob("*.jsonl.gz"))) == v["traces"]
                and set(results) == set(screen) and all(counts[k] == v[k] for k in ("traces","slots","tickets","boxes")),
                "incomplete coverage")
        require(counts["shipped"]+counts["unsent"] == v["tickets"], "total ledger")
        require(all(digest(ROOT/p) == h for p,h in m["source_hashes"].items()), "changed source at end")
        end_hashes = {}
        frozen(cfg, end_hashes)
        require(end_hashes == m["data_hash"], "changed inputs at end")
        write(out/"results.json", results)
        m.update(distinct_queries=len(fingerprints),
                 complete={arm:sum(r[arm]["full"] for r in results.values()) for arm in arms},
                 status="SUCCESS", exit_code=0, stage="verified")
        log("All 480 new and 480 archived traces independently verified. Research criteria assessed separately.")
    except BaseException as exc:
        m.update(status="FAILED",exit_code=1,error=type(exc).__name__,
                 missing="remaining unverified traces or end checks from recorded stage",
                 frames=[(Path(e.filename).name,e.lineno) for e in traceback.extract_tb(exc.__traceback__)])
        log(f"Stopped at {m['stage']}: {m['error']} {m['frames']}")
        raise
    finally:
        m["finished_at"] = now().isoformat()
        m["outputs"] = {p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*"))
                        if p.is_file() and p != out/"manifest.json" and out/"source" not in p.parents}
        write(out/"manifest.json",m,"w")


if __name__ == "__main__":
    main()
