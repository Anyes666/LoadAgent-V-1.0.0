"""Preregister matched case lists, select on development data and seal the holdout."""
import argparse
import itertools
import math
import statistics
from pathlib import Path

from .runner import encoded, filehash, load, now, save, sha, source_snapshot

METHODS = ("P0D0","P1D0","P0D1","P1D1","J")
FAMILIES = ("normal","peak")
DEV = (301,507,809)
VALIDATION = (1013,1301,1607)


def case(tag, method, seed, family, *, period="dev",scale="four",quality="accurate",split="mixed",config=None):
    world = dict(seed=seed, family=family, period=period, scale=scale, quality=quality, split_mode=split)
    cid="-".join(map(str,(tag,scale,family,seed,quality,split,method.lower())))
    return {"id":cid,"spec":{"method":method,"world":world,"config":config or {}}}


def performance(root, job):
    return load(root/"raw"/job["id"]/"metrics.json")


def calibrate(root):
    return [case("cal"+str(gate),method,seed,f,config={"d0_min":gate}) for gate in (45,100,180)
            for method in ("P0D0","P1D0") for seed in DEV for f in FAMILIES]


def score(root, jobs):
    rows=[performance(root,j) for j in jobs]
    return (sum(m["orders"]-m["completed_orders"] for m in rows),
            sum(m["orders"]-m["on_time_orders"] for m in rows),
            sum(m["cash_cents"] for m in rows))


def after_calibration(root):
    jobs=load(root/"calibration.json")
    scores={m:score(root,[j for j in jobs if j["spec"]["config"]["d0_min"]==m]) for m in (45,100,180)}
    best=min(scores,key=scores.get)
    save(root/"calibration-result.json",{"selected":best,"scores":scores,"order":["incomplete","late","cash"]})
    return best


def development(root, stage, d0, **overrides):
    cfg={"d0_min":d0,"d1_min":125,**overrides}
    seeds=DEV if stage=="dev" else VALIDATION
    return [case(stage,m,s,f,period=stage,config=cfg) for s in seeds for f in FAMILIES for m in METHODS]


def special(root, stage, cfg, strongest):
    jobs=[]
    # Each sweep changes only the chosen axis. Target load and structural controls share seeds.
    for f,scale,s in (("normal","four",1013),("normal","structure",1013),("normal","target",1013),("peak","target",1013),("peak","stress",1013)):
        for m in dict.fromkeys(("P0D0",strongest,"J")):
            jobs.append(case(stage+"-scale",m,s,f,period="validation",scale=scale,config=cfg))
    for f,s in (("normal",1013),("peak",1301)):
        for m in dict.fromkeys((strongest,"J")):
            for q in ("accurate","coarse","biased"):
                jobs.append(case(stage,m,s,f,period="validation",quality=q,config=cfg))
    for policy in ("never","necessary","allowed"):
        for m in dict.fromkeys((strongest,"J")):
            jobs.append(case(stage,m,1013,"normal",period="validation",split=policy,config=cfg))
    return jobs


def choose(root,jobs):
    return min(METHODS[:-1],key=lambda m:score(root,[j for j in jobs if j["spec"]["method"]==m]))


def freeze(root,cfg):
    cfg={"call_cap":12,"trajectory_cap":40000,"line_budget_s":.4,"feedback_cap":2,"hu_cap":16,**cfg}
    validation=load(root/("confirmed-validation.json" if (root/"confirmed-validation.json").exists() else "validation.json"))
    strongest=choose(root,validation)
    features={}
    for j in validation:
        w=j["spec"]["world"]
        features[w["family"],w["seed"],j["spec"]["method"]]=performance(root,j)["cash_cents"]
    profiles={}
    for f in FAMILIES:
        ds=[1-features[f,s,"J"]/features[f,s,strongest] for s in VALIDATION]
        profiles[f]={"effects":ds,"sd":statistics.stdev(ds)}
    # Two strata of equal size. Plan conservatively at 120% of the computed normal approximation.
    n=max(12,math.ceil(1.2*(1.96/.01)**2*sum(v["sd"]**2 for v in profiles.values())/4))
    core=[]
    for i in range(n):
        for k,f in enumerate(FAMILIES):
            seed=41001+2*173*i+173*k
            for m in METHODS:
                core.append(case("final",m,seed,f,period="holdout",config=cfg))
    more=[]
    # Three fresh scale windows in each target profile, all 3 references retained if distinct.
    for i in range(3):
        for f,scale in (("normal","four"),("normal","structure"),("normal","target"),("peak","target"),("peak","stress")):
            seed=1000003+211*i
            for m in dict.fromkeys(("P0D0",strongest,"J")):
                more.append(case("final-scale",m,seed,f,period="holdout",scale=scale,config=cfg))
        for k,f in enumerate(FAMILIES):
            seed=2000003+211*i+17*k
            for m in dict.fromkeys((strongest,"J")):
                for q in ("accurate","coarse","biased"):
                    more.append(case("final-field",m,seed,f,period="holdout",quality=q,config=cfg))
    ledger=root/"budget.jsonl"
    from .budget import read_jsonl
    used=sum(r.get("seconds",0) for r in read_jsonl(ledger))
    wall=[r["seconds"] for r in read_jsonl(ledger) if r.get("event")=="end" and r.get("id","").startswith(("validation","special"))]
    estimate=(len(core)+len(more))*max(wall or [4])*1.5 + 900
    if used+estimate>=43200:
        raise ValueError(f"按波动需要每族 {n} 条轨迹，保守预估 {estimate:.0f}s 超过剩余预算；需在揭盲前重新分配精度和预算")
    freeze_id=source_snapshot(root)
    sections=[]
    for group,jobs in (("final-main",core),("final-extra",more)):
        # Bound cumulative watchdog exposure under 60 minutes per batch even for repeated timeouts.
        for offset in range(0,len(jobs),25):
            name=group+"-"+str(1+offset//25).zfill(2)
            save(root/(name+".json"),jobs[offset:offset+25]);sections.append(name)
    save(root/"freeze.json",dict(at=now(),source=freeze_id,strongest=strongest,config=cfg,
        n_per_family=n,validation_volatility=profiles,budget_used=used,conservative_seconds=estimate,
        cases={j["id"]:sha(encoded(j["spec"])) for j in core+more},batches=sections,
        stop="development evidence and physical information limits; no holdout read before this record",
        primary="one equally weighted pooled J vs strongest paired result; family/scale/all ablations descriptive"))
    return {"n":n,"strongest":strongest,"batches":sections,"estimate":estimate}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    p.add_argument("stage",choices=("calibration","dev","validation","special","freeze"))
    p.add_argument("--d1",type=int,default=125)
    p.add_argument("--feedback-mode",default="diagnosis")
    p.add_argument("--pressure-mode",default="immediate")
    p.add_argument("--cost-mode",default="unit")
    a=p.parse_args()
    root=a.root.resolve()
    if a.stage=="calibration":
        jobs=calibrate(root)
    else:
        d0=(load(root/"calibration-result.json")["selected"] if (root/"calibration-result.json").exists()
            else after_calibration(root))
        cfg={"d0_min":d0,"d1_min":a.d1,"feedback_mode":a.feedback_mode,"pressure_mode":a.pressure_mode,"cost_mode":a.cost_mode}
        if a.stage=="freeze":
            print(freeze(root,cfg))
            return
        if a.stage=="special":
            jobs=special(root,"special",cfg,choose(root,load(root/"validation.json")))
        else:
            jobs=development(root,a.stage,d0,d1_min=a.d1,feedback_mode=a.feedback_mode,pressure_mode=a.pressure_mode,cost_mode=a.cost_mode)
    save(root/(a.stage+".json"),jobs)
    print(a.stage,len(jobs))


if __name__=="__main__":
    main()

