"""Release only blocks with equal queues and quotas. Audit assembly using the unmasked case."""
from experiments.linyi_notice import replay,signals
from experiments.linyi_public_fifo.inputs import require
from . import engine


def apply(case,c,base,offers,h,conservative):
    actual=[]
    chosen=[]
    k=attempts=unknown=cap=0
    while k<len(base):
        if (k,h) in offers:
            ids,solution=offers[k,h]
            attempts+=len(solution["attempts"])
            unknown+=solution["unknown"]
            cap+=int(solution["cap"])
            end=solution["end"]
            if end is not None:
                require(k<end<=k+h and solution["saved_s"]>0,"claimed window")
                troubled=solution["unknown"] or solution["cap"] or any(
                    r.get("fallback")=="CAP" or r["unknown"] for r in base[k:end+1])
                if not (troubled and conservative):
                    changed=engine.restore(solution,ids,case,c)
                    rows=[changed.get(t,dict(slot=t,sent=[],why="IDLE",exit=None,
                                             layout=[],unknown=0,fallback=None)) for t in range(k,end+1)]
                    require(signals.return_end(base[:end+1],base[:k]+rows,k,end-k,False)==end,
                            "no return or prior rejoin")
                    actual.extend(rows)
                    chosen.append([k,end])
                    k=end+1
                    continue
        actual.append(base[k])
        k+=1
    return actual,dict(changes=chosen,attempts=attempts,unplaced=unknown,stopped=cap)


def evaluate(data,c,base,worker,settings,guard):
    case,scans,_=data
    original=replay.audit(case,scans,c,base)
    offers={}
    stored=[]
    for k,r in enumerate(base):
        if r["action"]!="WAIT":
            continue
        for h in settings["horizons"]:
            guard()
            view,ids=engine.cut(case,scans,base,k,h,c)
            # The optimizer only needs fixed, public search controls.
            settings_local={key:settings[key] for key in ("nodes","seed","per_offer")}
            solution=engine.plan(view,c,worker,settings_local,lambda:guard(True))
            offers[k,h]=ids,solution
            stored.append(dict(**solution,local_ids=list(ids)))
    records={}
    for h in settings["horizons"]:
        for strict in (False,True):
            name=("K" if strict else "W")+str(h)
            actual,used=apply(case,c,base,offers,h,strict)
            result=replay.score(original,replay.audit(case,scans,c,actual),base,actual)
            require(result["trips"]==result["base_trips"] and result["extra_missing"]==
                    result["recovered"]==result["later"]==0 and
                    result["saved_s"]==sum(offers[k,h][1]["saved_s"] for k,_ in used["changes"]),
                    "service comparison")
            # Strict clean panel counts all evaluated local queries, including rejected plans.
            result["unknown_slots"]+=used["unplaced"]
            result["cap_slots"]+=used["stopped"]
            records[name]=dict(**used,**result)
    return dict(plans=records,offers=stored)


def summarize(groups,spans,prior,ideals):
    methods={k:{name:replay.evaluate({b:a["plans"][k] for b,a in groups.items()},clean)
                 for name,clean in (("all",False),("clean",True))}
             for k in [p+str(h) for p in ("W","K") for h in spans]}
    comparisons=[]
    for h in spans:
        exact=0
        for key,row in ideals.items():
            high=next(r for r in row["panels"]["possible"]["any"]["results"] if r["span"]==h)
            opt=high["best"]["saved_s"]
            w=groups[key]["plans"]["W"+str(h)]
            z=groups[key]["plans"]["K"+str(h)]
            require(max(w["saved_s"],z["saved_s"])<=opt,"above physically optimistic optimum")
            exact+=w["saved_s"]==opt
        comparisons.append(dict(h=h,matches=exact,prior_s=prior["methods"]["H"+str(h)]["all"]["panels"]["all"]["saved_s"],
                        realized_s=methods["W"+str(h)]["all"]["panels"]["all"]["saved_s"],
                        strict_s=methods["K"+str(h)]["all"]["panels"]["all"]["saved_s"]))
    rows=[r for v in groups.values() for r in v["offers"]]
    return dict(methods=methods,comparison=comparisons,offers=len(rows),
        windows_with_plan=sum(r["end"] is not None for r in rows),
        attempts=sum(len(r["attempts"]) for r in rows),
        unresolved=sum(r["unknown"] for r in rows),caps=sum(r["cap"] for r in rows),
        states=sum(r["states"] for r in rows),
        maximum_attempts=max(len(r["attempts"]) for r in rows))
