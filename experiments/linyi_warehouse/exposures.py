"""Second readback of the six frozen schedules: time, consumption and straight access."""
from .batch import Trial, HERE, ROOT, dump, read, check, digest
from . import diagnostics as di, sweep

def run(t,runs):
    _,d,m=t.upstream(runs["whole"])
    _,p,pm=t.upstream(runs["prepared"],["payload.json","roads.json","config.json"])
    public,r,verify=t.upstream(runs["verified"],["verification.json","accounting.json","summary.json"])
    former,x,control=t.upstream(runs["initialVerify"],["verification.json","accounting.json","summary.json"])
    check(m["parent_run"]==pm["run_id"] and read(public/"summary.json")["source"]==m["run_id"],"run identity")
    check(all(verify["outputs"][k]==control["outputs"][k] for k in
         ["summary.json","verification.json","resources.json"]) and verify["private_hashes"]==control["private_hashes"],
         "changes to results under stricter accounting checks")
    native=m["native"]+"/result.json"
    results=read(t.pin("native_result",d/native,m["private_hashes"][native]))
    payload,roads,books=read(p/"payload.json"),read(p/"roads.json"),read(r/"accounting.json")
    prices=read(public.parent/runs["prepared"]/"config.json")["costs"]
    report=read(public/"verification.json")
    comparison=read(public/"summary.json")["pairs"]
    changes=di.pairing(books,[v["id"] for v in payload["tickets"]])
    for k in ("BOX_BASE","LEGACY_BOX","BASE_ONE"):
        check(changes[k]["deltaMedianS"]==comparison[k]["dwellDeltaS"]["p50"] and
            changes[k]["toLate"]-changes[k]["toTimely"]==comparison[k]["commonLateRight"]-comparison[k]["commonLateLeft"],
            "paired timing totals")
    gaps,individual,totals={},{},{}
    for tag,row in results.items():
        t.m["stage"]="post hoc access "+tag
        check(report["scenarios"][tag]["status"]=="PASS","invalid run")
        public_gap,positions=sweep.audit(payload,row)
        check(public_gap["status"]=="PASS" and public_gap["units"]==books[tag]["summary"]["handledUnits"],
              "straight insertion or unloading failed")
        gaps[tag]=public_gap
        t.m["stage"]="pointwise delay partition "+tag
        delays,details=di.factor_exposure(payload,row,books[tag])
        loads=di.physical_basis(payload,row,books[tag],prices,roads)
        totals[tag]=dict(times=delays,consumption=loads,held=di.held_breakdown(payload,row))
        individual[tag]=dict(waits=details,access=positions["positions"])
    dump(t.out/"access.json",gaps)
    dump(t.out/"exposure.json",dict(native=m["run_id"],check=runs["verified"],accountingIdentical=True,
         paired=changes,scenarios=totals,optimization=False))
    dump(t.private/"position_terms.json",individual,True)
    t.m.update(native_parent=m["run_id"],validation=verify["run_id"])
    print("Reconciled",len(results),"scenarios,",sum(v["units"] for v in gaps.values()),"loads")
    print("BASE",gaps["BASE"]["minimumMm"],totals["BASE"]["times"]["firstPastDeadline"])

if __name__=="__main__":
    refs=read(HERE/"selection.json")
    files=[HERE/f for f in ("selection.json","exposures.py","sweep.py","accounting.py","diagnostics.py")]
    files+=[ROOT/"tests"/("test_linyi_warehouse_"+s+".py") for s in ("diagnostics","accounting","sweep")]
    with Trial("exposure","exposures",dict(runs=refs,fleet="9.6米",probes=sweep.PROBES),files) as t:
        run(t,refs)
