"""Frozen regression diagnostic. Always append a new batch, or verify an existing one read-only."""
from dataclasses import asdict
from pathlib import Path
import platform
import shutil
import sys
from time import monotonic
import traceback

import ortools
from experiments.linyi_public_fifo.inputs import ROOT, read, digest, require
from experiments.linyi_public_fifo.run import files, git, now, write
from experiments.linyi_window_plan.run import sources as prior_sources
from experiments.linyi_frontier.run import outputs
from .panel import HERE, DESIGN, design, panel
from . import diagnostic, examples

BASE = ROOT / "artifacts" / HERE.name
COMMAND = "python -B -X utf8 -m experiments.linyi_visible_capacity.run"
BEFORE_CLOCK_FIX = "a505d91efb030a2d31c5b70b0008450ce83651d5f5e4a394fef338041361f416"


def carry_queries(name, folder, m):
    require(Path(name).name == name and name.startswith("RUN_") and
            (BASE/name).resolve().parent == BASE.resolve(), "invalid recovery source")
    origin = BASE/name
    prev = read(origin/"manifest.json")
    require(prev["run_id"] == name and (prev["status"] == "FAILED" or
            digest(origin/"manifest.json") == BEFORE_CLOCK_FIX) and
            prev["config_hash"] == DESIGN and prev["outputs"] == outputs(origin)
            and prev["data_hash"] == m["data_hash"] and prev["solver"] == m["solver"]
            and prev["clock"] == m["clock"], "unrelated queries")
    for f in (origin/"queries").glob("*.json"):
        shutil.copyfile(f,folder/"queries"/f.name)
    m["recovery"] = dict(run=name, manifest=digest(origin/"manifest.json"),
                         queries=files(origin/"queries"))


def sources():
    src = prior_sources()
    extra = [*HERE.glob("*.py"), HERE/"design.json", HERE/"protocol.md",
             *(ROOT/"tests").glob("test_linyi_visible_capacity*.py")]
    for d in ("dispatch_holdcheck", "linyi_service_margin"):
        folder = ROOT/"experiments"/d
        extra.extend(p for p in folder.glob("*") if p.suffix in (".py", ".md", ".json"))
    for name, mod in tuple(sys.modules.items()):
        if name.startswith("experiments.") and getattr(mod, "__file__", None):
            extra.append(Path(mod.__file__).resolve())
    for f in extra:
        src[f.relative_to(ROOT).as_posix()] = digest(f)
    return src


def recorded(name):
    folder = BASE/name
    require(Path(name).name == name and name.startswith("RUN_") and
            folder.resolve().parent == BASE.resolve(), "invalid batch")
    m = read(folder/"manifest.json")
    current = sources()
    if digest(folder/"manifest.json") == BEFORE_CLOCK_FIX:
        # Verify archived evidence explicitly against the corrected clock adapter.
        # Never accept drift in the archived snapshot, the panel or the packing checker.
        for f in ("experiments/linyi_visible_capacity/minimum.py",
                  "experiments/linyi_visible_capacity/run.py","tests/test_linyi_visible_capacity_boundary.py"):
            current[f] = m["source_hashes"][f]
    require(m["run_id"] == name and m["status"] == "SUCCESS" and m["verified"]
            and m["exit_code"] == 0 and m["config_hash"] == DESIGN and m["parameters"] == design()
            and m["outputs"] == outputs(folder) and m["source_hashes"] == files(folder/"source") == current,
            "invalid source, output or manifest")
    return m


def evaluate(folder, m, verify, start):
    cfg = design()
    count = 0

    def guard(query=False):
        nonlocal count
        count += int(query)
        require(count <= cfg["geometric_limit"], "query budget")
        if monotonic()-start > cfg["batch_limit"]:
            raise TimeoutError("batch wall limit exceeded")

    def persist(name, obj):
        path = folder/name
        if not verify:
            write(path, obj)
        require(read(path) == obj, "mismatch in "+name)

    data, ident, budget = panel()
    if not verify:
        m.update(data_hash=ident, solver=asdict(budget), vehicle=list(data["468A"][0][0].vehicle))
    require(m["data_hash"] == ident and m["solver"] == asdict(budget)
            and m["vehicle"] == list(data["468A"][0][0].vehicle), "panel provenance")
    if not verify and m.get("resume_from"):
        carry_queries(m["resume_from"],folder,m)
    if "recovery" in m:
        for f,sha in m["recovery"]["queries"].items():
            require(digest(folder/"queries"/f) == sha, "corrupt reused query")
    persist("constructed.json", examples.run())
    guard()
    print("6 paired fixtures + missing-prefix control OK", flush=True)
    if not verify:
        m["stage"] = "masked"
        write(folder/"manifest.json", m, "w")
    rows, times = diagnostic.replay(folder, cfg, data, budget, guard, verify)
    persist("visible.json", rows)
    if not verify:
        write(folder/"timing.json", times)
    checked = read(folder/"timing.json")
    require(len(times) == len(checked) and all(
        y["assessment_ns"] >= 0 and dict(x, assessment_ns=y["assessment_ns"]) == y
        for x,y in zip(times,checked)), "timing coverage")
    print("visible table persisted and checked:", len(times), flush=True)
    if not verify:
        m["stage"] = "hindsight"
        write(folder/"manifest.json", m, "w")
    full = diagnostic.hindsight(folder, cfg, data, read(folder/"visible.json"), guard)
    persist("hindsight.json", full)
    n = len(list((folder/"queries").glob("*.json")))
    n_old = len(m.get("recovery",{}).get("queries",{}))
    require(n <= cfg["geometric_limit"] and (verify or count+n_old == n), "query ledger")
    summary = dict(queries=n, assessments=len(times), disagreements=0, false_exclusions=0, focus={})
    for key, items in rows.items():
        r = next(i for i in items if i["action"]=="R" and i["focus"])
        first = next((4*s["h"] for s in r["screens"] if s["state"]!="OPEN"), None)
        summary["focus"][key] = dict(first_warning_hours=first,
            labels={k:v["status"] for k,v in full[key].items()},
            current={i["action"]:i["current"] for i in items if i["focus"]})
    persist("summary.json", summary)
    guard()
    print(summary, flush=True)


def main():
    require(ROOT == Path.cwd(), "run at project root")
    start, wall = monotonic(), now()
    if len(sys.argv) == 3 and sys.argv[1] == "--verify":
        m = recorded(sys.argv[2])
        evaluate(BASE/sys.argv[2], m, True, start)
        require(recorded(sys.argv[2]) == m, "verification changed batch")
        print("PASS read-only verification", sys.argv[2])
        return
    require(len(sys.argv) == 1 or (len(sys.argv)==3 and sys.argv[1]=="--resume-from"),
            "usage: "+COMMAND+" [--verify RUN_ID | --resume-from ARCHIVE_ID]")
    tag = wall.strftime("RUN_%Y%m%d_%H%M%S_screen")
    name, serial = tag, 1
    while (BASE/name).exists():
        serial += 1
        name = f"{tag}_{serial:02d}"
    folder = BASE/name
    cfg = design()
    m = dict(run_id=name, started_at=wall.isoformat(), mode="isolated regression diagnostic",
             git_commit=git("rev-parse","HEAD"), git_branch=git("branch","--show-current"),
             git_dirty=bool(git("status","--porcelain")), data_hash={}, config_hash=DESIGN,
             parameters=cfg, clock=examples.CLOCK, algorithm_version=cfg["version"],
             strategy_id="prefix_capacity_screen", strategy_version=cfg["version"],
             business_rules="R fixed history, whole tickets, head + at most one skip, aligned same type max two",
             supply="public 468, independent A/B, original K=9, no returns",
             random_seed=cfg["seed"], command=COMMAND, cwd=str(ROOT),
             environment=dict(os=platform.platform(), python=platform.python_version(), ortools=ortools.__version__),
             status="PARTIAL", stage="snapshot", exit_code=None, verified=False,
             live_dispatch=False, economic_evaluation=False)
    if len(sys.argv)==3:
        m.update(resume_from=sys.argv[2], command=COMMAND+" --resume-from "+sys.argv[2])
    m["implementation_revision"]="clock-adapter-2"
    folder.mkdir(parents=True)
    print(name, flush=True)
    try:
        write(folder/"manifest.json", m)
        (folder/"queries").mkdir()
        m["source_hashes"] = sources()
        for f in m["source_hashes"]:
            target = folder/"source"/f
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT/f, target)
        require(files(folder/"source") == m["source_hashes"], "incomplete snapshot")
        m["stage"] = "inputs"
        write(folder/"manifest.json", m, "w")
        evaluate(folder, m, False, start)
        require(m["source_hashes"] == sources(), "source drift")
        m.update(status="SUCCESS", exit_code=0, verified=True, stage="complete")
    except Exception as exc:
        m.update(status="FAILED", exit_code=1, error=type(exc).__name__,
                 missing=[f for f in ("constructed.json","visible.json","timing.json","hindsight.json","summary.json")
                          if not (folder/f).is_file()])
        (folder/"failure.log").write_text(traceback.format_exc(),encoding="utf-8")
        raise
    finally:
        m.update(finished_at=now().isoformat(), elapsed_seconds=monotonic()-start)
        (folder/"run.log").write_text(f'{name} {m["status"]} {m["stage"]} {m["elapsed_seconds"]:.4f}s\n',
                                      encoding="utf-8")
        m["outputs"] = outputs(folder)
        write(folder/"manifest.json", m, "w")


if __name__ == "__main__":
    main()
