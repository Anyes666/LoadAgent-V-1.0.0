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
           "临沂自主组车经营台账.html","README.md","receipts/acceptance_scope.json"))<=set(checks),"incomplete files")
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
    need(ids==meta["scenarios"]==list(results)==list(clock) and len(set(ids))==9,"native groups")
    ticks=set()
    for seq in clock.values():
        need(seq[0]==0 and all(type(v) is int for v in seq) and
             all(x<y for x,y in zip(seq,seq[1:])),"clock order")
        ticks.update(seq)
    need(meta["ticks"]==len(ticks) and max(ticks)==meta["last_s"]==meta["time"],"clock mismatch")
    plain=payload["plain"]
    prep=[payload["bulk"].get(str(j),q) for j,q in enumerate(plain)]
    for s in payload["scenarios"]:
        s["plans"]=prep if s["full"] else plain
    return payload,results,clock,meta


def ticket_check(stream,events,rows,source,ps,book,arm):
    own=arm["selected"]
    need(own==sorted(set(own)),"duplicate declaration")
    chosen=set(own)
    packed=decoded(book["records"][source],source)
    columns=book["columns"]
    seen=set()
    for i,((ar,j),e,r,t) in enumerate(zip(stream,events,rows,packed,strict=True)):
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
        need(t==[int(r[c]) if c=="prepared" else r[c] for c in columns],"HTML ticket mismatch")


def verify(root):
    sweep=helper(root,"sweep")
    cash=helper(root,"verify_cash")
    body=(root/"临沂自主组车经营台账.html").read_text(encoding="utf8")
    m=re.search(r'data-sha="([0-9a-f]{64})">([A-Za-z0-9+/=]+)</script>',body)
    need(m and not re.search(r'<script\s+src=',body),"single file")
    book=decoded(m[2],m[1])
    need(not book["release"] and book["version"]=="LY-OWN-1.0","scope")
    profiles=read(root/"data/profiles.json")
    need(len(profiles)==1399 and len({p["stop"] for p in profiles})==24 and
         len({p["lane"] for p in profiles})==12,"source scope")
    orders=read(root/"data/orders.json")
    anchors={a["ref"]:a for a in read(root/"data/anchors.json")}
    need(len(orders)==41334 and len(anchors)==14,"development set")
    rate=read(root/"receipts/rate.json")
    pair=read(root/"receipts/bridge.json")["results"]
    need(pair==book["comp"] and book["terms"]==read(root/"receipts/terms.json") and
         book["levels"]==read(root/"receipts/scope.json"),"embedded research data")
    control=read(root/"receipts/controls.json")
    stats=Counter()
    for d,n in zip((1,7,14,30),(1399,8680,17700,41334),strict=True):
        model,out,clock,m=native(root,d)
        if d==1:
            _,rep,other,new=native(root,"repeat1")
            need(rep==out and other==clock and new["input_sha256"]==m["input_sha256"] and
                 canonical(out)==control["first"]["logical"]==control["second"]["logical"],"repeat")
        need(len(model["stream"])==n and model["horizon"]==d*86400 and
             all(x[0]==o["arrival_s"] and profiles[x[1]%1399]["id"]==o["base"]
                 for x,o in zip(model["stream"],orders[:n],strict=True)),"arrival prefix")
        snap=read(root/f"receipts/{d}/summary.json")
        need(snap["days"]==d and canonical(out["EXT"]["events"])==read(root/"receipts/acceptance_scope.json")
             ["priorClock"][str(d)],"prior reference")
        for arm in model["scenarios"]:
            k=arm["id"]
            case=snap["cases"][k]
            ui=book["windows"][str(d)][k]
            need(case==ui["summary"],"summary mismatch")
            raw=out[k]
            resource=sweep.audit(model,arm,raw)
            need(resource==read(root/f"receipts/{d}/usage/{k}.json"),"resource reconstruction")
            rows,buses,trips=(read(root/f"data/{d}/{fld}/{k}.json") for fld in ("tickets","carrier","own"))
            need(len(trips)==len(raw["trips"]) and ui["trips"]==trips,"trip count")
            for t,t0 in zip(trips,raw["trips"],strict=True):
                a=anchors[t["ref"]]
                need(a["net"]==t["baseNet"] and a["margin"]==t["originalMargin"] and
                     a["tickets"]==t["baseTickets"] and a["stop"]==t["stop"] and a["contract"] is True
                     and t["actualAuthority"] is None and t["geometry"]["ok"] and not t["geometry"]["safetyCertified"]
                     and all(t[k0]==z for k0,z in t0.items()),"signed lot")
            ticket_check(model["stream"],raw["events"],rows,ui["hash"],profiles,book,arm)
            need(all(x["order"]==o["id"] for x,o in zip(rows,orders[:n],strict=True)),"source id")
            proof=cash.verify_case(case,rows,buses,trips,rate,d)
            need(proof==control["cases"][f"{d}_{k}"] and proof["cashResidual"]==0,"cash closure")
            stats.update(cases=1,orderChecks=n,carrierChecks=len(buses),truckChecks=len(trips),
                         totalJobs=resource["operations"])
            del rows,buses
        for key,val in pair[str(d)]["pairs"].items():
            a=snap["cases"][key]
            b=snap["cases"][val["prior"]]
            need(a["baseBatchHash"]==b["baseBatchHash"] and a["finance"]["revenue"]==b["finance"]["revenue"] and
                 a["finance"]["profit"]-b["finance"]["profit"]==val["gain"]==sum(val["components"].values())==
                 sum(val["items"].values()),"incomparable cohorts")
            stats["pairs"]+=1
        print(d,"days OK",flush=True)
    for title,count in read(root/"receipts/table_counts.json").items():
        with (root/"tables"/(title+".csv")).open(newline="",encoding="utf-8-sig") as f:
            data=csv.reader(f)
            fields=next(data)
            need(sum(1 for row in data if len(row)==len(fields))==count,"table length")
        stats["tables"]+=1
    need(all(stats[k]==control[k] for k in ("orderChecks","carrierChecks","truckChecks","totalJobs")) and
         stats["cases"]==36 and stats["pairs"]==24 and stats["tables"]==14 and
         pair["30"]["pairs"]["WROOM"]["gain"]==-73764 and pair["30"]["pairs"]["ROOM"]["gain"]==4616,
         "aggregate mismatch")
    return dict(technical="PASS",business="NO_GO",production=False,optimization=False,**stats)


if __name__=="__main__":
    home=Path(__file__).resolve().parent
    print("Verified hashes",inventory(home),flush=True)
    if sys.argv[1:]!=["--files"]:
        print(json.dumps(verify(home)))
