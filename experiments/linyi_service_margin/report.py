"""Paired scope. Never compare waiting between optimums with different trip totals."""
from collections import Counter
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_frontier.frontier import MODES
from .diagnose import LEVELS,objective


def case_values(r):
    return (r["delta_s"],r["trips"],r["total_wait_s"]) if r else None


def margins(k,row):
    result={}
    for name in ("slot","one"):
        lo=row[name]["optimistic"]["best"]
        hi=row[name]["certified"]["best"]
        require(not hi or (lo and case_values(lo)<=case_values(hi)),"invalid interval")
        result[name]=dict(key=k,
            target=row[name]["optimistic"]["target"],
            necessary_s=lo["delta_s"] if lo else None,
            sufficient_s=hi["delta_s"] if hi else None,
            threshold_proved=bool(lo) is False or bool(hi and lo["delta_s"]==hi["delta_s"]),
            possible=bool(hi),proved_impossible=not lo,
            all_proved=case_values(lo)==case_values(hi),
            saved_ticket_s=hi["saved_ticket_s"] if hi else None,
            later=hi["later"] if hi else None,
            moved_later=hi["moved_later"] if hi else None,
            latest=hi["latest"] if hi else [],
            missing=lo["missing"] if lo else [])
    return result


def aggregate(data,thresholds,clock):
    complete={k:v for k,v in data.items() if v["full"]}
    incomplete={k:v for k,v in data.items() if not v["full"]}
    by_mode={}
    for m in MODES:
        cases=[r["modes"][m] for r in complete.values()]
        P=[r["physical"] for r in cases]
        group={"physical":dict(full=len(P),trips=sum(x["trips"] for x in P))}
        for name in LEVELS:
            pairs=[(r[name],r["physical"]) for r in cases if r[name]]
            same=[(v,p) for v,p in pairs if v["trips"]==p["trips"]]
            group[name]=dict(full=len(pairs),infeasible=len(P)-len(pairs),
                trips=sum(w["trips"] for w,p in pairs),physical_trips_matched=sum(p["trips"] for w,p in pairs),
                lower_trips=sum(w["trips"]<p["trips"] for w,p in pairs),
                higher_trips=sum(w["trips"]>p["trips"] for w,p in pairs),
                same_trips=len(same),same_both=sum(objective(w)==objective(p) for w,p in pairs),
                same_trips_lower_wait=sum(w["total_wait_s"]<p["total_wait_s"] for w,p in same),
                matched_wait_gap_s=sum(p["total_wait_s"]-w["total_wait_s"] for w,p in same),
                schedules_breaking_area=sum(w["area_violations"]>0 for w,p in pairs),
                loads_breaking_area=sum(w["area_violations"] for w,p in pairs))
        by_mode[m]=group
    rates={name:sum(v["modes"]["due"][name] is not None for v in incomplete.values()) for name in LEVELS}
    movement=[x for r in complete.values() for x in r["changes"]["tickets"]]
    first=[x["changes"]["first"] for x in complete.values() if x["changes"]["first"]]
    return dict(combinations=len(data),complete=len(complete),failed=len(incomplete),
                solved=sum(len(v["modes"])*len(LEVELS) for v in data.values()),
                failed_passing_relaxation=rates,conditions=by_mode,
                threshold={k:margins(k,v) for k,v in thresholds.items()},
                decomposition=dict(tickets=len(movement),batches_changed=len(first),
                    first_all_ready=sum(x["all_ready"] for x in first),
                    earlier=sum(x["saved_s"]>0 for x in movement),
                    same=sum(x["saved_s"]==0 for x in movement),
                    earlier_by_slots={str(k):v for k,v in sorted(Counter(x["slots_earlier"] for x in movement).items())},
                    calendar_s=sum(x["slots_earlier"]*clock["step"] for x in movement),
                    handling_s=sum(x["fewer_boxes"]*clock["each"] for x in movement),
                    saved_ticket_s=sum(x["saved_s"] for x in movement)))
