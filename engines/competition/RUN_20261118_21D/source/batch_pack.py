"""Deterministic whole-order 3D batch construction for the isolated experiment.

Coordinates are centimetres, observations contain metres. This heuristic packs
upright general-freight boxes. It only stacks within a fully supported column;
the load above each HU may not exceed its own gross weight (or an explicit
lower top-load limit). The assumed bearing limit is a scenario parameter.
"""
from __future__ import annotations

import math
from pathlib import Path
import sys

LENGTH, WIDTH, HEIGHT = 1375., 245., 300.
CLEARANCE = .001  # cm between horizontal floor columns
EPS = 1e-7
RULES = [f"R{i:03d}" for i in range(1,15)]


def _positive(n):
    return isinstance(n,(float,int)) and math.isfinite(n) and n>0


def _boxes(rows):
    boxes=[]
    for o in rows:
        if not _positive(o["m3"]) or not _positive(o["kg"]):
            raise ValueError("INVALID_ORDER_WEIGHT_OR_VOLUME")
        if not o["hus"] or o["pieces"]!=sum(h["pieces"] for h in o["hus"]):
            raise ValueError("INCOMPLETE_ORDER_HANDLING_UNITS")
        if abs(sum(h["kg"] for h in o["hus"])-o["kg"])>1e-4:
            raise ValueError("ORDER_HANDLING_WEIGHT_MISMATCH")
        for h in o["hus"]:
            if not all(_positive(h[k]) for k in ("l","w","h","kg")):
                raise ValueError("INVALID_HU_INPUT")
            if h.get("shape","box")!="box" or h.get("category","general")!="general":
                raise ValueError("UNSUPPORTED_CARGO_CLASS")
            if any(k in h and type(h[k]) is not bool for k in ("fragile","can_stack")):
                raise ValueError("AMBIGUOUS_HU_RULE")
            load_limit=h.get("max_top_load_kg",h["kg"])
            if not isinstance(load_limit,(float,int)) or not math.isfinite(load_limit) or load_limit<0:
                raise ValueError("INVALID_HU_LOAD_BEARING")
            boxes.append(dict(cid=h["id"],oid=o["id"],route=o["route"],x=h["l"]*100,y=h["w"]*100,
                              z=h["h"]*100,kg=h["kg"],bearing=min(h["kg"],load_limit),
                              fragile=h.get("fragile",False),stack=h.get("can_stack",True)))
    if len({b["cid"] for b in boxes})!=len(boxes):
        raise ValueError("DUPLICATE_HU")
    return boxes


def _place_floor(columns):
    # Best-short-side fit on overlapping maximal free rectangles. Prune rectangles
    # contained by another after each complete column footprint is installed.
    free=[(0.,0.,LENGTH,WIDTH)]
    for col in columns:
        base=col["boxes"][0]; dx,dy=base["x"],base["y"]
        fits=[rect for rect in free if dx<=rect[2]-rect[0]+EPS and dy<=rect[3]-rect[1]+EPS]
        if not fits:
            return False
        def rank(rect):
            a,b=rect[2]-rect[0]-dx,rect[3]-rect[1]-dy
            return min(a,b),max(a,b),rect[0],rect[1]
        x,y,_,_=min(fits,key=rank)
        col["where"]=(x,y)
        x1,y1=x+dx+CLEARANCE,y+dy+CLEARANCE
        pieces=[]
        for ax,ay,bx,by in free:
            if x>=bx or y>=by or x1<=ax or y1<=ay:
                pieces.append((ax,ay,bx,by)); continue
            if ax<x: pieces.append((ax,ay,x,by))
            if x1<bx: pieces.append((x1,ay,bx,by))
            if ay<y: pieces.append((ax,ay,bx,y))
            if y1<by: pieces.append((ax,y1,bx,by))
        unique=sorted(set(pieces))
        free=[a for a in unique if not any(a!=b and b[0]<=a[0] and b[1]<=a[1]
              and b[2]>=a[2] and b[3]>=a[3] for b in unique)]
    return True


def _layout(boxes):
    columns=[]
    for b in sorted(boxes,key=lambda h:(-h["x"]*h["y"],-h["kg"],-h["z"],h["cid"])):
        if b["x"]>LENGTH+EPS or b["y"]>WIDTH+EPS or b["z"]>HEIGHT+EPS:
            return None
        fits=[]
        for index,col in enumerate(columns):
            top=col["boxes"][-1]
            if (len(col["boxes"])<3 and top["stack"] and not top["fragile"] and
                b["x"]<=top["x"]+EPS and b["y"]<=top["y"]+EPS and
                col["height"]+b["z"]<=HEIGHT+EPS and min(col["bearing"])>=b["kg"]-EPS):
                fits.append((top["x"]*top["y"]-b["x"]*b["y"],index))
        if fits:
            col=columns[min(fits)[1]]
            col["boxes"].append(b)
            col["height"]+=b["z"]
            col["bearing"]=[x-b["kg"] for x in col["bearing"]]+[b["bearing"]]
        else:
            columns.append(dict(boxes=[b],height=b["z"],bearing=[b["bearing"]]))
    if not _place_floor(columns):
        return None
    placements=[]
    weights={}
    for col in sorted(columns,key=lambda col:(-col["where"][0],col["where"][1])):
        x,y=col["where"]; bottom=col["boxes"][0]; z=0.
        for b in col["boxes"]:
            placements.append(dict(cargo_id=b["cid"],x=x+(bottom["x"]-b["x"])/2,
                              y=y+(bottom["y"]-b["y"])/2,z=z,dim_x=b["x"],dim_y=b["y"],dim_z=b["z"],
                              orientation=0,load_seq=len(placements)+1))
            weights[b["cid"]]=b["kg"]
            z+=b["z"]
    # A rigid shift keeps every relative support contact intact. Prefer central
    # balance and reject loads whose centre cannot reach the native R008 range.
    mass=sum(weights.values())
    for axis,extent,lim in (("x",LENGTH,(.3,.7)),("y",WIDTH,(.2,.8))):
        dim="dim_"+axis
        cg=sum((p[axis]+p[dim]/2)*weights[p["cargo_id"]] for p in placements)/mass
        shift=min(max(extent/2-cg,-min(p[axis] for p in placements)),
                  extent-max(p[axis]+p[dim] for p in placements))
        if not extent*lim[0]-EPS<=cg+shift<=extent*lim[1]+EPS:
            return None
        for p in placements:
            p[axis]+=shift
    return placements


def pack_orders(rows, *, max_hus=52, max_kg=33000, max_m3=101):
    """Select whole tickets by input priority; return HU placements in centimetres."""
    rows=list(rows)
    if not rows:
        return [],[]
    if len({o["route"] for o in rows})!=1 or len({o["id"] for o in rows})!=len(rows):
        raise ValueError("NONUNIQUE_OR_CROSS_ROUTE_INPUT")
    if max_kg>33000 or max_m3>101 or max_hus>52:
        raise ValueError("REQUEST_EXCEEDS_SHARED_CAPACITY")
    staged=[]; ids=[]; placements=[]; mass=volume=envelope=0.
    # Try the full aggregate first: most current shared windows fit intact.
    units=[_boxes([o]) for o in rows]
    if len(set(b["cid"] for u in units for b in u))!=sum(map(len,units)):
        raise ValueError("DUPLICATE_HU_ACROSS_ORDERS")
    def group_metrics(hu):
        return sum(b["kg"] for b in hu),sum(b["x"]*b["y"]*b["z"]/1e6 for b in hu)
    allboxes=[b for u in units for b in u]
    total_kg,total_env=group_metrics(allboxes)
    if (len(allboxes)<=max_hus and total_kg<=max_kg+EPS and total_env<=max_m3+EPS
            and sum(o["m3"] for o in rows)<=max_m3+EPS):
        proposed=_layout(allboxes)
        if proposed is not None:
            return [o["id"] for o in rows],proposed
    for o,u in zip(rows,units):
        kg,env=group_metrics(u)
        if (len(staged)+len(u)>max_hus or mass+kg>max_kg+EPS or
                volume+o["m3"]>max_m3+EPS or envelope+env>max_m3+EPS):
            continue
        proposed=_layout(staged+u)
        if proposed is not None:
            staged+=u; ids.append(o["id"]); placements=proposed
            mass+=kg; volume+=o["m3"]; envelope+=env
    return ids,placements


def certify_orders(selected_rows, placements, vehicle_id, native_root):
    """Rebuild native R001–R014 and assign the original support-aware loading order."""
    import pandas as pd
    root=(Path(native_root)/"snapshots/S1_CROSS_DAY_V1").resolve()
    if str(root) not in sys.path:
        sys.path.insert(0,str(root))
    from src.loadagent.domain.rules.rule_engine import run_all_checks,audit_rule_results
    from src.loadagent.domain.packing.loading_sequence import assign_physical_load_sequence
    if not Path(run_all_checks.__code__.co_filename).resolve().is_relative_to(root):
        raise RuntimeError("Unexpected native rule-engine source")
    boxes=_boxes(selected_rows)
    box_by={b["cid"]:b for b in boxes}
    if (not placements or len(placements)!=len(boxes) or
            set(box_by)!={p["cargo_id"] for p in placements}):
        raise ValueError("WHOLE_ORDER_VERIFICATION_FAILED")
    if sum(o["m3"] for o in selected_rows)>101+EPS or sum(b["kg"] for b in boxes)>33000+EPS or len(boxes)>52:
        raise ValueError("CAPACITY_FAILED")
    if sum(p["dim_x"]*p["dim_y"]*p["dim_z"] for p in placements)/1e6>101+EPS:
        raise ValueError("ENVELOPE_CAPACITY_FAILED")
    bearing_used={cid:0. for cid in box_by}; parents={}
    for p in sorted(placements,key=lambda row:row["z"]):
        b=box_by[p["cargo_id"]]
        if not all(math.isfinite(p[k]) for k in ("x","y","z","dim_x","dim_y","dim_z")):
            raise ValueError("NONFINITE_PHYSICAL_PLACEMENT")
        if p.get("orientation")!=0 or any(abs(p["dim_"+a]-b[a])>EPS for a in ("x","y","z")):
            raise ValueError("PHYSICAL_DIMENSIONS_OR_UPRIGHT_FAILED")
        if p["z"]<=EPS:
            continue
        supports=[q for q in placements if abs(q["z"]+q["dim_z"]-p["z"])<=EPS
                    and all(q[a]-EPS<=p[a] and p[a]+p["dim_"+a]<=q[a]+q["dim_"+a]+EPS for a in ("x","y"))]
        if len(supports)!=1:
            raise ValueError("FULL_FOOTPRINT_SUPPORT_REQUIRED")
        support=supports[0]["cargo_id"]
        parents[p["cargo_id"]]=support
        depth=1
        while support:
            low=box_by[support]
            bearing_used[support]+=b["kg"]; depth+=1
            if low["fragile"] or not low["stack"] or bearing_used[support]>low["bearing"]+EPS or depth>3:
                raise ValueError("DECLARED_STACK_BEARING_EXCEEDED")
            support=parents.get(support)
    cargo=pd.DataFrame([dict(cargo_id=b["cid"],order_id=b["oid"],destination=b["route"],length_cm=b["x"],
        width_cm=b["y"],height_cm=b["z"],weight_kg=b["kg"],fragile="yes" if b["fragile"] else "no",
        can_stack="yes" if b["stack"] else "no",can_rotate="no",unload_seq=1,category="general",shape="box") for b in boxes])
    truck=pd.DataFrame([dict(vehicle_id=vehicle_id,inner_length_cm=LENGTH,inner_width_cm=WIDTH,
                             inner_height_cm=HEIGHT,max_weight_kg=33000)])
    result=assign_physical_load_sequence(pd.DataFrame([{**p,"vehicle_id":vehicle_id} for p in placements]))
    checks=run_all_checks(cargo,truck,result,enabled=RULES,heavy_threshold=200)
    proof=audit_rule_results(checks,RULES)
    blocking=[r for r in checks if r["status"] in ("fail","warn","manual_review") or
              (r["rule_id"] in ("R007","R010") and r.get("violations"))]
    if not proof["complete"] or blocking:
        raise ValueError("BATCH_NATIVE_RULE_PROOF_FAILED: "+str([(r["rule_id"],r["status"],r.get("violations",[])[:1]) for r in blocking] or proof))
    actual=result.to_dict("records")
    sequence={p["cargo_id"]:p["load_seq"] for p in actual}
    if any(sequence[lower]>=sequence[upper] for upper,lower in parents.items()):
        raise ValueError("LOAD_SEQUENCE_WOULD_FLOAT")
    return actual,checks
