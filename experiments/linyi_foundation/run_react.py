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
    base=ROOT/"artifacts/linyi_foundation"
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
    cmd='python -B -X utf8 -m experiments.linyi_foundation.run_react "'+accept+'"'
    html=output+"/临沂仓配仿真.html"
    logs=out/"logs"
    logs.mkdir()
    m=dict(run_id=out.name,started_at=start.isoformat(),mode="React 3D offline and dual-engine checks",
           command=cmd,cwd=ROOT.name,git_commit=git("rev-parse","HEAD"),git_dirty=bool(git("status","--porcelain")),
           algorithm_version="LY-FOUNDATION-1.0",policy="fixed manifests and deterministic precedence",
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
        with log.open('xb') as dest:
            proc=subprocess.run(argv,stdout=dest,stderr=subprocess.STDOUT,cwd=ROOT,env=env,timeout=300)
        entry["exit_code"]=proc.returncode
        if proc.returncode!=0:
            print(log.read_text(encoding='utf8',errors='replace')[-900:],flush=True)
        require(proc.returncode==0,label+" failed. See "+entry["output"])
    try:
        react=ROOT/"src/linyiFoundation"
        src=out/"source"
        paths=[*HERE.glob("*.py"),*HERE.glob("*.mjs"),*HERE.glob("*.java.txt"),HERE/"scene.json",
               HERE/"requirements-check.txt",HERE.parent/"linyi_anylogic/shell.xml",
               ROOT/"src/centre3d/contactShadow.ts",*react.glob("*.ts"),*react.glob("*.tsx"),react/"style.css",
               ROOT/"tests/test_linyi_foundation.py",ROOT/"tests/test_linyi_foundation_replay.mjs",
               ROOT/"tsconfig.json",acceptance/"核对表.py"]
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
            "render":"isolated headless Chrome, offline local HTML, WebGL2 SwiftShader or no WebGL",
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
        for suffix in ("原生运行选择.json","AnyLogic核对表/模型与视角复核.json","AnyLogic核对表/逐项核验.json","原生物料库接驳检验.json"):
            m["data_hash"][suffix]=digest(acceptance/suffix)
        py=[sys.executable,"-B","-X","utf8","-m"]
        step("python-tests",py+["pytest","-p","no:cacheprovider","-q","tests/test_linyi_foundation.py","--tb=short"])
        step("replay-tests",["node","--test","--test-reporter=spec","tests/test_linyi_foundation_replay.mjs"])
        step("types",["node","node_modules/typescript/bin/tsc","--noEmit","--pretty","false"])
        step("independent-audit",py+["experiments.linyi_foundation.validate",runs["Audit"],"--save",output+"/原生复查.json"])
        require(read(out/"原生复查.json")==read(acceptance/"AnyLogic核对表/逐项核验.json"),"两次独立核验有差异")
        step("dual-engine",["node",task+"/crosscheck.mjs",accept,output+"/双端交叉核验.json"])
        step("build",["node",task+"/build.mjs",accept,html])
        step("browser",py+["experiments.linyi_foundation.browser_check",html,accept,output+"/浏览器"])
        results=read(out/"浏览器/浏览器核验.json")
        compared=read(out/"双端交叉核验.json")
        m["stage"]="verification"
        require(results["file_sha256"]==digest(ROOT/html),"HTML 与浏览器核验目标不一致")
        require(compared["status"]==results["status"]=="PASS","未通过双端核验")
        require(set(results["cases"])==set(compared["cases"]) and
                all(v["json_sha256"]==compared["cases"][k]["canonical_sha256"] for k,v in results["cases"].items()),
                "浏览器导出与双端核验不一致")
        require(all(digest(ROOT/f)==h for f,h in m["source_hashes"].items()),"核验期间改动源码")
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
