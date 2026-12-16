"""Bind the approved order stream and reconstruct the three distinct tables of evidence."""
from experiments.linyi_continuous import fleet
from experiments.linyi_warehouse import road
from . import rates, revenue, triage, history, workload
from .archive import Run, DESIGN, ROOT, canonical, read, dump, check

DATA,REVIEW,FINDINGS,ACCEPTANCE = DESIGN["history"]
DEPS=["evidence.py","rates.py","revenue.py","triage.py","history.py","workload.py"]

def run():
    with Run("evidence","evidence",DEPS,inputs=DATA) as r:
        r.note("Seal stream, maps, and prior corrected results")
        pub,v,_=r.anchor(DATA,["templates.json","row_index.json","orders.json","model.json","dataset.json",
                               "economics.json","vehicles.json","lineage.json","road_posthoc.json"])
        p,_,_=r.anchor(REVIEW,["summary.json"])
        r.anchor(FINDINGS)
        r.anchor(ACCEPTANCE)
        inv=read(r.pin("inventory",fleet.INVENTORY,fleet.INVENTORY_HASH))
        for i in range(1,12):
            name=f"F{i:02}"
            item,=[a for a in inv if a["source"]==name]
            r.pin(name,fleet.ENTERPRISE/item["file"],item["sha256"],"enterprise, only approved slices")
        r.pin("network",ROOT/road.POINT_MAP,rates.POINTS_HASH)
        r.pin("trip_archive",history.ARCHIVE/"manifest.json",history.ARCHIVE_HASH)
        b,idx,s,m=(read(v/x) for x in ("templates.json","row_index.json","orders.json","model.json"))
        ds=read(pub/"dataset.json")
        check(len(b)==len(idx)==1399 and len(s)==41334 and canonical(s)==ds["stream_sha256"],"stream parent")
        check([sum(x["day"]<i for x in s) for i in DESIGN["days"]]==[8680,17700,41334],"stream prefixes")
        check(set(a["id"] for a in b)==set(idx)=={x["base"] for x in s if x["day"]==0},"template identity")
        check(all(x["day"]==x["arrival_s"]//86400 for x in s) and
              all(x["arrival_s"]<=y["arrival_s"] for x,y in zip(s,s[1:])),"stream time")
        dump(r.out/"prior.json",dict(stream=ds,control=read(p/"summary.json")["cases"]))
        r.note("Reconcile revenue / additional isolation / lock occupancy")
        public,private=revenue.audit(b,idx)
        risk,summary=triage.classify(b,idx)
        check(sum(x["netFreightFen"] for x in b)==28274100 and
              sum(x["freightFen"] for x in b)==38561253,"freight anchor")
        check(len(risk)==len(private)==1399 and all(not x["hard"] or risk[x["id"]]["hold"] for x in b),
              "protected holds")
        dump(r.private/"fees.json",private,True)
        dump(r.private/"review.json",risk,True)
        dump(r.out/"revenue.json",public)
        dump(r.out/"triage.json",summary)
        dump(r.out/"direct.json",workload.diagnose(b,s,m["pools"]),True)
        r.note("Vehicle costs, physical comparability and 2025 registration diagnostics")
        dump(r.out/"rates.json",rates.build())
        dump(r.out/"history.json",history.build())
        r.note("F01-F11 checks complete, no simulation or price fitting")

if __name__=="__main__":
    run()
