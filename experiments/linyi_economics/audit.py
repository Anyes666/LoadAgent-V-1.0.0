from .archive import Run, read, dump, check, digest
from .receipts import BASE,book
from .ingest import dataset,shared
from .audit_lots import audit
from .bridge import witness_keys
from .lots import summarize


def run():
    with Run("audit","audit",BASE+["audit_lots.py","bridge.py","lots.py","audit.py"]) as r:
        p=dataset(r,True)
        d=shared(p)
        f=book(r)
        check(f["witness"]==witness_keys(f["bridge"]) and f["lots"]==summarize(f["groups"],d["trucks"]),
              "published records")
        r.note("Reconstruct moments, fee boundaries and kept-ticket manifests independently")
        q=audit(read(p["history/LOCAL"]),read(p["local_buses"]),d["profiles"],d["model"],
                d["trucks"],f["groups"],f["lots"])
        for k in ("design.json","layer.py"):
            check(digest(r.old("source/experiments/linyi_viability/"+k))==
                  r.m["source_hashes"]["experiments/linyi_viability/"+k],"prior rates or layer drift")
        check(q["trials"]==3200 and q["verified"]==1861 and q["better"]==0 and
              len(f["robust"]["rows"])==40 and not any(z["floorTarget"] for z in f["robust"]["rows"])
              and not any(z["worked"] for z in f["detail"]["results"])
              and all(z["dailyCount"]==z["lineCount"]==0 for z in f["point"]["cases"]),"conclusions")
        dump(r.out/"audit.json",dict(**q,ledger=len(f["witness"]),source=1399,technical="PASS",
             business="NO_GO",physicalAuthorization=None,optimization=False))


if __name__=="__main__":
    run()
