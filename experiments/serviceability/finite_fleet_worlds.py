"""Four fixed finite-fleet replays of one equally priced vehicle-identity choice."""
import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import traceback
from unittest.mock import patch

from .hidden_suffix import (ENGINE, ROOT, R04, cents, described_menu, digest, load, real_tender,
                            rows, save, sha, sim, utc, Policy)
from .dispatch_manifest import check_dispatch_manifest
from .manifest_run import adapt_world

LANE = "兰州"
FUTURES = {"HB": "哈尔滨", "CC": "长春"}
ARMS = ("normal", "alternate")
INITIAL, ALTERNATE = "V1-02", "V4-02"
NEW_TICKET = 87000
END = 518400


def ticket(template, identity, route, when):
    boxes = [{**deepcopy(template["hus"][0]), "id": f"{identity}-{i:02}"} for i in range(26)]
    return {**deepcopy(template), "id": identity, "route": route, "pieces": 26, "kg": 10400,
            "m3": sum(b["l"]*b["w"]*b["h"] for b in boxes), "revenue": 18000,
            "open": when, "ready": when, "hus": boxes}


def freeze(out):
    sample = load(R04/"orders.json")[0]
    template = sample["hus"][0]
    assert (template["l"],template["w"],template["h"],template["kg"]) == (.9,.45,.38,400)
    assert not template["can_stack"] and template["max_top_load_kg"]==0
    assert sim.FLEET["LOW"]==2 and len(sim.ROUTES)==4 and sim.TURN==172800
    assert sim.truck_for(INITIAL)==sim.truck_for(ALTERNATE)==sim.TRUCKS["9.6米"]
    assert 10000 < 10400 <= sim.TRUCKS["9.6米"]["max_kg"]
    cfg = load(R04/"normal/config.json")
    assert cfg["engine_sha256"] == sha((ENGINE/"shared_sim.py").read_bytes())
    assert cfg["policy_sha256"] == sha((ENGINE/"s1_policy.py").read_bytes())
    assert cfg["dispatch_rule"] == sim.GATE_MODE == "ECONOMIC_20H_V1"
    assert cfg["strategy"]=="S1" and cfg["call_mode"]=="near_start"
    assert "factor" not in sim.World.vehicle_calls.__globals__
    root=Path(cfg["native_root"])/"snapshots/S1_CROSS_DAY_V1/src/loadagent/domain"
    sources=[R04/"orders.json", R04/"normal/config.json",Path(__file__).resolve(),
        *[Path(__file__).with_name(n) for n in ("hidden_suffix.py","manifest_run.py","certificate_run.py",
                                              "dispatch_manifest.py","independent_certificate.py")],
        *sorted(ENGINE.glob("*.py")), *sorted((root/"rules").rglob("*.py")),root/"packing/loading_sequence.py"]
    out.mkdir(parents=True,exist_ok=False)
    design=dict(frozen_at_utc=utc(), common_cutoff_s=END, fleet="LOW", vehicles_per_home=2,
        actual_return_seconds=sim.TURN, trigger=cfg["call_mode"], quotes_cents=cfg["tariff"]["quotes_cents"],
        first_visible_ticket="A: Lanzhou, 26 boxes, 10400 kg, CNY 18000 at t=0",
        future_open_and_ready_s=NEW_TICKET, futures=FUTURES, arms=ARMS, independent_runs_limit=4,
        single_change="only first actual Lanzhou quote; same menu, cost, truck, ticket IDs and positions",
        first_baseline_hypothesis="V1-02 by final stable-identity key, ties V4-02 on all prior rank fields",
        observed_rights_to_check={INITIAL:["兰州","哈尔滨"],ALTERNATE:["长春","兰州"]},
        restricted_view="selector receives only public eligible-menu list and arm; no full World data",
        evidence="fixed global cutoff; raw OPEN, READY, CALLED, DISPATCH and VEHICLE_RETURN; prefix excludes unpublished state",
        service="per-ticket ready to actual departure, inclusive at 24h and 48h; compare cash separately",
        source_sha256={f.relative_to(ROOT).as_posix():sha(f.read_bytes()) for f in sources})
    save(out/"design-freeze.json",design)
    declared={}
    for scenario,route in FUTURES.items():
        args=[ticket(sample,"A",LANE,0),ticket(sample,"B1",route,NEW_TICKET),ticket(sample,"B2",route,NEW_TICKET)]
        fn=out/f"{scenario}.json"
        save(fn,args)
        declared[scenario]=dict(file=fn.name,sha256=sha(fn.read_bytes()),route=route,orders=len(args))
    save(out/"input-manifest.json",dict(frozen_at_utc=utc(),cutoff_s=END,
        design_sha256=sha((out/"design-freeze.json").read_bytes()),scenarios=declared))
    print(json.dumps(declared,ensure_ascii=False))


def choose_identity(menu, arm):
    """Use only the published native menu. Reject a change in workload, rank or cost."""
    first=menu[0]
    second_entry=[x for x in menu if x["vehicle_id"]==ALTERNATE]
    assert first["vehicle_id"]==INITIAL and len(second_entry)==1
    other=second_entry[0]
    matched_fields=("fifo_priority","stage","model","quote_cents","route","ticket_ids","units","layout_sha256")
    assert all(first[k]==other[k] for k in matched_fields)
    assert first["rank"][:-1]==other["rank"][:-1]
    assert first["model"]=="9.6米" and first["ticket_ids"]==["A"] and first["units"]==26
    assert first["eligible_routes"]==["兰州","哈尔滨"] and other["eligible_routes"]==["长春","兰州"]
    return other["index"] if arm=="alternate" else first["index"]


def raw_world(source,out,arm):
    cfg=load(R04/"normal/config.json")
    input_rows=load(source)
    out.mkdir(parents=True,exist_ok=False)
    config=cfg | dict(scenario="LOW",vehicles_per_home=2,return_seconds=sim.TURN,
        horizon_seconds=END,service_deadline_seconds=END,order_sha256=sha(source.read_bytes()),
        call_policy="One potential tender per backlogged direction; finite home and next-route eligible fleet.",
        intervention=arm,fleet_home_routes=list(sim.ROUTES))
    save(out/"config.json",config)
    w=sim.World(input_rows,Policy(Path(cfg["native_root"]),out),"LOW","S1",out,end=END,call_mode="near_start")
    assert len(w.vehicles)==8 and not w.unlimited and not hasattr(w,"reservations")
    save(out/"initial-fleet.json",w.vehicles)
    prefix,first,layouts=[],{},{}
    actual_offer,actual_log=w.offers,w.log
    with (out/"public-quotation.jsonl").open("x",encoding="utf-8") as records:
        def log_file(table,record):
            if not first and table=="events":
                prefix.append(dict(kind="PUBLIC_EVENT",t=w.t,event=deepcopy(record)))
            return actual_log(table,record)

        def observed(route,vehicles,pending,lead):
            found=actual_offer(route,vehicles,pending,lead)
            market=[]
            for item in described_menu(found,route):
                pos=item.pop("positions")
                key=digest(pos)
                layouts.setdefault(key,pos)
                item["layout_sha256"]=key
                item["eligible_routes"]=list(found[item["index"]][1]["eligible"])
                market.append(item)
            assert all(o["open"]<=w.t and o["ready"]<=w.t for o in pending)
            now=dict(t=w.t,cutoff_s=w.end,kind="NATIVE_QUOTE",route=route,
                public_open_ready_ids=sorted(o["id"] for o in pending),
                known_announced=[dict(id=o["id"],open=o["open"],eta=o["open"]+120)
                    for o in sorted(w.announced[route].values(),key=lambda o:(o["open"],o["id"]))],
                resources_available=w.free(route),vehicle_offer_inputs=deepcopy(vehicles),
                candidate_menu=market,lead_seconds=lead)
            if not first:
                prefix.append(deepcopy(now))
            activating=bool(not first and route==LANE and real_tender(w,pending,market,lead))
            selection=choose_identity(market,arm) if activating else 0
            if activating:
                public=now | dict(visible_ready_tickets=deepcopy(sorted(pending,key=lambda o:(o["ready"],o["id"]))),
                    held_resources=deepcopy(w.held),fleet=deepcopy(w.vehicles),tariff=sim.QUOTES[route])
                first.update(t=w.t, pre_action=public, observation_sha256=digest(public),
                    full_prefix_sha256=digest(prefix),prefix_rows=len(prefix),selected_index=selection,
                    chosen=deepcopy(market[selection]))
                save(out/"first-action.json",first)
                save(out/"first-public-prefix.json",prefix)
            records.write(json.dumps(now | dict(first_choice=activating,selected_index=selection),
                                     ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n")
            return [found[selection],*(o for i,o in enumerate(found) if i!=selection)] if selection else found

        try:
            with patch.object(w,"log",log_file),patch.object(w,"offers",observed):
                returned=w.run()
            save(out/"run_status.json",returned)
        except Exception as error:
            save(out/"run_status.json",dict(status="FAILED",clock=w.t,reason=f"{type(error).__name__}:{error}",
                                           traceback=traceback.format_exc()))
            w.export()
        finally:
            w.close()
            save(out/"quotation-layouts.json",layouts)
    return audit_arm(out,source)


def wait_cents(a,b,config):
    return (max(0,b-a-config["free_seconds"])*config["wait_cents_per_hour"]+1800)//3600


def service(outcomes, hours, cutoff):
    limit=hours*3600
    exact=[max(0,row["depart_s"]-row["ready_s"]-limit) for row in outcomes.values() if row["depart_s"] is not None]
    remaining=[max(0,cutoff-row["ready_s"]-limit) for row in outcomes.values() if row["depart_s"] is None]
    return dict(tickets=len(outcomes),departed_within=sum(x==0 for x in exact),
        departed_after=sum(x>0 for x in exact),unserved_at_cutoff=len(remaining),
        worst_certified_departure_lateness_s=max(exact,default=None),
        incomplete_age_lateness_lower_bound_s=max(remaining,default=None))


def audit_arm(out,source):
    state=load(out/"run_status.json")
    if state["status"]!="COMPLETE":
        return dict(status="FAILED",process=state)
    config=load(out/"config.json")
    orders=load(source)
    events=rows(out/"events.jsonl")
    calls={(e["vehicle_id"],e["cycle"]):e for e in events if e["kind"]=="CALLED"}
    arrivals={(e["vehicle_id"],e["cycle"]):e for e in events if e["kind"]=="VEHICLE_ARRIVED"}
    returns={(e["vehicle_id"],e["cycle"]):e for e in events if e["kind"]=="VEHICLE_RETURN"}
    first=load(out/"first-action.json")
    prefix=load(out/"first-public-prefix.json")
    assert digest(prefix)==first["full_prefix_sha256"] and digest(first["pre_action"])==first["observation_sha256"]
    assert first["t"]==36000 and all("B1" not in json.dumps(x) and "B2" not in json.dumps(x) for x in prefix)
    first_call=next(iter(calls.values()))
    assert first_call["t"]==first["t"] and first_call["vehicle_id"]==first["chosen"]["vehicle_id"]
    quotes=rows(out/"public-quotation.jsonl")
    assert sum(q["first_choice"] for q in quotes)==1 and all(not q["selected_index"] for q in quotes if not q["first_choice"])
    order_map={o["id"]:o for o in orders}
    assert {e["order_id"]:e["t"] for e in events if e["kind"]=="ORDER_OPEN"}=={o["id"]:o["open"] for o in orders}
    assert {e["order_id"]:e["t"] for e in events if e["kind"]=="ORDER_READY"}=={o["id"]:o["ready"] for o in orders}
    assert all(all(order_map[i]["open"]<=q["t"] and order_map[i]["ready"]<=q["t"]
           for i in q["public_open_ready_ids"]) for q in quotes)
    verdict={}
    try:
        verdict=check_dispatch_manifest(**adapt_world(out,orders))
    except (KeyError,ValueError,TypeError) as error:
        verdict=dict(status="NOT_CERTIFIED",reason=str(error))
    save(out/"departure-certificate.json",verdict)
    trip_rows=rows(out/"trips.csv")
    actual=Counter(cents(e) for e in events if e["kind"]=="COST_BOOKED")
    assert actual==Counter(cents(e) for e in rows(out/"costs.csv"))
    expected=Counter()
    tours=[]
    active_terminal=load(out/"terminal_vehicles.json")
    assert len(active_terminal)==8 and not any(events[-1]["active_holds"].values())
    for t in trip_rows:
        vid,cy,tid=t["vehicle_id"],int(t["cycle"]),t["trip_id"]
        key=(vid,cy)
        call= calls[key]
        arrive,start,dep=(int(t[k]) for k in ("arrived","start","depart"))
        quote=int(t["locked_quote_cents"])
        wait=wait_cents(arrive,start,config)
        assert quote==config["tariff"]["quotes_cents"][t["route"]][t["vehicle_type"]]==call["offered_quote_cents"]
        assert arrive==arrivals[key]["t"]==call["t"]+config["response_seconds"]
        assert returns[key]["t"]==dep+config["return_seconds"]==int(t["return_due"])
        assert returns[key]["trip_id"]==tid
        expected[vid,cy,tid,"VEHICLE_WAIT",arrive,start,wait]+=1
        expected[vid,cy,tid,"TRANSPORT",dep,dep,quote]+=1
        tours.append(dict(id=tid,vehicle=vid,cycle=cy,route=t["route"],model=t["vehicle_type"],
           called=call["t"],arrival=arrive,loaded=start,depart=dep,actual_return=returns[key]["t"],
           orders=json.loads(t["orders_json"]),transport_cents=quote,wait_cents=wait))
    assert expected==actual and calls.keys()==arrivals.keys()==returns.keys()
    assert all(v["status"]=="MARKET" and v["trip_id"] is None for v in active_terminal.values())
    assert events[-1]["kind"]=="HORIZON_END" and events[-1]["t"]==END
    by_ticket={}
    for r in rows(out/"orders.csv"):
        oid=r["id"]
        by_ticket[oid]=dict(ready_s=order_map[oid]["ready"],depart_s=int(r["depart"]) if r["depart"] else None,
                            status=r["status"],trip=r["trip_id"],vehicle=r["vehicle_id"])
    assert {i for t in tours for i in t["orders"]}==order_map.keys()
    fees=Counter()
    for line,n in actual.items():
        fees[line[3]]+=n*line[-1]
    return dict(status=verdict["status"],cash_cents=sum(fees.values()),fees_cents=dict(fees),
        service_24h=service(by_ticket,24,END),service_48h=service(by_ticket,48,END),ticket_outcomes=by_ticket,
        first_action=first["chosen"], prefix_sha256=first["full_prefix_sha256"], observation_sha256=first["observation_sha256"],
        prefix_count=first["prefix_rows"], trips=tours, cut=END, terminal_fleet=active_terminal,
        outstanding_resource=events[-1]["active_holds"], terminal_quote_bills_cents=0,
        line_totals_pass=True)


def run(frozen,release,out):
    base=load(frozen/"input-manifest.json")
    review=load(release)
    assert sha((frozen/"input-manifest.json").read_bytes())==review["input_manifest_sha256"]
    design=load(frozen/"design-freeze.json")
    assert sha((frozen/"design-freeze.json").read_bytes())==base["design_sha256"]
    assert all(sha((ROOT/path).read_bytes())==h for path,h in design["source_sha256"].items())
    assert all(sha((frozen/f["file"]).read_bytes())==f["sha256"] for f in base["scenarios"].values())
    out.mkdir(parents=True,exist_ok=False)
    save(out/"run-gate.json",dict(t=utc(),release_sha256=sha(release.read_bytes()),input_manifest_sha256=review["input_manifest_sha256"]))
    timeline={}
    for name,v in base["scenarios"].items():
        duo=out/name
        duo.mkdir()
        cases={}
        for arm in ARMS:
            try:
                cases[arm]=raw_world(frozen/v["file"],duo/arm,arm)
            except Exception as error:
                cases[arm]=dict(status="EVIDENCE_AUDIT_FAILURE",reason=f"{type(error).__name__}:{error}",
                                traceback=traceback.format_exc())
            save(duo/f"{arm}-summary.json",cases[arm])
        original,alternative=[cases[k] for k in ARMS]
        data=dict(arms=cases)
        if original["status"]==alternative["status"]=="DEPARTURE_MANIFEST_CERTIFIED":
            data.update(alternate_minus_normal_cents=alternative["cash_cents"]-original["cash_cents"],
                alternate_departure_minus_normal_s={k:alternative["ticket_outcomes"][k]["depart_s"]-val["depart_s"]
                   for k,val in original["ticket_outcomes"].items()})
        timeline[name]=data
    all_results=[arms for case in timeline.values() for arms in case["arms"].values()]
    prefixes=[(item["prefix_sha256"],item["observation_sha256"]) for item in all_results if "prefix_sha256" in item]
    save(out/"comparison.json",dict(finite_worlds_attempted=4, completed_at=utc(),
        all_four_public_prefixes_equal=len(prefixes)==4 and len(set(prefixes))==1,
        outcomes=timeline))
    print(json.dumps({name:{arm:d["status"] for arm,d in item["arms"].items()} for name,item in timeline.items()},
                     ensure_ascii=False))


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--freeze",type=Path)
    ap.add_argument("--frozen",type=Path)
    ap.add_argument("--release",type=Path)
    ap.add_argument("--out",type=Path)
    a=ap.parse_args()
    if a.freeze:
        freeze(a.freeze.resolve())
    else:
        run(a.frozen.resolve(),a.release.resolve(),a.out.resolve())
