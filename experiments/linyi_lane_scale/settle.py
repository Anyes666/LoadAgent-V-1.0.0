"""Reconcile EXT, N0 and N2. No changes to the dispatch stream."""
import subprocess
import sys
from .archive import ROOT,Run,check,dump
from .mechanics import DAY,DUE,check_source,ceil
from .inputs import sources
from .slotbook import audit
from .backup import analyze

CE="RUN_20261216_094614_census"
C_SHA="bf37240fa5476275668c1440b0c07511e676f0579cebe5c27743689e48968c76"


def upstream(r,tag,sha,mode,used=()):
    """Prior source snapshots can include unrelated agents' WIP. Bind the executed units only."""
    m=r.seal(tag,sha,mode,sources=False)
    for name in used:
        k="experiments/linyi_lane_scale/"+name
        check(m["source_hashes"][k]==r.m["source_hashes"][k],"upstream source drift "+name)


def charges(data,book):
    out=[]
    ext,buses=data["history/EXT"],data["history/buses"]
    n,d=data["rate"]
    def booked(pct):
        den=3200000000*d*100
        cost=0
        for b in buses:
            detail=sum((2*max(ext[i]["cube"],3200*ext[i]["grams"])*n*pct+den)//(2*den)
                       for i in b["ids"])
            cost+=max(b["extra"],detail)
        return cost
    for p in data["design"]["pricePct"]:
        fee=booked(p)
        out.append(dict(percent=p,slotPaidFen=fee,
                        profitFen=book["profitFen"]+book["slotPaidFen"]-fee))
    check(out[2]["slotPaidFen"]==book["slotPaidFen"],"same-pricing book")
    return out


def turnaround(data):
    rows=[]
    for policy in ("N0","N2"):
        trips=data["own/"+policy]
        for z in trips:
            hold=z["free"]-z["call"]
            check(z["exit"]-z["call"]==2260+z["load"] and z["terminalS"]==415+z["load"]+z["baseWork"]
                  and z["free"]==z["exit"]+max(DUE,2*z["road"]+z["terminalS"])
                  and z["A"]==z["baseNet"]+sum(data["history/EXT"][i]["net"] for i in z["ids"])-z["fee"]
                  and z["B"]==z["A"]-z["residual"] and z["ownB"]==z["B"]-z["extra"],"H09")
            required=[ceil(hold,k*DAY) for k in data["design"]["headwayDays"]]
            rows.append(dict(mode=policy,callDay=z["call"]//DAY+1,holdS=hold,truckCounts=required,
                dailyCap30=2*(30//required[0])+min(2,30%required[0]),
                A=z["A"],Bproxy=z["B"],work=z["ownB"],workHeadroom=z["ownB"]-300000,
                feeCeiling=z["fee"]+z["ownB"]-300000,slotCost=z["fee"],historicalB=None))
    return rows


def compute(data):
    check_source(data)
    ext,buses=data["history/EXT"],data["history/buses"]
    s=audit(ext,buses,data["rate"],data["labels"],data["model"]["stream"])
    book=s["totals"]
    old=data["receipts/anchors"]["ext"]
    for k in old.keys()-{"localAttempt","matched"}:
        check(old[k]==book[k],"reconciled bill "+k)
    for key,size in (("lane",12),("stop",24)):
        check(len(s[key])==size,"slot groups")
        for k in ("localTickets","buses","revenueFen","slotPaidFen","otherVariableFen",
                  "fixedShort","fixedTickets","classShort","externalOverlapUpperFen"):
            check(sum(z[k] for z in s[key].values())==book[k],"sums "+k)
    s["sensitivity"]=charges(data,book)
    pub,detail=analyze(ext,buses,data["matches"],data["own/N0"],data["own/N2"],data["rate"],
                       data["receipts/purchase"],data["receipts/delay"],data["design"]["backup"])
    pub["turnaround"]=turnaround(data)
    pub["lagToCall"]=[x["callS"]-x["extExitS"] for x in detail["visits"]]
    check(min(pub["lagToCall"])>0,"timing gap")
    pub["prior"]={k:data["receipts/purchase"][k] for k in
                  ("frozen","zero","fullChange","slotProfit","fullProfit","mixEffect","extraTrucks")}
    pub["fill"]=data["receipts/purchase"]["byFill"]["P"]
    pub["full"]=old["matched"]
    return s,pub,detail


def main():
    tests=[ROOT/("tests/test_linyi_lane_scale_"+k+".py") for k in ("slotbook","backup")]
    with Run("ledger","settle",extra=tests,notice="advance reservation only") as r:
        upstream(r,CE,C_SHA,"census",["scale.py","census.py","mechanics.py","inputs.py"])
        for t in tests:
            with (r.out/(t.stem+".log")).open("xb") as f:
                subprocess.run([sys.executable,"-B","-X","utf8","-m","unittest","discover","-s","tests",
                                "-p",t.name,"-v"],cwd=ROOT,stdout=f,stderr=subprocess.STDOUT,check=True,timeout=70)
        r.note("Original slot bills and price exposure. Rebooking timing after a failed commitment.")
        s,pub,priv=compute(sources(r))
        dump(r.out/"ledger.json",s)
        dump(r.out/"reserved.json",pub)
        dump(r.private/"visits.json",priv)
        r.note("Reconciled network account and conditional cost boundaries")


if __name__=="__main__":
    main()
