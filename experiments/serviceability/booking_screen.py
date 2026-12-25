"""Audit observed reservation manifests and certify a bounded lower-tariff substitution screen."""
import argparse
from collections import Counter,defaultdict
import csv
import json
from pathlib import Path

from .cohort import ROOT, TRUCKS, sha, pack_orders, sequence, ordered_check, Rejected, check_geometry
from batch_pack import _boxes, _layout


def layout(ids, orders, truck, limit):
    if not ids:
        return "NO_MEMBERS"
    rows = [orders[key] for key in ids]
    if limit == 52:
        picked, trial = pack_orders(rows,truck=truck,max_hus=limit)
        if len(picked) != len(ids) or set(picked) != set(ids):
            return "NO_FULL_PROPOSAL"
    else:
        # Terminal manifests already exist. Call the same constructor on the fixed group,
        # since the booking wrapper explicitly rejects every max_hus argument above 52.
        cargo = _boxes(rows)
        if (len(cargo)>limit or sum(b["kg"] for b in cargo)>truck["max_kg"]+1e-7 or
            sum(o["m3"] for o in rows)>truck["max_m3"]+1e-7 or
            sum(b["x"]*b["y"]*b["z"]/1e6 for b in cargo)>truck["max_m3"]+1e-7):
            return "SCALAR_REJECT"
        trial = _layout(cargo,truck)
        if trial is None:
            return "NO_FULL_PROPOSAL"
    units = {h["id"]:h for o in rows for h in o["hus"]}
    try:
        proposal = sequence(trial,units)
        ordered_check(proposal,units,truck)
    except Rejected:
        return "REJECTED_BY_ORDERED_CHECK"
    return check_geometry(rows,proposal,truck)["status"]


def run(runpath,out):
    arm=ROOT/"artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock/factorial/1/C"
    world=arm/"world"
    paths=[world/k for k in ("orders.csv","trips.csv","events.jsonl","config.json","costs.csv")]
    table=arm/"orders.json"
    def readcsv(name):
        with (world/name).open(encoding="utf-8-sig",newline="") as f:
            return list(csv.DictReader(f))
    initial={o["id"]:o for o in json.loads(table.read_bytes())}
    conf=json.loads((world/"config.json").read_bytes())
    for name,truck in TRUCKS.items():
        assert all(truck[k] == conf["truck_specs"][name][k] for k in ("length_cm","width_cm","height_cm","max_kg","max_m3"))
    tariffs=conf["tariff"]["quotes_cents"]
    bookings={}
    with (world/"events.jsonl").open(encoding="utf8") as f:
        for line in f:
            event=json.loads(line)
            if event["kind"]=="CALLED":
                key=event["vehicle_id"],int(event["cycle"])
                assert key not in bookings
                bookings[key]=event
    cash={r["trip_id"]:int(r["amount_cents"]) for r in readcsv("costs.csv") if r["component"]=="TRANSPORT"}
    shipped={r["id"]:r["trip_id"] for r in readcsv("orders.csv")}
    lane_census=defaultdict(Counter)
    by_lane=defaultdict(list)
    for t in readcsv("trips.csv"):
        lane=t["route"]
        c=lane_census[lane]
        c["trips"]+=1
        key=t["vehicle_id"],int(t["cycle"])
        event=bookings.get(key)
        if event is None:
            c["no_call_event"]+=1
            by_lane[lane].append((t,None,[],[]))
            continue
        called=int(t["called"])
        assert event["t"]==called and event["vehicle_type"]==t["vehicle_type"]
        assert event["offered_quote_cents"]==cash[t["trip_id"]]==int(t["locked_quote_cents"])
        final=json.loads(t["orders_json"])
        planned=event["booking_order_ids"]
        assert set(final)=={k for k,v in shipped.items() if v==t["trip_id"]}
        assert all(initial[k]["ready"]<=called and initial[k]["route"]==lane for k in planned)
        c["with_call_event"]+=1
        c["same_membership"]+=set(planned)==set(final)
        c["eventual_new_orders"]+=len(set(final)-set(planned))
        late=sum(initial[k]["ready"]>called for k in final)
        unopened=sum(initial[k]["open"]>called for k in final)
        c["final_tickets_unready_at_call"]+=late
        c["final_tickets_unopened_at_call"]+=unopened
        c["trips_with_final_unready"]+=late>0
        c["trips_with_final_unopened"]+=unopened>0
        c["final_tickets"]+=len(final)
        by_lane[lane].append((t,event,planned,final))
    sample=[]
    for lane, series in sorted(by_lane.items()):
        selected=sorted(series,key=lambda x:sha(("R02-BOOKING-SCREEN-v1|"+x[0]["trip_id"]).encode()))[:4]
        for rank,(t,event,planned,final) in enumerate(selected,1):
            item=dict(lane=lane,rank=rank,actual_model=t["vehicle_type"],linked=event is not None,
                      actual_fare_cents=cash[t["trip_id"]],alternatives=[])
            sample.append(item)
            if event is None:
                continue
            item.update(booking_tickets=len(planned),final_tickets=len(final),
                        final_membership_identical=set(planned)==set(final),
                        eventual_unready_at_booking=sum(initial[k]["ready"]>event["t"] for k in final))
            for model,price in sorted(tariffs[lane].items(),key=lambda x:x[1]):
                if price >= item["actual_fare_cents"]:
                    continue
                item["alternatives"].append(dict(model=model,price_cents=price,
                    booking=layout(planned,initial,TRUCKS[model],52),
                    final=layout(final,initial,TRUCKS[model],80)))
            certified=[a["price_cents"] for a in item["alternatives"]
                       if a["booking"]==a["final"]=="GEOMETRY_CERTIFIED"]
            item["conditional_tariff_difference_cents"]=(item["actual_fare_cents"]-min(certified)) if certified else None
    summary=dict(archive={lane:dict(v) for lane,v in lane_census.items()},sample=sample,
                 sources={p.relative_to(ROOT).as_posix():sha(p.read_bytes()) for p in
                          [*paths,table,runpath/"inputs/booking-design.json"]})
    out.mkdir(parents=True,exist_ok=False)
    (out/"results.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(dict(sum(lane_census.values(),Counter())))
    print([(i["lane"],i["rank"],i.get("conditional_tariff_difference_cents")) for i in sample])


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--run",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    run(a.run.resolve(),a.out.resolve())
