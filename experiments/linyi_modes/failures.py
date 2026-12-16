"""Trace every failed booking to its feasible cutoffs and the remaining capacities."""
from collections import Counter,defaultdict
from .archive import check
from .shared import DELAY
from .mirror import demand

def explain(model,raw,orders,vehicles,pools,result):
    groups=defaultdict(list)
    for b,(cut,g) in enumerate(model["calendars"]["paired"]):
        groups[g].append((b,cut))
    buses={v["bus"]:v for v in vehicles}
    copies=Counter((o["base"],o["arrival"]) for o in orders)
    residual=[]
    reasons=Counter()
    for o in orders:
        if o["status"]==1:
            continue
        if o["status"]!=6:
            raise ValueError("only FIFO timeout failures are supported")
        q=raw[o["i"]]
        log=[]
        for b,cut in groups[o["pool"]]:
            if q[0]<=cut<=q[1]-DELAY:
                idx=result["blocks"][b]
                if b not in buses:
                    raise ValueError("missing eligible bus in FIFO trace")
                bus=buses[b]
                check(0<=idx<len(raw) and (raw[idx][0],idx)<=(q[0],o["i"]),"unexplained stop")
                right=demand(raw[idx],False)
                free=[x-y for x,y in zip(bus["cap"],bus["load"],strict=True)]
                why=[label for label,w,u in zip(("weight","cube","count","work","length"),right,free,strict=True) if w>u]
                check(why,"no physical binding")
                reasons.update(why)
                log.append(dict(bus=b,cut=cut,blocked=idx,remaining=free,request=right,why=why,
                                sameTemplate=o["base"]==orders[idx]["base"]))
        residual.append(dict(i=o["i"],pool=pools[o["pool"]]["key"],day=o["day"],
            copies=copies[o["base"],o["arrival"]],risk=o["risk"],weight=q[3],mm3=q[4],eligible=log))
    return dict(missed=len(residual),sameSecondCopies=sum(a["copies"]>1 for a in residual),
                byRisk=dict(Counter(a["risk"] for a in residual)),demandCopyGroups=sum(n>1 for n in copies.values()),
                allTicketsInDuplicateGroups=sum(n for n in copies.values() if n>1),
                binding=dict(reasons),affectedPools=len({a["pool"] for a in residual})),residual
