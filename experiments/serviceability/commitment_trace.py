"""Read the other departures in the single frozen 39-ticket booking; run no solver."""
import argparse
from collections import Counter
import json
from pathlib import Path
from .booking_challenge import ARCHIVE, HASH_SEED, csv_table, load, sha


def run(batch,out):
    evidence=batch/"simulation/booking-challenge-01/original-39-selected-before-comparison.json"
    proof=load(evidence)
    rows=load(ARCHIVE/"orders.json")
    observed=csv_table(ARCHIVE/"world/trips.csv")
    trips={t["trip_id"]:t for t in observed}
    source_order={r["id"]:r for r in csv_table(ARCHIVE/"world/orders.csv")}
    target=sorted([t for t in observed if t["route"]=="兰州"],key=lambda t:sha((HASH_SEED+t["trip_id"]).encode()))[0]
    called,start,depart=map(int,[target["called"],target["start"],target["depart"]])
    with (ARCHIVE/"world/events.jsonl").open(encoding="utf8") as f:
        record,=[e for line in f if (e:=json.loads(line))["kind"]=="CALLED" and
                 (e["vehicle_id"],e["cycle"])==(target["vehicle_id"],int(target["cycle"]))]
    orig=set(record["booking_order_ids"])
    final=set(json.loads(target["orders_json"]))
    units={p["cargo_id"] for p in proof["redacted_positions"]}
    chosen=set()
    for o in rows:
        hashes={sha((HASH_SEED+h["id"]).encode()) for h in o["hus"]}
        if hashes & units:
            assert hashes <= units and o["id"] in orig
            chosen.add(o["id"])
    assert len(orig)==39 and len(chosen)==36 and len(final)==23 and final<=chosen<=orig
    groups={}
    for name,keys in (("selected_extra",chosen-final),("original_not_selected",orig-chosen)):
        tickets_per_trip=Counter(source_order[i]["trip_id"] for i in keys)
        fate=[]
        for t,n in sorted(tickets_per_trip.items(),key=lambda x:int(trips[x[0]]["depart"])):
            actual=trips[t]
            fate.append(dict(orders=n,other_model=actual["vehicle_type"],
                other_called_minus_target_call_s=int(actual["called"])-called,
                other_start_minus_target_start_s=int(actual["start"])-start,
                other_depart_minus_target_depart_s=int(actual["depart"])-depart,
                other_depart_minus_target_call_s=int(actual["depart"])-called))
        groups[name]=dict(tickets=len(keys),other_tours=len(fate),observed_fates=fate)
    cfg=load(ARCHIVE/"world/config.json")
    final_hus=sum(len(o["hus"]) for o in rows if o["id"] in final)
    desired_hus=len(units)
    earliest=called+cfg["response_seconds"]
    first_possible=earliest+cfg["feed_seconds"]+desired_hus*cfg["loading_seconds_per_hu"]+cfg["departure_seconds"]
    assert earliest==start and start+cfg["feed_seconds"]+final_hus*cfg["loading_seconds_per_hu"]+cfg["departure_seconds"]==depart
    sources=[evidence,ARCHIVE/"orders.json",*(ARCHIVE/"world"/k for k in ("orders.csv","trips.csv","events.jsonl","config.json"))]
    data=dict(target_timing=dict(called=called,start=start,depart=depart),groups=groups,
              fixed_call_strict_gate=dict(original_hus=final_hus,candidate_hus=desired_hus,
                                          original_tickets_delayed_if_all_remain_on_trip=len(final),
                                          earliest_candidate_depart_s=first_possible,
                                          minimum_delay_s=first_possible-depart),
              sources_sha256={k.name:sha(k.read_bytes()) for k in sources})
    out.mkdir(parents=True,exist_ok=False)
    (out/"results.json").write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(groups)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--run",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    run(a.run.resolve(),a.out.resolve())
