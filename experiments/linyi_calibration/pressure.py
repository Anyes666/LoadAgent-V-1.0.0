"""Descriptive admission pressure, cutoff conservation and unpriced idle-time exposure."""
import sys
from collections import Counter,defaultdict
from . import review
from .accounts import stats,DAY
from .pack import ceil
from .flow import space
from .evidence import DATA
from .archive import Run,read,dump,check

def duration(events,end,cap):
    """Piecewise-constant occupied vector. Same-second release before admission."""
    value=[0]*3
    mx=[0]*3
    t=full=high=0
    area=[0]*3
    for at,sign,load in sorted(events):
        if at>t:
            if any(v==m for v,m in zip(value,cap)):
                full+=at-t
            if any(v*100>=m*90 for v,m in zip(value,cap)):
                high+=at-t
            for i,x in enumerate(value):
                area[i]+=x*(at-t)
        for i,x in enumerate(load):
            value[i]+=sign*x
            mx[i]=max(mx[i],value[i])
            check(0<=value[i]<=cap[i],"zone occupancy")
        t=at
    check(not any(value) and t<=end and full<=high<=end,"zone release")
    return dict(seconds=area,peak=mx,fullSeconds=full,over90Seconds=high)

def price_limit(invoices,remaining):
    """Highest integer basis point surcharge giving a strictly positive listed contribution."""
    check(all(x>=0 for x in invoices) and sum(invoices)>0 and remaining>0,"exposure")
    def fee(bps):return sum((x*bps+5000)//10000 for x in invoices)
    lo,hi=0,10000
    while fee(hi)<remaining:
        hi*=2
    while hi>lo+1:
        mid=(lo+hi)//2
        if fee(mid)<remaining:lo=mid
        else:hi=mid
    return dict(lastPositiveBp=lo,netFen=remaining-fee(lo),nextFen=remaining-fee(hi))

def pressure(s,ledger,events,model,arm,waitRate):
    n=s["n"]
    check(n==len(events)==len(ledger) and s["own"]==0,"closed replay")
    zones=defaultdict(list)
    def hold(name,a,b,load):
        check(a<b,"positive residence")
        zones[name].extend([(a,1,load),(b,-1,load)])
    daycounts=[]
    for i in range(s["days"]+1):
        daycounts.append(Counter())
    waits=defaultdict(list)
    spans=Counter()
    extra=Counter()
    entry=Counter()
    exposure=Counter()
    special=[]
    h=s["days"]*DAY
    def book(key,sec):
        if sec<h:daycounts[sec//DAY][key]+=1
    seen=Counter()
    for a,record,(arr,idx) in zip(ledger,events,model["stream"][:n],strict=True):
        r,call,end,trip,slot,*start=record
        plan=arm["plans"][idx]
        admitted=start[0]
        seen[slot]+=1
        handoff=a["originRelease"]
        book("inflow",arr)
        book("started",admitted)
        book("scanned",a["scan"])
        book("released",handoff)
        book("exits",end)
        if admitted>arr:
            hold("YARD_WAIT",arr,admitted,[0,0,1])
        z=plan["zone"]
        finish=handoff
        if plan["bulk"]:
            finish=start[-6]
            hold("FLOOR",finish,handoff,space(plan["floor"]))
        if z=="WAIT":
            hold("WAIT",start[3],finish,space(plan["raw"]))
            finish=start[3]
        hold("ISO" if z=="ISO" else "IN",admitted,finish,space(plan["raw"]))
        entry[plan["jobs"][2]["op"]]+=1
        entry["EXAM"]+=int(z!="IN")
        if a["route"] in ("RISK","SPECIAL"):special.append(a["transport"])
        check(start[-1]==call and end==a["exit"] and trip<0,"purchase")
        last=arr
        for b,j in zip(start,plan["jobs"],strict=True):
            dt=b-last
            check(dt>=0,"task order")
            waits[j["op"]].append(dt)
            last=b+j["seconds"]
        check(last==handoff,"end")
        daycounts[arr//DAY]["queueSeconds"]+=admitted-arr
        spans["preUnload"]+=admitted-arr
        spans["postHandoff"]+=end-handoff
        extra["preUnloadFen"]+=ceil((admitted-arr)*waitRate,3600)
        extra["postHandoffFen"]+=ceil((end-handoff)*waitRate,3600)
        exposure["endAfter48"]+=int(a["proxy"]-a["scan"]>172800)
        exposure["endAfter72"]+=int(a["proxy"]-a["scan"]>259200)
        exposure["endAfter96"]+=int(a["proxy"]-a["scan"]>345600)
    work=s["work"]
    staff=s["account"]["finances"]
    span=max(h,s["last"])
    results={}
    for k in ("IN","WAIT","FLOOR","ISO","YARD_WAIT"):
        ref=work["zones"].get(k)
        cap=ref["limit"] if ref else [1,1,n]
        y=duration(zones[k],span,cap)
        if ref:
            check(y["seconds"]==ref["seconds"] and y["peak"]==ref["peak"],"area reconciliation")
        results[k]=y
    cumulative=Counter()
    daily=[]
    for i,b in enumerate(daycounts[:-1]):
        cumulative.update(b)
        daily.append(dict(day=i+1,inflow=b["inflow"],started=b["started"],scanned=b["scanned"],exits=b["exits"],
                          beforeUnload=cumulative["inflow"]-cumulative["started"],
                          inWarehouse=cumulative["started"]-cumulative["released"],
                          pendingOffsite=cumulative["released"]-cumulative["exits"],
                          unshipped=cumulative["inflow"]-cumulative["exits"],
                          waitForIntakeSeconds=b["queueSeconds"]))
    check(all(x["beforeUnload"]+x["inWarehouse"]+x["pendingOffsite"]==x["unshipped"] for x in daily)
          and n-cumulative["exits"]==n-s["account"]["totals"]["departedInHorizon"],"daily conservation")
    check(all(sum(v)==s["account"]["waitS"][k] for k,v in waits.items()),"wait tie")
    total=staff["netRosterFen"]
    counted=work["hand"]
    return dict(jobs={k:stats(v) for k,v in waits.items()},daily=daily,zones=results,
           entries=entry,times=spans,span=span,slotsAtTicketCap=sum(x==counted["limit"][2] for x in seen.values()),
           laborByRole={k:work["pools"][k] for k in staff["roles"]},
           waitSensitivity=dict(**extra,remainingFen=total-sum(extra.values()),rate=waitRate),
           exposure=exposure,terminalAfterScan=stats([a["proxy"]-a["scan"] for a in ledger]),
           surchargeLimit=price_limit(special,total))

def run(confirm,screen):
    args=f"{confirm} {screen}"
    with Run("pressure","pressure "+args,review.DEPS+["pressure.py","screening.md"],
             parameters="D2 / no rescheduling / extra waiting charge only a sensitivity") as r:
        p,v,m=r.source(confirm,"confirmation",["summary.json"])
        _,t,_=r.source(screen,"screen",["model.json"])
        pay,_,_=r.anchor(DATA,["economics.json"])
        wait=read(pay/"economics.json")["freight_wait_fen_per_ticket_hour"]
        model=read(t/"model.json")
        check(m["data_hash"][screen]==r.m["data_hash"][screen],"unmatched screen")
        cases=read(p/"summary.json")["cases"]
        output={}
        current=""
        for code,case in cases.items():
            if current!=case["native"]:
                current=case["native"]
                _,data,_=review.pull(r,current,"corrected")
                check(m["data_hash"][current]==r.m["data_hash"][current],"window")
                r.note("Area and waiting exposure "+str(case["days"])+" days")
            key=case["id"]
            arm,=[x for x in model["scenarios"] if x["id"]==key]
            name=code+".json"
            raw=read(r.pin(name,v/name,m["private_hashes"][name]))
            output[code]=pressure(case,raw["ledger"],data[key]["events"],model,arm,wait)
        dump(r.out/"pressure.json",dict(cases=output,source=confirm,optimization=False))

if __name__=="__main__":
    run(*sys.argv[1:])
