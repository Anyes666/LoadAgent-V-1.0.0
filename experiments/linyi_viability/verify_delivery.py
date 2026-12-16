"""Verify a controlled offline delivery with Python 3.10+ standard library.
Run python -B verify_delivery.py after extracting, or add --files for the inventory only.
No connection to the workbench, AnyLogic, the original Excel files or the internet.
"""
from collections import Counter
from pathlib import Path
from xml.etree.ElementTree import parse
import base64
import csv
import gzip
import hashlib
import importlib.util
import json
import re
import sys


def need(ok,why):
    if not ok:
        raise ValueError(why)


def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""):
            h.update(block)
    return h.hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def inventory(root):
    checks=read(root/"sha256.json")
    need(len(checks)>100 and set(("verify_delivery.py","verify_cash.py","sweep.py",
           "临沂组车与加装核账.html","README.md","receipts/acceptance_scope.json"))<=set(checks),"incomplete files")
    for k,h in checks.items():
        p=(root/k).resolve()
        need(p.is_relative_to(root) and p.is_file() and not (root/k).is_symlink() and digest(p)==h,"file mismatch "+k)
    return len(checks)


def helper(root,name):
    spec=importlib.util.spec_from_file_location(name,root/(name+".py"))
    code=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(code)
    return code


def canonical(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False,
                                    allow_nan=False).encode()).hexdigest()


def decoded(raw,sha):
    data=gzip.decompress(base64.b64decode(raw,validate=True))
    need(hashlib.sha256(data).hexdigest()==sha,"embedded payload checksum")
    return json.loads(data)


def native(root,which):
    p=root/"AnyLogic"/str(which)
    meta=read(p/"engine.json")
    need((p/"complete.txt").read_text()==digest(p/"engine.json") and
         meta["engine"]=="com.anylogic.engine.Engine" and meta["experiment"]=="Audit" and
         meta["model_class"]=="linyi_warehouse_des.Main" and meta["unit"]=="second" and
         meta["clock_sha256"]==digest(p/"clock.json") and meta["result_sha256"]==digest(p/"result.json"),
         "AnyLogic completion")
    script=parse(p/"LinyiWarehouseDES.alp").findtext(".//AdditionalClassCode")
    m=re.search(r'String encoded = String\.join\("",\s*([A-Za-z0-9+/=",\s]+)\);',script)
    need(m,"native declaration")
    payload=decoded("".join(re.findall(r'"([A-Za-z0-9+/=]+)"',m[1])),meta["input_sha256"])
    ids=[s["id"] for s in payload["scenarios"]]
    results=read(p/"result.json")
    clock=read(p/"clock.json")
    need(ids==meta["scenarios"]==list(results)==list(clock) and len(set(ids))==6,"native groups")
    ticks=set()
    for seq in clock.values():
        need(seq[0]==0 and all(type(v) is int for v in seq) and
             all(x<y for x,y in zip(seq,seq[1:])),"clock order")
        ticks.update(seq)
    need(meta["ticks"]==len(ticks) and max(ticks)==meta["last_s"]==meta["time"],"clock mismatch")
    plain=payload["plain"]
    prep=[payload["bulk"].get(str(j),q) for j,q in enumerate(plain)]
    for s in payload["scenarios"]:
        s["plans"]=prep if s["attach"] else plain
    return payload,results,clock,meta


def ticket_check(stream,events,rows,ps,arm):
    own=arm["selected"]
    need(own==sorted(set(own)),"duplicate declaration")
    chosen=set(own)
    seen=set()
    for i,((ar,j),e,r) in enumerate(zip(stream,events,rows,strict=True)):
        p=ps[j%len(ps)]
        key=r["order"]
        need(key not in seen and r["i"]==i and r["arrival"]==ar and r["day"]==ar//86400 and
             p["id"]==r["base"] and p["stop"]==r["point"] and
             p["netFreightFen"]==r["net"] and p["freightFen"]==r["gross"] and
             p["pieces"]==r["qty"] and p["weightG"]==r["grams"] and p["declaredMm3"]==r["cube"],"template mismatch")
        seen.add(key)
        need((i in chosen)==r["prepared"] and (p["packed"] if i in chosen else p["raw"])==r["book"] and
             [r["ready"],r["call"],r["exit"],r["trip"],r["cutoff"] if r["trip"]<0 else -1]==e[:5] and
             r["scan"]==e[6]+8 and r["unload"]==e[5],"event linkage")



def declarations(payload,arm,dep,groups):
    key=arm["id"]
    offset=(100800 if key[0]=="N" else 57600)
    mode={"0":"none","1":"point","2":"origin"}[key[1]]
    slots=list(range(0,payload["horizon"]//86400,7))
    need(arm["activeDays"]==slots and arm["offsetS"]==offset and arm["scope"]==mode
         and arm["attach"]==(mode!="none"),"group rules")
    selected={}
    stop=arm["offers"][0]["stop"]
    for i,(t,j) in enumerate(payload["stream"]):
        d=t//86400
        if mode=="none" or d not in slots or t-d*86400>offset or j>=1399:
            continue
        p=payload["templates"][j]
        if not (p["eligible"] and p["stop"]==stop and p["fit"]["room"]):
            continue
        if mode=="origin" and groups["sender"][j]!=dep:
            continue
        selected.setdefault(d,i)
    need(arm["selected"]==list(selected.values()),"queue commitment")


def compare_tables(root,book):
    m=read(root/"receipts/tablebook.json")
    need(len(m["files"])==10,"missing tables")
    counts=0
    for name,item in m["files"].items():
        path=root/"tables"/name
        need(digest(path)==item["sha"],"table checksum")
        with path.open(encoding="utf-8-sig",newline="") as stream:
            entries=list(csv.reader(stream))
        need(len(entries)==item["rows"]+1 and all(len(r)==item["fields"] for r in entries),"table shape")
        counts+=item["rows"]
        idx=name.split("_")[0]
        for r in entries[1:]:
            if idx=="01":
                s=book["windows"][r[0]]["cases"][r[1]]
                need(int(r[2])==s["n"] and int(r[4])==s["own"] and round(float(r[30])*100)==s["finance"]["profit"],"total CSV")
            if idx=="03":
                p=book["windows"][r[0]]["pairs"][r[1]]
                need(round(float(r[13])*100)==p["gain"]==sum(round(float(v)*100) for v in r[8:13]),"gain CSV")
            if idx=="07":
                a,=[v for v in book["stats"] if (v["clock"],v["scope"],v["length"],v["side"])==(r[0],r[1],int(r[2]),r[3])]
                need(a["target"]==int(r[7]) and a["maxA"]==round(float(r[16])*100) and
                     a.get("gainMax")== (round(float(r[21])*100) if r[21] else None),"bound CSV")
    return dict(tables=len(m["files"]),tableRows=counts)


def check_control(recomputed,display,archived):
    need("authorized" not in recomputed and display.get("authorized") is False and
         archived.get("authorized") is False and
         dict(recomputed,authorized=False)==display==archived,"independent reconstruction")


def replay_bounds(root,book,profiles,groups,model):
    alt=helper(root,"crosscheck")
    area=helper(root,"layer")
    cap=helper(root,"obligation")
    specs=read(root/"data/design.json")
    meta=root/"receipts"
    d=root/"data"
    vehicles=read(d/"CONT_vehicles.json")
    summary=read(meta/"ceilings.json")
    sufficient=read(d/"sufficient.json")
    need(summary["results"]==book["stats"] and read(meta/"geometry.json")==book["geometry"],"ceiling receipt")
    ob=cap.account(read(d/"anchors.json"),vehicles)
    need(ob["summary"]==book["rights"]["summary"] and ob["detail"]==read(d/"obligations.json"),"whole batch")
    alt.physical(sufficient[0],model,profiles)
    contracts=[v for v in vehicles["templates"] if v["source"]=="CONTRACT"]
    need(sufficient[1]==contracts,"vehicle data")
    layers=0
    for k,t in sufficient[0].items():
        p=profiles[int(k)]
        need(t["sender"]==groups["sender"][int(k)] and p["recipe"]["measuredTopG"] is None and
             not p["recipe"]["crossUnitStack"],"template permission")
        for truck in contracts:
            h=str(min(truck["door_mm"][1],truck["mm"][2]))
            for j,(count,g) in enumerate(((1,0),(2,60000),(2,120000),(3,120000))):
                need(6*area.floor_area(p,truck,count,g)==t["areas"][h][j],"floor method")
                layers+=1
    alt.trace(sufficient,read(d/"history/EXT.json"),read(d/"history/LOCAL.json"),
              read(d/"history/buses.json"),model,groups["sender"])
    def compressed(code):
        return (d/"windows"/(code+".json.gz")).read_bytes()
    verified=alt.independent(sufficient,specs,summary,compressed)
    check_control(verified,book["checks"],read(meta/"comparison.json"))
    return dict(layerChecks=layers,contracts=len(ob["detail"]),financialWindows=verified["vehicleWindows"],
                savings=verified["cashWindows"],ceilings=verified["rows"])


def verify(root):
    sweep=helper(root,"sweep")
    cash=helper(root,"cash")
    body=(root/"临沂组车与加装核账.html").read_text(encoding="utf8")
    m=re.search(r'data-sha="([0-9a-f]{64})">([A-Za-z0-9+/=]+)</script>',body)
    need(m and not re.search(r'<script\s+src=',body),"HTML must be self-contained")
    book=decoded(m[2],m[1])
    need(not book["release"] and book["version"]=="LY-VIA-1.0" and book==read(root/"data/feed.json"),"payload")
    profiles=read(root/"data/profiles.json")
    orders=read(root/"data/orders.json")
    batches=read(root/"data/anchors.json")
    anchors={a["ref"]:a for a in batches}
    labels=read(root/"data/groups.json")
    dep=next(v for x,v in zip(batches,labels["depart"],strict=True) if x["ref"]=="H09")
    rate=read(root/"receipts/rate.json")
    full=read(root/"data/model.json")
    need(len(profiles)==1399 and len({p["stop"] for p in profiles})==24 and
         len({p["lane"] for p in profiles})==12 and len(orders)==41334 and len(anchors)==14,"source")
    need(all(t["same"]==(v==dep) for t,v in zip(full["templates"],labels["sender"],strict=True)),"department tags")
    need(book["sensitive"]==read(root/"receipts/sensitivity.json")["periods"] and
         book["rights"]==read(root/"receipts/rights.json"),"business evidence")
    stats=Counter()
    stats.update(compare_tables(root,book))
    stats.update(replay_bounds(root,book,profiles,labels,full))
    print("Independent financial checks OK",flush=True)
    for d,n in ((1,1399),(30,41334)):
        model,out,ticks,meta=native(root,d)
        snap=read(root/f"receipts/{d}/summary.json")
        need(snap==book["windows"][str(d)] and snap["days"]==d,"scenario data")
        if d==1:
            new,rep,clock,other=native(root,"repeat1")
            need(rep==out and clock==ticks and new==model and other["input_sha256"]==meta["input_sha256"]
                and canonical(out)==snap["logical"] and snap["repeated"],"first day repeat")
        need(len(model["stream"])==n and model["horizon"]==d*86400 and
             model["stream"]==full["stream"][:n] and model["templates"]==full["templates"] and
             all(x[0]==o["arrival_s"] and profiles[x[1]%1399]["id"]==o["base"]
                 for x,o in zip(model["stream"],orders[:n],strict=True)),"sequence")
        for arm in model["scenarios"]:
            k=arm["id"]
            declarations(model,arm,dep,labels)
            case=snap["cases"][k]
            raw=out[k]
            usage=sweep.audit(model,arm,raw)
            need(usage==read(root/f"receipts/{d}/usage/{k}.json"),"resource reconstruction")
            rows,buses,trips=(read(root/f"data/{d}/{fld}/{k}.json") for fld in ("tickets","carrier","own"))
            events=book["sensitive"][str(d)]["arms"][k]["events"]
            for t,t0,e in zip(trips,raw["trips"],events,strict=True):
                a=anchors[t["ref"]]
                need(a["ref"]=="H09" and a["net"]==t["baseNet"] and a["margin"]==t["originalMargin"] and
                     a["tickets"]==t["baseTickets"] and a["stop"]==t["stop"] and a["contract"] is True
                     and t["actualAuthority"] is None and t["geometry"]["ok"] and not t["geometry"]["safetyCertified"]
                     and all(t[k0]==z for k0,z in t0.items()),"historical reference")
                need(e["Bdirect"]==t["ownB"] and e["at"]==arm["offsetS"] and
                     e["ifMidnight"]==e["Bdirect"]-t["baseTickets"]*(e["at"]//18)
                     and e["exit"]==t["exit"]-t["day"]*86400,"time bridge")
            ticket_check(model["stream"],raw["events"],rows,profiles,arm)
            need(all(x["order"]==o["id"] for x,o in zip(rows,orders[:n],strict=True)),"order key")
            proof=cash.verify_case(case,rows,buses,trips,rate,d,k)
            need(proof==snap["controls"][k] and proof["cashResidual"]==0,"cash balance")
            stats.update(cases=1,orderChecks=n,carrierChecks=len(buses),truckChecks=len(trips),
                         totalJobs=usage["operations"])
            del rows,buses
        for k,p in snap["pairs"].items():
            a=snap["cases"][k]
            b=snap["cases"][p["prior"]]
            tests=book["sensitive"][str(d)]["arms"][k]
            need(a["baseBatchHash"]==b["baseBatchHash"] and a["finance"]["revenue"]==b["finance"]["revenue"] and
                 a["finance"]["profit"]-b["finance"]["profit"]==p["gain"]==sum(p["components"].values())==
                 sum(p["items"].values())==sum(z["signed"] for z in tests["periods"])+p["components"]["salary"] and
                 p["fixed"]["noRebatch"]==sum(z.get("frozen",0) for z in tests["events"]),"comparison")
            stats["pairs"]+=1
        print(d,"days OK",flush=True)
    good=[(d,k) for d,b in book["windows"].items() for k,v in b["pairs"].items() if v["conditional"]]
    need(good==[("30","N2")] and stats["cases"]==12 and stats["pairs"]==8 and
         stats["orderChecks"]==256398 and stats["truckChecks"]==36 and
         book["windows"]["30"]["pairs"]["N2"]["gain"]==11172,"claim boundary")
    return dict(technical="PASS",business="NO_GO",production=False,optimization=False,**stats)


if __name__=="__main__":
    home=Path(__file__).resolve().parent
    print("Verified hashes",inventory(home),flush=True)
    if sys.argv[1:]!=["--files"]:
        print(json.dumps(verify(home)))
