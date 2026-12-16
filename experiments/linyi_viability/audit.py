"""Re-construct events, charges and panels without starting the model."""
import sys
from experiments.linyi_own.audit import load_native
from experiments.linyi_own import bridge,inputs as prior
from .archive import HERE,Run,check,dump,read,canonical
from .native import FILES
from .inputs import bind,window,SPEC
from . import review,cash

FROZEN=read(HERE/"runs.json")
DEPS=FILES+["runs.json","review.py","cash.py","audit.py"]


def checked(r,d):
    labels=bind(r)
    for tag,h in FROZEN["pins"].items():
        r.seal(tag,h)
    inputs=FROZEN["inputs"]
    model=read(r.get(inputs,"model.json","inputs"))
    w=window(model,d)
    ans,raw,clock=load_native(r,FROZEN["native"][str(d)])
    check(ans["days"]==d and ans["inputs"]==inputs and not ans["repeat"] and
          ans["inputHash"]==canonical(w),"frozen clock")
    result=dict(days=d,inputs=inputs,native=FROZEN["native"][str(d)],repeated=False)
    if d==1:
        meta,other,ticks=load_native(r,FROZEN["native"]["repeat"])
        check(meta["repeat"] and meta["inputHash"]==ans["inputHash"] and
              other==raw and ticks==clock,"day one repeat")
        result.update(repeated=True,logical=canonical(raw),byteSame={
          k:ans["evidence"][k]==meta["evidence"][k] for k in ("clock_sha256","input_sha256","result_sha256")})
    # Compare both complete event streams with the previously checked release.
    for k,value in (("result",raw),("clock",clock)):
        old=read(r.old(f"AnyLogic/{d}/{k}.json"))
        for key,name in (("N0","WBASE"),("N1","WROOM")):
            check(old[name]==value[key],"previous "+key+" "+k)
    def data(k):
        return read(r.old("data/"+k+".json"))
    anchors=data("anchors")
    origin=next(y for x,y in zip(anchors,labels["depart"],strict=True) if x["ref"]==SPEC["weekly"])
    ctx=dict(prior.expanded(w),profiles=data("profiles"),orders=data("orders")[:len(w["stream"])],
             road=data("road_posthoc"),pools=data("pools"),eco=data("CONT_economics"),labels=labels["sender"],
             preloadOrigin=origin,anchors={b["ref"]:b for b in anchors},rate=read(r.old("receipts/rate.json")))
    for a in ctx["scenarios"]:
        if not a["attach"]:
            a["plans"]=ctx["plain"]
    return ctx,result,raw,clock


def run(d):
    check(d in SPEC["days"],"unregistered prefix")
    with Run("audit",f"audit {d}",DEPS,days=d,upstream=FROZEN) as r:
        ctx,book,raw,ticks=checked(r,d)
        before=read(r.old(f"receipts/{d}/summary.json"))["cases"]
        cases,proof,pairs={},{},{}
        for a in ctx["scenarios"]:
            k=a["id"]
            r.note(f"{d} d {k} / validate resources, declarations, charges and whole-vehicle rights")
            s,res,orders,buses,trips=review.ledger(ctx,a,raw[k],ticks[k])
            cases[k]=s
            proof[k]=cash.verify_case(s,orders,buses,trips,ctx["rate"],d,k)
            if k in ("N0","N1"):
                code={"N0":"WBASE","N1":"WROOM"}[k]
                check(s==before[code],"frozen operating summary")
                for group,rows in (("tickets",orders),("own",trips),("carrier",buses)):
                    check(read(r.old(f"data/{d}/{group}/{code}.json"))==rows,"prior ledger "+group)
            if k.endswith("0"):
                ref=(s,orders,buses,trips)
            else:
                reference,prior_orders,prior_buses,prior_trips=ref
                q,details=bridge.pair(reference,s,prior_orders,orders,prior_trips,trips,prior_buses)
                check(q["gain"]==s["finance"]["profit"]-reference["finance"]["profit"],"cohort residual")
                pairs[k]=dict(q,prior=k[0]+"0")
                dump(r.private/("matches/"+k+".json"),details,True)
            dump(r.out/f"usage/{k}.json",res)
            for group,rows in (("tickets",orders),("carrier",buses),("own",trips)):
                dump(r.private/f"{group}/{k}.json",rows,True)
        check(all(pr["ok"] and pr["cashResidual"]==0 for pr in proof.values()),"cash check")
        check(all(s["finance"]["revenue"]==cases["N0"]["finance"]["revenue"] for s in cases.values()),"entitlement mismatch")
        dump(r.out/"summary.json",dict(**book,cases=cases,pairs=pairs,controls=proof,
             confirmedDispatch=False,holdout=False,verifiedOriginal=["N0","N1"]))


if __name__=="__main__":
    run(int(sys.argv[1]))
