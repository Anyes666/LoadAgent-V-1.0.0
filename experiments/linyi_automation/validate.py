"""Verify archived AnyLogic runs using component positions, resource ledgers and swept volumes."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from math import isfinite, pi, remainder
from pathlib import Path
import json
import re

from . import physics_review, line_review, ledger_review, rotary_review, layout_review
from .fixture import HERE, ROOT, digest, read, require, validate, PRIOR
from .make import BUILD, MODEL, SHELL

RUNS = ROOT / "artifacts/linyi_automation"
SCHEDULE = {
    "HandoffDetail": (2256,2306,.065), "PickFaceDetail": (2326,2402,.09),
    "SupplyDetail": (293,322,.06), "PackingDetail": (318,493,.16),
    "TransferDetail": (558,612,.06), "FilmDetail": (491,562,.065),
    "DockDetail": (2382,2461,.1), "BlockedBay": (9680,10110,.5), "Simulation": (0,28800,3)
}
MAJOR = {"FILM","LABEL","SPLIT","GRIP","PAD","TRAY_LIFT","G1","G2","F1","F2","C1","C2",
         *(f"N{n}.{device}" for n in (6,7) for device in ("LOCK","DOOR","LIP"))}
SOURCES = [HERE/s for s in ("make.py","run_ple.py","building.py","hall.py","machines.py","fixture.py",
                           "Facility.java.txt","View.java.txt","Experiment.java.txt","scene.json")]
SOURCES += [SHELL, HERE.parent/"linyi_foundation/fixture.py"]


def check_clock(ticks, records):
    times = [p[0] for p in ticks]
    require(times and times[0]==0 and times==sorted(set(times)), "event clock order")
    require(times[-1]==max(d["ends"] for d in records), "last business tick")
    for t,active in ticks:
        require(type(t) is int and sum(r["ends"]>t for r in records)==active, f"unfinished scenarios at {t}")
    milestones = {t for d in records for q in d["ops"] for t in q[2:4]}
    require(not milestones.difference(times), "business event outside native clock")
    return dict(ticks=len(times),last_second=times[-1],distinct_operation_boundaries=len(milestones))


def live_times(name, rows):
    start, end, step = SCHEDULE[name]
    require(rows and abs(rows[0][0]-start-.05)<1e-6 and rows[-1][0]<end, f"frame span {name}")
    times = [q[0] for q in rows]
    regular=times[:-1] if name=="Simulation" else times
    require(all(abs(r-l-step)<1e-6 for l,r in zip(regular,regular[1:])), f"lost frames {name}")
    if name=="Simulation":
        require(0<times[-1]-times[-2]<=step+1e-6, "missing gate picture")
    else:
        require(times[-1]>=end-step-1e-6, f"early stop {name}")
    require(all(a[1]<=b[1] for a,b in zip(rows,rows[1:])), "non-monotone operation count")
    return times


def tracks_for(record):
    grouped=defaultdict(list)
    for row in record["legs"]:
        leg=physics_review.read_leg(row)
        grouped[leg.key].append(leg)
    return {key:physics_review.Track(key,rows) for key,rows in grouped.items()}


def active(tracks,key,t):
    track=tracks.get(key)
    if not track:
        return None
    i=bisect_right(track.starts,t)-1
    return track.rows[i] if i>=0 and t<track.rows[i].t1 else None


def error_mm(a,b):
    require(len(a)==len(b)==3 and all(isfinite(x) for x in (*a,*b)), "non-finite 3D position")
    return max(abs(x-y) for x,y in zip(a,b))


def actuators(scene,tracks,times,samples):
    """Invert display transforms for the rotating carriage and the right pallet-dispenser arm."""
    if times is None:
        timeline={(leg.t0+leg.t1)/2 for key,path in tracks.items() if key in MAJOR-{"GRIP"} for leg in path.rows}
        for p in tracks["FILM"].rows:
            if p.kind in ("CUT_FILM","FILM_UP"):
                timeline.update(p.t0+j*.25 for j in range(32 if p.kind=="CUT_FILM" else 5))
        times=sorted(timeline)
    expected=set()
    for key in MAJOR.intersection(tracks):
        for seg in tracks[key].rows:
            for t in times[bisect_left(times,seg.t0):bisect_left(times,seg.t1)]:
                expected.add((t,key))
    g=scene["geom"]
    count=Counter()
    max_mm=max_radians=0
    for t,key,phase,actual,rotation,gap in samples:
        require((t,key) in expected, f"unexpected/duplicate actuator {t} {key}")
        expected.remove((t,key))
        seg=active(tracks,key,t)
        require(seg and seg.kind==phase, f"actuator event {key} {phase} {t}")
        p=seg.position(t)
        yaw=jaw=0
        if key=="FILM":
            yaw=p[0]*pi/500
            p=(*g["wrap"],p[2])
        if key=="SPLIT":
            p=(g["magFirst"]+p[0],g["magY"],p[2])
        if key in ("G1","G2"):
            path=tracks.get(key+".J")
            jaw=2*(path.position(t)[0] if path and t>=path.starts[0] else g["jawOut"])
        require(isfinite(rotation) and isfinite(gap), "invalid actuator state")
        err=max(error_mm(actual,p),abs(jaw-gap))
        radians=abs(remainder(yaw-rotation,2*pi))
        require(err<.001 and radians<1e-7, f"observed actuator detached {key} {phase} {t}, {err} mm, {radians} rad")
        max_mm=max(err,max_mm)
        max_radians=max(radians,max_radians)
        count[key]+=1
    require(not expected, f"missing actuator samples {len(expected)} {next(iter(expected),None)}")
    return dict(samples=len(samples),by_device=dict(count),max_mm=max_mm,max_radians=max_radians)


def live_contacts(scene,tracks,frames,observations):
    """Validate the original per-picture readings against an independent sampler."""
    counts=Counter(v[0] for v in observations)
    require(sum(v[2] for v in frames)==len(observations)
            and all(counts[t]==n for t,_,n in frames), "frame/contact cardinality")
    lots={q["id"]:q for q in scene["lots"]}
    maxima=0
    by_action=Counter()
    g=scene["geom"]
    for t,key,tool,phase,pos,device,delta,gap,left,right in observations:
        seg,carrier=active(tracks,key,t),active(tracks,tool,t)
        lot=lots[key.split("#")[0].split("/")[0]]
        expect="GRIP" if phase.endswith("_CASE") else seg.ref
        require(seg and seg.kind==phase and carrier and tool==expect, f"live support {key} {t} {tool}")
        offset=(0,0,-lot["article"][2]) if tool=="GRIP" else (0,0,0)
        if phase=="ON_BOARD":
            trip=scene["trips"][lot["trip"]]
            offset=(lot["place"][0]-g["dock"][trip["bay"]],lot["place"][1],0)
        jaw=g["jawIn"] if tool in ("G1","G2") else 0
        require(all(isfinite(q) for q in (left,right,gap)), "nonfinite observed gap")
        err=max(abs(gap),error_mm(delta,offset),error_mm(pos,seg.position(t)),
                error_mm(device,carrier.position(t)),error_mm(pos,[x+y for x,y in zip(device,offset)]),
                abs(left-jaw),abs(right-jaw))
        require(err<.001, f"native live contact {key} {t} {tool} {err} mm")
        by_action[phase]+=1
        maxima=max(maxima,err)
    return dict(samples=len(observations),by_action=dict(by_action),max_mm=maxima)


def jack_readings(record, traces, rows, audit):
    """Use the rendered AnyLogic group transforms, including both ends of each stroke."""
    expected=Counter()
    for leg in record["legs"] if audit else ():
        key,t0,t1=leg[:3]
        if key=="PAD" or re.fullmatch(r"L\d+\.\d+|C[12]|T\d\d\.ROLL|N[67]\.(LOCK|LIP|DOOR)",key):
            expected.update([(key,t0),(key,(t0+t1)/2),(key,t1)])
    total=0
    worst=0
    for t,k,p,parts in rows:
        require(expected[k,t]>0, f"duplicate or spurious jack {t} {k}")
        expected[k,t]-=1
        x,y,z=p
        d=k.split(".")[0]
        expected_pose=traces[k].position(t)
        if k.endswith(".ROLL"):
            expected_pose=(*traces[d].position(t)[:2],expected_pose[2])
        gap=error_mm(expected_pose,p)
        targets={}
        if k.startswith("L") or k=="PAD":
            pop=k!="PAD"
            h,by=(314,545) if pop else (128,560)
            for j in range(4):
                dest=k+"ram"+str(j) if pop else "LIFT"+str(j)
                targets[dest]=([x+(-415 if j%2==0 else 415),y+(-by if j<2 else by),h],z-140-h)
        elif k.endswith(".ROLL"):
            targets[d+".SLATS"]=([x,y,z+88] if z<2900 else None,2900-z)
        elif k in ("C1","C2"):
            for j in (0,1):
                targets[k+"ram"+str(j)]=([x-150+j*300,y,140],z-170)
        elif k.endswith("LIP"):
            targets[d+".TAIL"]=([x,y+496,0] if y<-.001 else None,-y)
        elif k.endswith("DOOR"):
            targets[d+".CURTAIN"]=([x,0,z+162],3430-z-162)
        else:
            targets[d+".PLUNGER"]=([x,-650,-1088],z-30+1088)
        for name,base,mm in parts:
            require(name in targets and isfinite(mm) and mm>=0, f"support {name} {t}")
            origin,length=targets.pop(name)
            require((origin is None)==(base is None),f"visible tail {name} {t}")
            gap=max(gap,abs(length-mm),error_mm(origin,base) if origin else 0)
            total+=1
        require(not targets and gap<.001,f"unsupported actuator {k} {t} {gap}")
        worst=max(worst,gap)
    require(not +expected,"incomplete jack probes")
    return dict(samples=len(rows),links=total,max_mm=worst)


def equipment_readings(scene,record,paths,steps,native,audit):
    """Match all live and offline samples of the magazine and finishing head."""
    from math import cos,sin,hypot
    phase=physics_review.phase
    g=scene["geom"]
    inventory=read(native/"magazines.json")
    film=read(native/"finishing.json")
    evidence=jack_readings(record,paths,read(native/"supports.json"),audit)
    count=0
    worst=0
    issues=[r[0] for r in record["stock"] if r[2]=="ISSUE"]
    each=scene["sec"]["emptyLot"]
    capacity=each+g["sparePallets"]
    def pos(key,t,default):
        path=paths.get(key)
        return path.position(t) if path and path.starts[0]<=t else default
    def same_times(key,rows):
        expected=[p[0] for p in steps if p[1]==key]
        require(expected==[p[0] for p in rows],f"missing {key} snapshots")
    same_times("SPLIT",inventory)
    for t,label,left,right,items in inventory:
        leg=active(paths,"SPLIT",t)
        require(leg and leg.kind==label,f"magazine timing {t}")
        dx,y,z=leg.position(t)
        err=max(error_mm(left,[g["magFirst"]-dx,y,z]),error_mm(right,[g["magFirst"]+dx,y,z]))
        require([k for k,_ in items]==list(range(bisect_right(issues,t),capacity)),f"empty pallet loss {t}")
        for j,xyz in items:
            index=j//each
            a,b,c=pos(f"MAG{index}",t,(g["magFirst"]+index*g["magPitch"],g["magY"],g["conveyor"]))
            err=max(err,error_mm(xyz,pos(f"E{j}",t,(a,b,c+j%each*150))))
            count+=1
        require(err<.001,f"dispenser group mismatch {t} {err}")
        worst=max(worst,err)
    same_times("FILM",film)
    tags=webs=0
    finish={r[0]:r[3] for r in record["ops"] if r[1]=="FILM"}
    for t,key,label,jaw,rot,web,turn,length,tag,fraction in film:
        p=active(paths,"FILM",t)
        require(p and p.kind==label and p.ref==key,f"wrapping phase {t}")
        end=finish[key]
        a,_,z=p.position(t)
        angle=a*pi/500
        require(all(isfinite(q) for q in (rot,turn,length,fraction)) and
                abs(remainder(rot-angle,2*pi))<1e-7,"clamp orientation")
        x,y=g["wrap"]
        c,s=cos(angle),sin(angle)
        d=t-end+8
        near=790+24*(phase(d/.7)-phase((d-1.25)/.75))
        err=error_mm(jaw,[x+228*c-near*s,y+228*s+near*c,z])
        require((web is not None)==(0<length and t<end-6),f"web visibility {t}")
        if label in ("FILM_DOWN","CUT_FILM") or (label=="FILM_UP" and t-p.t0>.01):
            require(web and length>0,f"web missing while dispensing {t}")
        if web:
            require(0<length<2000,"implausible tail length")
            # The free strip cannot tunnel through the wooden cover while it straddles the edge.
            if z-117<g["conveyor"]+150:
                require(z-117>g["conveyor"]+g["underDeck"],"fork slot covered")
                # Centreline with a 1.8 mm half thickness reflected as a larger exclusion box.
                a0,b0=-length*.5,length*.5
                for centre,direction,span in ((web[0]-x,cos(turn),501.8),(web[1]-y,sin(turn),601.8)):
                    if abs(direction)<1e-10:
                        if abs(centre)>span:a0,b0=1.,0.
                    else:
                        q0,q1=sorted(((-span-centre)/direction,(span-centre)/direction))
                        a0,b0=max(a0,q0),min(b0,q1)
                require(a0>=b0-1e-6,f"film through pallet {t} {key}")
            start=[web[0]-length*.5*cos(turn),web[1]-length*.5*sin(turn),web[2]]
            if d<=1:
                err=max(err,error_mm(start,[x+244*c-814*s,y+244*s+814*c,z]))
            else:
                require(hypot(start[0]-x,start[1]-y)<860 and abs(start[2]-z)<.001,"detached film tail")
            webs+=1
        require((tag is not None)==(d>=0), f"label visibility {t}")
        if tag:
            w=max(.001,phase(d))
            stop=paths["LABEL"].position(end-4)
            xx,yy,zz=paths["LABEL"].position(t)
            target=stop if t>=end-3 else (xx,min(stop[1],yy+1),zz)
            err=max(err,error_mm(tag,target),abs(w-fraction))
            tags+=1
        require(err<.001,f"nip or label mismatch {t} {key} {err}")
        worst=max(worst,err)
    return dict(supports=evidence,magazine_states=len(inventory),visible_empty_pallets=count,
                wrapping_states=len(film),visible_webs=webs,labels=tags,max_mm=worst)


def check_run(folder, name, scene, canonical=None):
    run=folder.name
    experiment="Audit" if name=="AuditAgain" else name
    require(re.fullmatch(r"RUN_\d{8}_\d{6}_[a-z]+",run) and run.endswith("_"+experiment.lower()),"unexpected batch name")
    log=read(folder/"manifest.json")
    require(log["run_id"]==run and log["scenario"]==experiment and log["status"]=="SUCCESS" and log["exit_code"]==0,
            f"native execution not confirmed {name}")
    require(log["environment"]["version"]==BUILD and log["authority"]=="SIMULATION_ONLY"
            and not log["production"] and not log["optimization"],"engine edition or research boundary")
    for rel,checksum in log["outputs"].items():
        p=(folder/rel).resolve()
        require(p.is_relative_to(folder.resolve()) and p.is_file() and digest(p)==checksum, f"archive hash {run} {rel}")
    for src in SOURCES:
        rel=src.relative_to(ROOT).as_posix()
        require(log["source_hashes"][rel]==digest(src)==digest(folder/"source"/rel),f"source changed {rel}")
    require(digest(folder/(MODEL+".alp"))==log["model_sha256"] and log["config_hash"]==digest(HERE/"scene.json"),"model fingerprint")
    native=folder/log["native"]
    require(native.parent==folder and native.name.startswith("LY_"+experiment+"_"),"unexpected native output")
    engine=(native/"engine.txt").read_text("utf8").splitlines()
    require(engine[:3]==["com.anylogic.engine.Engine",experiment,"linyi_automated_hub.Main"],"not a PLE run")
    require(not list(native.glob("*failure.txt")) and read(native/"parameters.json")==scene,"native input or failure")
    ids=[c["id"] for c in scene["cases"]] if experiment=="Audit" else ["SAFETY" if name=="BlockedBay" else "NORMAL"]
    wanted=[u+".json" for u in ids]+["engine.txt","parameters.json","complete.txt","frames.json","clock.json","contact.json","actuators.json","magazines.json","finishing.json","supports.json"]
    for file in wanted:
        require(log["outputs"][native.name+"/"+file]==digest(native/file),f"unsealed {file}")
    if canonical:
        frozen,model=canonical
        require(model==log["model_sha256"],f"model drift {name}")
        parity=[u+".json" for u in ids]+(["clock.json","actuators.json","contact.json","frames.json","magazines.json","finishing.json","supports.json"] if experiment=="Audit" else [])
        for file in parity:
            require(digest(native/file)==digest(frozen/file), f"replay mismatch {name} {file}")
    records={k:read(native/(k+".json")) for k in ids}
    clock=check_clock(read(native/"clock.json"),list(records.values()))
    check=(native/"complete.txt").read_text("utf8").splitlines()
    require(check==[f"cases={len(ids)}","clock="+str(clock["ticks"]),"last="+str(clock["last_second"])],"bad completion marker")
    frames=read(native/"frames.json")
    raw=read(native/"contact.json")
    selected=records[ids[0]]
    paths=tracks_for(selected)
    if experiment=="Audit":
        require(not frames and ids[0]=="NORMAL","probe mode")
        times=None
        contacts=physics_review.check_native_mesh(scene,selected,raw)
    else:
        times=live_times(experiment,frames)
        if name=="Simulation":
            require(times[-1]==max(q[4] for q in selected["trips"]),"gate close picture is missing")
        contacts=live_contacts(scene,paths,frames,raw)
    steps=read(native/"actuators.json")
    observed=actuators(scene,paths,times,steps)
    detail=equipment_readings(scene,selected,paths,steps,native,experiment=="Audit")
    return dict(name=name,run=run,experiment=experiment,model=log["model_sha256"],clock=clock,ledgers=ids,
                native=native.name,engine=engine,frames=len(frames),contacts=contacts,actuators=observed,detail=detail,
                checked_hashes=len(log["outputs"]),manifest_sha256=digest(folder/"manifest.json"))


def native_check(acceptance):
    scene=read(HERE/"scene.json")
    validate(scene)
    selection=read(acceptance/"原生运行选择.json")
    require(set(selection)==set(SCHEDULE)|{"Audit","AuditAgain"} and len(set(selection.values()))==len(selection),
            "11 independent trials required")
    checks={}
    reference=None
    for key in ("Audit","AuditAgain",*SCHEDULE):
        path=RUNS/selection[key]
        require(path.parent==RUNS,"batch outside research area")
        row=checks[key]=check_run(path,key,scene,reference)
        if reference is None:
            reference=(path/row["native"],row["model"])
        print(key, "clock",row["clock"]["ticks"], "frames",row["frames"], "contacts",row["contacts"]["samples"],
              "actuators",row["actuators"]["samples"],flush=True)
    return scene,reference[0],dict(status="PASS",experiments=checks,model_sha256=reference[1],
                                    source="SYNTHETIC_TRAINING",frozen_manifest_sha256=digest(PRIOR),
                                    scene_sha256=digest(HERE/"scene.json"),optimization=False,production=False)


def audit(acceptance,destination):
    def dump(name,value):
        (destination/name).write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2)+"\n",encoding="utf-8")
    scene,authoritative,checks=native_check(acceptance)
    dump("native.json", checks)
    dump("equipment.json",layout_review.review(scene))
    records={q["id"]:read(authoritative/(q["id"]+".json")) for q in scene["cases"]}
    outcomes={k:ledger_review.review(scene,v) for k,v in records.items()}
    dump("business.json",dict(results=outcomes,checks=ledger_review.cases_match(records,outcomes)))
    # The cost, age and highway-only perturbations have identical in-warehouse physical movements.
    # Reuse proofs only for exactly equal serialized inputs and document all aliases.
    physical={}
    unique={}
    from hashlib import sha256
    for k,record in records.items():
        payload={x:record[x] for x in ("legs","couplings","holds","drives","stock","cut")}
        fingerprint=sha256(json.dumps(payload,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        entry=dict(motion_sha256=fingerprint,scenario=k)
        # The two end-to-end reviewers also check identifiers and reservations outside this subledger.
        entry["wrapping"]=layout_review.film_courses(scene,record)
        entry["handling"]=physics_review.review(scene,record)
        entry["conveyors"]=line_review.review(scene,record)
        if fingerprint not in unique:
            unique[fingerprint]=k
            entry["components"]=rotary_review.review(scene,record)
            for level in ("low_detail","high_detail"):
                require(entry["components"][level]["unresolved_rotary_pairs"]==0,
                        f"{level} unresolved rotary sweeps")
        else:
            entry["components_same_as"]=unique[fingerprint]
        require(not physics_review.empty_fork_witnesses(scene,record), "unladen fork strikes staged pallet")
        physical[k]=entry
        print(k, "mechanical evidence",fingerprint[:12],flush=True)
        dump("mechanical.json",physical)
    return dict(status="PASS",ledgers=len(records),distinct_motion=len(unique),trials=len(checks["experiments"]),
                simulation_only=True,source=checks["source"],model_sha256=checks["model_sha256"])


if __name__=="__main__":
    import argparse
    cmd=argparse.ArgumentParser(description="Verify completed LY-AUTO runs. Does not launch AnyLogic.")
    cmd.add_argument("acceptance",type=Path)
    cmd.add_argument("destination",type=Path)
    args=cmd.parse_args()
    args.destination.mkdir(parents=True,exist_ok=False)
    print(json.dumps(audit(args.acceptance,args.destination),indent=2))
