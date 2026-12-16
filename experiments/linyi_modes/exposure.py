"""Measure concentration, external dependence and commercial failure boundaries without rescheduling."""
from collections import defaultdict,Counter
from .data import D,S,resources,rows,source,DAYS
from .shared import GOAL,ceildiv
from .archive import Run,read,dump,check,HERE
from .tariff import units,bill
from . import witness,failures

def exposures(cases,orders,buses,pools,rate):
    requested=Counter()
    pools_used=defaultdict(Counter)
    excess=[]
    movements=defaultdict(Counter)
    stats=defaultdict(Counter)
    for v in buses:
        p=pools[v["pool"]]
        cell=v["cut"],v["pool"]
        requested[cell]+=1
        rest=requested[cell]>p["quota"]+1
        parts=[orders[i] for i in v["ids"]]
        category=parts[0]["channel"]
        block=category if category!="ISO" else parts[0]["risk"]
        check(all(t["channel"]==category for t in parts) and block==p["key"].split("/")[1],"service mismatch")
        record=dict(buses=1,n=v["load"][2],net=v["net"],price=v["purchase"],topup=v["topup"],
            over=int(rest),overTickets=len(parts)*int(rest),oldG=p["oldG"],oldV=p["oldV"],
            assignedG=v["load"][0],assignedV=v["load"][1],eligibleIncome=v["net"]*int(rest),
            addedSpend=(v["purchase"]+v["topup"])*int(rest),lessThanTarget=int(v["inc"]<GOAL),
            minOriginal=max(0,GOAL-max(0,v["inc"])),single=int(len(parts)==1),
            aggregatedRate=bill(max(v["load"][0]*16000,5*v["load"][1]),rate))
        for k in ("ALL",category):
            stats[k].update(record)
        movements[v["cut"]//86400].update(record)
        pools_used[v["pool"]][v["cut"]]+=1
        if rest:
            excess.append(dict(bus=v["bus"],cut=v["cut"],departure=v["departure"],pool=p["key"],
              available=p["quota"]+1,sequence=requested[cell],ids=v["ids"],net=v["net"],
              purchase=v["purchase"],extra=v["topup"],risk=block))
    # Retrospective demand envelopes cannot be substituted for an ex-ante quote.
    maxima=[dict(pool=pools[k]["key"],peak=max(z.values()),windows=len(z),used=sum(z.values()),
                 authorization=pools[k]["quota"]+1) for k,z in sorted(pools_used.items())]
    stats={k:dict(v) for k,v in stats.items()}
    a=stats["ALL"]
    check(a["n"]==len(orders) and a["buses"]==len(buses) and a["net"]==cases["total"]["net"]
          and a["price"]+a["topup"]==cases["total"]["price"]+cases["pay"]["topup"],"exposure drift")
    return dict(totals=stats,overByService=dict(Counter(v["risk"] for v in excess)),
           peakByPoolSum=sum(z["peak"] for z in maxima),activeDates=len(movements),
           daysWithLack=sum(z["over"]>0 for z in movements.values()),
           nTargetLookups=sum(z["peak"]>z["authorization"] for z in maxima),
           maxDaily=max(z["buses"] for z in movements.values())),dict(excess=excess,
           obligations=sorted([dict(day=k,**v) for k,v in movements.items()],key=lambda x:x["day"]),maxima=maxima)

def run():
    with Run("exposure","exposure",[*D,"exposure.py","failures.py","witness.py","tariff.py","quotes.py",
             "mirror.py","replay.json"],sources=S,scope="no_new_assignment") as r:
        cases,supp,risk,design=resources(r)
        pools=read(r.get(S["inputs"],"pools.json"))
        rate=read(r.get(S["accounts"],"summary.json"))["rate"]
        output={}
        for d in DAYS:
            for method in ("C4E","C4I"):
                label=f"{d}_{method}"
                tickets,vehicles=rows(r,label)
                item,trace=exposures(cases[label],tickets,vehicles,pools,rate)
                contract=supp["contract"][label]
                checks=witness.contract([(v["cut"],v["pool"]) for v in vehicles],pools,design)
                check(checks==contract and item["totals"]["ALL"]["over"]==contract["overPool"]
                      and item["totals"]["ALL"]["minOriginal"]==risk["terms"][label]["terms"]["requiredPreexisting"],
                      "capacity or price check")
                output[label]=item
                dump(r.private/f"contracts/{label}.json",trace,True)
            # Recheck the explanatory routine against the sealed schedule after added input guards.
            m=read(r.get(S["inputs"],f"model{d}.json"))
            label=f"{d}_A"
            orders,buses=rows(r,label)
            name=read(HERE/"calendar.json")["native"][str(d)]
            path=read(r.get(name,"compare.json"))["run"]
            result=read(r.get(name,path+"/result.json"))["A"]
            agg,log=failures.explain(m,m["layers"]["EXT"],orders,buses,pools,result)
            check(agg==supp["misses"][label] and log==read(r.get(S["certify"],f"misses/{label}.json")),"FIFO observations drift")
        dump(r.out/"exposure.json",output)
if __name__=="__main__":
    run()
