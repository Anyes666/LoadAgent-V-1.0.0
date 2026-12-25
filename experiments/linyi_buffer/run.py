"""A bounded late-registration error on documented W5 intervals."""
import argparse
import ortools
from pathlib import Path
from time import monotonic
import platform
import shutil
import traceback

from experiments.linyi_public_fifo.run import write,now,git,files
from experiments.linyi_public_fifo.inputs import read,digest,require,ROOT
from experiments.linyi_frontier import run as offline
from experiments.linyi_tiling import run as tiling
from experiments.linyi_tiling import corner
from experiments.linyi_window_plan import engine,run as window
from . import robust
import subprocess

BASE=ROOT/"artifacts"/"linyi_buffer"
HERE=Path(__file__).resolve().parent
CONFIG="a82709bc4d1bf0ffc34d0318e3d9c6014c51da7c3e0cb7dd17fe85cff35c99b1"
CMD="python -B -X utf8 -m experiments.linyi_buffer.run"


def sources():
    src=window.sources()
    for f in [*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",
              *(ROOT/"tests").glob("test_linyi_buffer*.py")]:
        src[f.relative_to(ROOT).as_posix()]=digest(f)
    return src


def inputs():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol_sha256"],
            "protocol")
    parent=window.BASE/cfg["parent"]
    require(digest(parent/"manifest.json")==cfg["parent_sha256"],"parent")
    m=window.recorded(cfg["parent"])
    prev,_,proof,_,src,ident=window.inputs()
    require(m["data_hash"]==ident and prev["horizons"][-1]==5,"source changed")
    return cfg,parent,proof,prev,src,ident


def recorded(name):
    require(Path(name).name==name and name.startswith("RUN_") and (BASE/name).resolve().parent==BASE.resolve(),
            "batch identifier")
    out=BASE/name
    m=read(out/"manifest.json")
    require(m["run_id"]==name and m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0
            and m["config_hash"]==CONFIG and m["source_hashes"]==files(out/"source")==sources()
            and m["outputs"]==offline.outputs(out),"changed batch")
    return m


def execute(out,pinned,log,verify=False):
    cfg,parent,proof,prev,src,ident=pinned
    _,items,c,budget,ledger,_,refs,_=src
    start=monotonic()
    checks=0
    def guard(request=False):
        nonlocal checks
        if not verify and monotonic()-start>=cfg["stage_seconds"]:
            raise TimeoutError("buffer cutoff")
        if request:
            require(checks<cfg["max_checks"],"buffer trial limit")
            checks+=1
    if not verify:
        (out/"blocks").mkdir()
    work=[]
    for key,(case,scans,_) in sorted(items.items()):
        old=read(parent/"files"/(key+".json"))
        summary=ledger[key]["methods"]["R"]["timeline"]
        ref=[dict(row,action=row["status"],certified=row["first"]) for row in summary]
        for start_k,end in old["plans"]["W5"]["changes"]:
            offer,ids=engine.cut(case,scans,ref,start_k,end-start_k,c)
            branch=next(x for x in old["offers"] if x["horizon"]==5 and x["start"]==start_k)
            restored=engine.restore(branch,branch["local_ids"],case,c)
            late=robust.shifted(offer,c,cfg["lag_s"])
            require(robust.safe(offer.reference,late,c),"baseline is itself exposed")
            protected=all(late[ids.index(i)]+c["ready"]<=k*c["step"]
                          for k,row in restored.items() for i in row["sent"])
            work.append((key,offer,ids,late,protected,branch["saved_s"]))
    require(len(work)==cfg["original"] and sum(int(x[4]) for x in work)==cfg["preserved"] and
            sum(not x[4] for x in work)==cfg["exposed"],"wrong stress set")
    entries=[]
    with corner.Runner() as worker:
        for key,offer,ids,late,protected,saved in work:
            if protected:
                continue
            guard()
            tag=f"{key}_{offer.start}"
            results={}
            entry=dict(key=key,start=offer.start,end=offer.end,nominal_s=saved)
            for label,whole in [("full",True),("any",False)]:
                r=robust.solve(offer,c,late,whole,worker,cfg,guard)
                robust.audit(offer,c,late,r)
                results[label]=r
                entry[label]={v:r[v] for v in ("status","upper_s","saved_s","states","unknown")}
                require((r["saved_s"] or 0)<=saved,"better than unrestricted result")
            require((entry["full"]["upper_s"] or 0)<=(entry["any"]["upper_s"] or 0),"wrong nesting")
            tiling.validate_or_write(out/"blocks"/(tag+".json"),dict(ids=list(ids),plans=results),verify)
            entries.append(entry)
            log(f"{tag} full={entry['full']['status']} any={entry['any']['status']}")
    kept=sum(r[-1] for r in work if r[4])
    nominal=sum(r[-1] for r in work)
    total={}
    for x in ("full","any"):
        total[x]=dict(feasible=sum(bool(r[x]["saved_s"]) for r in entries),
                    impossible=sum(r[x]["status"]=="IMPOSSIBLE" for r in entries),
                    preserved_s=kept+sum(r[x]["saved_s"] or 0 for r in entries),
                    possible_s=kept+sum(r[x]["upper_s"] or 0 for r in entries))
    answer=dict(attempts=checks,protected=cfg["preserved"],lag_s=cfg["lag_s"],
        total_s=nominal,prior_protected_s=kept,at_risk=entries,results=total)
    tiling.validate_or_write(out/"summary.json",answer,verify)
    return answer


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--verify")
    a=cli.parse_args()
    if a.verify:
        m=recorded(a.verify)
        pinned=inputs()
        require(m["data_hash"]==pinned[5],"data changed")
        result=execute(BASE/a.verify,pinned,lambda s:print(s,flush=True),True)
        require(result["attempts"]==m["attempts"],"coverage")
        print("Rechecked stressed intervals, both start choices and their evidence.")
        return
    start=now()
    key=start.strftime("RUN_%Y%m%d_%H%M%S_buffer")
    out=BASE/key
    out.mkdir(parents=True)
    print(key,flush=True)
    cfg=read(HERE/"design.json")
    m=dict(run_id=key,started_at=start.isoformat(),mode="protected_blocks",status="PARTIAL",verified=False,
           stage="snapshot",exit_code=None,command=CMD,cwd=str(ROOT),config_hash=CONFIG,parameters=cfg,
           source_hashes=sources(),git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
           git_dirty=bool(git("status","--porcelain")),algorithm_version=cfg["version"],
           strategy_id="BOUNDED_LATE_REGISTRATIONS",strategy_version=cfg["version"],random_seed=cfg["seed"],
           environment=dict(os=platform.platform(),cpu=platform.processor(),python=platform.python_version(),ortools=ortools.__version__),
           business_rules="ONE_LANE_SAME_TYPE_TWO_LAYERS_V1",supply="original K",
           privacy="no ticket scans or absolute per-ticket wait times",data_hash={},deployment=False,
           business_accepted=False)
    write(out/"manifest.json",m)
    def log(line):
        with (out/"run.log").open("a",encoding="utf8") as handle:
            print(now().isoformat(),line,file=handle)
        print(line,flush=True)
    try:
        for p in m["source_hashes"]:
            target=out/"source"/p
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/p,target)
        require(files(out/"source")==m["source_hashes"],"source snapshot changed")
        for name in ("java","javac"):
            m["environment"][name]=subprocess.check_output([name,"-version"],stderr=subprocess.STDOUT,
                                                           encoding="utf8").splitlines()[0]
        m["stage"]="inputs"
        pinned=inputs()
        m.update(data_hash=pinned[5],clock=pinned[4][2],stage="study")
        write(out/"manifest.json",m,"w")
        result=execute(out,pinned,log)
        require(sources()==m["source_hashes"] and inputs()[5]==m["data_hash"],"source drift")
        m.update(status="SUCCESS",verified=True,exit_code=0,stage="complete",
                 attempts=result["attempts"])
        log("Audited exposed blocks. Fixed sequence, fixed commitments, one-sided delay only.")
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",exit_code=1,verified=False)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=offline.outputs(out))
        write(out/"manifest.json",m,"w")


if __name__=="__main__":
    main()
