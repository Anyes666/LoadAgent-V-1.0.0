"""Independently validate reserve decisions and replay every frozen physical-world check."""
import argparse
import json
from math import ceil
from pathlib import Path
from types import FunctionType

import independent_check as frozen

require=frozen.require
IDENTITY="COST_V2_REFERENCE_RESERVE_V1"


def reserve_objective(evidence, competition, decision, orders, arrival, end, quote=239600):
    now=decision["t"]
    opts=evidence["options"]
    ids=opts[0]["ids"]
    actual=set(decision["visible_ready_ids"])
    require(ids and len(set(ids))==len(ids) and set(ids)<=actual,"reserve_unavailable_baseline")
    def measures(members):
        hus=[h for i in members for h in orders[i]["hus"]]
        return (len(hus),sum(orders[i]["kg"] for i in members),
                sum(h["l"]*h["w"]*h["h"] for h in hus),sum(orders[i]["m3"] for i in members))

    def equals(row, expected, where):
        for field,value in expected.items():
            require(field in row and abs(row[field]-value)<1e-5,"reserve_"+where,field=field,decision=decision["decision_id"])

    n=len(ids)
    hu,kg,volume,source_volume=measures(ids)
    target=max(1,min(24,36*n/hu,.8*33000*n/kg,.8*101*n/volume))
    queue=competition["queue"]
    supply=competition["supply"]
    rate=sum(queue[name]/max(3600,min(period,now)) for name,period in (("arrivals_24h",86400),("arrivals_48h",172800)))/2
    cycle=172800
    share=max(.25,supply["fair_vehicle_share"])
    market=supply["market"]
    yard=supply["available_yard"]
    candidates=[cycle+30*hu+630+1800]
    if yard>1: candidates.append(0)
    if market: candidates.append(1800)
    for field,delta in (("next_confirmed_arrival",0),("next_confirmed_return",1800)):
        clock=supply[field]
        if clock is not None: candidates.append(max(0,clock-now)+delta)
    physical=min(candidates)
    remaining=max(0,min(cycle,21*86400-now))
    pressure=min(1,(queue["ready_count"]-n+rate*remaining)/(share*target))
    interval=cycle/share
    gap=physical+pressure*max(0,interval-physical)
    contenders=max(1,len(supply["eligible_backlogged_routes"]))
    retain=min(1,yard/contenders)
    ticket_price=quote/(43200*target)
    oldest=queue["oldest_ready"]
    stop=min(end,oldest+43200)
    trigger=n>=target-1e-9 or now>=stop
    context=evidence["forecast_context"]
    require(context["reference_thresholds"]==dict(tickets=24,handling_units=36,capacity_fraction=.8,maximum_dwell_seconds=43200),
            "reserve_reference_thresholds")
    equals(context,dict(reference_equivalent_tickets=target,reference_trigger_now=trigger,oldest_ready_seconds=oldest,
           service_limit_seconds=43200,observed_arrivals_per_hour=3600*rate,observation_intake_end=21*86400,
           physical_next_vehicle_gap_s=physical,regular_vehicle_gap_s=interval,estimated_next_opportunity_gap_s=gap,
           capacity_pressure=pressure,remaining_feed_s=remaining,competing_routes=contenders,available_yard=yard,
           estimated_retain_factor=retain,service_proxy_cents_per_ticket_second=ticket_price,ready_count=queue["ready_count"],
           fair_vehicle_share=share,return_seconds=cycle,hold_deadline_seconds=stop),"context_mismatch")
    charge=frozen.charge_cents(arrival,now)
    equals(opts[0],dict(eligible=True,cash_cents=quote+charge,delay_s=0,objective_delta_cents=0),"bad_immediate_liability")
    forecast={i:orders[i]["open"]+120 for i in decision["forecast_ids"]}
    def expected(start):
        return max(sum(eta<=start for eta in forecast.values()),rate*max(0,min(start,21*86400)-now))
    if trigger:
        delays=[]
        require("projected_reference_delay_s" not in context,"reserve_spurious_projection")
    else:
        # Directly solve the announced-count threshold and historic-rate threshold separately.
        # When neither threshold arrives first, twelve hours or the observation end wins.
        clocks=[stop-now]
        ordered=sorted(forecast.values())
        needed=ceil(target-n)
        if 0<needed<=len(ordered): clocks.append(ordered[needed-1]-now)
        if rate>0:
            when=max(1,ceil((target-n)/rate))
            if now+when<=21*86400: clocks.append(when)
        limit=max(1,min(clocks))
        # Resolve boundary arithmetic according to the count comparison, incl. exact ties.
        if limit>1 and n+expected(now+limit-1)>=target: limit-=1
        elif limit<stop-now and n+expected(now+limit)<target: limit+=1
        require(context["projected_reference_delay_s"]==limit,"reserve_ref_time_mismatch")
        delays=sorted(s for s in {limit,arrival+1800-now,*[eta-now for eta in ordered]} if 0<s<=limit)
    require([o["delay_s"] for o in opts]==[0]+delays,"reserve_missing_delay_options")
    best=opts[0]
    immediate_depart=now+hu*30+630
    deadlines=[orders[i]["ready"]+d for i in ids for d in (86400,172800) if immediate_depart<=orders[i]["ready"]+d]
    for option in opts[1:]:
        delay=option["delay_s"]
        start=now+delay
        known={i for i,eta in forecast.items() if eta<=start}
        members=option["ids"]
        require(len(members)==len(set(members)) and set(ids)<=set(members)<=set(ids)|known,
                "reserve_option_unavailable_members")
        nh,nk,nv,ns=measures(members)
        room=max(0,min(target-len(members),(competition["available_resources"]["staging"]-nh)*n/hu,
                       (33000-nk)*n/kg,(101-nv)*n/volume,(101-ns)*n/source_volume))
        unknown=min(room,max(0,expected(start)-len(known))) if queue["ready_count"]==n else 0
        additional=len(members)-n
        gain=additional+unknown
        trips=min(1,gain/target)
        extra=frozen.charge_cents(arrival,start)-charge
        service=n*delay*ticket_price
        saved=quote*retain*trips
        recovered=retain*gain*max(0,gap-delay)*ticket_price
        net=extra+service-saved-recovered
        departure=start+30*(nh+ceil(unknown*hu/n))+630
        guarded=any(departure>deadline for deadline in deadlines)
        eligible=gain>1e-9 and not guarded and departure<=end
        equals(option,dict(known_extra=additional,expected_unannounced_tickets=unknown,
               expected_incremental_trip_equivalents=trips,extra_wait_cents=extra,current_ticket_delay_proxy_cents=service,
               expected_extra_trip_proxy_cents=saved,next_opportunity_delay_proxy_cents=recovered,objective_delta_cents=net,
               expected_departure_s=departure,service_deadline_guard=guarded,cash_cents=quote+charge+extra,eligible=eligible),
               "component_mismatch")
        if eligible and net<best["objective_delta_cents"]-.5:
            best=option
    require(evidence["selection"]==best and evidence["native_order_ids"]==best["ids"] and
            evidence["predicted_start_seconds"]==now+best["delay_s"] and
            evidence["native_action"]==("WAIT" if best["delay_s"] else "START"),"reserve_selected_option_mismatch")


def check_world(world, source):
    root=Path(__file__).parent
    config=frozen.json_file(world/"config.json")
    identity=config["strategy_identity"]
    require(config["strategy"] in ("COST","COST_IMMEDIATE") and identity==IDENTITY,
            "reserve_identity_mismatch")
    pins=dict(engine_sha256="shared_sim.py",runner_sha256="reserve_world.py",
              base_cost_sha256="cost_policy.py",rule_reference_sha256="s1_policy.py",
              batch_pack_sha256="batch_pack.py",policy_sha256="reserve_policy.py")
    for field,file in pins.items():
        require(config[field]==frozen.fingerprint(root/file),"reserve_source_mismatch",module=file)
    orders,_=frozen.load_source(source)
    checked=0

    def read_records(path):
        nonlocal checked
        records=frozen.json_lines(path)
        if path.name=="native.jsonl":
            # Validate the true strategy identity before mapping this one field
            # to the wire schema expected by the frozen event replay. The bytes
            # on disk are never edited; every other field is checked unchanged.
            for row in records:
                e=row["native_evidence"]
                require(e["strategy_identity"]==identity and e["source_sha256"]==config["policy_sha256"]
                        and all(e[k]==config[k] for k in ("native_pricing_sha256","native_evaluator_sha256"))
                        and e["geometry_sha256"]==config["batch_pack_sha256"],"reserve_native_source_mismatch")
                if row.get("intervention_probe"):
                    require(e["force_immediate"] and row["action"]=="START" and e["predicted_start_seconds"]==row["t"]
                            and not e["options"],"reserve_bad_immediate_intervention")
                else:
                    require(not e["force_immediate"],"reserve_forced_natural_call")
                    require(e["ready_order_ids"]==row["input_ready_ids"] and
                            e["window_order_ids"]==row["input_ready_ids"]+[i for i,_ in row["input_forecasts"]],
                            "reserve_native_observations_mismatch")
                if row["action"]=="NO_PLAN":
                    require(not e.get("native_order_ids") and not e.get("native_placements"),
                            "reserve_unplanned_cargo")
                elif row["action"]=="WAIT":
                    hus={h["id"]:h for oid in e["native_order_ids"] for h in orders[oid]["hus"]}
                    boxes=e["native_placements"]
                    require(len(boxes)==len(hus) and {p["cargo_id"] for p in boxes}==set(hus),
                            "reserve_forecast_load_membership")
                    frozen.geometry(boxes,hus)
                checked+=1
                row["native_evidence"]=dict(e,strategy_identity="COST_V2_ROLLING_BATCH_V2")
        return records

    original=frozen.check_world
    bindings=dict(original.__globals__,json_lines=read_records,rolling_objective=reserve_objective)
    result=FunctionType(original.__code__,bindings,original.__name__)(world,source)
    require(result["native_decisions"]==checked,"reserve_native_coverage")
    result.update(policy_identity=identity,reserve_native_records_checked=checked,
                  physical_validator_sha256=frozen.fingerprint(Path(frozen.__file__)),
                  validator_sha256=frozen.fingerprint(Path(__file__)))
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--world",type=Path,required=True)
    parser.add_argument("--orders",type=Path,required=True)
    parser.add_argument("--report",type=Path)
    opts=parser.parse_args()
    try:
        result=check_world(opts.world,opts.orders)
    except Exception as exc:
        import traceback
        result=dict(status="FAIL",error=str(exc),traceback=traceback.format_exc())
    if opts.report:
        with opts.report.open("x",encoding="utf8") as f:
            json.dump(result,f,indent=2,ensure_ascii=False)
    print(json.dumps({k:v for k,v in result.items() if k not in ("world_files_sha256","traceback")},ensure_ascii=False))
    return int(result["status"]!="PASS")


if __name__=="__main__":
    raise SystemExit(main())
