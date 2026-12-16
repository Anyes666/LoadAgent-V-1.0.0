"""Check a controlled delivery on Python 3.10+ using only standard library.
Usage from this directory: python -B verify_delivery.py
Run with --files for a quick checksum check only.
"""
import base64
import csv
import gzip
import hashlib
import json
import re
import sys
from pathlib import Path
from collections import defaultdict,Counter
from xml.etree.ElementTree import parse

def require(ok,msg):
    if not ok:
        raise ValueError(msg)

def sha(p):
    h=hashlib.sha256()
    with p.open("rb") as stream:
        for chunk in iter(lambda:stream.read(1024**2),b""):
            h.update(chunk)
    return h.hexdigest()

def read(p):
    return json.loads(p.read_bytes())

def manifest(root):
    index=read(root/"sha256.json")
    require(len(index)>100 and "verify_modes.py" in index and "临沂运输经营模式.html" in index,"invalid index")
    for name,h in index.items():
        path=(root/name).resolve()
        require(path.is_relative_to(root) and path.is_file() and sha(path)==h,"hash mismatch "+name)
    return len(index)

def native(root,part):
    d=root/"AnyLogic"/part
    info=read(d/"engine.json")
    require(info["engine"]=="com.anylogic.engine.Engine" and info["experiment"]=="Audit" and
       sha(d/"engine.json")==(d/"complete.txt").read_text().strip()
       and sha(d/"clock.json")==info["clock_sha256"] and sha(d/"result.json")==info["result_sha256"],"engine proof")
    code=parse(d/"LinyiWarehouseDES.alp").findtext(".//AdditionalClassCode")
    match=re.search(r'String encoded = String\.join\("",\s*([A-Za-z0-9+/=",\s]+)\);',code)
    compressed="".join(re.findall(r'"([A-Za-z0-9+/=]+)"',match[1]))
    data=gzip.decompress(base64.b64decode(compressed,validate=True))
    require(hashlib.sha256(data).hexdigest()==info["input_sha256"],"project input")
    payload=json.loads(data)
    clocks=read(d/"clock.json")
    ticks=set(t for timeline in clocks.values() for t in timeline)
    require(list(clocks)==info["scenarios"]==[v["id"] for v in payload["scenarios"]]
            and all(sorted(set(v))==v for v in clocks.values())
            and max(ticks)==info["last_s"]==info["time"] and len(ticks)==info["ticks"],"engine clocks")
    return payload,read(d/"result.json")

def zone(rows,inputs,until,actual):
    # Half-open intervals. Keep all unserved inventory through the observation endpoint.
    ledger=defaultdict(lambda:[0,0,0])
    backlog=[0,0,0]
    for t,request in zip(rows,inputs,strict=True):
        items=t["book"] or [request[4],request[3],1]
        for k,n in enumerate(items):
            ledger[t["handover"]][k]+=n
            if t["exit"] is None:
                backlog[k]+=n
            else:
                ledger[t["exit"]][k]-=n
    current=[0,0,0]
    peaks=[0,0,0]
    total=[0,0,0]
    past=exceed=0
    cap=actual["outside"]
    ledger[until]
    for t in sorted(ledger):
        if any(x>y for x,y in zip(current,cap["limit"])):
            exceed+=t-past
        for k,n in enumerate(ledger[t]):
            total[k]+=current[k]*(t-past)
            current[k]+=n
            peaks[k]=max(peaks[k],current[k])
        past=t
    require(total==cap["integrals"] and peaks==cap["peak"] and current==backlog==actual["stockAtClose"]
            and exceed==cap["overSeconds"],"residence and inventory")

def links(data,rows,buses):
    need=Counter((v["cut"]//86400,v["cut"],v["pool"]) for v in buses)
    byday=Counter()
    allowed=Counter()
    for (d,t,g),n in need.items():
        byday[d,g]+=n
        allowed[d,g]+=min(n,1+data[g]["quota"])
    day=sum(max(0,n-2*(1+data[g]["quota"])) for (d,g),n in byday.items())
    window=len(buses)-sum(allowed.values())
    joint=len(buses)-sum(min(x,2*(1+data[g]["quota"])) for (d,g),x in allowed.items())
    return day,window,joint

def price_check(risk,case,orders,buses):
    # Recheck tight integer quote bounds on the original booked quantities.
    def charge(i,rate):
        v,g,_=orders[i]["book"]
        return (max(g*16000,5*v)*rate+8*10**9)//(16*10**9)
    base=case["account"]["beforeTransfer"]
    def gain(q,protection):
        return base-sum(max(v["extra"] if protection else 0,sum(charge(i,q) for i in v["ids"])) for v in buses)
    q=risk["alreadyMeets"]
    v=q["buyer_max_rate_fen"]
    if v is None:
        require(gain(0,False)<=0,"missing buyer ceiling")
    else:
        require(gain(v,False)>0>=gain(v+1,False),"buyer ceiling")
    s=q["seller_min_rate_fen"]
    def valid(x):
        return all(sum(charge(i,x) for i in j["ids"])>=j["extra"] for j in buses)
    require(valid(s) and (s==0 or not valid(s-1)),"carrier minimum")
    if risk["protectedGrid"]:
        p=risk["protectedGrid"]["maxRate"]
        require(gain(p,True)>0>=gain(p+1,True),"protected ceiling")

def historical_limits(root,record):
    # Directly recount each threshold on the same 14 rows. Do not assign a
    # historic contribution to a modelled truck or assume verified spare space.
    anchors=read(root/"data/anchors.json")
    reported=read(root/"evidence/annex.json")["historic"]
    floors={300_000,record["cases"]["30_C4E"]["ledger"]["cases"]["salary_0"]["floor"],
            record["shared"]["C4E"]["guarantee"]["salary_0"]}
    require(len(anchors)==len({r["ref"] for r in anchors})==14 and set(reported)=={str(v) for v in floors},
            "anchor identities")
    for threshold in floors:
        scores=[int(r["margin"]>=threshold and r["net"]-r["fee"]>=threshold) for r in anchors]
        eligible=[i for i,x in enumerate(anchors) if x["issues"]==[]]
        require(reported[str(threshold)]==dict(all=len(anchors),passing=sum(scores),eligible=len(eligible),
            jointlyPassing=sum(scores[i] for i in eligible)),"historic threshold")

def verify(root):
    from verify_modes import verify as settle
    from verify_contract import audit as contract
    counts=settle(root)
    require(counts["cases"]==32 and counts["status"]=="PASS","case checks")
    print(json.dumps(counts,ensure_ascii=False),flush=True)
    ev=root/"evidence"
    a=read(ev/"summary.json")
    supplement=read(ev/"supplement.json")
    joined=a["cases"]|supplement["cases"]
    terms=read(ev/"risk.json")
    caps=read(ev/"rights.json")
    pools=read(root/"data/pools.json")
    proofcount=0
    for d in (1,7,14,30):
        old=None
        for name in ("fixed","C4"):
            model,answer=native(root,f"{name}/{d}")
            if name=="fixed":
                old=read(root/f"data/model{d}.json")
                require(model==old,"sealed inputs")
            for scene in model["scenarios"]:
                key=scene["id"]
                label=f"{d}_{key}"
                orders,buses=[read(root/f"data/{k}/{label}.json") for k in ("orders","buses")]
                rows=model["layers"][scene["arm"]]
                for t,q,record in zip(orders,rows,answer[key]["events"],strict=True):
                    require(record==[t["status"],*[t[k] if t[k] is not None else -1 for k in ("bus","loadStart","loadEnd","exit")]],"source event")
                    if name=="C4":
                        require(q[6:]==[t["cutoff"],t["exit"]] and t["handover"]==q[0],"appointment")
                if key!="M1":
                    zone(orders,rows,old["end"],supplement["capacity"][label])
                if name=="C4":
                    require(list(links(pools,orders,buses))==[caps[label][k] for k in ("dailyShort","slotShort","combinedShort")],"rights")
                if label in terms["quotes"]:
                    price_check(terms["quotes"][label],joined[label],orders,buses)
                if key=="R":
                    geo=read(root/f"data/geometry/{label}.json")
                    require([x["bus"] for x in geo]==[x["bus"] for x in buses] and all(
                        u["ok"] and not u["safety_certified"] and not u["errors"] and u["units"][0]["owner"]=="BASE" for u in geo),
                        "geometry scope")
                proofcount+=1
        print(f"{d} d verified",flush=True)
    p=root/"AnyLogic/fixed"
    native(root,"fixed/repeat1")
    for file in ("clock.json","result.json","engine.json"):
        require(sha(p/"1"/file)==sha(p/"repeat1"/file),"repeat drift")
    require(proofcount==32,"case count")
    with (root/"tables/10-固定额度缺口票.csv").open(encoding="utf-8-sig",newline="") as f:
        actual=list(csv.DictReader(f))
    require(len(actual)==len({z["票行"] for z in actual})==caps["30_C4E"]["affectedTickets"],"shortage cross-check")
    record=contract(root)
    require(record==read(ev/"contract_scope.json"),"contract supplement")
    historical_limits(root,record)
    return dict(technical="PASS",business="NO_GO",native=9,repeat=True,contractScopes=96,marginChecks=48,
                historicalThresholds=3,**counts)

if __name__=="__main__":
    root=Path(__file__).resolve().parent
    print("Files matched",manifest(root),flush=True)
    if sys.argv[1:]!=["--files"]:
        print(json.dumps(verify(root),ensure_ascii=False))
