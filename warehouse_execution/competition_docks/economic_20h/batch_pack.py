"""Deterministic whole-order 3D batch construction for the isolated experiment.

Coordinates are centimetres, observations contain metres. This heuristic packs
upright general-freight boxes. It only stacks within a fully supported column;
the load above each HU may not exceed its own gross weight (or an explicit
lower top-load limit). The assumed bearing limit is a scenario parameter.
"""
from __future__ import annotations

import itertools
import math
import time
from pathlib import Path
import sys

if __package__:
    from .constraints import AXES, DIMS, VERSION, Rejected, digest, mass_center, metrics, ordered_check, require
    from .loading_sequence import DEFAULT_TRUCK, sequence
else:
    from constraints import AXES, DIMS, VERSION, Rejected, digest, mass_center, metrics, ordered_check, require
    from loading_sequence import DEFAULT_TRUCK, sequence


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
                              fragile=h.get("fragile",False),stack=h.get("can_stack",True),
                              stop=h.get("unload_seq",1),shape=h.get("shape","box"),category=h.get("category","general")))
    if len({b["cid"] for b in boxes})!=len(boxes):
        raise ValueError("DUPLICATE_HU")
    return boxes


def _place_floor(columns,length,width):
    # Best-short-side fit on overlapping maximal free rectangles. Prune rectangles
    # contained by another after each complete column footprint is installed.
    free=[(0.,0.,length,width)]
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


def _layout(boxes,truck=DEFAULT_TRUCK):
    length,width,height=(truck[k] for k in ("length_cm","width_cm","height_cm"))
    columns=[]
    for b in sorted(boxes,key=lambda h:(-h["x"]*h["y"],-h["kg"],-h["z"],h["cid"])):
        if b["x"]>length+EPS or b["y"]>width+EPS or b["z"]>height+EPS:
            return None
        fits=[]
        for index,col in enumerate(columns):
            top=col["boxes"][-1]
            if (len(col["boxes"])<3 and top["stop"]==b["stop"] and top["stack"] and not top["fragile"] and
                b["x"]<=top["x"]+EPS and b["y"]<=top["y"]+EPS and
                col["height"]+b["z"]<=height+EPS and min(col["bearing"])>=b["kg"]-EPS):
                fits.append((top["x"]*top["y"]-b["x"]*b["y"],index))
        if fits:
            col=columns[min(fits)[1]]
            col["boxes"].append(b)
            col["height"]+=b["z"]
            col["bearing"]=[x-b["kg"] for x in col["bearing"]]+[b["bearing"]]
        else:
            columns.append(dict(boxes=[b],height=b["z"],bearing=[b["bearing"]]))
    # X=0 is the rear door. Reserve contiguous floor bands in delivery order.
    offset=0.
    for stop in sorted({b["stop"] for b in boxes}):
        band=[col for col in columns if col["boxes"][0]["stop"]==stop]
        if not _place_floor(band,length-offset,width):
            return None
        extent=max(col["where"][0]+col["boxes"][0]["x"] for col in band)
        if offset+extent>length+EPS:
            return None
        for col in band:
            x,y=col["where"]
            col["where"]=(x+offset,y)
        offset+=extent+CLEARANCE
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
    for axis,extent,lim in (("x",length,(.3,.7)),("y",width,(.2,.8))):
        dim="dim_"+axis
        cg=sum((p[axis]+p[dim]/2)*weights[p["cargo_id"]] for p in placements)/mass
        shift=min(max(extent/2-cg,-min(p[axis] for p in placements)),
                  extent-max(p[axis]+p[dim] for p in placements))
        if not extent*lim[0]-EPS<=cg+shift<=extent*lim[1]+EPS:
            return None
        for p in placements:
            p[axis]+=shift
    return placements


def pack_orders(rows, *, max_hus=52, truck=DEFAULT_TRUCK, max_kg=None, max_m3=None):
    """Select whole tickets by input priority; return HU placements in centimetres."""
    rows=list(rows)
    if not rows:
        return [],[]
    if len({o["route"] for o in rows})!=1 or len({o["id"] for o in rows})!=len(rows):
        raise ValueError("NONUNIQUE_OR_CROSS_ROUTE_INPUT")
    max_kg=truck["max_kg"] if max_kg is None else max_kg
    max_m3=truck["max_m3"] if max_m3 is None else max_m3
    if max_kg>truck["max_kg"] or max_m3>truck["max_m3"] or max_hus>52:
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
        proposed=_layout(allboxes,truck)
        if proposed is not None:
            return [o["id"] for o in rows],proposed
    for o,u in zip(rows,units):
        kg,env=group_metrics(u)
        if (len(staged)+len(u)>max_hus or mass+kg>max_kg+EPS or
                volume+o["m3"]>max_m3+EPS or envelope+env>max_m3+EPS):
            continue
        proposed=_layout(staged+u,truck)
        if proposed is not None:
            staged+=u; ids.append(o["id"]); placements=proposed
            mass+=kg; volume+=o["m3"]; envelope+=env
    return ids,placements


def certify_orders(selected_rows, placements, vehicle_id, native_root, truck=DEFAULT_TRUCK):
    """Rebuild native R001–R014 and assign the original support-aware loading order."""
    import pandas as pd
    root=(Path(native_root)/"snapshots/S1_CROSS_DAY_V1").resolve()
    if str(root) not in sys.path:
        sys.path.insert(0,str(root))
    from src.loadagent.domain.rules.rule_engine import run_all_checks,audit_rule_results
    from src.loadagent.domain.rules.rule_confirm import get_rule_name
    from src.loadagent.domain.packing.loading_sequence import assign_physical_load_sequence
    if not Path(run_all_checks.__code__.co_filename).resolve().is_relative_to(root):
        raise RuntimeError("Unexpected native rule-engine source")
    boxes=_boxes(selected_rows)
    box_by={b["cid"]:b for b in boxes}
    if (not placements or len(placements)!=len(boxes) or
            set(box_by)!={p["cargo_id"] for p in placements}):
        raise ValueError("WHOLE_ORDER_VERIFICATION_FAILED")
    if sum(o["m3"] for o in selected_rows)>truck["max_m3"]+EPS or sum(b["kg"] for b in boxes)>truck["max_kg"]+EPS or len(boxes)>80:
        raise ValueError("CAPACITY_FAILED")
    if sum(p["dim_x"]*p["dim_y"]*p["dim_z"] for p in placements)/1e6>truck["max_m3"]+EPS:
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
        can_stack="yes" if b["stack"] else "no",can_rotate="no",unload_seq=b["stop"],category=b["category"],shape=b["shape"]) for b in boxes])
    truck_frame=pd.DataFrame([dict(vehicle_id=vehicle_id,inner_length_cm=truck["length_cm"],inner_width_cm=truck["width_cm"],
                             inner_height_cm=truck["height_cm"],max_weight_kg=truck["max_kg"])])
    result=assign_physical_load_sequence(pd.DataFrame([{**p,"vehicle_id":vehicle_id} for p in placements]))
    checks=run_all_checks(cargo,truck_frame,result,enabled=RULES,heavy_threshold=200)
    proof=audit_rule_results(checks,RULES)
    blocking=[r for r in checks if r["status"] in ("fail","warn","manual_review") or
              (r["rule_id"] in ("R007","R010") and r.get("violations"))]
    if not proof["complete"] or blocking:
        raise ValueError("BATCH_NATIVE_RULE_PROOF_FAILED: "+str([(r["rule_id"],r["status"],r.get("violations",[])[:1]) for r in blocking] or proof))
    actual=result.to_dict("records")
    sequence={p["cargo_id"]:p["load_seq"] for p in actual}
    if any(sequence[lower]>=sequence[upper] for upper,lower in parents.items()):
        raise ValueError("LOAD_SEQUENCE_WOULD_FLOAT")
    return actual,[dict(r,rule_name=get_rule_name(r["rule_id"])) for r in checks]


# Final layout for a locked shipment, using the validated locked-front-low-v1.1 search.
def place_floor(columns,truck,rule):
    # First coordinate measures distance back from the front wall.
    full=truck['length_cm']; width=truck['width_cm']
    free=[(0.,0.,full-truck.get('front_clearance_cm',0.),width)]
    placed=[]
    for col in columns:
        base=col[0]; dx,dy=base['x'],base['y']
        fits=[r for r in free if r[2]-r[0]>=dx-EPS and r[3]-r[1]>=dy-EPS]
        if not fits: raise Rejected('FLOOR_FIT:'+base['cid'])
        def key(r):
            short=min(r[2]-r[0]-dx,r[3]-r[1]-dy)
            return (r[0],short,r[1],r) if rule=='front' else (short,r[0],r[1],r)
        u,y,_,_=min(fits,key=key)
        x=full-truck.get('front_clearance_cm',0.)-u-dx
        z=0.
        for b in col:
            placed.append(dict(cargo_id=b['cid'],x=x+(dx-b['x'])/2,y=y+(dy-b['y'])/2,z=z,
                               dim_x=b['x'],dim_y=b['y'],dim_z=b['z'],orientation=0,load_seq=len(placed)+1))
            z+=b['z']
        end=u+dx+CLEARANCE; side=y+dy+CLEARANCE
        pieces=set()
        for a,b,c,d in free:
            if end<=a or u>=c or side<=b or y>=d: pieces.add((a,b,c,d));continue
            if a<u:pieces.add((a,b,u,d))
            if end<c:pieces.add((end,b,c,d))
            if b<y:pieces.add((a,b,c,y))
            if side<d:pieces.add((a,side,c,d))
        free=[r for r in sorted(pieces) if not any(r!=s and s[0]<=r[0] and s[1]<=r[1] and s[2]>=r[2] and s[3]>=r[3] for s in pieces)]
    return placed

def columns_for(boxes,levels,order,height):
    def key(b):
        area=b['x']*b['y']
        return (-b['stop'],)+((-area,-b['kg']) if order=='area' else (-b['kg'],-area))+(-b['z'],b['cid'])
    cols=[];heights=[];remaining=[]
    for b in sorted(boxes,key=key):
        fits=[]
        if levels>1:
            for j,col in enumerate(cols):
                t=col[-1]
                if (len(col)<levels and t['stop']>=b['stop'] and t['stack'] and not t['fragile'] and t['x']>=b['x']-EPS and t['y']>=b['y']-EPS
                        and heights[j]+b['z']<=height+EPS and min(remaining[j])>=b['kg']-EPS):
                    fits.append((t['x']*t['y']-b['x']*b['y'],heights[j],j))
        if fits:
            j=min(fits)[2];cols[j].append(b);heights[j]+=b['z']
            remaining[j]=[v-b['kg'] for v in remaining[j]]+[b['bearing']]
        else:
            cols.append([b]);heights.append(b['z']);remaining.append([b['bearing']])
    return cols

def align(placed,hus,truck):
    output=[dict(p) for p in placed]
    mass=sum(h['kg'] for h in hus.values())
    for a,extent,low,high in [(0,truck['length_cm'],.3,.7),(1,truck['width_cm'],.2,.8)]:
        k=AXES[a];d=DIMS[a]
        cg=sum(hus[p['cargo_id']]['kg']*mass_center(p,hus[p['cargo_id']],a) for p in output)/mass
        left=max(-min(p[k] for p in output),extent*low-cg)
        right=min(extent-(truck.get('front_clearance_cm',0.) if a==0 else 0.)-max(p[k]+p[d] for p in output),extent*high-cg)
        require(left<=right+EPS,'NO_FEASIBLE_CG_TRANSLATION')
        delta=right if a==0 else min(right,max(left,extent/2-cg))
        # The original native certificate sums in load-sequence order and uses closed
        # inequalities with no tolerance. Stay 1e-8 cm inside an active mass limit
        # so a change of summation order does not turn equality into a warning.
        if right-left>2*EPS and abs(cg+delta-high*extent)<EPS:
            delta=min(delta,right-1e-8)
        if right-left>2*EPS and abs(cg+delta-low*extent)<EPS:
            delta=max(delta,left+1e-8)
        for p in output:p[k]+=delta
    return output

def tie_key(placed):
    return tuple((p['cargo_id'],*(p[k] for k in AXES),p['orientation'],p['load_seq']) for p in sorted(placed,key=lambda x:x['cargo_id']))

def refine_front_layout(rows,original,vehicle,native,*,trip_key=None,truck=None,full_native=False):
    start=time.perf_counter();truck={**DEFAULT_TRUCK,**(truck or {})}
    hus={h['id']:h for o in rows for h in o['hus']}
    src=sorted(original,key=lambda p:p['load_seq'])
    boxes=_boxes(rows)
    require(len(hus)==len(boxes)==len(src) and set(hus)=={p['cargo_id'] for p in src},'CHANGED_MEMBERSHIP')
    require(len({o['route'] for o in rows})==1 and sum(o['m3'] for o in rows)<=truck['max_m3']+EPS,'LOCKED_BATCH_CAPACITY')
    locked=digest([trip_key,vehicle,truck,rows,original])
    baseline=metrics(src,hus,truck)
    evidence=dict(version=VERSION,locked_sha256=locked,vehicle=vehicle,trip_key=trip_key,original=baseline,
                  axle='UNVERIFIED',forklift_envelope='UNVERIFIED',securing='UNVERIFIED',
                  mass_center_basis='declared HU offset where supplied; otherwise uniform box',
                  bearing_basis='minimum of own mass and declared top-load limit; own mass is simulation default',
                  candidates=[],steps=[],original_sha256=digest(src))
    seen=set();valid=[];base_error=None
    field=truck.get('field_evidence',{})
    known_block=bool(field.get('blocked') or any(
        a.get('actual_kg') is not None and a.get('limit_kg') is not None and a['actual_kg']>a['limit_kg']
        for a in field.get('axle_loads',{}).get('axles',[])))
    # Keep orientation fixed and verify rear-door access at every declared stop.
    def assess(name,raw,keep_sequence=False):
        nonlocal base_error
        rec={'name':name};evidence['candidates'].append(rec)
        try:
            require(not known_block,'FIELD_SAFETY_BLOCK')
            placed=raw() if callable(raw) else raw
            signature=tuple(sorted((p['cargo_id'],*(p[k] for k in AXES),p.get('orientation',0),
                                    p['load_seq'] if keep_sequence else 0) for p in placed))
            if signature in seen:rec['status']='duplicate';return
            seen.add(signature)
            final=placed if keep_sequence else sequence(placed,hus)
            m=metrics(final,hus,truck);rec['metrics']=m
            ordered_check(final,hus,truck)
            if full_native:
                certify_orders(rows,final,vehicle,native,truck)
            rec['status']='valid'
            valid.append((m['score_mm'],0 if keep_sequence else 1,tie_key(final),name,final,rec))
        except (Rejected,ValueError) as exc:
            rec.update(status='rejected',reason=str(exc))
            if keep_sequence:base_error=str(exc)
    assess('original',src,True)
    assess('translation',lambda:align(src,hus,truck))
    for levels,order in itertools.product((1,2,3),('area','mass')):
        cols=columns_for(boxes,levels,order,truck['height_cm'])
        for rule in ('front','short_side'):
            assess(f'{levels}/{order}/{rule}',lambda:align(place_floor(cols,truck,rule),hus,truck))
    chosen=src;name='original';checks=None
    for score,_,__,tag,p,rec in sorted(valid,key=lambda item:item[:3]):
        if not base_error and score>=baseline['score_mm']:break
        try:
            _,checks=certify_orders(rows,p,vehicle,native,truck)
        except ValueError as exc:
            rec.update(status='rejected',reason=str(exc));continue
        chosen=[dict(pos,vehicle_id=vehicle) for pos in p];name=tag;break
    if name=='original':
        reason='ORIGINAL_REQUIRES_REVIEW:'+base_error if base_error else 'NO_STRICT_IMPROVEMENT'
    else:reason='FEASIBLE_REPLACEMENT' if base_error else 'STRICT_LEX_IMPROVEMENT'
    if name!='original' or not base_error:
        evidence['steps']=ordered_check(chosen,hus,truck,True)
    evidence.update(chosen=name,reason=reason,original_review=base_error,metrics=metrics(chosen,hus,truck),
                    output_sha256=digest(chosen),eligible=bool(evidence['steps']),candidate_count=len(evidence['candidates']),
                    valid_count=sum(c.get('status')=='valid' for c in evidence['candidates']))
    evidence['elapsed_ms']=(time.perf_counter()-start)*1000
    return chosen,checks,evidence
