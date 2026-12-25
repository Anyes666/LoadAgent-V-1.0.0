"""One F0/F1 pair for each frozen panel entry. Read, never rerun, all earlier trajectories."""
from pathlib import Path
import json
import platform
import shutil
import sys

from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_public_fifo.run import files, git, now, write
from experiments.linyi_joint_check.run import write_events
from .inputs import DESIGN, PROTOCOL, HERE, load_study, protected, trace
from .policy import simulate
from .review import review


def main():
    require(Path.cwd() == ROOT and len(sys.argv) == 1, "no parameters; run in workspace")
    cfg = read(HERE/"design.json")
    start = now()
    name = start.strftime("RUN_%Y%m%d_%H%M%S_floor")
    base = ROOT/"artifacts"/HERE.name
    out, serial = base/name, 1
    while out.exists():
        serial += 1
        out = base/f"{name}_{serial:02d}"
    out.mkdir(parents=True)
    (out/"traces").mkdir()
    m = dict(run_id=out.name, started_at=start.isoformat(), mode=cfg["mode"], status="PARTIAL",
             git_commit=git("rev-parse","HEAD"), git_branch=git("branch","--show-current"),
             git_dirty=bool(git("status","--porcelain")), command="python -B -S -X utf8 -m experiments.linyi_floor_check.run",
             cwd=str(ROOT), parameters=cfg, algorithm_version=cfg["version"], strategy_id=cfg["added"],
             strategy_version=cfg["version"], data_hash={}, config_hash=digest(HERE/"design.json"),
             protocol_hash=digest(HERE/"protocol.md"), business_rules=cfg["rules"], random_seed=None,
             solver="none; deterministic, no cutoff, no tuning, no future data",
             supply="frozen K, 1 dock, one booking per 4-hour epoch, no return",
             environment=dict(platform=platform.platform(),python=platform.python_version(),dependencies="stdlib and local Git"),
             original_verified=0, new_verified=0, formal_optimization=False, business_accepted=False,
             enterprise_or_live_changes=False, source_hashes={}, exit_code=None,
             privacy="Local audit. No row-level scans, enterprise IDs or per-run waiting totals/maxima in added records.")

    def mark(stage):
        m["stage"] = stage
        write(out/"manifest.json",m,"w")

    def log(note):
        print(note,flush=True)
        with (out/"run.log").open("a",encoding="utf-8") as f:
            f.write(now().isoformat()+" "+note+"\n")

    try:
        mark("snapshot")
        log(out.name)
        require(m["config_hash"] == DESIGN and m["protocol_hash"] == PROTOCOL, "unregistered run")
        parent = ROOT/cfg["prior_run"]/"manifest.json"
        require(digest(parent) == cfg["prior_sha256"], "parent")
        paths = [ROOT/p for p in read(parent)["source_hashes"]] + [
            *HERE.glob("*.py"), HERE/"protocol.md", HERE/"design.json", ROOT/"tests/test_linyi_floor_check.py"]
        for path in paths:
            target = out/"source"/path.relative_to(ROOT)
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,target)
        m["source_hashes"] = files(out/"source")
        mark("inputs")
        cases, clocks, screen, previous = load_study(cfg,m["data_hash"])
        write(out/"screen.json",screen)
        require(set(screen) == set(previous) and len(previous) == 80, "coverage")
        rows = {k:{} for k in sorted(previous)}

        def close(key, arm, stats):
            require(not (screen[key]["hard"] and stats["full"]), "static contradiction")
            if stats["full"]:
                require(screen[key]["lower"] <= stats["trips"] <= min(screen[key]["K"],screen[key]["slots"]),
                        "aggregate bounds")
            require(stats["ontime"]+len(stats["unsent"]) == 60 and stats["late"] == 0, "ledger")
            rows[key][arm] = protected(stats)
            with (out/"progress.jsonl").open("a",encoding="utf-8") as f:
                f.write(json.dumps(dict(key=key,arm=arm,summary=rows[key][arm]),ensure_ascii=False)+"\n")

        # Verify previous decisions before running the first new arm. No dispatch calls here.
        for n,key in enumerate(sorted(rows)):
            mark("archived "+key)
            case = cases[int(key[:3])]
            label = key[3]
            lo,hi = cfg["clock"]["windows"][label]
            for arm in cfg["archived"]:
                data = trace(out,cfg,key,arm)
                stats = review(case,clocks[label],hi-lo+1,cfg["clock"],arm,data)
                require(stats == previous[key][arm], "prior summary drift")
                close(key,arm,stats)
                m["original_verified"] += 1
            if n%10 == 9:
                log(f"Prior traces independently reviewed {m['original_verified']}/320")
        require(m["original_verified"] == 320, "prior records incomplete")

        for n,key in enumerate(sorted(rows)):
            case = cases[int(key[:3])]
            label = key[3]
            lo,hi = cfg["clock"]["windows"][label]
            # Counterbalance order within each template; no shared policy state.
            order = cfg["added"] if (n//2+n%2)%2 == 0 else list(reversed(cfg["added"]))
            for arm in order:
                mark(key+" "+arm+" dispatch")
                records = simulate(arm,case,clocks[label],hi-lo+1,cfg["clock"])
                write_events(out/"traces"/f"{key}_{arm}.json.gz",records)
                mark(key+" "+arm+" verify")
                data = trace(out,cfg,key,arm)
                require(data == records, "trace roundtrip")
                close(key,arm,review(case,clocks[label],hi-lo+1,cfg["clock"],arm,data))
                m["new_verified"] += 1
            require(set(rows[key]) == set(cfg["display"]), "missing arm")
            if n%5 == 4:
                log(f"New traces independently reviewed {m['new_verified']}/160")
        mark("integrity")
        require(m["new_verified"] == 160 and len(list((out/"traces").glob("*.json.gz"))) == 160, "incomplete")
        require(all(digest(ROOT/p) == h for p,h in m["source_hashes"].items()), "source drift")
        require(all(digest(ROOT.parent/e["reference"]) == e["sha256"] for e in m["data_hash"].values()
                    if "reference" in e), "input drift")
        write(out/"results.json",rows)
        m["complete"] = {arm:sum(r[arm]["full"] for r in rows.values()) for arm in cfg["display"]}
        log("Closed 160 added + 320 archived. No parameter or service changes.")
        m.update(status="SUCCESS",stage="complete",exit_code=0)
        return 0
    except Exception as exc:
        tb, frames = exc.__traceback__, []
        while tb:
            frames.append([Path(tb.tb_frame.f_code.co_filename).name,tb.tb_lineno])
            tb = tb.tb_next
        m.update(status="FAILED",exit_code=1,error=type(exc).__name__,frames=frames,
                 missing="unverified records or final cross-checks from the last stage")
        log(f"Stop {m['stage']} {m['error']} {frames}")
        return 1
    finally:
        m["finished_at"] = now().isoformat()
        m["outputs"] = {p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*"))
                        if p.is_file() and p!=out/"manifest.json" and out/"source" not in p.parents}
        write(out/"manifest.json",m,"w")


if __name__ == "__main__":
    sys.exit(main())
