"""Generate, validate, replay or compare simulated station trajectories in fresh run directories."""
import argparse
import csv
import gzip
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .budget import ROOT, now, timed


def encoded(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",",":")).encode("utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("xb") as stream:
        stream.write(encoded(obj))


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def filehash(path):
    with path.open("rb") as stream:
        hasher = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024*1024),b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def source_map():
    files = [p for p in (ROOT/"workbench/joint_research").glob("*.py") if not p.name.startswith("replay")]
    files += list((ROOT/"reference/joint_research").glob("*.json"))
    files += [ROOT/"experiments/joint_research"/f for f in ("runner.py","budget.py","design.py")]
    files += [ROOT/"warehouse_execution/competition_docks/economic_20h"/(name+".py")
              for name in ("constraints","fleet","batch_pack","loading_sequence")]
    files.extend([ROOT/"workbench/competition/input.py", ROOT/"warehouse_execution/seven_resources.py"])
    return {p.relative_to(ROOT).as_posix():filehash(p) for p in sorted(files)}


def source_snapshot(batch):
    files = source_map()
    digest = sha(encoded(files))
    dst = batch/"source"/digest
    if not dst.exists():
        dst.mkdir(parents=True)
        for name in files:
            out = dst/name
            out.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(ROOT/name,out)
        save(dst/"files.json",files)
    return digest


def raw_rows(dir_path, name, rows):
    with gzip.open(dir_path/(name+".jsonl.gz"),"wt",encoding="utf-8",newline="\n",compresslevel=4) as stream:
        for row in rows:
            stream.write(encoded(row).decode("utf-8")+"\n")


def read_rows(path):
    with gzip.open(path,"rt",encoding="utf-8") as stream:
        return [json.loads(v) for v in stream]


def execute(args):
    import psutil
    from workbench.joint_research.scenarios import make_world,validate_world,load_world
    from workbench.joint_research.execution import simulate

    proc = psutil.Process()
    if hasattr(proc,"cpu_affinity"):
        proc.cpu_affinity([min(proc.cpu_affinity())])
    batch = args.batch.resolve()
    out = batch/"raw"/args.id
    out.mkdir(parents=True,exist_ok=False)
    spec = load(args.spec)
    config = spec.get("config",{}).copy()
    settings = spec["world"]
    imported = args.input or (batch/spec["input"] if "input" in spec else None)
    if imported:
        world = load_world(imported)
    else:
        world = make_world(**settings)
    validated = validate_world(world)
    input_hash = sha(encoded(world))
    input_file = batch/"inputs"/(input_hash+".json")
    if not input_file.exists():
        save(input_file,world)
    elif filehash(input_file)!=input_hash:
        raise ValueError("原始输入文件校验失败")
    frozen = batch/"freeze.json"
    identity = source_snapshot(batch)
    if settings.get("period")=="holdout":
        if not frozen.is_file():
            raise ValueError("最终留出尚未冻结")
        gate = load(frozen)
        if gate["source"] != identity or gate["cases"].get(args.id) != sha(encoded(spec)):
            raise ValueError("冻结版本或运行配置与预登记不一致")
    info=dict(run_id=args.id,git_commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
              git_dirty=True,source_digest=identity,source_snapshot="../../source/"+identity,config=config,
              config_hash=sha(encoded(spec)),data_hash=input_hash,input="../../inputs/"+input_file.name,
              mode="SIMULATION",start=now(),algorithm_version=spec["method"],random_seed=world.get("seed"),
              scenario=settings,rules={"schema":world.get("schema_version"),"profile":world.get("profile_version"),
                                       "template":world.get("provenance",{}).get("template_set"),
                                       "cash_schedule":world["settings"]},
              environment=dict(python=sys.version,executable=sys.executable,platform=platform.platform(),
                               threads=1,affinity=proc.cpu_affinity() if hasattr(proc,"cpu_affinity") else None),
              command=sys.argv,status="PARTIAL",validation=validated)
    try:
        start = time.perf_counter()
        result = simulate(world,spec["method"],config)
        metrics = result["metrics"]
        metrics["simulation_seconds"] = time.perf_counter()-start
        for name in ("events","plans","allocations","decisions","order_results"):
            raw_rows(out,name,result[name])
        for name,rows in result.items():
            if name not in {"events","plans","allocations","decisions","order_results","costs","metrics"} and isinstance(rows,list):
                raw_rows(out,name,rows)
        costs=result["costs"]
        with (out/"costs.csv").open("w",encoding="utf-8-sig",newline="") as stream:
            names = list(dict.fromkeys(k for row in costs for k in row)) or ["category","amount_cents"]
            writer = csv.DictWriter(stream,fieldnames=names)
            writer.writeheader()
            writer.writerows(costs)
        mem=proc.memory_info()
        metrics["peak_rss_bytes"] = int(getattr(mem,"peak_wset",mem.rss))
        diagnostics = [r.get("diagnostics") or {} for r in result["decisions"]]
        metrics["fallback_count"] = sum(1 for d in diagnostics if d.get("timeout_count",0))
        metrics["feedback_selected"] = sum(r.get("reason")=="feedback" and r.get("action")=="RELEASE"
                                           for r in result["decisions"])
        metrics["input_hu_count"] = len(world["hus"])
        metrics["input_order_count"] = len(world["orders"])
        save(out/"metrics.json",metrics)
        info.update(status="SUCCESS",exit_code=0)
    except Exception as exc:
        info.update(status="FAILED",exit_code=1,reason=repr(exc))
        raise
    finally:
        info["end"] = now()
        save(out/"manifest.json",info)


def matrix(args):
    batch = args.batch.resolve()
    jobs = load(args.matrix)
    status = 0
    for job in jobs:
        name, spec = job["id"], job["spec"]
        spec_path = batch/"specs"/(name+".json")
        if spec_path.exists():
            if sha(encoded(spec))!=filehash(spec_path):
                raise ValueError("已有任务配置与此次清单冲突 " + name)
        else:
            save(spec_path,spec)
        existing = batch/"raw"/name/"manifest.json"
        if existing.is_file() and args.resume:
            if load(existing)["status"] != "SUCCESS":
                raise ValueError("已有失败轨迹，请登记新的修复批次：" + name)
            continue
        code = timed(batch,name,args.group,["-m","experiments.joint_research.runner","case",str(batch),
                                            name,str(spec_path)],guard=args.guard,final=args.final)
        status = max(status,code)
        if code and not args.continue_on_error:
            break
    return status


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sp=p.add_subparsers(dest="op",required=True)
    c=sp.add_parser("case")
    c.add_argument("batch",type=Path)
    c.add_argument("id")
    c.add_argument("spec",type=Path)
    c.add_argument("--input",type=Path)
    m=sp.add_parser("matrix")
    m.add_argument("batch",type=Path)
    m.add_argument("matrix",type=Path)
    m.add_argument("group")
    m.add_argument("--guard",type=int,default=240)
    m.add_argument("--final",action="store_true")
    m.add_argument("--resume",action="store_true")
    m.add_argument("--continue-on-error",action="store_true")
    v=sp.add_parser("validate")
    v.add_argument("input",type=Path)
    a=p.parse_args()
    if a.op=="case":
        execute(a)
    elif a.op=="matrix":
        return matrix(a)
    else:
        from workbench.joint_research.scenarios import validate_world
        print(json.dumps(validate_world(load(a.input)),ensure_ascii=False))
    return 0


if __name__=="__main__":
    raise SystemExit(main())

