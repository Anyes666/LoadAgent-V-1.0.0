"""Native Audit is the sole source for booked manifests. The Python reconstruction only checks."""
import sys
from experiments.linyi_warehouse import ple
from experiments.linyi_calibration import native as old
from .archive import HERE, Run, parent, check, canonical, dump, read
from .shared import BASE, DESIGN, lock
from .mirror import mirror

def run(ref,d):
    check(d in DESIGN["windows"],"window outside plan")
    with Run("native",f"native {ref} {d}",[*BASE,"Mode.java.txt","native.py","mirror.py",ple.SHELL],
             days=d,inputs=ref,AnyLogic=ple.BUILD,timeout=DESIGN["pleTimeoutS"]) as r:
        lock(r)
        r.pin("engine",ple.ENGINE,origin=ple.BUILD)
        r.pin("launcher",ple.PLE/"AnyLogic.exe",origin=ple.BUILD)
        model=read(r.get(ref,f"model{d}.json","inputs"))
        summary=read(r.get(ref,"design.json"))["windows"][str(d)]
        check(summary["sha256"]==canonical(model) and model["horizon"]==86400*d,"input drift")
        path=old.project(r.private/"project",model,(HERE/"Mode.java.txt").read_text(encoding="utf-8"))
        text=path.read_bytes().decode("utf-8").replace("临沂经营场景校准","临沂运输经营模式").replace("临沂经营离散事件","临沂运输经营模式离散事件")
        text=text.replace(f"连续收货 {d} 天后继续清场",f"观察 {d} 天收货及最后一票期限，未发票保留")
        path.write_bytes(text.encode("utf-8"))
        r.note(f"Audit {d} d, {summary['n']} tickets per arm")
        native=ple.launch(path,r.private/"profile",DESIGN["pleTimeoutS"])
        result=read(native/"result.json")
        times=read(native/"clock.json")
        meta=read(native/"engine.json")
        count={}
        for s in model["scenarios"]:
            key=s["id"]
            a,seq=mirror(model,s)
            check(result[key]==a and times[key]==seq,"native/mirror discrepancy "+key)
            count[key]=dict(orders=len(a["events"]),sent=a["served"],left=a["unserved"],used=a["used"],
                            blocked=sum(i>=0 for i in a["blocks"]),clocks=len(seq))
        dump(r.out/"compare.json",dict(days=d,source=ref,model=summary["sha256"],file=path.relative_to(r.private).as_posix(),
            run=native.relative_to(r.private).as_posix(),engine=meta,match=count))
        r.note("Exact agreement on event clocks, all order states and FIFO blocking")
    old.close_session(parent(r.out.name,"native",True)[1])
if __name__=="__main__":
    run(sys.argv[1],int(sys.argv[2]))
