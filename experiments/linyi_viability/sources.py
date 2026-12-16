"""Exact registered-department equality, not a transfer or legal-right declaration."""
from collections import Counter
from decimal import Decimal
import sys
from experiments.linyi_warehouse import road
from experiments.linyi_warehouse.money import _fen
from experiments.linyi_operations.income import _rows
from experiments.linyi_calibration import rates
from experiments.linyi_continuous import archive as source, fleet
from experiments.linyi_modes import grounds
from experiments.linyi_modes.layout import eligible
from .register import SPEC,verify,FIXED
from .archive import ROOT,Run,check,read,dump,digest

FILES=FIXED+["sources.py",ROOT/"experiments/linyi_operations/income.py"]


def tickets(r,book,ps,mapping):
    tag=SPEC["development"]
    m=read(r.pin("row_parent",source.OUT/tag/"manifest.json",SPEC["parentHash"],"Frozen development order identities"))
    check(m["status"]=="SUCCESS" and not m["optimization"] and m["run_id"]==tag,"parent status")
    idx=read(r.pin("index",source.CONTROL/tag/"row_index.json",m["private_hashes"]["row_index.json"],"F11 DEV selected rows"))
    lookup={v["row"]:k for k,v in idx.items()}
    keyed={p["id"]:p for p in ps}
    sha=book["sha256"]
    check(len(lookup)==len(ps)==SPEC["templates"] and idx.keys()==keyed.keys() and
        all(v["source"]=="F11" and v["source_sha256"]==sha for v in idx.values()),"source identities")
    fields=("发货部门","目的网点","开单时间","件数","重量","体积","合计运费","净运费")
    send={}
    for row,_,z in _rows(r.pin,{"F11":book},{"F11":sha},"F11","运单号",fields):
        if row not in lookup:
            continue
        ident=lookup[row]
        p=keyed[ident]
        when=road._registration_clock(z["开单时间"])
        check(ident not in send and not fleet._blank(z["发货部门"]) and when and
              when.date()==fleet.CUTOFF.date() and when.hour*3600+when.minute*60+when.second==idx[ident]["opened_s"] and
              mapping.get(z["目的网点"])==p["stop"] and
              Decimal(str(z["重量"]))*1000==p["weightG"] and Decimal(str(z["件数"]))==p["pieces"] and
              Decimal(str(z["体积"]))*10**9==p["declaredMm3"] and
              _fen(z["净运费"],"净运费")==p["netFreightFen"] and _fen(z["合计运费"],"合计运费")==p["freightFen"],
              "historical template value")
        send[ident]=z["发货部门"]
    check(send.keys()==keyed.keys(),"missing F11 source row")
    return [send[p["id"]] for p in ps]


def originals(r,spec,mapping,anchors,vehicles):
    r.pin("F09",fleet.ENTERPRISE/spec["file"],spec["sha256"],"already used F09 pre-cutoff slice")
    rows,counts=rates._read(spec,set(),mapping)
    old=read(r.old("receipts/scope.json"))["source"]
    check(old["F09"]==counts and old["F10"]["prior"]==0 and counts["prior"]==30,"prior count")
    dates=[]
    for it in fleet._records(spec,("发车时间",)):
        if not fleet._blank(it["发车时间"]):
            t=road._registration_clock(it["发车时间"])
            if t<fleet.CUTOFF:
                dates.append(t)
    seen=Counter(x["task"] for x in rows if x["task"] is not None)
    cohort=[(a,t) for a,t in zip(rows,dates,strict=True) if seen[a["task"]]==1]
    check(len(cohort)==14 and [grounds.clean(a,t,i+1,vehicles) for i,(a,t) in enumerate(cohort)]==anchors,
        "batch content or task count drift")
    return rows,[a["pair"][0] for a,t in cohort]


def report(ps,send,anchors,depart,prior,templates):
    def valid(x):
        return x["contract"] is True and bool(x["stop"])
    check(len(send)==len(ps)==len(templates) and len(depart)==len(anchors) and all(type(s) is int for s in send+depart),
          "source coverage")
    check(all(t["eligible"]==bool(eligible(p)) for t,p in zip(templates,ps,strict=True)),"model eligibility")
    allset={(o,s) for o,s in prior if s}
    one={(o,a["stop"]) for a,o in zip(anchors,depart) if a["stop"]}
    six={(o,a["stop"]) for a,o in zip(anchors,depart) if valid(a)}
    selected=[i for i,a in enumerate(anchors) if a["ref"]==SPEC["weekly"]]
    check(len(selected)==1 and valid(anchors[selected[0]]),"preload reference")
    k=selected[0]
    pt=anchors[k]["stop"]
    ref={(depart[k],pt)}
    counts={}
    for name,pairs in (("prior",allset),("single",one),("contract",six),("week",ref)):
        hits=[i for i,p in enumerate(ps) if (send[i],p["stop"]) in pairs]
        cand=[i for i in hits if eligible(ps[i])]
        counts[name]=dict(pairs=len(pairs),templates=len(hits),eligible=len(cand),
                          netFen=sum(ps[i]["netFreightFen"] for i in hits))
    idx=[j for j,p in enumerate(ps) if p["stop"]==pt]
    fit=[j for j in idx if eligible(ps[j]) and templates[j]["fit"]["room"]]
    detail=dict(atPoint=len(idx),eligibleAtPoint=sum(bool(eligible(ps[j])) for j in idx),fits=len(fit),
                nameFits=sum(send[j]==depart[k] for j in fit))
    return dict(n=len(ps),sources=len(set(send)),strict=sum(bool(eligible(p)) for p in ps),singleSources=len(set(depart)),
                pointCount=len({p["stop"] for p in ps}),lanes=len({p["lane"] for p in ps}),
                combined=len({(o,p["stop"]) for o,p in zip(send,ps)}),matches=counts,weekly=detail,
                evidence="registered department labels only",rawAuthority=None,actualSameWarehouse=None)


def run(tag):
    with Run("source","sources "+tag,FILES,design=tag) as r:
        verify(r,tag)
        inv={s["source"]:s for s in read(r.pin("inventory",fleet.INVENTORY,fleet.INVENTORY_HASH,"original source list"))}
        check(fleet.CUTOFF.date().isoformat()==SPEC["cutoff"],"history cutoff")
        points=road._point_map(r.pin,{"stop_mapping":rates.POINTS_HASH})
        ps=read(r.old("data/profiles.json"))
        anchors=read(r.old("data/anchors.json"))
        model=read(r.old("data/model.json"))
        vehicles={t["mm"][0]:t for t in read(r.old("data/CONT_vehicles.json"))["templates"] if t["source"]=="CONTRACT"}
        r.note("Checking template row indices and F11 observed values")
        origins=tickets(r,inv["F11"],ps,points)
        r.note("Checking prior F09 task multiplicity and exact OD labels")
        old,depart=originals(r,inv["F09"],points,anchors,vehicles)
        codes={}
        def code(s):
            return codes.setdefault(s,len(codes))
        send=[code(x) for x in origins]
        bybatch=[code(x) for x in depart]
        prior=[(code(t["pair"][0]),t["stop"]) for t in old]
        result=report(ps,send,anchors,bybatch,prior,model["templates"])
        check((result["n"],result["strict"],result["pointCount"],result["lanes"])==(1399,197,24,12),"cohort")
        dump(r.out/"coverage.json",result)
        dump(r.private/"groups.json",dict(sender=send,depart=bybatch,prior=prior),True)
        r.note("No raw department name, source row or legal entitlement exported")


if __name__=="__main__":
    run(sys.argv[1])
