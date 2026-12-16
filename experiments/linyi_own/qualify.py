"""Accounting overlap and physical-income bounds on existing observations only."""
from collections import Counter
from experiments.linyi_calibration import archive as earlier
from . import relax
from .archive import Run, dump, check, read, digest
from .cohort import SOURCE, AUDITS, cohorts, SEALED

OLD="RUN_20261215_163112_evidence"
SOURCE_HASH="810b9d6c1f308210ca58780289b436e1f596c6cd453d2088277ee6dde1b72203"


def original(r,ps):
    prev=read(r.pin("fee-index",earlier.OUT/OLD/"manifest.json",SOURCE_HASH,"LY-CAL original reconciliation"))
    protected=r.sealed("evidence/upstream/revenue.json")
    check(digest(protected)==prev["outputs"]["revenue.json"] and prev["status"]=="SUCCESS","fee parent")
    keys=read(r.pin("fee-values",earlier.CONTROL/OLD/"fees.json",prev["private_hashes"]["fees.json"],
              "masked F11 fee columns, pre-existing DEV rows"))
    v=read(protected)
    check(len(keys)==v["n"]==len(ps)==1399,"not F11")
    for p in ps:
        f=keys[p["id"]]
        check((f["净运费"],f["合计运费"])==(p["netFreightFen"],p["freightFen"]) and
              f["净运费"]==f["合计运费"]-sum(f[k] or 0 for k in ("现返","欠返","送货费","结算外转费")),"fee identity")
    return keys


def recorded(tickets,fees):
    billed=[fees[x["base"]]["结算外转费"] for x in tickets]
    net=sum(x["net"] for x in tickets)
    check(all(f is None or type(f) is int and f>=0 for f in billed),"ambiguous value")
    return dict(n=len(tickets),net=net,recorded=sum(y is not None for y in billed),
             blank=billed.count(None),nonzero=sum(bool(y) for y in billed),outbound=sum(y or 0 for y in billed),
             linehaulEquals=sum(fees[x["base"]]["结算干线费"]==x["net"] for x in tickets))


def check_dates(r):
    records=read(r.sealed("evidence/upstream/rates.json"))
    a,b=[records["sources"][k] for k in ("F09","F10")]
    check(a["prior"]==30 and b["prior"]==0 and a["priced"]==27,"source attribution")
    return dict(cut=records["cutoff_exclusive"],F09=a,F10=b,subset="F09 only, F10 has zero pre-cutoff records")


def run():
    with Run("qualify","qualify",SOURCE+["qualify.py","relax.py"],sharedHistoricalGoal=300000) as r:
        frames=cohorts(r)
        vehicle=read(r.sealed("data/CONT_vehicles.json"))
        profiles=read(r.sealed("data/profiles.json"))
        model=read(r.get(SEALED["inputs"],"model.json","inputs"))
        tags=SEALED["native"]
        where=read(r.get(tags[-1],"engine.json","native"))["run"]
        native=read(r.get(tags[-1],where+"/result.json","native"))
        candidate={}
        for k in ("EXT","LOCAL"):
            r.note("Relaxing floor and volume only on the prior "+k+" clock")
            a=relax.audit(profiles,model["stream"],vehicle,native[k]["events"])
            candidate[k]=a["summary"]
            dump(r.private/"points"/(k+".json"),a["private"],True)
        del native
        r.note("Reconciling inherited charges and historical vehicle flags")
        fees=original(r,profiles)
        source=check_dates(r)
        amounts={}
        for d,cases in frames.items():
            def items(code):
                return read(r.get(AUDITS[d],"tickets/"+code+".json","audit"))
            ref=items("EXT")
            calc=recorded(ref,fees)
            if d==1:
                check((calc["nonzero"],calc["outbound"])==(356,2076500),"disbursement count")
            exposure={}
            for k in ("ROOM","WROOM"):
                a=items(k)
                own=[x for x in a if x["trip"]>=0]
                note=recorded(own,fees)
                check(recorded(a,fees)==calc,"origin changes across ownership")
                before={"ROOM":"BASE","WROOM":"WBASE"}[k]
                change=cases[k]["finance"]["profit"]-cases[before]["finance"]["profit"]
                exposure[k]=dict(own=note,comparison=before,observedChange=change,
                    ifAvoidableOnlyForOwner=change+note["outbound"],
                    ifAvoidableOnlyForExternal=change-note["outbound"],commonCorrectionDelta=0)
            amounts[d]=dict(cohort=calc,exposure=exposure)
        dump(r.out/"scope.json",dict(adjustedLedger=False,source=source,fees=amounts,capacity=candidate))


if __name__=="__main__":
    run()
