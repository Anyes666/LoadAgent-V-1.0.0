"""Formalized offer terms, first declaration and warehouse paths. No load search."""
from collections import Counter, defaultdict
from math import prod
import sys

from experiments.linyi_calibration import flow
from experiments.linyi_modes import layout
from experiments.linyi_modes.ledger import prep_cost
from .archive import Run, canonical, check, dump, read
from .register import POLICY, DESIGN as D, verify
from . import concentration, space

FILES=POLICY+["concentration.py","space.py","inputs.py"]
DAY=86400
N=1399


def ceil_fee(s,rate):
    check(s>=0,"negative interval")
    return (s*rate+3599)//3600


def prequote(a,t,rules):
    response=t["response_s"]
    dock=rules["dock"]
    gate=rules["gate"]
    ready=response+gate+dock
    residual=a["net"]-a["fee"]-a["margin"]
    check(residual>=0 and a["net"]>0 and a["tickets"]>0 and a["pieces"]>0,"unpriced base")
    diff=a["net"]-t["cost_fen"]
    cost=(ceil_fee(ready,D["freightWait"])*a["tickets"]+ceil_fee(gate,D["vehicleWait"])
          +4*dock+ceil_fee(dock,D["vehicleWait"]))
    return dict(residual=residual,A=diff,B=diff-residual,minExtra=cost,netB=diff-residual-cost)


def offers(anchors,truck,rules,roads):
    evidence=[]
    choices={key:[] for key in D["sections"]}
    for a in sorted(anchors,key=lambda row:(row["second"],row["ref"])):
        quote=prequote(a,truck,rules)
        k=a["stop"]
        x=dict(ref=a["ref"],mapped=bool(k),contract=a["contract"] is True,
               historicFlags=a["issues"],sections={},quote=quote,actualAuthority=None)
        for key,dims in D["sections"].items():
            geo=space.audit(truck,a,[],*dims)
            reasons=[]
            if not k:
                reasons.append("UNKNOWN_STOP")
            if a["contract"] is not True:
                reasons.append("NO_CONTRACT_FLAG")
            if not geo["ok"]:
                reasons.append("FOOTPRINT")
            if min(quote["A"],quote["B"],quote["netB"])<D["wholeTarget"]:
                reasons.append("MARGIN")
            x["sections"][key]=dict(reasons=reasons,geometry=geo)
            if not reasons:
                block=geo["units"][0]
                choices[key].append(dict(ref=a["ref"],stop=k,weight=a["grams"],cube=geo["cubeMm3"],
                    x=block["xyz"][0],net=a["net"],tickets=a["tickets"],pieces=a["pieces"],
                    road=roads[k]["seconds"],residual=quote["residual"],
                    baseS=D["servicePerTicket"]*a["tickets"]+D["servicePerPiece"]*a["pieces"]))
        evidence.append(x)
    # This experiment promises one named slot per tender. It cannot reconcile two offers
    # at the same point by silently choosing one, or award a counterfactual a different lot.
    refs=None
    for batch in choices.values():
        check(len({x["stop"] for x in batch})==len(batch),"unregistered overlapping offers")
        check(refs is None or refs==[x["ref"] for x in batch],"non-comparable offers")
        refs=[x["ref"] for x in batch]
    return choices,evidence


def active_days(frequency,d):
    if frequency=="every":
        return list(range(d))
    if frequency=="week":
        return list(range(0,d,7))
    if frequency=="once":
        return [0]
    check(frequency=="none","unknown calendar")
    return []


def prepare(profiles,plans,truck,eco,choices,anchors):
    templates=[]
    jobs={}
    flags=Counter()
    for j,p in enumerate(profiles):
        q=dict(stop=p["stop"],net=p["netFreightFen"],eligible=layout.eligible(p))
        templates.append(q)
        if not q["eligible"]:
            continue
        recipe=flow.rows([dict(p,bulk=True)],True)[0]
        if p["kind"]=="LOOSE":
            recipe["stock"]={"LOOSE":len(p["units"])}
        check(not plans[j]["bulk"] and plans[j]["jobs"][-1]==recipe["jobs"][-1] and
              recipe["book"]==p["packed"] and p["channel"]=="STANDARD","preparation path")
        jobs[str(j)]=recipe
        g,v,dx,work=layout.occupy(p,0)
        check(work>0 and g>0 and prod(p["units"][0]["mm"])>0,"unit facts")
        paid=sum(job["seconds"]*len(set(job["roles"]) & set(flow.PEOPLE)) for job in recipe["jobs"][:-1])
        q.update(g=g,v=v,dx=dx,load=work,paid=paid,pack=prep_cost(p,eco),fit={})
        for key,loads in choices.items():
            for a in loads:
                if q["stop"]==a["stop"]:
                    ok=space.audit(truck,anchors[a["ref"]],[(j,p)],*D["sections"][key])["ok"]
                    q["fit"][key]=ok
                    flags[key+("/yes" if ok else "/no")]+=1
    return templates,jobs,flags


def select(stream,templates,a):
    if a["route"]=="none":
        return []
    active=set(a["activeDays"])
    points={r["stop"] for r in a["offers"]}
    taken=set()
    selected=[]
    for i,(arrival,j) in enumerate(stream):
        d=arrival//DAY
        if d not in active or j>=len(templates):
            continue
        q=templates[j]
        if not q["eligible"]:
            continue
        key=(d,q["stop"])
        if a["route"]!="local" and key[1] not in points:
            continue
        if a["route"]=="book":
            if key in taken or not q["fit"][a["section"]]:
                continue
            taken.add(key)
        selected.append(i)
    return selected


def window(m,d):
    check(d in D["days"],"DEV prefixes only")
    stream=[pair for pair in m["stream"] if pair[0]<DAY*d]
    check(len(stream)==D["rows"][D["days"].index(d)],"prefix count")
    scenarios=[]
    for x in D["scenarios"]:
        active=active_days(x["frequency"],d)
        has=x["frequency"] in ("week","once")
        a=dict(x,**m["resources"],full=bool(active),activeDays=active,
               offers=m["choices"][x["section"]] if has else [],
               endReview=(active[-1]+1)*DAY+D["tenderSecond"] if active else 0)
        a["selected"]=select(stream,m["templates"],a)
        scenarios.append(a)
    return dict(horizon=d*DAY,stream=stream,scenarios=scenarios,
                **{k:m[k] for k in ("templates","truck","rules","plain","bulk")})


def expanded(w):
    common=w["plain"]
    special=[w["bulk"].get(str(j),p) for j,p in enumerate(common)]
    cases=[dict(a,plans=special if a["full"] else common) for a in w["scenarios"]]
    return dict(w,scenarios=cases)


def run(tag):
    with Run("inputs","inputs "+tag,FILES,register=tag,design=D) as r:
        verify(r,tag)
        r.note("Rebuilding decision inputs from protected declarations")
        def data(f):
            return read(r.sealed("data/"+f+".json"))
        profiles,vehicles,anchors,orders,eco,road=map(data,
             ("profiles","CONT_vehicles","anchors","orders","CONT_economics","road_posthoc"))
        truck=next(t for t in vehicles["templates"] if t["code"]==D["ownTruck"])
        raw=read(r.frozen("统一实验数据集/model.json"))
        plain=raw["scenarios"][0]
        rules=raw["rules"]
        check(len(profiles)==N and plain["id"]=="EXT" and len(plain["plans"])==2*N and
              rules["offset"]==D["tenderSecond"] and rules["decision"]==DAY and
              (rules["gate"],rules["dock"],rules["deadline"],rules["target"])==(45,415,172800,300000) and
              [truck[k] for k in ("quantity","turn_s","cost_fen","response_s")]==[2,172800,823048,1800] and
              [eco[k] for k in ("freight_wait_fen_per_ticket_hour","vehicle_wait_fen_per_truck_hour",
                  "labor_fen_per_person_hour","handover_fen_per_ticket")]==[200,6000,3600,2000],"rule source")
        resources={k:plain[k] for k in ("pools","limits","stock")}
        check(sum(resources["pools"][k] for k in flow.PEOPLE)==D["payroll"] and
              all(all(a[k]==v for k,v in resources.items()) for a in raw["scenarios"]),"capacity drift")
        upper=concentration.analyze(profiles,raw["stream"],orders,vehicles)
        dump(r.private/"groups.json",upper.pop("private"),True)
        dump(r.out/"upper.json",upper)
        narrow=upper["scenarios"]["firstDailyTemplate"]["strict"]["pointDay"]
        check(narrow["contracts"]["17500"]["passingGroupCount"]==0,
              "unregistered case: local gross gate possible, no dispatch")
        choices,evidence=offers(anchors,truck,rules,road)
        dump(r.private/"quotes.json",evidence,True)
        templates,jobs,flags=prepare(profiles,plain["plans"],truck,eco,choices,{a["ref"]:a for a in anchors})
        check(len(jobs)==197 and all(a["stop"] in road for a in templates),"admission")
        model=dict(stream=raw["stream"],resources=resources,templates=templates,truck=truck,
                   rules=rules,choices=choices,plain=plain["plans"],bulk=jobs)
        dump(r.private/"model.json",model,True)
        finish={}
        for d in D["days"]:
            w=window(model,d)
            finish[d]=dict(hash=canonical(w),orders=len(w["stream"]),
                prepared={a["id"]:len(a["selected"]) for a in w["scenarios"]})
        dump(r.out/"windows.json",dict(register=tag,windows=finish,opportunities=len(anchors),
            contractOffers=sum(x["mapped"] and x["contract"] for x in evidence),admitted=len(choices["basic"]),
            stops=len({p["stop"] for p in profiles}),testable=flags,actualPhysicalAuthority=False))
        r.note("Fixed calendars, declarations and centered blocks sealed")

if __name__=="__main__":
    run(sys.argv[1])
