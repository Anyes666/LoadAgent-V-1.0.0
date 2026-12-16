"""Post hoc accounting identity. Separate the value of extra entitlements from loading."""
from .archive import Run,check,dump,read
from .web import FILES,feed
from .tables import source


def isolate(outside,single,added,pair):
    a,b,c=[t["finance"] for t in (outside,single,added)]
    check(outside["n"]==single["n"]==added["n"] and not outside["own"] and not outside["baseTickets"]
          and not single["own"] and single["baseTickets"]==added["baseTickets"]
          and b["revenue"]==c["revenue"] and b["shifts"]==a["shifts"]==c["shifts"] and
          a["local"]["net"]==b["local"]["net"]==c["local"]["net"],"incomparable exposure")
    extra=b["revenue"]-a["revenue"]
    change={k:b["costs"][k]-v for k,v in a["costs"].items()}
    check(extra==b["base"]["baseNet"] and all(change[k]==0 for k in
            ("preWait","readyWait","postWait","salary","packing","price","transfer","topup")),"changed intake")
    base=extra-sum(change.values())
    total=base+pair["gain"]
    check(total==c["profit"]-a["profit"] and base==b["profit"]-a["profit"] and
          pair["gain"]==b["cost"]-c["cost"],"difference closure")
    s=added["supply"]
    def max_fee(n):
        return (c["profit"]-1)//n if c["profit"]>0 else None
    return dict(noOriginal=a["profit"],sameOriginal=b["profit"],withAdded=c["profit"],newRights=extra,
                extraCosts=change,rightsOnly=base,addOnly=pair["gain"],unpaired=total,
                sameDemandCost=b["cost"],costDeltaBillionths=pair["gain"]*10**9//b["cost"],
                ownTickets=added["own"],allTickets=added["n"],assumedServices=s["used"],
                externalTickets=s["tickets"],unverifiedPrior=s["requiredPrior"],buyerCanPay=c["profit"],
                maxFurtherFeePerService=max_fee(s["used"]),maxFurtherFeePerOutsourcedTicket=max_fee(s["tickets"]),
                feeSlope=single["supply"]["used"]-s["used"],ifBuyerMustFundAll=c["ifZeroPrior"])


def run():
    with Run("attribution","attribution",FILES+["attribution.py"],postHoc=True,original="H09") as r:
        x=source(r)
        check(x==read(feed(r)),"table identity")
        results={}
        for day,page in x["windows"].items():
            outside=read(r.old("receipts/"+day+"/summary.json"))["cases"]["EXT"]
            items=page["cases"]
            results[day]={k:isolate(outside,items[p["prior"]],items[k],p)
                          for k,p in page["pairs"].items()}
        dump(r.out/"identity.json",dict(evidence="POST_HOC_ACCOUNTING_ONLY",result=results))


if __name__=="__main__":
    run()
