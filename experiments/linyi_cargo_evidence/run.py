"""Run a bounded, read-only internal check. Inputs and individual traces stay in the controlled tree."""
from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import traceback
from pathlib import Path

import openpyxl

from experiments.linyi_cargo_fit.aggregate import save
from experiments.linyi_cargo_fit.inputs import (
    PRIVATE, ROOT, check, digest, dump_lines, hashes_of, lines, read, verify_unchanged)
from experiments.linyi_cargo_fit.run import git, now
from . import clock_mask, linked_timing
from .combine import collapse, select
from .unit_probe import run_probe

HERE = Path(__file__).resolve().parent
C = read(HERE / "contract.json")
TOP = ROOT / "artifacts/linyi_cargo_evidence"
VAULT = PRIVATE / "LoadAgent_临沂货物适配_DEV"
MAIN = ROOT / "artifacts/linyi_cargo_fit" / C["parent"]


def add_pins(pins, names):
    check(not set(pins).intersection(names), "ambiguous input aliases")
    for alias, (path, _) in names.items():
        check(path.resolve().is_relative_to(PRIVATE.resolve()) or path.resolve().is_relative_to(ROOT.resolve()),
              "unverified archive location")
    pins.update(names)
    verify_unchanged(names)


def snapshot(dest, base):
    files = {ROOT / k for k in base["source_hashes"]}
    files.update(p for p in HERE.glob("*") if p.is_file() and p.suffix in (".py", ".txt", ".json"))
    files.update((ROOT / "tests").glob("test_linyi_cargo*.py"))
    hashes = {}
    for path in sorted(files):
        name = path.relative_to(ROOT).as_posix()
        saved = dest / name
        saved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, saved)
        hashes[name] = digest(saved)
        check(hashes[name] == digest(path) == base["source_hashes"].get(name, hashes[name]),
              "base or copy changed " + name)
    return hashes


def products(root):
    return {p.relative_to(root).as_posix(): digest(p) for p in root.rglob("*")
            if p.is_file() and p != root / "manifest.json" and p.relative_to(root).parts[0] != "source"}


def controlled_inputs(pins):
    add_pins(pins, {"main_manifest": (MAIN / "manifest.json", C["parent_sha256"])})
    parent = read(MAIN / "manifest.json")
    check(parent["run_id"] == C["parent"] and parent["status"] == "SUCCESS"
          and parent["checks"]["status"] == "PASS" and not parent["dispatch_authorized"]
          and not parent["optimization"] and not parent["production_enabled"], "parent qualification")
    base = (ROOT.parent / parent["private_output"]).resolve()
    check(base == (VAULT / C["parent"]).resolve(), "private parent mismatch")
    add_pins(pins, {n: (base / n, parent["private_hashes"][n]) for n in ("tickets.jsonl","pallets.jsonl")})
    add_pins(pins, {"main_summary": (MAIN/"summary.json", parent["outputs"]["summary.json"])})
    return parent, base


def gauge_batch(base, local):
    rows = list(lines(base / "tickets.jsonl"))
    units = list(lines(base / "pallets.jsonl"))
    cx = C["inputs"]
    picked, groups, gauges, labels = select(rows, units)
    check(len(rows) == cx["profile_rows"] and len(picked) == cx["model_nominal"]
          and sum(len(v) for v in groups.values()) == cx["model_nominal_units"]
          and sum(bool(v["work_pack"]) for v in picked.values()) == cx["model_conditioned"]
          and len(gauges) == cx["model_gauges"], "unexpected fixed cohort")
    probe = run_probe(local / "unit", gauges)
    check(not probe["enterprise_runs"] and not probe["full_scene_runs"], "gauge scope")
    check(read(local / "unit/unit_probe.json") == probe, "gauge file round trip")
    result, links = collapse(picked, groups, gauges, labels, probe)
    out = local / "unit_mapping.jsonl"
    dump_lines(out, links)
    check(list(lines(out)) == links, "controlled join output mismatch")
    return result, probe["sha256"]


def batch():
    start = now()
    stem = start.strftime("RUN_%Y%m%d_%H%M%S_evidence")
    name = stem
    count = 1
    while (TOP / name).exists() or (VAULT / name).exists():
        count += 1
        name = f"{stem}_{count:02}"
    folder, local = TOP / name, VAULT / name
    check(local.resolve().is_relative_to(PRIVATE.resolve()) and not local.resolve().is_relative_to(ROOT.resolve()),
          "unexpected protected destination")
    folder.mkdir(parents=True, exist_ok=False)
    m = dict(run_id=name, start_time=start.isoformat(), mode=C["mode"], algorithm_version=C["version"],
             business_rules="WHOLE_ORDER_SAME_VEHICLE_V1", fleet="none", solver_parameters=None,
             optimization=False, production_enabled=False, dispatch_authorized=False, status="PARTIAL",
             stage="initialize", exit_code=None, parent_run=C["parent"], data_hash={}, source_hashes={},
             config_hash=digest(HERE/"contract.json"), random_seed=C["mask"]["seeds"],
             command="python -B -X utf8 -m experiments.linyi_cargo_evidence.run", cwd="showcase-workbench",
             environment=dict(platform=platform.platform(), python=platform.python_version(), openpyxl=openpyxl.__version__),
             private_output=local.relative_to(ROOT.parent).as_posix(),
             provenance="clock_mask and linked keys point to pinned archives in each build function. The gauge consumes the parent simulation envelopes only.")
    pins = {}

    def stage(label):
        m["stage"] = label
        with (folder / "run.log").open("a", encoding="utf-8") as f:
            f.write(now().isoformat() + " " + label + "\n")
        save(folder/"manifest.json", m)

    try:
        local.mkdir(parents=True, exist_ok=False)
        m.update(git_commit=git("rev-parse","HEAD"), git_dirty=bool(git("status","--porcelain","--untracked-files=normal")))
        stage("lineage")
        meta, base = controlled_inputs(pins)
        m["source_hashes"] = snapshot(folder/"source", meta)
        check(m["source_hashes"]["experiments/linyi_cargo_evidence/contract.json"] == m["config_hash"],
              "configuration changed")
        stage("time_mask")
        mask, sources = clock_mask.build()
        add_pins(pins, sources)
        check(mask["all"]["tickets"] == C["inputs"]["archive_network"] and
              set(mask["per_seed"]) == {str(i) for i in m["random_seed"]}, "clock scope")
        save(folder/"clock_mask.json", mask)
        stage("historical_links")
        links, sources = linked_timing.build()
        add_pins(pins, sources)
        save(folder/"linked_timing.json", links)
        check(pins["clock_mask_orders"][1] == pins["linked_frozen_orders"][1]
              and pins["clock_mask_manifest"][1] == pins["linked_development_manifest"][1],
              "the two historical checks did not use identical membership")
        check(links["cohort_waybills"] == mask["all"]["tickets"]
              and links["cohort_ap_ao"]["ao_before_ap"] == mask["all"]["loaded_before_inbound"]
              and all(v["agrees"] for v in links["prior_count_recheck"].values()),
              "historical recording sequence discrepancy")
        check(all(pins[f"linked_F{i:02d}"][1] == meta["data_hash"][f"F{i:02d}"]
                  for i in range(1, 9)), "workbook identities differ")
        stage("isolated_unit_gauges")
        for arg in ("java", "javac"):
            proc = subprocess.run([arg,"-version"], capture_output=True, check=True, text=True, timeout=20)
            m["environment"][arg] = (proc.stdout or proc.stderr).splitlines()[0]
        cases, dependencies = gauge_batch(base, local)
        m["environment"]["dependencies"] = {k:v for k,v in dependencies.items() if k.endswith(".jar")}
        check(m["environment"]["dependencies"] == meta["environment"]["dependencies"], "dependency drift")
        save(folder/"gauges.json", cases)
        stage("readback")
        for file, data in (("clock_mask", mask), ("linked_timing", links), ("gauges", cases)):
            check(read(folder/(file+".json")) == data, "JSON readback " + file)
        verify_unchanged(pins)
        check(all(digest(ROOT / n) == h for n,h in m["source_hashes"].items()), "concurrent code change")
        m.update(status="SUCCESS", exit_code=0, result_scope="internal retrospective timing checks and isolated synthetic gauges")
        stage("complete")
    except BaseException as exc:
        m.update(status="FAILED", exit_code=1, error_type=type(exc).__name__,
                 missing="results after " + m["stage"],
                 trace=[dict(file=Path(s.filename).name, line=s.lineno, function=s.name)
                        for s in traceback.extract_tb(exc.__traceback__)])
        print(m["error_type"], m["trace"][-2:])
    finally:
        m.update(end_time=now().isoformat(), data_hash=hashes_of(pins), outputs=products(folder),
                 private_hashes=products(local))
        save(folder / "manifest.json", m)
        print(name, m["status"], m["stage"])
    return m["exit_code"]


if __name__ == "__main__":
    sys.exit(batch())
