"""Revalidate every D1 clock including empty reviews. No new simulation."""
import sys
from . import validation,review,discipline,corridor,guard,perspective
from .archive import Run, check, canonical, read, dump, base
from .evidence import DATA

def run(valid,insight,lots_id,inputs,profiles,evidence,g1,g30):
    args=" ".join([valid,insight,lots_id,inputs,profiles,evidence,g1,g30])
    with Run("crosscheck","crosscheck "+args,validation.DEPS+guard.departure.DEPS+
             ["guard.py","perspective.py","discipline.py","crosscheck.py"],
             stage="D1_QUEUE_AUDIT",args=args) as r:
        model,variants,core=validation.basis(r,lots_id,inputs,profiles,evidence)
        p,v,m=r.source(valid,"validation",["summary.json"])
        b,u,f=r.source(insight,"perspective",["guard.json"])
        s=read(p/"summary.json")["cases"]
        guards=read(b/"guard.json")
        a,_,fm=base.parent(DATA)
        trucks=read(a/"vehicles.json")["templates"]
        check(fm["outputs"]["vehicles.json"]==r.m["data_hash"]["fleet"] and
              m["data_hash"][lots_id]==r.m["data_hash"][lots_id] and
              f["data_hash"][valid]==r.m["data_hash"][valid],"lineage")
        jobs=[(d,s[str(d)+"_SQ"]["native"],"departure") for d in corridor.DAYS]
        jobs.extend([(1,g1,"guard"),(30,g30,"guard")])
        reports={}
        for d,name,kind in jobs:
            meta,res,ticks=review.pull(r,name,kind)
            alt=kind=="guard"
            check(meta["days"]==d and meta["inputs"]==lots_id and
                  (f if alt else m)["data_hash"][name]==r.m["data_hash"][name],"engine identity")
            data=guard.model(model,trucks,d) if alt else corridor.window(model,d)
            validation.bind(data,meta,res,ticks)
            for arm in data["scenarios"]:
                key=arm["id"]
                label=f"{d}_{key}"
                code="guard_"+label if alt else label
                r.note("Reconstruct "+code)
                expected=guards[str(d)]["cases"][key] if alt else s[label]
                fresh,lines=validation.check_case(data,arm,res[key],ticks[key],variants,core,name)
                path=code+".json"
                ref=r.pin(path,(u if alt else v)/path,(f if alt else m)["private_hashes"][path])
                check(canonical(fresh)==canonical(expected) and canonical(lines)==canonical(read(ref)),"replay drift")
                reports[code]=discipline.replay(data,arm,res[key],ticks[key])
                if alt:
                    rule=guard.necessary(variants[arm["shape"]],data["truck"])
                    check(rule==guards[str(d)]["necessary"][arm["shape"]]["13米"],"guard drift")
        dump(r.out/"crosscheck.json",dict(cases=reports,equal=True,offset=corridor.OFFSET,optimization=False))

if __name__=="__main__":
    run(*sys.argv[1:])
