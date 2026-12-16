"""Controlled local React viewer. The charts read the reconciled PLE journal only."""
import sys
import subprocess
from .archive import DESIGN,ROOT,HERE,UI,Run,parent,check,read,dump,digest
from . import review

NAME="临沂经营场景校准.html"

def selected(record,keys):
    return {k:record[k] for k in keys.split()}

def feed(validation,lot,paired,insight):
    with Run("replay",f"web replay {validation} {lot} {paired} {insight}",["web.py","review.py"],
             reference=validation) as r:
        p,v,m=r.source(validation,"validation",["summary.json"])
        _,w,_=r.source(lot,"lots",["model.json","variants.json"])
        q,_,pr=r.source(paired,"pairing",["proof.json"])
        o,_,mr=r.source(insight,"perspective",["details.json","repeat.json","guard.json"])
        check(m["data_hash"][lot]==r.m["data_hash"][lot] and
             pr["data_hash"][validation]==mr["data_hash"][validation]==r.m["data_hash"][validation],
             "comparison chain")
        model=read(w/"model.json")
        props=read(w/"variants.json")["rect"][:1399]
        cases=read(p/"summary.json")["cases"]
        stream=model["stream"]
        refs=[s[1]%len(props) for s in stream]
        # No source serial, names, personal data or row references in the UI.
        book=dict(version=DESIGN["version"],release=False,proof=read(q/"proof.json"),
             audit=read(o/"details.json"),repeat=read(o/"repeat.json"),arms={},
             metadata=[selected(b,"stop weightG declaredMm3 pieces hard risk requiresDeclaration") for b in props],
             arrivals=[x[0] for x in stream],refs=refs,guard={d:{k:t["13米"] for k,t in row["necessary"].items()}
             for d,row in read(o/"guard.json").items()})
        current=None
        for code,case in cases.items():
            key=case["id"]
            if case["native"]!=current:
                current=case["native"]
                _,events,_=review.pull(r,current,"departure")
                check(r.m["data_hash"][current]==m["data_hash"][current],"native link")
                r.note("Sync "+str(case["days"])+"d events")
            arm,=[a for a in model["scenarios"] if a["id"]==key]
            name=code+".json"
            raw=read(r.pin("ledger/"+code,v/name,m["private_hashes"][name]))
            lines=raw["ledger"]
            n=case["n"]
            times=[]
            index={}
            recipes=[]
            for j,(a,e) in enumerate(zip(lines,events[key]["events"],strict=True)):
                i=stream[j][1]
                jobs=arm["plans"][i]["jobs"]
                steps=tuple((x["op"],x["seconds"]) for x in jobs)
                if steps not in index:
                    index[steps]=len(recipes)
                    recipes.append(steps)
                check(a["i"]==j and [a["ready"],a["call"],a["exit"],a["trip"],a["slot"]]==e[:5]
                      and a["scan"]==e[6]+8,"inconsistent clock")
                times.append([a["scan"],a["ready"],a["call"],a["originRelease"],a["exit"],a["proxy"],
                               a["trip"],a["route"],a["net"],a["directCost"],index[steps],*e[5:]])
            loads=[]
            for trip in raw["trips"]:
                loads.append(dict(**selected(trip,"ids call arrival gate dock exit mass area cube cycles legs token_free_s "
                       "vehicle_cost_fen net_margin_fen gross_margin_fen net_after_direct_fen gross_after_direct_fen"),
                     cells=[[int(u["order_id"]),u["x_mm"],u["y_mm"],*u["mm"],u["mass_g"]] for u in
                            trip["load_plan"]["placements"]]))
            check(n==len(times) and sum(len(x["ids"]) for x in loads)==case["own"] and
                  sum(t[8]-t[9] for t in times)==case["account"]["finances"]["netDirectFen"] and
                  sum(t[4]-t[0]<=172800 for t in times)==case["scan48"],"replay integrity")
            book["arms"][code]=dict(label=arm["name"],s=case,times=times,loads=loads,recipes=recipes)
        dump(r.private/"feed.json",book,True)
        dump(r.out/"replay.json",dict(cases=list(cases),rows=sum(a["n"] for a in cases.values()),
             sha256=digest(r.private/"feed.json"),trips=sum(a["trips"]["self_trips"] for a in cases.values())))


def build(ident):
    with Run("site","web site "+ident,["web.py","bundle.mjs",*UI.glob("*.*"),ROOT/"package.json",
                                      ROOT/"package-lock.json",ROOT/"tsconfig.json"],replay=ident) as r:
        _,v,_=r.source(ident,"replay",["feed.json"])
        r.note("TypeScript and offline React")
        for label,cmd in [
            ("types",["node",str(ROOT/"node_modules/typescript/bin/tsc"),"--noEmit","--ignoreConfig",
             "--jsx","react-jsx","--target","ES2022","--module","ESNext","--moduleResolution","bundler",
             "--lib","ES2022,DOM","--strict","--skipLibCheck",str(UI/"main.tsx"),str(UI/"ambient.d.ts")]),
            ("build",["node",str(HERE/"bundle.mjs"),str(v/"feed.json"),str(r.private/"交付")])]:
            with (r.private/(label+".log")).open("xb") as log:
                subprocess.run(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,timeout=160,check=True)
        proof=read(r.private/"交付/build.json")
        check(digest(r.private/"交付"/NAME)==proof["sha256"] and digest(v/"feed.json")==proof["payload"],"offline payload")
        dump(r.out/"build.json",proof)


if __name__=="__main__":
    {"replay":feed,"site":build}[sys.argv[1]](*sys.argv[2:])
