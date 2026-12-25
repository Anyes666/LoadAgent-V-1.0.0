"""Signal study trace materialization and checks, separate from the policy."""
from collections import Counter
from itertools import combinations
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from experiments.linyi_public_fifo.inputs import require,read
from experiments.linyi_public_fifo.run import write,files
from experiments.linyi_six_recheck.journal import read_trace,journal
from experiments.linyi_transfer.review import validate as prior_audit
from experiments.linyi_transfer_audit.reconcile import table
from experiments.linyi_public_fifo.verify import check_layout
from . import hands,review,score
from .policy import ARMS,simulate,VIRTUAL


def trace(where,key,arm,data,c,budget,cap,create=False,legacy=False,guard=None):
    case,scans,days=data
    if create:
        path=where/"traces"/(key+"_"+arm+".jsonl.gz")
        with journal(path) as output:
            def emit(tag,entry):
                if guard and tag=="slot_start":
                    guard()
                output(tag,entry)
            simulate(case,scans,days,c,arm,emit,budget,cap)
    events,candidates=read_trace(where,key,arm,scans,c["step"])
    audit=prior_audit if legacy else review.validate
    stats=audit(case,scans,days,c,arm,events,candidates,budget,cap)
    left=list(range(1,len(scans)+1))
    empty=[None]*len(scans)
    exits,slots=empty.copy(),empty.copy()
    out_boxes=departures=unknown=fallback=0
    for i,item in enumerate(events):
        group=item["sent"]
        unknown+=item["meter"].get("unknown",0) if legacy else item["unknown"]
        fallback+=int(item["fallback"]=="CAP")
        if not group:
            continue
        require(group[0]==left[0] and group==sorted(set(group)) and
                set(group)<=set(left[:len(group)+1]) and item["budget"]==case.count-departures,
                "wrong shipment order or quota")
        count=sum(case.ledger[j][0] for j in group)
        end=i*c["step"]+c["response"]+c["gate"]+c["work"]+count*c["each"]
        require(i==item["slot"] and item["action"]=="SEND" and item["exit"]==end
                and len(item["layout"])==count and count==item["stats"]["boxes"] and
                (i+1)*c["step"]>end,"box or time ledger")
        check_layout(case,group,item["layout"])
        for j in group:
            require(j<VIRTUAL and scans[j-1]+c["ready"]<=i*c["step"] and
                    end<=scans[j-1]+c["due"],"unrevealed, predicted or late shipment")
            exits[j-1]=end
            slots[j-1]=i
            left.remove(j)
        departures+=1
        out_boxes+=count
    pending=sum(case.ledger[j][0] for j in left)
    wait=[None if t is None else t-s for t,s in zip(exits,scans)]
    require(stats==dict(trips=departures,waits=wait,late=0,unknown=unknown,fallback=fallback)
            and sum(r[0] for r in case.ledger.values())==out_boxes+pending and departures<=case.count,
            "independent service ledger")
    stats.update(unsent=left,full=not left,used_boxes=out_boxes,left_boxes=pending,exits=exits,slots=slots)
    return events,stats


def summary_event(x):
    return (x["action"],tuple(x["sent"]),x.get("exit"))


def reference_matches(timeline,events):
    """Old journals omit exit on a nondeparture. Only then is null equivalent."""
    for i,j in zip(timeline,events,strict=True):
        if (i["slot"],i["status"],i["sent"],i.get("exit"))!=(
                j["slot"],j["action"],j["sent"],j.get("exit")):
            return False
        if i["sent"]:
            if i["status"]!="SEND" or any(type(e.get("exit")) is not int for e in (i,j)):
                return False
        elif i["status"]=="SEND" or i.get("exit") is not None:
            return False
    return True


def disagreements(sets):
    changed={}
    for pair in score.PRIMARY:
        a,b=pair.split("_")
        for i,(x,y) in enumerate(zip(sets[a],sets[b],strict=True)):
            if summary_event(x)==summary_event(y):
                continue
            def before(e):
                return e.get("original",e)
            bx,by=before(x),before(y)
            fields=("certified","forecast","sent","choice","action","head","ready","pending","budget","exit")
            require(all(bx.get(n)==by.get(n) for n in fields),"different baseline before first change")
            if pair in ("R_V","R_D","V_D","L_J"):
                require({x["action"],y["action"]}=={"WAIT","SEND"} and
                        "ADVANCE" in (x.get("why"),y.get("why")),"unexplained timing change")
            elif pair in ("R_L","D_J"):
                require(x["action"]==y["action"]=="SEND" and y["why"] in ("REDUCE","REPLACE"),
                        "unexplained load change")
            def item(e):
                return dict(action=e["action"],sent=e["sent"],reason=e.get("why","R"))
            changed[pair]=dict(slot=i,control=item(x),proposed=item(y))
            break
    return changed


def notes(key,arm,events,data,clock):
    # The forecast error is computed after a full run in the evaluator only.
    case,scans,_=data
    ledger=[]
    predictions=[]
    for e in events:
        orig=e.get("original",e)
        details=e.get("details",{})
        reason=e.get("why","R")
        k=e["slot"]
        if "copy" in details:
            t=k*clock["step"]
            # Only compare hypothetical additional demand with newly registered and ready at t+T.
            new=[j for j,s in enumerate(scans,1) if t<s<=t+clock["step"]-clock["ready"]]
            p=details["copy"]
            def count(g): return sum(case.ledger[j][0] for j in g)
            predictions.append(dict(combination=key,arm=arm,slot=k,forecast=len(p),actual=len(new),
                                    projected_boxes=count(p),actual_boxes=count(new),reason=reason,
                                    advance=int(reason=="ADVANCE")))
        ledger.append(dict(slot=k,budget=e["budget"],ready=e["ready"],pending=e["pending"],
            action=e["action"],sent=e["sent"],exit=e.get("exit"),reason=reason,
            reference=orig["action"],first=orig["certified"],permit=orig["forecast"],
            copied=details.get("copy",[]),protected=details.get("protected",[]),
            options=details.get("options"),extra=len(e.get("queries",[])),
            unconfirmed=e.get("unknown",orig["meter"].get("unknown",0)),
            base_queries=orig["meter"].get("checks",0),ns=e["ns"]))
    return ledger,predictions


def demonstration(out,src,verify,log):
    cfg,items,c,budget,_,_,refs,_=src
    if not verify:
        (out/"traces").mkdir()
    rows,small={},{}
    for key,(case,scans) in hands.examples().items():
        data=case,scans,1
        rows[key]={}
        small[key]={}
        for a in ARMS:
            es,s=trace(out,key,a,data,c,budget,cfg["cap"],create=not verify)
            rows[key][a]=es
            small[key][a]=dict(trips=s["trips"],left=s["unsent"],
                               loads=[e["sent"] for e in es if e["sent"]],
                               decisions=[e["why"] for e in es if e["why"]!="R"])
    require(len(small)==cfg["n_examples"],"coverage of synthetic cases")
    hands.assertions(rows)
    if verify:
        require(read(out/"toy.json")==small,"toy ledger")
    else:
        write(out/"toy.json",small)
    log("35 artificial cases checked, including paired futures")
    for key in cfg["pilot_R"]:
        a,b=trace(out,key,"R",items[key],c,budget,cfg["cap"],create=not verify)
        z,t=trace(refs["R"],key,"R",items[key],c,budget,cfg["cap"],legacy=True)
        require(hands.actions(a)==hands.actions(z) and b==t and
                all(i.get("layout")==j.get("layout") for i,j in zip(a,z)),"reference regression")
        log("Prior R reproduced: "+key)


def render(folder,first,packed,order,predictions,timing,all_rows):
    """The scorer owns an initially empty directory. Write the side tables last."""
    require(predictions,"no forecast opportunities recorded")
    folder.mkdir()
    result=score.analyze(all_rows,folder)
    write(folder/"first.json",first)
    write(folder/"ledger.json",packed)
    write(folder/"order.json",order)
    table(folder/"forecasts.csv",predictions)
    durations={}
    for a,numbers in timing.items():
        vals=sorted(numbers)
        durations[a]=dict(n=len(vals),p50_ns=vals[ceil(len(vals)*.5)-1],
            p95_ns=vals[ceil(len(vals)*.95)-1],max_ns=vals[-1],total_ns=sum(vals),
            prior=a=="R")
    write(folder/"timing.json",durations)
    return result


def panel(out,src,verify,log,replay=False):
    cfg,items,c,budget,ledger,bounds,refs,book=src
    if not verify and not replay:
        (out/"traces").mkdir()
    start=monotonic()
    def guard():
        if not verify and monotonic()-start>cfg["stage_cutoff_s"]:
            raise TimeoutError("signal stage wall-time cap")
    all_rows,packed,first,order={},{},{},{}
    timing={a:[] for a in ARMS}
    predictions=[]
    for ix,(key,data) in enumerate(sorted(items.items())):
        guard()
        baseline,stats=trace(refs["R"],key,"R",data,c,budget,cfg["cap"],legacy=True)
        original=ledger[key]["methods"]["R"]
        require(original["left"]==stats["unsent"] and original["trips"]==stats["trips"] and
                reference_matches(original["timeline"],baseline),"substituted reference")
        all_rows[key]={"R":stats}
        rows={"R":baseline}
        nonbase=ARMS[1:]
        first_ix=ix%len(nonbase)
        order[key]=list(nonbase[first_ix:]+nonbase[:first_ix])
        for a in order[key]:
            es,s=trace(out,key,a,data,c,budget,cfg["cap"],create=not (replay or verify),guard=guard)
            rows[a]=es
            all_rows[key][a]=s
        first[key]=disagreements(rows)
        packed[key]={}
        for a in ARMS:
            recs,pred=notes(key,a,rows[a],data,c)
            predictions.extend(pred)
            timing[a].extend(r["ns"] for r in recs if r["action"] in ("SEND","WAIT"))
            st=all_rows[key][a]
            packed[key][a]=dict(timeline=recs,unsent=st["unsent"],left_boxes=st["left_boxes"],trips=st["trips"],
                  total_wait_s=sum(st["waits"]) if st["full"] else None,unknown=st["unknown"],fallback=st["fallback"])
        log(f"{ix+1}/{len(items)} {key} checks complete")
    guard()
    require(len(items)==cfg["n_series"] and sum(map(len,order.values()))==cfg["n_fresh"],
            "panel coverage")
    parts=(first,packed,order,predictions,timing,all_rows)
    if verify:
        with TemporaryDirectory() as path:
            target=Path(path)/"analysis"
            result=render(target,*parts)
            require(files(target)==files(out/"analysis"),"different signal analysis")
    else:
        result=render(out/"analysis",*parts)
    return result
