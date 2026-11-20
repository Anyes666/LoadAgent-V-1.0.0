"""Deterministic warehouse event projection for the P1-A1 fixed-rule fixture."""

from hashlib import sha256
import json
from math import ceil

from .admission import require, seconds
from .anomaly_events import apply_exception

PHYSICAL = {"RECEIVING","MOVING","STORED","FAST_STAGED","IN_B2","ON_VEHICLE","DEPARTED","ISOLATED"}
EXTERNAL = {"EXTERNAL_PENDING","EXTERNAL_MANUAL","HANDOFF_WAITING","ACCEPTED"}
CORRIDOR = "CONFLICT:SPINE-B2-DOCK1"
MOVES = {
    "PUTAWAY_PICKED":("RECEIVING","MOVING"),"PUTAWAY_PLACED":("MOVING","STORED"),
    "FAST_PLACED":("MOVING","FAST_STAGED"),"FAST_PICKED":("FAST_STAGED","MOVING"),
    "OUTBOUND_PICKED":("STORED","MOVING"),"B2_DROPPED":("MOVING","IN_B2"),
    "B2_PICKED":("IN_B2","MOVING"),"DOCK_TRANSFER_RECEIVED":("MOVING","MOVING"),
    "CARGO_PLACED":("MOVING","ON_VEHICLE"),"PIECE_DEPARTED":("ON_VEHICLE","DEPARTED"),
}


def canonical(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def checksum(obj):
    return sha256(canonical(obj).encode("utf-8")).hexdigest()


def initial_view():
    return {"pieces":{},"leases":{},"tasks":{},"b2":{},"vehicles":{},"trip":None}


def apply(view,event):
    data=event["data"]
    op=event["kind"]
    pid=event.get("piece_id")
    if op=="ARRIVAL_RECORDED":
        require(pid not in view["pieces"],"DUPLICATE_PIECE_ARRIVAL")
        state="EXTERNAL_MANUAL" if data["manual"] else "EXTERNAL_PENDING"
        if "input_sha256" in data:
            registry=view.setdefault("source_inputs",{})
            key=data["source_event_id"]
            require(key not in registry,"DUPLICATE_SOURCE_ID")
            registry[key]=data["input_sha256"]
        view["pieces"][pid]={"order_id":event["order_id"],"external":state,"physical":None,
                            "position":state,"vehicle_id":None}
    elif op in {"HANDOFF_WAITING","RECEIVED"}:
        row=view["pieces"][pid]
        expected="EXTERNAL_PENDING" if op=="HANDOFF_WAITING" else "HANDOFF_WAITING"
        require(row["external"]==expected and row["physical"] is None,"BAD_EXTERNAL_TRANSITION")
        require(view["leases"].get("RECEIVING")==pid,"HANDOFF_NOT_RESERVED")
        row.update(external="HANDOFF_WAITING" if op=="HANDOFF_WAITING" else "ACCEPTED",
                   physical=None if op=="HANDOFF_WAITING" else "RECEIVING",position="RECEIVING")
    elif op in MOVES:
        row=view["pieces"][pid]
        require((row["physical"],row["position"])==(data["from_state"],data["from_position"]),
                f"STALE_PHYSICAL_STATE:{pid}:{op}")
        require((data["from_state"],data["to_state"])==MOVES[op],"INVALID_PHYSICAL_TRANSITION")
        if op in {"PUTAWAY_PLACED","OUTBOUND_PICKED","FAST_PLACED","FAST_PICKED"}:
            slot=data["to_position"] if op in {"PUTAWAY_PLACED","FAST_PLACED"} else data["from_position"]
            require(view["leases"].get("SLOT:"+slot)==pid,"SLOT_NOT_RESERVED")
        if op in {"B2_DROPPED","B2_PICKED"}:
            require(view["leases"].get("B2")==pid,"B2_NOT_RESERVED")
        if op!="PIECE_DEPARTED":
            require(view["tasks"].get(event["task_id"],{}).get("status")=="RUNNING","TASK_NOT_RUNNING")
        row.update(physical=data["to_state"],position=data["to_position"])
        if op=="CARGO_PLACED":
            destination=data["to_position"]
            trip=view.get("trips",{}).get(destination) or view["trip"]
            require(row["vehicle_id"] is None and trip is not None,"PLACEMENT_UNCOMMITTED")
            require(destination==trip["vehicle_id"] and pid in trip["piece_ids"],"UNCOMMITTED_VEHICLE")
            row["vehicle_id"]=destination
    elif op=="RESOURCE_ACQUIRED":
        key,owner=data["resource_id"],data["owner"]
        require(key not in view["leases"],f"RESOURCE_OVERLAP:{key}")
        view["leases"][key]=owner
    elif op=="RESOURCE_RELEASED":
        key,owner=data["resource_id"],data["owner"]
        require(view["leases"].get(key)==owner,f"WRONG_LEASE_OWNER:{key}")
        if key=="B2":
            require(view["b2"].get(owner,{}).get("status") in {"RELEASED","CANCELLED"},
                    "B2_RELEASE_BEFORE_PHYSICAL_CONFIRMATION")
        if key.startswith("CONFLICT:"):
            delay=view["tasks"].get(owner,{}).get("delay")
            require(delay is None or "ended_at" in delay,"DELAY_ROUTE_RELEASE")
        del view["leases"][key]
    elif op=="TASK_STARTED":
        key=event["task_id"]
        require(key not in view["tasks"],"DUPLICATE_TASK")
        view["tasks"][key]={"piece_id":pid,"at":event["at"],"status":"RUNNING",**data}
    elif op=="TASK_COMPLETED":
        key=event["task_id"]
        require(view["tasks"][key]["status"]=="RUNNING","TASK_NOT_RUNNING")
        view["tasks"][key].update(status="COMPLETED",completed_at=event["at"])
    elif op=="B2_RESERVED":
        old=view["b2"].get(pid)
        require(view["leases"].get("B2")==pid and (old is None or old["status"]=="CANCELLED"),
                "B2_NOT_AVAILABLE")
        if old is not None:
            require(data["reservation_id"]!=old["reservation_id"],"DUPLICATE_B2_RESERVATION_ID")
            view.setdefault("b2_history",{})[old["reservation_id"]]=old
        view["b2"][pid]={"status":"RESERVED","reserved_at":event["at"],
                         "actual_arrival_at":None,"picked_at":None,"released_at":None,**data}
    elif op in {"B2_IN_TRANSIT","B2_OCCUPIED","B2_RELEASED"}:
        record=view["b2"][pid]
        previous,state={
            "B2_IN_TRANSIT":("RESERVED","IN_TRANSIT"),
            "B2_OCCUPIED":("IN_TRANSIT","OCCUPIED"),
            "B2_RELEASED":("OCCUPIED","RELEASED"),
        }[op]
        require(record["status"]==previous and view["leases"].get("B2")==pid,"B2_TRANSITION_INVALID")
        record["status"]=state
        if op=="B2_OCCUPIED":
            record["actual_arrival_at"]=event["at"]
        if op=="B2_RELEASED":
            record.update(picked_at=event["at"],released_at=event["at"])
    elif op=="VEHICLE_ARRIVED":
        require(data["vehicle_id"] not in view["vehicles"],"DUPLICATE_VEHICLE")
        view["vehicles"][data["vehicle_id"]]={"status":"ARRIVED","at":event["at"]}
    elif op=="TRIP_COMMITTED":
        vehicle_id=data["vehicle_id"]
        require(view["vehicles"][vehicle_id]["status"]=="ARRIVED","TRIP_CONFLICT")
        committed={**data,"committed_at":event["at"]}
        if "trip_id" in data:
            require(view["leases"].get(f"DOCK:{data['dock']}")==vehicle_id and
                    all(view["pieces"][item]["physical"] in {"STORED","FAST_STAGED"} for item in data["piece_ids"]),
                    "TRIP_RESOURCES_OR_PIECES_MISSING")
            view.setdefault("trips",{})[vehicle_id]=committed
        else:
            require(view["trip"] is None,"TRIP_CONFLICT")
            view["trip"]=committed
        view["vehicles"][vehicle_id]["status"]="COMMITTED"
    elif op=="B2_REQUESTED":
        requests=view.setdefault("b2_requests",{})
        require(pid not in requests and view["pieces"][pid]["physical"]=="STORED","DUPLICATE_OR_INVALID_B2_REQUEST")
        requests[pid]={**data,"at":event["at"]}
    elif op in {"SAFE_WAIT_STARTED","SAFE_WAIT_UPDATED","SAFE_WAIT_CLEARED"}:
        waits=view.setdefault("waits",{})
        task_id=event["task_id"]
        if op=="SAFE_WAIT_STARTED":
            require(task_id not in waits,"DUPLICATE_WAIT")
            waits[task_id]={**data,"started_at":event["at"]}
        elif op=="SAFE_WAIT_UPDATED":
            waits[task_id].update(data)
        else:
            waits.pop(task_id)
    elif op in {"DEVICE_DELAY_STARTED","DEVICE_DELAY_ENDED"}:
        task=view["tasks"][event["task_id"]]
        require(task["status"]=="RUNNING" and view["leases"].get(data["conflict_group"])==event["task_id"],
                "DELAY_ROUTE_NOT_HELD")
        if op=="DEVICE_DELAY_STARTED":
            require("delay" not in task,"DUPLICATE_DELAY")
            task["delay"]={**data,"started_at":event["at"]}
        else:
            require("ended_at" not in task["delay"],"DUPLICATE_DELAY_END")
            task["delay"]["ended_at"]=event["at"]
    elif op=="CAPACITY_ORDER_REVIEWED":
        require(data["skip_count"]>=1 and data["candidate_failures"],"INVALID_CAPACITY_REVIEW")
    elif op=="VEHICLE_DEPARTED":
        vehicle=view["vehicles"][data["vehicle_id"]]
        require(vehicle["status"]=="COMMITTED","VEHICLE_NOT_COMMITTED")
        vehicle.update(status="DEPARTED",departed_at=event["at"])
    else:
        apply_exception(view,event)


def conservation(view):
    rows=list(view["pieces"].values())
    require(all(p["external"] in EXTERNAL for p in rows),"UNKNOWN_EXTERNAL_STATE")
    accepted=sum(p["external"]=="ACCEPTED" for p in rows)
    counted=sum(p["physical"] in PHYSICAL for p in rows)
    require(accepted==counted and all((p["external"]=="ACCEPTED")==bool(p["physical"]) for p in rows),
            "INVENTORY_NOT_CONSERVED")
    stored=[p["position"] for p in rows if p["physical"] in {"STORED","FAST_STAGED","ISOLATED"}]
    require(len(set(stored))==len(stored),"DUPLICATE_STORAGE_OCCUPANCY")
    require(sum(p["physical"]=="IN_B2" for p in rows)<=1,"B2_PHYSICAL_OVERFLOW")
    require(sum(x["status"] in {"RESERVED","IN_TRANSIT","OCCUPIED","CANCELLING"} for x in view["b2"].values())<=1,
            "B2_RESERVATION_OVERFLOW")


class FixtureEngine:
    stage = "P1-A1"

    def __init__(self,scenario,design,slots,paths,loader):
        self.scenario=scenario
        self.design=design
        self.slots=slots
        self.paths=paths
        self.loader=loader
        self.eq=scenario["equipment"]
        self.vehicle=scenario["vehicle"]
        self.pieces={p["id"]:p for p in scenario["pieces"]}
        self.shift_end=seconds(scenario["horizon_at"])
        self.vehicle_cutoff=seconds(self.vehicle["cutoff_at"])

    def new_state(self):
        state={"now":seconds(self.scenario["start_at"]),"queue":[],"next_sequence":0,"step":0,
               "status":"RUNNING","reason":None,"view":initial_view()}
        for p in self.pieces.values():
            self.push(state,seconds(p["arrival_at"]),1,"ARRIVE",p["id"])
        self.push(state,seconds(self.vehicle["arrival_at"]),1,"ARRIVE_VEHICLE")
        return state

    def push(self,state,at,phase,op,pid=None):
        require(at>=state["now"],"LOGICAL_CLOCK_REWIND")
        state["next_sequence"]+=1
        state["queue"].append([at,phase,state["next_sequence"],op,pid])

    def lift(self,pid):
        p=self.pieces[pid]
        return ceil(self.slots[p["slot"]]["lift_required_m"]/self.eq["rack_lift_mps"])

    def travel(self,route,device):
        return ceil(self.paths[route]["path_distance_m"]/self.eq[device+"_mps"])

    def bay_travel(self,pid):
        slot=self.slots[self.pieces[pid]["slot"]]
        return ceil(self.paths["bays"][slot["bay"]]["path_distance_m"]/self.eq["feeder_mps"])

    def trip_projection(self,view,revision,now):
        vehicle_id=self.vehicle["id"]
        if view["vehicles"].get(vehicle_id,{}).get("status")!="ARRIVED":
            return None
        if any(view["pieces"].get(pid,{}).get("physical")!="STORED" for pid in self.pieces):
            return None
        if any(k in view["leases"] for k in ("FL-01","FL-02",CORRIDOR,"DOCK:1","B2")):
            return None
        cursor=now
        legs={}
        for pid,p in self.pieces.items():
            lift=self.lift(pid)
            pickup=cursor+self.bay_travel(pid)+lift+self.eq["pick_seconds"]
            drop=pickup+lift+self.bay_travel(pid)+self.travel("b2","feeder")+self.eq["handoff_seconds"]
            feed_free=drop+self.travel("b2","feeder")
            approach=ceil(self.loader["pickup_path_m"]/self.eq["loader_mps"])
            handoff_travel=ceil((self.loader["pickup_path_m"]+self.loader["handoff_path_m"])/self.eq["loader_mps"])
            b2_pick=feed_free+approach+self.eq["pick_seconds"]
            dock_place=b2_pick+handoff_travel+self.eq["handoff_seconds"]
            length=p["size_m"][0]
            contact_center=self.loader["handoff_cargo_xz"][0]
            door=42.5
            final_center=door+p["placement_m"][0]+length/2
            transfer=ceil((final_center-contact_center+
                           abs(self.loader["vehicle_floor_y"]-self.loader["handoff_contact_y"]))/self.eq["loader_mps"])
            loaded=dock_place+transfer+self.eq["place_seconds"]
            loader_free=loaded+ceil(self.loader["handoff_path_m"]/self.eq["loader_mps"])
            legs[pid]={"feed_start":cursor,"slot_pick":pickup,"b2_drop":drop,"feeder_return":feed_free,
                       "load_start":feed_free,"b2_pick":b2_pick,"handoff":dock_place,
                       "loaded":loaded,"loader_return":loader_free}
            cursor=loader_free
        departure=cursor+self.eq["departure_check_seconds"]
        body={"vehicle_id":vehicle_id,"dock":1,"projection_revision":revision,
              "piece_ids":list(self.pieces),"orders":sorted({p["order"] for p in self.pieces.values()}),
              "estimated_departure":departure,"placements":{pid:p["placement_m"] for pid,p in self.pieces.items()},
              "legs":legs}
        return {**body,"projection_id":checksum(body),"valid":departure<=min(self.shift_end,self.vehicle_cutoff)}

    def step(self,state):
        view=state["view"]
        now=state["now"]
        emitted=[]
        phase=3
        def emit(kind,data,pid=None,task=None,source="WAREHOUSE_EXECUTION"):
            row={"at":now,"phase":phase,"kind":kind,"source":source,
                 "piece_id":pid,"order_id":self.pieces[pid]["order"] if pid else None,
                 "task_id":task,"data":data}
            apply(view,row)
            emitted.append(row)

        def acquire(resources,owner,task=None):
            require(not set(resources).intersection(view["leases"]),"RESOURCE_SET_NOT_AVAILABLE")
            for key in resources:
                emit("RESOURCE_ACQUIRED",{"resource_id":key,"owner":owner},task=task,source="RESOURCE_CALENDAR")

        def release(key,owner,task=None):
            emit("RESOURCE_RELEASED",{"resource_id":key,"owner":owner},task=task,source="RESOURCE_CALENDAR")

        def move(pid,old,origin,new,dest,op,task):
            emit(op,{"from_state":old,"from_position":origin,"to_state":new,"to_position":dest},pid,task)

        def task_start(device,kind,pid,key,end,route):
            emit("TASK_STARTED",{"device":device,"operation":kind,"planned_end":end,"route":route},pid,key)

        def task_finish(device,pid,key):
            emit("TASK_COMPLETED",{"device":device},pid,key)
            release(device,key,key)
            release(CORRIDOR,key,key)

        queue=state["queue"]
        queue.sort()
        if queue and queue[0][0]==now:
            _,phase,seq,op,pid=queue.pop(0)
            vehicle_id=self.vehicle["id"]
            if op=="ARRIVE":
                emit("ARRIVAL_RECORDED",{"manual":self.pieces[pid].get("manual",False),
                                       "source_event_id":f"FIXTURE-ARRIVAL:{pid}"},
                     pid,source="INPUT_RECEIPT")
            elif op=="ARRIVE_VEHICLE":
                emit("VEHICLE_ARRIVED",{"vehicle_id":vehicle_id},source="VEHICLE_FEEDBACK")
            elif op in {"PUTAWAY_PICK","PUTAWAY_DROP","PUTAWAY_RETURN"}:
                key=f"PUTAWAY:{pid}"
                slot=self.pieces[pid]["slot"]
                if op=="PUTAWAY_PICK":
                    move(pid,"RECEIVING","RECEIVING","MOVING","FL-01","PUTAWAY_PICKED",key)
                    release("RECEIVING",pid,key)
                elif op=="PUTAWAY_DROP":
                    move(pid,"MOVING","FL-01","STORED",slot,"PUTAWAY_PLACED",key)
                else:
                    task_finish("FL-01",pid,key)
            elif op in {"FEED_BEGIN","PICK_SLOT","DROP_B2","FEED_RETURN"}:
                key=f"FEED:{pid}"
                slot=self.pieces[pid]["slot"]
                leg=view["trip"]["legs"][pid]
                if op=="FEED_BEGIN":
                    acquire(("FL-01",CORRIDOR),key,key)
                    acquire(("B2",),pid,key)
                    emit("B2_RESERVED",{"reservation_id":f"B2:{pid}","planned_start":now,
                                         "expected_arrival_at":leg["b2_drop"],"planned_end":leg["b2_pick"]},
                         pid,key,source="RESOURCE_CALENDAR")
                    task_start("FL-01","FEED",pid,key,leg["feeder_return"],
                               [self.slots[slot]["bay"],"b2"])
                elif op=="PICK_SLOT":
                    move(pid,"STORED",slot,"MOVING","FL-01","OUTBOUND_PICKED",key)
                    release("SLOT:"+slot,pid,key)
                    emit("B2_IN_TRANSIT",{},pid,key,source="RESOURCE_CALENDAR")
                elif op=="DROP_B2":
                    move(pid,"MOVING","FL-01","IN_B2","B2","B2_DROPPED",key)
                    emit("B2_OCCUPIED",{},pid,key,source="RESOURCE_CALENDAR")
                else:
                    task_finish("FL-01",pid,key)
            elif op in {"LOAD_BEGIN","PICK_B2","DOCK_HANDOFF","PLACE","LOAD_RETURN"}:
                key=f"LOAD:{pid}"
                leg=view["trip"]["legs"][pid]
                if op=="LOAD_BEGIN":
                    require(view["pieces"][pid]["physical"]=="IN_B2","B2_LOAD_WITHOUT_PIECE")
                    acquire(("FL-02",CORRIDOR),key,key)
                    task_start("FL-02","LOAD",pid,key,leg["loader_return"],
                               ["FL02-pickup","FL02-handoff","DOCK-1-transfer"])
                elif op=="PICK_B2":
                    move(pid,"IN_B2","B2","MOVING","FL-02","B2_PICKED",key)
                    emit("B2_RELEASED",{},pid,key,source="RESOURCE_CALENDAR")
                    release("B2",pid,key)
                elif op=="DOCK_HANDOFF":
                    move(pid,"MOVING","FL-02","MOVING","DOCK-1:TRANSFER","DOCK_TRANSFER_RECEIVED",key)
                elif op=="PLACE":
                    move(pid,"MOVING","DOCK-1:TRANSFER","ON_VEHICLE",vehicle_id,"CARGO_PLACED",key)
                else:
                    task_finish("FL-02",pid,key)
            elif op=="DEPART":
                require(all(view["pieces"][i]["physical"]=="ON_VEHICLE" and
                            view["pieces"][i]["vehicle_id"]==vehicle_id for i in self.pieces),"INCOMPLETE_TRIP")
                require(now<=self.vehicle_cutoff,"VEHICLE_CUTOFF")
                for i in self.pieces:
                    move(i,"ON_VEHICLE",vehicle_id,"DEPARTED",vehicle_id,"PIECE_DEPARTED","DEPART:"+vehicle_id)
                emit("VEHICLE_DEPARTED",{"vehicle_id":vehicle_id},source="VEHICLE_FEEDBACK")
                release("DOCK:1",vehicle_id)
                require(not view["leases"],"OPEN_LEASE_AT_DEPARTURE")
                state["status"]="COMPLETE"
            else:
                raise ValueError("UNKNOWN_SCHEDULED_ACTION:"+op)
        elif now>=self.shift_end:
            state.update(status="BLOCKED",reason="LOGICAL_HORIZON")
        else:
            pending=[p for p in self.pieces.values()
                     if view["pieces"].get(p["id"],{}).get("external")=="EXTERNAL_PENDING"]
            eligible=[p for p in pending if "SLOT:"+p["slot"] not in view["leases"]]
            if eligible and not {"FL-01","RECEIVING",CORRIDOR}.intersection(view["leases"]):
                p=min(eligible,key=lambda r:(seconds(r["arrival_at"]),r["id"]))
                pid,slot=p["id"],p["slot"]
                key=f"PUTAWAY:{pid}"
                pickup=now+self.eq["unload_seconds"]+self.travel("receiving","feeder")+self.eq["pick_seconds"]
                drop=pickup+self.travel("receiving","feeder")+self.bay_travel(pid)+self.lift(pid)+self.eq["handoff_seconds"]
                end=drop+self.lift(pid)+self.bay_travel(pid)
                if end<=self.shift_end:
                    acquire(("RECEIVING","SLOT:"+slot),pid,key)
                    acquire(("FL-01",CORRIDOR),key,key)
                    emit("HANDOFF_WAITING",{},pid,key)
                    emit("RECEIVED",{},pid,key)
                    task_start("FL-01","PUTAWAY",pid,key,end,["receiving",self.slots[slot]["bay"]])
                    for stamp,priority,kind in [(pickup,0,"PUTAWAY_PICK"),(drop,1,"PUTAWAY_DROP"),(end,0,"PUTAWAY_RETURN")]:
                        self.push(state,stamp,priority,kind,pid)
                else:
                    state["now"]=min(self.shift_end,queue[0][0]) if queue else self.shift_end
            elif not view["trip"] and (plan:=self.trip_projection(view,state["step"],now)):
                if not plan["valid"]:
                    state.update(status="BLOCKED",reason="NO_TIME_FOR_COMPLETE_TRIP")
                else:
                    acquire(("DOCK:1",),self.vehicle["id"])
                    emit("TRIP_COMMITTED",plan,source="DISPATCH_COMMIT")
                    action={
                        "feed_start":(3,"FEED_BEGIN"),"slot_pick":(0,"PICK_SLOT"),
                        "b2_drop":(1,"DROP_B2"),"feeder_return":(0,"FEED_RETURN"),
                        "load_start":(3,"LOAD_BEGIN"),"b2_pick":(0,"PICK_B2"),
                        "handoff":(1,"DOCK_HANDOFF"),"loaded":(1,"PLACE"),
                        "loader_return":(0,"LOAD_RETURN"),
                    }
                    for pid,leg in plan["legs"].items():
                        for field,(priority,kind) in action.items():
                            self.push(state,leg[field],priority,kind,pid)
                    self.push(state,plan["estimated_departure"],0,"DEPART")
            else:
                state["now"]=min(self.shift_end,queue[0][0]) if queue else self.shift_end
        conservation(view)
        return emitted

