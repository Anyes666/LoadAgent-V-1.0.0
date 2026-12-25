"""Bounded test of delaying the first Lanzhou reservation on the real LOW executor."""
import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from time import perf_counter_ns
import traceback
from unittest.mock import patch

from .finite_fleet_worlds import (ALTERNATE, END, ENGINE, INITIAL, LANE, ROOT, Policy, cents,
    choose_identity, described_menu, digest, load, real_tender, rows, save, service, sha, sim, utc, wait_cents)
from .dispatch_manifest import check_dispatch_manifest
from .manifest_run import adapt_world
from s1_policy import THRESHOLDS

R09=ROOT/"artifacts/research-initiative/RUN_20261202_003130_finite-fleet/simulation"
R10=ROOT/"artifacts/research-initiative/RUN_20261202_004100_advance-notice/simulation"
CFG=R09/"four-01/HB/normal/config.json"
ARMS=("native","defer","defer_guard")
CASES=("HB","CC","LOCAL")
FUTURE_S=39600
FIRST_S=sim.NEAR_AGE
LATEST_S=THRESHOLDS["maximum_dwell_seconds"]-sim.RESP


def input_case(case):
    base=load(R09/"frozen-inputs"/f"{case if case != 'LOCAL' else 'HB'}.json")
    if case=="LOCAL":
        local=deepcopy(base[0])
        fixed=[{**b,"id":f"L-{i:02}"} for i,b in enumerate(local["hus"][:12])]
        local.update(id="L",pieces=12,kg=4800,m3=sum(b["l"]*b["w"]*b["h"] for b in fixed),
                     open=FUTURE_S,ready=FUTURE_S,hus=fixed)
        return [base[0],local]
    for order in base[1:]:
        order.update(open=FUTURE_S,ready=FUTURE_S)
    return base


def freeze(out):
    cfg=load(CFG)
    assert cfg["scenario"]=="LOW" and cfg["horizon_seconds"]==END and cfg["return_seconds"]==sim.TURN
    assert cfg["engine_sha256"]==sha((ENGINE/"shared_sim.py").read_bytes())
    assert cfg["policy_sha256"]==sha((ENGINE/"s1_policy.py").read_bytes())
    assert FIRST_S==36000 and LATEST_S==41400 and (FIRST_S+sim.RESP+LATEST_S)//2==FUTURE_S
    assert all(x%sim.REVIEW==0 for x in (FIRST_S,FUTURE_S,LATEST_S))
    sources=load(R10/"frozen-inputs/design-freeze.json")["source_sha256"]
    assert all(sha((ROOT/p).read_bytes())==v for p,v in sources.items())
    files=(Path(__file__).resolve(),CFG,R09/"frozen-inputs/HB.json",R09/"frozen-inputs/CC.json")
    out.mkdir(parents=True,exist_ok=False)
    freeze_record=dict(frozen_at=utc(),cases=CASES,arms=ARMS,sim_cutoff_s=END,source_clock_s=sim.REVIEW,
        response_s=sim.RESP,first_normal_appt_s=FIRST_S,first_maximum_dwell_s=THRESHOLDS["maximum_dwell_seconds"],
        earliest_normal_arrival_s=FIRST_S+sim.RESP,last_call_s=LATEST_S,new_arrivals_s=FUTURE_S,
        actual_s1_batch_thresholds=THRESHOLDS,
        no_new_wakeup=True, low_fleet_small_vehicle_kg=sim.TRUCKS["6.8米"]["max_kg"],
        maximum_worlds=9, strict_gate="all original tickets within 48h, no ticket later, no increase cash, and at least one actual service improvement",
        forecast_guard="sole first-launch opportunity; prefer tied market vehicle touching fewer currently ready neighbour tickets over 6.8m payload",
        local_unlock="actual original market offer could trigger a native batch given present ready set and visible resources",
        state_boundary="no commitment handoff policy changes; called/yard neighbours may still load A under native routing",
        source_sha256=sources|{p.relative_to(ROOT).as_posix():sha(p.read_bytes()) for p in files})
    save(out/"design-freeze.json",freeze_record)
    manifest={}
    for scenario in CASES:
        p=out/(scenario+".json")
        orders=input_case(scenario)
        save(p,orders)
        manifest[scenario]=dict(file=p.name,sha256=sha(p.read_bytes()),tickets=len(orders))
    save(out/"input-manifest.json",dict(frozen_at=utc(),design_freeze_sha256=sha((out/"design-freeze.json").read_bytes()),
                                        inputs=manifest))
    print(json.dumps(manifest,ensure_ascii=False))


def market_equivalence(menu):
    """Whitelist an equivalent and still uncommitted replacement."""
    if not menu or menu[0]["stage"]!="MARKET":
        return []
    incumbent=menu[0]
    keys=("quote_cents","model","ticket_ids","units","layout_sha256","fifo_priority","route","stage")
    return [m for m in menu if all(m[key]==incumbent[key] for key in keys) and m["rank"][:-1]==incumbent["rank"][:-1]]


def inspect_current_offer(menu, ready, heavy_by_route, free, horizon_hus):
    eligible=market_equivalence(menu)
    equal_pool=[dict(index=m["index"],vehicle=m["vehicle_id"],
                protected_count=sum(heavy_by_route.get(r,0) for r in m["eligible_routes"] if r!=LANE)) for m in eligible]
    preferred=min(equal_pool,key=lambda x:(x["protected_count"],x["index"]))["index"] if equal_pool else 0
    triggers=[]
    preview=None
    if menu:
        newest=menu[0]
        known={o["id"]:o for o in ready}
        mass=sum(known[i]["kg"] for i in newest["ticket_ids"])
        volume=newest["envelope_m3"]
        body=sim.TRUCKS[newest["model"]]
        fraction=max(mass/body["max_kg"],volume/body["max_m3"])
        meets_resources=min(free.values())>0 and newest["units"]<=min(free["staging"],horizon_hus,sim.PUBLIC_LIMIT)
        if meets_resources:
            for cond,status in ((len(newest["ticket_ids"])>=THRESHOLDS["tickets"],"TICKET_BATCH"),
                                (newest["units"]>=THRESHOLDS["handling_units"],"HU_BATCH"),
                                (fraction>=THRESHOLDS["capacity_fraction"],"CAPACITY_BATCH")):
                if cond:
                    triggers.append(status)
        preview=dict(tickets=len(newest["ticket_ids"]),hus=newest["units"],kg=mass,capacity_fraction=fraction,
                     current_resources_fit=meets_resources,native_batch_thresholds_met=triggers)
    return dict(preferred=preferred,equal_market_menu=equal_pool,preview=preview)


def run_arm(source,out,arm):
    orders=load(source)
    cfg=load(CFG)|dict(order_sha256=sha(source.read_bytes()),intervention=arm)
    out.mkdir(parents=True,exist_ok=False)
    save(out/"config.json",cfg)
    w=sim.World(orders,Policy(Path(cfg["native_root"]),out),"LOW","S1",out,end=END,call_mode="near_start")
    assert len(w.vehicles)==8 and not hasattr(w,"reservations")
    save(out/"initial-fleet.json",w.vehicles)
    prefix,original,layouts,closed=[],{},{},{}
    log_old,offer_old=w.log,w.offers
    with (out/"public-quotation.jsonl").open("x",encoding="utf-8") as quotes, (
            out/"controller.jsonl").open("x",encoding="utf-8") as controller:
        def log(table,event):
            if table=="events":
                if not original:
                    prefix.append(dict(t=w.t,event=deepcopy(event)))
                if not closed and event["kind"]=="CALLED" and event.get("demand_route")==LANE and "A" in event["booking_order_ids"]:
                    closed.update(t=w.t, kind="CALLED_LANZHOU",vehicle=event["vehicle_id"],cycle=event["cycle"])
                if not closed and event["kind"]=="START_LOADING" and event.get("route")==LANE and "A" in event["order_ids"]:
                    closed.update(t=w.t,kind="START_WITHOUT_LANZHOU_CALL",vehicle=event["vehicle_id"],cycle=event["cycle"])
            return log_old(table,event)

        def offer(route,vehicles,ready,lead):
            tagged=offer_old(route,vehicles,ready,lead)
            menu=described_menu(tagged,route)
            for row, item in zip(menu,tagged):
                poses=row.pop("positions")
                k=digest(poses)
                layouts.setdefault(k,poses)
                row.update(layout_sha256=k,eligible_routes=list(item[1]["eligible"]),
                           envelope_m3=sum(p["dim_x"]*p["dim_y"]*p["dim_z"]/1e6 for p in poses))
            assert all(o["ready"]<=w.t and o["open"]<=w.t for o in ready)
            view=dict(t=w.t,route=route,lead_s=lead,cutoff_s=w.end,ready_ids=sorted(o["id"] for o in ready),
                current_offered_vehicles=deepcopy(vehicles),menu=menu,free=w.free(route))
            if not original:
                prefix.append(deepcopy(view))
            tender=bool(real_tender(w,ready,menu,lead))
            scope=route==LANE and lead==sim.RESP and w.t>=FIRST_S and "A" in view["ready_ids"] and not closed
            skip=False
            index=0
            if not original and scope and tender:
                assert w.t==FIRST_S and len(menu)==2 and choose_identity(menu,"normal")==0
                snap=view|dict(visible_A=deepcopy(next(o for o in ready if o["id"]=="A")),
                    current_all_vehicles=deepcopy(w.vehicles),resources=deepcopy(w.held))
                original.update(t=w.t,pre_action=snap,prefix_count=len(prefix),prefix_sha256=digest(prefix),
                    observation_sha256=digest(snap))
                save(out/"first-base-observation.json",original)
                save(out/"first-public-prefix.json",prefix)
            if scope:
                ready_routes={r:[o for o in w.ready[r].values() if o["open"]<=w.t and o["ready"]<=w.t]
                              for r in sim.ROUTES if r!=LANE}
                heavy={r:sum(o["kg"]>sim.TRUCKS["6.8米"]["max_kg"] for o in batch) for r,batch in ready_routes.items()}
                t0=perf_counter_ns()
                details=inspect_current_offer(menu,ready,heavy,view["free"],
                    max(0,(w.end-w.t-sim.FEED_SEC-sim.CLOSE_SEC)//sim.HU_SEC))
                elapsed=perf_counter_ns()-t0
                current_A=next(o for o in ready if o["id"]=="A")
                bound=current_A["ready"]+THRESHOLDS["maximum_dwell_seconds"]-sim.RESP
                trigger=bool(details["preview"] and details["preview"]["native_batch_thresholds_met"])
                wait=tender and w.t<bound and not trigger and bool(original)
                skip=bool(arm!="native" and wait)
                if arm=="defer_guard" and tender and not skip:
                    index=details["preferred"]
                controller.write(json.dumps(view|dict(arm=arm,tender_qualified=tender,applied_reservation_delay=skip,
                    heavy_ready_other_routes=heavy,published_ready_ids_other_routes={r:[o["id"] for o in batch] for r,batch in ready_routes.items()},
                    last_call_s=bound,early_batch_release=bool(tender and trigger and w.t<bound),shadow_delay=bool(wait),
                    budget_ns=elapsed,selected_index=index,**details),ensure_ascii=False,separators=(",",":"))+"\n")
            quotes.write(json.dumps(view|dict(controller_scope=bool(scope),market_tender=tender,
                reservation_suppressed=skip,selected_index=index),ensure_ascii=False,separators=(",",":"))+"\n")
            if skip:
                return []
            return [tagged[index],*(o for j,o in enumerate(tagged) if j!=index)] if index else tagged

        try:
            with patch.object(w,"log",log),patch.object(w,"offers",offer):
                outcome=w.run()
            save(out/"run_status.json",outcome)
        except Exception as error:
            save(out/"run_status.json",dict(status="FAILED",clock=w.t,reason=f"{type(error).__name__}:{error}",
                                            traceback=traceback.format_exc()))
            w.export()
        finally:
            w.close()
            save(out/"quotation-layouts.json",layouts)
            save(out/"first-scope-close.json",closed)
    return audit(out,source,arm)


def audit(out,source,arm):
    run=load(out/"run_status.json")
    if run["status"]!="COMPLETE":
        return dict(status="FAILED",process=run)
    source_orders=load(source)
    orders={o["id"]:o for o in source_orders}
    cfg=load(out/"config.json")
    clock=rows(out/"events.jsonl")
    controls=rows(out/"controller.jsonl")
    quotes=rows(out/"public-quotation.jsonl")
    first=load(out/"first-base-observation.json")
    close=load(out/"first-scope-close.json")
    assert first["t"]==FIRST_S and digest(first["pre_action"])==first["observation_sha256"]
    assert digest(load(out/"first-public-prefix.json"))==first["prefix_sha256"]
    assert all(q["t"]<=close["t"] and q["route"]==LANE and q["lead_s"]==sim.RESP for q in controls)
    assert all(q["controller_scope"] or not (q["selected_index"] or q["reservation_suppressed"]) for q in quotes)
    assert arm=="defer_guard" or not any(x["selected_index"] for x in controls)
    assert all(all(orders[o]["open"]<=q["t"] and orders[o]["ready"]<=q["t"]
           for batch in q["published_ready_ids_other_routes"].values() for o in batch) for q in controls)
    try:
        certificate=check_dispatch_manifest(**adapt_world(out,source_orders))
    except (ValueError,TypeError,KeyError) as error:
        certificate=dict(status="NOT_CERTIFIED",reason=str(error))
    save(out/"departure-certificate.json",certificate)
    calls={(e["vehicle_id"],e["cycle"]):e for e in clock if e["kind"]=="CALLED"}
    returns={(e["vehicle_id"],e["cycle"]):e for e in clock if e["kind"]=="VEHICLE_RETURN"}
    arrived={(e["vehicle_id"],e["cycle"]):e for e in clock if e["kind"]=="VEHICLE_ARRIVED"}
    actual=Counter(cents(e) for e in rows(out/"costs.csv"))
    assert actual==Counter(cents(e) for e in clock if e["kind"]=="COST_BOOKED")
    due=Counter()
    trips=[]
    for r in rows(out/"trips.csv"):
        vid,cycle,tid=r["vehicle_id"],int(r["cycle"]),r["trip_id"]
        key=(vid,cycle)
        at,start,end=(int(r[k]) for k in ("arrived","start","depart"))
        price=int(r["locked_quote_cents"])
        charge=wait_cents(at,start,cfg)
        assert returns[key]["t"]==end+sim.TURN==int(r["return_due"])
        assert at==arrived[key]["t"]==calls[key]["t"]+sim.RESP
        tender_route=calls[key]["demand_route"]
        booked_quote=calls[key]["offered_quote_cents"]
        assert price==cfg["tariff"]["quotes_cents"][r["route"]][r["vehicle_type"]]
        assert booked_quote==cfg["tariff"]["quotes_cents"][tender_route][r["vehicle_type"]]
        due[vid,cycle,tid,"VEHICLE_WAIT",at,start,charge]+=1
        due[vid,cycle,tid,"TRANSPORT",end,end,price]+=1
        trips.append(dict(vehicle=vid,cycle=cycle,trip=tid,route=r["route"],demand_route=tender_route,
            called=calls[key]["t"],arrive=at,start=start,depart=end,returned=returns[key]["t"],
            tickets=json.loads(r["orders_json"]),booking_quote_cents=booked_quote,fare_cents=price,wait_cents=charge))
    terminal=load(out/"terminal_vehicles.json")
    assert due==actual and calls.keys()==arrived.keys()==returns.keys()
    assert len(terminal)==8 and all(v["status"]=="MARKET" and v["trip_id"] is None for v in terminal.values())
    assert clock[-1]["t"]==END and not any(clock[-1]["active_holds"].values())
    paid=Counter()
    for key,v in actual.items():
        paid[key[3]]+=key[-1]*v
    tickets={r["id"]:dict(ready_s=orders[r["id"]]["ready"],depart_s=int(r["depart"]) if r["depart"] else None,
                         status=r["status"],trip=r["trip_id"],vehicle=r["vehicle_id"]) for r in rows(out/"orders.csv")}
    assert set(tickets)==set(orders)
    return dict(status=certificate["status"],first=first,first_control_close=close,trips=trips,tickets=tickets,
        cash_cents=sum(paid.values()),fee_components_cents=paid,terminal=terminal,
        service_24h=service(tickets,24,END),service_48h=service(tickets,48,END),
        instrumentation=dict(controller_calls=len(controls),shadow_budget_max_candidates=2,
            wall_total_ns=sum(q["budget_ns"] for q in controls),
            real_market_tender_opportunities=sum(q["tender_qualified"] for q in controls),
            holds=sum(q["applied_reservation_delay"] for q in controls),
            two_equivalent_market_at_unsuppressed_tender=sum(q["tender_qualified"] and
              not q["applied_reservation_delay"] and len(q["equal_market_menu"])>=2 for q in controls),
            nonzero_guard_shadow_at_unsuppressed_tender=sum(q["tender_qualified"] and
              not q["applied_reservation_delay"] and q["preferred"]!=0 for q in controls),
            actual_guard_selection_changes=sum(q["selected_index"]!=0 for q in controls),
            early_batch_observations=[dict(t=q["t"],preview=q["preview"],held=q["applied_reservation_delay"])
                         for q in controls if q["early_batch_release"]]))


def compare(a,b):
    if a["status"]!=b["status"] or a["status"]!="DEPARTURE_MANIFEST_CERTIFIED":
        return dict(gate="UNCERTIFIED")
    if any(t["depart_s"] is None for q in (a,b) for t in q["tickets"].values()):
        return dict(gate="INCOMPLETE")
    dx={k:b["tickets"][k]["depart_s"]-v["depart_s"] for k,v in a["tickets"].items()}
    dc=b["cash_cents"]-a["cash_cents"]
    complete48=b["service_48h"]["departed_within"]==len(b["tickets"])
    improve=(min(dx.values())<0 or dc<0)
    meets=complete48 and max(dx.values())<=0 and dc<=0
    return dict(gate="PASS" if meets else "FAIL",all_48h=complete48,any_positive=improve,per_ticket_delay_s=dx,
                cash_delta_cents=dc,no_ticket_later=max(dx.values())<=0)


def run(frozen,release,out):
    m=load(frozen/"input-manifest.json")
    ack=load(release)
    mark=sha((frozen/"input-manifest.json").read_bytes())
    assert mark==ack["input_manifest_sha256"]
    assert m["design_freeze_sha256"]==sha((frozen/"design-freeze.json").read_bytes())
    assert all(sha((ROOT/p).read_bytes())==h for p,h in load(frozen/"design-freeze.json")["source_sha256"].items())
    assert all(sha((frozen/p["file"]).read_bytes())==p["sha256"] for p in m["inputs"].values())
    out.mkdir(parents=True,exist_ok=False)
    save(out/"run-gate.json",dict(t=utc(),release_sha256=sha(release.read_bytes()),input_manifest_sha256=mark))
    result={}
    for case,settings in m["inputs"].items():
        parent=out/case
        parent.mkdir()
        arms={}
        for arm in ARMS:
            try:
                arms[arm]=run_arm(frozen/settings["file"],parent/arm,arm)
            except Exception as error:
                arms[arm]=dict(status="EVIDENCE_AUDIT_FAILURE",reason=f"{type(error).__name__}:{error}",
                               traceback=traceback.format_exc())
            save(parent/(arm+"-summary.json"),arms[arm])
        result[case]=dict(arms=arms,DN=compare(arms["native"],arms["defer"]),
                         GN=compare(arms["native"],arms["defer_guard"]),GD=compare(arms["defer"],arms["defer_guard"]))
    pooled={}
    for key in ("DN","GN","GD"):
        cases=[v[key] for v in result.values()]
        pooled[key]=all(p["gate"]=="PASS" for p in cases) and any(p.get("any_positive",False) for p in cases)
    save(out/"comparison.json",dict(attempted=9,completed_at=utc(),universal_gates_passed=pooled,cases=result))
    print(json.dumps({c:{a:o["status"] for a,o in d["arms"].items()} for c,d in result.items()},ensure_ascii=False))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze",type=Path)
    parser.add_argument("--frozen",type=Path)
    parser.add_argument("--release",type=Path)
    parser.add_argument("--out",type=Path)
    opts=parser.parse_args()
    if opts.freeze:
        freeze(opts.freeze.resolve())
    else:
        run(opts.frozen.resolve(),opts.release.resolve(),opts.out.resolve())
