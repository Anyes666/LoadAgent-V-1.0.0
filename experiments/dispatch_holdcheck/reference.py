"""Frozen held-out roster. All simulations here use only the old reference R."""
import argparse, hashlib, platform, shutil, traceback
from pathlib import Path
from zipfile import ZipFile
from time import monotonic
from collections import Counter
from dataclasses import asdict
import ortools
from experiments.linyi_public_fifo.inputs import ROOT, digest, require, read,parse
from experiments.linyi_public_fifo.run import now,write,files,git
from experiments.linyi_transfer import run as old,inputs,policy,review
from experiments.linyi_six_recheck.journal import read_trace,journal
from experiments.linyi_frontier.run import outputs

HERE=Path(__file__).resolve().parent
BASE=ROOT/"artifacts"/HERE.name
CONFIG="bb5eb3946c02cf67d17e0c0dfb609d1a39d95c4a4d0a3a4698e8f56581e94ce5"
CMD="python -B -X utf8 -m experiments.dispatch_holdcheck.reference"

def sources():
    d=old.sources()
    for name in ("__init__.py","protocol.md","design.json","reference.py"):
        d["experiments/dispatch_holdcheck/"+name]=digest(HERE/name)
    return d

def design():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol_sha256"],"preregistration")
    for name in ("prior","transfer"):
        require(digest(ROOT/cfg[name])==cfg[name+"_sha256"],"changed prior evidence")
    require(digest(old.SELECTION)==old.SEAL,"prior roster")
    return cfg

def source_panel():
    cfg=design()
    a,b=inputs.pin()
    dev,items,book,budget=inputs.load(a,b)
    prior=read(old.SELECTION)
    require(items==prior["files"] and book==prior["hashes"],"bad archived roster")
    reserve=[x for x in items if x["status"]=="RESERVED"]
    require(Counter(x["types"] for x in reserve)=={k:cfg["n"] for k in cfg["types"]},"wrong reserved scope")
    require(cfg["cap"]==a["cap"] and cfg["profiles"]==a["profiles"] and asdict(budget)==dict(
        max_nodes=cfg["nodes"],seed=cfg["seed"],deterministic_limit=2),"changed checks")
    return cfg,a,b,dev,items,book,budget

def load():
    cfg,a,b,dev,items,book,budget=source_panel()
    times={k:dev[10]["381"+k][1:] for k in cfg["profiles"]}
    used={x["unordered"]:x["number"] for x in items if "unordered" in x}
    pools={x["cargo"]:x["number"] for x in items if "cargo" in x}
    available={}
    rows=[]
    with ZipFile(ROOT/a["archive"]) as z:
        for x in sorted(items,key=lambda i:i["number"]):
            if x["status"]!="RESERVED":continue
            data=z.read(x["name"])
            row=dict(x,sha256=hashlib.sha256(data).hexdigest())
            rows.append(row)
            try:
                case=parse(data,x["name"],dict(a,types=x["types"]))
            except (ValueError,IndexError,ArithmeticError,KeyError,TypeError) as e:
                row.update(status="INVALID",problem=type(e).__name__,why=str(e)[:80])
                continue
            hashes=inputs.fingerprints(case)
            row.update(hashes,quota=case.count)
            if hashes["unordered"] in used:
                row.update(status="DUPLICATE",original=used[hashes["unordered"]])
                continue
            if hashes["cargo"] in pools:
                row.update(shared_pool=pools[hashes["cargo"]])
            used[hashes["unordered"]]=x["number"]
            pools.setdefault(hashes["cargo"],x["number"])
            row["status"]="HELD_OUT"
            for k in cfg["profiles"]:
                available[str(x["number"])+k]=(case,*times[k])
    require(0<len(available)<=80 and len(rows)==40,"reservation limit")
    ident=dict(old=book,reserved={r["name"]:r["sha256"] for r in rows},roster=old.SEAL,
               reserved_hash=inputs._hash(rows),prior=cfg["prior_sha256"],transfer=cfg["transfer_sha256"])
    return available,rows,ident,budget,b["clock"]

def begin(mode,command,src):
    cfg=design()
    t=now()
    name=t.strftime("RUN_%Y%m%d_%H%M%S_")+mode
    folder=BASE/name
    folder.mkdir(parents=True,exist_ok=False)
    m=dict(run_id=name,mode=mode,started_at=t.isoformat(),command=command,cwd=str(ROOT),
           status="PARTIAL",exit_code=None,stage="snapshot",config_hash=CONFIG,
           algorithm_version=cfg["version"],strategy_version=cfg["version"],
           strategy_id=["R"] if mode=="reference" else ["R","F","W","G"],parameters=cfg,
           git_commit=git("rev-parse","HEAD"),git_dirty=bool(git("status","--porcelain")),
           git_branch=git("branch","--show-current"),random_seed=cfg["seed"],data_hash={},
           environment=dict(python=platform.python_version(),os=platform.platform(),cpu=platform.processor(),
                            ortools=ortools.__version__),source_hashes=src(),verified=False,
           business_rules="ONE_LANE_SAME_TYPE_TWO_LAYERS_V1",supply="fixed original K",
           deployment=False,enterprise_changes=False,business_accepted=False)
    write(folder/"manifest.json",m)
    print(name,flush=True)
    return folder,m

def recorded(name,mode,src):
    p=(BASE/name).resolve()
    require(p.parent==BASE.resolve() and name==p.name and name.startswith("RUN_"),"batch path")
    m=read(p/"manifest.json")
    require(m["run_id"]==name and m["mode"]==mode and m["config_hash"]==CONFIG and m["status"]=="SUCCESS"
            and m["exit_code"]==0 and m["verified"] and m["source_hashes"]==src()==files(p/"source")
            and m["outputs"]==outputs(p),"unverified batch")
    return m

def record(mode,cmd,src,fn):
    p,m=begin(mode,cmd,src)
    def log(s):
        with (p/"run.log").open("a",encoding="utf8") as f:
            print(now().isoformat(),s,file=f)
        print(s,flush=True)
    try:
        for x in m["source_hashes"]:
            q=p/"source"/x
            q.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/x,q)
        require(files(p/"source")==m["source_hashes"],"snapshot")
        m["stage"]="inputs"
        fn(p,m,log)
        require(src()==m["source_hashes"],"changed live source")
        m.update(status="SUCCESS",exit_code=0,stage="complete",verified=True)
        log("Technical checks completed")
    except BaseException:
        (p/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",exit_code=1)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=outputs(p))
        write(p/"manifest.json",m,"w")

def reference(p,key,data,c,budget,cap):
    rows,q=read_trace(p,key,"R",data[1],c["step"])
    audit=review.validate(*data,c,"R",rows,q,budget,cap)
    left=[i for i,v in enumerate(audit["waits"],1) if v is None]
    require(len(left)+sum(len(x["sent"]) for x in rows)==60 and not audit["late"],"reference service")
    return rows,q,dict(trips=audit["trips"],left=left,queries=len(q),unknown=audit["unknown"],
                       fallback=audit["fallback"],waits=sum(r["action"]=="WAIT" for r in rows),
                       decision_ns=sum(r["ns"] for r in rows))

def panel(p,m,log,verify=False):
    cfg=design()
    cases,rows,ident,budget,c=load()
    if verify:
        require(m["data_hash"]==ident and read(p/"roster.json")==rows and m["clock"]==c,"input drift")
    else:
        m.update(data_hash=ident,clock=c,solver=asdict(budget),stage="simulating")
        write(p/"manifest.json",m,"w")
        write(p/"roster.json",rows)
        (p/"traces").mkdir()
    start=monotonic()
    out={}
    for n,(key,data) in enumerate(sorted(cases.items()),1):
        if not verify:
            if monotonic()-start>=cfg["reference_seconds"] or now().isoformat()>=cfg["deadline"]:
                raise TimeoutError("reference cutoff")
            with journal(p/"traces"/(key+"_R.jsonl.gz")) as emit:
                policy.simulate(*data,c,"R",emit,budget,cfg["cap"])
        _,_,out[key]=reference(p,key,data,c,budget,cfg["cap"])
        log(f"R {n}/{len(cases)} checked")
    if verify:
        require(read(p/"summary.json")==out,"archived summary changed")
    else:
        write(p/"summary.json",out)
        m.update(valid_batches=len(out),input_exceptions=sum(x["status"]!="HELD_OUT" for x in rows))
    require(ident==load()[2],"input changes")

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--verify")
    args=cli.parse_args()
    if args.verify:
        m=recorded(args.verify,"reference",sources)
        panel(BASE/args.verify,m,print,True)
    else:
        record("reference",CMD,sources,panel)
