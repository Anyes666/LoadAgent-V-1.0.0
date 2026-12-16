"""Compile and run with the local PLE. Requires Windows and a locally activated copy."""
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone, timedelta
import lxml
from .make import HERE, ROOT, PARENT, PLE, ENGINE, STAMP, sha, read, render
import json


def now():
    return datetime.now(timezone(timedelta(hours=8)))


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,encoding="utf-8",errors="replace").strip()


def main():
    start=now()
    folder=ROOT/"artifacts/linyi_anylogic"/start.strftime("RUN_%Y%m%d_%H%M%S_ple")
    folder.mkdir(parents=True,exist_ok=False)
    print(folder.name, flush=True)
    profile=Path(tempfile.mkdtemp(prefix="LoadAgentPLE_"))
    print("workspace",profile.name,flush=True)
    m=dict(run_id=folder.name,started_at=start.isoformat(),mode="local PLE independent scheduling",
           git_commit=git("rev-parse","HEAD"),git_dirty=bool(git("status","--porcelain")),
           algorithm_version="LY-PLE-CELL-01",parent=PARENT.name,config_hash=sha(HERE/"Cell.java.txt"),
           command="python -B -X utf8 -m experiments.linyi_anylogic.launch",cwd=ROOT.name,
           random_seed=None,seed_note="fixed synthetic world, parent seed 12013, no draws",
           scope="LY-V2.1-01, fixed 8 trips, synthetic only, 64 masks + 2 outages",
           run_args=["AnyLogic.exe","-data","<unique temp workspace>","-r","LoadAgentCell.alp","Simulation"],
           environment=dict(edition="Personal Learning Edition",version=STAMP,python=platform.python_version(),
                            lxml=lxml.__version__,os=platform.platform(),cpu_count=os.cpu_count()),
           data_hash={"synthetic world.json":sha(PARENT/"world.json")},source_hashes={},
           status="FAILED",stage="build",exit_code=1,production_enabled=False)
    p=None
    try:
        if not ENGINE.exists() or not (PLE/"AnyLogic.exe").exists():
            raise RuntimeError("requires AnyLogic 8.9.10 PLE")
        m["environment"].update(engine=sha(ENGINE),launcher=sha(PLE/"AnyLogic.exe"))
        (folder/"source").mkdir()
        for src in HERE.iterdir():
            if src.is_file() and src.suffix in (".xml",".py",".txt"):
                shutil.copyfile(src,folder/"source"/src.name)
                m["source_hashes"][src.name]=sha(src)
        model=render(folder)
        m["model_sha256"]=sha(model)
        m["stage"]="native experiment"
        # The PLE launcher appends UI shutdown records after a Simulation finishes.
        # Freeze its console at model completion and keep the live log in the workspace.
        with (profile/"launcher.log").open("xb") as log:
            p=subprocess.Popen([str(PLE/"AnyLogic.exe"),"-data",str(profile),"-r",str(model),"Simulation"],
                               cwd=folder,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
            print("own process",p.pid,flush=True)
            m["launcher_pid"]=p.pid
            for _ in range(300):
                if list(folder.glob("native_*/failed.txt")):raise RuntimeError("simulation failure")
                if list(folder.glob("native_*/complete.txt")):break
                if p.poll() is not None:raise RuntimeError("launcher finished before recording results")
                time.sleep(0.5)
            else:raise RuntimeError("missing completion marker")
        result,=list(folder.glob("native_*/complete.txt"))
        assert "cells=66" in result.read_text()
        assert sha(model)==m["model_sha256"]
        m.update(native=result.parent.name,stage="native output ready for independent reconciliation",
                 status="SUCCESS",exit_code=0)
    except Exception as e:
        m["error"]=str(e)[:140]
        raise
    finally:
        if (profile/"launcher.log").is_file():
            shutil.copyfile(profile/"launcher.log",folder/"console.log")
        meta=profile/".metadata"/".log"
        if meta.is_file():
            lines=meta.read_text(encoding="utf-8",errors="replace").splitlines()
            markers=("Generate build sources","Start Simulation experiment","damaged ids of elements")
            safe=[s for s in lines if s.startswith("!MESSAGE") and any(k in s for k in markers)]
            (folder/"native_start.txt").write_text("\n".join(safe),encoding="utf-8")
        m.update(ended_at=now().isoformat(),launcher_exit_at_capture=(p.poll() if p else None),
                 outputs={v.relative_to(folder).as_posix():sha(v) for v in folder.rglob("*")
                          if v.is_file() and (v.suffix in (".alp",".csv",".txt",".xml",".py") or v.name=="console.log")})
        (folder/"manifest.json").write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding="utf-8")
        print(m["status"],m["stage"],flush=True)


if __name__=="__main__":
    main()
