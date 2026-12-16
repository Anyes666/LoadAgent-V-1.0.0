"""Detached LY-LOAD-1.0 verifier. Run from the extracted package using python -B -I -S -X utf8 verify_release.py."""
import base64
import gzip
import hashlib
import importlib.util
from fractions import Fraction
from pathlib import Path
from math import prod
import json
import re
import sys


def need(ok,message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20),b""):
            h.update(chunk)
    return h.hexdigest()


def inventory(root):
    root=root.resolve()
    items=read(root/"sha256.json")
    need({"verify_release.py","README.md","research/evidence_manifest.json","data/history/EXT.json",
        "receipts/quality.json","receipts/lock.json","临沂装载与运费核查.html"}<=items.keys(),"incomplete inventory")
    for name,h in items.items():
        file=root/name
        need(file.resolve().is_relative_to(root) and file.is_file() and not file.is_symlink()
             and digest(file)==h,"entry changed "+name)
    return len(items)


def same(a,b,k):
    def representation(x):
        return json.dumps(x,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(",",":"))
    need(representation(a)==representation(b),"mismatch "+k)


def verify_receipts(root):
    manifest=read(root/"receipts/lock.json")
    for name,h in manifest["inputs"].items():
        need(digest(root/"data"/(name+".json"))==h,"changed development ledger")
    files=root/"source/experiments/linyi_loading_rules"
    for name,h in manifest["files"].items():
        need(digest(files/name)==h,"protocol drift")
    reports=root/"research"
    evidence=read(reports/"evidence_manifest.json")
    for r in evidence["files"]:
        need(digest(reports/r["path"])==r["sha256"],"study evidence")
    need(read(reports/"run_contract.json")["status"]=="NO_GO","business scope")
    src=importlib.util.spec_from_file_location("sealedload",files/"__init__.py")
    package=importlib.util.module_from_spec(src)
    sys.modules["sealedload"]=package
    src.loader.exec_module(package)
    return read(files/"design.json")


def accounting(ps,model,rec,ext,local,buses,rate,lots,prior,drivers):
    """Recompute bookings using fractions, then independently settle every affected departure."""
    from sealedload.cash import stream_check,reset,restate
    groups=stream_check(ps,model,rec,ext,local,buses,rate)
    book={}
    detail={}
    need(len(lots)==len(groups)==640,"group count")
    for variant in ("OLD","C36","C65"):
        values,prices,changed,bills=reset(ps,rec,model,local,buses,prior,rate,variant)
        payments=[]
        material=release=0
        was=[]
        for i,x in enumerate(local):
            j=model["stream"][i][1]%len(rec)
            p=ps[j]
            switch=x["prepared"] and ((rec[j]["gate"]=="L1" and variant!="OLD") or
                                      (rec[j]["gate"]=="B1" and variant=="C65"))
            if switch:
                need(p["pieces"]==1 and x["packing"]>0,"bare conditions")
                v=prod(p["units"][0]["articleMm"])
                g=p["weightG"]
                release+=360
                was.append(i)
            else:
                v,g=x["book"][:2]
                material+=x["packing"]
            payment=Fraction(rate[0],rate[1])*max(Fraction(v,3200000000),Fraction(g,1000000))
            payments.append(int(payment+Fraction(1,2)))
        need(prices==payments and [v["i"] for v in changed]==was and release==values["jobSeconds"],"carton price")
        def amount(ids):
            if len(ids)==0:return 0
            minimum=12090+sum(2*local[i]["work"] for i in ids)
            return max(minimum,sum(payments[i] for i in ids))
        departure=[amount(z["ids"]) for z in buses]
        net=sum(z["net"]-z["transfer"]-z["preWait"]-z["postWait"]-z["readyWait"] for z in local)
        need(net-sum(departure)-values["payroll"]-material==values["profit"],"cash identity")
        a=[]
        for ids,lot in zip(groups,lots,strict=True):
            charge,_=restate(ids,lot,ps,rec,model,local,buses,prices,variant)
            refund=0
            for j in {local[i]["bus"] for i in ids}:
                refund+=departure[j]-amount(set(buses[j]["ids"])-set(ids))
            need(refund==charge["refunded"],"unearned refund")
            a.append(charge)
        ready=[(k,s) for k,s in enumerate(a,1) if s["state"]=="OK"]
        def best(c):
            n,g=max((c(s),-k) for k,s in ready)
            return dict(group=-g,fen=n)
        maximum=max(q["net"] for q in a)
        values.update(ready=len(ready),allMaxNet=maximum,allMaxLot=next(k for k,q in enumerate(a,1) if q["net"]==maximum),
          minFee=min(v["cost_fen"] for v in drivers),netCap=best(lambda s:s["net"]),
          zeroAddedCap=best(lambda s:s["refunded"]+s["avoid"]),cashCap=best(lambda s:s["refunded"]+s["avoid"]-s["additional"]))
        book[variant]=values
        detail[variant]=dict(accounts=a,changed=changed,bills=bills)
    return book,detail


def embedded(page):
    m=re.search(r'data-sha="([0-9a-f]{64})">([A-Za-z0-9+/=]+)</script>',page.read_text(encoding="utf8"))
    need(m is not None,"missing evidence")
    value=gzip.decompress(base64.b64decode(m[2],validate=True))
    need(hashlib.sha256(value).hexdigest()==m[1],"modified page")
    return json.loads(value)

def verify(root):
    n=inventory(root)
    cfg=verify_receipts(root)
    from sealedload import triage,ownership,layouts,witness,stress,sides,boundary,follow,exports,plots
    def data(name):
        return read(root/"data"/(name+".json"))
    f={}
    def match(label,a):
        same(read(root/"receipts"/(label+".json")),a,label)
        f[label]=a
    def raw(label,a):
        same(read(root/"detail"/(label+".json")),a,label)
    ps,model=data("profiles"),data("model")
    ext,local=data("history/EXT"),data("history/LOCAL")
    buses=data("history/buses")
    lots=data("lots")
    fleet=sorted((v for v in data("CONT_vehicles")["templates"] if v["source"]=="CONTRACT"),key=lambda x:x["mm"][0])
    need([t["mm"][0] for t in fleet]==cfg["contractLengths"],"truck lengths")
    census,records=triage.classify(ps,data("labels"),model)
    match("census",census)
    raw("tickets",records)
    owned={key:data("own/"+key) for key in ownership.ARMS}
    previous=data("previous")
    anchors=ownership.analyze(previous,data("via"),data("sensitivity"),data("rights"),owned,data("anchors"),fleet)
    match("anchors",anchors)
    books,ledger=accounting(ps,model,records,ext,local,data("history/local_buses"),data("rate"),lots,previous,fleet)
    match("books",books)
    raw("paired",ledger)
    f["paired"]=ledger
    tests={}
    scores={}
    joint={}
    for mode in cfg["scenarios"]:
        k=mode["code"]
        tests[k]=layouts.cases(mode,ps,model,records,fleet,lots,ledger[mode["box"]]["accounts"],witness.audit)
        raw(k,tests[k])
        prior=tests[mode["compare"] or k]
        scores[k]=layouts.aggregate(mode,tests[k],prior,tests["S"],len(fleet))
        joint[k]=stress.common(tests[k],prior,mode,scores[k])
    match("layouts",scores)
    match("common",joint)
    buy,visits=sides.purchases(cfg,ps,model,records,fleet,anchors,owned["N0"],owned["N2"],data("matches"))
    match("purchase",buy)
    raw("visits",visits)
    match("delay",stress.steps(buy,anchors))
    bounds,windows=boundary.upper(cfg,ps,model,records,ext,buses,fleet,data("priorPolicy"),data("layerPolicy"),data("oldRobust"))
    match("bounds",bounds)
    raw("windows",windows)
    summary,review=follow.inspect_all(cfg,ps,model,records,ext,buses,fleet,data("priorPolicy"),data("layerPolicy"),windows)
    match("follow",summary)
    raw("follow_rows",review)
    grid=exports.tables(f,ps,records,fleet,tests,visits,windows)
    proof=read(root/"receipts/tablebook.json")
    for key,rows in grid.items():
        saved=(root/"tables"/key)
        need(exports.encode(rows)==saved.read_bytes() and len(rows)==1+proof["files"][key]["rows"] and
             digest(saved)==proof["files"][key]["sha256"],"CSV changed "+key)
    need(set(grid)==set(proof["files"]),"table group")
    whole=exports.payload(f,cfg,ps,model,records,fleet,tests,lots,visits,grid)
    same(embedded(root/"临沂装载与运费核查.html"),whole,"interactive file")
    f["floorExample"]={k:{**{j:tests[k][6]["geom"][j] for j in ("rows","depth")},"state":tests[k][6]["state"]}
                        for k in ("P","C36","C65")}
    figures=plots.draw(f)
    for k,s in figures.items():
        need((root/"figures"/k).read_bytes()==s.encode("utf8"),"chart changed "+k)
    total=sum(len(t) for t in tests.values())
    eligible=sum(s["eligible"] for s in scores.values())
    better=sum(s["saved"] for s in scores.values())
    need(total==28800 and eligible==23457 and better==0 and len(windows)==1026,"scope")
    result=dict(technical="PASS",business="NO_GO",release=False,optimization=False,verifiedFiles=n,templates=len(records),
            flow=len(ext),lots=len(lots),cases=total,positions=sum(s["vertices"] for s in scores.values()),
            staticAndClock=eligible,cheaper=better,preload=len(visits["fill"]),dedicated=len(visits["separate"])*len(fleet),
            remainingRows=len(windows),scanSeconds=summary["pointClocks"],frozen=buy["frozen"],zero=buy["zero"],
            tables=len(grid),csvRows=sum(len(t)-1 for t in grid.values()),charts=len(figures),embedded=True)
    return result


if __name__=="__main__":
    print(json.dumps(verify(Path(__file__).resolve().parent),ensure_ascii=False))
