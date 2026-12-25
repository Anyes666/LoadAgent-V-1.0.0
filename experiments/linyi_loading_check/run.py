"""New local batch per execution. No workbench, pricing, enterprise file or policy changes."""
from collections import Counter
from dataclasses import asdict
import json
import platform
import shutil
import sys
import traceback

import ortools

from experiments.linyi_floor_check.inputs import protected, trace
from experiments.linyi_floor_check.review import review, _same_record
from experiments.linyi_public_fifo.inputs import ROOT, Order, digest, read, require
from experiments.linyi_public_fifo.run import files, git, now, write
from .checker import Budget, check
from .integration import replay, trial
from .panel import HERE, load, panel

COMMAND = "python -B -X utf8 -m experiments.linyi_loading_check.run"


def original_passes(base, old, cases, budget, cfg):
    checked = boxes = traces = 0
    rows = []
    for k, case in sorted(cases.items()):
        for label in old["profiles"]:
            key = str(k)+label
            for arm in old["display"]:
                traces += 1
                for e in trace(base, old, key, arm):
                    if not e["sent"]:
                        continue
                    group = [Order(i, 0, case.customers[i]) for i in e["sent"]]
                    result = check(group, case.kinds, case.vehicle, budget)
                    require(result.verdict == "PLACED" and result.method == "ORIGINAL"
                            and _same_record(result.layout, e["layout"])
                            and _same_record(result.stats, e["stats"]), "old layout drift")
                    checked += 1
                    boxes += len(result.layout)
                    rows.append([key, arm, e["slot"], e["sent"], len(result.layout)])
    require((len(cases), traces, checked, boxes) == tuple(cfg[k] for k in
            ("n_files", "n_traces", "departures", "boxes")), "incomplete regression")
    return dict(traces=traces, departures=checked, boxes=boxes, fields=["key", "arm", "slot", "tickets", "boxes"],
                exactly_preserved=rows)


def main():
    require(ROOT == type(ROOT).cwd() and len(sys.argv) == 1, "run at workbench root, no arguments")
    start = now()
    cfg = read(HERE/"design.json")
    tag = start.strftime("RUN_%Y%m%d_%H%M%S_recheck")
    base = ROOT/"artifacts"/HERE.name
    out = base/tag
    index = 1
    while out.exists():
        index += 1
        out = base/f"{tag}_{index:02d}"
    out.mkdir(parents=True)
    budget = Budget(**cfg["budget"])
    m = dict(run_id=out.name, started_at=start.isoformat(), mode=cfg["scope"], status="PARTIAL", exit_code=None,
             git_commit=git("rev-parse", "HEAD"), git_branch=git("branch", "--show-current"),
             git_dirty=bool(git("status", "--porcelain")), cwd=str(ROOT), command=COMMAND, data_hash={},
             parameters=cfg, config_hash=digest(HERE/"design.json"), protocol_hash=digest(HERE/"protocol.md"),
             algorithm_version=cfg["version"], strategy_id="G1", strategy_version="frozen G1, geometry only",
             business_rules="same-type aligned support, two layers, horizontal rotation, intact tickets",
             supply="unchanged file K, one dock and one call per 4-hour epoch, no return",
             random_seed=budget.seed, solver=dict(name="CP-SAT feasibility", **asdict(budget), workers=1),
             environment=dict(os=platform.platform(), python=platform.python_version(), ortools=ortools.__version__),
             privacy="Local clock windows, queue counts and controlled source references. No raw registration seconds.",
             formal_optimization=False, business_accepted=False, enterprise_or_live_changes=False,
             complete=[], stage="snapshot")

    def mark(phase):
        m["stage"] = phase
        write(out/"manifest.json", m, "w")

    def log(line):
        with (out/"run.log").open("a", encoding="utf-8") as f:
            f.write(now().isoformat()+" "+line+"\n")
        print(line, flush=True)

    try:
        mark("snapshot")
        log(out.name)
        basefile = ROOT/cfg["base"]
        require(digest(basefile) == cfg["base_sha256"], "old manifest")
        sources = set(read(basefile)["source_hashes"])
        sources.update(p.relative_to(ROOT).as_posix() for p in HERE.iterdir()
                       if p.suffix in (".py", ".md", ".json") and p.is_file())
        sources.update(["tests/test_linyi_loading_check.py", "requirements.txt"])
        for p in sorted(sources):
            dst = out/"source"/p
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT/p, dst)
        m["source_hashes"] = files(out/"source")
        require(all(digest(ROOT/p) == h for p, h in m["source_hashes"].items()), "source drift")
        require(cfg["ortools"] == ortools.__version__ and cfg["workers"] == 1, "pinned solver")
        m["complete"].append("snapshot")
        mark("inputs")
        cases, clocks, old, sources = load(cfg, m["data_hash"])
        m["frozen_clock"] = old["clock"]
        m["frozen_rules"] = old["rules"]
        m["vehicle"] = dict(cases[472].vehicle._asdict())
        rows, certs = panel(cfg, cases, sources)
        write(out/"evidence.json", certs)
        write(out/"panel.json", rows)
        m["complete"].append("inputs")
        mark("fixed")
        results = []
        with (out/"fixed.jsonl").open("x", encoding="utf-8", newline="\n") as f:
            for group, key, seq in rows:
                row = dict(group=group, key=key, **trial(cases[int(key[:3])], seq, budget))
                f.write(json.dumps(row, ensure_ascii=False)+"\n")
                f.flush()
                results.append(row)
                a = row["result"]
                if group != "ORIGINAL":
                    log(f"{group} {key} {seq} {a['verdict']} {a['method']} {a['nodes']} {row['ns']/1e6:.2f}ms")
                if group == "NEGATIVE":
                    require(a["verdict"] != "PLACED", "unsafe negative control")
                elif group in ("DIRECT", "CROP"):
                    require(a["verdict"] != "INFEASIBLE", "contradicted positive certificate")
        counts = {name: dict(Counter(r["result"]["verdict"] for r in results if r["group"] == name))
                  for name in sorted({r["group"] for r in results})}
        write(out/"counts.json", counts)
        m["complete"].append("fixed")
        mark("old_successes")
        log("checking prior releases")
        original = original_passes(basefile.parent, old, cases, budget, cfg["regression"])
        write(out/"original.json", original)
        log(f"unchanged {original['departures']} departures / {original['boxes']} boxes")
        m["complete"].append("old_successes")
        mark("G1")
        test = cfg["integration"]
        key, arm = test["key"], test["arm"]
        require((key, arm) == ("472B", "G1"), "one authorized trace")
        case = cases[472]
        lo, hi = old["clock"]["windows"]["B"]
        orig = trace(basefile.parent, old, key, arm)
        previous = protected(review(case, clocks["B"], hi-lo+1, old["clock"], arm, orig))
        require(previous["trips"] == test["prior_trips"] and previous["unsent"] == test["prior_untouched"],
                "old service record")
        with (out/"journal.jsonl").open("x", encoding="utf-8", newline="\n") as stream:
            def journal(kind, entry):
                stream.write(json.dumps([kind, entry], ensure_ascii=False)+"\n")
                stream.flush()
            actual = replay(case, clocks["B"], hi-lo+1, old["clock"], budget, journal)
        write(out/"integration.json", dict(key=key, arm=arm, before=previous, **actual))
        log("472B G1 "+str(actual["stats"]))
        log("31..36 slots "+str(actual["slot_31_to_36"])+" candidate verdicts "+str(actual["unique_candidates"]))
        m["complete"].append("G1")
        require(all(digest(ROOT/p) == h for p, h in m["source_hashes"].items()), "source drift at end")
        m.update(status="SUCCESS", stage="verified", exit_code=0, verdicts=counts,
                 fully_recovered=all(r["result"]["verdict"] == "PLACED" for r in results
                                     if r["group"] in ("DIRECT", "CROP")))
        log("execution complete, see separate scientific criteria")
    except BaseException as exc:
        m.update(status="FAILED", exit_code=1, error=type(exc).__name__,
                 missing=[s for s in ["snapshot", "inputs", "fixed", "old_successes", "G1"]
                          if s not in m["complete"]])
        log("failed "+m["stage"]+" "+type(exc).__name__+" "+
            str([(type(ROOT)(p.filename).name, p.lineno) for p in traceback.extract_tb(exc.__traceback__)]))
        raise
    finally:
        m["finished_at"] = now().isoformat()
        m["outputs"] = {p.name: digest(p) for p in sorted(out.iterdir())
                        if p.is_file() and p.name != "manifest.json"}
        write(out/"manifest.json", m, "w")


if __name__ == "__main__":
    main()
