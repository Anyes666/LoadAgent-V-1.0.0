"""Run the isolated React build and two-engine verification. Never starts a server."""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from .fixture import HERE, ROOT, digest, read, require, validate
from .run_ple import clock, git, files


def dump(path, obj):
    path.write_text(json.dumps(obj,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")


def record(acceptance):
    acceptance=acceptance.resolve()
    accept=acceptance.relative_to(ROOT).as_posix()
    task=HERE.relative_to(ROOT).as_posix()
    base=ROOT/"artifacts/linyi_automation"
    start=clock()
    name=start.strftime("RUN_%Y%m%d_%H%M%S_react")
    out=base/name
    n=1
    while out.exists():
        n+=1
        out=base/(name+"_"+str(n))
    out.mkdir(parents=True)
    print(out.name,flush=True)
    output=out.relative_to(ROOT).as_posix()
    cmd='python -B -X utf8 -m experiments.linyi_automation.run_react "'+accept+'"'
    html=output+"/临沂自动化仓.html"
    logs=out/"logs"
    logs.mkdir()
    m=dict(run_id=out.name,started_at=start.isoformat(),mode="React 3D offline and dual-engine checks",
           command=cmd,cwd=ROOT.name,git_commit=git("rev-parse","HEAD"),git_dirty=bool(git("status","--porcelain")),
           algorithm_version="LY-AUTO-2.0",policy="fixed manifests and deterministic precedence",
           scenario="9 teaching cases",random_seed={"upstream_fixed":12013,"simulation":None},
           optimization=False,production=False,authority="SIMULATION_ONLY",environment={},commands=[],
           status="FAILED",stage="snapshot",exit_code=1,source_hashes={},data_hash={})

    def step(label,argv):
        m["stage"]=label
        print(label,flush=True)
        log=logs/(label+".txt")
        entry={"step":label,"argv":argv,"output":log.relative_to(out).as_posix()}
        m["commands"].append(entry)
        env={**os.environ,"PYTHONUTF8":"1","PYTHONDONTWRITEBYTECODE":"1","NO_COLOR":"1"}
        if label=="replay-tests":
            src=base/runs["Audit"]
            env["LY_AUTOMATION_NATIVE"]=str(src/read(src/"manifest.json")["native"])
            entry["LY_AUTOMATION_NATIVE"]=(src/read(src/"manifest.json")["native"]).relative_to(ROOT).as_posix()
        with log.open('xb') as dest:
            proc=subprocess.run(argv,stdout=dest,stderr=subprocess.STDOUT,cwd=ROOT,env=env,timeout=1500)
        entry["exit_code"]=proc.returncode
        if proc.returncode!=0:
            print(log.read_text(encoding='utf8',errors='replace')[-900:],flush=True)
        require(proc.returncode==0,label+" failed. See "+entry["output"])
    try:
        react=ROOT/"src/linyiAutomation"
        src=out/"source"
        paths=[*HERE.glob("*.py"),*HERE.glob("*.mjs"),*HERE.glob("*.js"),*HERE.glob("*.java.txt"),HERE/"scene.json",
               HERE/"requirements-check.txt",HERE.parent/"linyi_anylogic/shell.xml",
               ROOT/"src/centre3d/contactShadow.ts",*react.glob("*.ts"),*react.glob("*.tsx"),react/"style.css",
               HERE.parent/"linyi_foundation/scene.json",HERE.parent/"linyi_foundation/fixture.py",
               *sorted((ROOT/"tests").glob("test_linyi_automation*.py")),ROOT/"tests/test_linyi_automation_engine.mjs",
               ROOT/"tsconfig.json",ROOT/"package.json",ROOT/"package-lock.json",acceptance/"实机逐项运行.py",
               acceptance/"原生运行选择.json"]
        for path in paths:
            target=src/path.relative_to(ROOT)
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,target)
        m["source_hashes"]=files(src)
        modules=["react","react-dom","scheduler","three","vite","typescript"]
        m["environment"]={
            "os":platform.platform(),"cpu_count":os.cpu_count(),"python":platform.python_version(),
            "python_modules":{k:importlib.metadata.version(k) for k in ("lxml","pytest","playwright")},
            "node":subprocess.check_output(["node","--version"],encoding="utf8").strip(),
            "packages":{k:read(ROOT/"node_modules"/k/"package.json")["version"] for k in modules},
            "package_sha256":digest(ROOT/"package.json"),"lock_sha256":digest(ROOT/"package-lock.json"),
            "render":"isolated headless Chrome, offline local HTML, WebGL2 D3D11 / SwiftShader / no WebGL",
        }
        scenario=read(HERE/"scene.json")
        validate(scenario)
        m["config_hash"]=digest(HERE/"scene.json")
        m["data_hash"]["teaching_scene"]=m["config_hash"]
        runs=read(acceptance/"原生运行选择.json")
        m["native_runs"]=runs
        for key,name in runs.items():
            origin=base/name
            meta=read(origin/"manifest.json")
            require(origin.parent.resolve()==base.resolve() and origin.name==name and meta["status"]=="SUCCESS","无效原生对照")
            for rel,expected in meta['outputs'].items():
                require(digest(origin/rel)==expected, f"原生对照变更 {key}/{rel}")
            m["data_hash"][key]={"manifest":digest(origin/"manifest.json"),"model":meta["model_sha256"],
                                 "reference":name+"/manifest.json","kind":"PLE_NATIVE_SAMPLES"}
        m["data_hash"]["原生运行选择.json"]=digest(acceptance/"原生运行选择.json")
        m["data_hash"]["upstream_training_scene"]=digest(HERE.parent/"linyi_foundation/scene.json")
        py=[sys.executable,"-B","-X","utf8","-m"]
        step("python-tests",py+["pytest","-p","no:cacheprovider","-q","--tb=short",
             *[p.relative_to(ROOT).as_posix() for p in sorted((ROOT/"tests").glob("test_linyi_automation*.py"))]])
        step("replay-tests",["node","--test","--test-reporter=spec","tests/test_linyi_automation_engine.mjs"])
        step("types",["node","node_modules/typescript/bin/tsc","--noEmit","--pretty","false"])
        step("independent-audit",py+["experiments.linyi_automation.validate",accept,output+"/checks"])
        step("dual-engine",["node",task+"/crosscheck.mjs",accept,output+"/checks",output+"/双端交叉核验.json"])
        step("build",["node",task+"/build.mjs",accept,html])
        step("browser",py+["experiments.linyi_automation.browser_check",html,accept,output+"/浏览器"])
        results=read(out/"浏览器/浏览器核验.json")
        compared=read(out/"双端交叉核验.json")
        m["stage"]="verification"
        require(results["file_sha256"]==digest(ROOT/html),"HTML 与浏览器核验目标不一致")
        require(compared["status"]==results["status"]=="PASS","未通过双端核验")
        require(set(results["cases"])==set(compared["cases"]) and
                all(v["json_sha256"]==compared["cases"][k]["canonical_sha256"] for k,v in results["cases"].items()),
                "浏览器导出与双端核验不一致")
        require(all(digest(ROOT/f)==h for f,h in m["source_hashes"].items()),"核验期间改动源码")
        require(len(results["clips"])==21 and results['matrices']['distinct_gantry_pallets']==46,"incomplete browser check")
        m["environment"]["browser"]=results["browser"]
        m.update(status="SUCCESS",exit_code=0,stage="evidence sealed",offline_html=Path(html).name)
    except Exception as ex:
        m.update(error=str(ex)[:280],missing="No verified release. See stage, command log and available files.")
        raise
    finally:
        m["ended_at"]=clock().isoformat()
        m["outputs"]={k:v for k,v in files(out).items() if not k.startswith("source/")}
        dump(out/"manifest.json",m)
    print(out.name,m["status"],flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("acceptance",type=Path)
    args=parser.parse_args()
    record(args.acceptance)
