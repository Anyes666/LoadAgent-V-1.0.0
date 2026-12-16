"""Cohort endpoint and as-of counts. No use of travel proxies in the native decision clock."""
from collections import defaultdict
from .archive import Run,read,dump,check
from .data import resources,rows,S,D,DAYS
from .ledger import dist
from .shared import LAYOUT

def snapshots(tickets,road,now):
    service=[t for t in tickets if t["status"]==1]
    known=[t for t in service if t["etaProxy"] is not None]
    check(all(t["etaProxy"]==t["exit"]+road[t["point"]]["seconds"] and t["receipt"] is None for t in known),"proxy mismatch")
    dep=[t for t in service if t["exit"]<=now]
    done=[t for t in known if t["etaProxy"]<=now]
    return dict(t=now,n=len(tickets),released=sum(t["handover"] is not None and t["handover"]<=now for t in tickets),
        departed=len(dep),proxyArrived=len(done),awaitingDeparture=len(tickets)-len(dep),
        noProxy=sum(t["etaProxy"] is None for t in dep),notArrived=sum(t["etaProxy"] is not None and t["etaProxy"]>now for t in dep),
        laterDeparture=len(service)-len(dep),neverLeft=len(tickets)-len(service),netAllIssued=sum(t["net"] for t in service),
        netAlreadyDeparted=sum(t["net"] for t in dep),netAlreadyAtProxy=sum(t["net"] for t in done),
        thin=sum(road[t["point"]]["pairs"]<=2 for t in known),
        deadlineDepart=sum(t["exit"]<=t["limit"] for t in service),
        proxyWithin={h:sum(t["etaProxy"]-t["scan"]<=3600*h for t in known) for h in [48,72,96,120]},
        scanToArrival=dist(t["etaProxy"]-t["scan"] for t in known),
        actualReceipt=None,verifiedRevenue=None)

def run():
    with Run("cutoff","cutoff",[*D,"ledger.py","cutoff.py","mirror.py",*LAYOUT],
             rule="inclusive as-of / post-hoc only") as r:
        cases,extra,risk,_=resources(r)
        road=read(r.frozen("统一实验数据集/road_posthoc.json"))
        output=dict(cases={},stops=len(road),oneRecord=sum(k["pairs"]==1 for k in road.values()),
                    twoRecords=sum(k["pairs"]==2 for k in road.values()))
        for d in DAYS:
            for mode in ("M2","C4E","C4I"):
                label=f"{d}_{mode}"
                tickets,_=rows(r,label)
                snap=snapshots(tickets,road,d*86400)
                check(snap["proxyWithin"][48]==cases[label]["proxy48"] and
                    snap["netAllIssued"]==cases[label]["total"]["net"] and
                    snap["proxyArrived"]+snap["notArrived"]+snap["noProxy"]==snap["departed"],"as-of flow")
                output["cases"][label]=snap
                if mode=="C4E":
                    grouped=defaultdict(list)
                    for x in tickets:
                        grouped[x["point"]].append(x)
                    dump(r.private/f"{d}_points.json",{k:dict(**snapshots(g,road,d*86400),pairs=road[k]["pairs"],
                         proxyS=road[k]["seconds"]) for k,g in sorted(grouped.items())})
        dump(r.out/"asof.json",output)

if __name__=="__main__":
    run()
