"""Run four prespecified tiny World pairs changing only the booking quote tie-break."""
import argparse
from collections import Counter
from contextlib import redirect_stdout, redirect_stderr
import csv
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

from .stage_probe import order, NATIVE, ENGINE
from .manifest_run import adapt_world
from .dispatch_manifest import check_dispatch_manifest
import shared_sim


def save(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf8")


def inspect(out,orders):
    strict=check_dispatch_manifest(**adapt_world(out,orders))
    state=json.loads((out/"run_status.json").read_bytes())
    assert strict["status"]=="DEPARTURE_MANIFEST_CERTIFIED" and state["status"]=="COMPLETE"
    def csv_rows(name):
        with (out/name).open(encoding="utf-8-sig",newline="") as s:
            return list(csv.DictReader(s))
    obligations={r["id"]:(int(r["ready"]),int(r["depart"])) for r in csv_rows("orders.csv")}
    assert set(obligations)=={o["id"] for o in orders}
    costs=Counter()
    for c in csv_rows("costs.csv"):
        costs[c["component"]]+=int(c["amount_cents"])
    events=[json.loads(l) for l in (out/"events.jsonl").read_text(encoding="utf8").splitlines()]
    recorded=Counter()
    for e in events:
        if e["kind"]=="COST_BOOKED":
            recorded[e["component"]]+=e["amount_cents"]
    assert costs==recorded
    return dict(ready_depart=obligations,within24=sum(d-r<=86400 for r,d in obligations.values()),
                within48=sum(d-r<=172800 for r,d in obligations.values()),status=strict["status"],
                trips=[dict(model=t["vehicle_type"],tickets=json.loads(t["orders_json"]),called=int(t["called"]),
                       start=int(t["start"]),depart=int(t["depart"])) for t in csv_rows("trips.csv")],
                cash_cents=sum(costs.values()),components_cents=dict(costs))


def world(source,dest,cheap):
    original=shared_sim.World.offers
    differences=[]
    def offers(self,route,vehicles,rows,lead):
        normal=original(self,route,vehicles,rows,lead)
        if not cheap or lead!=shared_sim.RESP or len(normal)<2:
            return normal
        revised=sorted(normal,key=lambda offer:(offer[0][0],offer[0][1],offer[0][4],offer[0]))
        if revised[0][1]["id"]!=normal[0][1]["id"]:
            differences.append(dict(t=self.t,route=route,visible=len(rows),base_model=normal[0][1]["id"],
                                    alternative_model=revised[0][1]["id"],
                                    baseline_tickets=len(normal[0][2]),candidate_tickets=len(revised[0][2])))
        return revised
    argv=["shared_sim.py","--orders",str(source),"--native-root",str(NATIVE),"--scenario",shared_sim.UNLIMITED,
          "--call-mode","near_start","--strategy","S1","--out",str(dest)]
    with (dest.parent/(dest.name+"-console.log")).open("x",encoding="utf8") as fp:
        with redirect_stdout(fp),redirect_stderr(fp),patch.object(sys,"argv",argv),patch.object(shared_sim.World,"offers",offers):
            shared_sim.main()
    save(dest/"rerank-audit.json",differences)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--design",required=True,type=Path)
    parser.add_argument("--out",required=True,type=Path)
    args=parser.parse_args()
    design=json.loads(args.design.read_bytes())["variables"]
    out=args.out.resolve()
    out.mkdir(parents=True,exist_ok=False)
    results={}
    for kg in design["per_hu_kg"]:
        for lag in design["second_ticket_ready_seconds"]:
            name=f"kg{kg}-lag{lag}"
            cell=out/name
            cell.mkdir()
            source=cell/"orders.json"
            group=[order(k,dims=(tuple(design["unit_box_cm"]),)*design["hus_per_ticket"],kg=kg,
                         route=design["single_lane"],opened=t,ready=t,revenue=design["ticket_revenue_yuan"])
                   for k,t in (("K1",0),("K2",lag))]
            save(source,group)
            arms={}
            for arm in ("normal","cheap"):
                world(source,cell/arm,arm=="cheap")
                arms[arm]=inspect(cell/arm,group)
            arms["cheap_minus_normal_cents"]=arms["cheap"]["cash_cents"]-arms["normal"]["cash_cents"]
            arms["ticket_delays_s"]={k:arms["cheap"]["ready_depart"][k][1]-t[1]
                                     for k,t in arms["normal"]["ready_depart"].items()}
            results[name]=arms
            save(cell/"comparison.json",arms)
    save(out/"summary.json",results)
    save(out/"source-sha256.json",{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in
         [args.design,Path(__file__),*sorted(ENGINE.glob("*.py"))]})
    for name,arms in results.items():
        print(name,[arms[k]["cash_cents"] for k in ("normal","cheap")],arms["ticket_delays_s"])


if __name__=="__main__":
    main()
