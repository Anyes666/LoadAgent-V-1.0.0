"""Separate, locked acceptance batches. Stage B, alternatives and C require their verified predecessor."""
import argparse
from dataclasses import asdict
from pathlib import Path
import platform
import shutil
import sys
import traceback

import ortools

from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_public_fifo.run import files, git, now, write
from experiments.linyi_wait_mechanism import inputs as old
from . import hands, alternatives, panel

HERE = Path(__file__).resolve().parent
BASE = ROOT/"artifacts"/HERE.name
DESIGN = "b560eaf10c61f94acec09141d05a5a7121dc1e1da6507dbcf0f394d984d636a9"
PROTOCOL = "ee3b28f2b83c4d32555a6b37a3910a00293f6852a81251747fd6c1a0dc10cff5"
CHAIN = ("small", "pilot", "options", "main")
RUN = "python -B -X utf8 -m experiments.linyi_rolling_v1.run"


def pin():
    require(digest(HERE/"design.json") == DESIGN and digest(HERE/"protocol.md") == PROTOCOL, "design drift")
    cfg = read(HERE/"design.json")
    seal = ROOT/cfg["seal"]
    require(digest(seal) == cfg["seal_sha256"], "research agreement changed")
    src = read(seal)
    for k in ("workspace_documents","source_identities"):
        require(all(digest(ROOT/f) == h for f,h in src[k].items()), "design input drift")
    require(all(digest(seal.parent/f) == h for f,h in src["files"].items()), "design evidence changed")
    parent = old.pin()
    require(cfg["rules"] == parent["rule"] and cfg["geometry"] == parent["checker"]
            and ortools.__version__ == cfg["solver"]["version"]
            and all(cfg[k] == parent[k] for k in ("budget", "solver", "clock")), "frozen inputs")
    return cfg


def input_panel(cfg, book):
    prior = old.pin()
    cases, clocks, budget, scores, origin, source = old.inputs(prior, book)
    require(asdict(budget) == cfg["budget"] and source["parameters"]["clock"] == cfg["clock"],
            "input contract")
    items = {}
    for key in sorted(scores):
        a, b = cfg["clock"]["windows"][key[-1]]
        items[key] = cases[int(key[:-1])], tuple(clocks[key[-1]]), b-a+1
    require(len(items) == 80, "missing panel rows")
    return items, prior, scores, origin, budget


def source_paths():
    parents = read(ROOT/alternatives.CUTS)["source_hashes"]
    names = {*parents}
    for p in [*HERE.glob("*.py"), HERE/"design.json", HERE/"protocol.md",
              *(ROOT/"tests").glob("test_linyi_rolling_v1*.py")]:
        names.add(p.relative_to(ROOT).as_posix())
    require(all(digest(ROOT/path) == h for path,h in parents.items()), "legacy dependencies changed")
    return sorted(names)


def snapshot(out):
    for name in source_paths():
        dest = out/"source"/name
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT/name, dest)
    return files(out/"source")


def hashes(out):
    return {p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*"))
            if p.is_file() and p != out/"manifest.json" and out/"source" not in p.parents}


def check_batch(out, stage, sources=None):
    require(out.resolve().parent == BASE.resolve() and out.name.startswith("RUN_"), "not a study batch")
    m = read(out/"manifest.json")
    require(m["run_id"] == out.name and m["mode"] == stage and m["status"] == "SUCCESS"
            and m["exit_code"] == 0 and m["verified"] and m["config_hash"] == DESIGN
            and m["protocol_hash"] == PROTOCOL, "predecessor not verified")
    require(files(out/"source") == m["source_hashes"] and hashes(out) == m["outputs"], "batch content drift")
    if sources is not None:
        require(m["source_hashes"] == sources, "different sources; repeat prerequisite stages")
    return m


def prerequisites(stage, previous, m):
    level = CHAIN.index(stage)
    require((level == 0) == (previous is None), "missing or spurious prior batch")
    m["dependencies"] = []
    for name in reversed(CHAIN[:level]):
        require(previous and Path(previous).name == previous, "bad predecessor name")
        path = BASE/previous
        meta = check_batch(path, name, m["source_hashes"])
        record = dict(run_id=previous, mode=name, sha256=digest(path/"manifest.json"))
        if m["dependencies"]:
            require(last["dependencies"][0] == record, "broken chain")
        m["dependencies"].append(record)
        last = meta
        previous = meta["previous"]
    require(previous is None, "unsealed predecessor")


def execute(stage, previous=None):
    require(Path.cwd() == ROOT and stage in CHAIN, "run from the project root")
    cfg = pin()
    start = now()
    initial = start.strftime("RUN_%Y%m%d_%H%M%S_")+stage
    out, n = BASE/initial, 1
    while out.exists():
        n += 1
        out = BASE/f"{initial}_{n:02d}"
    out.mkdir(parents=True)
    command = RUN+" "+stage+(" --after "+previous if previous else "")
    m = dict(run_id=out.name, started_at=start.isoformat(), mode=stage, previous=previous, command=command,
             cwd=str(ROOT), git_commit=git("rev-parse","HEAD"), git_branch=git("branch","--show-current"),
             git_dirty=bool(git("status","--porcelain")), config_hash=DESIGN, protocol_hash=PROTOCOL,
             algorithm_version=cfg["version"], strategy_id=stage, strategy_version=cfg["version"],
             business_rules=cfg["rules"], parameters=cfg, checker=cfg["geometry"],
             random_seed=cfg["budget"]["seed"], solver={**cfg["solver"], **cfg["budget"]},
             environment=dict(os=platform.platform(), python=platform.python_version(), ortools=ortools.__version__),
             data_hash={"research_design":{"reference":cfg["seal"], "sha256":cfg["seal_sha256"]}},
             stage="start", status="PARTIAL", exit_code=None, verified=False, business_accepted=False,
             enterprise_or_live_changes=False, deployment=False, formal_optimization=stage == "main",
             supply="one call/4h; no replenishment of K; no hardware or cost changes",
             privacy="No private registration times, mappings or per-ticket wait levels in actual runs",
             source_hashes={})

    def mark(text):
        m["stage"] = text
        write(out/"manifest.json", m, "w")

    def log(text):
        with (out/"run.log").open("a", encoding="utf-8") as f:
            f.write(now().isoformat()+" "+text+"\n")
        print(text, flush=True)

    try:
        mark("source and input identity")
        log(out.name)
        m["source_hashes"] = snapshot(out)
        prerequisites(stage, previous, m)
        if stage == "small":
            (out/"paper").mkdir()
            m["data_hash"]["artificial_cases"] = dict(source="paper examples and two stated mechanisms",
                sha256=digest(HERE/"examples.py"), reference=(HERE/"examples.py").relative_to(ROOT).as_posix())
            mark("eight questions and exact controls")
            result = hands.execute(out/"paper", cfg["clock"], log)
            m["verified_questions"] = result["passed_questions"]
            m["online_runs"] = result["online_runs"]
            require(m["verified_questions"] == 8 and m["online_runs"] == 82, "small acceptance incomplete")
        else:
            mark("verify fixed clocks, geometry, previous evidence and cargo")
            book = {}
            items, old_cfg, stats, prior, budget = input_panel(cfg, book)
            m["data_hash"]["frozen"] = book
            m["data_hash"]["controls"] = alternatives.FIXED
            m["vehicles"] = read(prior/"manifest.json")["vehicles"]
            log("Verified input identities. All 80 original combinations retained.")
            if stage == "options":
                mark("213 historical slots and equal-size alternatives")
                (out/"options").mkdir()
                result = alternatives.audit(items, cfg["clock"], out/"options", log)
                require(result["slots"] == cfg["alternate_slots"] and
                        result["positions"] == cfg["alternate_positions"], "historical options incomplete")
                m.update(verified_slots=result["slots"], verified_alternatives=result["positions"])
            else:
                result = panel.run_panel(items, old_cfg, stats, prior, budget, cfg, stage, out, log, mark)
                m.update(new_traces=result["new_traces"], audited_controls=result["controls"],
                         limited_reruns=result["cap_runs"])
            mark("recheck input hashes")
            check = {}
            input_panel(cfg, check)
            require(check == book, "source data changed during replay")
        mark("final integrity")
        require(pin() == cfg and files(out/"source") == m["source_hashes"]
                and m["source_hashes"] == {name:digest(ROOT/name) for name in source_paths()},
                "implementation or configuration changed within stage")
        m.update(status="SUCCESS", exit_code=0, stage="verified", verified=True)
        log("PASS "+stage+" | technical acceptance only; no publication or strategy replacement")
    except BaseException as exc:
        m.update(status="FAILED", exit_code=1, error=type(exc).__name__, verified=False,
                 frames=[(Path(v.filename).name,v.lineno) for v in traceback.extract_tb(exc.__traceback__)],
                 missing="unverified stage remainder, analysis and acceptance")
        log(f"Stopped at {m['stage']}: {m['error']} {m['frames']}")
        raise
    finally:
        m["finished_at"] = now().isoformat()
        m["outputs"] = hashes(out)
        write(out/"manifest.json", m, "w")
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=CHAIN)
    p.add_argument("--after")
    a = p.parse_args()
    execute(a.stage, a.after)
