"""P1-D deterministic fixed rules on the admitted P1 warehouse resources."""

from collections import defaultdict
from heapq import heappop, heappush
from math import ceil, fsum, prod
from time import perf_counter

from .admission import require
from .dual import lease, movement, record
from .dual_admission import CORRIDOR, HUB
from .engine import apply, checksum, conservation, initial_view

STORAGE = {"STORED", "FAST_STAGED"}


def pack_floor(pids, pieces, vehicle, carrier_depth, gap):
    """The already admitted, fixed-orientation rear-door center row."""
    length, width, height = vehicle["inner_m"]
    if fsum(pieces[pid]["kg"] for pid in pids) > vehicle["max_weight_kg"] + 1e-9:
        return "VEHICLE_WEIGHT", {}
    if fsum(prod(pieces[pid]["size_m"]) for pid in pids) > vehicle["effective_volume_m3"] + 1e-9:
        return "VEHICLE_VOLUME", {}
    front = length
    placements = {}
    for pid in pids:
        l, w, h = pieces[pid]["size_m"]
        if l > carrier_depth or w + .20 > min(2.40,width) or h + .15 > min(2.40,height):
            return "DOCK_TRANSFER_ENVELOPE", {}
        x = round(front - l, 9)
        if x < gap:
            return "CENTER_ROW_LENGTH", {}
        placements[pid] = [x, round((width-w)/2,9), 0]
        front = x - gap
    return None, placements


class CapacityEngine:
    stage = "P1-D"

    def __init__(self, inputs, design, slots, paths, routes, deadline):
        self.inputs, self.pieces, self.orders, self.vehicles = inputs,inputs["pieces"],inputs["orders"],inputs["vehicles"]
        self.eq = inputs["equipment_fixture"]["equipment"]
        self.design,self.slots,self.paths,self.routes=design,slots,paths,routes
        self.policy=inputs["policy"]
        self.deadline=deadline
        self.end=inputs["end"]
        self.external=sorted([(p["arrival"],"PIECE",pid) for pid,p in self.pieces.items()] +
                             [(v["arrival"],"VEHICLE",vid) for vid,v in self.vehicles.items()])
        self.by_lane=defaultdict(list)
        for vid,v in self.vehicles.items():
            self.by_lane[v["lane"]].append(vid)
        self.order_sequence=sorted(self.orders,key=lambda oid:(self.orders[oid]["cutoff"],self.orders[oid]["ready"],oid))
        self.gap=self.policy["minimum_piece_gap_m"]
        self.carrier=design["layout"]["carrier"]
        self.slot_order=sorted(self.slots,key=lambda sid:(self.slots[sid]["kind"]!="FAST",self.slots[sid]["level"],
                                                       self.paths["bays"][self.slots[sid]["bay"]]["path_distance_m"],sid))
        self.bays={sid:ceil(paths["bays"][s["bay"]]["path_distance_m"]/self.eq["feeder_mps"]) for sid,s in slots.items()}
        self.lifts={sid:ceil(s["lift_required_m"]/self.eq["rack_lift_mps"]) for sid,s in slots.items()}
        self.receiving=ceil(paths["receiving"]["path_distance_m"]/self.eq["feeder_mps"])
        self.b2=ceil(paths["b2"]["path_distance_m"]/self.eq["feeder_mps"])
        self.staging_blockers={}
        self.vehicle_fits={}
        for oid,o in self.orders.items():
            if o["manual"]:
                continue
            options={vid:pack_floor(o["pieces"],self.pieces,self.vehicles[vid],self.carrier["lwh_m"][1],self.gap)[0]
                     for vid in self.by_lane[o["lane"]]}
            self.vehicle_fits[oid]=sorted(vid for vid,r in options.items() if r is None)
            if not self.vehicle_fits[oid]:
                self.staging_blockers[oid]=sorted(set(options.values())) or ["NO_LANE_VEHICLE"]

    def new_state(self):
        return {"now":self.inputs["start"],"step":0,"revision":0,"status":"RUNNING","reason":None,
                "cursor":0,"queue":[],"sequence":0,"view":initial_view(),"inbound":[],"active_trip":None,
                "reviews":{},"review_token":None,"received_at":{},"placed_at":{}}

    def schedule(self,state,at,phase,*events):
        require(state["now"] < at <= self.end,"SCHEDULE_OUT_OF_HORIZON")
        state["sequence"]+=1
        heappush(state["queue"],[at,phase,state["sequence"],list(events)])

    def step(self,state):
        output=[]
        for _ in range(96):
            if state["status"]!="RUNNING" or perf_counter()>=self.deadline:
                break
            self.next_action(state,output)
        conservation(state["view"])
        return output

    def next_action(self,state,output):
        now,view=state["now"],state["view"]
        def emit(phase,events):
            state["revision"]+=1
            for row in events:
                pid=row["piece_id"]
                event={**row,"at":now,"phase":phase,"order_id":self.pieces[pid]["order"] if pid else None}
                apply(view,event)
                output.append(event)
                if row["kind"]=="VEHICLE_DEPARTED":
                    state["active_trip"]=None
                elif row["kind"]=="RECEIVED":
                    state["received_at"][pid]=now
                elif row["kind"] in {"PUTAWAY_PLACED","FAST_PLACED"}:
                    state["placed_at"][pid]=now

        cursor=state["cursor"]
        external_at=self.external[cursor][0] if cursor<len(self.external) else self.end+1
        queue=state["queue"]
        if queue and queue[0][0]==now and (queue[0][1]==0 or external_at!=now):
            _,phase,_,rows=heappop(queue)
            emit(phase,rows)
            return
        if external_at==now:
            arrivals=[]
            while cursor<len(self.external) and self.external[cursor][0]==now:
                _,kind,item=self.external[cursor]
                if kind=="PIECE":
                    p=self.pieces[item]
                    data={key:p[key] for key in ("source_event_id","source_input_id","source_at")}
                    arrivals.append(record("ARRIVAL_RECORDED",{**data,"manual":self.orders[p["order"]]["manual"]},
                                           item,source="INPUT_RECEIPT"))
                else:
                    arrivals.append(record("VEHICLE_ARRIVED",{"vehicle_id":item},source="VEHICLE_FEEDBACK"))
                cursor+=1
            state["cursor"]=cursor
            emit(1,arrivals)
            return
        if now==self.end:
            require(not queue and state["active_trip"] is None and
                    all(resource.startswith("SLOT:") for resource in view["leases"]), "OPEN_OPERATION_AT_CLOSE")
            state.update(status="COMPLETE")
            return
        if not state["active_trip"] and "FL-01" not in view["leases"]:
            if state["inbound"]:
                pid,sid=state["inbound"].pop(0)
                emit(3,self.start_putaway(state,pid,sid))
                return
            plan,reviews=self.review(state)
            if plan:
                emit(3,[*reviews,*self.start_trip(state,plan)])
                return
            staging=self.next_inbound(state)
            if staging:
                state["inbound"]=staging
                pid,sid=state["inbound"].pop(0)
                emit(3,[*reviews,*self.start_putaway(state,pid,sid)])
                return
            if reviews:
                emit(3,reviews)
        state["now"]=min(self.end,external_at,queue[0][0] if queue else self.end)

    def start_task(self,pid,task,device,operation,end,route,**extra):
        return record("TASK_STARTED",{"device":device,"operation":operation,"planned_end":end,"route":route,**extra},pid,task)

    def finish_task(self,pid,task,device,*resources):
        return [record("TASK_COMPLETED",{"device":device},pid,task),
                *(lease("RESOURCE_RELEASED",r,task,task) for r in (*resources,device))]

    def receiving_offsets(self,sid):
        pick=self.eq["unload_seconds"]+self.receiving+self.eq["pick_seconds"]
        drop=pick+self.receiving+self.bays[sid]+self.lifts[sid]+self.eq["handoff_seconds"]
        return pick,drop,drop+self.lifts[sid]+self.bays[sid]

    def slot_compatible(self,pid,sid):
        slot=self.slots[sid]
        l,w,h=self.pieces[pid]["size_m"]
        bw,bd,bh=self.carrier["lwh_m"]
        return (self.pieces[pid]["kg"]+self.carrier["tare_kg"]<=min(slot["max_gross_kg"],self.eq["loader_max_gross_kg"])
                and slot["lift_required_m"]<=self.eq["loader_lift_max_m"]
                and all(a<=b for a,b in zip((max(l,bw)+.08,max(w,bd)+.08,h+bh+.025),slot["clear_lwh_m"])))

    def available(self,view,vid,now):
        v=self.vehicles[vid]
        return v["window"]<=now<v["cutoff"] and view["vehicles"].get(vid,{}).get("status")=="ARRIVED"

    def next_inbound(self,state):
        now,view=state["now"],state["view"]
        free=[sid for sid in self.slot_order if "SLOT:"+sid not in view["leases"]]
        if not free:
            return []
        used={vid for vid,v in view["vehicles"].items() if v["status"]!="ARRIVED"}
        for oid in self.order_sequence:
            o=self.orders[oid]
            if o["manual"] or not o["ready"]<=now<o["cutoff"] or oid in self.staging_blockers:
                continue
            if not any(vid not in used and self.vehicles[vid]["cutoff"]>now for vid in self.vehicle_fits[oid]):
                continue
            pending=[pid for pid in o["pieces"] if view["pieces"][pid]["external"]=="EXTERNAL_PENDING"]
            if not pending or len(pending)>len(free):
                continue
            available=free.copy()
            assignments=[]
            for pid in pending:
                sid=next((sid for sid in available if self.slot_compatible(pid,sid)),None)
                if sid is None:
                    break
                assignments.append((pid,sid))
                available.remove(sid)
            if len(assignments)==len(pending) and now+sum(self.receiving_offsets(sid)[-1] for _,sid in assignments)<=o["cutoff"]:
                return assignments
        return []

    def start_putaway(self,state,pid,sid):
        now=state["now"]
        task=f"PUTAWAY:{pid}"
        pick,drop,end=(now+x for x in self.receiving_offsets(sid))
        fast=self.slots[sid]["kind"]=="FAST"
        self.schedule(state,pick,0,movement("PUTAWAY_PICKED",pid,task,"RECEIVING","RECEIVING","MOVING","FL-01"),
                      lease("RESOURCE_RELEASED","RECEIVING",pid,task))
        self.schedule(state,drop,1,movement("FAST_PLACED" if fast else "PUTAWAY_PLACED",pid,task,
                                           "MOVING","FL-01","FAST_STAGED" if fast else "STORED",sid))
        self.schedule(state,end,0,*self.finish_task(pid,task,"FL-01",CORRIDOR,HUB))
        return [lease("RESOURCE_ACQUIRED",r,task,task) for r in ("FL-01",CORRIDOR,HUB)]+[
            lease("RESOURCE_ACQUIRED","RECEIVING",pid,task),lease("RESOURCE_ACQUIRED","SLOT:"+sid,pid,task),
            record("HANDOFF_WAITING",{},pid,task),record("RECEIVED",{},pid,task),
            self.start_task(pid,task,"FL-01","PUTAWAY",end,["receiving",self.slots[sid]["bay"]])]

    def proposal(self,state,orders,vid,dock):
        now,view=state["now"],state["view"]
        vehicle=self.vehicles[vid]
        pids=[pid for oid in orders for pid in self.orders[oid]["pieces"]]
        reason,placements=pack_floor(pids,self.pieces,vehicle,self.carrier["lwh_m"][1],self.gap)
        if reason:
            return reason,None
        route=self.routes["loaders"][dock]
        transit=ceil((route["pickup_path_m"]+route["handoff_path_m"])/self.eq["loader_mps"])
        cursor=now
        legs={}
        for pid in pids:
            sid=view["pieces"][pid]["position"]
            pick=cursor+self.bays[sid]+self.lifts[sid]+self.eq["pick_seconds"]
            drop=pick+self.lifts[sid]+self.bays[sid]+self.b2+self.eq["handoff_seconds"]
            loading=drop+self.b2
            take=loading+transit+self.eq["pick_seconds"]
            handoff=take+transit+self.eq["handoff_seconds"]
            final_center=42.5+placements[pid][0]+self.pieces[pid]["size_m"][0]/2
            distance=final_center-route["handoff_cargo_xz"][0]+abs(route["vehicle_floor_y"]-route["handoff_contact_y"])
            placed=handoff+ceil(distance/self.eq["loader_mps"])+self.eq["place_seconds"]
            legs[pid]={"sid":sid,"feed":cursor,"pick":pick,"drop":drop,"load":loading,"take":take,
                       "handoff":handoff,"placed":placed}
            cursor=placed
        departure=cursor+self.eq["departure_check_seconds"]
        cutoff=min(vehicle["cutoff"],*(self.orders[oid]["cutoff"] for oid in orders))
        if departure>cutoff:
            return "RESOURCE_DEADLINE",None
        return None,{"trip_id":"P1D:"+vid,"vehicle_id":vid,"dock":dock,"orders":orders,"piece_ids":pids,
                     "placements":placements,"legs":legs,"estimated_departure":departure,"cutoff_at":cutoff,
                     "handling_at":legs[pids[0]]["load"],"projection_revision":state["revision"],
                     "quote_cents":vehicle["quote_cents"],"quote_ref":vehicle["quote_ref"]}

    def review(self,state):
        now,view=state["now"],state["view"]
        arrived={lane:[vid for vid in vids if self.available(view,vid,now)] for lane,vids in self.by_lane.items()}
        if not any(arrived.values()):
            return None,[]
        groups=defaultdict(list)
        skips=state["reviews"]
        for oid in self.order_sequence:
            o=self.orders[oid]
            if o["manual"] or not o["ready"]<=now<o["cutoff"] or not arrived[o["lane"]]:
                continue
            if all(view["pieces"].get(pid,{}).get("physical") in STORAGE for pid in o["pieces"]):
                groups[o["lane"],o["destination_id"]].append(oid)
        token=checksum({"vehicles":arrived,"ready":[(list(group),ids) for group,ids in sorted(groups.items())]})
        if state["review_token"]==token:
            return None,[]
        state["review_token"]=token
        winners=[]
        observed=[]
        for (lane,_), queue in sorted(groups.items()):
            priority=[o for o in queue if skips.get(o,{}).get("count",0)>=self.policy["priority_after_skips"]]
            queue=priority+[o for o in queue if o not in priority]
            for index,head in enumerate(queue):
                max_size=min(self.policy["max_order_prefix"],len(queue)-index)
                selected=[]
                failures=[]
                for length in range(max_size,0,-1):
                    prefix=queue[index:index+length]
                    for vid in arrived[lane]:
                        for dock in self.policy["supported_docks"]:
                            reason,plan=self.proposal(state,prefix,vid,dock)
                            if plan:
                                selected.append(plan)
                            else:
                                failures.append({"orders":prefix,"vehicle":vid,"dock":dock,"reason":reason})
                    if selected:
                        break
                if selected:
                    winners.extend(selected)
                    break
                count=skips.get(head,{}).get("count",0)+1
                skips[head]={"count":count,"last_at":now,"reasons":sorted({f["reason"] for f in failures})}
                observed.append(record("CAPACITY_ORDER_REVIEWED",{"order_id":head,"skip_count":count,
                                                                    "candidate_failures":failures},source="FIXED_RULE"))
        if not winners:
            return None,observed
        winner=min(winners,key=lambda plan:(-len(plan["orders"]),plan["cutoff_at"],plan["estimated_departure"],
                                             tuple(plan["orders"]),plan["vehicle_id"],plan["dock"]))
        winner["projection_id"]=checksum(winner)
        return winner,observed

    def start_trip(self,state,plan):
        now=state["now"]
        vid,dock=plan["vehicle_id"],plan["dock"]
        view=state["view"]
        require(plan["projection_revision"]==state["revision"] and self.available(view,vid,now) and
                all(resource.startswith("SLOT:") for resource in view["leases"]) and
                all(view["pieces"][pid]["physical"] in STORAGE and
                    view["leases"].get("SLOT:"+plan["legs"][pid]["sid"])==pid for pid in plan["piece_ids"]),
                "STALE_CAPACITY_PROJECTION")
        route=self.routes["loaders"][dock]
        device,safe=route["device"],route["safe_wait_id"]
        transfer=f"DOCK-{dock}:TRANSFER"
        events=[lease("RESOURCE_ACQUIRED",f"DOCK:{dock}",vid),
                record("TRIP_COMMITTED",plan,source="DISPATCH_COMMIT")]
        state["active_trip"]=vid
        for pid in plan["piece_ids"]:
            leg=plan["legs"][pid]
            sid=leg["sid"]
            fast=self.slots[sid]["kind"]=="FAST"
            feed,load=f"FEED:{pid}",f"LOAD:{pid}"
            feed_start=[*(lease("RESOURCE_ACQUIRED",r,feed,feed) for r in ("FL-01",CORRIDOR,HUB)),
                        lease("RESOURCE_ACQUIRED","B2",pid,feed),
                        record("B2_RESERVED",{"reservation_id":"B2:"+pid,"planned_start":leg["feed"],
                                              "expected_arrival_at":leg["drop"],"planned_end":leg["take"]},pid,feed),
                        self.start_task(pid,feed,"FL-01","FEED",leg["load"],[self.slots[sid]["bay"],"b2"])]
            if leg["feed"]==now:
                events.extend(feed_start)
            else:
                # The prior piece's placement is confirmed before this reservation batch.
                self.schedule(state,leg["feed"],3,*feed_start)
            self.schedule(state,leg["pick"],0,movement("FAST_PICKED" if fast else "OUTBOUND_PICKED",pid,feed,
                          "FAST_STAGED" if fast else "STORED",sid,"MOVING","FL-01"),
                          lease("RESOURCE_RELEASED","SLOT:"+sid,pid,feed),record("B2_IN_TRANSIT",{},pid,feed))
            self.schedule(state,leg["drop"],1,movement("B2_DROPPED",pid,feed,"MOVING","FL-01","IN_B2","B2"),
                          record("B2_OCCUPIED",{},pid,feed))
            self.schedule(state,leg["load"],0,*self.finish_task(pid,feed,"FL-01",CORRIDOR,HUB))
            self.schedule(state,leg["load"],3,*(lease("RESOURCE_ACQUIRED",r,load,load) for r in (device,CORRIDOR,safe)),
                          self.start_task(pid,load,device,"LOAD",leg["placed"],[device+"/empty-approach",device+"/loaded-reverse",transfer]))
            self.schedule(state,leg["take"],0,movement("B2_PICKED",pid,load,"IN_B2","B2","MOVING",device),
                          record("B2_RELEASED",{},pid,load),lease("RESOURCE_RELEASED","B2",pid,load))
            self.schedule(state,leg["handoff"],0,movement("DOCK_TRANSFER_RECEIVED",pid,load,"MOVING",device,"MOVING",transfer),
                          lease("RESOURCE_RELEASED",CORRIDOR,load,load))
            self.schedule(state,leg["placed"],0,movement("CARGO_PLACED",pid,load,"MOVING",transfer,"ON_VEHICLE",vid),
                          *self.finish_task(pid,load,device,safe))
        departure=[movement("PIECE_DEPARTED",pid,"DEPART:"+vid,"ON_VEHICLE",vid,"DEPARTED",vid) for pid in plan["piece_ids"]]
        self.schedule(state,plan["estimated_departure"],0,*departure,
                      record("VEHICLE_DEPARTED",{"vehicle_id":vid,"cutoff_at":plan["cutoff_at"]},source="VEHICLE_FEEDBACK"),
                      lease("RESOURCE_RELEASED",f"DOCK:{dock}",vid))
        return events

