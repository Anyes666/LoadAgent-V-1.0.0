"""Archive-only substantiation. Derived files do not increase the number of source observations."""
from collections import Counter,defaultdict
from datetime import datetime,timedelta
from statistics import median

import openpyxl
import pyarrow.parquet as pq

from .inputs import PRIVATE, CONTRACT, digest, lines, unique, check
from .study import measures

ARCHIVE={
    "cargo_events":("企业入库数据与规则_v2_20260921/data/facts/cargo_events.parquet",
                    "1a725f13243b80b98fbb1ab1a318d4967c97fd36095402372649dfddde95d341"),
    "older_geometry":("企业训练数据集_v1/data/geometry/order_equivalent_geometry.parquet",
                      "e2a4183ceb2ede915beee7a87c4f8bc50150676d37ea2d73d58e307a1e774b7e")
}
TIME_FIELDS = ["warehouse_at","arrival_at","loaded_at","assigned_at","handling_unit_count",
               "historical_trip_ref","dispatch_batch_ref","origin_dispatch_batch_ref"]


def present(value):
    return value is not None and (not isinstance(value,str) or bool(value.strip()))


def archive_check(inputs,pinned):
    for key,(name,expected) in ARCHIVE.items():
        src=PRIVATE/name
        check(src.resolve().is_relative_to(PRIVATE.resolve()) and digest(src)==expected, "historical archive drift")
        pinned[key]=(src,expected)
    cols=["source_row","source_sheet","order_id","item_quantity","order_weight_kg_raw","order_outer_volume_m3_raw"]
    entries=pq.read_table(pinned["cargo_events"][0],columns=cols+TIME_FIELDS,
                         filters=[("source_sha256","=",pinned["F11"][1])]).to_pylist()
    orders=unique(entries,"source_row")
    ids=unique(entries,"order_id")
    check(len(entries)==3210,"source archive coverage")
    gcols=["order_id","geometry_status","is_measured_geometry","physical_execution_allowed","real_handling_unit_count",
           "source_order_weight_kg","source_order_outer_volume_m3","item_quantity"]
    geometry=unique((r for r in pq.read_table(pinned["older_geometry"][0],columns=gcols).to_pylist()
                    if r["order_id"] in ids),"order_id")
    check(geometry.keys()==ids.keys(), "prior geometry coverage")
    selected,detail=[],{}
    for k,ref in inputs["refs"].items():
        item=orders[ref["row"]]
        check(item["source_sheet"]==ref["sheet"], "sheet mismatch")
        selected.append(item)
        old=geometry[item["order_id"]]
        t=inputs["shapes"]["base"][k]
        for hist,w,v in ((item,"order_weight_kg_raw","order_outer_volume_m3_raw"),
                         (old,"source_order_weight_kg","source_order_outer_volume_m3")):
            check(hist["item_quantity"]==t["pieces"] and
                  abs(hist[w]*1000-t["weight_g"])<.01 and abs(hist[v]*10**9-t["declared_mm3"])<.01,
                  "archived measurements differ from declarations")
        detail[inputs["alias"][k]]=dict(archived_identity=True, archived_geometry=old["geometry_status"],
                                       observed_geometry=old["is_measured_geometry"])
    def coverage(sample):
        g=[geometry[item["order_id"]] for item in sample]
        return dict(tickets=len(sample),nonnull={k:sum(present(r[k]) for r in sample) for k in TIME_FIELDS},
                    geometry=dict(Counter(r["geometry_status"] for r in g)),
                    real_units=sum(present(r["real_handling_unit_count"]) for r in g),
                    measured=sum(r["is_measured_geometry"] is True for r in g),
                    simulated=sum(r["is_measured_geometry"] is False for r in g),
                    released=sum(r["physical_execution_allowed"] is True for r in g))
    full,cohort=coverage(entries),coverage(selected)
    check(not any(cohort["nonnull"].values()) and cohort["real_units"]==cohort["measured"]==cohort["released"]==0
          and cohort["simulated"]==len(selected), "new information found in archived fields")
    return dict(all_f11=full,matched=cohort),detail


def elapsed(rows,left,right):
    values=[(datetime.fromisoformat(str(r[right]))-datetime.fromisoformat(str(r[left]))).total_seconds()
            for r in rows if present(r[left]) and present(r[right])]
    return dict(n=len(values),min_s=min(values),median_s=median(values),max_s=max(values),
                zero=sum(x==0 for x in values),negative=sum(x<0 for x in values))


def trip_diagnostics(pinned):
    batches=[]
    for name in ("F09","F10"):
        book=openpyxl.load_workbook(pinned[name][0],data_only=True,read_only=True)
        try:
            sheet=book.worksheets[0]
            raw=sheet.values
            heads=next(raw)
            use=["发车批次","创建时间","发车时间","到达时间","卸车完成时间","配载时长","卸车时长","实际在途时长"]
            idx={k:heads.index(k) for k in use}
            for row in raw:
                if present(row[idx["发车批次"]]):
                    batches.append({k:row[i] for k,i in idx.items()})
        finally:
            book.close()
    check(len(unique(batches,"发车批次"))==95,"vehicle archive count")
    paired=[r for r in batches if present(r["创建时间"]) and present(r["发车时间"])
            and type(r["配载时长"]) in (float,int)]
    err=[abs((datetime.fromisoformat(str(r["发车时间"]))-datetime.fromisoformat(
                    str(r["创建时间"]))).total_seconds()-3600*r["配载时长"]) for r in paired]
    # 0.01 h precision gives a maximum half-unit rounding difference of 18 seconds.
    listing=openpyxl.load_workbook(pinned["F12"][0],data_only=True,read_only=True)
    try:
        raw=listing.worksheets[0].iter_rows(min_row=6,values_only=True)
        header=next(raw)
        pairs=[(header.index("装车"+c),header.index("运单"+c)) for c in ("件数","重量(KG)","体积")]
        waybill=header.index("运单号")
        records=[row for row in raw if type(row[0])==int and present(row[waybill])]
        same=sum(all(present(row[a]) and row[a]==row[b] for a,b in pairs) for row in records)
        check(len({r[waybill] for r in records})==len(records)==18, "F12 lines")
    finally:
        listing.close()
    return dict(trips=len(batches),created_to_gate=elapsed(batches,"创建时间","发车时间"),
                gate_to_arrival=elapsed(batches,"发车时间","到达时间"),
                arrival_to_unload=elapsed(batches,"到达时间","卸车完成时间"),
                paired_duration=len(paired),matches_18s=sum(e<=18.00001 for e in err),max_diff_s=round(max(err),4),
                paired_median_h=median(r["配载时长"] for r in paired),
                unload_duration_values=sum(present(r["卸车时长"]) for r in batches),
                road_duration_values=sum(present(r["实际在途时长"]) for r in batches),
                listing_rows=len(records),listing_same_quantity_weight_volume=same)


def clock_diagnostics(inputs,pinned,rows):
    by_code=unique(rows,"ticket")
    samples=defaultdict(dict)
    for r in lines(pinned["clock_2026"][0]):
        key=r["id"]
        name=inputs["alias"][key]
        stamp=datetime.fromisoformat(r["scan_estimate"])
        check(name not in samples[r["seed"]] and (stamp-datetime.fromisoformat(by_code[name]["opened"])).total_seconds()
              ==r["lag_seconds"]>=0 and stamp.date().isoformat()==CONTRACT["date"],"clock data drift")
        samples[r["seed"]][name]=r["scan_estimate"]
    check(sorted(samples)==[101,202,303] and all(set(v)==set(by_code) for v in samples.values()),"clock coverage")
    out={}
    for rec in rows:
        ticket=rec["ticket"]
        rec["estimated_times"]=[samples[s][ticket] for s in sorted(samples)]
        check(rec["estimated_times"][0]==rec["scan_estimate"],"clock seed 101")
        rec["estimated_in_shift"]=[8<=datetime.fromisoformat(t).hour<16 for t in rec["estimated_times"]]
        check(rec["estimated_in_shift"][0]==rec["within_reference_hours"],"window reference")
    for j,seed in enumerate(sorted(samples)):
        selected=[r for r in rows if r["estimated_in_shift"][j]]
        pack=[r for r in selected if r["work_pack"]]
        nominal=[r for r in selected if r["narrow"] and r["check"]["nominal_pack"]]
        out[str(seed)]=dict(assigned=len(selected),paired=len(pack),nominal=len(nominal),
                            paired_units=sum(r["check"]["unit_count"] for r in pack),
                            nominal_units=sum(r["check"]["unit_count"] for r in nominal),
                            points=len({r["stop"] for r in pack}), demo=sum(r["check"]["point8"] for r in pack),
                            demo_units=sum(r["check"]["unit_count"] for r in pack if r["check"]["point8"]))
    return dict(per_seed=out,changing=sum(len(set(r["estimated_in_shift"]))>1 for r in rows),
                changing_paired=sum(len(set(r["estimated_in_shift"]))>1 for r in rows if r["work_pack"]),
                observed_scans=0, source="three development estimates on the same cohort")


def attach_records(rows,old,hist):
    check(set(old)==set(hist)=={r["ticket"] for r in rows},"file evidence linkage")
    for r in rows:
        code=r["ticket"]
        r["archive"]=old[code]
        r["history"]=hist[code]
        r["evidence_status"]="OBSERVED_BILL_ONLY"
    groups={}
    for k,subset in (("all",rows),("ordinary",[r for r in rows if r["narrow"]]),
                     ("nominal",[r for r in rows if r["narrow"] and r["check"]["nominal_pack"]]),
                     ("paired",[r for r in rows if r["work_pack"]]),("audit",[r for r in rows if r["priority"]])):
        groups[k]=dict(Counter(r["history"]["status"] for r in subset))
    return groups
