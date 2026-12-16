"""Small development run. Never publish private orders, trips or timestamps to the browser."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import gzip
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess

import openpyxl
from experiments.linyi_v21.inputs import ROOT, check, digest, read
from .supply import assemble, fixed_world
from .flow import run
from .audit import reconcile

HERE = Path(__file__).resolve().parent
PRIV = Path("企业数据/LoadAgent_临沂V21_机械化开发")
FIELDS = ("labor_s", "roster", "late_tickets", "departure_48h_over", "dwell_s",
          "truck_wait_s", "elapsed_s", "manual_jobs", "diverted", "established_profit",
          "peak_before_inspection", "max_time_to_inspection_s","min_slack_s")


def now():
    return datetime.now(timezone(timedelta(hours=8)))


def save(path, obj):
    with path.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def files(root):
    return {p.relative_to(root).as_posix(): digest(p)
            for p in sorted(root.rglob("*")) if p.is_file()}


def snapshot(out):
    src = [p for p in HERE.glob("*") if p.suffix in (".json", ".js", ".py", ".html")]
    src += [ROOT / "experiments/linyi_v21" / k for k in
            ("__init__.py","inputs.py","verify.py","resources.py","scope.json")]
    src += [ROOT / "tests/test_linyi_mech.py"]
    if (ROOT / "experiments/__init__.py").is_file():
        src.append(ROOT / "experiments/__init__.py")
    for p in src:
        dest = out / p.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)
        check(digest(p) == digest(dest), "snapshot")
    return files(out)


def execute(world, cfg, vehicles, private=False):
    result = {}
    for case in cfg["scenarios"]:
        if private and "outage" in case:
            continue  # synthetic clock has a different origin
        log = run(world, cfg, case)
        log["summary"] = reconcile(world, log, cfg, vehicles)
        result[case["id"]] = log
    return result


def variations(world, cfg, vehicles):
    base = next(c for c in cfg["scenarios"] if c["id"] == "A2")
    for step in ("scan", "build", "wrap", "move", "one_cart", "slower"):
        cc = deepcopy(cfg)
        case = dict(base, id="A2_" + step)
        if step == "one_cart":
            cc["site"]["transporters"] = 1
        elif step == "slower":
            # Round each automated coefficient up to whole seconds.
            for key, indices in (("transfer",[1]), ("empty_return",[1]), ("induct",[2,3]),
                                 ("palletize",[2,3]), ("wrap",[2,3])):
                for j in indices:
                    cc["seconds"][key][j] = (cc["seconds"][key][j]*6 + 4)//5
        else:
            case["manual_steps"] = [step]
        log = run(world,cc,case)
        log["summary"] = reconcile(world,log,cc,vehicles)
        yield step, dict(site=cc["site"],seconds=cc["seconds"],log=log)


def redact(world, results):
    info = {k:world["info"][k] for k in ("ticket_count","unit_count","pieces","partition")}
    info["start"] = 0
    rows = {}
    for k, r in results.items():
        z = {x:r["summary"][x] for x in FIELDS}
        z["end"] = z["elapsed_s"]
        rows[k] = {"summary":z}
    return info,rows


def station_cases(world, cfg, vehicles):
    """Each bit toggles one operation, its staffing, service time and workstation count."""
    steps = ("scan", "build", "wrap", "move")
    for staff in range(1,5):
        for mask in range(16):
            manual=[op for i,op in enumerate(steps) if not mask & (1<<i)]
            case=dict(id=f"P{staff}_{mask}",workers=staff,auto=bool(mask),manual_steps=manual)
            log=run(world,cfg,case)
            log["summary"]=reconcile(world,log,cfg,vehicles)
            yield staff,mask,log


def render(world, cfg, runs, coverage, enterprise, sensitivity, matrix):
    slim = {k:{x:v[x] for x in ("events","intervals","depart","summary")} for k,v in runs.items()}
    obj = dict(world=world, configs=cfg["scenarios"], settings=cfg, runs=slim,
               enterprise=enterprise, coverage=coverage, sensitivity=sensitivity,matrix=matrix)
    data = json.dumps(obj,ensure_ascii=False,separators=(",",":"),allow_nan=False).replace("</","<\\/")
    base = (HERE/"replay.html").read_text(encoding="utf-8")
    code = (HERE/"replay.js").read_text(encoding="utf-8")
    return base.replace("__MODEL__",data).replace("__CODE__",code)


def git(*a):
    return subprocess.check_output(["git",*a],cwd=ROOT,encoding="utf-8",errors="replace").strip()


def main():
    start = now()
    base = ROOT / "artifacts/linyi_mech"
    stem = start.strftime("RUN_%Y%m%d_%H%M%S_cell")
    idx = 0
    while True:
        name = stem if not idx else f"{stem}_{idx}"
        out, private = base/name, ROOT.parent/PRIV/name
        if not private.exists() and not out.exists():
            out.mkdir(parents=True,exist_ok=False)
            break
        idx += 1
    m = dict(run_id=name,start_time=start.isoformat(),mode="warehouse_development_fixed_trips",
             command="python -B -X utf8 -m experiments.linyi_mech.build",cwd=ROOT.name,
             status="FAILED",exit_code=1,stage="snapshot",production_enabled=False,dispatch_authorized=False,
             environment=dict(python=platform.python_version(),openpyxl=openpyxl.__version__,
                              os=platform.platform(),cpu_count=os.cpu_count(),arch=platform.machine()))
    try:
        private.mkdir(parents=True,exist_ok=False)
        m.update(git_commit=git("rev-parse","HEAD"), git_dirty=bool(git("status","--porcelain")),
                 source_hashes=snapshot(out/"source"))
        cfg = read(HERE/"settings.json")
        m.update(config_hash=digest(HERE/"settings.json"),random_seed=cfg["seed"],
                 algorithm_version=cfg["version"],policy=cfg["policy"],scope="LY-V2.1-01",
                 fleet="8 fixed trips, 4 contract and 4 spot, single stop",
                 stage="check inputs",private_output=(PRIV/name).as_posix())
        _, vehicles, parent = fixed_world(cfg)
        m["data_hash"] = dict(cfg["source"], vehicles=parent["outputs"]["vehicles.json"],
                              scope_files=read(ROOT/"experiments/linyi_v21/scope.json")["files"],
                              enterprise_parent=parent["private_hashes"]["2026_base.jsonl"])
        m["data_note"] = ("DWG is a design reference only. Generated synthetic input and controlled "
                          "enterprise extension use supply.assemble, no raw source files are changed.")
        m["parent_private_reference"] = parent["private_output"] + "/2026_base.jsonl"
        save(out/"vehicles.json",vehicles)
        m["stage"]="synthetic"
        w = assemble(cfg)
        save(out/"world.json",w)
        m["data_hash"]["synthetic"] = digest(out/"world.json")
        cases = execute(w,cfg,vehicles)
        save(out/"cases.json",cases)
        sensitivity = {}
        for key, r in variations(w,cfg,vehicles):
            save(out/f"variant_{key}.json",r)
            sensitivity[key]=r["log"]["summary"]
        m["stage"]="station combinations"
        matrix=[]
        with gzip.GzipFile(filename=str(out/"station_cases.jsonl.gz"),mode="xb",mtime=0) as stream:
            for staff,mask,log in station_cases(w,cfg,vehicles):
                stream.write((json.dumps(log,separators=(",",":"))+"\n").encode("utf-8"))
                z=log["summary"]
                matrix.append(dict(mask=mask,workers=staff,**{f:z[f] for f in FIELDS}))
                ref={(4,0):"M4",(2,0):"M2",(2,15):"A2",(1,15):"A1"}.get((staff,mask))
                if ref:
                    check(z==cases[ref]["summary"],"scenario mismatch")
        check(len(matrix)==64,"incomplete station comparisons")
        m["stage"]="enterprise extension"
        e = assemble(cfg,True)
        save(private/"world.json",e)
        real = execute(e,cfg,vehicles,True)
        save(private/"cases.json",real)
        coverage, enterprise = redact(e,real)
        m["stage"]="summary and replay"
        save(out/"summary.json",dict(synthetic=w["info"],coverage=coverage,
                                     runs={k:v["summary"] for k,v in cases.items()},
                                     enterprise={k:v["summary"] for k,v in enterprise.items()},
                                     sensitivity=sensitivity,matrix=matrix))
        page = render(w,cfg,cases,coverage,enterprise,sensitivity,matrix)
        (out/"仓配少人化回放.html").write_text(page,encoding="utf-8")
        m.update(status="SUCCESS",exit_code=0,stage="complete",counts=dict(
            synthetic=len(cases),variations=len(sensitivity),enterprise=len(real),matrix=len(matrix)))
    except Exception as err:
        m.update(error_type=type(err).__name__,
                 missing="See stage and recorded output hashes. Later stages did not finish.")
        raise
    finally:
        m.update(end_time=now().isoformat(),outputs=files(out),private_hashes=files(private))
        save(out/"manifest.json",m)
        print(name, m["status"], m["stage"])


if __name__=="__main__":
    main()
