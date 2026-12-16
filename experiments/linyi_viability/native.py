"""Isolated AnyLogic PLE replay. Only intake scope and contract calendar change."""
import sys
from experiments.linyi_calibration import native as prior
from experiments.linyi_own import native as base
from experiments.linyi_warehouse import ple
from .archive import Run,parent,check,dump,read,digest,canonical
from .inputs import DEPS,SPEC,window,bind

FILES=DEPS+["native.py"]


def source():
    text=base.source()
    edits=[
       ('int meeting(int i){return (dayOf(i)+1)*86400+param("offset");}',
        'int offsetS(){return policy.get("offsetS").asInt();}\n    int meeting(int i){return dayOf(i)*86400+offsetS();}'),
       ('boolean accept=false;', '''boolean accept=false;
        boolean coLocated=!"origin".equals(policy.get("scope").asText()) || bill(i).get("same").asBoolean();'''),
       ('if(active.contains(dayOf(i)) &&','if(coLocated && timeS<=meeting(i) && active.contains(dayOf(i)) &&'),
       ('if(elapsed+100800>param("deadline"))','if(elapsed+offsetS()>param("deadline"))'),
       ('int day=(timeS-param("offset"))/86400-1;','int day=(timeS-offsetS())/86400;'),
       ('t>=decision && t%decision==param("offset")','t>=offsetS() && (t-offsetS())%decision==0')]
    for old,new in edits:
        check(text.count(old)==1,"incompatible upstream model")
        text=text.replace(old,new)
    return text


def run(inputs,d,repeat=False):
    check(d in SPEC["days"] and (not repeat or d==1),"native run not registered")
    cmd=f"native {inputs} {d}"+(" repeat" if repeat else "")
    with Run("native",cmd,FILES,inputs=inputs,days=d,repeat=repeat,timeout=SPEC["maxSec"]) as r:
        bind(r)
        model=window(read(r.get(inputs,"model.json","inputs")),d)
        check(canonical(model)==read(r.get(inputs,"windows.json"))[str(d)]["hash"],"payload drift")
        r.note(f"Building fixed {d}-day business calendar in a fresh workspace")
        path=prior.project(r.private/"project",model,source())
        s=path.read_bytes().decode("utf8").replace("临沂经营场景校准","临沂货源与整车合同验证").replace(
            "临沂经营离散事件","临沂合同时间与货源核算")
        path.write_bytes(s.encode("utf8"))
        r.note("Launching PLE Audit")
        loc=ple.launch(path,r.private/"profile",SPEC["maxSec"])
        info=read(loc/"engine.json")
        results=read(loc/"result.json")
        check(list(results)==[s["id"] for s in model["scenarios"]],"arm order")
        mini={}
        for a in model["scenarios"]:
            k=a["id"]
            item=results[k]
            check(item["own"]+item["external"]==len(item["events"])==len(model["stream"]) and
                  len(item["trips"])==len(item["reviews"])==len(a["activeDays"]),"unclosed native cohort")
            mini[k]=dict(own=item["own"],trips=len(item["trips"]),late=len(model["stream"])-item["onTime"])
        dump(r.out/"engine.json",dict(inputs=inputs,days=d,repeat=repeat,summary=mini,evidence=info,
             model=path.relative_to(r.private).as_posix(),run=loc.relative_to(r.private).as_posix(),
             identity=digest(path),inputHash=canonical(model),status="NATIVE_ONLY_PENDING_REVIEW"))
    prior.close_session(parent(r.out.name,"native",True)[1])


if __name__=="__main__":
    run(sys.argv[1],int(sys.argv[2]),sys.argv[3:]==["repeat"])
