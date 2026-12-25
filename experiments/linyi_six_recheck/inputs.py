"""Pin the prior six-arm data, scripts and checker. No legacy answer is supplied to a rule."""
from csv import DictReader
from pathlib import Path

import ortools

from experiments.linyi_loading_check import panel
from experiments.linyi_loading_check.checker import Budget
from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_public_fifo.run import files

HERE = Path(__file__).resolve().parent
DESIGN = "5f9caebd0d622d73547877e2f187a263cb0896fabc04ed2e2dcb9e9fbcff7167"
PROTOCOL = "b2f933e5f88adc2a1641580176502c0ffc178dd1cf48146d5835fdc6004661d2"


def pin():
    require(digest(HERE/"design.json") == DESIGN and digest(HERE/"protocol.md") == PROTOCOL,
            "unregistered protocol or parameters")
    return read(HERE/"design.json")


def frozen(cfg, hashes):
    require(cfg == pin(), "changed parameters")
    sources = {}
    for key in ("source", "repeat", "acceptance", "original", "original_acceptance"):
        p = ROOT/cfg[key]
        require(digest(p) == cfg[key+"_sha256"], "changed "+key)
        hashes["six_"+key] = dict(reference=cfg[key], sha256=cfg[key+"_sha256"],
                                  source="local frozen archive")
        sources[key] = read(p)
    for name in ("source", "repeat", "original"):
        p = (ROOT/cfg[name]).parent
        meta = sources[name]
        require(meta["status"] == "SUCCESS" and meta["exit_code"] == 0 and
                files(p/"source") == meta["source_hashes"] and
                all(digest(ROOT/f) == h for f, h in meta["source_hashes"].items()) and
                all(digest(p/f) == h for f, h in meta["outputs"].items()), name+" evidence")
    for name in ("acceptance", "original_acceptance"):
        p = (ROOT/cfg[name]).parent
        require(all(digest(p/f) == h for f,h in sources[name]["files"].items()), name+" index")
    require(sources["acceptance"]["version"] == cfg["geometry"] and
            sources["repeat"]["repeated_identically"] == [88, 208], "wrong checker")
    fixed = read(panel.HERE/"design.json")
    require(sources["source"]["parameters"] == fixed and fixed["version"] == cfg["geometry"] and
            fixed["budget"] == cfg["budget"] and fixed["workers"] == cfg["solver"]["workers"] == 1 and
            ortools.__version__ == fixed["ortools"] == cfg["solver"]["version"], "geometry drift")
    inputs = {}
    cases, clocks, old, _ = panel.load(fixed, inputs)
    require(inputs == sources["source"]["data_hash"], "source data drift")
    hashes.update(inputs)
    for key in ("display", "profiles", "archive_filter", "n_files", "rules", "clock", "selection", "wait"):
        require(cfg[key] == old[key], "prior parameter changed: "+key)
    prior = (ROOT/cfg["original"]).parent
    screen = read(prior/"screen.json")
    baseline = read(prior/"results.json")
    tagfile = (ROOT/cfg["original_acceptance"]).parent/"80个组合事后可行性.csv"
    with tagfile.open(encoding="utf-8-sig", newline="") as src:
        tags = {r["组合"]:r["事后证据类别"] for r in DictReader(src)}
    v = cfg["validation"]
    keys = {str(k)+clock for k in cases for clock in cfg["profiles"]}
    feasible = {k for k, cat in tags.items() if cat in ("原轨迹完整", "事后完整坐标")}
    require(len(cases) == cfg["n_files"] == 40 and len(keys) == v["combinations"] == 80
            and keys == set(screen) == set(tags) == set(baseline), "panel")
    require(sum(t["hard"] for t in screen.values()) == v["hard"] and len(feasible) == v["prior_feasible"]
            and not any(screen[k]["hard"] for k in feasible), "independent screens")
    return cases, clocks, old, screen, baseline, tags, Budget(**cfg["budget"])
