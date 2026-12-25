"""Paired one-intervention replay, without future or offline plans as policy inputs."""
import gzip
import json
from collections import defaultdict,Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from experiments.linyi_public_fifo.inputs import require,read
from experiments.linyi_public_fifo.run import files,write
from experiments.linyi_six_recheck.journal import journal,read_trace
from experiments.linyi_transfer import policy as base
from experiments.linyi_transfer.review import validate as verify_base
from experiments.linyi_signal import panel,hands
from experiments.linyi_guarded import experiment as previous
from . import once,fill,review,score


def timeline_after(events,index,rows):
    return events[:index+1]+[dict(r,action="SEND" if r["sent"] else "HOLD") for r in rows]


def debit(events,ref,summary):
    """Check the pathwise lead bound and the implication of no coverage failure."""
    used=original=lead=passed=0
    failures=[]
    for r,b in zip(events,ref,strict=True):
        used+=int(bool(r["sent"]))
        original+=int(bool(b["sent"]))
        lead=max(lead,used-original)
        if "owed" in r:
            if r["sent"]:
                require(b["sent"],"out-of-plan branch")
            if r["why"]=="COVER":
                require(set(r["owed"])<=set(r["sent"]) and r["exit"]<=b["exit"],"protection")
                passed+=1
            if r["why"] in ("RECOVER","BLOCKED","NO_TRUCK"):
                failures.append(r["slot"])
    require(lead<=1 and used==summary["trips"],"too many earlier departures")
    if not failures:
        require(all(summary["exits"][i-1] is not None and summary["exits"][i-1]<=b["exit"] for b in ref
                    for i in b["sent"]),"covered shipment later or missing")
    return dict(lead=lead,failed_slots=failures,covers=passed)


def once_run(out,key,data,c,budget,cap,arm,ref,verify,guard):
    case,scans,days=data
    if not verify:
        with journal(out/"traces"/(key+"_T.jsonl.gz")) as emit:
            def record(tag,value):
                if guard and tag=="slot_start":
                    guard()
                emit(tag,value)
            once.simulate(case,scans,days,c,arm,record,ref,budget,cap)
    events,queries=read_trace(out,key,"T",scans,c["step"])
    z=once.validate(*data,c,arm,events,queries,budget,cap,ref)
    full=previous.records(key,data,events,z,c)
    change=[k for k,e in enumerate(events) if e["why"]=="ADVANCE"]
    require(len(change)<=1 and (not change or previous.first(key,events,ref)==change[0]),"repeated intervention")
    return (change[0] if change else None),events,full


def continuation(out,key,data,c,budget,cap,mode,ref,events,index,verify,guard):
    only_prefix=events[:index+1]
    fname=out/"suffix"/(key+"_"+mode+".json.gz")
    if verify:
        with gzip.open(fname,"rt",encoding="utf8") as h:
            rows=json.load(h)
    else:
        rows=fill.simulate(*data,c,mode,ref,only_prefix,budget,cap,guard)
        with fname.open("xb") as h,gzip.GzipFile(filename="",fileobj=h,mode="wb",mtime=0) as f:
            f.write(json.dumps(rows,separators=(",",":")).encode())
        with gzip.open(fname,"rt",encoding="utf8") as h:
            rows=json.load(h)
    z=review.validate(*data,c,mode,rows,budget,cap,ref,only_prefix)
    final=timeline_after(events,index,rows)
    confirmed=previous.records(key,data,final,z,c)
    require(previous.first(key,final,ref)==index,"different first advance")
    flags=debit(final,ref,confirmed)
    return final,confirmed,flags


def compact(events):
    return [dict(slot=e["slot"],sent=e["sent"],exit=e.get("exit"),why=e.get("why","R"),
                 charged=e.get("budget"),owed=e.get("owed"),unknown=e.get("unknown",0),
                 queries=len(e.get("queries",[]))) for e in events]


def prefix_counts(prefix):
    return (sum(e["unknown"] for e in prefix),sum(int(e["fallback"]=="CAP") for e in prefix))


def substitute(stats,old,new):
    """Same physical and decision state, potentially different optional prefix costs."""
    a,b=prefix_counts(old)
    u,v=prefix_counts(new)
    require(stats["unknown"]>=a and stats["fallback"]>=b,"cannot exchange diagnostics")
    return dict(stats,unknown=stats["unknown"]-a+u,fallback=stats["fallback"]-b+v)


def bundle(out,key,data,c,budget,cap,ref,group,at,verify,guard=None):
    arm=next(iter(group))
    tag=f"{key}_{at}"
    when,events,first=once_run(out,tag,data,c,budget,cap,arm,ref,verify,guard)
    require(when==at,"different first intervention")
    prefix=events[:at+1]
    for a,compared in group.items():
        require(len(compared)==at+1 and compared[-1]["why"]=="ADVANCE" and
                all(previous.identity(x)==previous.identity(y) for x,y in zip(prefix,compared,strict=True)),
                "different actual state "+a)
    schedules={"T":first}
    flags={}
    rows={"T":compact(events)}
    for m in ("P","F"):
        z,s,report=continuation(out,tag,data,c,budget,cap,m,ref,events,at,verify,guard)
        schedules[m]=s
        flags[m]=report
        rows[m]=compact(z)
    per_arm={a:{m:substitute(s,prefix,compared) for m,s in schedules.items()} for a,compared in group.items()}
    return per_arm,dict(batch=key,slot=at,representative=arm,gates=list(group),scheduled=rows,protection=flags)


def new_dirs(out):
    (out/"traces").mkdir()
    (out/"suffix").mkdir()


def pilot(out,pinned,verify,log):
    cfg,src,_,_=pinned
    _,_,c,budget,*_=src
    if not verify:
        new_dirs(out)
    items=hands.examples()
    require(len(items)==cfg["hands"],"pilot coverage")
    report={}
    count=0
    for k,(case,s) in items.items():
        data=case,s,1
        if not verify:
            with journal(out/"traces"/(k+"_R.jsonl.gz")) as emit:
                base.simulate(*data,c,"R",emit,budget,cfg["cap"])
        ref,queries=read_trace(out,k,"R",s,c["step"])
        verify_base(*data,c,"R",ref,queries,budget,cfg["cap"])
        report[k]={}
        for a in cfg["guards"]:
            arm_key=k+"_"+a
            at,events,t=once_run(out,arm_key,data,c,budget,cfg["cap"],a,ref,verify,None)
            z={"first":at,"T":compact(events)}
            if at is not None:
                count+=1
                for m in ("P","F"):
                    e,r,f=continuation(out,arm_key,data,c,budget,cfg["cap"],m,ref,events,at,verify,None)
                    z[m]=compact(e)
            report[k][a]=z
    for a in cfg["guards"]:
        for x,y in (("low_quiet","low_wave"),("high_quiet","high_wave")):
            for m in score.METHODS[1:]:
                require(report[x][a].get(m,[])[:2]==report[y][a].get(m,[])[:2],"leaked continuation")
    if verify:
        require(read(out/"toy.json")==report,"pilot changed")
    else:
        write(out/"toy.json",report)
    log(f"Verified {len(items)*len(cfg['guards'])} artificial comparisons with {count} activations")
    return count


def export(folder,rows,legs,baseplans,starts):
    folder.mkdir()
    for a,w in rows.items():
        p=folder/a
        p.mkdir()
        summary=score.analyze(w,p)
        require(len(summary["evaluated_combinations"])==len(w),"coverage")
    write(folder/"branches.json",legs)
    write(folder/"reference.json",baseplans)
    write(folder/"activation.json",starts)


def study(out,pinned,verify,log):
    cfg,src,old,ident=pinned
    _,items,c,budget,ledger,bounds,refs,book=src
    if not verify:
        new_dirs(out)
    start=monotonic()
    def guard():
        if not verify and monotonic()-start>cfg["max_wall_s"]:
            raise TimeoutError("continuation limit")
    rows={a:{} for a in cfg["guards"]}
    legs={}
    baseplans={}
    starts={}
    first_record=read(old/"analysis"/"first.json")
    n_triggers=n_arms=0
    for ix,(key,data) in enumerate(sorted(items.items()),1):
        guard()
        ref,control=panel.trace(refs["R"],key,"R",data,c,budget,cfg["cap"],legacy=True)
        require(panel.reference_matches(ledger[key]["methods"]["R"]["timeline"],ref),"reference substitution")
        baseplans[key]=compact(ref)
        fresh,queries=read_trace(refs["R"],key,"R",data[1],c["step"])
        require(ref==fresh,"bad R source")
        groups=defaultdict(dict)
        starts[key]={}
        for arm in cfg["guards"]:
            es,s,at,_=previous.run_arm(old,key,data,c,budget,cfg["cap"],arm,ref,queries,
                                       True,0,1,None)
            require(first_record[key][arm]==at,"different historical gate")
            starts[key][arm]=at
            n_arms+=1
            if at is None:
                require(all(previous.identity(r)==previous.identity(q) for r,q in zip(es,ref,strict=True)),
                        "unreported departure")
                rows[arm][key]=dict(R=control,T=s,P=s,F=s)
            else:
                groups[at][arm]=es[:at+1]
                n_triggers+=1
        for at,group in sorted(groups.items()):
            require(len(legs)<cfg["max_distinct"],"unexpected additional intervention")
            results,leg=bundle(out,key,data,c,budget,cfg["cap"],ref,group,at,verify,guard)
            legs[f"{key}_{at}"]=leg
            for arm,r in results.items():
                rows[arm][key]=dict(R=control,**r)
        log(f"{ix}/{len(items)} {key} distinct starts {len(legs)}")
    require(n_triggers==cfg["first_changes"] and n_arms==cfg["whole"] and len(items)==cfg["combinations"]
            and len(legs)==cfg["max_distinct"],"intervention set")
    require(set(files(out/"traces"))=={k+"_T.jsonl.gz" for k in legs} and
            set(files(out/"suffix"))=={k+"_"+a+".json.gz" for k in legs for a in ("P","F")},
            "trace set")
    if verify:
        with TemporaryDirectory() as tmp:
            target=Path(tmp)/"rebuild"
            export(target,rows,legs,baseplans,starts)
            require(files(target)==files(out/"analysis"),"reconstructed tables")
    else:
        export(out/"analysis",rows,legs,baseplans,starts)
    return len(legs)
