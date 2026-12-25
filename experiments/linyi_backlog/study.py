"""Pair the time, fleet and dispatch comparisons while preserving the original failed runs."""
from experiments.linyi_single_lane.source import check, table
from experiments.linyi_single_lane.analysis import sheet,save
from experiments.linyi_handling_units.model import HandlingReplay
from .calendar import byday, fixed, optimistic, paired, replay, validate
from .bounds import fifo_conflict, fixed_constraints, horizon, lower
from .history import join, floor_audit, special, clock


def line(case, name, desc, change):
    result = dict(装载情景=case,调度对照=name,按时=desc["timely"],迟发=desc["late"],未发=desc["held"],
                  迟转准=change["late_timely"],准转迟=change["timely_late"],总车次=desc["trips"],
                  短车次=desc["short"],长车次=desc["long"],补入票数=desc["added"],
                  第27日末尚未离场=desc["held_or_not_exited_end"],末张截止前已离场车次=desc["by_due_trips"],
                  最后一趟离场=clock(desc["last_exit"]),最长货龄小时=round(desc["max_age"]/3600,3),
                  等待票小时=round(desc["wait_s"]/3600,3),票均等待小时=round(desc["wait_s"]/3600/desc["exited"],3),
                  货等车预算元=desc["charges"]["freight_wait"]/100,整车预算元=desc["charges"]["transport"]/100,
                  车等台预算元=desc["charges"]["vehicle_wait"]/100,作业预算元=desc["charges"]["work"]/100)
    return result


def examine(case, parent, s, cfg, private, csv_rows, daily):
    rows = parent["goods"]
    engine = HandlingReplay(rows,s)
    check([r["i"] for r in rows]==list(range(662)) and all(
        r["blocks"]==engine.why.get(r["i"],[]) for r in rows), "case identity")
    selected = [q for q in rows if not q["blocks"]]
    solo = {q["i"]:sum(1<<m for m in (0,1) if engine.test((q["i"],),m)[0]) for q in selected}
    check(all(solo.values()),"unassigned type")
    ref = parent["trace"]
    cases,ledgers = {},{}
    def log(name,record):
        score,ledger = validate(rows,record,engine.why,solo)
        if name in ("H4","fixed4"):
            check(record["trips"]==ref["trips"] and record["unresolved"]==ref["unresolved"],
                  "parent not identical")
        ledgers[name] = ledger
        cases[name]=score
        transition = paired(ledgers["H4"],ledger)
        check(transition["late_timely"]-transition["timely_late"]==score["timely"]-cases["H4"]["timely"]
              and transition["wait_saved_s"]==cases["H4"]["wait_s"]-score["wait_s"],"changes")
        score["versus_original"] = transition
        csv_rows.append(line(case,name,score,transition))
        for day in byday(rows,ledger,engine.why):
            daily.append(dict(case=case,policy=name,**day))
        save(private/(case+"_"+name+".json"),dict(record=record,ledger=ledger,score=score))

    for step in cfg["grid_seconds"]:
        for extra in cfg["look_past_first_unfitted"]:
            name = "H"+str(step//3600)+("F"+str(extra) if extra else "")
            log(name,replay(engine,rows,step,extra,cfg["ready_seconds"]))
    report=dict(scores=cases,upper={str(k):horizon(rows,k) for k in cfg["grid_seconds"]},
                by_type=dict(only_big=sum(v==2 for v in solo.values()),only_small=sum(v==1 for v in solo.values())),
                bottom=lower(rows,s))
    if case==cfg["case"]:
        for step in cfg["grid_seconds"]:
            log("fixed"+str(step//3600),fixed(rows,s,ref,step))
        optimistic_trips = optimistic(rows,ref)
        forced, spans = fixed_constraints(rows,ref["trips"])
        save(private/"固定货单的时间界.json",dict(per_truck=optimistic_trips,mandatory=spans))
        report.update(upper_fixed_timely=sum(q["at_most_timely"] for q in optimistic_trips),
                      mandatory=forced,conflict=fifo_conflict(rows,s,cfg))
        check(report["upper_fixed_timely"]>=cases["fixed1"]["timely"], "early timing upper bound")
    report["pairs"] = {x+"_"+y:paired(ledgers[x],ledgers[y]) for x,y in
                       [("H4F5","H1F5"),("H1","H1F5"),("H1","H4F5")]}
    return report


def perform(cfg, scenarios, s, stored, data, out, private, note):
    base = scenarios[cfg["case"]]["goods"]
    for d in scenarios.values():
        check(all((a["i"],a["ref"],a["source_n"],a["grams"],a["declared"],a["freight"],a["scan"])==
                  (b["i"],b["ref"],b["source_n"],b["grams"],b["declared"],b["freight"],b["scan"])
                  for a,b in zip(base,d["goods"],strict=True)), "input drift")
    desc,groups,links = join(base,data)
    note("Raw quantities, batch remarks, partial loads and direct historical links verified.")
    save(private/"历史批次对应.json",groups)
    labels = {int(q["样本内序号"])-1:q["品类"] for q in table(stored/"原十三票逐项核对.csv")}
    result = dict(history=desc,comparisons=floor_audit(groups,scenarios,private),
                  special=special(base,scenarios,labels,links,private),diagnostics={})
    summary_rows, daily = [], []
    for case in [cfg["case"],*cfg["checks"]]:
        a = examine(case,scenarios[case],s,cfg,private,summary_rows,daily)
        result["diagnostics"][case] = a
        note(case+" same parent and verified alternative clocks, capacity, whole orders and cents.")
    sheet(out/"时点与顺序.csv",summary_rows)
    sheet(out/"日末结存.csv",daily)
    save(out/"summary.json",result)
