"""Concise extracts from the sealed panels and trace-based reconciliation."""
from collections import Counter
from experiments.linyi_public_fifo.inputs import read, digest, require
from experiments.linyi_public_fifo.run import write
from experiments.linyi_transfer.policy import ARMS
from .reconcile import table, METHODS
from .decomposition import split


def _clean_report(report):
    out={}
    for field in ("pairs","interactions"):
        for name,scope in report[field].items():
            x=scope["all"]
            item=out[name]=dict(
                n=len(x["combinations"]),files=x["files"],both=scope["both"]["files"],
                trips=x["metrics"]["trips"]["total"],
                mean_s=x["metrics"]["mean_wait_s"]["file_mean"],
                longest_worse=x.get("longest_wait_increased",[]),
                trip_counts=x["trips_by_method"],gate=report["gates"][name],
                per_profile={k: [len(s["combinations"]),s["metrics"]["trips"]["total"],
                                 s["metrics"]["mean_wait_s"]["file_mean"]] for k,s in scope.items()})
            if field=="pairs":
                item.update(lost=report["service"][name]["lost_tickets"],
                            recovered=report["service"][name]["restored_tickets"],
                            mean_by_ticket_s=x["ticket_weighted_mean_wait_saved_s"],
                            moves=x["ticket_changes"], lost_batches=report["service"][name]["lost_complete"],
                            removed_causing_failure=x["leave_out_failures"])
    return out


def summarize(raw, run, n):
    dest=raw/f"bt{n}"
    checked=read(dest/"checked.json")
    main=run/f"bt{n}"
    require(checked["input_run"]==digest(run/"manifest.json"),"wrong derived table")
    rows=read(dest/"carriers.json")
    scores=read(main/"analysis"/"summary.json")
    diag=read(main/"differences.json")
    runtime=read(main/"summary.json")["timing"]
    require(set(rows)==set(scores["evaluated_combinations"])==set(diag),"coverage")
    aggregated={mode:_clean_report(scores[mode]) for mode in ("all","clean")}
    for k,item in aggregated["all"].items():
        if k in ("four","five"):
            continue
        item["differences"]=[f for f in rows if k in diag[f]["changed"]]
    all_rows=[x for x in rows.values() if all(m["full"] for m in x["methods"].values())]
    benchmarks={}
    for a in ARMS:
        group=[x["methods"][a] for x in rows.values()]
        common=[x["methods"][a] for x in all_rows]
        core=scores["all"]["service_by_method"][a]
        times=runtime.get(a,{}).get("active")
        speed=Counter()
        for row in rows.values():
            if a in row["shortcuts"]:
                speed.update(row["shortcuts"][a]["counts"])
        benchmarks[a]=dict(**core,common=len(common), common_trips=sum(x["trips"] for x in common) if common else None,
                           common_mean_s=sum(x["ticket_seconds"] for x in common)/(60*len(common)) if common else None,
                           lower_tight=sum(x["methods"][a]["full"] and x["methods"][a]["trips"]==x["lower"]
                                           for x in rows.values()),
                           all_trips=sum(x["trips"] for x in group),
                           **{k:sum(x[k] for x in group) for k in ("eligible","holds","early","examined","changes")},
                           active_times=times,shortcut=dict(speed))
        require(core["complete"]==sum(int(x["full"]) for x in group) and
                core["ontime"]+core["unsent"]==len(group)*60 and
                core["used_boxes"]+core["left_boxes"]==len(group)*400,"report totals")
    return dict(n=n,label="开发回归" if n==10 else "跨箱型",check=checked,source_files=len(rows)//2,
                all=aggregated["all"],clean=aggregated["clean"],methods=benchmarks),rows


def overview(raw, sources, dest):
    reports={}
    totals,details,fixed=[],[],[]
    for n,source in sources.items():
        reports[str(n)],rows=summarize(raw,source,n)
        t,d,c=split(n,rows,reports[str(n)])
        totals.extend(t)
        details.extend(d)
        fixed.extend(c)
    table(dest/"等待变化构成.csv",totals)
    if details:
        table(dest/"逐批等待变化构成.csv",details)
    if fixed:
        table(dest/"固定清单最早班次复核.csv",fixed)
    write(dest/"overview.json",reports)
    services,comparisons,filtering,gates=[],[],[],[]
    for n,r in reports.items():
        for a,m in r["methods"].items():
            count=m["shortcut"]
            if count:
                filtering.append({"箱型数":n,"组别":a,"尝试班次":count["offered"],"实际换货":count["actual_swaps"],
                                  "原换货验装次数":count["before"],"复核后需验装":count["after"],"可省":count["removed"],
                                  "完全排除班次":count.get("NO_PAIR",0),"只查原余货":count.get("NO_GAIN",0)})
            services.append({"箱型数":n,"用途":r["label"],"方法":a,"说明":METHODS[a],
                 "批次":m["combinations"],"发完批次":m["complete"],"按时票":m["ontime"],"未发票":m["unsent"],
                 "迟发票":m["late"],"发出箱":m["used_boxes"],"未发箱":m["left_boxes"],"所有车次含失败批":m["all_trips"],
                 "五方共同完整批":m["common"],"五方共同完整车次":m["common_trips"],
                 "五方共同完整票均等待秒":m["common_mean_s"],"完整且达到下界":m["lower_tight"],
                 "等货机会":m["eligible"],"先发":m["early"],"换货":m["changes"],"未定":m["unknown"],
                 "预算回退":m["budget_fallback"]})
        for mode in ("all","clean"):
            for p,d in r[mode].items():
                gate=d["gate"]
                comparisons.append({"箱型数":n,"范围":mode,"比较":p,"共同完整":d["n"],"来源数":d["files"],
                   "双段完整来源":d["both"],"少用车或交互":d["trips"],"货单等权少等秒或交互":d["mean_s"],
                   "逐票等权少等秒":d.get("mean_by_ticket_s"),"新增未发":d.get("lost"),"恢复按时":d.get("recovered"),
                   "最长变差批":",".join(d["longest_worse"]),"统计判据通过":gate["passed"],
                   "来源数够":gate["coverage_passed"],"留一通过":gate["leave_out_passed"],
                   "本档满足迁移数值条件":gate["transfer_conditions_met"]})
    for p in ("G1_E1","R_E1","E1_E2","G1_G2","G1_E2","four"):
        dev=reports["10"]["all"][p]["gate"]["passed"]
        row={"检验":p,"开发判据":dev}
        checks=[]
        for n in ("3","100"):
            if n in reports:
                gate=reports[n]["all"][p]["gate"]
                checks.append(gate["transfer_conditions_met"])
                row[n+"型判据"]=gate["passed"]
                row[n+"型双段完整来源"]=gate["both_files"]
                row[n+"型留一稳健"]=gate["leave_out_passed"]
                row[n+"型满足覆盖与效果"]=checks[-1]
        row["两档均复现数值门槛"]=len(checks)==2 and dev and all(checks)
        gates.append(row)
    table(dest/"五组履约与车次.csv",services)
    table(dest/"成对比较与交互.csv",comparisons)
    if filtering:
        table(dest/"换货计算复核.csv",filtering)
    table(dest/"复现条件核查.csv",gates)
    return reports
