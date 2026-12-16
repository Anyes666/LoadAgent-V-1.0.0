"""Independently reconstruct warehouse occupancy, direct vehicle plans and buyer economics."""
from pathlib import Path
import sys
from experiments.linyi_warehouse import ple
from . import trips, sweep, accounts, inputs, pack
from .archive import DESIGN, Run, check, canonical, dump, read, digest, parent
from .evidence import DATA

DEPS=["review.py","sweep.py","trips.py","accounts.py","inputs.py","pack.py","flow.py","billing.py",
      "evidence.py","events.md"]

def common(r,ident,profiles,evidence):
    root,s,_=r.anchor(DATA,["orders.json","road_posthoc.json","economics.json","templates.json","model.json"])
    ep,ev,_=r.source(evidence,"evidence",["rates.json","review.json"])
    _,fv,fm=r.source(profiles,"profiles",["proposals.json"])
    _,iv,im=r.source(ident,"inputs",["model.json"])
    check(evidence in fm["inputs"] and profiles in im["inputs"] and DATA in im["inputs"],"unlinked inputs")
    for key,m in [(evidence,fm),(profiles,im)]:
        check(r.m["data_hash"][key]==m["data_hash"][key],"upstream manifest drift")
    bills=read(fv/"proposals.json")
    stream=read(s/"orders.json")
    original=read(iv/"model.json")
    risk=read(ev/"review.json")
    for raw,b in zip(read(s/"templates.json"),bills,strict=True):
        check(pack.construct(raw,risk[raw["id"]],original["truck"])==b,"cargo reconstruction")
        pack.verify(b)
    # The stored JSON turns the immutable tuple of roles into an array.
    check(canonical(inputs.build(bills,stream,read(s/"model.json"))[0])==canonical(original),
          "input reconstruction")
    return original,bills,stream,read(ep/"rates.json")["rates"],read(root/"economics.json"),read(s/"road_posthoc.json")

def pull(r,name,mode="native"):
    p,v,m=parent(name,mode,True)
    h=read(p/"engine.json")
    path=Path(h["run"])
    check(not path.is_absolute() and ".." not in path.parts,"native folder")
    files=["engine.json",h["model"],*((path/n).as_posix() for n in
          ("clock.json","engine.json","complete.txt","result.json"))]
    r.source(name,mode,files)
    ple._verify(v/path,*ple._embedded(v/h["model"]))
    return h,read(v/path/"result.json"),read(v/path/"clock.json")

def judge(data,arm,native,ticks,base,metadata):
    _,bills,stream,tariffs,policy,roads=base
    # Only the verifier reads the parallel gross-revenue account and road proxies.
    view=dict(data,rules=dict(data["rules"],age=arm.get("age",data["rules"]["age"])),
              templates=[dict(t,freightFen=b["freightFen"]) for t,b in
                              zip(data["templates"],bills,strict=True)])
    resources=sweep.audit(view,arm,native,ticks)
    direct,layouts=trips.audit(view,arm,native,ticks)
    value,ledger=accounts.cost_model(view,arm,native,bills,stream,tariffs,policy,resources,roads,DESIGN)
    f=value["finances"]
    n=len(data["stream"])
    money=f["netRosterFen"]
    common=dict(verifiedPhysicalDispatch=False,registeredMargin=None,confirmedReceipts=0,netProfitFen=None)
    self_count=direct["self_trips"]
    internal=bool(self_count and not direct["net_margin_fen"]["below_target"] and
                  not direct["timeliness"]["late"] and f["internalOnlyNetFen"]>0)
    onTime=native["onTime"]==n
    fromOrigin=not value["totals"]["arrivalLate"]
    service=not value["conditional"]["missingRoad"] and native["own"]+native["external"]==n
    buyer=service and onTime and fromOrigin and money>0 and (not self_count or internal)
    return dict(**metadata,id=arm["id"],days=data["horizon"]//86400,n=n,last=native["last"],
               own=native["own"],bought=native["external"],ticks=len(ticks),scan48=native["onTime"],
               arrival48=n-value["totals"]["arrivalLate"],trips=direct,work=resources,account=value,
               gates=dict(resourceLedger="PASS",nominalOwnGeometry="PASS" if self_count else "NOT_APPLICABLE",
                    directOnly=internal if self_count else None,noLate=onTime,arrivalGuard=fromOrigin,
                    positiveListed=money>0,conditionalBuyer=buyer,
                    conditionalHybrid=buyer and internal,
                    complete="FAILED" if not onTime or money<=0 else "UNVERIFIED",
                    externalEvidence="MISSING" if native["external"] else "NOT_APPLICABLE",
                    optimization=False,**common)),dict(ledger=ledger,**layouts)

def evaluate(r,data,h,results,clocks,base,name):
    import json,hashlib
    encoding=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf8")
    check(canonical(data)==h["inputHash"] and hashlib.sha256(encoding).hexdigest()==h["evidence"]["input_sha256"]
          and list(results)==list(clocks)==[a["id"] for a in data["scenarios"]],"embedded data")
    rows={}
    for arm in data["scenarios"]:
        k=arm["id"]
        label=str(h["days"])+"_"+k
        r.note("Independent review "+label)
        public,private=judge(data,arm,results[k],clocks[k],base,dict(native=name))
        rows[label]=public
        dump(r.private/(label+".json"),private,True)
    return rows

def run(ident,profiles,evidence,*runs):
    with Run("review","review "+" ".join([ident,profiles,evidence,*runs]),DEPS,inputs=ident,profiles=profiles,
             evidence=evidence,windows=runs) as r:
        base=common(r,ident,profiles,evidence)
        cases={}
        for d,name in zip(DESIGN["days"],runs,strict=True):
            h,results,clocks=pull(r,name)
            check(h["inputs"]==ident and h["days"]==d,"comparison order")
            cases.update(evaluate(r,inputs.window(base[0],d),h,results,clocks,base,name))
        dump(r.out/"summary.json",dict(cases=cases,stage="CALIBRATION_ONLY",allOrders=True))
        r.note("All native cases independently reconstructed")

if __name__=="__main__":
    run(*sys.argv[1:])
