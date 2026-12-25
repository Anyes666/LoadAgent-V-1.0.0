"""Local, bounded development replay of only the remaining full-floor manifest."""
import json
import platform
import shutil
import sys
from time import perf_counter_ns
import traceback

import ortools

from experiments.linyi_public_fifo.fifo import columns
from experiments.linyi_public_fifo.inputs import ROOT, Order, digest, read, require
from experiments.linyi_public_fifo.run import files, git, now, write
from experiments.linyi_public_fifo.verify import check_layout, reproduce
from .panel import HERE, load
from .blocks import tile

V1 = "artifacts/linyi_loading_check/RUN_20261217_012646_recheck"
PIN = "627c4a78ca0c6168460a00b0204e3ca797d6da8687b9b90d3399de182b5ce32e"
DEV = "artifacts/linyi_loading_check/RUN_20261217_013029_probe"
DEV_PIN = "058f3a750a8bca5e0e25b9f38563de955f81483d29c608944edd2d7e8e84cf8d"
LIMIT = 297216


def pending():
    old = ROOT/V1
    require(digest(old/"manifest.json") == PIN, "changed V1 archive")
    prev = read(old/"manifest.json")
    require(prev["exit_code"] == 0 and prev["status"] == "SUCCESS" and
            all(digest(old/p) == h for p, h in prev["outputs"].items()) and
            files(old/"source") == prev["source_hashes"], "changed V1 outputs")
    tests = [json.loads(row) for row in (old/"fixed.jsonl").read_text(encoding="utf-8").splitlines()]
    integ = read(old/"integration.json")
    tests.extend(dict(key=integ["key"], **row) for row in integ["candidates"])
    keys = [[r["key"], r["tickets"]] for r in tests if r["result"]["verdict"] == "UNRESOLVED"]
    require(len(keys) == 4, "only V1 unresolved panel")
    require(digest(ROOT/DEV/"manifest.json") == DEV_PIN, "development history")
    prev = read(ROOT/DEV/"manifest.json")
    require(prev["parameters"]["lists"] == keys and prev["exit_code"] == 0, "challenge screen")
    remain = [[r["key"], r["tickets"]] for r in prev["outcomes"] if r["status"] == "UNRESOLVED"]
    require(len(remain) == 1 and remain[0] in keys, "only unresolved full floor")
    return remain


def main():
    require(type(ROOT).cwd() == ROOT and len(sys.argv) == 1, "run from root")
    cfg = read(HERE/"design.json")
    start = now()
    tag = start.strftime("RUN_%Y%m%d_%H%M%S_probe")
    out = ROOT/"artifacts"/HERE.name/tag
    i = 1
    while out.exists():
        i += 1
        out = out.parent/f"{tag}_{i:02d}"
    out.mkdir(parents=True)
    m = dict(run_id=out.name, mode="development only, no scheduling, one unresolved full floor",
             started_at=start.isoformat(), git_commit=git("rev-parse", "HEAD"), git_dirty=bool(git("status", "--porcelain")),
             git_branch=git("branch", "--show-current"), cwd=str(ROOT), config_hash=digest(HERE/"design.json"),
             protocol_hash=digest(HERE/"protocol.md"), data_hash={"v1":dict(reference=V1+"/manifest.json", sha256=PIN)},
             parameters=dict(nodes=LIMIT, source="pending full floor only", max_pair_tests=64*LIMIT),
             algorithm_version="constructive development, see source_hashes", strategy_id=None, random_seed=None,
             business_rules="frozen same-type two-layer public cargo, no deletion, no additional vehicle",
             command="python -B -X utf8 -m experiments.linyi_loading_check.probe",
             environment=dict(python=platform.python_version(), os=platform.platform(), ortools=ortools.__version__),
             solver="constructive witnesses only, no solver", status="PARTIAL", exit_code=None, stage="snapshot",
             formal_optimization=False, business_accepted=False, enterprise_or_live_changes=False)
    m["data_hash"]["progress"] = dict(reference=DEV+"/manifest.json", sha256=DEV_PIN)
    print(out.name, flush=True)
    write(out/"manifest.json", m)
    try:
        prior = ROOT/cfg["base"]
        require(digest(prior) == cfg["base_sha256"], "prior manifest")
        paths = set(read(prior)["source_hashes"])
        paths.update(p.relative_to(ROOT).as_posix() for p in HERE.iterdir()
                     if p.suffix in (".md", ".py", ".json"))
        paths.update(["tests/test_linyi_loading_check.py", "requirements.txt"])
        for path in sorted(paths):
            target = out/"source"/path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT/path, target)
        m["source_hashes"] = files(out/"source")
        m["stage"] = "input"
        cases, _, _, _ = load(cfg, m["data_hash"])
        inputs = pending()
        m["parameters"]["lists"] = inputs
        m["stage"] = "trial"
        write(out/"manifest.json", m, "w")
        m["outcomes"] = []
        for key, tickets in inputs:
            case = cases[int(key[:3])]
            require(reproduce(case, tickets)[0] == "UNRESOLVED", "wrong challenge")
            jobs = [Order(j, 0, case.customers[j]) for j in tickets]
            stack = columns(jobs, case.kinds, case.vehicle)
            shapes = [case.kinds[k][:2] for k, _ in stack]
            began = perf_counter_ns()
            floor, nodes = tile(shapes, *case.vehicle[:2], LIMIT)
            elapsed = perf_counter_ns()-began
            require(nodes <= LIMIT, "node accounting")
            layout = None
            if floor:
                layout = [[*ref, x, y, h*layer, a, b, h]
                          for (k, members), (x, y, a, b) in zip(stack, floor, strict=True)
                          for h in [case.kinds[k].height] for layer, ref in enumerate(members)]
                check_layout(case, tickets, layout)
            line = dict(key=key, tickets=tickets, nodes=nodes, ns=elapsed,
                        status="PLACED" if layout else "UNRESOLVED")
            m["outcomes"].append(line)
            with (out/"results.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(dict(**line, layout=layout, vehicle=list(case.vehicle), shapes=shapes))+"\n")
            print(line, flush=True)
        require(all(digest(ROOT/p) == sha for p, sha in m["source_hashes"].items()), "source drift")
        m.update(stage="complete", status="SUCCESS", exit_code=0)
    except BaseException as exc:
        m.update(exit_code=1, status="FAILED", error=type(exc).__name__,
                 missing="remaining cases and/or final validation",
                 trace=[(type(ROOT)(e.filename).name, e.lineno) for e in traceback.extract_tb(exc.__traceback__)])
        raise
    finally:
        m["outputs"] = {p.name: digest(p) for p in out.iterdir() if p.is_file() and p.name != "manifest.json"}
        m["finished_at"] = now().isoformat()
        write(out/"manifest.json", m, "w")


if __name__ == "__main__":
    main()
