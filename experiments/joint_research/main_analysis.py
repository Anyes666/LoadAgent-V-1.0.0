"""Analyse the frozen factorial. Read all prespecified rows or fail; a replay is not a new replicate."""
import argparse
import csv
import json
import math
import statistics as st
from collections import Counter, defaultdict
from pathlib import Path

from .design import METHODS,FAMILIES
from .runner import load,read_rows


def table(path, rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        keys=list(dict.fromkeys(k for row in rows for k in row))
        fw=csv.DictWriter(f,fieldnames=keys)
        fw.writeheader()
        fw.writerows(rows)


def interval(families):
    from scipy.stats import t
    means=[st.mean(v) for v in families]
    ns=[len(v) for v in families]
    variances=[st.variance(v)/(4*n) for v,n in zip(families,ns)]
    variance=sum(variances)
    point=st.mean(means)
    if variance==0:
        return dict(point=point,low=point,high=point,half=0,df=None)
    df=variance**2/sum(v*v/(n-1) for v,n in zip(variances,ns))
    half=float(t.ppf(.975,df))*math.sqrt(variance)
    return dict(point=point,low=point-half,high=point+half,half=half,df=df)


def states(root):
    frozen=load(root/"freeze.json")
    cells=defaultdict(dict)
    rows=[]
    for cid,chash in frozen["cases"].items():
        if not cid.startswith("final-four-"):
            continue
        case=root/"raw"/cid
        man=load(case/"manifest.json")
        if man["status"]!="SUCCESS" or man["source_digest"]!=frozen["source"] or man["config_hash"]!=chash:
            raise ValueError("留出身份或运行状态异常："+cid)
        m=load(case/"metrics.json")
        f=man["scenario"]["family"]; s=man["random_seed"]; method=man["algorithm_version"]
        data={"id":cid,"m":m,"hash":man["data_hash"]}
        if method in cells[f,s]:
            raise ValueError("一个方法重复计入同一轨迹")
        cells[f,s][method]=data
        row=dict(case=cid,family=f,seed=s,method=method,input=man["data_hash"])
        row.update({k:v for k,v in m.items() if type(v) in (int,float,str)})
        for h in (0,1,5):
            row["cost_plus_h"+str(h)+"_yuan"]=m["cash_cents"]/100+h*m["ready_wait_hu_min"]/60
        rows.append(row)
    assert len(cells)==2*frozen["n_per_family"]
    for k,variants in cells.items():
        if set(variants)!=set(METHODS) or len({v["hash"] for v in variants.values()})!=1:
            raise ValueError(f"未配对或缺格 {k}")
    return frozen,cells,rows


def analyse(root):
    frozen,cells,rows=states(root)
    control=frozen["strongest"]
    pooled=defaultdict(list)
    effects=[]; gates=Counter()
    for (f,s),vs in sorted(cells.items()):
        m={k:v["m"] for k,v in vs.items()}
        c={k:v["cash_cents"] for k,v in m.items()}
        base=m[control]; j=m["J"]
        diff=(c[control]-c["J"])/c[control]
        pooled[f].append(diff)
        gate=dict(complete=j["completed_orders"]==base["completed_orders"]==j["orders"],
                  punctual=j["on_time_orders"]>=base["on_time_orders"],
                  wait=j["max_wait_min"]<=base["max_wait_min"]+60,
                  response=all(v["cycle_ms_p95"]<=2000 and v["cycle_ms_max"]<=5000
                               and v["peak_rss_bytes"]<=512*1024**2 for v in (base,j)))
        gates.update({k:int(v) for k,v in gate.items()})
        effects.append(dict(family=f,seed=s,baseline=control,cash_control_cents=c[control],cash_J_cents=c["J"],
            J_minus_control_saving_cents=c[control]-c["J"],J_saving_ratio=diff,
            P_saving_at_D0_cents=c["P0D0"]-c["P1D0"],D_saving_at_P0_cents=c["P0D0"]-c["P0D1"],
            P_saving_at_D1_cents=c["P0D1"]-c["P1D1"],D_saving_at_P1_cents=c["P1D0"]-c["P1D1"],
            interaction_cents=c["P1D1"]-c["P1D0"]-c["P0D1"]+c["P0D0"],
            feedback_saving_cents=c["P1D1"]-c["J"],feedback_ratio=1-c["J"]/c["P1D1"],
            J_selected_repairs=j["feedback_selected"],J_repair_evaluations=j["feedback_calls"],**gate))
    summary=[]
    for family in (*FAMILIES,"pooled"):
        for meth in METHODS:
            selected=[r for r in rows if r["method"]==meth and (family=="pooled" or r["family"]==family)]
            amounts=[r["cash_cents"]/100 for r in selected]
            orders=sum(r["orders"] for r in selected);n=len(amounts)
            summary.append(dict(family=family,method=meth,n=n,orders=orders,completed=sum(r["completed_orders"] for r in selected),
                timely=sum(r["on_time_orders"] for r in selected),mean_cost_yuan=st.mean(amounts),
                mean_trips=st.mean(r["trips"] for r in selected),mean_hu_wait_h=st.mean(r["ready_wait_hu_min"]/60 for r in selected),
                mean_utilization=st.mean(r["volume_utilization"] for r in selected),
                median_run_seconds=st.median(r["simulation_seconds"] for r in selected),
                worst_cycle_ms=max(r["cycle_ms_max"] for r in selected),peak_rss_mib=max(r["peak_rss_bytes"] for r in selected)/2**20,
                total_packing=sum(r["packing_calls"] for r in selected),total_timeouts=sum(r["timeout_count"] for r in selected),
                total_fallbacks=sum(r["fallback_count"] for r in selected),
                repair_commits=sum(r["feedback_selected"] for r in selected),repair_trials=sum(r["feedback_calls"] for r in selected)))
    result={"n_per_family":frozen["n_per_family"],"comparison":control,"pairs":len(cells),
            "interval":interval([pooled[f] for f in FAMILIES]),"gates":dict(gates),
            "by_family":{f:st.mean(pooled[f]) for f in FAMILIES},
            "module_mean_yuan":{k:st.mean(e[k] for e in effects)/100 for k in
                ("P_saving_at_D0_cents","D_saving_at_P0_cents","P_saving_at_D1_cents",
                 "D_saving_at_P1_cents","interaction_cents","feedback_saving_cents")},
            "savings_signs":dict(Counter("cheaper" if e["J_saving_ratio"]>0 else "costlier" if e["J_saving_ratio"]<0 else "equal" for e in effects))}
    checks=dict(service=all(v==len(cells) for v in gates.values()),precision=result["interval"]["half"]<=.01,
                meaningful_lower=result["interval"]["low"]>=.02)
    result["adoption_gates_excluding_independent"]=checks
    valuation=[]
    for f in (*FAMILIES,"pooled"):
        for meth in METHODS:
            cases=[r for r in rows if r["method"]==meth and (f=="pooled" or r["family"]==f)]
            valuation.append(dict(family=f,method=meth,trajectories=len(cases),
                mean_hu_hours=st.mean(r["ready_wait_hu_min"]/60 for r in cases),
                **{f"mean_h{rate}_yuan":st.mean(r[f"cost_plus_h{rate}_yuan"] for r in cases) for rate in (0,1,5)}))
    table(root/"tables/valuation-sensitivity.csv",valuation)
    table(root/"tables/main-trajectories.csv",rows)
    table(root/"tables/paired-effects.csv",effects)
    table(root/"tables/main-methods.csv",summary)
    ex=[]
    for row in (min(effects,key=lambda r:r["J_saving_ratio"]), max(effects,key=lambda r:r["J_saving_ratio"])):
        pair=cells[row["family"],row["seed"]]
        amounts={}
        for meth in (control,"J"):
            amounts[meth]=pair[meth]["m"]["cost_by_category"]
        categories=sorted(set(amounts[control])|set(amounts["J"]))
        details={k:amounts[control].get(k,0)-amounts["J"].get(k,0) for k in categories}
        assert sum(details.values())==row["J_minus_control_saving_cents"]
        case_path=root/"raw"/pair["J"]["id"]
        decisions=read_rows(case_path/"decisions.jsonl.gz")
        first=next((r for r in decisions if r.get("action")=="RELEASE" and r.get("reason")=="feedback"),None)
        item=dict(family=row["family"],seed=row["seed"],baseline_case=pair[control]["id"],joint_case=pair["J"]["id"],
                  saving_cents=row["J_minus_control_saving_cents"],fee_change_cents=details,
                  trips_control=pair[control]["m"]["trips"],trips_J=pair["J"]["m"]["trips"],
                  sample_committed_feedback=first)
        ex.append(item)
    (root/"tables/extreme-cases.json").write_text(json.dumps(ex,ensure_ascii=False,indent=2),encoding="utf-8")
    (root/"tables/conclusion.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("batch",type=Path)
    print(json.dumps(analyse(p.parse_args().batch.resolve()),ensure_ascii=False,indent=2))

