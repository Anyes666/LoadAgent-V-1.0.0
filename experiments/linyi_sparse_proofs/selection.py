"""Supply physical certificates to fixed relaxed schedules without reselection."""
from time import monotonic_ns

from experiments.linyi_public_fifo.inputs import require,read
from experiments.linyi_public_fifo.run import write
from experiments.linyi_tiling import certify,corner,slicing
from experiments.linyi_frontier.frontier import inspect,caps,MODES
from experiments.linyi_service_margin.diagnose import objective,path


def key(g):
    return "_".join(map(str,g))


def loads(relaxed):
    return sorted({tuple(leg["tickets"])
        for v in relaxed.values() for work in v["modes"].values()
        for leg in work["area"]["loads"]})


def candidates(lib,relaxed):
    groups=loads(relaxed)
    original={}
    missing={}
    for g in groups:
        status=lib.classify(g)
        require(status!=-1,"rejected relaxed manifest requires separate diagnosis")
        if status==0:
            missing[key(g)]=dict(tickets=list(g),pieces=certify.footprints(lib,g))
        else:
            original[key(g)]=dict(tickets=list(g),**lib.proof(g))
    return original,missing


def search(cfg,pieces,worker):
    methods={"corner":worker.solve,"corner_extra":worker.solve,"slicing":slicing.solve}
    calls={}
    for name in cfg["methods"]:
        cap=cfg["extra"] if name=="corner_extra" else cfg["initial"]
        start=monotonic_ns()
        coords,stats=methods[name](pieces,length=60,width=25,seed=cfg["seed"],limit=cap)
        calls[name]=dict(stats=stats,ns=monotonic_ns()-start,
                         coords=None if coords is None else [list(p) for p in coords])
        if coords is not None:
            break
    return calls


def validate(cfg,lib,entry,calls):
    g=tuple(entry["tickets"])
    require(entry["pieces"]==certify.footprints(lib,g) and tuple(lib.case.vehicle[:2])==(60,25),
            "different shipment")
    seen=[]
    for name in cfg["methods"]:
        seen.append(name)
        q=calls[name]
        stats,coords=q["stats"],q["coords"]
        cap=cfg["extra"] if name=="corner_extra" else cfg["initial"]
        require(stats["version"]==(slicing.VERSION if name=="slicing" else corner.VERSION) and
                stats["limit"]==cap and stats["seed"]==cfg["seed"] and 0<=stats["nodes"]<=cap and
                stats["status"]==("FEASIBLE" if coords is not None else "UNKNOWN") and
                type(q["ns"]) is int and q["ns"]>=0,"stopping condition")
        if name=="slicing":
            require(0<=stats["candidates"]<=stats["candidate_limit"]==32*cap,"work budget")
        if coords is not None:
            require(list(calls)==seen,"attempt after success")
            return dict(tickets=list(g),parent=list(g),source=["sparse",name,key(g)],
                        layout=certify.restore(lib,g,entry["pieces"],coords))
    require(list(calls)==seen,"missing search")
    return None


def fresh(cfg,out,f,lib,missing,worker,verify,repeat,guard):
    extra={}
    trials={}
    for code,item in missing.items():
        guard()
        p=out/"placements"/(f+"_"+code+".json")
        if verify:
            raw=read(p)
            require(raw["entry"]==item,"different missing set")
            calls=raw["calls"]
        else:
            calls=search(cfg,item["pieces"],worker)
            write(p,dict(entry=item,calls=calls))
        proof=validate(cfg,lib,item,calls)
        if repeat:
            def stable(x):
                return {k:(v["coords"],v["stats"]) for k,v in x.items()}
            require(stable(search(cfg,item["pieces"],worker))==stable(calls),"different packing replay")
        if proof:
            extra[code]=proof
            trials[code]=proof["source"][1]
        else:
            trials[code]="UNRESOLVED"
    return extra,trials


def inspect_routes(relaxed,lib,bases,c,evidence):
    proofs={tuple(v["tickets"]):v for v in evidence.values()}
    result={}
    for k,row in relaxed.items():
        scans,days,exits,trips=bases[k]
        limits=caps(c,scans,exits)
        results={}
        for mode in MODES:
            r=row["modes"][mode]["area"]
            physical=row["modes"][mode]["physical"]
            require(objective(r)==objective(physical),"different optimum value")
            p=path(r)
            unknown=[list(g) for _,g in p.loads if g not in proofs]
            inspect(lib.case,scans,days,c,limits[mode],p,proofs if not unknown else None)
            results[mode]=dict(trips=r["trips"],total_wait_s=r["total_wait_s"],
                               verified=not unknown,missing=unknown,loads=r["loads"])
        result[k]=results
    return result


def enhance(lib,extra):
    old=lib.queries.copy()
    for record in extra.values():
        g=tuple(record["tickets"])
        lib.positive.setdefault(lib.signature(g),(g,record["source"],record["layout"]))
    lib.index()
    require(lib.queries==old,"archive altered")
