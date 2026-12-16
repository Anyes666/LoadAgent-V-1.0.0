"""Predeclared fixed calendars. Recheck declaration again at event time in PLE."""
from experiments.linyi_own import inputs as base
from .archive import Run,check,digest,read,dump,canonical
from .sources import FILES
from .register import SPEC,verify

REF="RUN_20261216_001345_register"
SRC="RUN_20261216_001440_source"
PINS={REF:"5e7818c8630e0e4caf52a1e34a3885c7edf6cbb132ebafc84ee52ef87ad53eb3",
      SRC:"9bd06b50de545575f63559b3b92828981b09cb3f4dee4c0258a2d32127f7b6a8"}
DEPS=FILES+["inputs.py"]
DAY=86400


def bind(r):
    for k,h in PINS.items():
        r.seal(k,h)
    verify(r,REF)
    facts=read(r.get(SRC,"coverage.json","source"))
    groups=read(r.get(SRC,"groups.json","source"))
    check(len(groups["sender"])==facts["n"] and len(groups["depart"])==14,"origin labels")
    return groups


def declare(stream,templates,active,offset,point,scope):
    check(scope in ("none","point","origin") and offset in (57600,100800),"schedule")
    reserved=set()
    selected=[]
    if scope=="none":
        return []
    for i,(t,j) in enumerate(stream):
        d=t//DAY
        if d not in active or d in reserved or j>=len(templates) or t>d*DAY+offset:
            continue
        p=templates[j]
        if (p["eligible"] and p["stop"]==point and p["fit"]["room"]
            and (scope=="point" or p["same"])):
            selected.append(i)
            reserved.add(d)
    return selected


def window(model,days):
    check(days in SPEC["days"],"prefix")
    data=base.window(model,days)
    check(len(data["stream"])==SPEC["limits"][SPEC["days"].index(days)],"prefix population")
    previous={c["id"]:c for c in data["scenarios"]}
    cases=[]
    for key,title,offset,scope in SPEC["arms"]:
        a=previous["WBASE" if scope=="none" else "WROOM"]
        check(len(a["offers"])==1 and a["offers"][0]["ref"]==SPEC["weekly"],"wrong base")
        active=a["activeDays"]
        check(active==list(range(0,days,7)) and offset%14400==0,"service grid")
        ids=declare(data["stream"],data["templates"],set(active),offset,a["offers"][0]["stop"],scope)
        if key in ("N0","N1"):
            check(ids==a["selected"],"old declarations")
        cases.append(dict(a,id=key,name=title,offsetS=offset,scope=scope,selected=ids,endReview=active[-1]*DAY+offset))
    return dict(data,scenarios=cases)


def compile_model(r):
    groups=bind(r)
    model=read(r.old("data/model.json"))
    anchors=read(r.old("data/anchors.json"))
    j,=(k for k,b in enumerate(anchors) if b["ref"]==SPEC["weekly"])
    original=anchors[j]
    check((original["second"]//14400+1)*14400==SPEC["fixed"] and
          original["day"]<SPEC["cutoff"] and original["contract"] and original["stop"] and
          len(model["templates"])==SPEC["templates"] and model["rules"]["deadline"]==172800 and
          model["rules"]["target"]==300000 and model["truck"]["cost_fen"]==823048,"anchor or limits")
    for t,x in zip(model["templates"],groups["sender"],strict=True):
        t["same"]=x==groups["depart"][j]
    return model


def run():
    with Run("inputs","inputs",DEPS,cohort=SRC,protocol=REF,arms=SPEC["arms"]) as r:
        m=compile_model(r)
        evidence={}
        for d in SPEC["days"]:
            data=window(m,d)
            evidence[d]=dict(n=len(data["stream"]),hash=canonical(data),
                              reservations={s["id"]:len(s["selected"]) for s in data["scenarios"]})
        dump(r.out/"windows.json",evidence)
        dump(r.private/"model.json",m,True)


if __name__=="__main__":
    run()
