"""P1-A1 admission and FL-02 geometry. Uses the immutable P0 route pack."""

from hashlib import sha256
import json
from datetime import datetime
from math import acos, ceil, cos, hypot, isfinite, pi, prod, sin

from shapely import affinity
from shapely.geometry import box

P0_HASHES = {
    "design.json": "69a2a31937bc932cb092ed08beee8c9ed0c641470787693bae1444831b97fbd5",
    "geometry.json": "fc0541c16b4a1c409e99fe6bde93a44e77b44e5edeb586b00ccc9d365f924d40",
    "paths.json": "12674b5f74a984d1371316d9998b3ce3fab74f95e5fc9a37ef337da9b2200f9d",
    "event-contract.json": "567ca217c653bc413edb04a55396225d165b3e6ee2c23d33cb6a32a55990ed97",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def seconds(value):
    time = datetime.fromisoformat(value)
    require(time.utcoffset() is not None and not time.microsecond, "TIMESTAMP_OFFSET_AND_WHOLE_SECONDS_REQUIRED")
    return int(time.timestamp())


def load_p0(directory):
    files=[]
    for name, expected in P0_HASHES.items():
        raw=(directory / name).read_bytes()
        require(sha256(raw).hexdigest() == expected, f"P0_HASH_MISMATCH:{name}")
        files.append(json.loads(raw.decode("utf-8-sig")))
    return tuple(files)


def sweep(parts, poses, floor, obstacles, margin, extra=0):
    for part, shape in parts.items():
        for a,b,yaw in poses:
            def transform(point):
                return affinity.translate(affinity.rotate(shape,yaw,origin=(0,0),use_radians=True),*point)
            obj=transform(a)
            if b!=a:
                obj=obj.union(transform(b)).convex_hull
            obj=obj.buffer(margin+extra)
            require(floor.covers(obj),f"ROUTE_OUTSIDE_FLOOR:{part}")
            for label, obstacle in obstacles.items():
                require(not obj.intersects(obstacle),f"ROUTE_COLLISION:{part}:{label}")


def loader_path(design,paths,slots,pieces):
    layout=design["layout"]
    equipment=design["equipment"]
    reach=equipment["load_center_reach_m"]
    radius=equipment["centerline_turn_radius_m"]
    margin=equipment["travel_clearance_m"]
    bx,bz=layout["b2_xz"]
    home=(25.5,bz)
    pickup=(bx-reach,bz)
    handoff=(39.75,-18.0)
    stop=(handoff[0]-reach,handoff[1])
    theta=acos(1-(bz-stop[1])/(2*radius))
    n=ceil(theta/(pi/180))
    arc=[]
    for i in range(n+1):
        angle=theta*i/n
        x=home[0]+radius*sin(angle)
        z=home[1]-radius*(1-cos(angle))
        arc.append(((x,z),(x,z),-angle))
    for i in range(1,n+1):
        angle=theta*(1-i/n)
        x=home[0]+2*radius*sin(theta)-radius*sin(angle)
        z=stop[1]+radius*(1-cos(angle))
        arc.append(((x,z),(x,z),-angle))
    end=arc[-1][0]
    straight=(end,stop,0)
    pickup_poses=[(home,pickup,0)]
    chassis={"chassis":box(*equipment["chassis_local_bounds_forward_lateral"]),
             "fork-left":box(1.05,-.385,2.50,-.255),"fork-right":box(1.05,.255,2.50,.385)}
    width,depth,_=layout["carrier"]["lwh_m"]
    loaded={**chassis,"carrier":box(reach-depth/2,-width/2,reach+depth/2,width/2)}
    floor=box(*layout["working_floor_xz"])
    # The virtual handoff support bridges the last 0.45 m at dock 1.
    # Only forks and load may use it. The chassis must remain inside the slab.
    support=box(39.05,-19.37,40.45,-16.63)
    travel_floor=floor.union(support)
    obstacles={k:box(*v) for k,v in layout["fixed_obstacles"].items()}
    for row,z in enumerate(layout["rows_z"],1):
        for col in range(layout["columns"]):
            x=layout["first_x"]-col*layout["pitch_x"]
            w,d=layout["bay_outer_xz_m"]
            obstacles[f"R{row:02d}-B{col+1:02d}"]=box(x-w/2,z-d/2,x+w/2,z+d/2)
    # The receiving and B2 support faces are virtual handoff fixtures. The
    # FL-02 swept envelope is checked against the modeled static obstacles.
    sweep(chassis,pickup_poses,floor,obstacles,margin)
    sweep(loaded,pickup_poses,floor,obstacles,margin)
    furthest=hypot(reach+depth/2,width/2)
    sampling=(radius+furthest)*theta/(2*n)
    sweep(loaded,arc,floor,obstacles,margin,sampling)
    sweep({"chassis":chassis["chassis"]},[straight],floor,obstacles,margin)
    sweep(loaded,[straight],travel_floor,obstacles,margin)
    footprint=box(handoff[0]-depth/2,handoff[1]-width/2,handoff[0]+depth/2,handoff[1]+width/2)
    require(support.covers(footprint.buffer(margin)), "DOCK_HANDOFF_SUPPORT_INSUFFICIENT")
    parked=affinity.translate(box(-1.62,-.76,2.50,.76),*home).buffer(margin)
    feeder_parts={
        "chassis":chassis["chassis"],
        "load":loaded["carrier"],
    }
    feeder_poses=[(tuple(a),tuple(b),yaw*pi/180) for a,b,yaw,_ in paths["b2"]["poses"]]
    sweep(feeder_parts,feeder_poses,floor,{"FL-02-SAFE-WAIT":parked},margin,.06)
    feeder_paths=["receiving",*(slots[p["slot"]]["bay"] for p in pieces)]
    for name in feeder_paths:
        route=paths["receiving"] if name=="receiving" else paths["bays"][name]
        poses=[(tuple(a),tuple(b),yaw*pi/180) for a,b,yaw,_ in route["poses"]]
        sweep(loaded,poses,floor,{"FL-02-SAFE-WAIT":parked},margin,.06)
    feeder_hub=affinity.translate(box(-.76,-1.62,.76,2.5),*paths["hub_xz"]).buffer(margin)
    sweep(loaded,pickup_poses+arc,floor,{"FL-01-SAFE-WAIT":feeder_hub},margin,sampling)
    for piece in pieces:
        length,width,height=piece["size_m"]
        require(width+.20<=2.40 and height+.15<=2.40 and length<=depth, "DOCK_TRANSFER_ENVELOPE_EXCEEDED")
    return {
        "device":"FL-02","dock":1,"basis":"SIMULATION","safe_wait_xz":home,
        "pickup_base_xz":pickup,"handoff_base_xz":stop,"handoff_cargo_xz":handoff,
        "carrier_support_xz":list(support.bounds),"turn_radius_m":radius,
        "travel_clearance_m":margin,"arc_sample_guard_m":round(sampling,6),
        "pickup_path_m":round(hypot(pickup[0]-home[0],0),6),
        "handoff_path_m":round(2*radius*theta+stop[0]-end[0],6),
        "pickup_path":pickup_poses,"handoff_path":arc+[straight],
        "b2_contact_y":1.23,"handoff_contact_y":1.23,"vehicle_floor_y":1.35,
        "transfer":"Fixed low-profile dock interface. Carrier remains at handoff; no forklift enters vehicle.",
        "checks":["empty approach","loaded reverse from B2","loaded S-turn","loaded delivery",
                  "empty reverse from handoff","feeder clears parked FL-02","handoff support","fixture door envelope"],
    }


def preflight(scenario,p0):
    require(scenario["schema"]=="warehouse-execution-p1-a1-v1", "UNSUPPORTED_SCENARIO")
    slots=validate_fixture(scenario,p0,1)
    return slots,loader_path(p0[0],p0[2],slots,scenario["pieces"])


def validate_fixture(scenario,p0,dock):
    design,geometry,paths,contract=p0
    require(contract["schema"]=="loadagent-warehouse-execution-p0-v1", "CONTRACT_VERSION")
    require(contract["resources"]["b2"]["capacity"]==1, "B2_CAPACITY")
    require(seconds(scenario["start_at"])<seconds(scenario["horizon_at"]), "INVALID_SHIFT")
    vehicle=scenario["vehicle"]
    require(vehicle["dock"]==dock and seconds(scenario["start_at"])<=seconds(vehicle["arrival_at"])
            <seconds(vehicle["cutoff_at"])<=seconds(scenario["horizon_at"]), "VEHICLE_WINDOW")
    eq=scenario["equipment"]
    require(all(type(v) in (int,float) and isfinite(v) and v>0 for v in eq.values()),"INVALID_EQUIPMENT")
    require(all(type(v) is int for k,v in eq.items() if k.endswith("_seconds")),"INVALID_TASK_SECONDS")
    require(eq["loader_max_gross_kg"]<=design["equipment"]["modeled_payload_kg"]
            and eq["loader_lift_max_m"]<=design["equipment"]["modeled_lift_max_m"]
            and eq["loader_lift_max_m"]>=.15,"LOADER_CAPABILITY_OUTSIDE_MODEL")
    pieces=scenario["pieces"]
    ids={p["id"] for p in pieces}
    require(len(ids)==len(pieces) and ids and all(p["id"] and p["order"] for p in pieces),"DUPLICATE_OR_EMPTY_PIECE")
    slots={s["slot_id"]:s for s in geometry["slots"] if s["valid"]}
    used=set()
    previous_depth=float("inf")
    carrier=design["layout"]["carrier"]
    height=design["layout"]["floor_y"]
    for p in pieces:
        require(seconds(scenario["start_at"])<=seconds(p["arrival_at"])<=seconds(scenario["horizon_at"]),"PIECE_OUTSIDE_SHIFT")
        require(type(p["kg"]) in (int,float) and isfinite(p["kg"]) and p["kg"]>0
                and all(type(d) in (int,float) and isfinite(d) and d>0 for d in p["size_m"]), "INVALID_PIECE_DIMENSIONS")
        slot=slots.get(p["slot"])
        require(slot and slot["kind"]=="RACK" and p["slot"] not in used,"UNAVAILABLE_FIXED_SLOT")
        used.add(p["slot"])
        gross=p["kg"]+carrier["tare_kg"]
        require(gross<=min(slot["max_gross_kg"],design["equipment"]["modeled_payload_kg"],eq["loader_max_gross_kg"]),
                f"PAYLOAD_EXCEEDED:{p['id']}")
        size=tuple(max(a,b) for a,b in zip(p["size_m"][:2],carrier["lwh_m"][:2]))+(p["size_m"][2]+carrier["lwh_m"][2],)
        require(all(a+b<=c for a,b,c in zip(size,(.08,.08,.025),slot["clear_lwh_m"])),"SLOT_DIMENSIONS")
        require(slot["lift_required_m"]<=design["equipment"]["modeled_lift_max_m"] and slot["y"]>=height,"LIFT_EXCEEDED")
        require(slot["bay"] in paths["bays"],"P0_PATH_NOT_FOUND")
        x,y,z=p["placement_m"]
        require(all(isfinite(a) and a>=0 and a+b<=c
                    for a,b,c in zip((x,y,z),p["size_m"],vehicle["inner_m"])),"PLACEMENT_OUT_OF_BOUNDS")
        require(z==0 and abs(y+p["size_m"][1]/2-vehicle["inner_m"][1]/2)<1e-7
                and x+p["size_m"][0]<=previous_depth,"INVALID_BACK_DOOR_LOADING_ORDER")
        previous_depth=x
    require(sum(p["kg"] for p in pieces)<=vehicle["max_kg"] and
            sum(prod(p["size_m"]) for p in pieces)<=vehicle["max_m3"], "VEHICLE_CAPACITY")
    require(paths["b2"]["path_distance_m"]>0 and geometry["b2_path_valid"],"FEEDER_B2_ROUTE_MISSING")
    return slots

