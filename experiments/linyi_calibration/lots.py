"""Freeze the non-repeating scenario, geometry screens and measured sourcing limitations."""
import sys
from collections import Counter
from . import corridor,ceiling,review
from .archive import Run,check,canonical,dump,read
from .evidence import DATA

DEPS=["lots.py","corridor.py","corridor.md","ceiling.py","events.md","queue_note.md"]
Q="RUN_20261215_164738_recheck"
Q0="RUN_20261215_164356_review"

def duplicates(r,name,mode,stream):
    p,private,m=r.source(name,mode,["summary.json"])
    checks={}
    for key,row in read(p/"summary.json")["cases"].items():
        book=key+".json"
        detail=read(r.pin(name+"/"+book,private/book,m["private_hashes"][book]))
        flags=[]
        for trip in detail["trips"]:
            cohort=[stream[i] for i in trip["ids"]]
            duplicate=len(set(x["base"] for x in cohort))<len(cohort)
            sameSecond=len(set((x["base"],x["arrival_s"]) for x in cohort))<len(cohort)
            ledger=[detail["ledger"][i] for i in trip["ids"]]
            flags.append([duplicate,sameSecond,sum(x["day"]==0 for x in cohort),
                          sum(x["netContribution"] for x in ledger)>=300000,
                          sum(x["grossContribution"] for x in ledger)>=300000])
        g=row["account"]
        checks[key]=dict(selfTrips=len(flags),sourceRepeat=sum(x[0] for x in flags),
            repeatedAtSameTime=sum(x[1] for x in flags),firstDayOnBoard=sum(x[2] for x in flags),
            netAfterDirectMeets=sum(x[3] for x in flags),grossAfterDirectMeets=sum(x[4] for x in flags),
            registeredGrossMargin=None,scan48=row["scan48"],arrival48=row["arrival48"],
            exposureWithoutSpecialRevenueFen=g["finances"]["netRosterFen"]-sum(g["groups"].get(k,{}).get("net",0)
                    for k in ("RISK","SPECIAL")))
    return checks

def run(ident,profiles,evidence):
    with Run("lots",f"lots {ident} {profiles} {evidence}",review.DEPS+DEPS,inputs=ident,profiles=profiles,
             evidence=evidence) as r:
        origin,bills,stream,*_=review.common(r,ident,profiles,evidence)
        # common() has pinned the legacy manifest. Bind additional filenames individually.
        from .archive import base
        pub,v,m=base.parent(DATA)
        params=read(r.pin("params",v/"parameters.json",m["private_hashes"]["parameters.json"]))
        fleet=read(r.pin("fleet",pub/"vehicles.json",m["outputs"]["vehicles.json"]))["templates"]
        r.note("Source reuse and single-truck ceiling")
        hits=duplicates(r,Q0,"review",stream)
        hits.update(duplicates(r,Q,"recheck",stream))
        dump(r.out/"repeat.json",hits)
        dump(r.out/"ceiling.json",ceiling.audit(bills,fleet))
        r.note("First-day nonrepeating cases and peak workload planning")
        model,variants,evidence=corridor.build(origin,bills,stream,fleet,params)
        dump(r.private/"model.json",model,True)
        dump(r.private/"variants.json",variants,True)
        dump(r.out/"capacity.json",evidence)
        dump(r.out/"windows.json",{str(i):canonical(corridor.window(model,i)) for i in corridor.DAYS})
        r.note("No prices or origin amounts changed")

if __name__=="__main__":
    run(*sys.argv[1:])
