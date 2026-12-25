"""Two-pass evaluation with causal first-departure screening and ledger checks."""
import gzip
import json
from collections import Counter
from pathlib import Path
from time import monotonic
from tempfile import TemporaryDirectory

from experiments.linyi_public_fifo.inputs import require,read
from experiments.linyi_public_fifo.run import files,write
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_six_recheck.journal import journal,read_trace
from experiments.linyi_transfer import policy as original
from experiments.linyi_transfer.review import validate as check_original
from experiments.linyi_signal import panel as prior,hands
from . import policy,review,score


def identity(row):
    return row["action"],row["sent"],row.get("exit"),row.get("layout")


def records(key,item,events,verified,clock):
    case,scans,days=item
    left=list(range(1,len(scans)+1))
    exits=[None]*len(scans)
    slots=exits.copy()
    count=volume=0
    for k,e in enumerate(events):
        require(k==e["slot"] and e["budget"]==case.count-count,"actual quota ledger")
        group=e["sent"]
        if not group:
            continue
        require(group==sorted(set(group)) and group[0]==left[0] and set(group)<=set(left[:len(group)+1]),
                "manifest order")
        check_layout(case,group,e["layout"])
        start=clock["step"]*k
        total=sum(case.ledger[i][0] for i in group)
        end=start+clock["response"]+clock["gate"]+clock["work"]+clock["each"]*total
        require(e["action"]=="SEND" and end==e["exit"] and len(e["layout"])==total,"departure accounting")
        for i in group:
            require(scans[i-1]+clock["ready"]<=start and end<=scans[i-1]+clock["due"],"release or deadline")
            left.remove(i)
            exits[i-1]=end
            slots[i-1]=k
        count+=1
        volume+=total
    waits=[None if x is None else x-s for x,s in zip(exits,scans)]
    require(waits==verified["waits"] and count==verified["trips"]<=case.count and verified["late"]==0,
            "time discrepancy "+key)
    unused=sum(case.ledger[i][0] for i in left)
    require(volume+unused==sum(t[0] for t in case.ledger.values()),"lost boxes")
    return dict(verified,unsent=left,full=not left,used_boxes=volume,left_boxes=unused,exits=exits,slots=slots)


def summary(events):
    out=[]
    for e in events:
        b=e.get("original",e)
        note=e.get("details",{})
        out.append(dict(slot=e["slot"],action=e["action"],sent=e["sent"],exit=e.get("exit"),
                        budget=e["budget"],reason=e.get("why","R"),lead=note.get("lead"),
                        pending=e["pending"],ready=e["ready"],original=b["action"],
                        projected=note.get("copy",[]),optional=len(e.get("queries",[])),
                        unknown=e.get("unknown",b["meter"].get("unknown",0))))
    return out


def first(k,events,ref):
    changes=[j for j,(i,b) in enumerate(zip(events,ref,strict=True)) if identity(i)!=identity(b)]
    if not changes:
        return None
    j=changes[0]
    require(events[j]["why"]=="ADVANCE" and events[j]["action"]=="SEND" and ref[j]["action"]=="WAIT",
            "unexplained first difference "+k)
    return j


def run_arm(out,key,data,c,budget,cap,arm,ref,candidates,verify,fresh,maximum,guard):
    case,scans,days=data
    name=key+"_"+arm
    artifact=out/"screen"/(name+".json.gz")

    def uncalled(*args):
        raise AssertionError("screen must not run the original solver")
    if verify:
        with gzip.open(artifact,"rt",encoding="utf8") as f:
            prerecord=json.load(f)
        when=prerecord["first"]
        prefix=prerecord["rows"]
    else:
        when,prefix=policy.play(case,scans,days,c,arm,uncalled,ref,budget,cap,screen=True,guard=guard)
        with artifact.open("xb") as raw,gzip.GzipFile(fileobj=raw,mode="wb",filename="",mtime=0) as f:
            f.write(json.dumps(dict(first=when,rows=prefix),separators=(",",":")).encode())
    if when is not None:
        require(len(prefix)==when+1 and fresh<maximum,"activation limit")
        if not verify:
            with journal(out/"traces"/(name+".jsonl.gz")) as emit:
                observed,_=policy.play(case,scans,days,c,arm,emit,ref,budget,cap,guard=guard)
                require(observed==when,"different branch time")
        events,candidates=read_trace(out,key,arm,scans,c["step"])
        fresh+=1
    else:
        events=prefix
    require(first(key,events,ref)==when,"activation replay")
    for j,e in enumerate(prefix):
        require(e["original"]==ref[j],"not a true R prefix")
        actual=events[j]
        require(e["why"]==actual["why"] and e["details"]==actual["details"] and
                [without_ns(q) for q in e["queries"]]==[without_ns(q) for q in actual["queries"]],
                "prefilter and new trajectory disagree")
    checked=review.validate(case,scans,days,c,arm,events,candidates,budget,cap,ref)
    return events,records(key,data,events,checked,c),when,fresh


def without_ns(e):
    return {k:v for k,v in e.items() if k!="ns"}


def pilot(out,pinned,verify,log):
    cfg,src,old,ident=pinned
    _,_,c,budget,*_=src
    if not verify:
        (out/"traces").mkdir()
        (out/"screen").mkdir()
    examples=hands.examples()
    outcomes={}
    stats={}
    fresh=0
    for k,(case,s) in examples.items():
        data=case,s,1
        if not verify:
            with journal(out/"traces"/(k+"_R.jsonl.gz")) as emit:
                original.simulate(case,s,1,c,"R",emit,budget,cfg["cap"])
        ref,queries=read_trace(out,k,"R",s,c["step"])
        check_original(case,s,1,c,"R",ref,queries,budget,cfg["cap"])
        outcomes[k]={}
        stats[k]={}
        for a in policy.ARMS:
            ev,st,start,fresh=run_arm(out,k,data,c,budget,cfg["cap"],a,ref,queries,verify,fresh,
                                      len(examples)*len(policy.ARMS),None)
            outcomes[k][a]=ev
            stats[k][a]=dict(first=start,trips=st["trips"],unsent=st["unsent"],
                             loads=[x["sent"] for x in ev if x["sent"]])
    for arm in policy.ARMS:
        for quiet,wave in (("low_quiet","low_wave"),("high_quiet","high_wave"),
                           ("reduce_quiet","reduce_wave"),("reduce_quiet","protect_wave")):
            require([hands.strip(e) for e in outcomes[quiet][arm][:2]]==
                    [hands.strip(e) for e in outcomes[wave][arm][:2]],"future leak")
        expected=arm in ("A1","D1")
        require((stats["low_quiet"][arm]["first"]==1)==expected,"low case")
        require((stats["high_quiet"][arm]["first"]==1)==(arm!="U1"),"high case")
    require(len(stats)==cfg["synthetic_cases"],"pilot coverage")
    if not verify:
        write(out/"toy.json",stats)
    else:
        require(read(out/"toy.json")==stats,"pilot changed")
    log(f"Synthetic comparisons {len(examples)*len(policy.ARMS)}, new branches {fresh}")
    return fresh


def execute(out,pinned,verify,log):
    cfg,src,old,ident=pinned
    _,items,c,budget,ledger,bounds,refs,book=src
    if not verify:
        (out/"traces").mkdir()
        (out/"screen").mkdir()
    start=monotonic()

    def guard():
        if not verify and monotonic()-start>cfg["max_wall_s"]:
            raise TimeoutError("controlled intervention cutoff")

    fresh=0
    all_rows={}
    firsts={}
    packed={}
    order={}
    trace_names=set()
    screened=set()
    for ix,(key,data) in enumerate(sorted(items.items())):
        guard()
        ref,base=prior.trace(refs["R"],key,"R",data,c,budget,cfg["cap"],legacy=True)
        require(prior.reference_matches(ledger[key]["methods"]["R"]["timeline"],ref),"control")
        reread,queries=read_trace(refs["R"],key,"R",data[1],c["step"])
        require(ref==reread,"R ledger drift")
        by_arm={"R":base}
        recorded={"R":summary(ref)}
        firsts[key]={}
        for a in ("V","D"):
            es,st=prior.trace(old,key,a,data,c,budget,cfg["cap"])
            by_arm[a]=st
            recorded[a]=summary(es)
            firsts[key][a]=first(key,es,ref)
        j=ix%len(policy.ARMS)
        order[key]=list(policy.ARMS[j:]+policy.ARMS[:j])
        for a in order[key]:
            es,st,at,fresh=run_arm(out,key,data,c,budget,cfg["cap"],a,ref,queries,verify,fresh,
                                   cfg["max_fresh"],guard)
            by_arm[a]=st
            firsts[key][a]=at
            recorded[a]=summary(es)
            screened.add(f"{key}_{a}.json.gz")
            if at is not None:
                trace_names.add(f"{key}_{a}.jsonl.gz")
        trigger=firsts[key]
        require(trigger["V1"]==trigger["V"] and trigger["D1"]==trigger["D"],"lead changed first opportunity")
        for a,b in (("C1","V"),("C1","D"),("A1","D"),("U1","D")):
            if trigger[a] is not None:
                require(trigger[b] is not None and trigger[b]<=trigger[a],"unsupported implication")
        all_rows[key]=by_arm
        packed[key]=recorded
        log(f"{ix+1}/{len(items)} {key} checked, fresh branches so far {fresh}")
    require(len(items)==cfg["n_series"] and set(files(out/"screen"))==screened and
            set(files(out/"traces"))==trace_names and len(trace_names)==fresh,"coverage")
    def render(folder):
        folder.mkdir()
        result=score.analyze(all_rows,folder)
        write(folder/"ledger.json",packed)
        write(folder/"first.json",firsts)
        write(folder/"order.json",order)
        write(folder/"reasons.json",{a:dict(Counter(x["reason"] for row in packed.values() for x in row[a]))
                                     for a in score.METHODS})
        require(len(result["evaluated_combinations"])==cfg["n_series"],"scoring")
    if verify:
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"derived"
            render(path)
            require(files(path)==files(out/"analysis"),"tables or summary differ")
    else:
        render(out/"analysis")
    return fresh
