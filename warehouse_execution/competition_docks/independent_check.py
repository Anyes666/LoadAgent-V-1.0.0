"""Independent offline replay of a completed experiment world.

Reads emitted events, never calls an experiment scheduler, policy, or fee helper.
Cent amounts use Decimal ROUND_HALF_UP. Distances are cm; native solvers use
hundredth-centimetre serialization so dimensional comparison tolerance is 0.011 cm.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from math import ceil, isfinite
from pathlib import Path


ROUTES = ("兰州", "哈尔滨", "沈阳于洪", "长春")
EPS = 1.0e-6
EDGE_EPS = 0.011


def charge_cents(start, end):
    if end < start:
        raise ValueError("negative charge interval")
    value = Decimal(max(0,end - start - 1800)) * Decimal(12000) / Decimal(3600)
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def populations(t):
    daylight = 7*3600 <= t%86400 < 19*3600
    return dict(fork=8, crew=4 if daylight else 2, dock=4, staging=52)


def json_file(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def json_lines(path):
    with path.open(encoding="utf-8-sig") as f:
        return [json.loads(line) for line in f if line.strip()]


def csv_rows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class InvalidEvidence(Exception):
    pass


def require(condition, issue, **detail):
    if not condition:
        raise InvalidEvidence(issue + " " + json.dumps(detail, ensure_ascii=False, default=str))


def rolling_objective(evidence, competition, decision, orders, arrival, end, quote=239600):
    """Reconstruct each marginal estimate from the public queue, not its recorded benefit."""
    now=decision["t"]
    options=evidence["options"]
    baseline=options[0]
    ids=baseline["ids"]
    actual=set(decision["visible_ready_ids"])
    require(ids and len(set(ids))==len(ids) and set(ids)<=actual and baseline["delay_s"]==0
            and baseline["objective_delta_cents"]==0 and baseline["eligible"],"COST_bad_baseline")

    def quantities(members):
        hus=[h for i in members for h in orders[i]["hus"]]
        return len(hus),sum(orders[i]["kg"] for i in members),sum(h["l"]*h["w"]*h["h"] for h in hus)

    n=len(ids)
    units,mass,volume=quantities(ids)
    queue=competition["queue"]
    share=max(.25,competition["supply"]["fair_vehicle_share"])
    slots=min(52,competition["available_resources"]["staging"])
    rate=sum(queue[k]/max(3600,min(s,now)) for k,s in (("arrivals_24h",86400),("arrivals_48h",172800)))/2
    capacity=min(52,slots*n/units,33000*n/max(.001,mass),101*n/max(.001,volume))
    demand=(queue["ready_count"]+rate*172800)/share
    target=max(1,min(capacity,demand))
    pressure=min(1,demand/capacity)
    context=evidence["forecast_context"]
    def same(record,terms,issue):
        for name,value in terms.items():
            require(name in record and abs(record[name]-value)<1e-5,issue,field=name,decision=decision["decision_id"])
    same(context,dict(physical_ticket_capacity_estimate=capacity,target_equivalent_tickets=target,
         observed_arrivals_per_hour=3600*rate,market_pressure=pressure,unannounced_demand_weight=.5,
         service_target_start_seconds=43200,fixed_hold_limit_seconds=21600,
         vehicle_arrival_seconds=arrival,oldest_ready_seconds=queue["oldest_ready"]),"COST_observation_estimate_mismatch")
    horizon=min(end,arrival+21600,arrival+int(172800/share),queue["oldest_ready"]+43200)
    etas={i:orders[i]["open"]+120 for i in decision["forecast_ids"]}
    points={300,900,1800,3600,7200,14400,21600,arrival+1800-now,horizon-now}
    points.update(eta-now for eta in etas.values())
    delays=sorted(x for x in points if 0<x<=horizon-now)
    require([o["delay_s"] for o in options]==[0]+delays,"COST_missing_candidate_times")
    same(baseline,dict(cash_cents=quote+charge_cents(arrival,now)),"COST_immediate_liability")
    fast=now+units*30+630
    deadlines=[orders[i]["ready"]+x for i in ids for x in (86400,172800) if fast<=orders[i]["ready"]+x]
    best_delay,best_delta=0,0.
    for option in options[1:]:
        delay=option["delay_s"]
        start=now+delay
        announced={i for i,eta in etas.items() if now<eta<=start}
        members=option["ids"]
        require(len(set(members))==len(members) and set(ids)<=set(members)<=set(ids)|announced,
                "COST_wait_members_not_visible",decision=decision["decision_id"])
        committed=len(members)
        known=committed-n
        fhu,fkg,fvol=quantities(members)
        room=max(0,min((slots-fhu)*n/units,(33000-fkg)*n/max(.001,mass),
                       (101-fvol)*n/max(.001,volume),target-committed))
        exposure=max(0,min(start,21*86400)-now)
        unknown=min(room,.5*max(0,rate*exposure-len(announced))) if queue["ready_count"]==n else 0.
        departs=start+(fhu+ceil(unknown*units/n))*30+630
        guarded=any(limit<departs for limit in deadlines)
        extra=charge_cents(arrival,start)-charge_cents(arrival,now)
        avoided=quote*min(1,(known+unknown)/target)
        service=quote*(delay/43200)*n/target
        held=quote*pressure*(delay/172800)
        delta=extra+service+held-avoided
        same(option,dict(known_extra=known,expected_unannounced_tickets=unknown,expected_departure_s=departs,
             extra_wait_cents=extra,cash_cents=quote+charge_cents(arrival,start),
             avoided_quote_proxy_cents=avoided,service_delay_proxy_cents=service,
             holding_vehicle_proxy_cents=held,objective_delta_cents=delta),"COST_independent_option_mismatch")
        eligible=not guarded and departs<=end and (known>0 or unknown>1e-9)
        require(guarded==option["service_deadline_guard"] and eligible==option["eligible"],
                "COST_option_service_guard_mismatch",decision=decision["decision_id"])
        if eligible and delta<best_delta-.5:
            best_delay,best_delta=delay,delta
    winner=next(o for o in options if o["delay_s"]==best_delay)
    require(evidence["selection"]==winner and evidence["native_order_ids"]==winner["ids"] and
            evidence["predicted_start_seconds"]==now+best_delay and
            evidence["native_action"]==("WAIT" if best_delay else "START"),"COST_selected_action_does_not_match_objective")


def geometry(placed, hus, limits=(1375,245,300)):
    boxes = []
    for item in placed:
        h = hus[item["cargo_id"]]
        sides = tuple(float(item["dim_"+k]) for k in ("x","y","z"))
        origin = tuple(float(item[k]) for k in ("x","y","z"))
        expected = sorted(100*float(h[k]) for k in ("l","w","h"))
        require(all(isfinite(i) for i in sides+origin) and min(sides)>0,
                "invalid_box", hu=h["id"])
        require(all(abs(a-b)<=EDGE_EPS for a,b in zip(sorted(sides),expected)),
                "HU_dimensions_changed", hu=h["id"], actual=sides, expected=expected)
        top = tuple(a+b for a,b in zip(origin,sides))
        require(min(origin)>=-EPS and all(a<=b+EPS for a,b in zip(top,limits)),
                "box_outside_truck", hu=h["id"], origin=origin, far_corner=top)
        for other,corner,far in boxes:
            inter = [min(a,b)-max(c,d) for a,b,c,d in zip(top,far,origin,corner)]
            require(min(inter)<=EPS, "HU_overlap", first=other, second=h["id"], depths=inter)
        boxes.append((h["id"],origin,top))
    by_id={cid:(low,high) for cid,low,high in boxes}
    index={p["cargo_id"]:i for i,p in enumerate(placed)}
    bearing=Counter()
    for cid,low,high in boxes:
        h=hus[cid]
        require(all(abs((high[j]-low[j])-100*h[k])<EDGE_EPS for j,k in enumerate(("l","w","h"))),
                "upright_orientation_changed",hu=cid)
        current=cid
        layers=1
        while by_id[current][0][2]>EPS:
            corner,far=by_id[current]
            lower=[other for other,(a,b) in by_id.items() if abs(b[2]-corner[2])<=EPS
                   and all(a[k]-EPS<=corner[k] and far[k]<=b[k]+EPS for k in (0,1))]
            require(len(lower)==1,"missing_full_footprint_support",hu=current)
            parent=lower[0]; layers+=1
            require(index[parent]<index[current] and layers<=3,"inverted_or_high_stack",hu=current)
            support=hus[parent]
            bearing[parent]+=h["kg"]
            limit=min(support["kg"],support.get("max_top_load_kg",support["kg"]))
            require(support.get("can_stack",True) and not support.get("fragile",False)
                    and bearing[parent]<=limit+EPS,"bearing_limit_exceeded",hu=parent)
            current=parent


def load_source(path):
    rows = json_file(path)
    orders = {o["id"]:o for o in rows}
    hus = {h["id"]:h for o in rows for h in o["hus"]}
    require(len(orders)==len(rows), "duplicate_input_order")
    require(len(hus)==sum(len(o["hus"]) for o in rows), "duplicate_input_HU")
    for o in rows:
        require(sum(h["pieces"] for h in o["hus"])==o["pieces"], "source_piece_mismatch", id=o["id"])
        require(abs(sum(h["kg"] for h in o["hus"])-o["kg"])<1e-4, "source_weight_mismatch", id=o["id"])
    return orders,hus

def as_number(row, key):
    return None if row.get(key) in ("", None) else int(row[key])


def fee_key(row):
    return (row["vehicle_id"], int(row["cycle"]), row["trip_id"] or "", row["component"],
            int(row["start"]), int(row["end"]), int(row["amount_cents"]))


def check_opportunity_windows(orders, vehicles, starts, decs, comps, raw, end, topups=None, mixed=False, unlimited=False):
    """Rebuild opportunity contents and occupancy at each policy call.

    Physical releases and arrivals are visible first. Starts at the same stamp
    consume their orders, vehicle and loading capacity in native call order.
    """
    previous = (-1, "")
    for d in decs:
        t, did = d["t"], d["decision_id"]
        require((t,did)>previous, "decision_order_ambiguous",decision=did)
        previous=(t,did)
    taken={}
    for trip in starts.values():
        for i in trip["ids"]:
            taken[i]=(trip["start"],trip["decision"])
    yard=defaultdict(list)
    for e in raw:
        if e["kind"]=="VEHICLE_ARRIVED":
            yard[e["vehicle_id"]].append((e["t"],e["cycle"]))
    used={(tr["vid"],tr["cycle"]):(tr["start"],tr["decision"]) for tr in starts.values()}
    groups={r:[o for o in orders.values() if o["route"]==r] for r in ROUTES}
    for route in ROUTES:
        groups[route].sort(key=lambda o:(o["ready"],o["id"]))
    contested=Counter()
    cursor=0
    public_vehicles={vid:{"status":"MARKET","eligible":v["eligible"],"return":None,"arrival":None}
                     for vid,v in vehicles.items() if not unlimited}
    for d in decs:
        t, did, route=d["t"],d["decision_id"],d["route"]
        at=(t,did)
        c=comps[d["competition_id"]]
        free=populations(t)
        free["dock"]=1
        free["fork"]=2
        for tr in starts.values():
            if (tr["start"],tr["decision"])>=at:
                continue
            if tr["load_end"] is None or tr["load_end"]>t:
                if tr["route"] == route:
                    free["fork"]-=2
                free["crew"]-=1
            if tr["depart"] is None or tr["depart"]>t:
                if tr["route"] == route:
                    free["dock"]-=1
                free["staging"]-=tr["staging_count"]
        free={k:max(0,v) for k,v in free.items()}
        require(c["available_resources"]==free, "competition_capacity_mismatch",decision=did)
        viable={}
        for vid,info in vehicles.items():
            if route not in info["eligible"]:
                continue
            for arrived,cycle in yard[vid]:
                if arrived<=t and used.get((vid,cycle),(float("inf"),""))>=at:
                    require(vid not in viable, "overlapping_yard_cycles",vehicle=vid)
                    viable[vid]=(arrived,cycle)
        require(sorted(viable)==c["eligible_yard_vehicle_ids"] and viable and
                (d["vehicle_id"] in viable if mixed else d["vehicle_id"]==min(viable,key=lambda v:(viable[v][0],v))) and
                d["cycle"]==viable[d["vehicle_id"]][1], "competition_vehicle_offer_mismatch",decision=did)
        def ready_in(line):
            return [o for o in groups[line] if o["ready"]<=t and taken.get(o["id"],(float("inf"),""))>=at]
        heads={}
        for line in vehicles[d["vehicle_id"]]["eligible"]:
            candidate=next((o for o in groups[line] if o["ready"]<=t and taken.get(o["id"],(float("inf"),""))>=at),None)
            if candidate: heads[line]=(candidate["ready"],candidate["id"],line)
        require(sorted(heads,key=heads.get)==c["eligible_backlogged_routes"], "competition_routes_mismatch",decision=did)
        n=c["event_cursor"]
        require(cursor<=n<=len(raw),"invalid_public_event_cursor",decision=did)
        for e in raw[cursor:n]:
            require(e["t"]<=t,"decision_used_future_event",decision=did)
            vid=e.get("vehicle_id")
            if unlimited and e['kind']=='CALLED':
                public_vehicles[vid] = dict(status='CALLED',eligible=e['eligible'],arrival=None)
            if vid not in public_vehicles:
                continue
            vv=public_vehicles[vid]
            if e["kind"]=="CALLED":
                vv.update(status="CALLED",arrival=e["t"]+1800)
            elif e["kind"]=="VEHICLE_ARRIVED":
                vv.update(status="YARD",arrival=None)
            elif e["kind"]=="START_LOADING":
                vv["status"]="LOADING"
            elif e["kind"]=="DISPATCH":
                vv.update(status="DISPATCHED" if unlimited else "IN_TRANSIT",**{"return":e["return_due"]})
            elif e["kind"]=="VEHICLE_RETURN":
                vv.update(status="MARKET",**{"return":None})
        cursor=n
        require(n==len(raw) or raw[n]["t"]>=t,"stale_physical_event_cursor",decision=did)
        eligible=[v for v in public_vehicles.values() if route in v["eligible"]]
        counts=Counter(v["status"] for v in eligible)
        returns=[v["return"] for v in eligible if v["status"]=="IN_TRANSIT"]
        inbound=[v["arrival"] for v in eligible if v["status"]=="CALLED"]
        expected_supply=dict(eligible_total=len(eligible),market=counts["MARKET"],called=counts["CALLED"],
                             loading=counts["LOADING"],in_transit=counts["IN_TRANSIT"],available_yard=counts["YARD"],
                             fair_vehicle_share=sum(1/len(v["eligible"]) for v in eligible),
                             next_confirmed_return=min(returns,default=None),next_confirmed_arrival=min(inbound,default=None),
                             return_seconds=172800,response_seconds=1800,eligible_backlogged_routes=sorted(heads,key=heads.get))
        if unlimited:
            expected_supply.update(unlimited_social=True,eligible_total=None,market=None,fair_vehicle_share=None,
                                   return_seconds=None,dispatched=counts['DISPATCHED'])
        require(c["supply"]==expected_supply,"future_or_incorrect_supply_signal",decision=did)
        route_queue=ready_in(route)
        if topups is not None:
            from economic_check import verify_rule, expected_yard_vehicle
            params={}
            if mixed:
                from fleet import truck_for, QUOTES
                truck=truck_for(d["vehicle_id"])
                params=dict(truck=truck,quote=QUOTES[route][truck['type']])
                visible=[orders[i] for i in d["visible_ready_ids"]]
                require(d["vehicle_id"]==expected_yard_vehicle(visible,viable,vehicles,route,t),
                        'wrong_vehicle_for_ready_load', decision=did)
            require(verify_rule(route_queue,route,t,0,**params)!='WAIT', 'premature_economic_decision', decision=did)
            if did in topups:
                require(sorted(o['id'] for o in route_queue)==topups[did]['available_ids'],
                        'economic_ready_queue', decision=did)
        oldest=min(o["ready"] for o in route_queue)
        history=[o["ready"] for o in groups[route] if o["ready"]<=t]
        expected_queue=dict(ready_count=len(route_queue),visible_ready_count=len(d["visible_ready_ids"]),
                            beyond_window_count=len(route_queue)-len(d["visible_ready_ids"]),oldest_ready=oldest,
                            oldest_wait_seconds=t-oldest,arrivals_24h=sum(x>t-86400 for x in history),
                            arrivals_48h=sum(x>t-172800 for x in history))
        require(c["queue"]==expected_queue,"future_or_incorrect_queue_signal",decision=did)
        if len(heads)>1: contested[route]+=1
        # 600 s after loading are required for departure under the inclusive
        # common deadline. The public HU budget binds both strategies equally.
        slots=min(free["staging"], max(0,(end-t-630)//30))
        actual=[]; forecasts=[]
        for o in ready_in(route):
            n=len(o["hus"])
            if n<=slots:
                actual.append(o["id"])
                slots-=n
            if len(actual)==52:
                break
        if len(actual)<52:
            announced=sorted((o for o in groups[route] if o["open"]<=t<min(o["ready"],o["open"]+120)),
                             key=lambda o:(o["open"],o["id"]))
            for o in announced:
                n=len(o["hus"])
                if n<=slots:
                    forecasts.append(o["id"]); slots-=n
                if len(actual)+len(forecasts)==52:
                    break
        require(actual==d["visible_ready_ids"] and forecasts==d["forecast_ids"], "causal_public_window_mismatch",decision=did)
    return dict(contested_calls_by_route=dict(contested), contested_call_count=sum(contested.values()))


def check_world(world, source):
    conf = json_file(world/"config.json")
    economic = conf.get('dispatch_rule') == 'ECONOMIC_20H_V1'
    quotes = {route:239600 for route in ROUTES}
    mixed='tariff' in conf
    legacy=dict(length_cm=1375,width_cm=245,height_cm=300,max_kg=33000,max_m3=101)
    if mixed:
        from fleet import TRUCKS, market_terms, truck_for
        require(conf['tariff']==market_terms() and conf['truck_specs']==TRUCKS,'market_terms_changed')
    def profile(vid):
        return truck_for(vid) if mixed else legacy
    def price(route,vid):
        return conf['tariff']['quotes_cents'][route][profile(vid)['type']] if mixed else quotes[route]
    if economic:
        from economic_check import PRICES, verify_path, verify_rule, verify_selection
        quotes = PRICES
        require((mixed or conf['quote_cents_by_route']==quotes) and conf['oldest_service_hours']==20
                and conf['minimum_contribution_cents']==300000 and conf['target_fill']==.5
                and conf['reserved_transfer_bays_per_trip']==4 and conf['trip_hu_search_limit']==80,
                'economic_contract_changed')
    status = json_file(world/"run_status.json")
    require(status["status"]=="COMPLETE", "world_incomplete", status=status["status"])
    require(conf["order_sha256"]==fingerprint(source), "input_sha256_mismatch")
    unlimited = conf['scenario']=='UNLIMITED_SOCIAL'
    end = int(conf["horizon_seconds"])
    if unlimited:
        require(economic and mixed and conf['strategy']=='S1' and conf['vehicles_per_home'] is None,
                'invalid_unlimited_fleet_configuration')
    count = 0 if unlimited else int(conf['vehicles_per_home'])
    require(conf["service_deadline_seconds"]==end, "common_service_deadline_required")
    require(conf["return_seconds"]==(None if unlimited else 48*3600) and conf["response_seconds"]==1800,
            "supply_assumption_changed")
    require(conf["free_seconds"]==1800 and conf["wait_cents_per_hour"]==12000 and
            (economic or conf["quote_cents"]==239600), "cost_assumption_changed")
    require(conf["resource_profile"]=="four-dock-relay-v1" and conf["feed_seconds"]==30 and conf["forklifts_per_dock"]==2 and conf["loading_seconds_per_hu"]==30 and conf["departure_seconds"]==600 and
            conf["staging_hu"]==52 and conf["docks"]==4 and conf["dock_by_route"]==dict(zip(ROUTES,(1,2,3,4))) and conf["forklifts_day_night"]==[8,8]
            and conf["crew_day_night"]==[4,2], "resource_assumption_changed")
    require(conf["strategy_family"]=="optimized" and conf["public_order_limit"]==52 and
            conf["call_mode"] in ("immediate","batch","near_start") and conf["batch_min_orders"]==12 and
            conf["batch_max_wait_seconds"]==10800, "unrecognized_experiment_contract")
    if conf["call_mode"]=="near_start":
        require((conf["near_start_min_orders"],conf["near_start_min_hus"],conf["near_start_age_seconds"])==
                ((30,46,36000) if economic else (22,34,36000)),"unrecognized_call_thresholds")
    orders, hus = load_source(source)
    eventrows=json_lines(world/"events.jsonl")
    arrivals={(e["vehicle_id"],e["cycle"]):e["t"] for e in eventrows if e["kind"]=="VEHICLE_ARRIVED"}
    decs=json_lines(world/"decisions.jsonl")
    raw=json_lines(world/"native.jsonl")
    comps=json_lines(world/"competition.jsonl")
    native={n["native_id"]:n for n in raw}
    decisions={d["decision_id"]:d for d in decs}
    competition={c["id"]:c for c in comps}
    topups=None
    if economic:
        selection_rows=json_lines(world/'topups.jsonl')
        admission_rows=json_lines(world/'financial.jsonl')
        topups={r['decision']:r for r in selection_rows}
        admissions={r['decision_id']:r for r in admission_rows}
        require(len(selection_rows)==len(topups)==len(admission_rows)==len(admissions)
                and topups.keys()==admissions.keys()=={d['decision_id'] for d in decs if d['original_action']=='START'},
                'economic_review_coverage')
    require(len(decisions)==len(decs)==len(comps)==len(competition) and len(native)==len(raw),
            "duplicate_or_missing_decision_record")
    require({d["competition_id"] for d in decs}==set(competition), "competition_id_coverage")
    orig={d["original_native_id"] for d in decs}
    require(orig=={n["native_id"] for n in raw if not n.get("intervention_probe")},
            "orphan_native_decisions")
    for d in decs:
        original=native[d["original_native_id"]]
        used=native[d["native_id"]]
        t=d["t"]
        require(original["t"]==used["t"]==t and t<end and
                original["decision_id"]==used["decision_id"]==d["decision_id"],
                "native_link_mismatch", decision=d["decision_id"])
        review = economic and used['action']=='START'
        if review:
            verify_selection(d,used,orders,topups[d['decision_id']],admissions[d['decision_id']],
                             charge_cents(arrivals[d['vehicle_id'],d['cycle']],t),require,profile(d["vehicle_id"]),price(d["route"],d["vehicle_id"]))
        require(original["action"]==d["original_action"] and (review or used["action"]==d["action"])
                and (not d["intervened"] or (used.get("intervention_probe") and used["applied"])),
                "native_action_mismatch", decision=d["decision_id"])
        require(d["visible_ready_ids"]==original["input_ready_ids"] and
                d["forecast_ids"]==[x[0] for x in original["input_forecasts"]],
                "window_link_mismatch", decision=d["decision_id"])
        require(len(d["visible_ready_ids"])+len(d["forecast_ids"])<=52 and
                len(d["visible_ready_ids"])==len(set(d["visible_ready_ids"])), "window_limit")
        require(all(orders[i]["route"]==d["route"] and orders[i]["ready"]<=t for i in d["visible_ready_ids"]),
                "future_or_wrong_route_order", decision=d["decision_id"])
        for i,eta in original["input_forecasts"]:
            o=orders[i]
            require(o["route"]==d["route"] and o["open"]<=t<o["ready"] and o["open"]+120==eta>t,
                    "future_oracle_or_stale_forecast", decision=d["decision_id"])
        comp=competition[d["competition_id"]]
        require(comp["t"]==t and comp["considered_route"]==d["route"] and comp["vehicle_id"]==d["vehicle_id"]
                and comp["cycle"]==d["cycle"] and d["vehicle_id"] in comp["eligible_yard_vehicle_ids"]
                and d["route"] in comp["eligible_backlogged_routes"], "competition_mismatch")
        identity = "S1_BATCH_V2" if conf["strategy"]=="S1" else "COST_V2_ROLLING_BATCH_V2"
        for entry in (original,used):
            e=entry["native_evidence"]
            require(e["strategy_identity"]==identity and e["observed_at"]==t and
                    e["native_action"]==entry["action"],"optimized_policy_evidence_mismatch",decision=d["decision_id"])
        e=used["native_evidence"]
        require(review or e.get("native_order_ids",[])==d["order_ids"], "optimized_order_membership_mismatch",decision=d["decision_id"])
        if conf["strategy"]=="S1":
            candidate=e["candidate"]; members=candidate["order_ids"]
            require(len(members)==len(set(members)) and set(members)<=set(d["visible_ready_ids"]),
                    "S1_candidate_ineligible",decision=d["decision_id"])
            hu_count=sum(len(orders[i]["hus"]) for i in members)
            mass=sum(orders[i]["kg"] for i in members)
            volume=sum(h["l"]*h["w"]*h["h"] for i in members for h in orders[i]["hus"])
            oldest=min((orders[i]["ready"] for i in members),default=None)
            require(candidate["handling_units"]==hu_count and abs(candidate["kg"]-mass)<1e-6 and
                    abs(candidate["physical_envelope_m3"]-volume)<1e-5 and candidate["oldest_ready"]==oldest,
                    "S1_candidate_aggregate_mismatch",decision=d["decision_id"])
            bounds=e["thresholds"]
            require(bounds=={"tickets":24,"handling_units":36,"capacity_fraction":.8,"maximum_dwell_seconds":43200},
                    "S1_threshold_changed")
            trigger=(len(members)>=24 or hu_count>=36 or max(mass/profile(d["vehicle_id"])["max_kg"],volume/profile(d["vehicle_id"])["max_m3"])>=.8 or
                     (oldest is not None and t-oldest>=43200))
            expected_action="NO_PLAN" if not members else "START" if trigger else "WAIT"
            require(expected_action==used["action"] and (expected_action!="START" or members==e["native_order_ids"]),
                    "S1_action_not_implied_by_thresholds",decision=d["decision_id"])
        else:
            natural=original["native_evidence"]
            arrived=arrivals[d["vehicle_id"],d["cycle"]]
            if natural["native_action"] in ("START","WAIT"):
                rolling_objective(natural,comp,d,orders,arrived,end,quotes[d["route"]])
            if d["action"] in ("START","WAIT"):
                require(abs(d["predicted_total_yuan"]*100-e["predicted_payable_cents"])<1e-5
                        and e["predicted_payable_cents"]==quotes[d["route"]]+charge_cents(arrived,e["predicted_start_seconds"])
                        and e.get("prediction_sha256"),"COST_prediction_mismatch",decision=d["decision_id"])
        if d["intervened"]:
            require(conf["strategy"]=="COST_IMMEDIATE" and original["action"]=="WAIT" and d["action"]=="START"
                    and set(d["order_ids"])==set(d["immediate_alternative_order_ids"]),
                    "unsupported_immediate_counterfactual",decision=d["decision_id"])
        if d["action"]=="START":
            require(e.get("native_placements"),"missing_optimized_packing_evidence",decision=d["decision_id"])
            rule_status=({c["rule_id"]:c["status"] for c in e["checks"]} if conf["strategy"]=="S1"
                         else e["geometry_rule_statuses"])
            require(all(rule_status.get(f"R{i:03}") not in (None,"fail","warn","manual_review") for i in range(1,15)),
                    "native_safety_proof_incomplete_or_blocking",decision=d["decision_id"])
        require(bool(d["trip_id"])==(d["action"]=="START"), "non_start_has_trip")
        if d["action"]=="START":
            require(set(e["native_order_ids"])<=set(d["visible_ready_ids"]), "nonready_start")
    states={i:"NOT_READY" for i in orders}
    vehicles={}
    for i,route in enumerate(ROUTES):
        for j in range(count):
            vid=f"V{i+1}-{j+1:02}"
            eligible=[route] if j%2==0 else [route, ROUTES[(i+1)%4]]
            vehicles[vid]=dict(id=vid,home=route,eligible=eligible,status="MARKET",cycle=0,
                               arrived=None,trip_id=None,called=None)
    holds={k:{} for k in populations(0)}
    started, allocated, placed, opened, released = {}, {}, set(), set(), set()
    billed=[]; expected_fees=[]; total=0; unbooked_edge=[]
    by_time=defaultdict(list)
    previous=-1
    for e in eventrows:
        require(previous<=e["t"]<=end, "event_out_of_order_or_future", kind=e["kind"], t=e["t"])
        previous=e["t"]
        by_time[e["t"]].append(e)
    snaps=defaultdict(list)
    for snap in json_lines(world/"midnight.jsonl"):
        snaps[snap["t"]].append(snap)
    required_midnights=set(range(0,end+1,86400))|{end}
    require(set(snaps)==required_midnights and all(len(snaps[t])==(2 if t==end and t%86400==0 else 1)
                for t in snaps), "midnight_coverage")
    actual_placed_n=0
    checkpoint_holds=0
    vehicle_carry=0
    last_end=None
    expected_call_reasons=Counter()
    for t in sorted(set(by_time)|set(snaps)):
        cutoff_fees=0
        for e in by_time[t]:
            k=e["kind"]
            vid=e.get("vehicle_id")
            v=vehicles.get(vid)
            tid=e.get("trip_id")
            tr=started.get(tid)
            if k=="ORDER_OPEN":
                oid=e["order_id"]
                require(oid not in opened and orders[oid]["open"]==t and e["route"]==orders[oid]["route"],
                        "wrong_open", id=oid)
                opened.add(oid)
            elif k=="ORDER_READY":
                oid=e["order_id"]
                require(oid in opened and oid not in released and orders[oid]["ready"]==t and
                        orders[oid]["pieces"]==e["pieces"] and e["route"]==orders[oid]["route"],
                        "wrong_ready", id=oid)
                states[oid]="READY"
                released.add(oid)
            elif k=="CALLED":
                if unlimited:
                    route=e['demand_route']
                    require(route in ROUTES and e['vehicle_type'] in TRUCKS,'invalid_social_vehicle_offer')
                    slot=list(TRUCKS).index(e['vehicle_type'])+1
                    expected_id=f'SOC{ROUTES.index(route)+1}-{slot:02}-{len(vehicles)+1:05}'
                    require(vid==expected_id and v is None and e['eligible']==[route] and e['cycle']==1,
                            'social_vehicle_reused_or_invalid',vehicle=vid)
                    v=vehicles[vid]=dict(id=vid,home=route,eligible=[route],status='MARKET',cycle=0,
                                         arrived=None,trip_id=None,called=None)
                require(v["status"]=="MARKET" and e["cycle"]==v["cycle"]+1 and v["eligible"]==e["eligible"]
                        and e["demand_route"] in v["eligible"] and e["scheduled_arrival"]==t+1800,
                        "illegal_call", vehicle=vid, t=t)
                ready_rows=[orders[i] for i,st in states.items() if st=="READY" and orders[i]["route"]==e["demand_route"]]
                oldest=min(o["ready"] for o in ready_rows)
                if economic:
                    require(verify_rule(ready_rows,e['demand_route'],t,0,lead=1800,truck=profile(vid),quote=price(e['demand_route'],vid))!='WAIT','premature_economic_call')
                    if conf.get('booking_geometry')=='whole-order-trial-v2':
                        if mixed:
                            require(e['vehicle_type']==profile(vid)['type'] and e['offered_quote_cents']==price(e['demand_route'],vid),'wrong_vehicle_offer')
                        ids=e.get('booking_order_ids',[])
                        require(ids and len(ids)==len(set(ids)) and set(ids)<={o['id'] for o in ready_rows},'booking_ineligible_orders')
                        trial_rows=[orders[i] for i in ids]
                        require(verify_rule(trial_rows,e['demand_route'],t,0,lead=1800,truck=profile(vid),quote=price(e['demand_route'],vid))!='WAIT','ineligible_booking_load')
                        verify_path(e['booking_placements'],{h['id']:h for o in trial_rows for h in o['hus']},profile(vid))

                units=sum(len(o["hus"]) for o in ready_rows)
                gates={"immediate":[(True,"IMMEDIATE")],
                       "batch":[(len(ready_rows)>=12,"BATCH_COUNT"),(t-oldest>=10800,"OLDEST_WAIT_LIMIT")],
                       "near_start":[(len(ready_rows)>=conf['near_start_min_orders'],"NEAR_TICKET_COUNT"),(units>=conf['near_start_min_hus'],"NEAR_HU_COUNT"),
                                     (t-oldest>=36000,"NEAR_AGE_LIMIT")]}
                reason=next((label for passed,label in gates[conf["call_mode"]]+[(end-t<=10800,"CUTOFF_SOON")] if passed),None)
                if conf["call_mode"]=="near_start" or "observed_ready_hus" in e:
                    require(e["observed_ready_hus"]==units,"call_hu_signal_mismatch")
                require(reason is not None and e["call_mode"]==conf["call_mode"] and e["call_reason"]==reason and
                        e["observed_ready_count"]==len(ready_rows) and e["oldest_ready"]==oldest,
                        "illegal_call_timing",vehicle=vid,t=t)
                expected_call_reasons[reason]+=1
                v.update(status="CALLED",cycle=e["cycle"],called=t,arrived=None,trip_id=None)
            elif k=="VEHICLE_ARRIVED":
                require(v["status"]=="CALLED" and e["cycle"]==v["cycle"] and t==v["called"]+1800 and
                        e["eligible"]==v["eligible"], "illegal_arrival", vehicle=vid)
                v.update(status="YARD",arrived=t)
            elif k=="VEHICLE_RETURN":
                require(not unlimited and v["status"]=="IN_TRANSIT" and tid==v["trip_id"] and e["cycle"]==v["cycle"]
                        and t==tr["depart"]+48*3600, "bad_return", vehicle=vid, t=t)
                v.update(status="MARKET",trip_id=None,arrived=None)
                tr["returned"]=t
            elif k=="RESOURCE_ACQUIRED":
                pool,unit=e["pool"],int(e["unit"])
                cap=populations(t)[pool]
                require(unit not in holds[pool] and 1<=unit<=cap and len(holds[pool])<cap,
                        "resource_overlap_or_over_capacity", pool=pool,unit=unit, t=t)
                holds[pool][unit]=tid
            elif k=="RESOURCE_RELEASED":
                pool,unit=e["pool"],int(e["unit"])
                require(holds[pool].get(unit)==tid and tr is not None, "bad_release", trip=tid)
                expected=tr["start"]+30+30*len(tr["hu_ids"])+(600 if pool in ("dock","staging") else 0)
                require(t==expected, "resource_released_out_of_phase", trip=tid,pool=pool,t=t)
                del holds[pool][unit]
            elif k=="START_LOADING":
                did=e["decision_id"]
                d=decisions[did]
                ids=e["order_ids"]
                require(not tr and ids and len(ids)==len(set(ids)) and d["action"]=="START" and
                        d["trip_id"]==tid and d["order_ids"]==ids and d["t"]==t and d["cycle"]==e["cycle"]
                        and d["vehicle_id"]==vid and d["route"]==e["route"], "START_link_mismatch",trip=tid)
                require(v["status"]=="YARD" and v["cycle"]==e["cycle"] and e["route"] in v["eligible"],
                        "ineligible_or_double_vehicle",trip=tid)
                require(all(states[i]=="READY" and orders[i]["route"]==e["route"] and i not in allocated for i in ids),
                        "order_not_ready_or_twice",trip=tid)
                hu_ids={h["id"] for i in ids for h in orders[i]["hus"]}
                require(len(hu_ids)==e["hu_count"], "HU_count_mismatch")
                require(holds["dock"].get(conf["dock_by_route"][e["route"]]) == tid,
                        "wrong_dock_for_destination", trip=tid, route=e["route"])
                owned={k:sum(o==tid for o in units.values()) for k,units in holds.items()}
                cells=min(len(hu_ids),4,52-len(holds['staging'])+owned['staging']) if economic else len(hu_ids)
                require(owned==dict(fork=2,crew=1,dock=1,staging=cells), "missing_resources",trip=tid,owned=owned)
                require(e["locked_quote_cents"]==price(e['route'],vid), "locked_quote_changed")
                evidence=native[d["native_id"]]["native_evidence"]
                plan=admissions[did]['placements'] if economic else evidence.get("native_placements")
                require(plan is not None, "missing_native_START_coordinates", trip=tid)
                require({p["cargo_id"] for p in plan}==hu_ids and len(plan)==len(hu_ids),
                        "native_plan_HU_membership", trip=tid)
                plan_seq=sorted(plan,key=lambda p:(p["load_seq"],p["cargo_id"])) if all("load_seq" in p for p in plan) else plan
                started[tid]=dict(start=t,arrived=v["arrived"],called=v["called"],vid=vid,cycle=v["cycle"],
                                  route=e["route"], decision=did,ids=ids,hu_ids=hu_ids,boxes=[],plan=plan_seq,
                                  load_end=None,depart=None,returned=None,staging_count=cells)
                for i in ids:
                    states[i]="LOADING"; allocated[i]=tid
                expected_fees.append((vid,v["cycle"],tid,"VEHICLE_WAIT",v["arrived"],t,charge_cents(v["arrived"],t)))
                v.update(status="LOADING",trip_id=tid)
            elif k=="CARGO_PLACED":
                oid,hid=e["order_id"],e["hu_id"]
                seq=len(tr["boxes"])+1
                require(hid not in placed and allocated.get(oid)==tid and hid in {h["id"] for h in orders[oid]["hus"]}
                        and tr["vid"]==vid and tr["load_end"] is None and e["seq"]==seq and t==tr["start"]+30+30*seq,
                        "bad_HU_placement", trip=tid,hu=hid)
                dock=ROUTES.index(tr["route"])+1
                if economic:
                    cells=sorted(unit for unit,owner in holds['staging'].items() if owner==tid)
                    require(e['stage_cell']==cells[(seq-1)%len(cells)],'economic_transfer_cell',trip=tid)
                require((e["feeder_id"],e["loader_id"])==(2*dock-1,2*dock)
                        and holds["fork"].get(e["feeder_id"])==holds["fork"].get(e["loader_id"])==tid
                        and e["feed_start"]==tr["start"]+(seq-1)*30
                        and e["handoff"]==e["feed_start"]+30==t-30,
                        "invalid_forklift_relay",trip=tid,hu=hid)
                hu=hus[hid]; box=e["placement"]; planned=tr["plan"][seq-1]
                require(e["pieces"]==hu["pieces"] and abs(hu["kg"]-e["kg"])<1e-6 and
                        box["cargo_id"]==hid==planned["cargo_id"] and all(abs(float(box[a])-float(planned[a]))<=EPS
                        for a in ("x","y","z","dim_x","dim_y","dim_z")), "executed_HU_differs_from_native",hu=hid)
                tr["boxes"].append(box); placed.add(hid); actual_placed_n+=1
            elif k=="LOADING_COMPLETED":
                require(tr["load_end"] is None and v["trip_id"]==tid and t==tr["start"]+30+30*len(tr["hu_ids"])
                        and {b["cargo_id"] for b in tr["boxes"]}==tr["hu_ids"], "load_incomplete", trip=tid)
                tr["load_end"]=t
            elif k=="DISPATCH":
                require(v["status"]=="LOADING" and v["trip_id"]==tid and e["cycle"]==tr["cycle"]
                        and e["order_ids"]==tr["ids"] and e["route"]==tr["route"] and tr["load_end"] is not None
                        and t==tr["load_end"]+600 and e["return_due"]==(None if unlimited else t+48*3600), "invalid_departure",trip=tid)
                require(all(tid not in units.values() for units in holds.values()), "depart_with_resource_hold",trip=tid)
                tr["depart"]=t
                for i in tr["ids"]: states[i]="DEPARTED"
                v["status"]="DISPATCHED" if unlimited else "IN_TRANSIT"
                expected_fees.append((vid,v["cycle"],tid,"TRANSPORT",t,t,price(tr['route'],vid)))
            elif k=="COST_BOOKED":
                require(t==e["end"], "booked_at_wrong_time")
                billed.append(fee_key(e)); total+=e["amount_cents"]
                if e["component"]=="VEHICLE_WAIT_AT_CUTOFF":
                    require(t==end, "cutoff_charge_early")
                    cutoff_fees+=e["amount_cents"]
            elif k=="HORIZON_END":
                require(t==end and last_end is None and e["orders_by_state"]==Counter(states.values())
                        and e["vehicle_state"]=={i:v["status"] for i,v in vehicles.items()}
                        and e["active_holds"]=={k:{str(i):x for i,x in m.items()} for k,m in holds.items()},
                        "bad_terminal_state")
                last_end=t
            elif k!="RESOURCE_BLOCK":
                raise InvalidEvidence("unknown_event "+k)
        for j,snap in enumerate(snaps.get(t,[])):
            require(snap["orders_by_state"]==Counter(states.values()) and snap["vehicle_state"]==vehicles
                    and snap["holds"]=={k:{str(i):x for i,x in units.items()} for k,units in holds.items()},
                    "midnight_state_mismatch",t=t)
            ready_routes={r:sorted(i for i,s in states.items() if s=="READY" and orders[i]["route"]==r) for r in ROUTES}
            require(snap["nondeparted"]==ready_routes and snap["cost_cents_to_date"]==total-
                    (cutoff_fees if t==end and j==0 and len(snaps[t])==2 else 0),
                    "midnight_backlog_or_cost_mismatch",t=t)
            if 0<t<end:
                checkpoint_holds+=int(any(holds.values()))
                vehicle_carry+=int(any(v["status"] in ("CALLED","YARD","LOADING","IN_TRANSIT") for v in vehicles.values()))
    require(last_end==end and len(opened)==len(released)==len(orders), "missing_orders_or_terminal_event")
    require({d["trip_id"] for d in decs if d["action"]=="START"}==set(started), "orphan_START")
    for vid,v in vehicles.items():
        if v["status"]=="YARD":
            expected_fees.append((vid,v["cycle"],"","VEHICLE_WAIT_AT_CUTOFF",v["arrived"],end,charge_cents(v["arrived"],end)))
    expected=Counter(expected_fees)
    require(Counter(billed)==expected and Counter(map(fee_key,csv_rows(world/"costs.csv")))==expected,
            "fee_ledger_mismatch",event_count=len(billed),expected_count=len(expected_fees))
    require(json_file(world/"terminal_vehicles.json")==vehicles, "terminal_vehicle_export_mismatch")
    order_export=csv_rows(world/"orders.csv")
    require(len(order_export)==len(orders) and {r["id"] for r in order_export}==set(orders), "terminal_order_coverage")
    times=[]
    for row in order_export:
        oid=row["id"]; o=orders[oid]; tid=allocated.get(oid); trip=started.get(tid,{})
        require(row["status"]==states[oid] and row["trip_id"]==(tid or "") and row["vehicle_id"]==trip.get("vid","")
                and as_number(row,"depart")==trip.get("depart") and row["route"]==o["route"] and
                int(row["ready"])==o["ready"] and int(row["open"])==o["open"] and int(row["pieces"])==o["pieces"]
                and abs(float(row["kg"])-o["kg"])<1e-6 and abs(float(row["m3"])-o["m3"])<1e-7,
                "terminal_order_export_mismatch",order=oid)
        event=trip.get("depart") is not None
        follow=(trip["depart"] if event else end)-o["ready"]
        require(follow>=0 and (event or follow>=48*3600), "right_censor_followup_inconsistent",order=oid)
        times.append((follow,event))
    trip_export=csv_rows(world/"trips.csv")
    require(len(trip_export)==len(started) and {r["trip_id"] for r in trip_export}==set(started), "trip_export_coverage")
    for row in trip_export:
        tid=row["trip_id"]; tr=started[tid]; ids=tr["ids"]
        kg=sum(orders[i]["kg"] for i in ids); nominal=sum(orders[i]["m3"] for i in ids)
        pieces=sum(orders[i]["pieces"] for i in ids)
        geom_vol=sum(float(b["dim_x"])*float(b["dim_y"])*float(b["dim_z"])/1e6 for b in tr["plan"])
        truck=profile(tr["vid"])
        geometry(tr["boxes"],hus,[truck[k] for k in ("length_cm","width_cm","height_cm")])
        if mixed: require(row["vehicle_type"]==truck["type"],"exported_vehicle_type")
        if economic:
            verify_path(tr['boxes'],{hid:hus[hid] for hid in tr['hu_ids']},truck)
        require(kg<=truck["max_kg"]+EPS and nominal<=truck["max_m3"]+EPS and geom_vol<=truck["max_m3"]+EPS, "capacity_exceeded",trip=tid)
        require(json.loads(row["orders_json"])==ids and row["decision_id"]==tr["decision"]
                and row["vehicle_id"]==tr["vid"] and int(row["cycle"])==tr["cycle"] and row["route"]==tr["route"]
                and int(row["hu_count"])==len(tr["hu_ids"]) and int(row["placed"])==len(tr["boxes"])
                and int(row["pieces"])==pieces and abs(kg-float(row["kg"]))<EPS and abs(nominal-float(row["m3"]))<EPS
                and abs(float(row["hu_envelope_m3"])-geom_vol)<EPS and int(row["locked_quote_cents"])==price(tr['route'],tr['vid']),
                "trip_contents_mismatch",trip=tid)
        require(all(as_number(row,k)==tr[k] for k in ("called","arrived","start","load_end","depart"))
                and as_number(row,"return_due")==(tr["depart"]+172800 if not unlimited and tr["depart"] is not None else None),
                "trip_time_export_mismatch",trip=tid)
        if not unlimited and tr["depart"] is not None and tr["depart"]+172800<=end:
            require(tr["returned"]==tr["depart"]+172800, "missing_return_event",trip=tid)
        expected_status="DEPARTED" if tr["depart"] is not None else ("LOADED" if tr["load_end"] is not None else "LOADING")
        require(row["status"]==expected_status, "bad_trip_terminal_status",trip=tid)
        require(tr["depart"] is not None and tr["depart"]<=end, "accepted_trip_after_common_service_bound",trip=tid)
    complete=sum(flag for _,flag in times)
    performance=json_lines(world/"performance.jsonl")
    expect=Counter((e["decision_id"],"IMMEDIATE_COUNTERFACTUAL" if e.get("intervention_probe") else "NATURAL") for e in raw)
    require(Counter((p["decision_id"],p["call_kind"]) for p in performance)==expect and
            all(isinstance(p["wall_ns"],int) and p["wall_ns"]>0 and isinstance(p["process_cpu_ns"],int)
                and p["process_cpu_ns"]>=0 for p in performance),"policy_performance_coverage")
    competition_evidence=check_opportunity_windows(orders,vehicles,started,decs,competition,eventrows,end,topups,mixed,unlimited)
    require(status["completed"]==complete and status["decisions"]==len(decs), "run_status_mismatch")
    return dict(status="PASS",strategy=conf["strategy"],scenario=conf["scenario"],input_sha256=fingerprint(source),
                native_source_id=conf["policy_sha256"], orders=len(orders), departed=complete,pending=len(orders)-complete,
                dispatched_trips=sum(tr["depart"] is not None for tr in started.values()), accepted_trips=len(started),
                actual_placements_checked=actual_placed_n,native_decisions=len(raw),event_rows=len(eventrows),
                wait_cents=sum(c[-1] for c in expected_fees if c[3]!="TRANSPORT"),
                transport_cents=sum(c[-1] for c in expected_fees if c[3]=="TRANSPORT"),
                within_24h=sum(flag and sec<=86400 for sec,flag in times),
                within_48h=sum(flag and sec<=172800 for sec,flag in times),
                # All unfinished orders have >=48h follow-up. This equals the area under KM to 48h.
                rmst48_hours=sum(min(172800,sec) for sec,_ in times)/3600/len(times),
                interior_midnights_with_work_holds=checkpoint_holds,interior_midnights_with_live_vehicles=vehicle_carry,
                all_midnight_records=sum(map(len,snaps.values())),**competition_evidence,
                common_call_mode=conf["call_mode"], call_reasons=dict(expected_call_reasons), strategy_family=conf["strategy_family"],
                world_files_sha256={p.name:fingerprint(p) for p in sorted(world.iterdir()) if p.suffix in
                                    (".csv",".jsonl") or p.name in ("run_status.json","config.json","terminal_vehicles.json")})


def main():
    args=argparse.ArgumentParser()
    args.add_argument("--world",type=Path,required=True)
    args.add_argument("--orders",type=Path,required=True)
    args.add_argument("--report",type=Path)
    opt=args.parse_args()
    try:
        result=check_world(opt.world,opt.orders)
        code=0
    except Exception as exc:
        import traceback
        result=dict(status="FAIL",error=str(exc),traceback=traceback.format_exc())
        code=1
    result["validator_sha256"]=fingerprint(Path(__file__))
    if opt.report:
        with opt.report.open("x",encoding="utf-8") as f:
            json.dump(result,f,indent=2,ensure_ascii=False)
    print(json.dumps({k:v for k,v in result.items() if k not in ("world_files_sha256","traceback")},ensure_ascii=False))
    raise SystemExit(code)


if __name__=="__main__":
    main()
