"""D2. Independent shape veto, eligibility and unchanged-contract operating comparisons."""
from collections import Counter
from copy import deepcopy
from unicodedata import normalize
import re,sys
from experiments.linyi_service import clues
from .archive import Run,base,check,dump,read,canonical,DESIGN,parent
from . import departure,guard,native,triage,pack,corridor,flow,ceiling,evidence

DEPS=departure.DEPS+["screening.py","screening.md","guard.py","triage.py","ceiling.py","pack.py","flow.py"]
DATA=evidence.DATA
POLICY=[("EXT","联合筛查 · 全量外购","square",False),
        ("COND","联合筛查 · 假设补证","square",True),
        ("ID","联合筛查 · 申报待核暂缓整车","restricted",True)]

def signals(q,name):
    norm=re.sub(r"[\W_]+","",normalize("NFKC",name).upper()) if isinstance(name,str) else ""
    tag=q["clues"]
    return [k for k,hit in [("PREVIOUS_FORM",tag["oldHint"] in triage._FORMS),
                    ("EARLIER_HINT",tag["hint"]=="SHAPE"),("PRIOR_PATTERN",clues._SHAPE.search(norm)),
                    ("SHAPE_PATTERN",triage._SHAPE.search(norm))] if hit]

def resolve(q,risk,marks,truck,top=None):
    """Priority for physical admission does not depend on the mutually exclusive name family."""
    item=dict(risk)
    needs=risk["family"] in pack.REVIEW
    if marks and not item["hold"] and q["kind"]!="FORM":
        item.update(family="SHAPE",reason="INDEPENDENT_FORM_REVIEW")
    b=pack.construct(q,item,truck,top)
    b.update(risk=risk["family"],requiresDeclaration=needs,formSignals=marks,shapeReview=bool(marks),
             actualDeclaration=None,actualRestraint=None,actualIdentity=None,physicalAuthority=False)
    if marks:
        check(b["kind"] in ("FORM","SHAPE","RISK") and not b["bulk"] and not b["auto"],"form gate")
    pack.verify(b)
    return b

def eligibility(b,restricted):
    row=deepcopy(b)
    if restricted and row["requiresDeclaration"]:
        row.update(bulk=False,gateAssumption="AWAITING_IDENTITY_OUTSIDE_TENDER")
    row["identityAssumption"]=("SIMULATED_SUPPLEMENT" if row["requiresDeclaration"] and row["bulk"]
          else "NOT_IN_TENDER" if not row["bulk"] else "NO_EXTRA_TRIGGER")
    check(not row["bulk"] or not (row["hard"] or row["shapeReview"] or
          restricted and row["requiresDeclaration"]),"protected tender")
    return row

def setup(bills,model):
    truck=model["truck"]
    conditional=[eligibility(corridor.proposal(x,True,truck),False) for x in bills]
    restricted=[eligibility(x,True) for x in conditional]
    def twice(a):
        return a+[dict(x,bulk=False,gateAssumption="REPEAT_EXTERNAL_ONLY",
                       identityAssumption="NOT_IN_TENDER") for x in a]
    variants=dict(square=twice(conditional),restricted=twice(restricted))
    settings={k:model["scenarios"][0][k] for k in ["pools","limits","stock"]}
    arms=[]
    for code,name,key,full in POLICY:
        sequence=variants[key]
        plans=flow.rows(sequence,full)
        templates=[]
        for b,entry in zip(sequence,plans,strict=True):
            templates.append(dict(stop=b["stop"],lane=b["lane"],kind=b["kind"],hard=b["hard"],
                    pieces=b["pieces"],netFreightFen=b["netFreightFen"],
                    units=b["units"] if entry["bulk"] else [],clearance=b["gateAssumption"] if full else "NO_TENDER",
                    needsIdentity=b["requiresDeclaration"],identity=b["identityAssumption"] if full else "NO_TENDER",
                    form=b["shapeReview"],physicalApproval=False))
        arms.append(dict(**settings,id=code,name=name,shape=key,full=full,corridor=True,plans=plans,templates=templates))
    return dict(model,scenarios=arms,templates=arms[0]["templates"]),variants

def flags_summary(prior,after,mask):
    related=[i for i in range(len(after)) if mask(i)]
    rows=[after[i] for i in related]
    return dict(n=len(rows),oldBulk=sum(prior[i]["bulk"] for i in related),bulk=sum(x["bulk"] for x in rows),
                oldTrial=sum(prior[i]["solo"] for i in related),trial=sum(x["solo"] for x in rows),
                declaration=sum(x["requiresDeclaration"] for x in rows),form=sum(x["shapeReview"] for x in rows),
                changed=sum(prior[i]["channel"]!=after[i]["channel"] for i in related),
                types=Counter(x["kind"] for x in rows),channels=Counter(x["channel"] for x in rows),
                formerHints=Counter(k for x in rows for k in x["formSignals"]))

def prepare(lots,validation,ev):
    args=f"{lots} {validation} {ev}"
    with Run("screen","screening prepare "+args,DEPS,inputs=args,stage="D2") as r:
        r.m.update(business_rules="D2 / JOINT FORM HOLD / ID REQUIRED / CROSS-STOP / SCAN48 / CONDITIONAL",
                   fleet="D1 unchanged: 2 hired 17.5m model-only slots; same purchased-service capacity")
        p,v,_=r.anchor(DATA,["vehicles.json","templates.json","row_index.json"])
        _,u,lm=r.source(lots,"lots",["model.json","variants.json"])
        _,z,vm=r.source(validation,"validation",["1_SQ.json","summary.json"])
        _,e,_=r.source(ev,"evidence",["review.json"])
        check(vm["data_hash"][lots]==r.m["data_hash"][lots] and
              lm["data_hash"][ev]==r.m["data_hash"][ev],"parent cases")
        original=read(v/"templates.json")
        index=read(v/"row_index.json")
        inv=read(r.pin("inventory",triage.INVENTORY,triage.INVENTORY_HASH))
        src,=[x for x in inv if x["source"]=="F11"]
        r.pin("F11",triage.ENTERPRISE/src["file"],src["sha256"],"enterprise / approved rows")
        names=triage._source(original,index)
        risk=read(e/"review.json")
        check(triage._screen(original,names)[0]==risk,"risk map")
        model=read(u/"model.json")
        prior=read(u/"variants.json")["square"][:len(original)]
        check(len(prior)==len(original)==1399 and all(a["id"]==b["id"] for a,b in zip(original,prior)),
              "template order")
        fleet=read(p/"vehicles.json")["templates"]
        counts={}
        r.note("D2 screen prior form signals independently from cargo identity")
        marks=[signals(q,names[q["id"]]) for q in original]
        for top in (0,60000,120000):
            rows=[resolve(q,risk[q["id"]],s,model["truck"],top) for q,s in zip(original,marks,strict=True)]
            counts[str(top)]=pack.compare(original,rows)
        check(top==DESIGN["cargo"]["stack_top_g"],"cargo scenario")
        current,variants=setup(rows,model)
        after=variants["square"][:len(prior)]
        ids={model["stream"][i][1] for t in read(z/"1_SQ.json")["trips"] for i in t["ids"]}
        check(all(not b["hard"] or a["hard"] for b,a in zip(prior,after)) and
              all(x["id"]==y["id"] and x["netFreightFen"]==y["netFreightFen"] and x["raw"]==y["raw"]
                  for x,y in zip(after,prior)),"protected fields")
        predicates=dict(all=lambda i:True,former940=lambda i:prior[i]["checkUnsent"],
             changedPath=lambda i:prior[i]["channel"]!=after[i]["channel"],
             extraShape=lambda i:after[i]["kind"]=="SHAPE" and prior[i]["kind"]!="SHAPE",
             formerTender=lambda i:prior[i]["bulk"],formerTruck=lambda i:i in ids,
             conditional=lambda i:after[i]["bulk"],restricted=lambda i:variants["restricted"][i]["bulk"])
        stats={k:flags_summary(prior,after,z) for k,z in predicates.items()}
        check(stats["former940"]["n"]==940 and stats["formerTruck"]["n"]==4,"diagnosis")
        necessary={k:{t["code"]:guard.necessary(items,t) for t in fleet if t["source"]=="CONTRACT" or
                      t["code"]=="HIRED_17500"} for k,items in variants.items()}
        dump(r.out/"screen.json",dict(stats=stats,chargeIndependent=True,approved=0,pricesUnchanged=True))
        dump(r.out/"pack.json",counts)
        dump(r.out/"ceilings.json",dict(soloReference=ceiling.audit(rows,fleet),tender=necessary))
        dump(r.private/"profiles.json",rows,True)
        dump(r.private/"variants.json",variants,True)
        dump(r.private/"model.json",current,True)
        dump(r.out/"windows.json",{str(i):canonical(corridor.window(current,i)) for i in corridor.DAYS})
        r.note("Same price, demand, service windows and installed capacities")

def source():
    src=departure.source()
    sign='must("FACTORY_AND_RESTRAINT_PASS".equals(bill(i).get("clearance").asText()),"conditional check");'
    check(src.count(sign)==1,"model entry")
    return src.replace(sign,sign+"""
    must(!bill(i).get("form").asBoolean() && !bill(i).get("hard").asBoolean()
         && !bill(i).get("physicalApproval").asBoolean(),"independent physical veto");
    boolean needs=bill(i).get("needsIdentity").asBoolean();
    must(!needs || (policy.get("id").asText().equals("COND")
         && bill(i).get("identity").asText().equals("SIMULATED_SUPPLEMENT")),"identity");""")

def run(ident,d):
    day=int(d)
    with Run("corrected",f"screening native {ident} {day}",DEPS,inputs=ident,days=day,stage="D2") as r:
        r.m.update(business_rules="D2 / JOINT FORM HOLD / ID REQUIRED / CROSS-STOP / SCAN48 / CONDITIONAL",
                   fleet="HIRED_17500 model and purchased service, owner unknown")
        p,v,_=r.source(ident,"screen",["model.json","windows.json"])
        data=corridor.window(read(v/"model.json"),day)
        check(canonical(data)==read(p/"windows.json")[str(day)],"D2 model hash")
        native.execute(r,data,dict(inputs=ident,days=day,experiment="D2"),source())
    native.close_session(parent(r.out.name,"corrected",True)[1])

if __name__=="__main__":
    {"prepare":prepare,"native":run}[sys.argv[1]](*sys.argv[2:])
