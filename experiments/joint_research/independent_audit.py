"""Independent offline reconstruction. No solver, policy, execution or pricing imports."""
import argparse
import csv
import gzip
import hashlib
import itertools
import json
import math
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

TOL = 2e-5


class Mismatch(ValueError):
    pass


def insist(condition, label, *detail):
    if not condition:
        raise Mismatch(label + " " + repr(detail)[:480])


def get_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_rows(path):
    with gzip.open(path, "rt", encoding="utf-8") as src:
        return [json.loads(x) for x in src]


def same(a, b):
    return math.isclose(a,b,abs_tol=TOL,rel_tol=1e-9)


def rows_by(rows, key):
    result = {row[key]:row for row in rows}
    insist(len(rows)==len(result), "duplicate key", key)
    return result


def window_allows(start, end, pair):
    lo, hi = pair
    if lo == 0 and hi == 1440:
        return True
    for day in range(start//1440-1,end//1440+1):
        left=1440*day+lo
        right=1440*day+hi+(1440 if hi<lo else 0)
        if left<=start<=end<=right:
            return True
    return False


def overlap(a,b,one):
    size = {"x":"l","y":"w","z":"h"}[one]
    return min(a[one]+a[size], b[one]+b[size]) - max(a[one],b[one]) > TOL


def check_geometry(cargo, vehicle, stops, places, logged):
    """Replay each removal from physical poses. Returns remaining states independently."""
    pos = rows_by(places,"id")
    insist(set(pos)==set(cargo), "physical membership")
    insist(sum(h["kg"] for h in cargo.values())<=vehicle["kg"]+TOL, "gross payload")
    cube = sum(h["l"]*h["w"]*h["h"] for h in cargo.values())/1e9
    for key in ("effective_m3","max_m3"):
        if key in vehicle:
            insist(cube<=vehicle[key]+TOL,"vehicle usable volume",key)
    all_groups={h["group"] for h in cargo.values()}
    for a,b in vehicle.get("incompatible_groups",[["food","odor"]]):
        insist(not {a,b}<=all_groups, "incompatible cargo",a,b)
    door_offset=(vehicle["w"]-vehicle["door_w"])/2
    for hid,p in pos.items():
        h=cargo[hid]
        xy=[h["w"],h["l"]] if p.get("rotated") else [h["l"],h["w"]]
        insist(not p.get("rotated") or h["rotate"],"rotation forbidden",hid)
        insist(all(same(p[k],n) for k,n in zip(("l","w","h"),[*xy,h["h"]])),"HU extents changed",hid)
        insist(-TOL<=p["x"] and p["x"]+p["l"]<=vehicle["l"]+TOL and p["z"]>=-TOL,"vehicle boundary",hid)
        insist(p["y"]>=door_offset-TOL and p["y"]+p["w"]<=vehicle["w"]-door_offset+TOL and
               p["z"]+p["h"]<=min(vehicle["h"],vehicle["door_h"])+TOL,"door sweep",hid)
    for a,b in itertools.combinations(places,2):
        insist(not all(overlap(a,b,axis) for axis in "xyz"),"volume intersection",a["id"],b["id"])
    remaining=set(pos)
    states=[]
    def standing(reported):
        ids=sorted(remaining)
        mass=sum(cargo[i]["kg"] for i in ids)
        insist(set(reported["remaining"])==remaining and same(reported["mass_kg"],mass),"residual mass/HUs",ids)
        carried=Counter()
        layers={hid:1 for hid in ids}
        for hid in sorted(ids,key=lambda i:pos[i]["z"],reverse=True):
            p=pos[hid]
            if p["z"] < TOL:
                continue
            supports=[other for other in ids if same(pos[other]["z"]+pos[other]["h"],p["z"]) and
                      all(pos[other][a]-TOL<=p[a] and p[a]+p[d]<=pos[other][a]+pos[other][d]+TOL
                          for a,d in (("x","l"),("y","w")))]
            insist(len(supports)==1,"residual support missing/ambiguous",hid)
            support=supports[0]
            insist(cargo[hid].get("can_be_upper",True),"forbidden upper HU",hid)
            insist(cargo[support]["can_stack"] and not cargo[support].get("fragile"),"cannot stack",support)
            carried[support]+=cargo[hid]["kg"]+carried[hid]
            layers[support]=max(layers[support],layers[hid]+1)
            insist(carried[support]<=cargo[support]["top_load_kg"]+TOL,"stack overload",support)
        depth = max(layers.values(),default=0)
        insist(depth<=vehicle.get("max_layers",3) and depth==reported["max_layers"],"stack depth",depth)
        floor=max(((cargo[i]["kg"]+carried[i])*1e6/(pos[i]["l"]*pos[i]["w"]) for i in ids if pos[i]["z"]<TOL),default=0)
        insist(floor<=vehicle.get("floor_max_kg_m2",math.inf)+TOL and same(floor,reported["peak_floor_kg_m2"]),
               "floor pressure",floor)
        cg=[sum(cargo[i]["kg"]*(pos[i][a]+pos[i][d]/2) for i in ids)/mass for a,d in (("x","l"),("y","w"),("z","h"))] if mass else None
        insist((cg is None)==(reported["cg_mm"] is None),"empty truck CG")
        if cg:
            insist(all(same(a,b) for a,b in zip(cg,reported["cg_mm"])),"CG identity",cg,reported["cg_mm"])
            for coord,dim,key,default in ((cg[0],"l","cg_x",[.15,.85]),(cg[1],"w","cg_y",[.1,.9])):
                lo,hi=vehicle.get(key,default)
                insist(lo-TOL<=coord/vehicle[dim]<=hi+TOL,"residual CG range",coord)
        if vehicle.get("axles"):
            axle=vehicle["axles"]; x0,x1=axle["x_mm"]
            load1=sum(cargo[i]["kg"]*(pos[i]["x"]+pos[i]["l"]/2-x0)/(x1-x0) for i in ids)
            actual=[axle["tare_kg"][0]+mass-load1,axle["tare_kg"][1]+load1]
            for lo,v,hi,recorded in zip(axle.get("minimum_kg",[0,0]),actual,axle["limits_kg"],reported["axle_load_kg"]):
                insist(lo-TOL<=v<=hi+TOL and same(v,recorded),"residual axle reaction",v,recorded)
        states.append((len(ids),mass))
    standing(logged["initial"])
    removed=[]
    insist(stops==[s["node"] for s in logged["stops"]],"stop omission or permutation")
    for record in logged["stops"]:
        node=record["node"]; action=record["unloaded"]
        insist(set(action)=={h for h in remaining if cargo[h]["node"]==node} and len(action)==len(set(action)),"stop membership",node)
        for hid in action:
            p=pos[hid]
            for oid in remaining-{hid}:
                q=pos[oid]
                insist(not (q["x"]+q["l"]<=p["x"]+TOL and overlap(q,p,"y") and overlap(q,p,"z")),"straight extraction blocked",hid,oid,node)
                insist(not (same(q["z"],p["z"]+p["h"]) and overlap(q,p,"x") and overlap(q,p,"y")),"removing support under cargo",hid,oid,node)
            remaining.remove(hid); removed.append(hid)
        standing(record)
    insist(not remaining and logged["load_sequence"]==list(reversed(removed)),"load/unload sequence")
    return states


class Case:
    def __init__(self, path):
        self.path=path
        self.manifest=get_json(path/"manifest.json")
        meta=self.manifest
        self.metrics=get_json(path/"metrics.json")
        src=(path/meta["input"]).read_bytes()
        insist(hashlib.sha256(src).hexdigest()==meta["data_hash"],"input digest")
        self.world=json.loads(src)
        for name in ("events","decisions","allocations","order_results","plans"):
            setattr(self,name,read_rows(path/(name+".jsonl.gz")))
        with (path/"costs.csv").open(encoding="utf-8-sig",newline="") as file:
            self.costs=list(csv.DictReader(file))
        self.s=self.world["settings"]
        self.o=rows_by(self.world["orders"],"id"); self.h=rows_by(self.world["hus"],"id")
        self.lines=rows_by(self.world["lines"],"id"); self.v=rows_by(self.world["vehicles"],"id")
        self.p=rows_by(self.plans,"trip_id")
        self.by_o=defaultdict(set)
        for hid,h in self.h.items():
            self.by_o[h["order_id"]].add(hid)
        self.e=defaultdict(list)
        for e in self.events:
            self.e[e["kind"]].append(e)
        self.known={e["hu_id"]:e["at"] for e in self.e["KNOWN"]}
        self.measured=defaultdict(list)
        for e in self.e["MEASURED"]:
            self.measured[e["hu_id"]].append(e)
        self.summary={}

    def physical_identity(self):
        # Keep route, admission, contract, procurement, topology, physical attributes and event trajectories.
        # Observation regimes deliberately change declarations, field certifications and their provenance.
        disclosure={"observed","observation_basis","observation_version","observation_source","field_meta",
                    "mass_certified","dimensions_certified"}
        hidden={k:self.world[k] for k in ("lines","vehicles","orders","settings")}
        hidden["environment"]=self.world.get("environment",{})
        hidden["hus"]=[{k:v for k,v in h.items() if k not in disclosure} for h in self.world["hus"]]
        data=json.dumps(hidden,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")
        return hashlib.sha256(data).hexdigest()

    def observed(self,hid,t):
        h=self.h[hid]
        fields={**h.get("observed",{}),"node":h["node"],"id":hid,"order_id":h["order_id"]}
        certified=[h.get("mass_certified",False),h.get("dimensions_certified",False)]
        for e in self.measured[hid]:
            if e["at"]<=t:
                fields.update(e["physical_fields"]); certified=[True,True]
        return fields,certified

    def quantities(self):
        state={}
        hand={}
        seen_parts=defaultdict(set)
        for a in self.allocations:
            h=a["hu_id"]; trip=a["trip_id"]; oid=self.h[h]["order_id"]
            insist((a["order_id"],a["node"],a["qty"])==(oid,self.o[oid]["node"],1),"allocation identity",h)
            prev=state.get(h)
            new=a["state"]
            if new=="LOCK":
                insist(prev is None and self.known[h]<=a["at"],"double/early reservation",h)
            elif new=="CANCEL":
                insist(prev==("LOCK",trip),"cancel without ownership",h)
            elif new=="DEPART":
                insist(prev==("LOCK",trip),"dispatch without ownership",h)
                seen_parts[oid].add(trip)
            elif new=="HANDOFF":
                insist(prev==("DEPART",trip) and h not in hand,"double/early handover",h)
                hand[h]=a["at"]
            elif new=="EXCEPTION":
                insist(prev in (("DEPART",trip),("LOCK",trip)),"exception with wrong HU owner",h)
            else:
                raise Mismatch("unknown allocation state "+new)
            state[h]=None if new=="CANCEL" else (new,trip)
        manifested=defaultdict(list)
        for a in self.allocations:
            manifested[a["trip_id"],a["state"]].append(a["hu_id"])
        for trip,p in self.p.items():
            insist(Counter(manifested[trip,"LOCK"])==Counter(p["hu_ids"]),"booking-plan HU mismatch",trip)
            if "depart" in p:
                insist(Counter(manifested[trip,"DEPART"])==Counter(p["hu_ids"]),"vehicle-departure HU mismatch",trip)
        given=rows_by(self.order_results,"order_id")
        exceptions={e["hu_id"] for e in self.e["HU_EXCEPTION"]}
        insist(set(hand).isdisjoint(exceptions) and set(hand)|exceptions==set(self.h),"unaccounted HU leftovers")
        event_handover=Counter((e["hu_id"],e["at"]) for e in self.e["HANDOFF"])
        insist(Counter(hand.items())==event_handover,"allocation/physical handover disagreement")
        counts=Counter(); byline=defaultdict(Counter)
        insist(set(given)==set(self.o),"original order denominator")
        for oid,o in self.o.items():
            ids=self.by_o[oid]; times=[hand[i] for i in ids if i in hand]
            finish=max(times) if len(times)==len(ids) else None
            ontime=finish is not None and finish<=o["due"]
            insist(o["total_hus"]==len(ids) and given[oid]["total_hus"]==len(ids),"original quantity",oid)
            insist((given[oid]["complete_at"],given[oid]["on_time"],given[oid]["delivered_hus"],given[oid]["parts"])==
                   (finish,ontime,len(times),len(seen_parts[oid])),"original completion",oid)
            if "earned_revenue_cents" in given[oid]:
                insist(given[oid]["earned_revenue_cents"]==(o.get("revenue_cents") if finish is not None else None),
                       "original contract income duplicated or recognized prematurely",oid)
            if times and o.get("max_gap") is not None:
                insist(max(times)-min(times)<=o["max_gap"],"handover separation",oid)
            trips=seen_parts[oid]
            insist(len(trips)<=o["max_parts"] and (len(trips)<=1 or o.get("split") in ("necessary","allowed")),"illegal split",oid)
            for trip in trips:
                insist(len(set(self.p[trip]["hu_ids"])&ids)>=o["min_qty"],"undersized split batch",oid,trip)
            if len(trips)>1 and o["split"]=="necessary":
                t=min(self.p[trip]["book"] for trip in trips)
                eligible=[v for v in self.v.values() if v["id"] in self.lines[o["line"]].get("vehicle_ids",self.v)
                          and o["line"] in v.get("eligible_lines",self.lines)]
                visible=[self.observed(h,t) for h in ids if self.known.get(h,math.inf)<=t]
                mass=sum(h["kg"] for h,c in visible if c[0])
                volume=sum(h["l"]*h["w"]*h["h"] for h,c in visible if c[1])
                insist(all(mass>v["kg"] or volume>v["l"]*v["w"]*v["h"] for v in eligible),
                       "necessary split lacks contemporary certified lower bound",oid,t,mass)
            for key,val in (("orders",1),("completed_orders",int(finish is not None)),("on_time_orders",int(ontime)),
                            ("partial_orders",int(0<len(times)<len(ids))),("delivered_hus",len(times)),("hus",len(ids))):
                counts[key]+=val; byline[o["line"]][key]+=val
        for k,v in counts.items():
            insist(self.metrics[k]==v,"service aggregate",k,v,self.metrics[k])
        for line,vals in byline.items():
            r=self.metrics["per_line"][line]
            insist((r["orders"],r["complete"],r["on_time"])==(vals["orders"],vals["completed_orders"],vals["on_time_orders"]),
                   "line-level service",line)
        self.summary.update(counts)

    def geometry(self):
        stations=0; measured_attempts=0
        for p in self.plans:
            ids=p["hu_ids"]; trip=p["trip_id"]
            line=self.lines[p["line"]]
            insist(line["dock"]==p["dock"] and all(self.o[self.h[h]["order_id"]]["line"]==p["line"] for h in ids),
                   "line/dock association",trip)
            intended={self.h[h]["node"] for h in ids}
            insist(p["stops"]==[n for n in line["nodes"] if n in intended],"unauthorized route",trip)
            v=self.v[p["vehicle_id"]]
            observed={h:self.observed(h,p["book"])[0] for h in ids}
            check_geometry(observed,v,p["stops"],p["placements"],p["planning_checks"])
            if "depart" not in p:
                if "actual_placements" in p and p["status"]=="cancelled":
                    measured_attempts+=1
                continue
            placement={x["id"]:x for x in p["placements"]}
            for x in p["actual_placements"]:
                insist(all(same(x[k],placement[x["id"]][k]) for k in ("x","y","z")) and
                       x.get("rotated")==placement[x["id"]].get("rotated"),"free physical relayout",trip)
            check_geometry({h:self.h[h] for h in ids},v,p["stops"],p["actual_placements"],p["execution_checks"])
            for stop in p["stops_actual"]:
                after=next(r for r in p["execution_checks"]["stops"] if r["node"]==stop["node"])
                insist(set(after["remaining"])==set(stop["after_unload"]["remaining"]),"onsite residual manifest",trip)
                stations+=1
        self.summary.update(verified_stop_states=stations,failed_measurement_attempts=measured_attempts)

    def finance(self):
        s=self.s; required=Counter(); prior_parts=Counter()
        def charge(cat,obj,start,end,qty,rate,line,free=0):
            required[(cat,obj,start,end,qty,rate,qty*rate,line,free)]+=1
        for e in self.e["STAGE_IN"]:
            hid=e["hu_id"]; t=e["at"]; a=self.h[hid]["arrival"]
            charge("overflow",hid,a,t,t-a,s["overflow_cents_per_hu_min"],e["line"])
        external=set(self.h)-{e["hu_id"] for e in self.e["STAGE_IN"]}
        for e in self.e["HU_EXCEPTION"]:
            hid=e["hu_id"]
            if hid in external and e["reason"]=="uncommitted_at_tail_cutoff":
                a=self.h[hid]["arrival"]; t=e["at"]
                charge("overflow",hid,a,t,t-a,s["overflow_cents_per_hu_min"],e["line"])
        stop_arrivals={(e["trip_id"],e["node"]):e["at"] for e in self.e["NODE_ARRIVE"]}
        stop_begins={(e["trip_id"],e["node"]):e for e in self.e["UNLOAD_START"]}
        for e in self.e["BOOK"]:
            trip=e["trip_id"]; t=e["at"]; line=e["line"]
            charge("booking",trip,t,t,1,s["booking_cents"],line)
        for e in self.e["LOAD_START"]:
            t=e["at"]; trip=e["trip_id"]; p=self.p[trip]; a=p["arrived"]; f=s["origin_free_min"]
            charge("origin_wait",trip,a,t,max(0,t-a-f),s["origin_wait_cents_per_min"],p["line"],f)
        for e in self.e["DEPART"]:
            trip=e["trip_id"]; t=e["at"]; p=self.p[trip]; line=p["line"]
            charge("procurement",trip,p["book"],t,1,self.lines[line]["prices"][p["vehicle_id"]],line)
            charge("loading",trip,p["load_start"],t,len(e["hu_ids"]),s["load_hu_cents"],line)
            for oid in {self.h[h]["order_id"] for h in e["hu_ids"]}:
                if prior_parts[oid]:
                    charge("split",trip+"/"+oid,t,t,1,s["split_cents"],line)
                prior_parts[oid]+=1
        for e in self.e["NODE_ARRIVE"]:
            t=e["at"]; oid=e["trip_id"]+"/"+e["node"]
            charge("stop",oid,t,t,1,s["stop_cents"],e["line"])
        for (trip,node),e in stop_begins.items():
            a=stop_arrivals[trip,node]; t=e["at"]; free=s["node_free_min"]
            charge("node_wait",trip+"/"+node,a,t,max(0,t-a-free),s["node_wait_cents_per_min"],e["line"],free)
        for e in self.e["UNLOAD_END"]:
            trip,node=e["trip_id"],e["node"]; begin=stop_begins[trip,node]["at"]
            charge("unloading",trip+"/"+node,begin,e["at"],len(e["hu_ids"]),s["unload_hu_cents"],e["line"])
        rejected={e["trip_id"] for e in self.e["LOAD_REJECT"]}
        for e in self.e["CANCEL"]:
            trip=e["trip_id"]; p=self.p[trip]; t=e["at"]
            charge("cancel",trip,p.get("arrived",t),t,1,s["cancel_cents"],p["line"])
            if trip in rejected:
                charge("rework",trip,p["load_start"],t,len(p["hu_ids"]),s["rework_cents_per_hu"],p["line"])
        for e in self.e["ORDER_CLOSE"]:
            oid=e["order_id"]; o=self.o[oid]; end=e["complete_at"]
            if end is None:
                charge("exception",oid,e["at"],e["at"],1,s["exception_cents"],o["line"])
            else:
                due=o["due"]
                charge("late",oid,min(end,due),end,max(0,end-due),s["late_cents_per_min"],o["line"])
        actual=Counter((r["category"],r["object_id"],*(int(r[k]) for k in ("start","end","quantity","unit_rate_cents","amount_cents")),
                        r["line"],int(r["free_min"])) for r in self.costs)
        insist(required==actual,"fee object/interval/quantity/rate mismatch",
               next(iter((required-actual).items()),None),next(iter((actual-required).items()),None))
        total=sum(k[6]*n for k,n in required.items())
        insist(total==self.metrics["cash_cents"],"cash sum",total)
        by_line=Counter(); by_category=Counter()
        for (cat,_,__,___,qty,rate,amount,line,free),n in required.items():
            by_line[line]+=amount*n; by_category[cat]+=amount*n
        insist(all(by_line[k]==v["cash_cents"] for k,v in self.metrics["per_line"].items()),"line cash")
        insist(by_category==Counter(self.metrics["cost_by_category"]),"category cash")
        self.summary.update(cash_cents=total,ledger_rows=len(self.costs))

    def operations(self):
        s=self.s; spans=defaultdict(list)
        limits={"crew":s["crews"],"fork":s["forklifts"],"yard":s["yard_slots"],"purchase":s["booking_slots"],"node":s["node_servers"]}
        for e in self.e["RESOURCE_RESERVED"]+self.e["PROCUREMENT_RELEASE"]:
            r=e["resource"]; a=e["start"]; z=e["end"]; rid=e.get("object_id",e.get("trip_id"))
            insist(z>=a,"negative reservation",rid,r)
            kind=r.split(":")[0]
            if kind in limits:
                insist(1<=int(r.rsplit(":",1)[1])<=limits[kind],"resource outside configured pool",rid,r)
            spans[r].append((a,z,rid))
        for r,intervals in spans.items():
            ordered=sorted(t for t in intervals if t[1]>t[0])
            for a,b in zip(ordered,ordered[1:]):
                insist(a[1]<=b[0],"shared resource overlap",r,a,b)
        ready={e["hu_id"]:e["at"] for e in self.e["READY"]}
        staged={e["hu_id"]:e["at"] for e in self.e["STAGE_IN"]}
        finish={e["hu_id"]:e["at"] for e in self.e["HU_EXCEPTION"]}
        start_success={}
        stage_end=finish.copy()
        env=self.world.get("environment",{})
        for p in self.plans:
            t=p["trip_id"]; line=self.lines[p["line"]]; v=self.v[p["vehicle_id"]]
            at=p["book"]+v.get("lead_min",s["lead_min"])+env.get("vehicle_delay_by_line",{}).get(line["id"],env.get("vehicle_delay_min",0))
            insist(at==p["arrived"],"vehicle arrival must depend on new booking",t)
            if "load_start" in p:
                st,en=p["load_start"],p["load_end"]
                insist(at<=st and window_allows(st,en,[s["shift_open"],s["shift_close"]]),"origin shift",t)
                planned_duration=s.get("load_base_min",4)+len(p["placements"])*s.get("load_min_per_hu",2)+sum(x["z"]>0 for x in p["placements"])*s.get("stack_extra_min",1)
                insist(en-st==planned_duration,"operation handling minutes",t)
                names={r for r,a,z in p["resource_spans"] if (a,z)==(st,en)}
                insist("dock:"+line["dock"] in names and any(r.startswith("crew:") for r in names) and any(r.startswith("fork:") for r in names),"load resource tuple",t)
                for r in names:
                    insist((st,en,t) in spans[r],"reservation not backed by resource events",r,t)
                if "depart" in p:
                    weight=max(self.h[h]["kg"] for h in p["hu_ids"])
                    if "standard_forklift_max_kg" in s and weight>s["standard_forklift_max_kg"]:
                        insist(any("fork:"+str(i+1) in names for i in range(s["heavy_forklifts"])) and weight<=s["forklift_max_kg"],"heavy forklift rating",t)
                    insist(weight<=s.get("node_lift_max_kg",math.inf),"node lift rating",t)
                    for h in p["hu_ids"]:
                        start_success[h]=st; stage_end[h]=p["depart"]
            previous=-1; leave=p.get("depart")
            for stop in p["stops_actual"]:
                node=stop["node"]; visit=line["nodes"].index(node); arrive=leave
                for leg in range(previous+1,visit+1):
                    arrive+=line["travel"][leg]+env.get("traffic_delay_by_hour",{}).get(str((arrive%1440)//60),0)
                insist(arrive==stop["arrive"] and arrive<=stop["start"] and window_allows(stop["start"],stop["end"],line["node_windows"][node]),"route, queue or node window",t,node)
                insist((stop["start"],stop["end"],t) in spans[stop["resource"]],"unbacked node service",t,node)
                raised=sum(x["z"]>0 for x in p["actual_placements"] if self.h[x["id"]]["node"]==node)
                duration=s.get("unload_base_min",3)+len(stop["hu_ids"])*s.get("unload_min_per_hu",2)+raised*s.get("stack_extra_min",1)
                insist(stop["end"]-stop["start"]==duration,"node operation minutes",t,node)
                previous,leave=visit,stop["end"]
        changes=Counter()
        for h,at in staged.items():
            insist(self.h[h]["arrival"]<=at<=stage_end[h],"staging clock",h)
            changes[at]+=1; changes[stage_end[h]]-=1
        used=peak=0
        for at,change in sorted(changes.items()):
            used+=change; peak=max(used,peak)
        insist(used==0 and peak<=s["staging_slots"],"staging capacity",peak)
        # Instantaneous zero-width occupancy may occur and is permissible. The integral is exact.
        total_stage=sum(stage_end[h]-at for h,at in staged.items())
        insist(total_stage==self.metrics["stage_slot_min"],"staging exposure",total_stage)
        for h,t in ready.items():
            insist(t==staged[h]+max(0,self.h[h]["ready"]-self.h[h]["arrival"]),"ready before physical processing",h)
            if h in self.known:
                insist(self.known[h]==max(t,self.h[h]["known"]),"availability disclosure time",h)
        waits=[start_success.get(h,finish.get(h,self.metrics["clock_end"]))-t for h,t in ready.items()]
        self.summary.update(ready_to_load_max=max(waits,default=0),ready_to_load_sum=sum(waits),peak_staging=peak)
        insist((self.metrics["max_wait_min"],self.metrics["ready_wait_hu_min"])==(max(waits,default=0),sum(waits)),"registered ready-to-load service endpoints",self.summary["ready_to_load_max"],self.summary["ready_to_load_sum"])

    def calls(self):
        c=self.manifest["config"]; calls=repairs=hits=0; chosen=0
        for d in self.decisions:
            visible=set(d["visible_hus"]); t=d["at"]
            insist(all(self.known[h]<=t and self.h[h]["arrival"]<=t for h in visible),"future HU in decision",t)
            diag=d.get("diagnostics",{}); proposals=diag.get("proposals",[]); n=diag.get("pack_calls",0)
            calls+=n; hits+=diag.get("cache_hits",0)
            insist(n<=c.get("call_cap",12) and len(proposals)<=c.get("call_cap",12),"line decision call budget",t,n)
            seen=set()
            for p in proposals:
                k=(p["vehicle"],tuple(sorted(p["hu_ids"])))
                insist(k not in seen and set(p["hu_ids"])<=visible,"repeated or future proposal",k); seen.add(k)
            f=diag.get("feedback",[])
            insist(len(f)<=c.get("feedback_cap",2) and (not f or self.manifest["algorithm_version"]=="J"),"feedback access")
            for pair in f:
                new=pair["new_proposal"]
                insist(new in proposals and (set(new["hu_ids"])!=set(pair["old_hus"]) or new["vehicle"]!=pair["old_vehicle"]),"feedback did not change external action")
                if d["action"]=="RELEASE" and d["vehicle_id"]==new["vehicle"] and set(d["hu_ids"])==set(new["hu_ids"]):
                    chosen+=1
            repairs+=len(f)
        insist(calls==self.metrics["packing_calls"] and repairs==self.metrics["feedback_calls"] and hits==self.metrics["cache_hits"] and calls<=c.get("trajectory_cap",40000),"trajectory call accounting")
        cycles=read_rows(self.path/"cycles.jsonl.gz")
        clocks=rows_by(cycles,"at")
        line_ms=Counter()
        for d in self.decisions:
            line_ms[d["at"]]+=d["ms"]
        insist(set(line_ms)<=set(clocks) and all(elapsed<=clocks[t]["ms"]+1e-4 for t,elapsed in line_ms.items()),
               "station cycle omits measured line work")
        sorted_ms=sorted(c["ms"] for c in cycles)
        percentiles=[sorted_ms[max(0,math.ceil(len(sorted_ms)*p)-1)] if sorted_ms else 0 for p in (.5,.95,1)]
        for key,v in zip(("cycle_ms_p50","cycle_ms_p95","cycle_ms_max"),percentiles):
            insist(same(self.metrics[key],v),"elapsed station cycle percentile",key,v)
        self.summary.update(packing_calls=calls,feedback_trials=repairs,selected_repaired_manifest=chosen,
                            station_p95_ms=percentiles[1],station_max_ms=percentiles[-1],
                            reported_process_peak_rss=self.metrics["peak_rss_bytes"])

    def check(self):
        errors={}
        for name in ("quantities","geometry","finance","operations","calls"):
            try:
                getattr(self,name)()
            except (ValueError,IndexError,KeyError,AssertionError,TypeError) as err:
                errors[name]=str(err)
        return {"case":self.path.name,"source":self.manifest["source_digest"],"input":self.manifest["data_hash"],
                "status":"FAIL" if errors else "PASS","errors":errors,"recomputed":self.summary}


def paired_primary(records, strongest):
    """Recompute the single preregistered two-stratum estimand from independently rebuilt cents."""
    import statistics
    from scipy.stats import t as student_t
    groups=defaultdict(dict)
    for r in records:
        if r.get("status")!="PASS" or not r["case"].startswith("final-four-"):
            continue
        w=r["scenario"]
        groups[(w["family"],w["seed"])][r["method"]]=r["recomputed"]
    differences=defaultdict(list); gates=[]; perf_gates=[]; cash11=[]; interactions=[]
    for (family,seed),g in sorted(groups.items()):
        c=g[strongest]; j=g["J"]
        if not c["cash_cents"]:
            raise Mismatch("Zero comparator cash requires an absolute-difference analysis")
        differences[family].append((c["cash_cents"]-j["cash_cents"])/c["cash_cents"])
        cash11.append(g["P1D1"]["cash_cents"]-j["cash_cents"])
        interactions.append(g["P1D1"]["cash_cents"]-g["P1D0"]["cash_cents"]-g["P0D1"]["cash_cents"]+g["P0D0"]["cash_cents"])
        if (j["completed_orders"]!=j["orders"] or c["completed_orders"]!=c["orders"] or
                j["on_time_orders"]<c["on_time_orders"] or j["ready_to_load_max"]>c["ready_to_load_max"]+60):
            gates.append([family,seed])
        if any(m["station_p95_ms"]>2000 or m["station_max_ms"]>5000 or m["reported_process_peak_rss"]>512*1024**2 for m in (j,c)):
            perf_gates.append([family,seed])
    if len(differences)!=2 or any(len(x)<2 for x in differences.values()):
        return {"status":"insufficient complete independent trajectory pairs","counts":{k:len(v) for k,v in differences.items()}}
    parts=[statistics.variance(x)/(4*len(x)) for x in differences.values()]
    variance=sum(parts)
    mean=sum(statistics.mean(x) for x in differences.values())/2
    df_denom=sum(part**2/(len(x)-1) for part,x in zip(parts,differences.values()))
    deg=variance**2/df_denom if df_denom else None
    half=float(student_t.ppf(.975,deg)*math.sqrt(variance)) if deg else 0
    return {"comparator":strongest,"n_by_family":{k:len(v) for k,v in differences.items()},
            "mean_relative_saving":mean,"ci95":[mean-half,mean+half],"halfwidth":half,"df":deg,
            "service_gate_failures":gates,"response_gate_failures":perf_gates,"mean_feedback_cash_cents_vs_C11":statistics.mean(cash11),
            "mean_four_cell_cash_interaction_cents":statistics.mean(interactions),
            "financial_value_gate_2pct":mean-half>=.02,"precision_1pp":half<=.01}


def verified_snapshot(batch, expected):
    folder=batch/"source"/expected
    inventory=get_json(folder/"files.json")
    canonical=json.dumps(inventory,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")
    insist(hashlib.sha256(canonical).hexdigest()==expected,"snapshot inventory digest")
    for name,digest in inventory.items():
        file=(folder/name).resolve()
        insist(file.is_relative_to(folder.resolve()) and hashlib.sha256(file.read_bytes()).hexdigest()==digest,
               "actual saved source bytes",name)
    return len(inventory)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("batch",type=Path)
    p.add_argument("--glob",action="append",default=[])
    p.add_argument("--frozen",action="store_true")
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args(); start=time.perf_counter(); cases=[]
    if a.frozen:
        frozen=get_json(a.batch/"freeze.json")
        source_files=verified_snapshot(a.batch,frozen["source"])
        cases=[a.batch/"raw"/name for name in sorted(frozen["cases"])]
    else:
        patterns=a.glob or ["pilot-*"]
        for pattern in patterns:
            insist("final" not in pattern and pattern!="*","holdout requires --frozen")
            cases.extend((a.batch/"raw").glob(pattern))
    cases=sorted(set(cases)); insist(cases,"no matching cases")
    results=[]; paired=defaultdict(dict); caps={}; field_inputs={}
    for case in cases:
        try:
            obj=Case(case); record=obj.check(); meta=obj.manifest; spec=meta["scenario"]
            coord=tuple(spec.get(k) for k in ("period","scale","family","seed","split_mode","quality"))
            if a.frozen:
                insist(record["source"]==frozen["source"],"frozen source mismatch",case.name)
                insist(meta["config_hash"]==frozen["cases"][case.name],"frozen spec mismatch",case.name)
                specification=get_json(a.batch/"specs"/(case.name+".json"))
                spec_digest=hashlib.sha256(json.dumps(specification,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")).hexdigest()
                insist(meta["config_hash"]==spec_digest and spec==specification["world"] and
                       meta["algorithm_version"]==specification["method"] and meta["config"]==specification["config"],
                       "actual case spec or recorded method differs from freeze",case.name)
            # In final comparisons a trajectory has exactly one optional trace per method at fixed external inputs.
            method=meta["algorithm_version"]; group=paired[coord]
            record.update(method=method, scenario=spec)
            if case.name.startswith("final-field-") or case.name.startswith("special-"):
                physical=obj.physical_identity()
                key=coord[:5]
                if key in field_inputs:
                    insist(field_inputs[key]==physical,"field regime changed the hidden world",key)
                field_inputs[key]=physical
                record["physical_world"]=physical
            if a.frozen and group:
                insist(next(iter(group.values()))==record["input"],"paired input mismatch",coord)
            group[method]=record["input"]
            if a.frozen and method in ("P1D1","J"):
                conf=meta["config"]
                limits=tuple(conf.get(k,v) for k,v in (("call_cap",12),("trajectory_cap",40000),("line_budget_s",.4)))
                env=meta["environment"]
                hardware=(env["threads"],tuple(env.get("affinity") or ()),env["platform"],env["executable"],env["python"])
                insist(hardware[0]==1 and len(hardware[1])==1,"single-worker allocation missing",case.name,hardware[:2])
                treatment=(limits,hardware)
                if coord in caps:
                    insist(caps[coord]==treatment,"unmatched J/P1D1 computation allowance or hardware")
                caps[coord]=treatment
            results.append(record)
        except Exception as err:
            results.append({"case":case.name,"status":"FAIL","errors":{"artifact":repr(err)}})
    if a.frozen:
        for coord,group in paired.items():
            if coord[1]=="four" and coord[4:]==("mixed","accurate") and coord[3]<1000000:
                insist(set(group)=={"P0D0","P1D0","P0D1","P1D1","J"},"incomplete retained factorial",coord,list(group))
    counts=Counter(r["status"] for r in results)
    output={"status":"FAIL" if counts["FAIL"] else "PASS","totals":counts,"seconds":time.perf_counter()-start,
            "xfail":[],"records":results,"frozen":a.frozen}
    output["auditor_sha256"]=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if a.frozen:
        output["snapshot_files_verified"]=source_files
    if a.frozen and not counts["FAIL"]:
        output["primary_claim_recount"]=paired_primary(results,frozen["strongest"])
    a.out.parent.mkdir(exist_ok=True,parents=True)
    with a.out.open("x",encoding="utf-8") as out:
        json.dump(output,out,ensure_ascii=False,indent=2)
    print(output["status"],dict(counts),"seconds",round(output["seconds"],3))
    for item in (r for r in results if r["status"]!="PASS"):
        print(item["case"],item["errors"])
    return int(bool(counts["FAIL"]))


if __name__=="__main__":
    sys.exit(main())

