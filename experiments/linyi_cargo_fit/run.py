"""Run an immutable local research batch with protected row-level products."""
from __future__ import annotations
from datetime import datetime,timedelta,timezone
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import traceback
import openpyxl
import pyarrow

from .inputs import (ROOT, PRIVATE, HERE, CONTRACT, acquire, verify_unchanged, hashes_of, dump_lines, check, digest)
from .reference import execute_native, confirm_probes, confirm_reference
from .aggregate import save, summary, export_public
from .study import build, priorities
from .verify import audit
from .diagnostics import overlays, small_check
from .sensitivity import analyze
from .center_probe import run_probes
from .file_links import file_audit
from .history_check import analyze_history
from .file_evidence import archive_check, trip_diagnostics, clock_diagnostics, attach_records

TOPIC = ROOT/"artifacts/linyi_cargo_fit"
VAULT = PRIVATE/"LoadAgent_临沂货物适配_DEV"
CLOCK = timezone(timedelta(hours=8))


def now():
    return datetime.now(CLOCK).replace(microsecond=0)


def git(*args):
    return subprocess.run(["git",*args],cwd=ROOT,capture_output=True,check=True).stdout.decode("utf-8","replace").strip()


def snapshot(dest):
    files = [ROOT/"tests/test_linyi_cargo_fit.py",ROOT/"tests/test_linyi_cargo_sensitivity.py",
             HERE/"CenterProbe.java.txt", ROOT/"tests/test_linyi_cargo_history_check.py",
             ROOT/"tests/test_linyi_cargo_file_links.py"]
    for folder in ("linyi_cargo_fit","linyi_v21","linyi_mech","linyi_foundation","linyi_automation"):
        base = ROOT/"experiments"/folder
        files.extend(p for p in base.glob("*.py") if p.name not in ("plot_results.py","verify_workbook.py"))
    for name in ("linyi_automation/Facility.java.txt","linyi_automation/scene.json","linyi_v21/development.json",
                 "linyi_mech/settings.json","linyi_cargo_fit/Probe.java.txt","linyi_cargo_fit/contract.json"):
        files.append(ROOT/"experiments"/name)
    files.append(ROOT/"src/linyiAutomation/simulate.ts")
    output={}
    for path in files:
        rel=path.relative_to(ROOT)
        dst=dest/rel
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(path,dst)
        output[rel.as_posix()]=digest(dst)
        check(output[rel.as_posix()]==digest(path),"snapshot mismatch")
    return output


def batch():
    start=now()
    stem=start.strftime("RUN_%Y%m%d_%H%M%S_fit")
    folder=TOPIC/stem
    n=1
    while folder.exists() or (VAULT/folder.name).exists():
        n+=1
        folder=TOPIC/(stem+f"_{n:02}")
    private=VAULT/folder.name
    check(private.resolve().is_relative_to(PRIVATE.resolve()) and not private.resolve().is_relative_to(ROOT.resolve()),
          "not a private directory")
    folder.mkdir(parents=True,exist_ok=False)
    m=dict(run_id=folder.name,start_time=start.isoformat(),mode=CONTRACT["mode"],status="PARTIAL",
           stage="source",exit_code=None,algorithm_version=CONTRACT["version"],business_rules="WHOLE_ORDER_SAME_VEHICLE_V1",
           dispatch_authorized=False,production_enabled=False,optimization=False,fleet="frozen dimensions only",
           solver_parameters=None,random_seed=None,clock_estimate_seed=CONTRACT["clock_seed"],clock_variants=CONTRACT["clock_sensitivity"],
           command="python -B -X utf8 -m experiments.linyi_cargo_fit.run",cwd="showcase-workbench",
           environment=dict(python=platform.python_version(),platform=platform.platform(),openpyxl=openpyxl.__version__,pyarrow=pyarrow.__version__),
           source_hashes={},config_hash=digest(HERE/"contract.json"), private_output=private.relative_to(ROOT.parent).as_posix(),
           scope="2026-04-01 F11 existing 1399 development orders only",data_hash={},
           data_note="F11 read only. V2.1 frozen extension and clock, synthetic LY-AUTO-2.0 teaching ledger. No actual physical claims.")
    pinned={}
    log=folder/"run.log"
    def stage(s):
        m["stage"]=s
        with log.open("a",encoding="utf-8") as f:
            f.write(now().isoformat()+" "+s+"\n")
        save(folder/"manifest.json",m)
    try:
        private.mkdir(parents=True,exist_ok=False)
        m["git_commit"]=git("rev-parse","HEAD")
        m["git_dirty"]=bool(git("status","--porcelain","--untracked-files=normal"))
        m["source_hashes"]=snapshot(folder/"source")
        stage("pin_and_reconstruct")
        inputs=acquire(pinned)
        stage("cross_file_lookup")
        links=file_audit(inputs,pinned)
        check(not any(links["totals"]["recovered_orders"].values()) and not links["totals"]["direct_orders"],
              "new independent evidence requires joint review")
        archive, detail=archive_check(inputs,pinned)
        trips=trip_diagnostics(pinned)
        stage("historical_name_reference")
        historical, combined=analyze_history(inputs,pinned)
        check(historical["threshold"]==CONTRACT["same_name_reference_minimum"],"history threshold")
        stage("synthetic_reference")
        native, normal, probe=execute_native(folder/"native")
        native.update(confirm_probes(inputs["scene"],normal,probe))
        ref=confirm_reference(inputs["scene"],normal)
        save(folder/"native_checks.json",native)
        stage("synthetic_short_lot")
        save(folder/"short_lot_checks.json",small_check(folder/"native",inputs["scene"]))
        m["environment"].update({k:native[k] for k in ("java","javac","dependencies")})
        stage("coordinate_regression")
        probes=run_probes(folder/"grip")
        m["synthetic_coordinate_probes"]=len(probes["cases"])
        stage("offline_screen")
        rows,units,shapes,refs=build(inputs,ref)
        priorities(rows)
        results=summary(inputs,rows,units,shapes,ref)
        results["diagnostics"]=overlays(inputs["scene"],ref,rows,units)
        stage("paired_shape_sensitivity")
        grid=[]
        results["sensitivity"]=analyze(inputs,rows,detail=grid)
        stage("offline_identity_and_clock")
        groups=attach_records(rows,detail,combined)
        estimates=clock_diagnostics(inputs,pinned,rows)
        results["files"]=dict(links=links,history=historical,by_group=groups,archive=archive,trips=trips,clocks=estimates)
        check(sum(historical["status_counts"].values())==CONTRACT["sample"] and
              {k:v for k,v in historical["status_counts"].items() if v}==groups["all"],"coverage counts")
        stage("export")
        for filename,records in (("tickets",rows),("pallets",units),("profiles",shapes),("row_index",refs),
                                 ("shape_grid",grid),
                                 ("verification",[r for r in rows if r["priority"]])):
            dump_lines(private/(filename+".jsonl"),records)
        export_public(folder,results)
        stage("independent_readback")
        m["checks"]=audit(private,folder)
        save(folder/"readback.json",m["checks"])
        verify_unchanged(pinned)
        check(all(digest(ROOT/name)==value for name,value in m["source_hashes"].items()),"concurrent source change")
        m["status"]="SUCCESS"
        m["exit_code"]=0
        stage("complete")
    except BaseException as exc:
        m.update(status="FAILED",exit_code=1,error_type=type(exc).__name__,
                 trace=[dict(file=Path(s.filename).name,line=s.lineno,function=s.name)
                        for s in traceback.extract_tb(exc.__traceback__)])
        reason=str(exc)
        if type(exc) is ValueError and len(reason)<200 and not any(token in reason for token in ("/","\\","'","@")):
            m["error"]=reason
        else:
            m["error"]="diagnose at recorded location, private values withheld"
        m["missing"]="results after "+m["stage"]
        print(m["error_type"],m["error"],m["trace"][-2:])
    finally:
        m["end_time"]=now().isoformat()
        m["data_hash"]=hashes_of(pinned)
        m["outputs"]={x.relative_to(folder).as_posix():digest(x) for x in folder.rglob("*")
                      if x.is_file() and x!=folder/"manifest.json" and "source" not in x.relative_to(folder).parts}
        m["private_hashes"]={x.name:digest(x) for x in private.glob("*.jsonl")}
        save(folder/"manifest.json",m)
        print(folder.name,m["status"],m["stage"])
    return m["exit_code"]


if __name__=="__main__":
    sys.exit(batch())
