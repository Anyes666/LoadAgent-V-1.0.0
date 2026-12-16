"""Rebuild the day solely from the pinned eligible cohort and the controlled business files.

No contact identifiers, raw cargo names, historical account figures or retrospective
road intervals enter the Hub policy. The last two are joined ONLY for evaluation.
"""
from collections import Counter, defaultdict
from datetime import datetime
from math import ceil, prod
import openpyxl
from experiments.linyi_mech.supply import fixed_world
from experiments.linyi_cargo_evidence.combine import key, select
from . import carriers, money, road
from .batch import Trial, HERE, ROOT, AUTO, digest, dump, read, check

MECH = HERE.parent / "linyi_mech"
V21 = HERE.parent / "linyi_v21"
AUTO_STEPS = "ADMIT DWS FEED CELL ISSUE ASSEMBLE RECYCLE FILM RELEASE CART TRANSFER RETURN POSITION PRESENT LOAD".split()
DATE = datetime(2026,4,1)


def clock(text):
    value = datetime.fromisoformat(text)
    check(value.date()==DATE.date() and value.microsecond==0 and value.tzinfo is None,"date precision")
    return int((value-DATE).total_seconds())


def vehicle_configuration(t, c):
    m=read(t.pin("workbench_site",MECH/"settings.json",origin="engineering scenario"))
    parent=m["source"]
    nodes,vehicles,_=fixed_world(m)
    scope=read(t.pin("scope",V21/"scope.json",parent["scope_sha256"],"research geography"))
    for i,(rel,sha) in enumerate(scope["files"].items()):
        t.pin("scope_file_"+str(i),ROOT/rel,sha,"frozen network")
    upstream=ROOT/"artifacts/linyi_v21"/parent["parent_run"]
    header=read(t.pin("reference_manifest",upstream/"manifest.json",parent["parent_sha256"],"fixed fleet"))
    t.pin("reference_vehicles",upstream/"vehicles.json", header["outputs"]["vehicles.json"],"fixed fleet")
    f=read(t.pin("fleet_config",V21/"development.json",origin="simulated 1-way offer"))["fleet"]
    scene=read(t.pin("teaching",AUTO/"scene.json",origin="synthetic motion rig"))
    p=c["params"]; b=scene["sec"]
    check(c["seeds"]==[101,202,303] and len(nodes)==25 and len(set(nodes.values()))==12,"cohort clocks and world")
    check(p["responseS"]==f["response_s"] and p["approachS"]==f["lead_s"] and f["quote_fen"] is None,
          "supply anchors")
    for target,source in {"checkS":"gateCheck","backS":"back","prepareS":"prepare","secureS":"secure",
                          "exitS":"leave","reviewS":"recheck","magazineS":"supply","magazineN":"emptyLot"}.items():
        check(p[target]==b[source],"teaching parameter "+target)
    check(c["costs"]["operatorFenPerHourIllustration"]==100*m["money"]["default_loaded_labor_yuan_h"],
          "prior wage assumption")
    check(c["downstream"]["setupS"]==b["unloadSetup"] and c["downstream"]["receiptS"]==b["receipt"]
          and c["downstream"]["unloadPerUnitS"]==b["unload"],"terminal service anchors")
    t.pin("carriers",HERE/"carriers.json",origin="engineering assumptions FORM-CARRIER-1")
    p["stopLanes"]=nodes
    p["truck"]=dict(**vehicles[c["fleet"]],maxUnits=carriers.CONFIG["slot_limit"],
                    gapMm=carriers.CONFIG["between_units_mm"],endMm=p["endClearanceMm"])
    check(p["truck"]["mm"][0]==9600 and p["truck"]["maxUnits"]==scene["geom"]["slotLimit"],"vehicle geometry")
    check(p["truck"]["endMm"]>=150 and len(p["palletLoadS"])==p["truck"]["maxUnits"],"long truck interlock")
    return nodes, vehicles


def evidence(t, parents):
    prior,_,_=t.upstream(parents["gauge"],["comparison.json"])
    check(read(prior/"comparison.json")["corrected"]["mapped"]["units_for_accepted_tickets"]==133,"gauge not passed")
    _,relay,rm=t.upstream(parents["relay"],["support.json","relay/native_traces.jsonl.gz","relay/chain_probe.json"])
    public, cap, cm = t.upstream(parents["cap"],["cap/clearance_probe.json","summary.json"])
    proof,_,_=t.upstream(parents["proof"],["summary.json"])
    native,_,nm=t.upstream(parents["native"],["building.json","LinyiAutomatedHub.alp"])
    cert=read(proof/"summary.json")
    check(cert["parent"]==nm["run_id"] and cert["cases"]==9 and not cert["non_geometry_drift"],"teaching audit")
    shape=read(cap/"cap/clearance_probe.json")
    check(digest(native/"building.json")==shape["teaching_assets_sha256"]["building.json"] and
          shape["geometry_version"]==nm["geometry_version"]==cm["geometry_version"] and
          shape["sha256"]["native_traces.jsonl.gz"]==rm["private_hashes"]["relay/native_traces.jsonl.gz"] and
          read(public/"summary.json")["mapped_tickets"]==74 and shape["passed"]==shape["case_count"]==37,
          "motion chain not verified")
    by_key={key(x):(i,x) for i,x in enumerate(shape["cases"],1)}
    support={(x["ticket"],x["unit"]):x for x in read(relay/"support.json")}
    check(len(support)==133 and len(by_key)==37,"incomplete support proof")
    return by_key,support


def base_unit(ticket,u,carrier,mm,times):
    check(all(type(v) is int and v>0 for v in times.values()),"invalid timing")
    return dict(id=ticket+"."+str(u["unit"]),pieces=u["pieces"],first=u["first"], last=u["last"],
                netG=u["net_g"],tareG=u["gross_g"]-u["net_g"],grossG=u["gross_g"],declaredMm3=u["declared_mm3"],
                mm=mm,articleMm=u["article_mm"],carrier=carrier,times=times)


def box(ticket,u,by_key,support,first_cycle):
    k,c=by_key[key(u)]
    proof=support[ticket,u["unit"]]
    check(k==proof["gauge"] and proof["full"]["status"]=="PASS" and proof["min_partial_seat_mm"]>0 and
          c["status"]=="PASS" and c["native"]["status"]=="PASS" and
          all(q["status"]=="PASS" for q in c["checks"].values()),"box proof")
    times={s:c["native"]["stage_durations_s"][s] for s in AUTO_STEPS}
    # The actual cycle is resolved by final unit position at vehicle assembly.
    times["LOAD"]=first_cycle
    a=base_unit(ticket,u,"PALLET",[1200,1000,u["gross_height_mm"]],times)
    check(prod(a["mm"])==u["outer_mm3"] and a["tareG"]==27000,"pallet envelope")
    return dict(**a,gauge=k,staticMarginMm=proof["full"]["min_margin_mm"],
                stagedMarginMm=proof["min_partial_seat_mm"],proof="SINGLE_GAUGE_PLUS_STATIC")


def special(ticket,u,hint):
    sec=carriers.CONFIG["carriers"][hint]["seconds"]
    # Split existing engineering totals into explicitly occupied, contiguous custody stages.
    times=dict(FORM_SETUP=sec["setup"]*2//3, FORM_PICK=u["pieces"]*sec["per_piece"],
               FORM_FIX=sec["setup"]-sec["setup"]*2//3, FORM_TRANSFER=sec["transfer"],
               POSITION=8,FORM_PRESENT=sec["load"]//3,FORM_LOAD=sec["load"]-sec["load"]//3)
    check(sum(times[k] for k in ("FORM_SETUP","FORM_PICK","FORM_FIX"))==u["service_pack_s"]
          and times["FORM_PRESENT"]+times["FORM_LOAD"]==u["service_load_s"] and
          times["FORM_TRANSFER"]==u["service_transfer_s"],"special time split")
    return dict(**base_unit(ticket,u,hint,u["mm"],times),fixture=u["carrier"], gauge=None,
                gridOriginMm=u["grid_origin_mm"],gridPitchMm=u["grid_pitch_mm"],gridCols=u["grid_cols"],
                proof="HYPOTHETICAL_FIXTURE",staticMarginMm=None,stagedMarginMm=None)


def totals(rows):
    return {"tickets":len(rows), **{k:sum(v[k] for v in rows) for k in ("pieces","weightG","declaredMm3")}}


def build(t):
    cfg=read(t.pin("scenario",HERE/"scenario.json",origin="research assumptions"))
    parents=read(t.pin("selection",HERE/"parents.json",origin="prior batches"))
    nodes,vehicles=vehicle_configuration(t,cfg)
    dock,_,_=t.upstream(parents["dock"],["summary.json","cycles/dockcycle.json"])
    measured=read(dock/"summary.json")
    check(measured["revisedPassed"]==14 and measured["loadS"]==cfg["params"]["palletLoadS"]
          and measured["nominalEndMm"]==cfg["params"]["truck"]["endMm"], "slot timing and collision evidence")
    by_key,support=evidence(t,parents)
    rows,units=t.base_data()
    selected,grouped,keys,_=select(rows,units)
    check(len(selected)==74 and set(keys)==set(by_key),"mask changed")
    t.m["stage"]="controlled join"
    prices=money.amounts(t.pin)
    check(all(type(v["freightFen"]) is int for v in prices.values()),"missing or invalid freightFen")
    roads=road.proxies(t.pin)
    check(set(prices)=={v["ticket"] for v in rows} and set(roads)==set(nodes),"identity coverage")
    check(sum(x["n"] for x in roads.values())==55 and sum(x["paired_before_cutoff_n"] for x in roads.values())==0,
          "post-cutoff proxy must be kept out of the engine")
    new=[]
    geometry={}
    form=defaultdict(lambda:defaultdict(Counter))
    revised=dict(carriers.CONFIG,end_clearance_mm=cfg["params"]["endClearanceMm"])
    t.m["stage"]="integer allocation and class screening"
    for raw in rows:
        k,route,hint=raw["ticket"],raw["route"],raw["hint"]
        check(nodes[raw["stop"]]==raw["lane"] and raw["ticket_one_vehicle"] and
              not raw["release"] and all(v is None for v in raw["actual"].values()),"source qualification")
        output=dict(id=k,lane=raw["lane"],stop=raw["stop"],route=route,hint=hint,flags=raw["flags"],
                    kind="HOLD",reason=route,scans=[clock(x) for x in raw["estimated_times"]],units=[],
                    pieces=raw["pieces"],weightG=raw["weight_g"],declaredMm3=raw["declared_mm3"])
        check(len(output["scans"])==3 and raw["estimated_times"][0]==raw["scan_estimate"],"time index")
        if k in selected:
            check(route in ("CONDITIONAL","PRECISION") and not raw["flags"],"automatic route")
            output.update(kind="AUTO",reason=None,
                units=[box(k,u,by_key,support,cfg["params"]["palletLoadS"][0]) for u in grouped[k]])
        elif route=="FORM":
            check(not raw["flags"],"no unresolved safety flag may enter the fixture scenario")
            outcomes={}
            for profile in carriers.PROFILES:
                a,parts=carriers.assess(raw,vehicles,profile,config=revised)
                eligible=a["geometry_pass"] and not a["vehicle_reasons"][cfg["fleet"]]
                counts=form[hint][profile]
                counts.update(dict(tickets=1,built=int(a["built"]),pass_any=int(a["geometry_pass"]),
                                   pass_96=int(eligible),pieces=raw["pieces"],unit_n=len(parts)))
                outcomes[profile]={"screen":a,"eligible96":eligible,"parts":[{x:u[x] for x in (
                    "unit","first","last","pieces","net_g","declared_mm3","tare_g","gross_g","mm",
                    "article_mm","grid_origin_mm","grid_pitch_mm","grid_cols")} for u in parts]}
                if profile=="base":
                    if eligible:
                        output.update(kind="FORM",reason=None,units=[special(k,u,hint) for u in parts])
                    else:
                        output.update(reason="FORM_LIMIT",issues=list(dict.fromkeys(a["issues"]+
                            ((a["vehicle_reasons"] or {}).get(cfg["fleet"]) or []))))
            geometry[k]=outcomes
        if output["kind"]!="HOLD":
            parts=output["units"]
            limits=cfg["params"]["truck"]
            check(all(all(x<=y for x,y in zip(u["mm"],cfg["params"]["stageEnvelopeMm"],strict=True))
                      for u in parts),"stage envelope")
            check(0<len(parts)<=limits["maxUnits"] and sum(z["mm"][0] for z in parts)+
                  limits["gapMm"]*(len(parts)-1)+2*limits["endMm"]<=limits["mm"][0],"whole row")
            for u0,v0 in (("pieces","pieces"),("netG","weightG"),("declaredMm3","declaredMm3")):
                check(sum(u[u0] for u in parts)==output[v0],"unit conservation")
        new.append(output)
    check(totals(new)==dict(tickets=1399,pieces=21450,weightG=741422000,declaredMm3=1986890000000),"cohort totals")
    check(len(geometry)==261 and sum(t["kind"]=="AUTO" for t in new)==74 and len(set(v["stop"] for v in new))==24,
          "order cohort")
    payload={k:cfg[k] for k in ("version","day","observation","optimization","realRelease","production","params","scenarios")}
    payload["tickets"]=new
    for name,data in (("payload",payload),("fixture_profiles",geometry),("money",prices),("roads",roads)):
        dump(t.private/(name+".json"),data,True)
    fields={k:dict(count=sum(row[k] is not None for row in prices.values()),totalFen=sum(row[k] for row in prices.values()
             if row[k] is not None),semantic=v) for k,v in money.AMOUNT_SEMANTICS.items()}
    comp=[r for r in prices.values() if r["reportedTicketFen"] is not None]
    summary=dict(cohort=totals(new),origins=Counter(v["route"] for v in new),
        same_department=sum(raw["same_department"] for raw in rows),
        department_matched_by_kind=Counter(v["kind"] for v,raw in zip(new,rows,strict=True) if raw["same_department"]),
        by_kind={k:totals([v for v in new if v["kind"]==k]) for k in ("AUTO","FORM","HOLD")},
        units=Counter(x["carrier"] for v in new for x in v["units"]),
        fixture_profiles=form,fields=fields,negative_ticket_gross=sum(x["reportedTicketFen"]<0 for x in comp),
        ticket_gross_matches_difference=sum(x["freightFen"]-x["settledLineFen"]==x["reportedTicketFen"]
                                            for x in comp if x["settledLineFen"] is not None),
        lanes=len(set(x["lane"] for x in new)),points=len(set(x["stop"] for x in new)),available_points=len(nodes),
        road=dict(pairs=sum(x["n"] for x in roads.values()),points=len(roads),
             one_record_points=sum(x["n"]==1 for x in roads.values()),
             completed_before_midnight=sum(x["paired_before_cutoff_n"] for x in roads.values()),
             quick_unload=sum(x["arrival_to_unload_zero_1s_n"] for x in roads.values())),
        payload_sha256=digest(t.private/"payload.json"),release=False,physical_qualification=None)
    dump(t.out/"summary.json",summary)
    print("prepared",summary["by_kind"],summary["units"],flush=True)


if __name__=="__main__":
    conf=read(HERE/"scenario.json")
    source=[HERE/f for f in ("prepare.py","parents.json","scenario.json","carriers.py","carriers.json","money.py","road.py",
                             "contract.md")]+[V21/f for f in ("cargo.py","resources.py","development.json","scope.json")]+[
                             MECH/"supply.py",MECH/"settings.json"]
    with Trial("prepare","prepare",conf,source) as task:
        task.m["environment"]["openpyxl"]=openpyxl.__version__
        build(task)
