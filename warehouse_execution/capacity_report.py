"""Audit and export the P1-D journal without changing the execution state."""

from collections import Counter, defaultdict
from math import fsum, prod

from .admission import require
from .engine import canonical, checksum

STATES = {"STORED", "FAST_STAGED"}


def capacity_audit(engine, state, events):
    view, now = state["view"], state["now"]
    on_hand = view["pieces"]
    by_kind = defaultdict(dict)
    intervals, live = [], {}
    observed, physical = {}, {}
    commit_context = {}
    peaks = Counter()
    storage_seconds = 0
    last, stored, onsite, waiting, manual = engine.inputs["start"], 0, 0, 0, 0
    for event in events:
        at, kind, pid, data = event["at"],event["kind"],event["piece_id"],event["data"]
        storage_seconds+=stored*(at-last)
        last=at
        if kind=="ARRIVAL_RECORDED":
            require(pid not in observed and at==engine.pieces[pid]["arrival"] and
                    all(data[k]==engine.pieces[pid][k] for k in ("source_event_id","source_input_id","source_at")),
                    "AUDIT_ARRIVAL_LINEAGE")
            observed[pid]=at
            if data["manual"]:
                manual+=1
            else:
                waiting+=1
        if kind=="RECEIVED":
            require(pid not in physical and pid in observed, "AUDIT_DUPLICATE_RECEIVING")
            onsite+=1
            waiting-=1
            physical[pid]="RECEIVING"
        if "to_state" in data:
            old,new=physical[pid],data["to_state"]
            require(old==data["from_state"], "AUDIT_PHYSICAL_ORDER")
            physical[pid]=new
            stored+=int(new in STATES)-int(old in STATES)
            onsite-=int(new=="DEPARTED")
        if kind=="RESOURCE_ACQUIRED":
            key=data["resource_id"]
            require(key not in live,"AUDIT_RESOURCE_OVERLAP")
            live[key]=(data["owner"],at,event["sequence"])
        if kind=="RESOURCE_RELEASED":
            key=data["resource_id"]
            owner,start,seq=live.pop(key)
            require(owner==data["owner"] and start<=at,"AUDIT_RESOURCE_OWNER")
            intervals.append({"resource":key,"owner":owner,"start_at":start,"end_at":at,
                              "start_sequence":seq,"end_sequence":event["sequence"]})
        if kind=="TRIP_COMMITTED":
            chosen=data["orders"]
            orders=[engine.orders[oid] for oid in chosen]
            lane=orders[0]["lane"]
            destination=orders[0]["destination_id"]
            require(all(o["lane"]==lane and o["destination_id"]==destination for o in orders),
                    "AUDIT_TRIP_SCOPE")
            ready=[oid for oid in engine.order_sequence if not engine.orders[oid]["manual"] and
                   engine.orders[oid]["lane"]==lane and engine.orders[oid]["destination_id"]==destination and
                   engine.orders[oid]["ready"]<=at<engine.orders[oid]["cutoff"] and
                   all(physical.get(p) in STATES for p in engine.orders[oid]["pieces"])]
            require(set(chosen)<=set(ready),"AUDIT_TRIP_UNREADY")
            commit_context[data["vehicle_id"]]={"at":at,"orders":chosen,"ready_same_lane_destination":ready}
        if kind in {"RECEIVED","CARGO_PLACED","PIECE_DEPARTED","VEHICLE_DEPARTED","VEHICLE_ARRIVED","TASK_STARTED"}:
            key=pid or data.get("vehicle_id")
            if kind=="TASK_STARTED":
                key=event["task_id"]
            require(key not in by_kind[kind],"AUDIT_DUPLICATE_BUSINESS_EFFECT")
            by_kind[kind][key]=at
        for key,count in (("onsite",onsite),("storage",stored),("external_pending",waiting),("external_manual",manual)):
            peaks[key]=max(peaks[key],count)
    storage_seconds+=stored*(now-last)
    require(set(observed)==set(on_hand) and all(physical.get(pid)==row["physical"] for pid,row in on_hand.items()),
            "AUDIT_VIEW_MISMATCH")
    require({key:item[0] for key,item in live.items()}==view["leases"],"AUDIT_UNBALANCED_RESOURCES")
    complete=state["status"]=="COMPLETE"
    if complete:
        require(len(observed)==8046 and len(by_kind["VEHICLE_ARRIVED"])==18 and now==engine.end, "INCOMPLETE_SHIFT_INPUT")
    active_fleet={vid for vid in engine.vehicles if vid not in view.get("trips",{})}
    backlog=[]
    ontime=0
    for oid,o in engine.orders.items():
        states=Counter((on_hand[pid]["physical"] or on_hand[pid]["external"]) if pid in on_hand else "NOT_OBSERVED"
                       for pid in o["pieces"])
        if states["DEPARTED"]:
            require(states["DEPARTED"]==len(o["pieces"]),"AUDIT_PARTIAL_ORDER_DEPARTURE")
            ship={on_hand[pid]["vehicle_id"] for pid in o["pieces"]}
            require(len(ship)==1,"AUDIT_SPLIT_ORDER")
            vid=next(iter(ship))
            require(oid in view["trips"][vid]["orders"],"AUDIT_UNCOMMITTED_ORDER")
            departure=by_kind["VEHICLE_DEPARTED"][vid]
            require(departure<=o["cutoff"],"AUDIT_LATE_DEPARTURE")
            ontime+=1
            reason="DEPARTED"
        elif o["manual"]:
            reason="MANUAL_HANDLING_REQUIRED"
        elif not complete:
            reason="CHECKPOINT_NOT_YET_CLOSED"
        elif oid in engine.staging_blockers:
            reason="NO_LANE_VEHICLE" if engine.staging_blockers[oid]==["NO_LANE_VEHICLE"] else "NO_ADMITTED_VEHICLE_GEOMETRY"
        elif not set(engine.vehicle_fits[oid]) & active_fleet:
            reason="NO_UNUSED_COMPATIBLE_VEHICLE"
        elif oid in state["reviews"]:
            reason="STAGED_NO_FEASIBLE_DEPARTURE"
        elif states["STORED"]+states["FAST_STAGED"]==len(o["pieces"]):
            reason="STAGED_AWAITING_DISPATCH"
        elif len(view["leases"])>=len(engine.slots):
            reason="STORAGE_AT_CAPACITY_AT_CLOSE"
        else:
            reason="RECEIVING_NOT_COMPLETED_BY_CLOSE"
        backlog.append({"order_id":oid,"lane":o["lane"],"destination_id":o["destination_id"],"cutoff_at":o["cutoff"],
                        "reason":reason,"physical_counts":dict(states),"compatible_vehicle_ids":engine.vehicle_fits.get(oid,[]),
                        "geometry_blockers":engine.staging_blockers.get(oid,[]),"fixed_rule_reviews":state["reviews"].get(oid),
                        "cause_class":"BUSINESS_OR_MODEL" if complete and reason!="DEPARTED" else reason})
    fleet=[]
    profile=engine.inputs["fee_profile"]
    for vid,v in sorted(engine.vehicles.items()):
        trip=view.get("trips",{}).get(vid)
        departed=by_kind["VEHICLE_DEPARTED"].get(vid)
        pids=trip["piece_ids"] if trip and departed is not None else []
        handling=by_kind["TASK_STARTED"].get("LOAD:"+trip["piece_ids"][0]) if trip else None
        if pids:
            require(departed<=v["cutoff"] and all(by_kind["CARGO_PLACED"].get(p,departed+1)<=departed and
                    on_hand[p]["vehicle_id"]==vid and by_kind["PIECE_DEPARTED"][p]==departed for p in pids),
                    "AUDIT_VEHICLE_CLOSURE")
            length,width,height=v["inner_m"]
            front=length
            for pid in pids:
                x,y,z=trip["placements"][pid]
                l,w,h=engine.pieces[pid]["size_m"]
                require(min(x,y,z)>=0 and x+l<=front+1e-8 and y+w<=width+1e-8 and z+h<=height+1e-8,
                        "AUDIT_LOAD_GEOMETRY")
                front=x-engine.gap
        weight=fsum(engine.pieces[p]["kg"] for p in pids)
        volume=fsum(prod(engine.pieces[p]["size_m"]) for p in pids)
        require(weight<=v["max_weight_kg"]+1e-8 and volume<=v["effective_volume_m3"]+1e-8, "AUDIT_VEHICLE_CAPACITY")
        wait=handling-v["arrival"] if handling is not None else None
        billed=max(0,wait-profile["free_wait_seconds"]) if wait is not None else None
        fee=(billed*profile["wait_rate_cents_per_hour"]+1800)//3600 if billed is not None else None
        fleet.append({"vehicle_id":vid,"model":v["model"],"lane":v["lane"],"actual_arrival_at":by_kind["VEHICLE_ARRIVED"].get(vid),
                      "vehicle_cutoff":v["cutoff"],"trip_status":view["vehicles"].get(vid,{}).get("status","NOT_OBSERVED"),
                      "max_weight_kg":v["max_weight_kg"],"effective_volume_m3":v["effective_volume_m3"],
                      "geometry_volume_m3":v["geometry_volume_m3"],"inner_m":v["inner_m"],
                      "weight_kg":weight,"volume_m3":volume,"pieces":len(pids),"orders":len(trip["orders"]) if pids else 0,
                      "departed_at":departed,"handling_at":handling,"wait_seconds":wait,"billed_seconds":billed,
                      "wait_fee_cents":fee,"contract_quote_cents":v["quote_cents"],
                      "committed_quote_cents":v["quote_cents"] if trip else None,
                      "planned_dock":trip["dock"] if trip else None,"commit_context":commit_context.get(vid)})
    counts=Counter(row["physical"] or row["external"] for row in on_hand.values())
    departed_ids=by_kind["PIECE_DEPARTED"]
    require(sum(counts.values())==len(observed) and sum(v["pieces"] for v in fleet)==len(departed_ids),
            "AUDIT_SUMMARY_CONSERVATION")
    real_seconds=now-engine.inputs["start"]
    mean_slots=storage_seconds/real_seconds if real_seconds else 0
    busy=Counter()
    for row in intervals:
        if row["resource"] in {"FL-01","FL-02","FL-03"}:
            busy[row["resource"]]+=row["end_at"]-row["start_at"]
    distance=defaultdict(lambda:Counter())
    for tid,task in view["tasks"].items():
        if task["status"]!="COMPLETED":
            continue
        route=task["route"]
        device=task["device"]
        if task["operation"]=="PUTAWAY":
            m=engine.paths["receiving"]["path_distance_m"]+engine.paths["bays"][route[1]]["path_distance_m"]
        elif task["operation"]=="FEED":
            m=engine.paths["b2"]["path_distance_m"]+engine.paths["bays"][route[0]]["path_distance_m"]
        else:
            dock=int(route[2].split(":")[0].split("-")[1])
            loader=engine.routes["loaders"][dock]
            m=loader["pickup_path_m"]+loader["handoff_path_m"]
        distance[device]["empty_m"]+=m
        distance[device]["carried_m"]+=m
    summary={"stage":"P1-D","status":"COMPLETE" if complete else "TIMEOUT_CHECKPOINT","logical_at":now,
             "planned_pieces":len(engine.pieces),"arrivals":len(observed),"confirmed_receipts":len(physical),
             "planned_orders":len(engine.orders),"orders_on_time":ontime,"orders_pending":len(backlog)-ontime,
             "on_time_order_ratio":ontime/len(engine.orders),"departed_pieces":len(departed_ids),
             "shipped_weight_kg":round(fsum(f["weight_kg"] for f in fleet),6),
             "shipped_volume_m3":round(fsum(f["volume_m3"] for f in fleet),6),
             "fleet_weight_denominator_kg":fsum(f["max_weight_kg"] for f in fleet),
             "fleet_effective_volume_denominator_m3":fsum(f["effective_volume_m3"] for f in fleet),
             "fleet_geometry_volume_denominator_m3":fsum(f["geometry_volume_m3"] for f in fleet),
             "departed_vehicles":len(by_kind["VEHICLE_DEPARTED"]),"arrived_vehicles":len(by_kind["VEHICLE_ARRIVED"]),
             "piece_states":dict(counts),"order_reasons":dict(Counter(o["reason"] for o in backlog)),
             "peaks":dict(peaks),"stock_average_slots":round(mean_slots,6),
             "storage_exits":sum(e["kind"] in {"OUTBOUND_PICKED","FAST_PICKED"} for e in events),
             "device_busy_seconds":{k:busy[k] for k in ("FL-01","FL-02","FL-03")},
             "device_busy_by_operation_seconds":dict(Counter()),
             "trip_order_counts":dict(Counter(f["orders"] for f in fleet if f["departed_at"] is not None)),
             "ready_same_group_at_commit_counts":dict(Counter(len(c["ready_same_lane_destination"]) for c in commit_context.values())),
             "last_actual_departure_at":max(by_kind["VEHICLE_DEPARTED"].values(),default=None),
             "device_path_m":{k:{a:round(v,3) for a,v in d.items()} for k,d in distance.items()},
             "fleet_weight_utilization":fsum(f["weight_kg"] for f in fleet)/fsum(f["max_weight_kg"] for f in fleet),
             "fleet_effective_volume_utilization":fsum(f["volume_m3"] for f in fleet)/fsum(f["effective_volume_m3"] for f in fleet),
             "fleet_geometry_volume_utilization":fsum(f["volume_m3"] for f in fleet)/fsum(f["geometry_volume_m3"] for f in fleet),
             "fleet_used_ratio":len(by_kind["VEHICLE_DEPARTED"])/len(fleet),
             "wait_fee_known_cents":sum(f["wait_fee_cents"] or 0 for f in fleet),
             "committed_quote_cents":sum(f["committed_quote_cents"] or 0 for f in fleet),
             "missing_resource_rates":["device_work","slot_occupancy"],
             "event_count":len(events),"event_sha256":checksum(events),"state_sha256":checksum(view),
             "resource_conflicts":0,"inventory_difference":0,
             "last_checkpoint":{"step":state["step"],"arrival_cursor":state["cursor"],"logical_at":now,
                                "queued_task_batches":len(state["queue"])},
             "departed_mean_since_external_arrival_seconds":round(fsum(at-observed[p] for p,at in departed_ids.items())/len(departed_ids),3) if departed_ids else None,
             "pending_mean_since_external_arrival_seconds":round(fsum(now-at for p,at in observed.items() if p not in departed_ids)/(len(observed)-len(departed_ids)),3) if len(observed)>len(departed_ids) else None}
    for task in view["tasks"].values():
        if task["status"]=="COMPLETED":
            key=task["device"]+"/"+task["operation"]
            summary["device_busy_by_operation_seconds"][key]=summary["device_busy_by_operation_seconds"].get(key,0)+task["completed_at"]-task["at"]
    summary["storage_turns_per_average_slot"]=round(summary["storage_exits"]/mean_slots,6) if mean_slots else None
    pieces=[{**p,"physical":on_hand.get(pid,{}).get("physical"),
             "external":on_hand.get(pid,{}).get("external","NOT_OBSERVED"),
             "position":on_hand.get(pid,{}).get("position"),"vehicle_id":on_hand.get(pid,{}).get("vehicle_id"),
             "received_at":by_kind["RECEIVED"].get(pid),"departed_at":departed_ids.get(pid)}
            for pid,p in sorted(engine.pieces.items())]
    return summary,backlog,fleet,pieces,{"completed":intervals,"open":live}


def write_lines(path, rows):
    with path.open("w",encoding="utf-8",newline="\n") as f:
        for row in rows:
            f.write(canonical(row)+"\n")

