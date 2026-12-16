"""LY-ECO-1.0 portable verifier. Run in the extracted folder using Python 3.10+."""
import base64
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys


def need(test, why):
    if not test:
        raise ValueError(why)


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
    entries=read(root/"sha256.json")
    required={"verify_delivery.py","临沂自组与委托试算.html","README.md","data/fees.json",
            "data/history/LOCAL.json","research/evidence_manifest.json","receipts/audit.json"}
    need(required<=entries.keys() and len(entries)>100,"incomplete inventory")
    for name,sha in entries.items():
        f=root/name
        need(f.resolve().is_relative_to(root) and f.is_file() and not f.is_symlink() and
             digest(f)==sha,"changed entry "+name)
    return len(entries)


def same(left,right,label):
    def canonical(obj):
        return json.dumps(obj,sort_keys=True,allow_nan=False,ensure_ascii=False,separators=(",",":"))
    need(canonical(left)==canonical(right),"verification failed for "+label)


def import_at(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    item=importlib.util.module_from_spec(spec)
    sys.modules[name]=item
    spec.loader.exec_module(item)
    return item


def reductions(rows,raw,book,stream):
    counts={row["j"]:0 for row in rows}
    need(len(counts)==len(rows),"duplicate cost profile")
    for x,(a,j) in zip(raw,stream,strict=True):
        if x["prepared"]:
            counts[j]+=1
    variants=book["relief"]["variants"]
    expected={(g,s) for g in ("all","loose","loose_one","loose_many")
              for s in ("original","material","repack","prep")}
    need(len(variants)==len(expected) and {(v["group"],v["stages"]) for v in variants}==expected,
         "missing or duplicate exemption")
    for row in variants:
        tag=row["group"]
        use=[x for x in rows if tag=="all" or x["kind"]=="LOOSE" and (
                tag=="loose" or (tag=="loose_one")==bool(x["oneOnly"]))]
        mask=row["stages"]
        after=[r["total"]-(r["packing"] if mask!="original" else 0)-
               (r["extra"] if mask=="prep" else r["repack"] if mask=="repack" else 0) for r in use]
        fees=sum(r["packing"]*counts[r["j"]] for r in use) if mask!="original" else 0
        all_fees=sum((r["total"]-v)*counts[r["j"]] for r,v in zip(use,after))
        # A ticket with no positive amount left after work includes exact break-even.
        same([len(use),sum(r["net"] for r in use),sum(after),sum(v>=r["net"] for r,v in zip(use,after)),
              sum(counts[r["j"]] for r in use),fees,all_fees,book["bridge"]["delta"]["cost"]-fees,
              -book["bridge"]["delta"]["directOnly"]-all_fees],
             [row[k] for k in ("tickets","grossNet","reduced","remaining","count30","companyMaterial",
                               "localLaborAndPack","extraCompany","extraDirect")], "cost exemption "+tag+"/"+mask)


def verify(home):
    # Loading the archived standard-library-only code avoids the development workspace and site-packages.
    code=home/"source/experiments/linyi_economics"
    import_at("econ_verify",code/"__init__.py")
    layer=import_at("projection",home/"source/experiments/linyi_viability/layer.py")
    from econ_verify import (atoms, sourcebook, bridge, witness, lots, audit_lots, tariff, necessary,
                             refine, alternate, focus, exports)
    data=home/"data"
    rec=home/"receipts"
    check=read(rec/"quality.json")
    spec=read(code/"design.json")
    old=read(home/"source/experiments/linyi_viability/design.json")
    for key,(name,sha) in read(code/"studies.json").items():
        manifest=rec/"history"/name/"manifest.json"
        m=read(manifest)
        need(digest(manifest)==sha and m["status"]=="SUCCESS" and m["mode"]==key and
             not any(m[k] for k in ("production","optimization","dispatch_authorized")), "core receipt")
    get=lambda k:read(data/(k+".json"))
    f={k:read(rec/(k+".json")) for k in ("source","costs","bridge","tariff","witness","lots",
        "nonadditive","relief","upper","detail","robust","point")}
    f["groups"]=get("lots")
    m,ps,veh,g,rate=[get(k) for k in ("model","profiles","CONT_vehicles","groups","rate")]
    anchors=get("anchors")
    atoms.check_scope(spec,m,ps,rate)
    vehicles=atoms.fleet_rows(spec,veh)
    origins,labels=sourcebook.source(ps,m,g,anchors,get("fees"),get("coverage"),rate)
    same(origins,f["source"],"coverage")
    same(labels,get("labels"),"declaration status")
    costs,profiles=sourcebook.prep(ps,m)
    same(costs,f["costs"],"material and jobs")
    same(tariff.analyze(ps,m,veh,anchors,rate,get("ceilings")),f["tariff"],"pricing")
    ext,local,buses,ret=[get(k) for k in ("history/EXT","history/LOCAL","history/buses","history/local_buses")]
    args=[ext,local,buses,ret,m,ps,rate]
    same(bridge.reconcile(*args,get("previous")["cases"]),f["bridge"],"paired bridge")
    same(witness.verify_ledger(*args),f["witness"],"independent witness")
    same(bridge.witness_keys(f["bridge"]),f["witness"],"paired arithmetic")
    reductions(profiles,local,f,m["stream"])
    lag=sorted(y["exit"]-x["exit"] for x,y in zip(ext,local,strict=True) if y["prepared"])
    same(dict(n=len(lag),sumS=sum(lag),minimum=min(lag),p50=lag[(len(lag)-1)//2],
              p90=lag[(9*len(lag)-1)//10],maximum=max(lag)),f["relief"]["delays"],"delay")
    same(lots.solo_comparison(ext,buses),f["nonadditive"],"cancellation examples")
    same(lots.summarize(f["groups"],vehicles),f["lots"],"lot summaries")
    detail=audit_lots.audit(local,ret,ps,m,vehicles,f["groups"],f["lots"])
    receipt=read(rec/"audit.json")
    need(all(receipt[k]==v for k,v in detail.items()),"independent lots")
    print("Verified baseline, withdrawal groups and all ledger entries",flush=True)
    floor=old["rates"]["floor"]
    same(necessary.scan(ext,buses,m,ps,g["sender"],vehicles,spec),f["upper"],"rolling caps")
    same(refine.assess(f["upper"],ext,buses,ps,m,g["sender"],vehicles,spec,
          get("packing"),floor,layer.floor_area),f["detail"],"extra costs")
    print("Verified optimistic and restricted ceilings",flush=True)
    same(alternate.compare(ext,buses,ps,m,g,vehicles,spec,floor,f["upper"]),f["robust"],"gate sensitivity")
    point,checks=focus.assess(ps,m,g,ext,buses,vehicles,spec,floor,f["robust"])
    same(point,f["point"],"replay sensitivity")
    same(checks,get("checks"),"group sensitivity trace")
    tables=exports.tables(f)
    index=read(rec/"tablebook.json")
    need(set(index["files"])==set(tables),"wrong table list")
    for name,rows in tables.items():
        csv=home/"tables"/name
        need(csv.read_bytes()==exports.encoded(rows) and digest(csv)==index["files"][name]["sha256"] and
             index["files"][name]["rows"]==len(rows)-1, "CSV "+name)
    html=home/"临沂自组与委托试算.html"
    embedded=re.search(r'data-sha="([a-f0-9]{64})">([A-Za-z0-9+/=]+)</script>',html.read_text(encoding="utf-8"))
    raw=gzip.decompress(base64.b64decode(embedded[2]))
    need(hashlib.sha256(raw).hexdigest()==embedded[1]==index["feedHash"] and
         digest(html)==read(rec/"browser.json")["sha"]==read(rec/"build.json")["sha256"],"view identity")
    ui=json.loads(raw)
    downloads=ui.pop("exports")
    need(len(downloads)==7,"export actions")
    for k,val in downloads.items():
        need(k in tables and val==(home/"tables"/k).read_text(encoding="utf-8-sig"), "export text")
    same(ui,exports.compact(f),"display")
    need(check["technical"]=="PASS" and check["business"]=="NO_GO" and
         f["bridge"]["delta"]["cost"]==19851592 and detail["better"]==0 and
         all(r["floorTarget"]==0 for r in f["robust"]["rows"]) and
         all(c["lineCount"]==c["dailyCount"]==0 for c in point["cases"]),"conclusions")
    return dict(technical="PASS",business="NO_GO",production=False,optimization=False,
                tickets=len(ext),ledger=len(f["witness"]),**detail,tables=len(tables),
                tableRows=sum(len(rows)-1 for rows in tables.values()),windows=len(f["upper"]["results"]),
                definitionChecks=len(f["robust"]["rows"]),changeFen=f["bridge"]["delta"]["cost"])


if __name__=="__main__":
    home=Path(__file__).resolve().parent
    print("Files",inventory(home),flush=True)
    if sys.argv[1:]!=["--files"]:
        print(json.dumps(verify(home)))
