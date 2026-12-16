"""Verify the revised print-head mount on the same 37 native chain traces."""
import argparse
from collections import Counter
from .batch import HERE, ROOT, Trial, dump, check, read
from . import clearance, precision, chain


def run(t, relay):
    _, d, _ = t.upstream(relay,["relay/"+f for f in ["chain_probe.json","native_traces.jsonl.gz","cases.json"]]+["support.json"])
    t.m.update(stage="replay fixed trajectories against both asset resolutions",geometry_version=clearance.GEOMETRY)
    out=clearance.recheck(t.private/"cap",d/"relay")
    check(out["case_count"]==37 and out["original_passed"]==35,"prior evidence")
    checks={}
    complete=set()
    failures=[]
    for i, case in enumerate(out["cases"],1):
        if case["status"]=="PASS":
            complete.add(i)
        for name,x in case["checks"].items():
            checks.setdefault(name,Counter())[x["status"]]+=1
        if case["before"]["status"]=="FAIL":
            w=case["checks"]["mount"]["metrics"]
            failures.append(dict(gauge=i,components=case["before"]["failures"],
                overlap_mm=w["original_peak_endpoint_overlap_mm"],old_segments=w["original_cap_collision_segments"],
                new_segments=w["revised_cap_collision_segments"],min_rail_height_mm=w["guide_rail_min_height_mm"]))
    b=read(d/"support.json")
    check(len(b)==133 and sum(q["steps"] for q in b)==253,"mass evidence coverage")
    ok={v["ticket"] for v in b}
    for v in b:
        if not (v["gauge"] in complete and v["full"]["status"]=="PASS" and v["min_partial_seat_mm"]>0):
            ok.discard(v["ticket"])
    dump(t.out/"summary.json",dict(version=clearance.GEOMETRY, fixed=out["geometry_change"],checks=checks,
        controls=failures,prior_pass=out["original_passed"],passed=out["passed"],mapped_tickets=len(ok),
        asset_sha256=out["teaching_assets_sha256"],full_trajectory_rerun=False,
        scope="same 37 chain traces, each a one-pallet 6.8 m teaching truck; static support separately remapped"))
    check(len(ok)==74 and out["passed"]==37 and all(item["new_segments"]==0 for item in failures),"new clearance gate")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("relay")
    args=cli.parse_args()
    with Trial("cap","cap "+args.relay,dict(parent=args.relay,geometry=clearance.GEOMETRY,
               motion="unchanged",fleet="single teaching vehicle per gauge"),
               [HERE/f for f in ("cap.py","chain.py","clearance.py","precision.py")]+
               [precision.TRACE,chain.DRIVER,ROOT/"tests/test_linyi_warehouse_clearance.py"]) as task:
        run(task,args.relay)
