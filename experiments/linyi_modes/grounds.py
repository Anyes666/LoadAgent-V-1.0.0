"""Reconcile raw and sealed departure records. The restricted mirror contains no source keys."""
from collections import Counter
from experiments.linyi_calibration import history, rates
from experiments.linyi_continuous import fleet
from experiments.linyi_warehouse import road
from . import linked
from .archive import Run, read, dump, check, ROOT

def classify(row, vehicles):
    size = int(row["length_mm"]) if row["length_mm"] != "unknown" else "unknown"
    limit = vehicles.get(size)
    issues = []
    for k, issue in (("stop", "destination"), ("fee_fen","price"),
                     ("margin_fen","gross_profit"), ("运费","sales")):
        if row[k] is None:
            issues.append(issue)
    if size == "unknown":
        issues.append("missing_length")
    elif limit is None:
        issues.append("no_exact_model")
    else:
        if row["kg"]*1000 > limit["payload_g"]:
            issues.append("mass")
        if row["m3"]*10**9 > limit["limit_mm3"]:
            issues.append("cube")
    return issues

def clean(r, clock, n, vehicles):
    def integer(x):
        check(x == int(x), "rounding is not allowed")
        return int(x)
    return dict(ref=f"H{n:02}", stop=r["stop"],
        mm=int(r["length_mm"]) if r["length_mm"] != "unknown" else None, contract=r["contract"],
        day=clock.date().isoformat(), second=clock.hour*3600+clock.minute*60+clock.second,
        pieces=integer(r["pieces"]), tickets=integer(r["tickets"]),
        grams=integer(1000*r["kg"]), mm3=integer(10**9*r["m3"]),
        fee=r["fee_fen"], margin=r["margin_fen"], gross=r["总运费"], net=r["运费"],
        issues=classify(r,vehicles), saleable_verified=None, base_position=None)

def run():
    deps=["grounds.py","linked.py",ROOT/"experiments/linyi_v21/inputs.py",
          *(ROOT/"experiments/linyi_cargo_evidence"/(f+".py") for f in ("trip_scope","linked_timing"))]
    with Run("grounds","grounds",deps,cutoff=fleet.CUTOFF.isoformat(),time_basis="Asia/Shanghai") as r:
        r.note("Verify historic join and residual registration. No new identities.")
        _,_,pins=history._archive()
        _,books,_=history._inputs(pins)
        r.pin("historic",history.ARCHIVE/"manifest.json",history.ARCHIVE_HASH)
        for code in (*history.timing.WAYBILL_SOURCES,"F08"):
            r.pin(code,books[code],pins["linked_"+code],"historical lineage")
        cross=linked.build()
        dump(r.out/"link.json",cross)
        frozen=read(r.frozen("经营证据/来源/rates.json"))
        catalog=read(r.frozen("统一实验数据集/CONT_vehicles.json"))
        vehicles={t["mm"][0]:t for t in catalog["templates"] if t["source"]=="CONTRACT"}
        inv=read(r.pin("catalog",fleet.INVENTORY,fleet.INVENTORY_HASH))
        mapping=road._point_map(r.pin, {"stop_mapping":rates.POINTS_HASH})
        seen,rows,clock=set(),[],[]
        for key in ("F09","F10"):
            spec=next(t for t in inv if t["source"]==key)
            path=(fleet.ENTERPRISE/spec["file"]).resolve()
            check(path.is_relative_to(fleet.ENTERPRISE.resolve()),"unsafe path")
            r.pin(key,path,spec["sha256"],"prior calendar, frozen cutoff")
            group,counts=rates._read(spec,seen,mapping)
            check(counts==frozen["sources"][key],"prior sources drift")
            rows.extend(group)
            # Exactly the same iterator, including unpriced tasks. Do not export raw dates beyond the cutoff.
            times=[]
            for it in fleet._records(spec,("发车时间",)):
                if fleet._blank(it["发车时间"]):
                    continue
                tm=road._registration_clock(it["发车时间"])
                if tm<fleet.CUTOFF:
                    times.append(tm)
            check(len(group)==len(times) and all(a["day"]==t.date() for a,t in zip(group,times)),"clock join")
            clock.extend(times)
        tasks=Counter(a["task"] for a in rows if a["task"] is not None)
        cohort=[(row,tm) for row,tm in zip(rows,clock,strict=True) if tasks[row["task"]]==1]
        check(len(cohort)==frozen["tasks"]["single_batches"]==14
              and rates._sample([a for a,t in cohort])==frozen["rates"]["single"],"cohort drift")
        anchors=[clean(a,t,i+1,vehicles) for i,(a,t) in enumerate(cohort)]
        good=[a for a in anchors if not a["issues"]]
        check(len(good)==2 and all(h["mm"]==13000 for h in good),"review model support")
        dump(r.private/"anchors.json",anchors)
        summary=dict(prior=len(rows),single=len(anchors),by_issue=dict(Counter(i for a in anchors for i in a["issues"])),
            matched=sum(a["stop"] is not None for a in anchors),
            exact_and_matched=sum(a["stop"] is not None and a["mm"] in vehicles for a in anchors),
            eligible=len(good),days=len({a["day"] for a in anchors}),
            at_goal_both=sum(min(a["margin"],a["net"]-a["fee"])>=300000 for a in good),
            actual_contracts=None,same_origin=None,observed_extra_customers=None,
            registered_spare_volume=None,roadworthiness=None)
        dump(r.out/"evidence.json",summary)
        r.note("Pre-cutoff %d, single %d, exact capacity screens %d"%(len(rows),len(cohort),len(good)))
if __name__=="__main__":
    run()
