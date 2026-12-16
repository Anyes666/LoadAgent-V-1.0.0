"""Generate an isolated 8.9.10 PLE Audit, keeping D2 service queues unchanged."""
import sys
from experiments.linyi_calibration import native as prior, queue
from experiments.linyi_warehouse import ple
from .archive import HERE, Run, dump, read, parent, check, canonical, digest
from .inputs import D, FILES, window

DEPS=FILES+["native.py","Own.java.txt"]


def source():
    raw=queue.source()
    split=raw.index("    class Trip {")
    raw=raw[:split]+(HERE/"Own.java.txt").read_text(encoding="utf-8")+"\n"+raw[raw.index("    void step(int t)",split):]
    for before,after in [
       ('plans=new Plan[templates.size()];','contract();plans=new Plan[data.get("plain").size()];'),
       ('new Plan(policy.get("plans").get(j))','new Plan(data.get("plain").get(j))'),
       ('return plans[template(i)];','return assigned.get(i)?prep[template(i)]:plans[template(i)];'),
       ('return templates.get(template(i));','return templates.get(template(i)%templates.size());'),
       ('done==records.length && timeS>=horizon',
        'done==records.length && inflight==0 && timeS>=horizon && timeS>=policy.get("endReview").asInt()'),
       ('ready.computeIfAbsent(bill(i).get("stop").asText(),k->new java.util.TreeSet<>()).add(i);\n                return;',
        'routeReady(i);\n                return;'),
       ('==t)enqueue(seen++);','==t)intake(seen++);'),
       ('t>0 && t%decision==0','t>=decision && t%decision==param("offset")'),
       ('"last",last,"onTime",good','"reviews",reviews,"last",Math.max(latestTruck,last),"onTime",good'),
       ('"整车备货区   "+used.get("FLOOR")[2]+" 票     叫车   "+trips.size()+" 辆"',
        '"备货区   "+used.get("FLOOR")[2]+" 票     承接   "+trips.size()+" 车     加装   "+mixed+" 车"'),
       ('"自营离场   "','"本仓随自组车离场   "')]:
        check(raw.count(before)==1,"injection mismatch "+before)
        raw=raw.replace(before,after)
    # The unused former packing class must not enter this business study.
    a=raw.index("class Bay {")
    b=raw.index("    final com.fasterxml.jackson.databind.JsonNode data, cfg")
    return raw[:a]+raw[b:]


def execute(tag,d,repeat=False):
    check(not repeat or d==1,"repeat only first day")
    with Run("native",f"native {tag} {d}"+(" repeat" if repeat else ""),DEPS,
             inputs=tag,days=d,repeat=repeat,timeout=D["timeoutPleSec"]) as r:
        data=window(read(r.get(tag,"model.json","inputs")),d)
        lock=read(r.get(tag,"windows.json","inputs"))["windows"][str(d)]
        check(canonical(data)==lock["hash"],"model drift")
        r.note("Materialize LY-OWN fixed operating contracts, launch isolated PLE")
        path=prior.project(r.private/"project",data,source())
        s=path.read_bytes().decode("utf-8").replace("临沂经营场景校准","临沂自主组车经营验证").replace(
             "临沂经营离散事件","临沂自主组车离散事件")
        path.write_bytes(s.encode("utf-8"))
        location=ple.launch(path,r.private/"profile",D["timeoutPleSec"])
        r.note("Inspect PLE exit and native receipts")
        header=read(location/"engine.json")
        results=read(location/"result.json")
        check(list(results)==[a["id"] for a in data["scenarios"]],"wrong arms")
        stats={}
        for key,row in results.items():
            trips=row["trips"]
            check(len(row["events"])==len(data["stream"])==row["own"]+row["external"] and
                  row["last"]==max([e[2] for e in row["events"]]+[t["exit"] for t in trips]),"terminal state")
            stats[key]=dict(n=len(row["events"]),own=row["own"],trips=len(trips),onTime=row["onTime"])
        dump(r.out/"engine.json",dict(inputs=tag,days=d,repeat=repeat,summary=stats,evidence=header,
             model=path.relative_to(r.private).as_posix(),run=location.relative_to(r.private).as_posix(),
             identity=digest(path),inputHash=canonical(data),status="NATIVE_ONLY_PENDING_REVIEW"))
    prior.close_session(parent(r.out.name,"native",True)[1])


if __name__=="__main__":
    execute(sys.argv[1],int(sys.argv[2]),sys.argv[3:]==["repeat"])
