"""Evidence chain and falsification tests at the fixed intake, with no dispatch search."""
from collections import Counter
import sys
from .archive import Run,check,canonical,dump,read,DESIGN,parent
from . import review,validation,guard
from .evidence import DATA

EXP=["labor","transport","transfer","pack","vehicleWait","freightWait","destination","stopTime"]

def comp(a,b):
    """Second minus first. Cost increases are positive. Staffed shifts replace direct labor."""
    amount={}
    for k in EXP:
        if k=="labor":
            amount[k]=b["account"]["finances"]["rosterFen"]-a["account"]["finances"]["rosterFen"]
        else:
            amount[k]=b["account"]["totals"][k]-a["account"]["totals"][k]
    delta=b["account"]["finances"]["netRosterFen"]-a["account"]["finances"]["netRosterFen"]
    check(all(a["account"]["totals"][k]==b["account"]["totals"][k] for k in
              ("count","net","gross","qty","weightG","mm3")) and -delta==sum(amount.values()),
           "same source and reconciled costs")
    d=b["account"]["finances"]["netFullRosterFen"]-a["account"]["finances"]["netFullRosterFen"]
    return dict(costChangeFen=amount,netChangeFen=delta,fullPayrollNetChangeFen=d)

def shifts(data,arm,e,stream,ledger):
    checks=Counter()
    times=Counter()
    n=0
    for i,(r,(t,j)) in enumerate(zip(e,data["stream"],strict=True)):
        ready,call,end,trip,slot,*starts=r
        row=ledger[i];n+=1
        check(row["scan"]==starts[1]+8 and ready==row["ready"] and call==row["call"] and row["exit"]==end,
              "not the reviewed clock")
        if arm["plans"][j]["bulk"]:
            checks["prepared"]+=1
            checks["preparedReferred"]+=int(trip<0)
        checks["declarationConditional"]+=int(arm["templates"][j]["clearance"]=="FACTORY_AND_RESTRAINT_PASS" and trip>=0)
        checks["extraOccurrence"]+=int(j>=1399)
        checks["regularPartner"]+=int(row["route"]=="NORMAL")
        checks["specialPartner"]+=int(row["route"] in ("SPECIAL","RISK"))
        checks["unresolvedBeforeDeparture"]+=int(row["originRelease"]<data["horizon"]<=row["exit"])
        checks["actualReleaseRecorded"]+=int(row["releaseVerified"])
        times["warehouseS"]+=row["originRelease"]-t
        times["offsiteWaitS"]+=end-row["originRelease"]
        times["inTransitProxyS"]+=row["proxy"]-end
        times["orderToEndpointProxyS"]+=row["proxy"]-t
    check(times["orderToEndpointProxyS"]==sum(times[k] for k in
        ("warehouseS","offsiteWaitS","inTransitProxyS")) and checks["actualReleaseRecorded"]==0,"time ledger")
    return dict(orders=n,counts=checks,durations=times)

def assessment(data,arm,case,tickets,source,detail):
    ledger=detail["ledger"]
    f=case["account"]["finances"]
    totals=case["account"]["totals"]
    measures=shifts(data,arm,tickets,source,ledger)
    used=Counter()
    earned=Counter()
    tripsets=set()
    waits=Counter()
    for t in detail["trips"]:
        ids=[source[i]["base"] for i in t["ids"]]
        check(len(ids)==len(set(ids)),"same template in truck")
        tripsets.add(tuple(sorted(ids)))
        used.update(ids)
        for i in t["ids"]:
            idx=data["stream"][i][1]
            earned[source[i]["base"]]+=ledger[i]["net"]
            waits["enteredAtOrigin"]+=ledger[i]["scan"]-source[i]["arrival_s"]
            waits["withheld"]+=ledger[i]["call"]-ledger[i]["ready"]
            check(idx<1399 and ledger[i]["engineering"]=="FACTORY_AND_RESTRAINT_PASS","claim")
    # Compare job budgets and charge thresholds with exact invoice rounding.
    expense=totals["net"]-f["netRosterFen"]
    check(expense==sum(totals[k] for k in EXP[1:])+f["rosterFen"],"staff accounting")
    byRoute=Counter()
    for a in ledger:
        byRoute[a["route"]]+=1
    check(sum(byRoute.values())==len(ledger),"route totals")
    return dict(**measures,routeCounts=byRoute,loads=len(detail["trips"]),
        uniqueSourceOrders=len(used),maxUsesOfOneOriginal=max(used.values(),default=0),
        repeatedUses=sum(used.values())-len(used),uniqueSets=len(tripsets),
        largestSourceNetShareBp=max(earned.values(),default=0)*10000//max(1,sum(earned.values())),
        additionalPerTicketFen=(f["netRosterFen"]-1)//len(ledger) if f["netRosterFen"]>0 else None,
        incomeLossBpToZero=max(0,(f["netRosterFen"]-1)*10000//totals["net"]),
        dailyUnpricedBudgetFen=(f["netRosterFen"]-1)//case["days"],
        costCarryFen=expense,maxScanToExitS=max(x["exit"]-x["scan"] for x in ledger),
        unresolvedDepartureCount=byRoute.total()-byRoute["DIRECT"])

def guardCheck(r,name,main,variants,core,trucks,origin,d):
    h,res,ticks=review.pull(r,name,"guard")
    check(h["days"]==d and h["experiment"]=="D1-13" and h["inputs"]==origin,"guard identity")
    data=guard.model(main,trucks,d)
    validation.bind(data,h,res,ticks)
    p,_,m=parent(name,"guard")
    b=read(r.pin(name+"/necessary",p/"necessary.json",m["outputs"]["necessary.json"]))
    checked={}
    for a in data["scenarios"]:
        k=a["id"]
        cap=guard.necessary(variants[a["shape"]],data["truck"])
        check(cap==b[a["shape"]]["13米"] and cap["allExcluded"],"capacity proof")
        case,detail=validation.check_case(data,a,res[k],ticks[k],variants,core,name)
        check(not detail["trips"] and case["bought"]==case["n"],"unforeseen direct dispatch")
        dump(r.private/("guard_"+str(d)+"_"+k+".json"),detail,True)
        checked[k]=case
    return dict(cases=checked,necessary=b)

def run(valid,origin,inputs,profiles,evidence,first,again,guard1,guard30):
    cmd="perspective "+" ".join([valid,origin,inputs,profiles,evidence,first,again,guard1,guard30])
    deps=validation.DEPS+guard.departure.DEPS+["guard.py","perspective.py"]
    with Run("perspective",cmd,deps,reference=valid,model=origin,repeat=again,guard=[guard1,guard30]) as r:
        model,variants,core=validation.basis(r,origin,inputs,profiles,evidence)
        p,v,m=r.source(valid,"validation",["summary.json"])
        cases=read(p/"summary.json")["cases"]
        r.note("Compare first-day native repeat by input, clock, order, response and cost provenance")
        hh,res,tick=review.pull(r,first,"departure")
        ha,rep,tc=review.pull(r,again,"departure")
        check(first!=again and hh["days"]==ha["days"]==1 and hh["inputs"]==ha["inputs"]==origin
              and hh["inputHash"]==ha["inputHash"] and
              hh["evidence"]["input_sha256"]==ha["evidence"]["input_sha256"]
              and res==rep and tick==tc,"not repeatable")
        dump(r.out/"repeat.json",dict(first=first,again=again,equal=True,inputs=hh["inputHash"],
              result=canonical(res),clock=canonical(tick),frameTicks=hh["evidence"]["ticks"],
              count=len(res),orders=1399))
        r.note("Aggregate same-input contrasts, repeats and operational exposure")
        cursor=first
        native=res
        summary={}
        for key,row in cases.items():
            name=row["native"]
            if name!=cursor:
                _,native,_=review.pull(r,name,"departure")
                cursor=name
            file=key+".json"
            check(m["data_hash"][name]==r.m["data_hash"][name],"clock link")
            detail=read(r.pin("record/"+key,v/file,m["private_hashes"][file]))
            data=guard.corridor.window(model,row["days"])
            arm,=[a for a in data["scenarios"] if a["id"]==row["id"]]
            summary[key]=assessment(data,arm,row,native[row["id"]]["events"],core[2],detail)
        contrasts={}
        for d in guard.corridor.DAYS:
            a,b,c=[cases[f"{d}_{x}"] for x in ["OUT","RECT","SQ"]]
            contrasts[str(d)]=dict(full=comp(a,c),pack=comp(a,b),unit=comp(b,c))
        dump(r.out/"details.json",dict(cases=summary,contrasts=contrasts))
        r.note("Verify alternative 13m reference and compulsory-unit bound")
        p,_,m0=guard.base.parent(DATA)
        trucks=read(p/"vehicles.json")["templates"]
        check(m0["outputs"]["vehicles.json"]==r.m["data_hash"]["fleet"],"catalog drift")
        out={str(d):guardCheck(r,name,model,variants,core,trucks,origin,d) for d,name in [(1,guard1),(30,guard30)]}
        dump(r.out/"guard.json",out)
        r.note("Vehicle evidence unavailable; research-only")

if __name__=="__main__":
    run(*sys.argv[1:])
