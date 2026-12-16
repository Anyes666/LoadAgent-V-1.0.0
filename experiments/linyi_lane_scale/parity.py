"""Same-obligation expenditure comparisons, independent of any decision rule."""
from fractions import Fraction
from .archive import check
from .mechanics import TARGET,CHARGE,ceil


def interval(g,v,n,rate):
    """Lower/upper bounds include up to half a fen of rounding per bill."""
    check(min(g,v,n,*rate)>0,"charge inputs")
    a,b=rate
    lower=max(3200*g,v)
    upper=3200*g+v
    lo=ceil(2*lower*a-n*CHARGE*b,2*CHARGE*b)
    hi=(2*upper*a+n*CHARGE*b)//(2*CHARGE*b)
    return dict(rawMin=lower,rawMax=upper,minList=max(0,lo),maxList=hi)


def parity(cost,retained,outcomes):
    """Price per base shipment, a constant quote across five otherwise identical commitments."""
    check(cost>=retained and outcomes and all(type(x) is int for x in outcomes),"quote inputs")
    n=len(outcomes)
    total=n*(cost-retained)-sum(outcomes)
    return dict(equalSum=total,rateAtParity=[total,n],firstStrict=total//n+1,
                everyStrict=cost-retained-min(outcomes)+1)


def pricing(d,ext,book,details,inventory):
    n0=d["own/N0"]
    check(len(n0)==5 and len({(q["baseRawG"],q["baseRawV"],q["baseNet"],q["baseTickets"],
          q["residual"],q["ownB"],q["dockLabor"],q["fee"]) for q in n0})==1,"same base")
    one=n0[0]
    net,n,g,v,r=[one[k] for k in ("baseNet","baseTickets","baseRawG","baseRawV","residual")]
    check((n,g,v,net,r)==(38,34720000,95550000000,1200000,53720),"source")
    cost=one["fee"]+r+sum(one[k] for k in ("baseWait","vehicleWait","unloadLabor","stopWait"))
    check(net-cost==one["ownB"]+one["dockLabor"] and
          book["prior"]["slotProfit"]-ext["totals"]["profitFen"]==5*(net-cost),"payroll cancellation")
    lim=interval(g,v,n,d["rate"])
    result=dict(net=net,rawG=g,rawV=v,bills=n,residual=r,cashCost=cost,addedCash=net-cost,
           workBalance=one["ownB"],dock=one["dockLabor"],price=one["fee"],
           A=one["A"],Bproxy=one["B"],observedB=one["originalMargin"],
           feeMaxA=net-TARGET,feeMaxB=net-r-TARGET,feeMaxWorked=one["ownB"]+one["fee"]-TARGET,
           minOwnNetA=one["fee"]+TARGET,minOwnNetB=one["fee"]+r+TARGET,
           minOwnNetWorked=net-one["ownB"]+TARGET,interval=lim,
           externalOffer=None,actualDecision=None,rate=d["rate"])
    comparisons=[]
    patterns=[("N0",[0]*5)]
    for pct in (0,100):
        patterns.append((f"N2_{pct}",[q["gainFen"] for q in details["success"]
                           if q["refundPct"]==pct and q["extraEachEndS"]==0]))
    for mode in ("SHARED","SOLO"):
        patterns.append((mode,[q["gainFen"] for q in details["failure"]
                       if q["refundPct"]==100 and q["noticeLagS"]==0 and q["mode"]==mode]))
    for policy,amounts in patterns:
        check(len(amounts)==5,"held base")
        for retained in (0,r):
            comparisons.append(dict(policy=policy,retained=retained,localGain=sum(amounts),
                **parity(cost,retained,amounts),cash3000AtBuyer=net-retained-TARGET))
    result["quotes"]=comparisons
    exposures=[]
    for retained in (0,r):
        for transfer in (0,2000):
            other=retained+n*transfer
            gap=cost-other
            a,b=d["rate"]
            # A sufficient condition for more expensive procurement despite rounding.
            x=Fraction((2*gap+n)*b,2*a)
            fn=Fraction((2*gap+n)*CHARGE,2*lim["rawMin"])
            exposures.append(dict(retained=retained,transferPerBill=transfer,other=other,
                   minExpense=lim["minList"]+other,lowerSavings=lim["minList"]+other-cost,
                   sufficientIfQAbove=[x.numerator,x.denominator],sufficientRateFen=fn.numerator//fn.denominator+1,
                   artificial=[dict(buy=z["listFen"]+other,selfSaving=z["listFen"]-gap)
                               for z in inventory["artificial"]]))
    result["charging"]=exposures
    return result
