"""Reconcile only the already-linked 2025 archive scope. Never allocate vehicle money to waybills."""
from __future__ import annotations

import platform
import shutil
import sys
import traceback
from datetime import datetime, timezone, timedelta
from pathlib import Path
from subprocess import check_output

import openpyxl
from experiments.linyi_v21.inputs import ROOT, check, digest, read
from . import trip_scope

HERE = Path(__file__).resolve().parent
TOP = ROOT / "artifacts/linyi_cargo_evidence"
CONFIG = HERE / "trip_contract.json"


def now():
    return datetime.now(timezone(timedelta(hours=8))).replace(microsecond=0)


def write(path, data):
    import json
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def batch():
    cfg = read(CONFIG)
    prev = TOP / cfg["source_batch"]
    start = now()
    name = start.strftime("RUN_%Y%m%d_%H%M%S_trip")
    out = TOP / name
    seq = 1
    while out.exists():
        seq += 1
        out = TOP / (name + f"_{seq:02}")
    out.mkdir(parents=True)
    m = dict(run_id=out.name, start_time=start.isoformat(), mode=cfg["mode"], algorithm_version=cfg["version"],
             parent_run=prev.name, business_rules="WHOLE_ORDER_SAME_VEHICLE_V1 + recorded dual profit definitions",
             production_enabled=False, optimization=False, dispatch_authorized=False, status="PARTIAL", exit_code=None,
             fleet="none", solver_parameters=None, random_seed=None, random_note="deterministic archival totals",
             data_hash={}, source_hashes={}, config_hash=digest(CONFIG), stage="lineage", cwd="showcase-workbench",
             command="python -B -X utf8 -m experiments.linyi_cargo_evidence.run_trips",
             provenance="Pinned 2025 archive, same sources and fixed development cohort as linked_timing.build().",
             environment=dict(python=platform.python_version(), openpyxl=openpyxl.__version__, platform=platform.platform()))

    def stage(label):
        m["stage"] = label
        with (out / "run.log").open("a", encoding="utf-8") as f:
            f.write(now().isoformat()+" "+label+"\n")
        write(out/"manifest.json", m)

    try:
        m["git_commit"] = check_output(["git","rev-parse","HEAD"], cwd=ROOT).decode().strip()
        m["git_dirty"] = bool(check_output(["git","status","--porcelain"], cwd=ROOT))
        stage("pinned_inputs")
        check(digest(prev/"manifest.json") == cfg["source_sha256"], "parent manifest drift")
        parent = read(prev/"manifest.json")
        check(parent["status"] == "SUCCESS" and parent["run_id"] == prev.name
              and digest(prev/"linked_timing.json") == parent["outputs"]["linked_timing.json"], "parent linked output")
        baseline = read(prev/"linked_timing.json")
        pins = {k:v for k,v in parent["data_hash"].items() if k.startswith("linked_")}
        m["data_hash"] = dict(pins, parent_manifest=cfg["source_sha256"],
                              parent_links=parent["outputs"]["linked_timing.json"])
        sources = [Path(__file__), HERE/"__init__.py", CONFIG, HERE/"linked_timing.py", HERE/"trip_scope.py",
                   ROOT/"experiments/linyi_v21/inputs.py", ROOT/"tests/test_linyi_cargo_trip_scope.py",
                   ROOT/"tests/test_linyi_cargo_linked_timing.py"]
        for file in sources:
            name = file.relative_to(ROOT).as_posix()
            dest = out/"source"/name
            dest.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(file, dest)
            sha = digest(dest)
            check(sha == digest(file) == parent["source_hashes"].get(name,sha), "snapshot mismatch")
            m["source_hashes"][name] = sha
        check(cfg["threshold_yuan"] == trip_scope.THRESHOLD and not cfg["optimization"], "threshold drift")
        stage("reconcile_recorded_batches")
        report, checked = trip_scope.build()
        check({k:sha for k,(_,sha) in checked.items()} == pins, "different inputs")
        check(all(digest(path)==sha for path,sha in checked.values()), "source files changed")
        check(report["cohort_waybills"] == baseline["cohort_waybills"]
              and report["linked_waybills"] == baseline["linkage"]["waybills"]["uniquely_linked_same_destination"]
              and report["linked_f08_batches"] == baseline["linkage"]["linked_f08_batches"], "cohort difference")
        totals = report["money"]
        n = report["linked_f08_batches"]
        check(sum(totals["at_or_above_threshold_common_batches"].values()) == totals["common_denominator_batches"]
              == n - totals["missing_either_measure_batches"], "financial accounting")
        check(all(sum(x.values()) == n for x in report["sample_vs_f08_batches"].values()),
              "incomplete accounting")
        write(out/"trip_scope.json", report)
        check(read(out/"trip_scope.json") == report, "archive readback")
        check(all(digest(ROOT/name) == sha for name,sha in m["source_hashes"].items()), "code drift")
        m.update(status="SUCCESS",exit_code=0)
        stage("complete")
    except BaseException as exc:
        m.update(status="FAILED",exit_code=1,error_type=type(exc).__name__,missing="results after "+m["stage"],
                 trace=[dict(file=Path(s.filename).name,line=s.lineno,function=s.name)
                        for s in traceback.extract_tb(exc.__traceback__)])
        print(m["error_type"],m["trace"][-2:])
    finally:
        m["end_time"]=now().isoformat()
        m["outputs"]={p.name:digest(p) for p in out.glob("*") if p.is_file() and p.name!="manifest.json"}
        write(out/"manifest.json", m)
        print(out.name, m["status"], m["stage"])
    return m["exit_code"]


if __name__ == "__main__":
    sys.exit(batch())
