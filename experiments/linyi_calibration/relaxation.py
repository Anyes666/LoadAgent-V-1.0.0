"""Financial upper bounds when allowing extra decks or even ignoring all equipment volume.
Nothing in this diagnostic can license a physical stacking or dispatch decision.
"""
import sys
from collections import defaultdict
from math import prod
from .archive import Run,check,read,dump,DESIGN
from . import ceiling
from .evidence import DATA

def upper(items,truck,fare,kind):
    (_,caps)=ceiling._limits(truck)
    check(kind in ("one","double","unlimited","bare"),"relaxation")
    use=[]
    for b in items:
        fee=b[fare]
        check(type(fee) is int and fee>=0,"invalid fare")
        if kind=="bare":
            weights=(b["weightG"],b["declaredMm3"])
        else:
            d=ceiling._demand(b)
            if kind in ("one","double"):
                weights=d.resources
            else:
                weights=d.resources[:2]
        check(all(type(w) is int and w>0 for w in weights),"positive weight")
        use.append((fee,weights))
    ceilings=[sum(v for v,_ in use)]
    for i in range(len(use[0][1])):
        cap=caps[i]*(2 if i==2 and kind=="double" else 1)
        ceilings.append(ceiling._fractional(((v,w[i]) for v,w in use),cap))
    return min(ceilings)

def aggregate(items,trucks,kind,fare):
    by=defaultdict(list)
    for b in items:
        by[b["lane"]].append(b)
    check(len({b["id"] for b in items})==len(items) and by,"one copy")
    best=defaultdict(list)
    models={}
    for t in trucks:
        fee=t["cost_fen"]
        upper_by_lane={k:upper(x,t,fare,kind) for k,x in by.items()}
        for k,v in upper_by_lane.items():
            best[k].append(v-fee)
        models[t["model"]]=dict(priceFen=fee,revenueUpperFen=max(upper_by_lane.values()),
                            marginUpperFen=max(upper_by_lane.values())-fee)
    margins=[max(m) for m in best.values()]
    return dict(n=len(items),lanes=len(by),ruledOut=sum(v<DESIGN["target_fen"] for v in margins),
        bestMarginUpperFen=max(margins),minimumMarginGapFen=max(0,DESIGN["target_fen"]-max(margins)),
        byModel=models)

def evaluate(rows,trucks):
    return {k:{fare:aggregate(rows,trucks,k,fare) for fare in ("netFreightFen","freightFen")}
            for k in ("one","double","unlimited","bare")}

def run(screen):
    with Run("relaxation","relaxation "+screen,["ceiling.py","relaxation.py","evidence.py","screening.md"],
             scope="ONE_COPY_RELAXED_FLOOR",screen=screen) as r:
        p,v,_=r.source(screen,"screen",["variants.json","profiles.json","ceilings.json"])
        f,_,_=r.anchor(DATA,["vehicles.json"])
        fleet=[t for t in read(f/"vehicles.json")["templates"] if t["source"]=="CONTRACT"]
        original=read(v/"profiles.json")
        square=read(v/"variants.json")["square"][:len(original)]
        check(len(original)==1399 and len(fleet)==5,"inputs")
        groups=dict(trial=[a for a in original if a["solo"]],
                    allRecipes=[a for a in original if a["units"]],
                    withSquare=[a for a in square if a["units"]],
                    noUnresolved=[a for a in original if a["solo"] and not a["requiresDeclaration"] and a["kind"]!="FORM"])
        cases={k:evaluate(rows,fleet) for k,rows in groups.items()}
        loose=[a for a in original if not a["hard"]]
        cases["allOutsideIsolation"]={"bare":{f:aggregate(loose,fleet,"bare",f) for f in ("netFreightFen","freightFen")}}
        ref=read(p/"ceilings.json")["soloReference"]["scenarios"]["solo"]["lane"]["anyModel"]
        for fare in ("netFreightFen","freightFen"):
            check(cases["trial"]["one"][fare]["bestMarginUpperFen"]>=ref[fare]["maxMarginUpperFen"],
                  "relaxation tighter than necessary filter")
            for label in groups:
                group=cases[label]
                for model in group["one"][fare]["byModel"]:
                    values=[group[k][fare]["byModel"][model]["marginUpperFen"] for k in
                            ("one","double","unlimited","bare")]
                    check(values==sorted(values),"nonmonotone resource bound")
        dump(r.out/"relaxation.json",dict(scope="D2_ONE_PER_TEMPLATE_AND_LANE",cases=cases,
              fractional=True,allowDispatch=False,optimization=False,
              caveat="2 layers and no area are mathematical relaxations only. Bare removes all packaging."))

if __name__=="__main__":
    run(sys.argv[1])
