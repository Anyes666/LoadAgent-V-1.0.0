"""Short-window signals and conditional advances. Only P0 and P2 see current cargo alone."""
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
from experiments.linyi_rejoin import run as rejoin
from experiments.linyi_shadow_fill import run as shadow
from experiments.linyi_signal import panel
from experiments.linyi_six_recheck.journal import read_trace
from . import replay

BASE=ROOT/"artifacts"/"linyi_notice"
HERE=Path(__file__).resolve().parent
CONFIG="c8ab513d2df6f0cfd4c16de5bd06982d6c99a2c579f481220b84c3c63373eae1"
CMD="python -B -X utf8 -m experiments.linyi_notice.run"


def sources():
    src={**rejoin.sources(),**shadow.sources()}
    for f in [*HERE.glob("*.py"),HERE/"design.json",HERE/"protocol.md",
              *(ROOT/"tests").glob("test_linyi_notice*.py")]:
        src[f.relative_to(ROOT).as_posix()]=digest(f)
    return src


def inputs():
    cfg=read(HERE/"design.json")
    require(digest(HERE/"design.json")==CONFIG and digest(HERE/"protocol.md")==cfg["protocol_sha256"],
            "protocol")
    parent=shadow.BASE/cfg["parent"]
    require(digest(parent/"manifest.json")==cfg["parent_sha256"],"parent")
    m=shadow.recorded(cfg["parent"],"study")
    previous,src,_,regular=shadow.inputs()
    require(m["data_hash"]==regular and all(cfg[k]==previous[k] for k in
        ("seed","workers","max_nodes","deterministic_limit","cap")),"source changed")
    proof=rejoin.BASE/cfg["ideal"]
    require(digest(proof/"manifest.json")==cfg["ideal_sha256"],"wrong independent file")
    r=rejoin.recorded(cfg["ideal"])
    _,_,_,_,data,restored,_=rejoin.inputs()
    require(restored==r["data_hash"] and src[1]==data[1] and src[2:5]==data[2:5],"different cases")
    return cfg,parent,proof,previous,src,dict(regular=regular,ideal=restored)


def recorded(name):
    require(Path(name).name==name and name.startswith("RUN_") and (BASE/name).resolve().parent==BASE.resolve(),
            "batch identifier")
    out=BASE/name
    m=read(out/"manifest.json")
    require(m["run_id"]==name and m["status"]=="SUCCESS" and m["verified"] and m["exit_code"]==0
            and m["config_hash"]==CONFIG and m["source_hashes"]==files(out/"source")==sources()
            and m["outputs"]==offline.outputs(out),"changed batch")
    return m


def research_summary(cfg,groups,ideal):
    methods=cfg["new_observed"]+cfg["hypothetical"]
    rows={}
    for arm in methods:
        p={k:x["plans"][arm] for k,x in groups.items()}
        rows[arm]={name:replay.evaluate(p,clean) for name,clean in [("all",False),("clean",True)]}
    # Everything below is retrospective. These labels do not authorize any action.
    comparisons=[]
    exact=read(ideal/"summary.json")
    cases={k:v for f in sorted((ideal/"files").glob("*.json")) for k,v in read(f)["cases"].items()}
    for item in exact["rows"]:
        key,slot=item["batch"],item["slot"]
        trial=groups[key]["trials"][str(slot)]
        f=trial["full_branch"]
        end=trial["end"]
        duration=end-slot if end is not None else None
        optimal=item["verified"]["full"]
        target=None
        if duration is not None:
            require(optimal is not None and optimal<=duration,"contradicts shortest segment")
            options=cases[key]["panels"]["possible"]["full"]["options"]
            target=next(r["saved_s"] for r in options if r["start"]==slot and r["end"]==end)
            require(target>=trial["block_saved_s"],"continuation above optimistic maximum")
        comparisons.append(dict(batch=key,slot=slot,signals=trial["signals"],first_possible=optimal,actual=duration,
            clean=trial["clean_end"] is not None,loss_s=item["loss_s"],best_same_end=target,
            saved_same_end=trial["block_saved_s"],extra_trips=f["trips"]-f["base_trips"],
            extra_missing=f["extra_missing"],later=f["later"],breaches=f["cover_failure"],
            unknown_slots=f["unknown_slots"],cap_slots=f["cap_slots"],queries=f["checks"]))
    for h in cfg["horizons"]:
        item=next(x for x in exact["curves"]["any"] if x["span"]==h)
        require(item["possible_best"]["saved_s"]>=rows[f"H{h}"]["all"]["panels"]["all"]["saved_s"],
                "above segment ceiling")
        for k,v in cases.items():
            base=next(z for z in v["panels"]["possible"]["any"]["results"] if z["span"]==h)
            require(base["best"]["saved_s"]>=groups[k]["plans"][f"H{h}"]["saved_s"],"batch above ceiling")
    require(len(comparisons)==cfg["waits"],"opportunities")
    closed=[r for r in comparisons if r["actual"] is not None]
    return dict(opportunities=len(comparisons),possible=sum(x["first_possible"] is not None for x in comparisons),
                returned=len(closed),shortest=sum(r["actual"]==r["first_possible"] for r in closed),
                clean=sum(x["clean"] for x in closed),
                local_match=sum(x["best_same_end"]==x["saved_same_end"] for x in closed),
                methods=rows,comparisons=comparisons)


def execute(out,pinned,log,verify=False):
    cfg,parent,proof,prior,src,ident=pinned
    _,items,c,budget,ledger,_,refs,_=src
    if not verify:
        (out/"suffix").mkdir()
        (out/"files").mkdir()
    failed=offline.extract_failures(src)
    require(failed==read(proof/"failed.json") and len(failed)==cfg["failed"],"failure record")
    tiling.validate_or_write(out/"failed.json",failed,verify)
    old=read(parent/"analysis"/"branches.json")
    groups={}
    start=monotonic()
    reused=set()
    names=set()
    def guard():
        if not verify and monotonic()-start>=cfg["stage_seconds"]:
            raise TimeoutError("advance information budget")
    for ix,(key,data) in enumerate(sorted(items.items()),1):
        guard()
        ref,metrics=panel.trace(refs["R"],key,"R",data,c,budget,cfg["cap"],legacy=True)
        require(panel.reference_matches(ledger[key]["methods"]["R"]["timeline"],ref),"original plan")
        control=replay.reference(ref)
        compared,queries=read_trace(refs["R"],key,"R",data[1],c["step"])
        require(ref==compared and metrics["full"]==(key not in failed),"wrong data")
        branches={}
        for k,b in enumerate(control):
            if b["action"]!="WAIT":
                continue
            tag=key+"_"+str(k)
            reuse=tag in old
            if not reuse:
                names.add(tag+"_F.json.gz")
                require(len(names)<=cfg["fresh"],"extra branches")
            else:
                reused.add(tag)
            changed=replay.materialize(parent if reuse else out,tag,data,c,control,queries,k,budget,
                                      cfg["cap"],verify or reuse,guard)
            if reuse:
                previous=old[tag]["scheduled"]["F"]
                require(all((r.get("exit"),r["sent"])==(s.get("exit"),s["sent"])
                            for r,s in zip(previous,changed,strict=True)),"different intervention")
            branches[k]=changed
        require(not (key in failed and branches),"conflict has unreported WAIT")
        data_out=replay.decisions(data,c,control,branches,cfg["horizons"])
        tiling.validate_or_write(out/"files"/(key+".json"),data_out,verify)
        groups[key]=data_out
        if ix%5==0 or branches:
            log(f"{ix}/{len(items)} {key} fresh={len(names)} prior={len(reused)}")
    require(len(groups)==cfg["shown"]+cfg["failed"] and len(names)==cfg["fresh"] and
            len(reused)==cfg["prior"] and reused==set(old) and names==set(files(out/"suffix")) and
            len(names)+len(reused)==cfg["waits"],"coverage")
    result=research_summary(cfg,groups,proof)
    tiling.validate_or_write(out/"summary.json",result,verify)
    return result


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--verify")
    a=cli.parse_args()
    if a.verify:
        m=recorded(a.verify)
        pinned=inputs()
        require(m["data_hash"]==pinned[5],"data changed")
        result=execute(BASE/a.verify,pinned,lambda s:print(s,flush=True),True)
        require(result["opportunities"]==m["opportunities"],"coverage")
        print("Rebuilt R, all 67 continuations, masked decisions and service results.")
        return
    start=now()
    key=start.strftime("RUN_%Y%m%d_%H%M%S_notice")
    out=BASE/key
    out.mkdir(parents=True)
    print(key,flush=True)
    cfg=read(HERE/"design.json")
    m=dict(run_id=key,started_at=start.isoformat(),mode="paired_advance_previews",status="PARTIAL",verified=False,
           stage="snapshot",exit_code=None,command=CMD,cwd=str(ROOT),config_hash=CONFIG,parameters=cfg,
           source_hashes=sources(),git_commit=git("rev-parse","HEAD"),git_branch=git("branch","--show-current"),
           git_dirty=bool(git("status","--porcelain")),algorithm_version=cfg["version"],
           strategy_id="SHORT_HORIZON_NOTICE",strategy_version=cfg["version"],random_seed=cfg["seed"],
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
        m["stage"]="inputs"
        pinned=inputs()
        m.update(data_hash=pinned[5],clock=pinned[4][2],stage="study")
        write(out/"manifest.json",m,"w")
        result=execute(out,pinned,log)
        require(sources()==m["source_hashes"] and inputs()[5]==m["data_hash"],"source drift")
        m.update(status="SUCCESS",verified=True,exit_code=0,stage="complete",
                 opportunities=result["opportunities"])
        log("Computed visible and hypothetical signals separately. No release decision.")
    except BaseException:
        (out/"failure.log").write_text(traceback.format_exc(),encoding="utf8")
        m.update(status="FAILED",exit_code=1,verified=False)
        raise
    finally:
        m.update(finished_at=now().isoformat(),outputs=offline.outputs(out))
        write(out/"manifest.json",m,"w")


if __name__=="__main__":
    main()
