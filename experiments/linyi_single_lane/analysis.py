"""Partition by registration date, close every ledger and report paired comparisons."""
import csv
import json
from collections import Counter
from statistics import median

from .source import DAY, check
from .geometry import static, bound
from .replay import Replay


def save(path, x):
    with path.open("x",encoding="utf-8") as f:
        json.dump(x,f,ensure_ascii=False,indent=2)
        f.write("\n")


def sheet(path, records):
    with path.open("x",encoding="utf-8-sig",newline="") as f:
        w = csv.DictWriter(f,fieldnames=list(records[0]))
        w.writeheader()
        w.writerows(records)


def distribution(rows, days):
    metric = lambda r: dict(n=len(r), pieces=sum(q["pieces"] for q in r), grams=sum(q["grams"] for q in r),
                            volume=sum(q["declared"] for q in r), freight=sum(q["freight"] for q in r),
                            reversed=sum(q["reversed_load"] for q in r))
    daily = [dict(day=i+1,**metric([q for q in rows if q["scan"]//DAY == i])) for i in range(days)]
    hours = [dict(hour=h,**metric([q for q in rows if q["scan"]//3600%24==h])) for h in range(24)]
    check(sum(r["n"] for r in daily) == len(rows) == sum(r["n"] for r in hours), "arrival totals")
    return daily, hours, metric(rows)


def shadow_summary(states):
    flags = ["changed","count_changed","model_changed","changed_outer","raw_excluded","grid_on_raw",
             "floor_on_raw","time_changed","time_proved","floor_changed","floor_excluded","floor_time",
             "floor_time_proved","urgent"]
    return dict(points=len(states),**{k:sum(s[k] for s in states) for k in flags})


def compare(replay, rows, delay, seen, forks):
    primary = replay.run(rows,delay,observe=True)
    score = replay.audit(rows,primary,seen)
    check(len(primary["states"]) == score["trips"], "every movement has a state")
    rec = dict(trace=primary,score=score,branches=[])
    if forks:
        for j, step in enumerate(primary["states"]):
            t = step["call"]
            outcome = replay.run(rows,delay,skip=t)
            tally = replay.audit(rows,outcome,seen)
            check(outcome["unresolved"] == primary["unresolved"], "changed unresolved")
            check(outcome["trips"][:j] == [{k:v for k,v in x.items() if k!="positions"}
                                          for x in primary["trips"][:j]], "prior decisions")
            a = primary["trips"][j]
            b = outcome["trips"][j]
            check(b["call"] == t+replay.s["cadence"], "single skipped call")
            check(a["ids"][0] == b["ids"][0], "queue origin")
            # Remaining affected orders in the two complete schedules.
            left = {i:r["exit"] for r in primary["trips"] for i in r["ids"]}
            right = {i:r["exit"] for r in outcome["trips"] for i in r["ids"]}
            check(left.keys() == right.keys(), "pair coverage")
            both = tally["covered"] and score["covered"]
            diff = tally["cost"]-score["cost"]
            delta = {k:tally["charges"][k]-v for k,v in score["charges"].items()}
            check(sum(delta.values()) == diff, "cost delta")
            rec["branches"].append(dict(call=t,score=tally,changed_ages=sum(left[i]!=right[i] for i in left),
                         switched=b["vehicle"][0]!=a["vehicle"][0], regrouped=b["ids"]!=a["ids"],
                         both=both, diff=diff if both else None, delta=delta if both else None,
                         partial_diff=diff, extra_trips=tally["trips"]-score["trips"], trace=outcome))
    return rec


def contrasts(records):
    branches = [b for r in records for b in r["branches"]]
    both = [b for b in branches if b["both"]]
    differences = [b["diff"] for b in both]
    return dict(windows=len(records), pass_windows=sum(r["score"]["covered"] for r in records),
                windows_with_both=sum(any(b["both"] for b in r["branches"]) for r in records),
                tested=len(branches),both=len(both),cheaper=sum(x<0 for x in differences),
                dearer=sum(x>0 for x in differences),equal=differences.count(0),
                changed_trips=sum(b["extra_trips"]!=0 for b in both),
                changed_model=sum(b["switched"] for b in both), changed_manifest=sum(b["regrouped"] for b in both),
                lost=sum(r["score"]["covered"] and not b["both"] for r in records for b in r["branches"]),
                gained=sum(not r["score"]["covered"] and b["score"]["covered"] for r in records for b in r["branches"]),
                distribution=[min(differences),median(differences),max(differences)] if both else None)


def work(rows, profiles, s, history, cfg, out, private, note):
    daily,hours,all_rows = distribution(rows,s["days"])
    sheet(out/"hourly.csv",hours)
    summary = dict(history=history,totals=all_rows,profiles={},runs={})
    details = {}
    for name,group in profiles.items():
        stats, traces = {}, {}
        for mode in ("fixed","plain","two"):
            stats[mode],traces[mode] = static(group,s,mode)
        stats["bound"] = bound(group,s)
        good = [q for q,d in zip(group,traces["fixed"],strict=True) if not d["reasons"]]
        if good:
            stats["unblocked_bound"] = bound(good,s)
        summary["profiles"][name] = stats
        details[name] = traces
    save(private/"geometry.json",details)
    note("static proof and profile sensitivity complete")
    base = profiles["base"]
    replay = Replay(base,s)
    save(private/"orders.json",[dict(q,unresolved=replay.why.get(q["i"],[])) for q in base])
    summary["unresolved"] = dict(tickets=len(replay.why), flags=Counter(r for e in replay.why.values() for r in e))
    layouts = {}
    for offset in cfg["ready_offsets_s"]:
        main = offset == cfg["ready_offsets_s"][0]
        continuous = compare(replay,base,offset,layouts,main)
        score = continuous["score"]
        states = continuous["trace"]["states"]
        save(private/f"continuous_{offset}.json",continuous)
        daily_cases = []
        for i,day in enumerate(daily):
            block = [q for q in base if q["scan"]//DAY == i]
            test = compare(replay,block,offset,layouts,True)
            if main:
                d = test["score"]
                c = contrasts([test])
                day.update(exits=d["exits"],unresolved=d["open"],late=d["late"],on_time=d["on_time"],
                           complete=d["covered"],trips=d["trips"],compared=c["tested"],both=c["both"],
                           cheaper=c["cheaper"],dearer=c["dearer"],equal=c["equal"],
                           comparable_fen=d["cost"] if d["covered"] else None)
            daily_cases.append(test)
        save(private/f"days_{offset}.json",daily_cases)
        complete = [r for r in daily_cases if r["score"]["covered"]]
        both_states = [a for r in daily_cases for a,b in zip(r["trace"]["states"],r["branches"],strict=True) if b["both"]]
        summary["runs"][offset] = dict(continuous=score, calls=shadow_summary(states),
                     continuous_forks=contrasts([continuous]) if main else None, days=contrasts(daily_cases),
                     day_status=Counter("ok" if t["score"]["covered"] else "open_and_late" if t["score"]["open"]
                                        and t["score"]["late"] else "open" if t["score"]["open"] else "late" for t in daily_cases),
                     complete_tickets=sum(r["score"]["n"] for r in complete), both_states=shadow_summary(both_states))
        if main:
            sheet(out/"waves.csv",states)
            pairs = []
            for d,r in enumerate(daily_cases,1):
                for j,b in enumerate(r["branches"]):
                    a = r["trace"]["states"][j]
                    pairs.append(dict(day=d,call_s=b["call"],both=b["both"],base_n=r["score"]["n"],
                                      base_late=r["score"]["late"],wait_late=b["score"]["late"],
                                      open=b["score"]["open"],base_trips=r["score"]["trips"],
                                      wait_trips=b["score"]["trips"],comparable_delta_fen=b["diff"],
                                      base_cost_fen=r["score"]["cost"] if b["both"] else None,
                                      wait_cost_fen=b["score"]["cost"] if b["both"] else None,
                                      model_changed=b["switched"],manifest_changed=b["regrouped"],
                                      raw_go=a["raw_go"],layout_go=a["layout_go"],time_proved=a["time_proved"],
                                      floor_time_proved=a["floor_time_proved"]))
            if pairs:
                sheet(out/"daily_pairs.csv",pairs)
        note(f"ready={offset}s, continuous discharge={score['exits']}, daily forks checked")
    sheet(out/"daily.csv",daily)
    save(private/"layouts.json",[dict(ids=k[0],model=k[1],positions=pos) for k,pos in layouts.items()])
    summary["layouts"] = len(layouts)
    summary["optimization"] = summary["business_release"] = summary["independent_holdout"] = False
    save(out/"summary.json",summary)
    return summary
