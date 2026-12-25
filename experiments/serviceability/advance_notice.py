"""Replay the six frozen finite-fleet notice cases with one initial tie-break."""
import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from time import perf_counter_ns, process_time_ns
import traceback
from unittest.mock import patch

from .finite_fleet_worlds import (ALTERNATE, END, ENGINE, INITIAL, LANE, ROOT, Policy,
    cents, choose_identity, described_menu, digest, load, real_tender, rows, save, service,
    sha, sim, utc, wait_cents)
from .dispatch_manifest import check_dispatch_manifest
from .manifest_run import adapt_world

R09 = ROOT/"artifacts/research-initiative/RUN_20261202_003130_finite-fleet/simulation"
ARCHIVED = ROOT/"artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock/inputs/21d.json"
CASES = tuple(f"{regime}-{direction}" for regime in ("N","I","M") for direction in ("HB","CC"))
ROUTES = {"HB":"哈尔滨","CC":"长春"}
ARMS = ("native","count_guard")
FUTURE_READY = 39900
EARLY_OPEN, LATE_OPEN = 35695,39887


def make_case(regime, direction):
    base=load(R09/"frozen-inputs"/f"{direction}.json")
    for order in base[1:]:
        order.update(open=EARLY_OPEN if regime=="I" else LATE_OPEN,ready=FUTURE_READY)
    if regime=="M":
        other=next(route for key,route in ROUTES.items() if key!=direction)
        for serial in (1,2):
            ticket=f"L{serial}"
            source=deepcopy(base[1])
            boxes=[{**source["hus"][0],"id":ticket+"-00"}]
            l,w,h=(boxes[0][k] for k in ("l","w","h"))
            source.update(id=ticket,route=other,open=EARLY_OPEN,ready=FUTURE_READY,
                          pieces=1,kg=400,revenue=18000,m3=l*w*h,hus=boxes)
            base.append(source)
    return base


def freeze(out):
    cfg=load(R09/"four-01/HB/normal/config.json")
    archive=load(ARCHIVED)
    lead=Counter(o["ready"]-o["open"] for o in archive)
    assert len(archive)==4002 and lead[13]>0 and lead[4205]>0 and min(x for x in lead if x>=4200)==4205
    assert cfg["scenario"]=="LOW" and cfg["return_seconds"]==sim.TURN==172800 and cfg["horizon_seconds"]==END
    assert cfg["engine_sha256"]==sha((ENGINE/"shared_sim.py").read_bytes())
    assert cfg["policy_sha256"]==sha((ENGINE/"s1_policy.py").read_bytes())
    assert "factor" not in sim.World.vehicle_calls.__globals__
    r09sources=load(R09/"frozen-inputs/design-freeze.json")["source_sha256"]
    assert all(sha((ROOT/k).read_bytes())==h for k,h in r09sources.items())
    native_src=Path(cfg["native_root"])/"snapshots/S1_CROSS_DAY_V1/src"
    files=[Path(__file__).resolve(),ARCHIVED,R09/"four-01/HB/normal/config.json",
           R09/"frozen-inputs/HB.json",R09/"frozen-inputs/CC.json",
           native_src/"__init__.py",native_src/"loadagent/__init__.py",
           *sorted((native_src/"loadagent/domain").rglob("*.py"))]
    out.mkdir(parents=True,exist_ok=False)
    design=dict(frozen_at_utc=utc(),common_cutoff_s=END,future_ready_s=FUTURE_READY,
        short_open_lead_s=FUTURE_READY-LATE_OPEN,early_open_lead_s=FUTURE_READY-EARLY_OPEN,
        archive_context=dict(rows=len(archive),occurs_13_s=lead[13],occurs_4205_s=lead[4205],
                             minimum_at_least_4200_s=min(x for x in lead if x>=4200)),
        cases=CASES,arms=ARMS,maximum_world_runs=12,low_fleet=True,
        raw_open_information="ORDER_OPEN id and route; removed on ORDER_READY; no dimensions, ETA or real future",
        timing_contract="fixed 6 days; both 24h and 48h evaluated per ticket",
        rule="first actual equivalently priced Lanzhou tender only; sum pending open other-route counts over vehicle rights; minimum score keeps original order on ties",
        shared_score_cap_per_run=1,light_ticket_income_assumption_cny=18000,
        gate="complete hard certificates; each case same obligations/cash no worse, no new service violations/strict delays, and some 24h or 48h service gain",
        source_sha256=r09sources | {p.relative_to(ROOT).as_posix():sha(p.read_bytes()) for p in files})
    save(out/"design-freeze.json",design)
    frozen={}
    for identity in CASES:
        kind,direction=identity.split("-")
        src=out/(identity+".json")
        wanted=make_case(kind,direction)
        save(src,wanted)
        frozen[identity]=dict(file=src.name,sha256=sha(src.read_bytes()),tickets=len(wanted),
                              arrival_direction=ROUTES[direction],regime=kind)
    save(out/"input-manifest.json",dict(frozen_at_utc=utc(),cutoff_s=END,
        design_sha256=sha((out/"design-freeze.json").read_bytes()),cases=frozen))
    print(json.dumps(frozen,ensure_ascii=False))


def score(menu, pending_counts):
    """Only candidate eligibility and scalar counts from the public event ledger."""
    normal=choose_identity(menu,"normal")
    assert normal==0 and menu[0]["vehicle_id"]==INITIAL
    candidates=[x for x in menu if x["vehicle_id"] in (INITIAL,ALTERNATE)]
    assert len(candidates)==2
    scored=[dict(index=x["index"], vehicle=x["vehicle_id"],
        count=sum(pending_counts.get(r,0) for r in x["eligible_routes"] if r!=LANE)) for x in candidates]
    winner=min(scored,key=lambda v:(v["count"],v["index"]))
    return winner["index"],scored


def run_arm(source,dest,arm):
    cfg=load(R09/"four-01/HB/normal/config.json")
    cfg=cfg|dict(order_sha256=sha(source.read_bytes()),advance_notice_arm=arm,
                 intervention="score_event_counts_at_first_offer_only" if arm=="count_guard" else "native_with_same_shadow_score")
    orders=load(source)
    dest.mkdir(parents=True,exist_ok=False)
    save(dest/"config.json",cfg)
    w=sim.World(orders,Policy(Path(cfg["native_root"]),dest),"LOW","S1",dest,end=END,call_mode="near_start")
    assert len(w.vehicles)==8 and not hasattr(w,"reservations")
    save(dest/"initial-fleet.json",w.vehicles)
    pending,prefix,first,layouts={},[],{},{}
    old_log,old_offers=w.log,w.offers
    with (dest/"public-quotation.jsonl").open("x",encoding="utf-8") as quote_file:
        def log(table,event):
            if table=="events":
                kind=event["kind"]
                if kind=="ORDER_OPEN":
                    assert event["order_id"] not in pending
                    pending[event["order_id"]]=dict(route=event["route"],open_s=w.t)
                elif kind=="ORDER_READY":
                    assert pending.pop(event["order_id"])["route"]==event["route"]
                if not first:
                    prefix.append(dict(t=w.t,kind="PUBLIC_EVENT",event=deepcopy(event)))
            return old_log(table,event)

        def quote(route,vehicles,ready,lead):
            offers=old_offers(route,vehicles,ready,lead)
            menus=described_menu(offers,route)
            for d,v in zip(menus,offers):
                layout=d.pop("positions")
                d["layout_sha256"]=digest(layout)
                layouts.setdefault(d["layout_sha256"],layout)
                d["eligible_routes"]=list(v[1]["eligible"])
            assert all(o["open"]<=w.t and o["ready"]<=w.t for o in ready)
            view=dict(t=w.t,kind="NATIVE_QUOTE",route=route,lead_s=lead,cutoff_s=w.end,
                ready_known_ids=sorted(o["id"] for o in ready),current_vehicle_offers=deepcopy(vehicles),
                known_open_pending={k:v.copy() for k,v in sorted(pending.items())},menu=menus,
                resource_free=w.free(route))
            if not first:
                prefix.append(deepcopy(view))
            activate=bool(not first and route==LANE and real_tender(w,ready,menus,lead))
            index=0
            if activate:
                other_counts=Counter(v["route"] for v in pending.values() if v["route"]!=LANE)
                start, cpu=perf_counter_ns(),process_time_ns()
                shadow, evaluated=score(menus,other_counts)
                spent,spent_cpu=perf_counter_ns()-start,process_time_ns()-cpu
                index=shadow if arm=="count_guard" else 0
                obs=view|dict(public_ready_full=deepcopy(ready),current_resource_holds=deepcopy(w.held),
                              all_current_vehicles=deepcopy(w.vehicles),known_tariff=sim.QUOTES[route])
                first.update(t=w.t,pre_action=obs,observation_sha256=digest(obs),prefix_sha256=digest(prefix),
                    prefix_count=len(prefix),pending_count_by_other_route=dict(other_counts),scores=evaluated,
                    shadow_choice_index=shadow,selected_index=index,chosen=menus[index],
                    score_invocations=1,score_candidates=len(evaluated),score_wall_ns=spent,score_cpu_ns=spent_cpu)
                save(dest/"first-action.json",first)
                save(dest/"first-public-prefix.json",prefix)
            quote_file.write(json.dumps(view|dict(first_considered=activate,selected_index=index,
                 shadow_index=first["shadow_choice_index"] if activate else None),ensure_ascii=False,
                 separators=(",",":"),allow_nan=False)+"\n")
            return [offers[index],*(item for k,item in enumerate(offers) if k!=index)] if index else offers

        try:
            with patch.object(w,"log",log),patch.object(w,"offers",quote):
                outcome=w.run()
            save(dest/"run_status.json",outcome)
        except Exception as exc:
            save(dest/"run_status.json",dict(status="FAILED",clock=w.t,reason=f"{type(exc).__name__}:{exc}",
                                            traceback=traceback.format_exc()))
            w.export()
        finally:
            w.close()
            save(dest/"quotation-layouts.json",layouts)
    return audit(dest,source,arm)


def audit(out,source,arm):
    actual_state=load(out/"run_status.json")
    if actual_state["status"]!="COMPLETE":
        return dict(status="FAILED",process=actual_state)
    cfg=load(out/"config.json")
    orders=load(source)
    order_map={o["id"]:o for o in orders}
    events=rows(out/"events.jsonl")
    quotes=rows(out/"public-quotation.jsonl")
    calls={(r["vehicle_id"],r["cycle"]):r for r in events if r["kind"]=="CALLED"}
    arrivals={(r["vehicle_id"],r["cycle"]):r for r in events if r["kind"]=="VEHICLE_ARRIVED"}
    returns={(r["vehicle_id"],r["cycle"]):r for r in events if r["kind"]=="VEHICLE_RETURN"}
    first=load(out/"first-action.json")
    assert first["t"]==36000 and first["score_invocations"]==1 and first["score_candidates"]==2
    assert digest(first["pre_action"])==first["observation_sha256"]
    assert digest(load(out/"first-public-prefix.json"))==first["prefix_sha256"]
    assert sum(r["first_considered"] for r in quotes)==1 and all(not r["selected_index"] for r in quotes if not r["first_considered"])
    assert next(iter(calls.values()))["vehicle_id"]==first["chosen"]["vehicle_id"]
    pending={}
    for event in events:
        if event["kind"]=="ORDER_OPEN":
            oid=event["order_id"]
            assert event["t"]==order_map[oid]["open"] and event["route"]==order_map[oid]["route"]
            if event["t"]<=first["t"]:
                pending[oid]=event["route"]
        elif event["kind"]=="ORDER_READY":
            oid=event["order_id"]
            assert event["t"]==order_map[oid]["ready"] and event["route"]==order_map[oid]["route"]
            if event["t"]<=first["t"]:
                pending.pop(oid)
    raw_counts=Counter(v for v in pending.values() if v!=LANE)
    assert raw_counts==first["pending_count_by_other_route"]
    expected_shadow,computed=score(first["pre_action"]["menu"],raw_counts)
    assert (computed,expected_shadow)==(first["scores"],first["shadow_choice_index"])
    assert first["selected_index"]==(expected_shadow if arm=="count_guard" else 0)
    try:
        manifest=check_dispatch_manifest(**adapt_world(out,orders))
    except (ValueError,TypeError,KeyError) as error:
        manifest=dict(status="NOT_CERTIFIED",reason=str(error))
    save(out/"departure-certificate.json",manifest)
    cash=Counter(cents(r) for r in events if r["kind"]=="COST_BOOKED")
    assert cash==Counter(cents(r) for r in rows(out/"costs.csv"))
    settled=load(out/"terminal_vehicles.json")
    assert len(settled)==8 and events[-1]["kind"]=="HORIZON_END" and events[-1]["t"]==END
    due=Counter()
    tours=[]
    for r in rows(out/"trips.csv"):
        vid,cycle,tid=r["vehicle_id"],int(r["cycle"]),r["trip_id"]
        key=vid,cycle
        fare=int(r["locked_quote_cents"])
        arrive,start,dep=(int(r[k]) for k in ("arrived","start","depart"))
        wait=wait_cents(arrive,start,cfg)
        actual_return=returns[key]["t"]
        assert actual_return==dep+sim.TURN==int(r["return_due"])
        assert arrive==arrivals[key]["t"]==calls[key]["t"]+cfg["response_seconds"]
        assert fare==cfg["tariff"]["quotes_cents"][r["route"]][r["vehicle_type"]]==calls[key]["offered_quote_cents"]
        assert returns[key]["trip_id"]==tid
        due[vid,cycle,tid,"VEHICLE_WAIT",arrive,start,wait]+=1
        due[vid,cycle,tid,"TRANSPORT",dep,dep,fare]+=1
        tours.append(dict(trip=tid,vehicle=vid,cycle=cycle,route=r["route"],called=calls[key]["t"],arrived=arrive,
                      start=start,depart=dep,returned=actual_return,ticket_ids=json.loads(r["orders_json"]),
                      fare_cents=fare,wait_cents=wait))
    assert all(v["status"]=="MARKET" and v["trip_id"] is None for v in settled.values())
    assert due==cash and calls.keys()==arrivals.keys()==returns.keys() and not any(events[-1]["active_holds"].values())
    totals=Counter()
    for key,n in due.items():
        totals[key[3]]+=key[-1]*n
    tickets={}
    for r in rows(out/"orders.csv"):
        oid=r["id"]
        tickets[oid]=dict(ready_s=order_map[oid]["ready"],depart_s=int(r["depart"]) if r["depart"] else None,
                          route=r["route"],vehicle=r["vehicle_id"],trip=r["trip_id"],status=r["status"])
    assert set(tickets)==set(order_map)
    return dict(status=manifest["status"],first=first,service_24h=service(tickets,24,END),
        service_48h=service(tickets,48,END),total_cash_cents=sum(totals.values()),cash=totals,
        tours=tours,tickets=tickets,fleet_terminal=settled,terminal_quote_balance_cents=0,cash_check="PASS")


def pair(a,b):
    out=dict(native=a,count_guard=b)
    if (a["status"]!="DEPARTURE_MANIFEST_CERTIFIED" or b["status"]!="DEPARTURE_MANIFEST_CERTIFIED"
            or any(t["depart_s"] is None for arm in (a,b) for t in arm["tickets"].values())):
        return out|dict(gate="UNCERTIFIED")
    changes={id:b["tickets"][id]["depart_s"]-r["depart_s"] for id,r in a["tickets"].items()}
    added={}
    for h in (24,48):
        limit=h*3600
        added[str(h)]=[id for id,r in a["tickets"].items() if
             r["depart_s"]-r["ready_s"]<=limit<b["tickets"][id]["depart_s"]-r["ready_s"]]
    money=b["total_cash_cents"]-a["total_cash_cents"]
    equal_info=a["first"]["prefix_sha256"]==b["first"]["prefix_sha256"] and (
        a["first"]["observation_sha256"]==b["first"]["observation_sha256"]
        and a["first"]["scores"]==b["first"]["scores"]
        and a["first"]["shadow_choice_index"]==b["first"]["shadow_choice_index"])
    gains={f"{h}h":b[f"service_{h}h"]["departed_within"]-a[f"service_{h}h"]["departed_within"] for h in (24,48)}
    meets=equal_info and not any(added.values()) and max(changes.values())<=0 and money<=0
    return out|dict(gate="PASS" if meets else "FAIL",same_first_information_and_score=equal_info,
                     delays_s=changes,cash_difference_cents=money,added_late_tickets=added,
                     service_gain=gains, positive_service_gain=any(n>0 for n in gains.values()))


def run(frozen,release,out):
    record=load(frozen/"input-manifest.json")
    approval=load(release)
    assert sha((frozen/"input-manifest.json").read_bytes())==approval["input_manifest_sha256"]
    design=load(frozen/"design-freeze.json")
    assert sha((frozen/"design-freeze.json").read_bytes())==record["design_sha256"]
    assert all(sha((ROOT/p).read_bytes())==v for p,v in design["source_sha256"].items())
    assert all(sha((frozen/spec["file"]).read_bytes())==spec["sha256"] for spec in record["cases"].values())
    out.mkdir(parents=True,exist_ok=False)
    save(out/"run-gate.json",dict(t=utc(),release_sha256=sha(release.read_bytes()),
                                 input_manifest_sha256=approval["input_manifest_sha256"]))
    measured={}
    for case,spec in record["cases"].items():
        dest=out/case
        dest.mkdir()
        results={}
        for arm in ARMS:
            try:
                results[arm]=run_arm(frozen/spec["file"],dest/arm,arm)
            except Exception as error:
                results[arm]=dict(status="EVIDENCE_AUDIT_FAILURE",reason=f"{type(error).__name__}:{error}",
                                  traceback=traceback.format_exc())
            save(dest/(arm+"-summary.json"),results[arm])
        measured[case]=pair(results["native"],results["count_guard"])
    promotable=all(r["gate"]=="PASS" for r in measured.values()) and any(r.get("positive_service_gain") for r in measured.values())
    save(out/"comparison.json",dict(completed_utc=utc(),attempted_worlds=12,all_scenario_gate_passed=promotable,results=measured))
    print(json.dumps({k:(v["gate"],v.get("service_gain"),v.get("cash_difference_cents"))
                      for k,v in measured.items()},ensure_ascii=False))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--freeze",type=Path)
    p.add_argument("--frozen",type=Path)
    p.add_argument("--release",type=Path)
    p.add_argument("--out",type=Path)
    opt=p.parse_args()
    if opt.freeze:
        freeze(opt.freeze.resolve())
    else:
        run(opt.frozen.resolve(),opt.release.resolve(),opt.out.resolve())
