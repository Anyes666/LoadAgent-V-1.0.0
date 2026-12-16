"""Two non-interchangeable cohorts. Only invented cases are exported to the browser."""
from collections import Counter
from datetime import datetime
from math import prod
import random

from experiments.linyi_v21.inputs import ROOT, check, digest, lines, network, read
from experiments.linyi_v21.resources import floor_plan
from experiments.linyi_v21.verify import verify_layout


def fixed_world(cfg):
    src = cfg["source"]
    scope = ROOT / "experiments/linyi_v21/scope.json"
    check(digest(scope) == src["scope_sha256"], "scope")
    nodes = network(read(scope))
    batch = ROOT / "artifacts/linyi_v21" / src["parent_run"]
    path = batch / "manifest.json"
    check(digest(path) == src["parent_sha256"], "wrong parent")
    m = read(path)
    check(m["status"] == "SUCCESS", "parent failed")
    check(digest(batch / "vehicles.json") == m["outputs"]["vehicles.json"], "truck reference")
    return nodes, read(batch / "vehicles.json"), m


def make_unit(order, ordinal, pieces, kg_g, mm, layers, ready, issue, cfg):
    # Full pallet envelope. Ready pallets are composed once from their contents too.
    ref = cfg["unit"]
    l, w, h = ref["base_mm"]
    x, y, z = mm
    count = (l // x) * (w // y)
    check(pieces > 0 and count > 0 and min(x,y,z,kg_g)>0, "unit values")
    levels = (pieces+count-1)//count
    check(levels <= layers, "unsupported tier")
    gross = kg_g + ref["pallet_g"] + ref["wrap_g"]
    box = [l, w, h + z*levels]
    check(gross <= ref["gross_g"] and box[2] <= ref["max_height_mm"], "unit limit")
    return dict(id=f"{order['id']}.{ordinal}", order=order["id"], trip=order["trip"],
                at=order["at"], pieces=pieces, net_g=kg_g, weight_g=gross, article_mm=mm,
                tiers=levels, mm=box, outer_mm3=prod(box), ready=ready, issue=issue,
                verified_physical=False)


def synthetic(cfg):
    rng = random.Random(cfg["seed"])
    orders, units = [], []
    for i, count in enumerate(cfg["trial_counts"]):
        for n in range(count):
            j = len(orders)
            o = dict(id=f"S{j+1:03}", trip=f"T{i+1:02}", stop=f"L{i+1:02}-P01",
                     at=i*105+20*n+rng.randrange(40), source="synthetic")
            orders.append(o)
            for b in range(1 + int(j % 7 == 2)):
                mm=rng.choice([[400,300,225],[300,250,320],[500,400,280],[400,400,370]])
                pieces=rng.randint(4,12)
                grams=pieces*rng.randint(4500,18500)
                units.append(make_unit(o, b+1, pieces, grams, mm, 3, j%4 == 1, j%11 == 3 and b==0, cfg))
    return orders, units, {"cohort":"synthetic","orders":len(orders)}


def enterprise(cfg, manifest):
    # Fixed L01..L08 first stops, original times preserved. One-layer, no carton rotation.
    # Eligibility is for a process exercise only. No inference of actual physical permission.
    path = ROOT.parent / manifest["private_output"] / "2026_base.jsonl"
    check(digest(path)==manifest["private_hashes"][path.name], "private input")
    stops = {f"L{i:02}-P01":f"T{i:02}" for i in range(1,9)}
    tally=Counter()
    orders, units = [], []
    ref = cfg["unit"]
    L,W,H=ref["base_mm"]
    for c in lines(path):
        l,w,h=c["mm"]
        if c["basis"]!="generic_list" or c["review_rounding"]:
            tally["outside_generic_or_review"]+=1
        elif (c["weight_g"]+ref["pallet_g"]+ref["wrap_g"]>ref["gross_g"]
              or c["pieces"]>(L//l)*(W//w) or H+h>ref["max_height_mm"]
              or max(g["grams"] for g in c["mass_groups"])>ref["carton_max_g"]):
            tally["outside_handling_envelope"]+=1
        elif c["stop"] not in stops:
            tally["outside_selected_stops"]+=1
        else:
            tally["included"]+=1
            t = datetime.fromisoformat(c["scan_proxy"])
            check(str(t.date())=="2026-04-01" and c["clock_source"]=="clock-v1-estimate","clock assumption")
            o=dict(id=c["id"],trip=stops[c["stop"]],stop=c["stop"],at=t.hour*3600+t.minute*60+t.second,
                   source="enterprise_extended",scan_estimate=c["scan_proxy"])
            orders.append(o)
            units.append(make_unit(o,1,c["pieces"],c["weight_g"],c["mm"],1,False,False,cfg))
    check(sum(tally.values())==1399 and len(orders)==len({o["id"]for o in orders}),"denominator")
    return orders, units, {"cohort":"enterprise_extended","partition":dict(tally),"hash":digest(path)}


def assemble(cfg, private=False):
    nodes, vehicles, parent=fixed_world(cfg)
    orders,units,info=enterprise(cfg,parent) if private else synthetic(cfg)
    check(len({o["id"] for o in orders})==len(orders),"duplicate ticket")
    check(len({u["id"] for u in units})==len(units),"duplicate unit")
    for o in orders:
        check(o["stop"] in nodes, "unknown stop")
        subset=[u for u in units if u["order"]==o["id"]]
        o.update(pieces=sum(u["pieces"] for u in subset), net_g=sum(u["net_g"] for u in subset))
    trucks=[]
    t=cfg["seconds"]
    for i, model in enumerate(cfg["trip_vehicles"]):
        key=f"T{i+1:02}"
        tickets=[o for o in orders if o["trip"]==key]
        group=[u for u in units if u["trip"]==key]
        check(len(set(o["stop"] for o in tickets))==1 and 0<len(group)<=cfg["site"]["slots_per_trip"],"batch")
        # Adaptor: the V2.1 placement solver sees one handling unit per pallet, never N copies of it.
        cargo=[dict(u,pieces=1)for u in group]
        layout=floor_plan(cargo,vehicles[model])
        check(layout is not None, "fixed manifest needs a new truck plan")
        verify_layout(cargo,layout,vehicles[model])
        call=max(o["at"] for o in tickets)
        confirm=call+(t["spot_confirm"] if i>=4 else 0)
        arrival=confirm+(t["spot_approach"] if i>=4 else t["contract_approach"])
        travel=t["road"][i]
        handling=t["handoff_base"]+len(cargo)*t["handoff_per_pallet"]
        trucks.append(dict(id=key,model=model,box_mm=vehicles[model]["mm"],stop=tickets[0]["stop"],call=call,confirm=confirm,arrival=arrival,
                           source="spot" if i>=4 else "contract",travel=travel,handling=handling,
                           due=arrival+t["service_allowance"]+travel+handling,layout=layout))
    check({u["id"] for u in units}=={p[0]for x in trucks for p in x["layout"]},"trip continuity")
    info.update(ticket_count=len(orders),unit_count=len(units),pieces=sum(o["pieces"]for o in orders),
                start=min(o["at"] for o in orders),gross_g=sum(u["weight_g"]for u in units),
                measured=False,production_enabled=False)
    return dict(orders=orders,units=units,trucks=trucks,info=info)
