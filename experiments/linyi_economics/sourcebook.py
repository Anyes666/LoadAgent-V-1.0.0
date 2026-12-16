"""What can the existing development records identify? No extrapolated authority."""
from collections import Counter
from math import prod
from statistics import median

from .atoms import PREP, need, stage, totals, wait, buy

FIELDS = ("tickets","pieces","g","v","net","gross","oneMargin","missingMargin","negativeMargin",
          "external","externalN","externalBlank","externalZero","line","sameLine",
          "charge","overlap","positiveOverlap","anonymousStrict")
LABOR = ("base","rejoin","repack","bind","build","put","both","vehicle","freight","packing")


def aggregate(rows):
    a = totals(rows, FIELDS)
    a.update(confirmed=0, prohibited=0, unknown=a["tickets"])
    return a


def entry(p,t,f,rate):
    net = f["净运费"]
    ext = f["结算外转费"]
    due = f["合计运费"]
    need(p["netFreightFen"] == net == due-sum((f[k] or 0) for k in
        ("现返","欠返","送货费","结算外转费")) and p["freightFen"] == due, "net bridge")
    need(p["physicalAuthority"] is False and p["actualIdentity"] is None and
         p["actualDeclaration"] is None and p["actualRestraint"] is None, "review rights again")
    price = buy(p["declaredMm3"], p["weightG"], rate)
    exposure = min(max(ext or 0, 0), price)
    return dict(tickets=1,pieces=p["pieces"],g=p["weightG"],v=p["declaredMm3"],net=net,gross=due,
                oneMargin=f["单票毛利"] or 0,missingMargin=int(f["单票毛利"] is None),
                negativeMargin=int((f["单票毛利"] or 0)<0),external=ext or 0,externalN=int((ext or 0)>0),
                externalBlank=int(ext is None),externalZero=int(ext==0),line=f["结算干线费"],
                sameLine=int(f["结算干线费"]==net),charge=price,overlap=exposure,
                positiveOverlap=int(exposure>0),anonymousStrict=int(t["eligible"]))


def source(ps, model, groups, anchors, fees, coverage, rate):
    send, old, dep = (groups[k] for k in ("sender","prior","depart"))
    need(len(send)==len(ps)==len(fees)==1399 and {p["id"] for p in ps}==fees.keys()
         and len(old)==30 and len(anchors)==len(dep)==14 and
         all(a["day"] < "2026-04-01" for a in anchors), "cohorts")
    records = [entry(p,t,fees[p["id"]],rate) for p,t in zip(ps,model["templates"],strict=True)]
    scopes = [stage(p,t) for p,t in zip(ps,model["templates"])]
    labels = [(o,p["stop"]) for o,p in zip(send,ps)]
    match = {(o,s) for o,s in old if s}
    one = {(o,a["stop"]) for a,o in zip(anchors,dep) if a["stop"]}
    six = [(o,a) for o,a in zip(dep,anchors) if a["stop"] and a["contract"]]
    contract = {(o,a["stop"]) for o,a in six}
    week = {(o,a["stop"]) for o,a in six if a["ref"]=="H09"}
    seen = {o for o,_ in old}
    need(len(six)==6 and len(week)==1 and week<=contract<=one<=match, "batch ladder")
    selected = {"all":set(labels),"origin":{x for x in labels if x[0] in seen},
                "prior":match,"single":one,"contract":contract,"week":week}
    ladder=[]
    for name, pairs in selected.items():
        ix = [j for j,key in enumerate(labels) if key in pairs]
        q = [records[j] for j in ix]
        subset = aggregate([x for x in q if x["anonymousStrict"]])
        row = dict(scope=name,matchingPairs=len(set(labels)&pairs),knownPairs=len(pairs),
                   total=aggregate(q),strict=subset)
        ladder.append(row)
        if name in coverage["matches"]:
            a = coverage["matches"][name]
            need([a[x] for x in ("pairs","templates","eligible","netFen")] ==
                 [len(pairs),len(q),subset["tickets"],row["total"]["net"]], "previous counts")
    gates = [dict(group=s,**aggregate([r for r,z in zip(records,scopes) if z==s])) for s in
             ("STRICT","PHYSICAL","IDENTITY","STANDARD","EXPERT","ISO")]
    by_point=[]
    for stop in sorted({p["stop"] for p in ps}):
        ix=[j for j,p in enumerate(ps) if p["stop"]==stop]
        h=[j for j in ix if records[j]["anonymousStrict"]]
        by_point.append(dict(stop=stop,departments=len({send[j] for j in ix}),tickets=len(ix),
           match=sum(labels[j] in match for j in ix),contract=sum(labels[j] in contract for j in ix),
           strictMatch=sum(labels[j] in match for j in h),strict=len(h),net=sum(records[j]["net"] for j in ix),
           strictNet=sum(records[j]["net"] for j in h),standard=sum(scopes[j] not in ("ISO","EXPERT") for j in ix)))
    need(sum(z["tickets"] for z in gates)==sum(x["tickets"] for x in by_point)==1399 and
         sum(x["strict"] for x in by_point)==197, "denominators")
    exposure = sum(records[k%len(ps)]["overlap"] for _,k in model["stream"])
    flags=[dict(j=j,authorization=None,prohibition=None,cohort=scopes[j],registered=labels[j] in match,
                contract=labels[j] in contract,overlapFen=records[j]["overlap"]) for j in range(len(ps))]
    return dict(ladder=ladder,groups=gates,points=by_point,contractDays=len({a["day"] for _,a in six}),
                contracts=len(six),overlap30=exposure,canAssign=None,datesIndependent=False,
                linkedTickets=0,eligibleObserved=None), flags


def labor_row(p,t,jobs,normal,workers):
    units = p["units"]
    n,pieces = len(units),p["pieces"]
    kind = p["kind"]
    need([x["op"] for x in jobs[-6:-1]] == list(PREP) and normal==jobs[:-6]+jobs[-1:]
         and jobs[-1]["op"]=="HANDOFF" and jobs[2]["op"] in ("REVIEW","DWS"), "prep sequence")
    paid = {x["op"]:x["seconds"]*sum(role in workers for role in x["roles"]) for x in jobs[:-1]}
    g,v = sum(x["grossG"] for x in units),sum(prod(x["mm"]) for x in units)
    tare = sum(x["tareG"] for x in units)
    s = sum(sum(x["times"][op] for op in ("POSITION","PRESENT","LOAD")) for x in units)
    pack = {"BUNDLE":500,"LOOSE":300,"SKID":3500,"FRAME":3500}[kind]*n
    need(p["packed"] == [v,g,1] and g==p["weightG"]+tare==t["g"] and v==t["v"] and
         s==t["load"] and sum(paid.values())==t["paid"] and pack==t["pack"] and
         paid["REPACK"]==240+60*(pieces+n) and paid["BIND"]==35*n and
         sum(x["pieces"] for x in units)==pieces, "reconstruction")
    inc = sum(paid[k] for k in PREP)
    parts = dict(base=t["paid"]-inc,rejoin=paid["REJOIN"],repack=paid["REPACK"],bind=paid["BIND"],
                 build=paid["BUILD"],put=paid["PUTAWAY"],both=4*s,vehicle=6000*s//3600,
                 freight=wait(2260+s),packing=pack)
    total=sum(parts.values())
    return dict(kind=kind,tickets=1,pieces=pieces,units=n,multi=sum(x["pieces"]>1 for x in units),
        oneOnly=int(all(x["pieces"]==1 for x in units)),dws=int(jobs[2]["op"]=="DWS"),g=p["weightG"],
        v=p["declaredMm3"],tare=tare,extraV=v-p["declaredMm3"],net=t["net"],load=s,**parts,
        total=total,extra=inc,atRisk=int(total>=t["net"]),perTicket=240,perPiece=60*pieces,perUnit=60*n)


def prep(ps,model):
    rows=[]
    for j,t in enumerate(model["templates"]):
        if t["eligible"]:
            rows.append(dict(j=j,**labor_row(ps[j],t,model["bulk"][str(j)]["jobs"],
                              model["plain"][j]["jobs"],model["rules"]["roles"])))
    out=[]
    for label in ("ALL","LOOSE","BUNDLE","SKID","FRAME"):
        q = [r for r in rows if label=="ALL" or r["kind"]==label]
        z = totals(q,[k for k in q[0] if k not in ("j","kind")])
        a = sorted(x["total"] for x in q)
        z["p90"] = a[(len(a)*9+9)//10-1]
        z["twiceMedian"] = int(2*median(a))
        need(z["total"] == sum(z[k] for k in LABOR) and z["repack"]==z["perTicket"]+z["perPiece"]+z["perUnit"],
             "detailed costs")
        out.append(dict(kind=label,**z))
    loose = [r for r in rows if r["kind"]=="LOOSE"]
    strands = [dict(group=q,**totals([r for r in loose if r["oneOnly"]==n],
          ("tickets","pieces","units","net","packing","extra","total","atRisk","g","v","tare","extraV")))
          for n,q in ((1,"single"),(0,"combined"))]
    return dict(categories=out,loose=strands,fixedDirectFen=4*415+wait(415,6000)+wait(45,6000)),rows
