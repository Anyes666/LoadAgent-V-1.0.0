"""Supplier-side certificate on the exact four-hour appointments of the sealed prior model."""
from collections import defaultdict,Counter
import sys
from experiments.linyi_warehouse import ple
from experiments.linyi_calibration import native as old
from .archive import Run,HERE,check,dump,read,canonical,parent
from .shared import BASE,DESIGN,lock,warehouse
from .mirror import mirror

RULES=read(HERE/"accounts.json")
WDEPS=[*BASE,"accounts.json","checks.md","witness.py","Witness.java.txt","mirror.py",ple.SHELL]

def conditions(r,d):
    ref=RULES["input"]
    model=read(r.get(ref,f"model{d}.json","inputs"))
    model.pop("calendars")
    model["span"]=14400
    model["scenarios"]=[dict(id="C4E",arm="EXT",calendar="C4E",name="原直接委托 · 四小时预约复核"),
                        dict(id="C4I",arm="ID",calendar="C4I",name="原自组后委托 · 四小时预约复核")]
    for arm in ("EXT","ID"):
        frozen,_=warehouse(r,d,arm)
        rows=model["layers"][arm]
        for i,(q,t) in enumerate(zip(rows,frozen,strict=True)):
            check(i==t["i"] and q[0]==t["originRelease"] and
                  (q[0]//14400+1)*14400==t["slot"]==t["exit"]-model["delay"],"four-hour receipt")
            q[6:]=[t["slot"],t["exit"]]
    model["end"]=max(q[7] for rows in model["layers"].values() for q in rows)
    return model

def check_manifest(data,s,c4,seq):
    rows=data["layers"][s["arm"]]
    real={data["end"],*range(data["span"],data["end"]-data["delay"]+1,data["span"])}
    # Translate strict original slot semantics into an inclusive integer cutoff for the independent mirror.
    shadow=dict(data,layers={s["arm"]:[[a[0]+1,*a[1:]] for a in rows]},calendars={s["id"]:c4["offers"]})
    proof,_=mirror(shadow,s)
    check(c4==dict(proof,offers=c4["offers"]) and c4["used"]==len(c4["offers"])
          and c4["served"]==len(rows),"case mismatch")
    for q,e in zip(rows,c4["events"],strict=True):
        check(e[0]==1 and c4["offers"][e[1]]==[q[6],q[2]] and e[4]==q[7],"moved fixed appointment")
        real.update((q[0],*e[2:]))
    check(sorted(real)==seq,"actual appointment clock mismatch")

def contract(offers,pools,design):
    """Rights on active cutoff dates only. A zero-activity day does not enter the option count."""
    byslot=Counter(c for c,g in offers)
    byday=Counter(c//86400 for c,g in offers)
    bypool=Counter(tuple(row) for row in offers)
    wave=design["slotsPerDay"]["reserve"]//2
    fixedLack={k:n-pools[k[1]]["quota"]-1 for k,n in bypool.items() if n>pools[k[1]]["quota"]+1}
    day=max(byday.values(),default=0)
    peak=max(byslot.values(),default=0)
    support=defaultdict(int)
    for (c,g),n in bypool.items():
        support[g]=max(support[g],n)
    return dict(used=len(offers),cutoffCount=len(byslot),dayCount=len(byday),maxCut=peak,maxDay=day,
                waveLimit=wave,dayLimit=2*wave,peakPerPoolSum=sum(support.values()),
                uncalledDays=len(byday)*2*wave-len(offers),overPool=sum(fixedLack.values()),
                overPoolWindows=len(fixedLack),distinctPools=len(support),fixedPoolSufficient=not fixedLack,
                volumeRightsSufficient=peak<=wave and day<=2*wave,verifiedSupply=None)

def run(d):
    check(d in DESIGN["windows"],"window outside prior appointments")
    with Run("witness",f"witness {d}",WDEPS,days=d,inputs=RULES["input"],AnyLogic=ple.BUILD,
             priorOnly=True,timeout=DESIGN["pleTimeoutS"]) as r:
        lock(r)
        r.pin("engine",ple.ENGINE,origin=ple.BUILD)
        r.pin("launcher",ple.PLE/"AnyLogic.exe",origin=ple.BUILD)
        pools=read(r.get(RULES["input"],"pools.json","inputs"))
        design=read(r.get(RULES["input"],"design.json"))
        m=conditions(r,d)
        path=old.project(r.private/"project",m,(HERE/"Witness.java.txt").read_text(encoding="utf-8"))
        text=path.read_bytes().decode("utf-8").replace("临沂经营场景校准","四小时预约凭证复核").replace("临沂经营离散事件","临沂分班凭证核验")
        text=text.replace(f"连续收货 {d} 天后继续清场",f"复核 {d} 天原预约及末班发出")
        path.write_bytes(text.encode("utf-8"))
        r.note(f"Check fixed receipt times on {d} days")
        folder=ple.launch(path,r.private/"profile",DESIGN["pleTimeoutS"])
        result=read(folder/"result.json")
        clock=read(folder/"clock.json")
        cases={}
        for s in m["scenarios"]:
            k=s["id"]
            check_manifest(m,s,result[k],clock[k])
            cases[k]=contract(result[k]["offers"],pools,design)
            r.note(f"{k}: {cases[k]['used']} required, wave {cases[k]['maxCut']}, day {cases[k]['maxDay']}")
        dump(r.out/"compare.json",dict(source=RULES["input"],model=canonical(m),days=d,match=cases,
            file=path.relative_to(r.private).as_posix(),run=folder.relative_to(r.private).as_posix(),
            engine=read(folder/"engine.json")))
    old.close_session(parent(r.out.name,"witness",True)[1])

if __name__=="__main__":
    run(int(sys.argv[1]))
