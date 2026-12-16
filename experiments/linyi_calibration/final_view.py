"""Load the corrected D2 journal alongside the rejected D1 history. No raw names or references."""
import sys
from . import review,web
from .archive import Run,read,dump,check,digest

def make(replay,confirm,screen,geometry,relaxed,supply,windows,cross):
    args=" ".join([replay,confirm,screen,geometry,relaxed,supply,windows,cross])
    with Run("replay","final_view "+args,["final_view.py","web.py","review.py","screening.md","evidence.py"],
             review=confirm,screen=screen,former=replay) as r:
        _,old,h=r.source(replay,"replay",["feed.json"])
        p,z,c=r.source(confirm,"confirmation",["summary.json","details.json","proof.json","sides.json","repeat.json"])
        s,v,m=r.source(screen,"screen",["screen.json","pack.json","variants.json","model.json"])
        g,_,mg=r.source(geometry,"geometry",["geometry.json"])
        l,_,ml=r.source(relaxed,"relaxation",["relaxation.json"])
        fp,_,ms=r.source(supply,"supply",["supply.json"])
        ip,_,mi=r.source(windows,"windows",["intervals.json"])
        x,_,mx=r.source(cross,"crosscheck",["crosscheck.json"])
        check(c["data_hash"][screen]==mg["data_hash"][screen]==ml["data_hash"][screen]==r.m["data_hash"][screen]
              and mi["data_hash"][supply]==r.m["data_hash"][supply] and
              read(x/"crosscheck.json")["equal"] and read(p/"repeat.json")["equal"],"revision evidence")
        oldvalid,=[key for key in m["data_hash"] if key.endswith("_validation")]
        check(len({rec["data_hash"][oldvalid] for rec in (m,h,ms,mi,mx,mg)})==1,"D1 versions")
        book=read(old/"feed.json")
        model=read(v/"model.json")
        rows=read(v/"variants.json")["square"][:1399]
        stream=model["stream"]
        check([i[0] for i in stream]==book["arrivals"] and [i[1]%1399 for i in stream]==book["refs"],
              "arrival remap")
        for a,b in zip(book["metadata"],rows,strict=True):
            check(all(a[key]==b[key] for key in ("stop","weightG","declaredMm3","pieces","hard")),"ticket")
            a.update(joint=b["channel"],hasForm=b["shapeReview"],method=b["kind"],
                     extra=b["requiresDeclaration"],trial=b["solo"],candidate=b["bulk"])
        now=read(p/"summary.json")["cases"]
        physical=read(g/"geometry.json")
        audit=read(p/"details.json")
        book.update(corrected=read(s/"screen.json")["stats"],inventory=read(s/"pack.json")["120000"],
           revision=2,geometry=physical,relaxed=read(l/"relaxation.json")["cases"],
           current=read(p/"proof.json")["windows"],correctAudit=audit,repeatCorrected=read(p/"repeat.json"),
           carrier=read(p/"sides.json")["cases"])
        fx=read(ip/"intervals.json")["cases"]
        for k,x in read(fp/"supply.json")["cases"].items():
            if k in fx:book["carrier"][k]=dict(supply=x,flex=fx[k])
        latest=None
        for code,case in now.items():
            key=case["id"]
            if latest!=case["native"]:
                latest=case["native"]
                _,events,_=review.pull(r,latest,"corrected")
                check(r.m["data_hash"][latest]==c["data_hash"][latest],"engine")
                r.note("Add corrected "+str(case["days"])+"d operations")
            arm,=[a for a in model["scenarios"] if a["id"]==key]
            path=code+".json"
            info=read(r.pin("corrected/"+code,z/path,c["private_hashes"][path]))
            check(not info["trips"] and not case["own"],"new trip would require physical review")
            times=[]
            index={}
            recipes=[]
            for j,(a,e) in enumerate(zip(info["ledger"],events[key]["events"],strict=True)):
                meta=book["metadata"][book["refs"][j]]
                ix=stream[j][1]
                steps=tuple((p["op"],p["seconds"]) for p in arm["plans"][ix]["jobs"])
                if steps not in index:
                    index[steps]=len(recipes)
                    recipes.append(steps)
                check(a["i"]==j and [a["ready"],a["call"],a["exit"],a["trip"],a["slot"]]==e[:5]
                      and a["scan"]==e[6]+8 and a["shapeSignal"]==meta["hasForm"]
                      and a["needsDeclaration"]==meta["extra"],"D2 times and gates")
                times.append([a["scan"],a["ready"],a["call"],a["originRelease"],a["exit"],a["proxy"],
                              a["trip"],a["route"],a["net"],a["directCost"],index[steps],*e[5:]])
            check(len(times)==case["n"] and sum(t[8]-t[9] for t in times)==case["account"]["finances"]["netDirectFen"]
                  and sum(t[4]-t[0]<=172800 for t in times)==case["scan48"],"D2 ledger")
            book["arms"][code]=dict(label=arm["name"],s=case,times=times,loads=[],recipes=recipes)
        dump(r.private/"feed.json",book,True)
        dump(r.out/"replay.json",dict(controls=13,corrected=12,rows=sum(z["s"]["n"] for z in book["arms"].values()),
            cases=list(book["arms"]),release=False,sha256=digest(r.private/"feed.json"),
            simulationOnly=True))

if __name__=="__main__":
    make(*sys.argv[1:])
