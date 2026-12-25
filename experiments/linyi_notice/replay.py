"""Counterfactual continuation logs and independently reconstructed final releases."""
from collections import Counter
import gzip
import json
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_shadow_fill import review,fill
from experiments.linyi_frontier.frontier import slot_capacity
from . import signals


def reference(events):
    return [dict(r,unknown=r["meter"].get("unknown",0),why="BASE") for r in events]


def kickoff(case,ref,queries,k,c):
    w=ref[k]
    g=w["certified"]
    yes=[q for q in queries if q["slot"]<=k and q["scope"]=="real" and q["tickets"]==g
         and q["result"]["verdict"]=="PLACED"]
    require(w["action"]=="WAIT" and not w["sent"] and len(g)==w["ready"] and len(yes)==1,"initial proof")
    layout=yes[0]["result"]["layout"]
    check_layout(case,g,layout)
    end=k*c["step"]+c["response"]+c["gate"]+c["work"]+c["each"]*len(layout)
    return ref[:k]+[dict(w,action="SEND",why="ADVANCE",sent=g,exit=end,layout=layout)]


def materialize(src,tag,data,c,control,queries,k,budget,cap,read_only,guard):
    prefix=kickoff(data[0],control,queries,k,c)
    f=src/"suffix"/(tag+"_F.json.gz")
    if not read_only:
        rows=fill.simulate(*data,c,"F",control,prefix,budget,cap,guard)
        with f.open("xb") as raw,gzip.GzipFile(filename="",fileobj=raw,mode="wb",mtime=0) as h:
            h.write(json.dumps(rows,separators=(",",":")).encode())
    with gzip.open(f,"rt",encoding="utf8") as h:
        rows=json.load(h)
    z=review.validate(*data,c,"F",rows,budget,cap,control,prefix)
    actual=prefix+rows
    require(len(actual)==len(control) and sum(bool(r["sent"]) for r in actual)==z["trips"],"incomplete branch")
    return actual


def audit(case,scans,c,plan):
    fixed=slot_capacity(c,case)
    pending=list(range(1,len(scans)+1))
    leaves=[None]*len(scans)
    trucks=0
    for k,r in enumerate(plan):
        g=r["sent"]
        require(k==r["slot"],"moved calendar")
        if not g:
            continue
        require(g==sorted(set(g)) and g[0]==pending[0] and set(g)<=set(pending[:len(g)+1]),"queue")
        if "budget" in r:
            require(r["budget"]==case.count-trucks,"budget at departure")
        trucks+=1
        check_layout(case,g,r["layout"])
        t=k*c["step"]
        end=t+fixed+c["each"]*sum(case.ledger[i][0] for i in g)
        require(r["exit"]==end and trucks<=case.count,"clock or trucks")
        for i in g:
            require(scans[i-1]+c["ready"]<=t and end<=scans[i-1]+c["due"],"service")
            pending.remove(i)
            leaves[i-1]=end
    return leaves,trucks


def score(base,actual,ref,plan):
    b,rb=base
    z,rz=actual
    gaps=[x-y for x,y in zip(b,z,strict=True) if x is not None and y is not None]
    pairs=list(zip(ref,plan,strict=True))
    unknown=sum(any(item["unknown"] for item in rows) for rows in pairs)
    cap=sum(any(item.get("fallback")=="CAP" for item in rows) for rows in pairs)
    return dict(trips=rz,base_trips=rb,unsent=z.count(None),base_unsent=b.count(None),
                extra_missing=sum(x is not None and y is None for x,y in zip(b,z)),
                recovered=sum(x is None and y is not None for x,y in zip(b,z)),
                earlier=sum(d>0 for d in gaps),later=sum(d<0 for d in gaps),
                max_delay_s=max([0,*(-d for d in gaps)]),both_full=len(gaps)==len(z),
                saved_s=sum(gaps),unknown_slots=unknown,cap_slots=cap,
                cover_failure=sum(r["why"] in ("BLOCKED","RECOVER","NO_TRUCK") for r in plan),
                checks=sum(len(r.get("queries",())) for r in plan))


def condensed(rows):
    return [dict(slot=r["slot"],sent=r["sent"],why=r["why"],exit=r.get("exit"),
                 unknown=r["unknown"],fallback=r.get("fallback"),queries=len(r.get("queries",())))
            for r in rows]


def decisions(data,c,ref,branches,spans):
    case,scans,_=data
    regular=audit(case,scans,c,ref)
    bits={}
    trials={}
    for k,p in branches.items():
        bits[k]=signals.observe(case,scans,ref,k,c)
        actual=audit(case,scans,c,p)
        result=score(regular,actual,ref,p)
        end=signals.return_end(ref,p,k,len(ref)-1-k,False)
        clean=signals.return_end(ref,p,k,len(ref)-1-k)
        st=None
        if end is not None:
            short=p[:end+1]+ref[end+1:]
            z=audit(case,scans,c,short)
            q=score(regular,z,ref,short)
            require(not q["later"] and not q["extra_missing"] and not q["recovered"] and
                    q["trips"]==q["base_trips"],"bad local plan")
            st=q["saved_s"]
        trials[str(k)]=dict(signals=bits[k],end=end,clean_end=clean,block_saved_s=st,
                            full_branch=result,rows=condensed(p))
    plans={}
    for arm in ("P0","P2","N1"):
        first=next((k for k in sorted(bits) if bits[k][arm]),None)
        p=ref if first is None else branches[first]
        metrics=score(regular,audit(case,scans,c,p),ref,p)
        plans[arm]=dict(changes=[] if first is None else [[first,None]],**metrics)
    for h in spans:
        p,changed=signals.join(ref,branches,h)
        metrics=score(regular,audit(case,scans,c,p),ref,p)
        require(not metrics["later"] and not metrics["extra_missing"] and not metrics["recovered"]
                and metrics["trips"]==metrics["base_trips"] and
                sum(trials[str(k)]["block_saved_s"] for k,_ in changed)==metrics["saved_s"],"invalid joined release")
        plans[f"H{h}"]=dict(changes=changed,**metrics)
    return dict(plans=plans,trials=trials)


def tally(p,clock=None,drop=None,clean=False,twin=False):
    records={k:x for k,x in p.items() if not(clean and (x["unknown_slots"] or x["cap_slots"]))}
    complete={k for k,x in records.items() if x["both_full"]}
    rows={k:x for k,x in records.items() if k[:-1]!=drop and (clock is None or k[-1]==clock) and
          (not twin or (k[:-1]+"A" in complete and k[:-1]+"B" in complete))}
    shared={k:r for k,r in rows.items() if r["both_full"]}
    counts=Counter(k[:-1] for k in shared)
    saved={f:sum(x["saved_s"] for k,x in shared.items() if k[:-1]==f)/n for f,n in counts.items()}
    gains=sum(saved.values())/len(saved)/60 if saved else None
    return dict(batches=len(rows),complete=len(shared),files=len(counts),
                base=sum(x["base_trips"] for x in shared.values()),trips=sum(x["trips"] for x in shared.values()),
                total_trips=sum(x["trips"] for x in rows.values()),unsent=sum(x["unsent"] for x in rows.values()),
                saved_s=sum(x["saved_s"] for x in shared.values()),mean_saved_s=gains,
                earlier=sum(x["earlier"] for x in shared.values()),later=sum(x["later"] for x in rows.values()),
                extra_trips=[k for k,r in rows.items() if r["trips"]>r["base_trips"]],
                incomplete_loss=[k for k,r in rows.items() if r["extra_missing"]],
                changes=sum(len(r["changes"]) for r in rows.values()),
                active=[k for k,r in rows.items() if r["changes"]],
                failed_protection=sum(r["cover_failure"] for r in rows.values()),
                no_harm=all(not r["extra_missing"] and not r["later"] and r["trips"]<=r["base_trips"]
                            for r in rows.values()))


def evaluate(p,clean):
    panels={}
    for key,kw in [("all",{}),("A",dict(clock="A")),("B",dict(clock="B")),("both",dict(twin=True))]:
        def build(drop=None):
            return tally(p,clean=clean,drop=drop,**kw)
        r=build()
        def passes(x):
            return x["no_harm"] and (x["mean_saved_s"] or 0)>0
        omissions={}
        for f in sorted({k[:-1] for k in p if p[k]["both_full"]}):
            v=build(f)
            omissions[f]=dict(saved=v["mean_saved_s"],passed=passes(v))
        panels[key]=dict(**r,passed=passes(r),leave_out=omissions,
                         leave_out_failed=[f for f,v in omissions.items() if not v["passed"]])
    return dict(panels=panels,passed=all(v["passed"] for v in panels.values()),
                robust=all(v["passed"] and not v["leave_out_failed"] for v in panels.values()))
