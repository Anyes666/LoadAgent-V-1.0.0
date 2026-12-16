"""Synchronize the accepted PLE states. React never recalculates a departure."""
import argparse
from pathlib import Path
import shutil
import subprocess
from .archive import DESIGN,ROOT,HERE,UI,Run,parent,check,read,dump,digest

NAME="临沂连续经营基准.html"


def feed(review):
    _,v,m=parent(review,"review",True)
    with Run("replay","web replay "+review,["web.py"],review=review) as r:
        p,v,_=r.source(review,"review",["summary.json"]+[f"pressure_{d}.json" for d in DESIGN["days"]])
        s=read(p/"summary.json")
        check([s[x] for x in ("nativeIntegrity","accounting","decisionReplay","samePrefixes")]==["PASS"]*4,
              "React requires accepted native output")
        _,source,_=r.source(s["baseline"],"inputs",["orders.json","templates.json"])
        stream=read(source/"orders.json")
        templates={o["id"]:dict(path=o["path"],hard=o["hard"],reason=o["refusal"] or o["checkReason"],
            stop=o["stop"],pieces=o["pieces"],grams=o["weightG"],cube=o["declaredMm3"],
            carrier=o["article"]["carrier"],sentBefore=not o["checkUnsent"]) for o in read(source/"templates.json")}
        book=dict(version=DESIGN["version"],release=False,arms={},days=s["days"],
                  templates=templates,ids=[s["id"] for s in stream],base=[s["base"] for s in stream],
                  names=DESIGN["scenarios"],arrivals=[x["arrival_s"] for x in stream],
                  pressure={str(d):read(p/f"pressure_{d}.json") for d in s["days"]})
        for key,summary in s["cases"].items():
            r.note("Synchronize "+key)
            for ext in ("orders","trips"):
                file=f"{key}_{ext}.json"
                r.pin(file,v/file,m["private_hashes"][file])
            lines=read(v/(key+"_orders.json"))
            trips=read(v/(key+"_trips.json"))
            ix={b["id"]:i for i,b in enumerate(lines)}
            check(all(b["id"]==stream[i]["id"] and b["arrival_s"]==book["arrivals"][i] for i,b in enumerate(lines)),
                  "react order")
            timeline=[[o["start_s"],o["scan_s"],o["ready_s"],o["trip"],
                       o["exit_s"] if o["trip"] is not None else o["handed_s"],o["transfer_s"],
                       o.get("load_start_s"),o.get("load_end_s")] for o in lines]
            roster=[]
            for t in trips:
                ac=t["account"]
                roster.append(dict(stop=t["stop"],truck=t["truck"]["model"],source=t["truck"]["source"],
                    number=t["token"]+1, reason=t["trigger"],times=[t[k+"_s"] for k in
                    ("call","arrive","gate","dock","exit","receipt_proxy")],ids=[ix[i] for i in t["orders"]],
                    cycles=t["plan"]["cycles"],units=len(t["plan"]["placements"]),
                    capacity=[t[k+"Rate"] for k in ("floor","volume","mass")],
                    net=ac["net_freight_proxy_fen"],total=ac["declared_total_proxy_fen"],
                    fee=ac["costs_fen"]["transport"]+ac["costs_fen"]["external_slot"],
                    cost=ac["listed_cost_fen"],contribution=ac["contribution_fen"]))
            check(sum(len(x["ids"]) for x in roster)==summary["sent"] and
                  sum(x["net"] for x in roster)==summary["sums"]["net_freight_proxy_fen"] and
                  sum(x["contribution"] for x in roster)-sum(summary["sums"]["not_dispatched_costs_fen"].values())
                    ==summary["sums"]["contribution_fen"],"react ledger")
            book["arms"][key]=dict(summary=summary,lines=timeline,roster=roster)
            del lines,trips
        dump(r.private/"feed.json",book,True)
        dump(r.out/"replay.json",dict(version=DESIGN["version"],cases=list(book["arms"]),
            review=review,sha256=digest(r.private/"feed.json"),trips=sum(len(v["roster"]) for v in book["arms"].values())))


def build(ident):
    with Run("site","web site "+ident,["web.py","bundle.mjs",*UI.glob("*.*"),ROOT/"package.json",
                                      ROOT/"package-lock.json",ROOT/"tsconfig.json"],replay=ident) as r:
        _,v,_=r.source(ident,"replay",["feed.json"])
        r.note("TypeScript and offline React")
        for label,cmd in [
            ("types",["node",str(ROOT/"node_modules/typescript/bin/tsc"),"--noEmit","--ignoreConfig",
             "--jsx","react-jsx","--target","ES2022","--module","ESNext","--moduleResolution","bundler",
             "--lib","ES2022,DOM","--strict","--skipLibCheck",str(UI/"main.tsx"),str(UI/"ambient.d.ts")]),
            ("build",["node",str(HERE/"bundle.mjs"),str(v/"feed.json"),str(r.private/"交付")])]:
            with (r.private/(label+".log")).open("xb") as log:
                subprocess.run(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,timeout=160,check=True)
        proof=read(r.private/"交付/build.json")
        check(digest(r.private/"交付"/NAME)==proof["sha256"] and digest(v/"feed.json")==proof["payload"],"offline payload")
        dump(r.out/"build.json",proof)


if __name__=="__main__":
    a=argparse.ArgumentParser()
    a.add_argument("mode",choices=["replay","site"])
    a.add_argument("ident")
    args=a.parse_args()
    (feed if args.mode=="replay" else build)(args.ident)
