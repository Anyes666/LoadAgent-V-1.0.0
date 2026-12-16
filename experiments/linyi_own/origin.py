"""Scope audit and deterministic, relaxed necessary revenue bounds."""
import json
import subprocess
import sys
from collections import Counter
from .archive import Run, FROZEN, check, read, dump, INDEX, canonical
from .bounds import analyze
from experiments.linyi_modes.layout import eligible


def audit():
    with Run("origin","origin",["origin.py","bounds.py"],inputs=INDEX,holdout=False) as r:
        r.note("Checking sealed LY-MODE and LY-CAL lineage")
        for f in ("verify_delivery.py","verify_modes.py","verify_contract.py"):
            r.sealed(f)
        run=subprocess.run([sys.executable,"-B","-X","utf8","verify_delivery.py"], cwd=FROZEN,
                           text=True,capture_output=True,encoding="utf-8",timeout=480)
        (r.private/"upstream.log").write_text(run.stdout+"\n"+run.stderr,encoding="utf-8")
        check(not run.returncode,"previous package")
        verified=json.loads(run.stdout.strip().splitlines()[-1])
        check(verified["technical"]=="PASS" and verified["business"]=="NO_GO","previous result")
        profiles,vehicles,anchors,orders=[read(r.sealed("data/"+f+".json")) for f in
                                ("profiles","CONT_vehicles","anchors","orders")]
        model=read(r.frozen("统一实验数据集/model.json"))
        n=len(profiles)
        first=[j for ar,j in model["stream"] if ar<86400]
        check(n==1399 and sorted(first)==list(range(n)) and len(anchors)==14 and
              len(model["templates"])==2*n and len(orders)==41334,"population")
        seen=Counter()
        for (ar,j),o in zip(model["stream"],orders,strict=True):
            p=profiles[j%n]
            day=ar//86400
            check(o["day"]==day and ar==o["arrival_s"] and o["base"]==p["id"] and
                  model["templates"][j]["stop"]==p["stop"],"arrival and direction")
            seen[day,p["id"]]+=1
            check((j<n)==(seen[day,p["id"]]==1),"first copy rule")
        r.note("Bounding unassisted revenue by stop and lane")
        bounds=analyze(profiles,vehicles,anchors)
        branches=Counter(p["channel"] for p in profiles)
        candidates=Counter(p["kind"] for p in profiles if eligible(p))
        check(sum(candidates.values())==197,"eligible count")
        dump(r.out/"origin.json",dict(verified=verified,day1=n,days30=len(orders),templateHash=canonical(profiles),
             ordersHash=canonical(orders),channels=branches,candidates=candidates,
             activeStops=bounds["pointCount"],lanes=bounds["laneCount"],mapped=sum(bool(b["stop"]) for b in anchors),
             contractMapped=sum(bool(b["contract"] and b["stop"]) for b in anchors),
             saleableVerified=sum(b["saleable_verified"] is True for b in anchors),
             bounds={k:dict(total=v["total"],contracts=v["contracts"]) for k,v in bounds["tiers"].items()},
             evidence="NO_VERIFIED_ACQUIRED_LOADS",optimizer=False))
        dump(r.private/"limits.json",bounds)

if __name__=="__main__":
    audit()
