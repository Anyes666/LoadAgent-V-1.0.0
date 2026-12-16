"""Reconcile primary sources, freeze ordinary routes and generate one shared demand path."""
from collections import Counter
from math import prod
from experiments.linyi_warehouse import road
from . import cargo, demand, economics, fleet, lineage, loading
from .archive import DESIGN, ROOT, Run, canonical, check, dump, old, read

DEPS=["inputs.py","cargo.py","fleet.py","loading.py","lineage.py","demand.py","economics.py"]


def stock_need(units):
    """C1: one closed tote per article. A column occupies a single floor position."""
    demand = Counter()
    for u in units:
        demand[u["carrier"]] += u["pieces"] if u["carrier"]=="TOTE" else 1
    return dict(demand)


def block(tasks):
    return [sum(t["seconds"] for t in tasks), sorted({r for t in tasks for r in t["resources"]})]


def normalize(b, fees, trucks, flow, params, people):
    """Keep C1 fields untouched. Build the actual route and billable work separately."""
    fit = [int(loading.plan([b], f) is not None) if b["units"] else 0 for f in trucks]
    send = any(fit)
    intake = b["intake_recipe"]
    path = b["path"]
    if b["units"] and not send:
        # Five re-entry candidates. External inspection before authorising any repacking.
        check(b["reentry"] and intake[-1]["op"]=="REJOIN","unsupported refusal")
        intake = list(cargo._intake(dict(b,kind="HOLD",reentry=False,units=[]),
                                    flow,params))
        path = "EXTERNAL"
    split = next((i for i,x in enumerate(intake) if x["op"]=="PUT"),len(intake)-1)
    section = "IN" if split==len(intake)-1 else ("ISO" if b["hard"] else "WAIT")
    work=[]
    if send:
        returns = {a["owner"]:a for a in b["return_recipe"]}
        for op in b["recipe"]:
            work.append(op)
            if op["op"]=="TRANSFER":
                work.append(returns.pop(op["owner"]))
        check(not returns, "missing empty return")
    groups = [intake[:split],intake[split:-1],intake[-1:],work]
    blocks = [block(g) for g in groups]
    units = b["units"]
    area = sum(prod(u["mm"][:2]) for u in units)
    mass = sum(u["grossG"] for u in units)
    cube = sum(prod(u["mm"]) for u in units)
    if send:
        a = b["article"]
        check(bool(a["mm"] and a["orientation"] and a["stack"] and a["maxLayers"]) and
              not (a["crossUnitStack"] or a["crossTicketStack"] or b["hard"]) and
              (a["directTopProhibited"] or a["maxTopLoadG"] or a["maxColumnG"]), "load fields")
    return dict(b, originalPath=b["path"], path=path, send=send, fit=fit,
                netFreightFen=fees["netFreightFen"],freightFen=fees["freightFen"],
                zone=section,raw=[b["declaredMm3"],b["weightG"],1],
                area=area,mass=mass,cube=cube,floor=[area,mass,int(send)],
                stock=stock_need(units) if send else {},
                steps=groups, blocks=blocks, scanOffset=block(intake[:2])[0],
                refusal="SINGLETON_SCREEN" if units and not send else None,
                intake_people_s=sum(t["seconds"]*len(people.intersection(t["resources"])) for t in intake),
                prep_people_s=b["prep_people_s"] if send else 0)


def prepare(p, k, trucks):
    flow,params,wh=p["flow"],p["params"],p["warehouse"]
    people=set(wh["people"])
    check(params["deadlineS"]==172800 and params["magazineN"]==8 and params["magazineS"]==14
          and flow["ratio"]==wh["floorFactor"]==[6,5],"C1 clock")
    templates = cargo.build(p,k)
    bills = [normalize(b,k[key]["fees"],trucks,flow,params,people) for key,b in sorted(templates.items())]
    limits={name:[a*(10**6 if name=="FLOOR" else 10**9),b*10**6,c]
            for name,(a,b,c) in dict(flow["limits"],HAND=flow["handoff"],FLOOR=wh["floorLimits"]).items()}
    model = dict(fleet=trucks, pools=params["pools"]|flow["pools"]|wh["extraPools"],
                 stock=params["stock"]|wh["supplier"],limits=limits,scenarios=DESIGN["scenarios"])
    engine_keys="stop pieces kind units hard netFreightFen fit area mass cube send blocks zone raw floor stock scanOffset".split()
    model["templates"]=[{x:b[x] for x in engine_keys} for b in bills]
    for b in bills:
        check(all(n<=model["stock"][name] for name,n in b["stock"].items()),"whole order stock")
        check(all(r in model["pools"] for _,roles in b["blocks"] for r in roles), "unknown pool")
        for name in {"IN", b["zone"], "FLOOR" if b["send"] else "HAND"}:
            a,y,z=b["floor"] if name=="FLOOR" else b["raw"]
            u,v,w=limits[name]
            check(a*(5 if name=="HAND" else 6)<=u*5 and y<=v and z<=w,"unsplittable demand exceeds buffer")
    return bills,model


def pin_inputs(run):
    audit=[]
    for name,sha in DESIGN["history"].items():
        run.pin(name,old.OUT/name/"manifest.json",sha,"previous batch")
        audit.append(old.attest(name))
    x=[old.CONTROL/n for n in DESIGN["history"]]
    for d,key in [(x[0],"inputs.json"),(x[0],"keys.json"),(x[1],"study.json")]:
        run.pin(key,d/key,old.parent(d.name)[2]["private_hashes"][key])
    old_rev=old.OUT/x[-1].name/"acceptance.json"
    accepted=read(run.pin("previous",old_rev))
    replay=read(x[1]/"study.json")["arms"]["CHECK"]
    check([replay["summary"][k] for k in ("n","shipped","transferred","onTimeS")]==[1399,459,940,304]
        and [accepted["tables"]["cases"]["CHECK"][k] for k in ("screened","joint")]==[205,0],"C1 control drift")
    pairs={}
    for t in replay["trips"]:
        item = dict(pairs=t["roadPairs"],seconds=t["roadProxyS"])
        check(pairs.setdefault(t["stop"],item)==item,"unstable point proxy")
    dump(run.private/"road_posthoc.json",pairs)
    dump(run.out/"history.json",dict(audit=audit,tests=accepted["tests"],control=replay["summary"],
                                    joint=accepted["tables"]["cases"]["CHECK"]))
    inv=read(run.pin("inventory",fleet.INVENTORY,fleet.INVENTORY_HASH))
    for i in range(1,12):
        alias=f"F{i:02}"
        info,=[v for v in inv if v["source"]==alias]
        run.pin(alias,fleet.ENTERPRISE/info["file"],info["sha256"],"enterprise original")
    run.pin("points",ROOT/road.POINT_MAP)
    return read(x[0]/"inputs.json"),read(x[0]/"keys.json")

def run():
    with Run("inputs","inputs",DEPS) as r:
        r.note("Verify F01-F11 and frozen C1")
        p,k=pin_inputs(r)
        evidence,index=lineage.audit(p,k)
        dump(r.private/"row_index.json",index,True)
        dump(r.out/"lineage.json",evidence)
        r.note("Vehicle resources and whole-order screening")
        trucks,prices=fleet.build()
        dump(r.out/"vehicles.json",dict(templates=trucks,evidence=prices))
        dump(r.out/"economics.json",economics.policy())
        bills,model=prepare(p,k,trucks)
        keys={b["id"]:i for i,b in enumerate(bills)}
        pieces=[v for b in bills for v in cargo.iter_pieces(b)]
        check(len(pieces)==21450 and sum(b["send"] for b in bills)==454 and
              sum(b["checkUnsent"] for b in bills)==940, "admission identity")
        dump(r.private/"pieces.json",pieces,True)
        dump(r.private/"templates.json",bills,True)
        dump(r.private/"model.json",model,True)
        r.note("Historical overlap and continuous order path")
        param,detail=demand.calibrate()
        dump(r.out/"support.json",detail)
        dump(r.private/"parameters.json",param)
        base={b["id"]:b for b in p["variants"]["check"]}
        days=DESIGN["days"]
        stream=demand.generate(base,param,max(days),demand.DEV_SEED)
        for d in days:
            path=[s for s in stream if s["arrival_s"]<d*86400]
            check(path==demand.generate(base,param,d,demand.DEV_SEED),"prefix mismatch")
        dump(r.private/"orders.json",stream,True)
        daily=[]
        for d in range(max(days)):
            rows=[bills[keys[s["base"]]] for s in stream if s["day"]==d]
            daily.append(dict(day=d+1,tickets=len(rows),routes=dict(Counter(b["path"] for b in rows)),
                       eligible=sum(b["send"] for b in rows),isolated=sum(b["hard"] for b in rows),
                       **{key:sum(b[key] for b in rows) for key in
                          ("weightG","declaredMm3","pieces","freightFen","netFreightFen")}))
        dump(r.out/"dataset.json",dict(days=daily,stream_sha256=canonical(stream),windows=days,
             eligible=sum(x["eligible"] for x in daily),total=len(stream),stock=model["stock"],
             pools=model["pools"],limits=model["limits"],
             oldUnsent=dict(Counter(b["path"] for b in bills if b["checkUnsent"])),
             oldSent=dict(Counter(b["path"] for b in bills if not b["checkUnsent"])),
             reasons=dict(Counter(b["checkReason"] for b in bills if b["checkUnsent"])),
             first_carrier=dict(Counter(b["article"]["carrier"] for b in bills if b["send"]))))
        r.note("Reconciled and generated, no dispatch")


if __name__=="__main__":
    run()
