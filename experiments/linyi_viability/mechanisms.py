"""Join screened batches and chargeable time to each verified duty. No new simulation."""
from experiments.linyi_calibration import archive as cal
from . import obligation, diagnosis
from .audit import DEPS,FROZEN
from .archive import Run,HERE,ROOT,check,read,dump
from .inputs import SPEC,bind,window

INDEX=read(HERE/"references.json")
LEDGER="RUN_20261215_163112_evidence"
REGISTRY="810b9d6c1f308210ca58780289b436e1f596c6cd453d2088277ee6dde1b72203"
FILES=DEPS+["obligation.py","diagnosis.py","mechanisms.py","references.json","release.py",
             ROOT/"tests/test_linyi_viability_obligation.py",ROOT/"tests/test_linyi_viability_diagnosis.py"]


def origin(r):
    m=read(r.pin("calibration",cal.OUT/LEDGER/"manifest.json",REGISTRY,"existing source values"))
    fees=read(r.pin("fees",cal.CONTROL/LEDGER/"fees.json",m["private_hashes"]["fees.json"],"F11 existing DEV"))
    check(len(fees)==SPEC["templates"],"fee records")
    return fees


def obligations(r,vehicles):
    anchors=read(r.old("data/anchors.json"))
    assessment=obligation.account(anchors,vehicles,SPEC["weekly"])
    old={row["ref"]:row for row in read(r.old("data/quotes.json"))}
    elig=read(r.old("receipts/terms.json"))["eligibility"]
    summary=assessment["summary"]
    for former,scope in [(elig["mandatory"],summary["eligible"]),(elig["unserved"],summary["mandatory"]["uncovered"]),
                          (elig["accepted"],summary["optional"]["committed"]),(elig["total"],summary["registered"])]:
        check([former[k] for k in ("batches","tickets","net","massG","volume")]==
              [scope[k] for k in ("batches","tickets","registeredNetFen","grams","mm3")],"coverage")
    compact=[]
    for a in assessment["detail"]:
        if not a["inScope"]:
            continue
        q=old[a["ref"]]
        truck=a["models"]["17500"]
        check([q["quote"][k] for k in ("A","B","netB")]==list(truck["marginsFen"].values())
              and q["quote"]["residual"]==a["residualFen"] and all(
              (not info["reasons"])==a["sections"][name]["capacityAndTargetNotExcluded"]
              for name,info in q["sections"].items()),"LY-OWN original hurdle")
        compact.append(dict(batch=a["ref"],tickets=a["tickets"],issues=a["issues"],mm=a["mm"],
            net=a["net"],ticketsFee=a["fee"],balance=a["margin"],adjustment=a["residualFen"],
            mass=a["grams"],cube=a["mm3"],pieces=a["pieces"],direct=truck["marginsFen"],
            room=a["sections"]["room"],basic=a["sections"]["basic"],caps=a["serviceCaps"],
            catalogue=[dict(length=int(size),**{k:v for k,v in item.items() if k not in
                       ("extraFen","breakEvenPriceFen","targetDeltaFen")}) for size,item in a["models"].items()]))
    dump(r.private/"obligations.json",assessment["detail"],True)
    dump(r.out/"rights.json",dict(summary=summary,contracts=sorted(compact,key=lambda z:z["batch"]),
                                 previousMatched=True))


def evaluate(r,d,tag,truck,fees,model):
    scenario=window(model,d)
    book=read(r.get(tag,"summary.json","audit"))
    def get(table,key):
        return read(r.get(tag,table+"/"+key+".json","audit"))
    check(book["days"]==d and book["inputs"]==FROZEN["inputs"],"horizon")
    report={}
    identities={}
    backing={}
    for arm in scenario["scenarios"]:
        k=arm["id"]
        record=book["cases"][k]
        orders,buses,visits=get("tickets",k),get("carrier",k),get("own",k)
        events=diagnosis.pathways(visits,orders,truck,arm["offsetS"],not arm["attach"])
        path=diagnosis.period(orders,buses,visits,d)
        declared=[x["i"] for x in orders if x["prepared"]]
        attached=[x["i"] for x in orders if x["trip"]>=0]
        check(arm["selected"]==declared and len(attached)==record["own"] and
              all(x["ref"]==SPEC["weekly"] for x in visits),"unapproved departure")
        identities[k]=dict(declared=declared,loaded=attached)
        month=dict(events=events,
           priorPasses=sum(v["passMidnight"] for v in events),
           onePasses=sum(v["ifOneHour"]>=300000 for v in events),
           twoPasses=sum(v["ifTwoHours"]>=300000 for v in events),
           minPriorSeconds=min(v["maxPriorWaitS"] for v in events),
           minScore=min(v["Bdirect"] for v in events),maxFill=max(v["fill"] for v in events),
           minRoom=min(v["spare"] for v in events),
           proxyWithin={str(h):sum(row["etaProxy"]-row["scan"]<=h*3600 for row in orders)
                        for h in (48,72,96,120)}, signedReceipts=sum(row["receipt"] is not None for row in orders))
        check(month["minScore"]==record["minB"] and not month["signedReceipts"],"proxy and actual")
        if k.endswith("0"):
            ref=(orders,buses,path)
        else:
            pair=book["pairs"][k]
            detail=get("matches",k)
            costs,backing[k]=diagnosis.account(pair,events,detail,ref[0],ref[1],fees)
            month.update(costs,periods=diagnosis.compare(ref[2],path,pair))
        report[k]=month
    overlaps={}
    for left,right in (("N1","D1"),("N2","D2"),("N1","N2"),("D1","D2")):
        overlap=overlaps[left+right]={}
        for field in ("declared","loaded"):
            l,rhs=set(identities[left][field]),set(identities[right][field])
            overlap[field]=dict(left=len(l),right=len(rhs),both=len(l&rhs),same=l==rhs)
    dump(r.private/f"link_{d}.json",dict(ids=identities,backing=backing),True)
    return dict(days=d,arms=report,overlap=overlaps,candidates=[k for k,p in book["pairs"].items() if p["conditional"]])


def run():
    with Run("mechanisms","mechanisms",FILES,controls=INDEX,preload=SPEC["weekly"],movement=SPEC["arms"]) as r:
        bind(r)
        for tag,h in {**INDEX["hashes"],**FROZEN["pins"]}.items():
            r.seal(tag,h)
        fees=origin(r)
        vehicles=read(r.old("data/CONT_vehicles.json"))
        model=read(r.get(FROZEN["inputs"],"model.json","inputs"))
        truck=next(t for t in vehicles["templates"] if t["code"]=="CONTRACT_17500")
        check(model["truck"]==truck,"price and physical screen")
        obligations(r,vehicles)
        pages={}
        for d in SPEC["days"]:
            r.note(f"Attributing charges and service timing for {d} days")
            pages[str(d)]=evaluate(r,d,INDEX["audit"][str(d)],truck,fees,model)
        dump(r.out/"sensitivity.json",dict(periods=pages,commercialProof=False,operatingApproval=False))


if __name__=="__main__":
    run()
