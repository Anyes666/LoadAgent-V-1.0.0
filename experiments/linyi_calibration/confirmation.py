"""D2 rebind the corrected cargo, PLE time trace, two-sided bounds and books."""
import sys
from collections import Counter
from . import review,validation,screening,triage,pack,corridor,discipline,perspective,supply,intervals,pairing
from .archive import Run,check,dump,read,canonical,base
from .evidence import DATA
from . import moments

DEPS=screening.DEPS+validation.DEPS+["confirmation.py","supply.py","supply.md","intervals.py","intervals.md",
           "discipline.py","pairing.py","perspective.py","moments.py"]

def origin(r,corrected,lots,ev):
    a,b,_=r.anchor(DATA,["templates.json","row_index.json","economics.json","vehicles.json",
                        "orders.json","road_posthoc.json"])
    _,v,_=r.source(lots,"lots",["model.json"])
    _,u,m=r.source(corrected,"screen",["model.json","variants.json","profiles.json","screen.json"])
    p,q,_=r.source(ev,"evidence",["rates.json","review.json"])
    check(all(r.m["data_hash"][k]==m["data_hash"][k] for k in (ev,lots,DATA)),"scenario hash")
    raw=read(b/"templates.json")
    idx=read(b/"row_index.json")
    inv=read(r.pin("inventory",triage.INVENTORY,triage.INVENTORY_HASH))
    src,=[x for x in inv if x["source"]=="F11"]
    r.pin("F11",triage.ENTERPRISE/src["file"],src["sha256"],"enterprise / approved rows")
    names=triage._source(raw,idx)
    earlier=read(v/"model.json")
    risk=read(q/"review.json")
    bills=[screening.resolve(o,risk[o["id"]],screening.signals(o,names[o["id"]]),earlier["truck"]) for o in raw]
    model,variants=screening.setup(bills,earlier)
    check(all(canonical(obj)==canonical(read(u/path)) for path,obj in [
        ("model.json",model),("profiles.json",bills),("variants.json",variants)]),"D2 reconstruction")
    stream=read(b/"orders.json")
    check(list(corridor.unique(stream,bills))==model["stream"],"D2 order linkage")
    core=(model,bills,stream,read(p/"rates.json")["rates"],read(a/"economics.json"),read(b/"road_posthoc.json"))
    return model,variants,core,read(a/"vehicles.json")["templates"]

def side_checks(data,arm,case,detail,fleet,rows):
    entries=detail["ledger"]
    books=[]
    for i,t in enumerate(entries):
        ref=data["stream"][i][1]
        template=arm["templates"][ref]
        b=rows[ref]
        check(not t["releaseVerified"] and not template["physicalApproval"] and
              t["creditedOnVerifiedEvidenceFen"]==0,"simulated not observed")
        check(not (b["shapeReview"] or b["hard"]) or t["route"] in ("RISK","SPECIAL"),"special case")
        check(not arm["id"]=="ID" or not b["requiresDeclaration"] or t["trip"]<0,"missing declaration")
        # An unused candidate package has no effect on a service purchase in EXT.
        t.update(engineering=template["clearance"],shapeSignal=template["form"],
                 declarationGate=template["identity"],needsDeclaration=b["requiresDeclaration"])
        if t["trip"]<0:
            books.append(tuple(arm["plans"][ref]["book"]))
    load=[]
    for trip in detail["trips"]:
        trip_bills=[rows[data["stream"][i][1]] for i in trip["ids"]]
        diagnosis=moments.verify_trip(trip_bills,trip["load_plan"]["placements"],data["truck"])
        check(diagnosis["allPieceCentered"],"piece projection")
        load.append(diagnosis)
    check(len(books)==case["bought"],"purchase count")
    freq=Counter(books)
    # Use rational units independently from billing.grid and a second cent identity.
    q={k:[(pairing.quantity(x,k),n) for x,n in freq.items()] for k in ("m3","billable","tonne")}
    for row in case["account"]["prices"]:
        a,b=row["rate"]
        amount=0
        for unit,n in q[row["mechanism"]]:
            whole,rem=divmod(a*unit.numerator,b*unit.denominator)
            amount+=n*(whole+int(2*rem>=b*unit.denominator))
        check(amount==row["totalFen"],"purchase matrix")
    sup=supply.audit(data,{arm["id"]:arm},case,entries,fleet)
    variants,proofs={},{}
    for scenario in ("mixed","segregated"):
        groups=intervals.records(data,arm,entries,scenario=="segregated")
        for k,size in (("all",17500),("to13",13000)):
            tracks=tuple((t["payload_g"],t["limit_mm3"],t["cost_fen"]) for t in fleet
                       if t["source"]=="CONTRACT" and t["mm"][0]<=size)
            name=k+"_"+scenario
            z,proof=intervals.test_profile(groups,tracks,sup)
            for key in ("cost","target"):
                ref=sup["profiles"][k][key]["tests"]["departure" if scenario=="mixed" else "segregated"]
                check(z["vehiclesAtLeast"]<=ref["vehiclesAtLeast"] and z[key+"FloorFen"]<=ref["salesFloorFen"],
                      "S2 / S3")
            variants[name]=z
            proofs[name]=proof
    return books,dict(supply=sup,flex=variants,tripChecks=load,pricesChecked=len(case["account"]["prices"])),proofs

def run(screen,lots,ev,*native):
    args=" ".join([screen,lots,ev,*native])
    with Run("confirmation","confirmation "+args,DEPS,stage="D2",native=native,screen=screen) as r:
        r.m.update(business_rules="D2 / INDEPENDENT SHAPE / IDENTITY / SCAN48 / BOTH SIDES",
                   fleet="HIRED_17500 and purchased service under D1 capacities")
        r.note("Rebuild stream, independent physical admission and PLE templates")
        data,variants,core,fleet=origin(r,screen,lots,ev)
        cases={}
        ledger={}
        proofs={}
        bridge={}
        cash={}
        repeats=None
        for day,name in zip((*corridor.DAYS,1),native,strict=True):
            h,res,ticks=review.pull(r,name,"corrected")
            check(h["days"]==day and h["experiment"]=="D2" and h["inputs"]==screen,"D2 source")
            state=corridor.window(data,day)
            validation.bind(state,h,res,ticks)
            if day==1:
                if repeats is not None:
                    check(native[0]!=name and repeats["result"]==canonical(res) and repeats["clock"]==canonical(ticks)
                          and repeats["input"]==h["inputHash"],"fresh workspace reproducibility")
                    repeats.update(second=name,equal=True)
                    continue
                repeats=dict(first=name,input=h["inputHash"],result=canonical(res),clock=canonical(ticks),equal=False)
            annual={}
            for arm in state["scenarios"]:
                code=arm["id"]
                label=f"{day}_{code}"
                r.note("Check "+label+" trace, admissions, payments and carrier exposure")
                case,detail=validation.check_case(state,arm,res[code],ticks[code],variants,core,name)
                case["queuing"]=discipline.replay(state,arm,res[code],ticks[code])
                books,extra,cert=side_checks(state,arm,case,detail,fleet,variants[arm["shape"]])
                cases[label]=case
                ledger[label]=extra
                cash[label]=perspective.assessment(state,arm,case,res[code]["events"],core[2],detail)
                annual[code]=books
                dump(r.private/(label+".json"),detail,True)
                dump(r.private/("windows_"+label+".json"),cert,True)
            reference=cases[f"{day}_EXT"]
            bridge[day]={}
            proofs[day]={}
            for k in ("COND","ID"):
                z=cases[f"{day}_"+k]
                bridge[day][k]=dict(full=perspective.comp(reference,z))
                proofs[day][k]=pairing.compare(reference,z,annual["EXT"],annual[k])
        check(repeats and repeats["equal"] and len(cases)==12,"case matrix")
        dump(r.out/"summary.json",dict(cases=cases,stage="D2_CORRECTED",optimization=False,production=False))
        dump(r.out/"sides.json",dict(cases=ledger,coverage="CONDITIONAL",dispatch=False))
        dump(r.out/"repeat.json",repeats)
        dump(r.out/"details.json",dict(cases=cash,contrasts=bridge))
        dump(r.out/"proof.json",dict(windows=proofs))
        r.note("Corrected operating accounts verified. No dispatch or optimization")

if __name__=="__main__":
    run(*sys.argv[1:])
