"""Buyer and operator frontiers on *fixed* manifests. No increase in net revenue."""
from collections import Counter
from .archive import check
from .shared import GOAL, BILL
from .quotes import evaluate

def units(t):
    v,g,_=t["book"]
    return max(g*16000,5*v)

def bill(numerator,rate):
    a,b=rate
    return (2*numerator*a+b*BILL)//(2*b*BILL)

def bucket(rate,rows):
    return sum(bill(x,rate) for x in rows)

def break_even(sales,cost,bundles,high):
    """Max common whole-fen rate under a per-used-bus incremental cost floor."""
    def payment(q):
        return sum(max(b["extra_fen"],bucket((q,1),b["units"])) for b in bundles)
    if high is None or not bundles or sales-cost<=payment(0):
        return None
    lo,hi=0,high+1
    while hi-lo>1:
        mid=(hi+lo)//2
        if sales-cost>payment(mid):
            lo=mid
        else:
            hi=mid
    at=sales-cost-payment(lo)
    above=sales-cost-payment(hi)
    check(at>0>=above,"one-fen verification failed")
    return dict(maxRate=lo,netAt=at,netAbove=above)

def corridor(case,tickets,buses):
    sales=case["total"]["net"]
    cost=case["account"]["fixed"]
    pairs=[[units(tickets[i]) for i in v["ids"]] for v in buses]
    full={}
    slim={}
    # Existing base already meets both targets, break-even base, or opening a new whole vehicle.
    scenarios={"alreadyMeets":lambda v:GOAL,"zeroBase":lambda v:0,"newTrip":lambda v:-v["fullFee"]}
    if case["id"]=="R":
        scenarios["recordedBoth"]=lambda v:min(v["after"],v["diffAfter"])-v["inc"]
    for name,base in scenarios.items():
        book=[dict(units=u,base_margin_fen=base(v),extra_fen=v["extra"]) for u,v in zip(pairs,buses,strict=True)]
        x=evaluate(sales,cost,book,GOAL)
        if name=="alreadyMeets":
            slim["protectedGrid"]=break_even(sales,cost,book,x["buyer_max_rate_fen"])
        slim[name]={k:v for k,v in x.items() if k not in ("boundary_checks","seller_tight_bundle_indices")}
        slim[name]["tightCount"]=len(x["seller_tight_bundle_indices"])
        full[name]=x
    return slim,full

def common_floor(buses,room):
    """Least common minimum charge preventing incremental losses, and buyer maximum."""
    if not buses:
        return None
    price_counts=Counter(v["purchase"] for v in buses)
    def cost(minimum):
        return sum(max(x,minimum)*n for x,n in price_counts.items())
    need=max((v["extra"] for v in buses if v["extra"]>v["purchase"]),default=0)
    check(all(max(v["purchase"],need)>=v["extra"] for v in buses) and
          (not need or any(max(v["purchase"],need-1)<v["extra"] for v in buses)),"bad common minimum")
    answer=dict(sellerMinimum=need,netAtMinimum=room-cost(need),buyerMaximum=None,intersects=False)
    if room>cost(0):
        lo,hi=0,room//len(buses)+1
        while lo+1<hi:
            mid=(lo+hi)//2
            if cost(mid)<room:
                lo=mid
            else:
                hi=mid
        check(cost(lo)<room<=cost(lo+1),"minimum charge boundary")
        answer.update(buyerMaximum=lo,netAtBuyerMaximum=room-cost(lo),netAboveMaximum=room-cost(lo+1),
                      intersects=need<=lo)
    return answer

def stresses(case,tickets,buses,rates,rights):
    a=case["account"]
    income=case["total"]["net"]
    check(sum(t["net"] for t in tickets)==income,"income drift")
    capacities={b["bus"]:b for b in buses}
    test={f"{s}.{q}":rates[s]["purchase"]["billable"][q] for s,q in
          (("single","q25"),("single","q50"),("single","q75"),("legacy","q50"),("all","q50"))}
    test["single.carrier.q50"]=rates["single"]["carrier_requirement"]["billable"]["q50"]
    base=test["single.q50"]
    test["special25"]=base
    summary={}
    active=[(t["bus"],units(t),t["channel"]!="STANDARD",t["price"]) for t in tickets if t["status"]==1]
    for k,rate in test.items():
        totals=Counter()
        for b,u,special,px in active:
            value=bill(u,rate)
            if k=="special25" and special:
                value=(5*value+2)//4
            if k=="single.q50":
                check(px==value,"upstream quote drift")
            totals[b]+=value
        check(totals.keys()==capacities.keys(),"invoice without offer")
        given=sum(totals.values())
        diff={b:totals[b]-v["extra"] for b,v in capacities.items()}
        top=sum(max(-n,0) for n in diff.values())
        net=income-a["fixed"]-given
        summary[k]=dict(rate=rate,charge=given,short=sum(n<0 for n in diff.values()),shortFen=top,
                        buyer=net,protected=net-top,fullStaff=net-top+a["salary"]-a["fullRoster"])
    ref=summary["single.q50"]
    check(a["netProtected"]==ref["protected"] and case["pay"]["topup"]==ref["shortFen"],"top-up identity")
    # Derive, do not presume, what existing clients would need to contribute to each used vehicle.
    protected=sum(max(0,GOAL-max(0,v["inc"])) for v in buses)
    top=ref["shortFen"]
    n=len(active)
    gaps=[max(0,GOAL-max(0,v["inc"])) for v in buses]
    post=a["netProtected"]
    terms=dict(requiredPreexisting=protected,needsBase=sum(g>0 for g in gaps),
               protectedNonnegative=sum(v["inc"]+v["topup"]>=0 for v in buses),
               requiredBeforeAnyDeductions=sum(max(0,GOAL+v["fullFee"]-max(0,v["inc"])) for v in buses),
               maxPriorNeed=max(gaps,default=None),planPriceLosses=case["incrementalLoss"],topup=top,
               netAfterMinimum=post,fullStaff=post+a["salary"]-a["fullRoster"],
               grossAfterMinimum=a["gross"]-top,
               retentionFloorBps=(10000*(income-post))//income+1 if income else None,
               netAfterOnePct=post-(income+50)//100,netAfterFivePct=post-(income*5+50)//100,
               oneMoreFullPosition=post-(a["fullRoster"]-a["salary"])//(5 if case["id"] not in ("M3","C4I") else 1),
               perTicketHeadroom=(post-1)//n if post>0 and n else None,
               perCallHeadroom=(post-1)//len(buses) if post>0 and buses else None,
               perIdleHeadroom=(post-1)//rights if post>0 and rights>0 else None,
               idleRights=rights,allExternalConfirmed=False,preexistingVerified=None,actualSettlement=None)
    # Per-ticket floor against its own two-end labor, plus fixed vehicle costs at the bus level.
    protected_per_ticket=sum(max(sum(max(tickets[j]["price"],2*tickets[j]["work"]) for j in b["ids"]),
                                 b["extra"]) for b in buses)
    terms["ticketAndBusFloor"]=income-a["fixed"]-protected_per_ticket
    check(terms["protectedNonnegative"]==len(buses) and protected+top==case["pay"]["minBase"]
          and terms["ticketAndBusFloor"]<=post,"wrong minimum")
    return dict(terms=terms,prices=summary,fixedMinimum=common_floor(buses,a["beforeTransfer"]))
