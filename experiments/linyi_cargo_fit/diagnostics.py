"""Pre-release diagnostics. Synthetic count probes and static calendar comparisons only."""
from __future__ import annotations
from collections import Counter, defaultdict
from datetime import datetime

from experiments.linyi_automation import physics_review, line_review
from .inputs import read,check
from .reference import services,rotary,Tracks
from .study import measures


def small_check(folder, original):
    test=read(folder/"small_fixture.json")
    ledger=read(folder/"small_trace.json")
    check(test["source"]=="SMALL_LOAD_SYNTHETIC_PROBE" and ledger["id"]=="SHORT_LOT_TEST"
          and not ledger["release"] and all(test[k]==original[k] for k in ("geom","rules","trips","sec","speed")),
          "synthetic test scope")
    variants=[u for u,v in zip(test["lots"],original["lots"]) if u!=v]
    check(len(variants)==12 and not any(u["full"] for u in variants),"short lot design")
    pairs={(tuple(u["article"]),u["pieces"]) for u in variants}
    check(pairs=={(tuple(u["article"]),n) for u in original["lots"] for n in (1,2,3)},"test coverage")
    for order in test["orders"]:
        group=[r for r in test["lots"] if r["order"]==order["id"]]
        check(sum(r["pieces"] for r in group)==order["pieces"] and sum(r["net"] for r in group)==order["net"],
              "test ticket totals")
    times=defaultdict(dict)
    for actor,task,begin,end,*_,ref in ledger["ops"]:
        owner=ref if task in ("POSITION","PRESENT","LOAD") else actor
        times[owner][task]=end-begin
    probes=[]
    for u in variants:
        v=times[u["id"]]
        model=services(u["pieces"])
        check(all(v[k]==seconds for k,seconds in model.items()) and v["LOAD"]>0 and v["TRANSFER"]>0,
              "test lot service or handoff failed")
        probes.append(dict(size=u["article"],n=u["pieces"],unit=u["id"],assemble_s=v["ASSEMBLE"],dws_s=v["DWS"],
                           fixed_s=sum(model.values()),load_s=v["LOAD"]))
    check(len(ledger["tickets"])==40 and all(t[-1]=="HANDED" for t in ledger["tickets"]),"synthetic incomplete")
    tracks=Tracks(ledger["legs"])
    models={k:rotary._parts(v,k) for k,v in rotary.templates(test,False).items()}
    return dict(probes=probes,ops=len(ledger["ops"]),handed=len(ledger["tickets"]),scope="synthetic teaching boxes only",
                physics=physics_review.review(test,ledger), conveyor=line_review.review(test,ledger),
                grip=rotary.grip_boxes(test,ledger,tracks,models,[]),
                label=rotary.label_contact(test,ledger,tracks,models), actual_release=False)


def compare_centers(scene, rows, units):
    targets = {r["ticket"]:r["check"] for r in rows}
    positions, errors = 0,0
    for u in units:
        c=targets[u["ticket"]]
        lot={"article":c["mm"],"pieces":u["pieces"]}
        for j in range(lot["pieces"]):
            for source in (True,False):
                native=physics_review.carton_position(scene["geom"],lot,j,source)
                ideal=line_review._center(scene["geom"],lot,j,source)
                diff=tuple(a-b for a,b in zip(native,ideal))
                check(diff==(c["center_x_mm"],c["center_y_mm"],0) and
                      c["index_ok"]==(native==ideal),"source or target coordinate mismatch")
                positions+=1
                errors+=native!=ideal
    return dict(positions=positions,nonmatching_positions=errors,
                comparison="physics_review.carton_position versus line_review._center for both ends")


def overlays(scene, reference, rows, units):
    epoch=datetime.fromisoformat(scene["epoch"])
    start=(epoch.hour*60+epoch.minute)*60+epoch.second
    end=start+reference["single_shift_s"]
    check((start,end)==(28800,57600),"shift clock")
    points={t["stop"] for t in scene["trips"]}
    checks={}
    for r in rows:
        stamp=datetime.fromisoformat(r["scan_estimate"])
        tod=(stamp.hour*60+stamp.minute)*60+stamp.second
        r["within_reference_hours"]=(start<=tod<end)
        check((r["stop"] in points)==r["check"]["point8"],"stop discrepancy")
    pack=[r for r in rows if r["work_pack"]]
    ready=[r for r in rows if r["work_ready"]]
    chosen={r["ticket"] for r in pack}
    lots=[u for u in units if u["ticket"] in chosen]
    for name, test in (("day_all",lambda r:True),("day_8",lambda r:r["check"]["point8"]),
                       ("hours_all",lambda r:r["within_reference_hours"]),
                       ("hours_8",lambda r:r["within_reference_hours"] and r["check"]["point8"])):
        sel=[r for r in pack if test(r)]
        grouped=Counter()
        for r in sel:
            grouped[r["stop"]]+=r["check"]["unit_count"]
        total=sum(grouped.values())
        checks[name]=dict(**measures(sel),pallets=total,points=len(grouped),by_stop=dict(sorted(grouped.items())),
                          over_7_points=sum(v>7 for v in grouped.values()),
                          excess_if_single_shift=max(0,total-reference["stock"]),
                          workload_s=sum(r["work_pack"]["fixed_total_s"] for r in sel))
    pack_control=[u for u in scene["lots"] if not u["full"]]
    low=min(u["pieces"] for u in pack_control)
    high=max(u["pieces"] for u in pack_control)
    common=[r for r in pack if r["work_ready"]]
    check(len(common)==len(pack) and len(lots)==checks["day_all"]["pallets"], "paired service cohort")
    paired={k:{t:sum(r[k][t] for r in common) for t in ("pallets","fixed_total_s","ref_min_s","ref_max_s")}
            for k in ("work_pack","work_ready")}
    diagnostic = dict(shift_hours=[8,16],time_mode="clock-v1 seed 101, time of day only",
      clock_matches=sum(r["within_reference_hours"] for r in rows), overlays=checks,
      offered_supply=reference["stock"], issue_group=scene["sec"]["emptyLot"],
      matched_methods=paired,ready_tickets=len(ready),paired_tickets=len(common), count_reference=[low,high],
      piece_histogram=dict(Counter(u["pieces"] for u in lots)),
      lots_below_reference=sum(u["pieces"]<low for u in lots),lots_above_reference=sum(u["pieces"]>high for u in lots),
      single_layer_shapes=len({tuple(u["article_mm"]) for u in lots}),
      teaching_shape_matches=sum(u["article_mm"] in [v["article"] for v in pack_control] for u in lots),
      multi_tickets=sum(r["check"]["unit_count"]>1 for r in pack),
      narrow_precision=dict(Counter(str(r["check"]["label_error_mm"]) for r in rows if r["route"]=="PRECISION")),
      center_checks=compare_centers(scene,rows,units),
      nominal_coordinate_distribution=dict(Counter(
          ("label_" if not r["check"]["label_ok"] else "ok_")+
          ("index" if not r["check"]["index_ok"] else "ok")
          for r in rows if r["narrow"] and r["check"]["nominal_pack"])),
      old_point_x_one=Counter(("8" if r["check"]["point8"] else "extra")+
          ("_one" if r["check"]["unit_count"]==1 else "_multi") for r in pack),
      nominal_changed_but_vehicle_any_stable=sum(r["changes"]["nominal"] and not r["changes"]["raw_any"] for r in rows))
    return diagnostic
