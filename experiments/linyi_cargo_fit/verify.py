"""Independent readback of external records. No mutation or exception-based dropping."""
from collections import Counter,defaultdict
import hashlib
from .inputs import CONTRACT,PROFILES,check,lines,unique,read
from .study import measures, UNOBSERVED
from .physics import OLD_STOPS


def audit_index(refs):
    # Reject a swapped link even if both source keys still exist and all set sizes match.
    ordered = sorted(refs.values(), key=lambda r:r["source_key"])
    for i, r in enumerate(ordered,1):
        raw_key=f"{r['sha256']}|{r['sheet']}|{r['row']}"
        check(r["source_key"]==hashlib.sha256(raw_key.encode()).hexdigest()[:20] and
              r["ticket"]==f"C{i:04d}" and refs[r["ticket"]]==r,"row linkage or ticket permutation")


def audit(path, public):
    tickets = unique(lines(path/"tickets.jsonl"),"ticket")
    refs = unique(lines(path/"row_index.jsonl"),"ticket")
    units = defaultdict(list)
    scenarios = defaultdict(dict)
    for row in lines(path/"pallets.jsonl"):
        units[row["ticket"]].append(row)
    for row in lines(path/"profiles.jsonl"):
        check(row["profile"] not in scenarios[row["ticket"]],"duplicate profile")
        scenarios[row["ticket"]][row["profile"]]=row
    check(len(tickets)==CONTRACT["sample"] and tickets.keys()==refs.keys()==scenarios.keys()
          and set(units)<=set(tickets), "key mismatch")
    check(len({(r["sha256"],r["sheet"],r["row"]) for r in refs.values()})==len(refs)
          and all(r["sha256"]==CONTRACT["sha256"]["F11"] and r["waybill_unique"] for r in refs.values()),"row uniqueness")
    check(len({r["source_key"] for r in refs.values()})==len(tickets),"source uniqueness")
    audit_index(refs)
    sums=Counter()
    n_old=0
    for key,r in tickets.items():
        b=r["check"]
        us=units[key]
        check(set(scenarios[key])==set(PROFILES) and all(v==scenarios[key]["base"][k] for k,v in b.items()),
              "profile readback")
        check(not r["release"] and r["planned_vehicle"] is None and r["ticket_one_vehicle"] and r["evidence_limit"]
              and set(r["actual"])==set(UNOBSERVED) and all(v is None for v in r["actual"].values()),
              "false real-world attributes")
        check(r["archive"]["archived_identity"] and r["archive"]["observed_geometry"] is False and
              r["evidence_status"]=="OBSERVED_BILL_ONLY" and len(r["estimated_times"])==3,"file evidence")
        history=r["history"]
        enough=history["usable_reference_waybills"]>=20
        check(enough==(history["status"] in ("IN_RANGE_BOTH","OUTSIDE_EITHER")) and
              enough==(history["weight_kg_per_piece_p05_p95"] is not None)
              and enough==(history["volume_m3_per_piece_p05_p95"] is not None),"historical coverage")
        d,w,h=b["mm"]
        n=r["pieces"]
        mx=-(-r["weight_g"]//n)
        old=(r["basis"]=="generic_list" and not b["review_rounding"] and n<=(1200//d)*(1000//w)
             and r["weight_g"]<=723000 and h<=1400 and mx<=50000 and r["stop"] in OLD_STOPS)
        check(old==r["historic_screen"],"old classification")
        n_old+=old
        check(bool(us)==b["built"] and (len(us) or None)==b["unit_count"],"unit count")
        check(b["built"]==(d<=1200 and w<=1000 and h<=1400 and mx<=723000),"unit feasibility")
        check(b["film_ok"]==(203<=h<=905) and b["mass_ok"]==(r["weight_g"]<=n*50000)
              and b["face_ok"]==(d>=203 and w>=185 and h>=90),"independent gate")
        check(b["nominal_pack"]==(bool(us) and len(us)<=7 and b["truck_ok"] and b["support_ok"] and
                                 b["mass_ok"] and b["face_ok"] and b["film_ok"]),"mechanical gate")
        if us:
            equal_x=(w%2 == 0 or (1000//w)%2 == 1)
            equal_y=(d%2 == 0 or (1200//d)%2 == 1)
            check(b["index_ok"]==(equal_x and equal_y) and b["label_ok"]==(d%2==0), "coordinate parity")
        check(b["strict_pack"]==(b["nominal_pack"] and d%2==0 and
                                 (w%2==0 or (1000//w)%2==1)),"combined parity")
        for raw,uk,rest in (("weight_g","net_g","unbuilt_weight_g"),("declared_mm3","declared_mm3","unbuilt_mm3"),
                            ("pieces","pieces","unbuilt_pieces")):
            check(r[raw]==sum(u[uk] for u in us)+b[rest] and b[rest]==(0 if us else r[raw]),"ticket balances")
            sums[raw]+=r[raw]
        next_piece=1
        net=[m["grams"] for m in r["mass_groups"] for _ in range(m["count"])]
        check(sum(net)==r["weight_g"] and len(net)==n,"mass grouping")
        for j,u in enumerate(us,1):
            check(u["same_vehicle_group"]==key and not u["execution_permission"]
                  and u["unit"]==j and u["first"]==next_piece and u["last"]==u["first"]+u["pieces"]-1,
                  "ticket order broken")
            check(u["gross_g"]==u["net_g"]+27000<=750000 and u["gross_height_mm"]==h+150<=1550
                  and u["seat_mm2"]==1_200_000 and u["outer_mm3"]==1_200_000*(150+h),"pallet readback")
            check(u["pieces"]<=(1200//d)*(1000//w) and u["piece_box_mm3"]==u["pieces"]*d*w*h
                  and u["net_g"]==sum(net[next_piece-1:u["last"]]),"unit geometry or grams")
            next_piece=u["last"]+1
            if j<len(us):
                check(u["pieces"]==(1200//d)*(1000//w) or u["gross_g"]+net[next_piece-1]>750000,
                      "unexplained partial pallet")
        check(not us or next_piece==n+1,"incomplete coverage")
        check((r["work_pack"] is not None)==(r["route"]=="CONDITIONAL")
              and (r["work_ready"] is not None)==(r["narrow"] and b["hypothetical_ready"]), "unsupported workload")
        for name,fixed,rate in (("work_pack",167,17),("work_ready",34,2)):
            val=r[name]
            if val is not None:
                check(val["fixed_total_s"]==fixed*len(us)+rate*n==sum(val["fixed_s"].values()) and
                      val["elapsed_s"] is val["waiting_s"] is None and not val["execution_permission"],"false elapsed time")
    report=read(public/"summary.json")
    grid=defaultdict(dict)
    for g in lines(path/"shape_grid.jsonl"):
        ticket=g["ticket"]
        ratio=(g["depth_pct"],g["width_pct"])
        check(tickets[ticket]["narrow"] and ratio not in grid[ticket] and
              g["nominal"]==(not g["nominal_issues"]),"duplicate or inconsistent grid cell")
        grid[ticket][ratio]=g["nominal"]
    check(set(grid)=={k for k,r in tickets.items() if r["narrow"]},"incomplete grid")
    for cell in report["sensitivity"]["grid"]:
        ratio=(cell["depth_pct"],cell["width_pct"])
        check(sum(series[ratio] for series in grid.values())==cell["nominal"]["tickets"],"grid count")
    check(all(len(v)==9 and v[100,100]==tickets[t]["check"]["nominal_pack"] for t,v in grid.items()),
          "shape grid baseline status")
    sample=list(lines(path/"verification.jsonl"))
    check({r["ticket"] for r in sample}=={k for k,r in tickets.items() if r["priority"]} and
          len(sample)==report["cells"]["VERIFY"]["tickets"] and
          {r["lane"] for r in sample}==set(report["lanes"]) and
          {r["route"] for r in sample}=={r["route"] for r in tickets.values()}, "sample coverage")
    check(n_old==38 and measures(list(tickets.values()))==report["totals"]==
          {"tickets":1399,"pieces":21450,"grams":741422000,"declared_mm3":1986890000000}, "readback denominator")
    return dict(status="PASS",tickets=len(tickets),reference_rows=len(refs),profile_checks=len(tickets)*len(PROFILES),
                pallet_checks=sum(len(a) for a in units.values()), shape_variants=9*len(grid), balances=dict(sums),legacy_matches=n_old,
                masked_actual_checks=len(tickets)*len(UNOBSERVED),file_cases=len(sample),physical_release=False)
