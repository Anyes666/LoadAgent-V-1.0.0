"""Independent replay and conservation checks. Run only against sealed AnyLogic batches."""
import argparse
from collections import Counter
from fractions import Fraction
from math import ceil
from experiments.linyi_warehouse import ple
from .archive import DESIGN, HERE, Run, STUDY, check, dump, read, digest, old, canonical
from . import audit, native, scale

DEPS=native.DEPS+["review.py","audit.py","loading.py","scale.py","economics.py","decisions.py","capacity.py"]


def pressure(data):
    use=Counter()
    padded=0
    zones=Counter()
    for _,k in data["stream"]:
        b=data["templates"][k]
        for duration,roles in b["blocks"]:
            for name in roles:
                use[name]+=duration
        if b["send"]:
            padded+=sum((u["mm"][0]+50)*(u["mm"][1]+50) for u in b["units"])
        zones["direct" if b["send"] else "handover"]+=1
    # Relaxations. No docks, replenishment, vehicle response or destination separation.
    cap=lambda f:(f["mm"][0]-250)*(f["door_mm"][0]-50)
    horizons=data["horizon"]
    resources=[f for f in data["fleet"] for _ in range(f["quantity"])]
    maxday=max(cap(f) for f in resources)
    supply=sum(cap(f)*(1+(horizons-1)//f["turn_s"]) for f in resources)
    return dict(orders=len(data["stream"]),**zones,padded_mm2=padded,perVisitUpper_mm2=maxday,
         departuresLower=ceil(padded/maxday),floorSupplyUpper_mm2=supply,
         minimumPriceFen=ceil(min(Fraction(padded*(f["slot_cost_fen"] if f["source"]=="SLOT" else f["cost_fen"]),cap(f))
                                 for f in resources)),
         optimisticSupplyPerDay_mm2=sum(cap(f)*86400//f["turn_s"] for f in resources),
         blockHoursRatio={k:use[k]/(horizons*data["pools"][k]) for k in sorted(use)})


def run(ident,names):
    with Run("review","review "+" ".join([ident,*names]),DEPS,inputs=ident,native=names) as r:
        frozen=read(r.pin("preflight",STUDY/"inputs/correction.json"))
        r.pin("reference",scale.REFERENCE,scale.REFERENCE_SHA256)
        _,v,m=r.source(ident,"inputs",["model.json","orders.json","templates.json","road_posthoc.json",
                                      "dataset.json","vehicles.json","economics.json","pieces.json"])
        check(r.m["data_hash"][ident]==frozen["manifest"] and
              all(digest(HERE/f)==h for f,h in frozen["sources"].items()),"changed preregistration")
        bills,orders,roads=map(lambda key:read(v/(key+".json")),("templates","orders","road_posthoc"))
        tail=read(old.WH/"scenario.json")["downstream"]
        r.note("Static necessary conditions, fixed CHECK and order support")
        diagnosis=scale.diagnose(bills,read(v/"model.json")["fleet"])
        dump(r.out/"scale.json",diagnosis)
        prefixes={}
        metrics={}
        for days,name in zip(DESIGN["days"],names,strict=True):
            pub,priv,meta=r.source(name,"native",["engine.json"])
            info=read(pub/"engine.json")
            check(info["inputs"]==ident and info["days"]==days and
                  all(r.m["source_hashes"][k]==h for k,h in meta["source_hashes"].items()),"mixed native build")
            for f,h in meta["private_hashes"].items():
                r.pin(name+"/"+f,priv/f,h)
            payload=native.scenario(v,days)
            r.note(f"Verify PLE identifiers, clocks and shared demand d{days}")
            actual=priv/info["run"]
            ple._verify(actual,*ple._embedded(priv/info["model"]))
            reference=native.project(r.private/"rebuild"/str(days),payload)
            check(digest(reference)==digest(priv/info["model"]), "embedded model drift")
            results,clocks=read(actual/"result.json"),read(actual/"clock.json")
            demand=orders[:len(payload["stream"])]
            cost=pressure(payload)
            dump(r.out/f"pressure_{days}.json",cost)
            check(canonical(demand)==canonical([o for o in orders if o["day"]<days]),"window membership")
            for arm in results:
                key=f"{days}_{arm}"
                r.note("Check resources, decisions, placement and fees "+key)
                stats,lines,trips=audit.run_arm(payload,bills,demand,roads,tail,arm,results[arm],clocks[arm])
                for n,h in stats["prefixes"].items():
                    check(prefixes.setdefault((n,arm),h)==h,"noncausal prefix "+key)
                dump(r.private/(key+"_orders.json"),lines,True)
                dump(r.private/(key+"_trips.json"),trips,True)
                dump(r.out/(key+".json"),stats)
                metrics[key]={k:stats[k] for k in ("arm","days","total","sent","punctual","arrival48",
                    "handed","last","trips","ticks","disposition","cut","tripStats","times","sums","decision")}
                del lines,trips
            del results,clocks
        check(len(prefixes)==len(metrics)==12,"missing cases")
        dump(r.out/"summary.json",dict(cases=metrics,days=DESIGN["days"],baseline=ident,experiments=names,
             nativeIntegrity="PASS",accounting="PASS",decisionReplay="PASS",samePrefixes="PASS",runs=12,
             serviceVerified=False,profitVerified=False,realDispatch=False,optimization=False))


if __name__=="__main__":
    a=argparse.ArgumentParser()
    a.add_argument("inputs")
    a.add_argument("native",nargs=3)
    args=a.parse_args()
    run(args.inputs,args.native)
