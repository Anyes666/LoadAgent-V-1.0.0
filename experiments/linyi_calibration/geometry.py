"""Piece vs envelope projection checks for all non-legacy fixtures and D1 cargo."""
import sys
from .archive import Run, check, read, dump
from . import moments

def run(screen,lots,validation):
    with Run("geometry",f"geometry {screen} {lots} {validation}",["geometry.py","moments.py","pack.py","screening.md"],
             gate="STATIC_PROJECTION") as r:
        _,s,sm=r.source(screen,"screen",["profiles.json","variants.json","model.json"])
        _,v,_=r.source(lots,"lots",["variants.json"])
        p,j,vm=r.source(validation,"validation",["summary.json"])
        check(sm["data_hash"][lots]==vm["data_hash"][lots]==r.m["data_hash"][lots]
              and sm["data_hash"][validation]==r.m["data_hash"][validation],"input basis")
        data=read(s/"model.json")
        truck=data["truck"]
        rt=read(v/"variants.json")
        after=read(s/"variants.json")
        tests={}
        for k,rows in dict(D1_RECT=rt["rect"][:1399],D1_SQ=rt["square"][:1399],
                     D2_RAW=read(s/"profiles.json"),D2_SQ=after["square"][:1399]).items():
            tests[k]=moments.summary(rows,truck)
        cases=read(p/"summary.json")["cases"]
        details={}
        for key,z in cases.items():
            if not z["own"]:
                continue
            name=key+".json"
            manifest=read(r.pin(name,j/name,vm["private_hashes"][name]))
            checks=[]
            for t in manifest["trips"]:
                ix=[data["stream"][i][1] for i in t["ids"]]
                template=[rt["square"][i] for i in ix]
                corrected=[after["square"][i] for i in ix]
                x=moments.verify_trip(template,t["load_plan"]["placements"],truck)
                check(len(x["legs"])==len(t["legs"]) and all(l["beforeUnits"]==b["beforeUnits"] and
                      l["aboardG"]==b["aboardG"] and all(l["uniform"][k]==b["projection"][k]
                        for k in ("xMm","yMm","dxMm","dyMm","centered")) for l,b in zip(x["legs"],t["legs"])),
                      "stored projection")
                checks.append(dict(**x,blockedShape=sum(a["shapeReview"] for a in corrected),
                            missingDeclaration=sum(a["requiresDeclaration"] for a in corrected)))
            details[key]=checks
        dump(r.out/"geometry.json",dict(samples=tests,trips=details,release=False,optimization=False))

if __name__=="__main__":
    run(*sys.argv[1:])
