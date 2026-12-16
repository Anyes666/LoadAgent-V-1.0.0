"""Window-specific and daily per-pool rights. Count shortages on an unchanged manifest."""
from collections import Counter,defaultdict
from .archive import Run,read,dump,check,HERE
from .data import S,D,DAYS,resources,rows
from .shared import GOAL

def rank(used,pools):
    byday=Counter()
    window=Counter()
    daymax=Counter()
    slotmax=Counter()
    held=Counter()
    blocked=[]
    day_short=slot_short=overlap=0
    for group in sorted(used,key=lambda v:(v["cut"],v["bus"])):
        g,t=group["pool"],group["cut"]
        d=t//86400
        cap=pools[g]["quota"]+1
        byday[d,g]+=1
        window[t,g]+=1
        daymax[g]=max(daymax[g],byday[d,g])
        slotmax[g]=max(slotmax[g],window[t,g])
        x=window[t,g]>cap
        y=byday[d,g]>2*cap
        slot_short+=int(x)
        day_short+=int(y)
        overlap+=int(x and y)
        # Only successful calls consume a daily right. Rejecting a call consumes no daily right.
        if x or held[d,g]>=2*cap:
            blocked.append(dict(bus=group["bus"],cut=t,pool=g,reason="cut" if x else "day",
              slotRank=window[t,g],dayRank=byday[d,g],dayUsed=held[d,g],ids=group["ids"],net=group["net"]))
        else:
            held[d,g]+=1
    active=defaultdict(int)
    for (t,g),n in window.items():
        active[t//86400,g]+=min(n,pools[g]["quota"]+1)
    minimum=sum(n-min(2*(pools[g]["quota"]+1),active[d,g]) for (d,g),n in byday.items())
    check(minimum==len(blocked) and len(used)==sum(held.values())+minimum,"non-additive quota")
    targets=[dict(pool=g,peakDay=daymax[g],peakCut=slotmax[g],slots=pools[g]["quota"]+1) for g in sorted(daymax)]
    return dict(used=len(used),dailyShort=day_short,slotShort=slot_short,overlapRanks=overlap,
             combinedShort=len(blocked),noReuseShort=day_short+slot_short-overlap,
             affectedTickets=sum(len(a["ids"]) for a in blocked),affectedNet=sum(t["net"] for t in blocked),
             affectedPools=len({a["pool"] for a in blocked}),dayEnvelope=sum(daymax.values()),
             slotEnvelope=sum(slotmax.values())),dict(blocked=blocked,targets=targets)

def run(exposure):
    with Run("rights","rights "+exposure,[*D,"rights.py"],exposure=exposure,role="posthoc unchanged manifests") as r:
        cases,cert,risk,spec=resources(r)
        previous=read(r.get(exposure,"exposure.json","exposure"))
        pools=read(r.get(S["inputs"],"pools.json"))
        summaries={}
        for k in ("C4E","C4I"):
            for d in DAYS:
                label=f"{d}_{k}"
                tickets,used=rows(r,label)
                a,b=rank(used,pools)
                check(a["slotShort"]==cert["contract"][label]["overPool"]==previous[label]["totals"]["ALL"]["over"]
                      and a["slotEnvelope"]==previous[label]["peakByPoolSum"],"quota compatibility")
                a["conditionalRightUnitsPerDay"]=spec["slotsPerDay"]["reserve"]
                a["activeDates"]=previous[label]["activeDates"]
                a["couldFitEnvelope"]=a["dayEnvelope"]<=a["conditionalRightUnitsPerDay"] and a["slotEnvelope"]*2<=a["conditionalRightUnitsPerDay"]
                a["affectedChannel"]=dict(Counter(tickets[i]["channel"] for line in b["blocked"] for i in line["ids"]))
                a["requiresExternalCustomers"]=sum(v["inc"]<GOAL for v in used)
                check(a["requiresExternalCustomers"]==risk["terms"][label]["terms"]["needsBase"],"target denominator")
                dump(r.private/f"quota/{label}.json",b,True)
                summaries[label]=a
        dump(r.out/"rights.json",summaries)

if __name__=="__main__":
    import sys
    run(sys.argv[1])
