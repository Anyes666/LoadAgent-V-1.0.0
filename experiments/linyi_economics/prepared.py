"""Post-preparation comparison and localized cost exemption thought tests."""
from experiments.linyi_own.space import audit
from .archive import Run, read, dump, check
from .ingest import REG, DEPS, dataset, shared
from .lots import solo_comparison, evaluate, summarize

EV="RUN_20261216_011931_evidence"
EV_SHA="c6cac225202cf3ed0d93b3cc1794be187edb08d122e9b39c47dc8f73c46275c9"
LB="RUN_20261216_012103_bridge"
LB_SHA="80f42e97fe240278e9227b3dccecf91bd49742541f0bcb74f8277c4d4e5d6e8f"


def exemptions(rows, ext, local, model, bridge):
    # Accounting ceiling only. Geometry, jobs, timing and safety assumptions stay the same.
    cost={r["j"]:r for r in rows}
    cohorts={"loose_one": [r for r in rows if r["kind"]=="LOOSE" and r["oneOnly"]],
             "loose_many":[r for r in rows if r["kind"]=="LOOSE" and not r["oneOnly"]],
             "loose":[r for r in rows if r["kind"]=="LOOSE"],"all":rows}
    prepared=[cost[k] for r,(_,k) in zip(local,model["stream"]) if r["prepared"]]
    all_cases=[]
    for label,xs in cohorts.items():
        keys={r["j"] for r in xs}
        ys=[r for r in prepared if r["j"] in keys]
        for variant,exempt in (("original",()),("material",("packing",)),
                  ("repack",("packing","repack")),("prep",("packing","extra"))):
            def relief(r):
                return sum(r[k] for k in exempt)
            potential=sum(relief(r) for r in ys)
            cash=sum(r["packing"] for r in ys if "packing" in exempt)
            all_cases.append(dict(group=label,stages=variant,tickets=len(xs),
              grossNet=sum(r["net"] for r in xs),reduced=sum(r["total"]-relief(r) for r in xs),
              remaining=sum(r["net"]<=r["total"]-relief(r) for r in xs),count30=len(ys),
              localLaborAndPack=potential,companyMaterial=cash,
              extraCompany=bridge["delta"]["cost"]-cash,extraDirect=-bridge["delta"]["directOnly"]-potential))
    check(sum(r["packing"] for r in prepared)==bridge["local"]["packing"] and
          sum(r["extra"] for r in prepared)==bridge["delta"]["paidS"] and
          len(ext)==len(local),"avoidable model totals")
    waitDiff=sorted(l["exit"]-e["exit"] for l,e in zip(local,ext) if l["prepared"])
    return dict(variants=all_cases,delays=dict(n=len(waitDiff),sumS=sum(waitDiff),
                 minimum=waitDiff[0],p50=waitDiff[(len(waitDiff)-1)//2],
                 p90=waitDiff[(9*len(waitDiff)-1)//10],maximum=waitDiff[-1]))


def run():
    with Run("lots","prepared",DEPS+["lots.py","prepared.py"],registration=REG) as r:
        paths=dataset(r)
        d=shared(paths)
        r.seal(EV, EV_SHA)
        r.seal(LB, LB_SHA)
        bridge=read(r.get(LB,"bridge.json","bridge"))
        costs=read(r.get(EV,"profiles.json","evidence"))
        local=read(paths["history/LOCAL"])
        ext=read(paths["history/EXT"])
        r.note("Keep the original routes and duties. Evaluate cost exemptions in isolation")
        dump(r.out/"relief.json",exemptions(costs,ext,local,d["model"],bridge))
        dump(r.out/"nonadditive.json",solo_comparison(ext,read(paths["history/buses"])))
        r.note("Reprice one day-point lot at a time, with fixed single-row occupancy")
        batches=evaluate(local,read(paths["local_buses"]),d["model"],d["profiles"],d["trucks"],audit)
        dump(r.private/"lots.json",batches,True)
        info=summarize(batches,d["trucks"])
        dump(r.out/"lots.json",info)
        r.note(str(info["cases"])+" fixed-lot vehicle checks, no search")


if __name__=="__main__":
    run()
