"""D1 opinion: financial breakeven, source-unique cargo and post-hoc claims separated."""
import sys
import hashlib,json
from collections import Counter
from .archive import DESIGN,Run,canonical,check,dump,read,base
from . import accounts,terminal,review,corridor,lots,sweep
from .evidence import DATA
DEPS=review.DEPS+lots.DEPS+["validation.py","terminal.py"]

def assess(groups,ledger,bills,data,trips,policy):
    """Report all four truck metrics. Never use a positive group total to pass an individual vehicle."""
    key=("net_margin_fen","gross_margin_fen","net_after_direct_fen","gross_after_direct_fen")
    unique=set()
    for t in trips:
        hits=[ledger[i] for i in t["ids"]]
        source=[bills[data["stream"][i][1]] for i in t["ids"]]
        unique.update(x["id"] for x in source)
        t["net_after_direct_fen"]=sum(x["netContribution"] for x in hits)
        t["gross_after_direct_fen"]=sum(x["grossContribution"] for x in hits)
        difference=sum(x["directCost"]-x["transport"] for x in hits)
        check(t["net_margin_fen"]==t["net_after_direct_fen"]+difference and
              t["gross_margin_fen"]==t["gross_after_direct_fen"]+difference,"vehicle accounts")
        t["extraFeeRoomFen"]=t["net_margin_fen"]-policy["gross_target_fen"]
        t["directExtrasFen"]=difference
        t["requiresDeclaration"]=sum(x["requiresDeclaration"] for x in source)
        t["netIfNoOriginEvidenceFen"]=-sum(x["directCost"] for x in hits)
        t["netRegisteredGrossMarginFen"]=None
        t["physicalApproval"]=False
    direct=groups.get("DIRECT",Counter())
    check(sum(t["net_after_direct_fen"] for t in trips)==direct["netContribution"],"direct ledger")
    report={k:dict(**accounts.stats([t[k] for t in trips]),meet=sum(t[k]>=policy["gross_target_fen"]
              for t in trips)) for k in key}
    return dict(measures=report,sourceTemplates=len(unique),repeatedWithinTruck=0,
               requiresDeclaration=sum(t["requiresDeclaration"] for t in trips),
               recordedMargin=None,fullyConfirmedDispatches=0,
               minExtraFeeFen=min((t["extraFeeRoomFen"] for t in trips),default=None),
               totalStops=sum(len(t["legs"]) for t in trips),legCount=sum(len(t["legs"]) for t in trips))

def risk_view(value,ledger,bills,data):
    """Counterfactual loss exposure with booked costs retained, not an alternative timetable."""
    f=value["finances"];g=value["groups"];q=value["totals"]
    outstanding=sum(g.get(k,{}).get("net",0) for k in ("RISK","SPECIAL"))
    carrierGeneral=sum(g.get(k,{}).get("net",0) for k in ("NORMAL","FALLBACK"))
    costs=q["net"]-f["netRosterFen"]
    assumed=sum(g.get(k,{}).get("transport",0) for k in ("RISK","SPECIAL"))
    specialN=sum(g.get(k,{}).get("count",0) for k in ("RISK","SPECIAL"))
    check(outstanding+carrierGeneral+g.get("DIRECT",{}).get("net",0)==q["net"],"risk attribution")
    for row,(_,j) in zip(ledger,data["stream"],strict=True):
        bill=bills[j]
        if bill["hard"]: check(row["route"]=="RISK","self-isolation")
        row.update(declaration=bill["reviewStatus"],releaseVerified=False,
                   engineering=bill["gateAssumption"],receiptVerified=None,
                   externalAccepted=None if row["trip"]<0 else "NOT_APPLICABLE",
                   creditedOnVerifiedEvidenceFen=0)
    return dict(confirmedRevenueUsedFen=0,actualAmountReceivedFen=None,
          noEvidenceAllCostsRetainedFen=-costs,
          unconfirmedSpecialNetFen=outstanding,withoutSpecialIncomeFen=f["netRosterFen"]-outstanding,
          withoutThirdPartyIncomeFen=f["netRosterFen"]-outstanding-carrierGeneral,
          withheldSpecialCount=specialN,specialBaseCostFen=assumed,
          extraBudgetPerSpecialIfPositiveFen=(f["netRosterFen"]-1)//specialN if f["netRosterFen"]>0 and specialN else None,
          extraBudgetOnSpecialBasisBp=(f["netRosterFen"]-1)*10000//assumed if f["netRosterFen"]>0 and assumed else None,
          surcharge={str(r):f["netRosterFen"]-sum((x["transport"]*r+50)//100 for x in ledger
              if x["route"] in ("RISK","SPECIAL")) for r in (0,10,25,50)},
          sellerQualification=None,physicalAuthority=False)

def check_case(model,arm,res,ticks,variants,context,meta):
    bills=variants[arm["shape"]]
    _,_,stream,rates,policy,roads=context
    data=dict(model,templates=[dict(t,freightFen=b["freightFen"]) for b,t in
              zip(bills,arm["templates"],strict=True)])
    checked=sweep.audit(data,arm,res,ticks)
    direct,private=terminal.rebuild(data,arm,res,ticks,bills,stream)
    trips=private["trips"]
    terminal_fees=terminal.complete(trips,roads,policy)
    value,ledger=accounts.cost_model(data,arm,res,bills,stream,rates,policy,checked,roads,DESIGN,terminal_fees)
    audit=assess(value["groups"],ledger,bills,data,trips,policy)
    risk=risk_view(value,ledger,bills,data)
    card=value["finances"]
    single=len(trips)>0
    coverage=value["conditional"]["missingRoad"]==0 and res["external"]+res["own"]==len(ledger)
    sla=res["onTime"]==len(ledger)
    arrival=value["totals"]["arrivalLate"]==0
    okTarget=direct["net_margin_fen"]["below_target"]==0
    operator=single and okTarget and audit["measures"]["net_after_direct_fen"]["min"]>0
    public=dict(id=arm["id"],days=data["horizon"]//86400,n=len(ledger),last=res["last"],
         native=meta,own=res["own"],bought=res["external"],ticks=len(ticks),
         scan48=res["onTime"],arrival48=len(ledger)-value["totals"]["arrivalLate"],
         trips=direct,business=audit,work=checked,account=value,evidence=risk,
         gates=dict(scan48=sla,arrival48Diagnostic=arrival,modelCoverage=coverage,
            directMargin=okTarget if single else None,directContribution=operator if single else None,
            directAfterExpense3000=(audit["measures"]["net_after_direct_fen"]["meet"]==len(trips)) if single else None,
            conditionalBuyer=sla and coverage and card["netRosterFen"]>0 and (not single or operator),
            conditionalHybrid=sla and coverage and card["netRosterFen"]>0 and operator,
            measuredSafety=None,sellerRevenue=None,fullProfit=None,realFulfillment=None,
            verdict="NO_GO",optimization=False))
    return public,dict(ledger=ledger,**private)

def basis(r,lots_id,ident,profiles,evidence):
    p,v,m=r.source(lots_id,"lots",["model.json","variants.json","windows.json","capacity.json"])
    core=review.common(r,ident,profiles,evidence)
    origin,bills,stream,*_=core
    for k in (ident,profiles,evidence):
        check(r.m["data_hash"][k]==m["data_hash"][k],"D1 link")
    parent,s,f=base.parent(DATA)
    pars=read(r.pin("params",s/"parameters.json",f["private_hashes"]["parameters.json"]))
    fleet=read(r.pin("fleet",parent/"vehicles.json",f["outputs"]["vehicles.json"]))["templates"]
    model,variants,diagnosis=corridor.build(origin,bills,stream,fleet,pars)
    for item,path in [(model,v/"model.json"),(variants,v/"variants.json"),(diagnosis,p/"capacity.json")]:
        check(canonical(item)==canonical(read(path)),"D1 inputs drift")
    return model,variants,core

def bind(data,h,res,ticks):
    binary=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf8")
    check(canonical(data)==h["inputHash"] and hashlib.sha256(binary).hexdigest()==h["evidence"]["input_sha256"]
          and list(res)==list(ticks)==[a["id"] for a in data["scenarios"]],"exact project input")

def run(lots_id,ident,profiles,evidence,*names):
    args=" ".join([lots_id,ident,profiles,evidence,*names])
    with Run("validation","validation "+args,DEPS,model=lots_id,inputs=ident,profiles=profiles,
             evidence=evidence,windows=names) as r:
        model,variants,core=basis(r,lots_id,ident,profiles,evidence)
        cases={}
        for d,name in zip(corridor.DAYS,names,strict=True):
            h,res,ticks=review.pull(r,name,"departure")
            check(h["inputs"]==lots_id and h["days"]==d and h["experiment"]=="D1","D1 window")
            data=corridor.window(model,d)
            bind(data,h,res,ticks)
            for arm in data["scenarios"]:
                k=arm["id"];label=str(d)+"_"+k
                r.note("Review "+label)
                report,detail=check_case(data,arm,res[k],ticks[k],variants,core,name)
                dump(r.private/(label+".json"),detail,True)
                cases[label]=report
        dump(r.out/"summary.json",dict(cases=cases,stage="D1_CALIBRATION",scope="SIMULATED",optimization=False))
        r.note("All D1 cases independently reconciled")

if __name__=="__main__":
    run(*sys.argv[1:])
