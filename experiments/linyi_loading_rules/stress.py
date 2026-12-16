"""Incremental time only, relative to sending the same preloaded truck anyway."""
from .physical import need
from .cash import wait


def change(v,d,both,pct,fee):
    need(all(type(x) is int and x>=0 for x in (d,pct,fee)) and pct<=100 and
         type(both) is bool,"cost assumptions")
    s=v["service"]
    need(v["exit"]-v["call"]==s+1845 and v["refund"]>0,"original clock")
    w=39*(wait(1845+s+d)-wait(1845+s))
    station=(wait(s+d,6000)-wait(s,6000)+2*d) if both else 0
    refund=v["refund"]*pct//100
    extra=w+station+fee
    amount=v["combinedZero"]+refund-extra
    return dict(day=v["day"],seconds=d,refund=refund,cargo=w,terminal=station,
                full=amount,onTime=d<=min(v["localSlack"],v["baseSlack"]),
                handoverDelay=(2 if both else 1)*d,localSlack=v["localSlack"]-d,
                baseProxySlack=v["baseSlack"]-d,direct=v["directZero"]+refund-extra-2*d,
                balance=v["workProxy"]-extra-2*d)


def impact(visits,both,d,pct=100,fee=0):
    q=[change(v,d,both,pct,fee) for v in visits]
    def agg(k):
        return sum(a[k] for a in q)
    return dict(stage="both" if both else "origin",seconds=d,fee=fee,refundPct=pct,
        timely=all(a["onTime"] for a in q),closingDelay=q[0]["handoverDelay"],allFull=agg("full"),
        allDirect=agg("direct"),positive=sum(a["full"]>0 for a in q),minFull=min(a["full"] for a in q),
        lowest=min(a["balance"] for a in q),charged=agg("cargo")+agg("terminal"),refund=agg("refund"))


def steps(summary,anchors):
    trips=[dict(v,directZero=r["frozenDirectNoRefundFen"])
           for v,r in zip(summary["visits"],anchors["n2"],strict=True)]
    cuts=[]
    grid=[]
    for both in (False,True):
        base=impact(trips,both,0)
        need(len(trips)==5 and base["allFull"]==summary["frozen"]
             and impact(trips,both,0,0)["allFull"]==summary["zero"] and
             base["allDirect"]==anchors["feeLimits"]["frozenDirect"]["gainFen"],"N0 comparison")
        tests={"positive":lambda a:a["allFull"]>0,"each":lambda a:a["minFull"]>0,
               "direct":lambda a:a["allDirect"]>0,"balance":lambda a:a["lowest"]>=300000}
        caps={}
        # Complete integer check. Even origin labor alone overwhelms the individual balance by this point.
        for seconds in range(max(v["workProxy"]-300000 for v in trips)//2+2):
            current=impact(trips,both,seconds)
            for name,ok in tests.items():
                if name not in caps and not(ok(current) and current["timely"]):
                    need(seconds>0,"already excluded")
                    prev=impact(trips,both,seconds-1)
                    need(ok(prev) and prev["timely"],"edge")
                    caps[name]=dict(lastSeconds=seconds-1,before=prev,after=current)
            if len(caps)==len(tests):
                break
        need(set(caps)==set(tests),"incomplete threshold")
        caps["refundPercent"]=next(n for n in range(101) if impact(trips,both,0,n)["allFull"]>0)
        caps["everyPercent"]=next(n for n in range(101) if impact(trips,both,0,n)["minFull"]>0)
        caps["stage"]="both" if both else "origin"
        cuts.append(caps)
        for d in (0,60,120,300,600,900,1800):
            for pct in (0,50,75,100):
                grid.append(impact(trips,both,d,pct))
    return dict(bounds=cuts,grid=grid,visits=trips)


def common(a,b,mode,summary):
    marks=dict(common=0,lost=0,new=0,clearBoth=0,raised=0,removed=0,bothAlert=0,
               lessArea=0,moreArea=0,lessDepth=0,moreDepth=0,addedAlert=0,addedClear=0,
               lessMoney=0,moreMoney=0,sameMoney=0,loaded=0,moreDemand=0,lessDemand=0,
               code=mode["code"],old=mode["compare"])
    for x,y in zip(a,b,strict=True):
        need((x["group"],x["mm"])==(y["group"],y["mm"]),"alignment")
        okX=x["state"]=="OK"
        okY=y["state"]=="OK"
        marks["loaded"]+=okX
        if not okX:
            marks["lost"]+=okY
            continue
        p=x["geom"]
        danger=sum(p["pressure"][1:3])>0
        if not okY:
            marks["new"]+=1
            marks["addedAlert" if danger else "addedClear"]+=1
            continue
        q=y["geom"]
        earlier=sum(q["pressure"][1:3])>0
        marks["common"]+=1
        marks[("bothAlert" if earlier else "raised") if danger else ("removed" if earlier else "clearBoth")]+=1
        for name,key in (("Area","area"),("Depth","depth")):
            marks["less"+name]+=p[key]<q[key]
            marks["more"+name]+=p[key]>q[key]
        marks["moreDemand"]+=p["pressure"][6]>q["pressure"][6]
        marks["lessDemand"]+=p["pressure"][6]<q["pressure"][6]
        delta=x["money"]["save"]-y["money"]["save"]
        marks["moreMoney" if delta>0 else "lessMoney" if delta<0 else "sameMoney"]+=1
    need(all(marks[k]==summary[k] for k in ("common","new","lost")) and
         marks["common"]==sum(marks[k] for k in ("raised","removed","bothAlert","clearBoth")) and
         summary["uprightAlert"]+summary["criticalOnly"]==marks["raised"]+marks["bothAlert"]+marks["addedAlert"],
         "activity transition")
    return marks
