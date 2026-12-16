"""Run one isolated AnyLogic experiment, retain failures, seal evidence on completion."""
import argparse
from datetime import datetime,timezone,timedelta
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import time

import lxml
from .make import ENGINE, PLE, SHELL, BUILD, MODEL, HERE, ROOT, make, read, digest, require


def clock():
    return datetime.now(timezone(timedelta(hours=8)))


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,encoding="utf-8",errors="replace").strip()


def files(folder):
    return {x.relative_to(folder).as_posix():digest(x) for x in sorted(folder.rglob("*")) if x.is_file()}


def run(experiment,timeout):
    start=clock()
    run_id=start.strftime("RUN_%Y%m%d_%H%M%S_")+experiment.lower()
    base=ROOT/"artifacts/linyi_foundation"
    out=base/run_id
    i=1
    while out.exists():
        i+=1
        out=base/(run_id+"_"+str(i))
    out.mkdir(parents=True)
    profile=Path(tempfile.mkdtemp(prefix="LinyiBasePLE_"))
    print(out.name,profile.name,flush=True)
    cmd=f"python -B -X utf8 -m experiments.linyi_foundation.run_ple {experiment} --timeout {timeout}"
    m=dict(run_id=out.name,started_at=start.isoformat(),mode="training native events "+experiment,
           command=cmd,cwd=ROOT.name,status="FAILED",exit_code=1,stage="snapshot",
           git_commit=git("rev-parse","HEAD"),git_dirty=bool(git("status","--porcelain")),
           algorithm_version="LY-FOUNDATION-1.0",policy="fixed manifests and deterministic precedence",
           scenario=experiment,optimization=False,production=False,authority="SIMULATION_ONLY",
           random_seed={"upstream_fixed":12013,"simulation":None},source_hashes={},
           data_hash={"synthetic_scene":digest(HERE/"scene.json")},config_hash=digest(HERE/"scene.json"),
           environment={"os":platform.platform(),"python":platform.python_version(),"lxml":lxml.__version__,
                        "edition":"AnyLogic Personal Learning Edition","version":BUILD,"cpu_count":os.cpu_count()})
    proc=None
    try:
        src=out/"source"
        for p in [SHELL,*HERE.glob("*.py"),*HERE.glob("*.java.txt"),HERE/"scene.json",*ROOT.glob("tests/test_linyi_foundation*.py")]:
            target=src/p.relative_to(ROOT)
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(p,target)
        m["source_hashes"]=files(src)
        require(ENGINE.is_file() and (PLE/"AnyLogic.exe").is_file(),"需要 PLE 8.9.10")
        m["environment"].update(engine=digest(ENGINE),launcher=digest(PLE/"AnyLogic.exe"))
        params=read(HERE/"scene.json")
        if experiment=="RouteCheck":
            from .probe import make_probe,LIBRARY,parameters
            m["data_hash"]["library_elements"]=digest(LIBRARY)
            m["policy"]="one transporter, one pallet, native path-guided library"
            params=parameters()
            model=make_probe(out)
        else:
            model=make(out)
        m.update(stage="native experiment",model_sha256=digest(model),launcher_args=["-data","<unique workspace>","-r",model.name,experiment])
        with (profile/"launcher.log").open("xb") as log:
            proc=subprocess.Popen([str(PLE/"AnyLogic.exe"),"-data",str(profile),"-r",str(model),experiment],
                                  cwd=out,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
            m["launcher_pid"]=proc.pid
            print("PID",proc.pid,flush=True)
            deadline=time.monotonic()+timeout
            while time.monotonic()<deadline:
                if list(out.glob("LY_*/*failure.txt")):
                    raise RuntimeError("个人版模型报告异常")
                if list(out.glob("LY_*/complete.txt")):break
                if proc.poll() is not None:
                    raise RuntimeError("模型未完成时启动器已退出")
                time.sleep(0.5)
            else:
                raise RuntimeError("未在规定时间内收到完成标志")
        file,=list(out.glob("LY_*/complete.txt"))
        native=file.parent
        require(digest(model)==m["model_sha256"],"模型文件被改动")
        require(read(native/"parameters.json")==params,"内嵌输入不一致")
        expected=len(read(HERE/"scene.json")["cases"]) if experiment=="Audit" else 1
        require(f"cases={expected}" in file.read_text(encoding="utf-8").splitlines(),"情景缺失")
        require((native/"engine.txt").read_text().splitlines()[:2]==["com.anylogic.engine.Engine",experiment],"运行环境不符")
        m.update(status="SUCCESS",exit_code=0,stage="native complete",native=native.name)
    except Exception as err:
        m["error"]=str(err)[:200]
        m["missing"]="No verified completion at capture; see stage and archived output list."
        raise
    finally:
        if (profile/"launcher.log").exists():
            shutil.copyfile(profile/"launcher.log",out/"console.log")
        meta=profile/".metadata"/".log"
        if meta.is_file():
            notes=meta.read_text(encoding="utf-8",errors="replace").splitlines()
            markers=("Generate build sources","Start "+experiment+" experiment","damaged ids of elements")
            (out/"startup.txt").write_text("\n".join(v for v in notes if v.startswith("!MESSAGE")and any(x in v for x in markers)),encoding="utf-8")
        m.update(ended_at=clock().isoformat(),outputs=files(out),launcher_exit_at_capture=proc.poll() if proc else None)
        (out/"manifest.json").write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding="utf-8")
        print(m["status"],m["stage"],flush=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("experiment",choices=["Audit","Simulation","BlockedBay","DockDetail","PackingDetail","TransferDetail","RouteCheck"])
    cli.add_argument("--timeout",type=int,default=360)
    ns=cli.parse_args()
    run(ns.experiment,ns.timeout)
