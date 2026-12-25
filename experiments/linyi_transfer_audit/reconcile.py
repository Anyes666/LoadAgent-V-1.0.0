"""Recompute service from sealed departure proofs after the experiment. No search, no policy calls."""
import argparse
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations
from pathlib import Path
import csv

from experiments.linyi_early_dispatch.replay import audit as old_audit
from experiments.linyi_public_fifo.inputs import ROOT, digest, read, require
from experiments.linyi_public_fifo.run import files, write
from experiments.linyi_rolling_v1.panel import _record
from experiments.linyi_six_recheck.journal import read_trace
from experiments.linyi_transfer import run, inputs
from experiments.linyi_transfer.policy import ARMS
from experiments.linyi_transfer.review import validate
from .bounds import exact_queue_bounds, verify_path
from .pruning import evaluate

SCOPES = ("all","A","B","both")
METHODS = dict(G1="原等货",R="简单余货",E1="已齐货先发",G2="等货加换货",E2="先发加换货")


def table(path, data, columns=None):
    with path.open("x",encoding="utf-8-sig",newline="") as f:
        w = csv.DictWriter(f,fieldnames=columns or list(data[0]))
        w.writeheader()
        w.writerows(data)


def _summary_of_ledger(case,scans,c,es):
    sent = {}
    counts = Counter()
    for k,e in enumerate(es):
        counts[e["action"]] += 1
        if not e["sent"]:
            continue
        group = e["sent"]
        count = sum(case.ledger[i][0] for i in group)
        seconds = c["response"]+c["gate"]+c["work"]+count*c["each"]
        require(seconds <= c["step"] and e["exit"] == k*c["step"]+seconds and len(e["layout"]) == count,
                "independent clock")
        for i in group:
            require(i not in sent and scans[i-1]+c["ready"] <= k*c["step"]
                    and e["exit"] <= scans[i-1]+c["due"], "new or late cargo")
            sent[i] = e["exit"]
    left = sorted(set(case.ledger)-set(sent))
    require(counts["SEND"] <= case.count, "vehicle quota")
    return dict(trips=counts["SEND"], full=not left, unsent=left, late=0,
                waits=[sent[i]-scans[i-1] if i in sent else None for i in range(1,len(scans)+1)],
                used_boxes=sum(case.ledger[i][0] for i in sent), left_boxes=sum(case.ledger[i][0] for i in left))


def _safe_event(e):
    b=e.get("base",e)
    x=e.get("exchange",{})
    # Reconstruct R at this state with information from shared phases only.
    common_unknown=any(b["phase_counts"][p].get("touches",0) for p in ("primary","permit"))
    eligible=bool(b["forecast"] and b["budget"]>=2 and b["ready"]>len(b["certified"]))
    simple=eligible and not common_unknown
    strict=simple and bool(b["screen"]["bounds"])
    affected=simple and bool(b["meter"].get("touches"))
    return dict(slot=e["slot"],status=e["action"],ready=e["ready"],pending=e["pending"],budget=e["budget"],
                simple=simple,strict=strict,diagnostic_changed=affected,
                sent=e["sent"],first=e["certified"],permit=e["forecast"],base=b["why"],reason=x.get("reason","BASE"),
                unknown=e["meter"].get("touches",0),trials=len(x.get("trials",[])),chosen=x.get("chosen",0),
                left=x["trials"][x["chosen"]]["tail"] if x.get("chosen") else [],
                mass=e["stats"]["mass100"] if e["sent"] else 0, boxes=e["stats"]["boxes"] if e["sent"] else 0,
                floor=e["stats"]["floor"] if e["sent"] else 0, volume=e["stats"]["volume"] if e["sent"] else 0,
                exit=e.get("exit"), layout=[[p[0],*p[3:]] for p in e.get("layout",[])])


def _stats(a,stats,events,peak_reference):
    values=stats["waits"]
    total=sum(values) if stats["full"] else None
    return dict(arm=a,trips=stats["trips"], full=stats["full"], left=stats["unsent"],
                late=stats["late"], boxes=stats["used_boxes"], left_boxes=stats["left_boxes"],
                ticket_seconds=total, mean_s=total/len(values) if total is not None else None,
                peak_difference_s=max(values)-peak_reference if total is not None else None,
                eligible=sum(bool(e["forecast"]) for e in events), holds=stats["holds"],
                examined=sum(bool(e.get("exchange",{}).get("trials")) for e in events),
                early=sum(bool(e["forecast"] and e["sent"]) for e in events),
                changes=sum(e["choice"]=="S1" for e in events),
                unknown=stats["unknown"],fallback=stats["fallback"],active=stats["active"],
                lookups=stats["extra_total"],call_ns=stats["decision_ns"],
                timeline=[_safe_event(e) for e in events])


def collect(folder, key, data, budget, cfg, c, legacy):
    case,scans,days = data
    seen,layouts,certs,stats,events,shortcut = {},{},{},{},{},{}
    for a in ARMS:
        old = legacy and a in ("G1","E1")
        where = (ROOT/cfg["base_run"]).parent if old else folder
        es,qs=read_trace(where,key,a,scans,c["step"])
        actual = _summary_of_ledger(case,scans,c,es)
        if old:
            result = old_audit(case,scans,days,c,a,es,qs,budget,cfg["cap"])
        else:
            checked = validate(case,scans,days,c,a,es,qs,budget,cfg["cap"])
            result = _record(case,scans,days,c,es,qs)
            require(all(result[k]==v for k,v in checked.items()),"frozen replay")
        require(all(result[k]==v for k,v in actual.items()), "separate timing and order accounting")
        for i,q in enumerate(qs):
            g = tuple(q["tickets"])
            r = q["result"]
            require(seen.setdefault(g,r["verdict"])==r["verdict"],"contradictory witnesses")
            if r["verdict"]=="PLACED":
                layouts[g]=r["layout"]
                certs[g]=[a,i]
        events[a],stats[a]=es,result
        if a in ("G2","E2"):
            counts,details=evaluate(case,scans,c,a,es,qs)
            shortcut[a]=dict(counts=dict(counts),details=details)
    bound = exact_queue_bounds(case,scans,days,c,seen)
    if bound["upper"] is not None:
        verify_path(case,scans,days,c,bound["certified_path"],layouts)
        for item in bound["certified_path"]:
            item["arm_and_candidate_index"] = certs[tuple(item["tickets"])]
    for a,s in stats.items():
        if s["full"]:
            require(bound["lower"] is not None and bound["upper"] is not None
                    and bound["lower"] <= bound["upper"] <= s["trips"], "trip bound contradiction")
    ref=next((a for a in ARMS if stats[a]["full"]),None)
    peak_reference=max(stats[ref]["waits"]) if ref else None
    return stats,dict(types=len(case.kinds), quota=case.count, lower=bound["lower"], upper=bound["upper"],
                      conflict=bound["conflict"], blocked=bound["impossible_tickets"],
                      peak_reference=ref, shortcuts=shortcut,
                      methods={a:_stats(a,stats[a],events[a],peak_reference) for a in ARMS}), bound


def _mean(deltas):
    by_file = defaultdict(list)
    for key,v in deltas.items():
        by_file[key[:-1]].append(Fraction(v))
    return (float(sum(sum(v)/len(v) for v in by_file.values())/len(by_file)) if by_file else None)


def verify_effects(table, summary):
    checked = 0
    for mode in ("all","clean"):
        panel=summary[mode]
        for l,r in combinations(ARMS,2):
            pair = l+"_"+r
            common, added, recovered, peak, early, post = [],0,0,[],0,0
            for key,qs in table.items():
                a,b = qs[l],qs[r]
                if mode == "clean" and (a["unknown"] or a["fallback"] or b["unknown"] or b["fallback"]):
                    continue
                added += len(set(b["unsent"])-set(a["unsent"]))
                recovered += len(set(a["unsent"])-set(b["unsent"]))
                if a["full"] and b["full"]:
                    common.append(key)
                    if max(b["waits"])>max(a["waits"]):
                        peak.append(key)
                    for i,j in zip(a["waits"],b["waits"],strict=True):
                        early += i>j
                        post += i<j
            service = panel["service"][pair]
            require((added,recovered,len(common)) == (service["lost_tickets"],service["restored_tickets"],
                    service["common_complete"]), "pair service difference")
            tab=panel["pairs"][pair]["all"]
            require(set(peak)==set(tab["longest_wait_increased"]) and
                    (not common or (early,post)==(tab["ticket_changes"]["earlier"],tab["ticket_changes"]["later"])),
                    "order differences")
            for scope in SCOPES:
                keys=[k for k in common if scope=="all" or k[-1]==scope or (scope=="both"
                      and k[:-1]+"A" in common and k[:-1]+"B" in common)]
                cell=panel["pairs"][pair][scope]
                require(sorted(keys)==sorted(cell["combinations"]), "different comparison population")
                waits={k:Fraction(sum(table[k][l]["waits"])-sum(table[k][r]["waits"]),
                                   len(table[k][l]["waits"])) for k in keys}
                require(_mean(waits)==cell["metrics"]["mean_wait_s"]["file_mean"], "mean disagreement")
                delta=sum(table[k][l]["trips"]-table[k][r]["trips"] for k in keys) if keys else None
                require(cell["metrics"]["trips"]["total"]==delta,"trip disagreement")
                checked+=1
        for kind,arms in (("four",("G1","E1","G2","E2")),("five",ARMS)):
            keys=[k for k,q in table.items() if all(q[a]["full"] and
                  (mode=="all" or not (q[a]["unknown"] or q[a]["fallback"])) for a in arms)]
            cell=panel["interactions"][kind]["all"]
            require(sorted(keys)==sorted(cell["combinations"]),"factorial coverage")
            for metric, measure in (("trips",lambda s:s["trips"]),("ticket_wait_s",lambda s:sum(s["waits"])),
                                    ("longest_wait_s",lambda s:max(s["waits"]))):
                diff={k:sum(w*measure(table[k][a]) for w,a in
                     ((1,"E1"),(1,"G2"),(-1,"G1"),(-1,"E2"))) for k in keys}
                require(cell["metrics"][metric]["file_mean"]==_mean(diff),"factorial identity")
                checked+=1
    return checked


def export(folder, items, cfg, base, budget, legacy, dest):
    scores,source,certs={}, {}, {}
    observed=read(folder/"results.json")
    require(set(observed)==set(items),"incomplete analysis")
    for key,data in sorted(items.items()):
        scores[key],source[key],certs[key]=collect(folder,key,data,budget,cfg,base["clock"],legacy)
        for a in ARMS:
            for k in ("trips","late","unsent","full","used_boxes","left_boxes","extra_peak","decision_ns",
                      "sent_manifest_sha256","unknown","fallback","holds","swaps"):
                require(scores[key][a][k]==observed[key][a][k],"statistics mismatch "+key+" "+a+" "+k)
    s=read(folder/"analysis"/"summary.json")
    checks=verify_effects(scores,s)
    classes=Counter(row["conflict"] for row in source.values())
    rows, opportunities, savings=[],[],[]
    for key,rec in source.items():
        for a,data in rec["shortcuts"].items():
            for slot,gate,before,after,action in data["details"]:
                savings.append({"组合":key,"方法":a,"班次":slot,"快速判断":gate,"原附加验装次数":before,
                                "预计保留":after,"可省验装次数":before-after,"原换货判定":action})
        for a,m in rec["methods"].items():
            for e in m["timeline"]:
                if e["permit"]:
                    fired=e["status"]=="SEND"
                    if a=="R":
                        require(fired==e["simple"],"local R information mismatch")
                    if a in ("E1","E2") and fired:
                        require(e["strict"],"early decision without common bound")
                    opportunities.append({"组合":key,"方法":a,"班次":e["slot"],"已齐票":e["ready"],
                        "待齐票":e["pending"],"首张票数":len(e["first"]),"可拼清单票数":len(e["permit"]),
                        "余车":e["budget"],"仅查余货会先发":int(e["simple"]),"加严格超限会先发":int(e["strict"]),
                        "本组实际先发":int(fired),"原诊断需校正":int(e["diagnostic_changed"]),"基础判定":e["base"]})
            rows.append({"组合":key,"箱型种数":rec["types"],"组别":a,"方法":METHODS[a],"原车额":rec["quota"],
                         "完整履约":int(m["full"]),"按时票数":60-len(m["left"]),"迟发票数":m["late"],
                         "未发票数":len(m["left"]),"未发票序":" ".join(map(str,m["left"])),
                         "发出箱":m["boxes"],"未发箱":m["left_boxes"],"发车次数":m["trips"],
                         "完整批总等待票秒":m["ticket_seconds"],"平均等待秒":m["mean_s"],
                         "最长等待参照":rec["peak_reference"],"最长等待比参照增加秒":m["peak_difference_s"],
                         "等货机会":m["eligible"],"等货":m["holds"],
                         "先发":m["early"],"尝试换货":m["examined"],"实际换货":m["changes"],
                         "未定查询数":m["unknown"],"预算回退次数":m["fallback"],"全批决策毫秒":m["call_ns"]/1e6,
                         "硬冲突判定":rec["conflict"],"放宽规则车次下界":rec["lower"],"有装法的放宽规则上界":rec["upper"]})
    table(dest/"逐批履约.csv",rows)
    if opportunities:
        table(dest/"等货机会复核.csv",opportunities)
    if savings:
        table(dest/"换货验装删减复核.csv",savings)
    write(dest/"carriers.json",source)
    write(dest/"bounds.json",certs)
    count=sum(len(t["timeline"]) for v in source.values() for t in v["methods"].values())
    z=dict(combinations=len(items), trajectories=len(rows), decisions=count, pair_and_factorial_checks=checks,
           diagnostic_corrections=sum(x["原诊断需校正"] for x in opportunities),
           conflicts=dict(classes), lower_equal_upper=sum(t["lower"] is not None and t["lower"]==t["upper"]
           for t in certs.values()),input_run=digest(folder.parent/"manifest.json"))
    write(dest/"checked.json",z)
    return z


def reconcile(name, stage, dest, verify=False):
    require(stage in ("dev","transfer"),"stage")
    m=run.approved(name,stage,run.sources())
    cfg,base=inputs.pin()
    panels,catalog,book,budget=inputs.load(cfg,base)
    require(book==m["data_hash"] and catalog==read(run.SELECTION)["files"],"roster recheck")
    for n in ([cfg["dev"]] if stage=="dev" else cfg["transfer"]):
        target = dest/f"bt{n}"
        if verify:
            from tempfile import TemporaryDirectory
            with TemporaryDirectory() as tmp:
                z=export(run.BASE/name/f"bt{n}",panels[n],cfg,base,budget,stage=="dev",Path(tmp))
                require(files(target)==files(Path(tmp)),"derived tables changed")
        else:
            target.mkdir(parents=True)
            z=export(run.BASE/name/f"bt{n}",panels[n],cfg,base,budget,stage=="dev",target)
        print(n,z,flush=True)


if __name__=="__main__":
    app=argparse.ArgumentParser(description=__doc__)
    app.add_argument("run_id")
    app.add_argument("stage",choices=("dev","transfer"))
    app.add_argument("destination",type=Path)
    app.add_argument("--verify",action="store_true")
    args=app.parse_args()
    reconcile(args.run_id,args.stage,args.destination,args.verify)
