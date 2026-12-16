"""Fixed, synthetic LOAD probes using the teaching hoist, dock and truck components."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from experiments.linyi_automation import physics_review as physics
from experiments.linyi_cargo_fit.center_probe import write_json
from experiments.linyi_cargo_fit.inputs import AUTO, check, digest
from experiments.linyi_warehouse import clearance, precision

DRIVER = Path(__file__).with_name("DockCycle.java.txt")
REQUESTED = (8950, 7700, 6450, 5200, 3950, 2700, 1450)
REVISED = tuple(d-100 for d in REQUESTED)


def _samples(scene):
    g = scene["geom"]
    # S001.1 was independently shifted 550 mm left in the 6.8 m teaching body.
    yield dict(group="control", index=0, depth_mm=6100, prior_depth_mm=[],
               trip=dict(scene["trips"][0], units=[0]), lot=scene["lots"][0])
    for group, depths in (("requested", REQUESTED), ("revised", REVISED)):
        for bay in (0, 1):
            trip = dict(scene["trips"][1], bay=bay, units=[0])
            check(trip["box"] == [9600, 2450, 3000] and trip["door"] == [2400, 2900],
                  "expected 9.6 m truck body and 2.4 m doorway")
            for i, depth in enumerate(depths):
                lot = dict(id=f"UNIT{i+1}", trip=0, place=[g["dock"][bay], -depth, 0],
                           slot=[g["slot"][bay], 9000], envelope=[1000, 1200, scene["rules"]["maxPalletMm"]])
                yield dict(group=group, index=i, depth_mm=depth, prior_depth_mm=list(depths[:i]), trip=trip, lot=lot)


def _run(out, fixture, samples):
    jars = [Path.home()/".m2/repository/com/fasterxml/jackson/core"/
            f"jackson-{name}/2.15.4/jackson-{name}-2.15.4.jar" for name in ("annotations", "core", "databind")]
    check(all(jar.is_file() for jar in jars), "local Jackson 2.15.4 unavailable")
    cp = os.pathsep.join([str(jar) for jar in jars]+["."])
    java, inputs, raw = out/"DockCycle.java", out/"cases.json", out/"native_traces.jsonl"
    java.write_text("public class DockCycle {\n"+precision.source()+"\n"+DRIVER.read_text(encoding="utf-8-sig")+"\n}\n",
                    encoding="utf-8", newline="\n")
    write_json(inputs, samples)
    subprocess.run(["javac", "-encoding", "UTF-8", "-cp", cp, java.name], cwd=out, check=True, timeout=60)
    subprocess.run(["java", "-cp", cp, "DockCycle", str(fixture), inputs.name, raw.name],
                   cwd=out, check=True, timeout=60)
    return raw, [java, inputs, raw, *jars]


def _travel(distance, speed):
    return (100*abs(distance)+85*speed-1)//(85*speed)


def _motion(scene, row):
    """Reconstruct exact time, position, references and support at each change of direction."""
    sample = row["sample"]
    trip, lot, g, speeds = sample["trip"], sample["lot"], scene["geom"], scene["speed"]
    key, bay = lot["id"], trip["bay"]
    fork = f"F{bay+1}"
    dock, stage, lift = g["dock"][bay], lot["slot"][1], g["forkLift"]
    limit, reach, home = g["insertClearance"], g["forkReach"], g["homeY"]
    x, y = lot["place"][0], -sample["depth_mm"]-g["truckGap"]
    check(lot["place"][1:] == [-sample["depth_mm"], 0], "placement changed")
    shifts, inside = _travel(x-dock, speeds["shift"]), _travel(home-y, speeds["forkDoor"])
    pickup = 2+2+_travel(reach, speeds["forkInsert"])+1+2
    carry = _travel(stage-home, speeds["forkLoaded"])
    total = pickup+3+carry+2*shifts+2*inside+4+1+1+1
    start = (dock, stage+reach, 0)
    route = [
        ("ALIGN", 2, (dock, stage+reach, -limit)), ("PALLET_SCAN", 2, (dock, stage+reach, -limit)),
        ("INSERT", pickup-7, (dock, stage, -limit)), ("CONTACT", 1, (dock, stage, 0)),
        ("FORK_PROVE", 2, (dock, stage, 0)), ("FORK_PICK", 3, (dock, stage, lift)),
        ("FORK_CARRY", carry, (dock, home, lift)), ("SIDE_SHIFT", shifts, (x, home, lift)),
        ("INSIDE", inside, (x, y, lift)), ("FORK_SET", 4, (x, y, 0)),
        ("DEPOSIT_CHECK", 1, (x, y, 0)), ("DISENGAGE", 1, (x, y, -limit)),
        ("CLEAR_DOOR", inside, (x, home, -limit)), ("CENTER", shifts, (dock, home, -limit)),
        ("FORK_HOME", 1, (dock, home, 0)),
    ]
    legs = [physics.read_leg(raw) for raw in row["legs"]]
    f = physics.Track(fork, [p for p in legs if p.key == fork], start)
    pallet = physics.Track(key, [p for p in legs if p.key == key], (dock, stage, 0))
    check(len(legs) == len(f.rows)+len(pallet.rows) and row["duration_s"] == total,
          "unexpected actors or cycle duration")
    check(row["ops"] == [[trip["id"], "LOAD", 0, total, "", -1, 0, key]], "LOAD clock")
    t = 0
    for leg, (kind, duration, target) in zip(f.rows, (p for p in route if p[1]), strict=True):
        check((leg.kind, leg.t0, leg.t1, leg.q, leg.ref) == (kind, t, t+duration, target, key),
              f"fork motion {kind}")
        t += duration
    carried = [p for p in f.rows if pickup <= p.t0 < total-inside-shifts-3]
    seated = carried[-1].t1
    check(row["couplings"] == [[key, fork, pickup, seated, f"LAND{bay+1}", trip["id"], "LOAD"]],
          "unverified pickup or release")
    check([p.kind for p in pallet.rows] == [p.kind for p in carried] and all(p.ref == fork for p in pallet.rows),
          "load references or motion")
    physics.span_matches(pallet.rows, pickup, seated, key)
    physics.fixed(pallet, 0, pickup, (dock, stage, 0), "pickup support")
    paired = physics.paired(pallet, f, pickup, seated)
    physics.fixed(pallet, seated, total, (x, y, 0), "deposit or fork withdrawal")
    check(shifts or total == 28+2*((home-y+509)//510), "centreline timing formula")
    return f, pallet, dict(checked_duration_s=total, pickup_s=pickup, seated_s=seated,
                           one_way_mm=home-y, one_way_s=inside, side_shift_each_s=shifts,
                           support_evaluations=paired, fork_carry_s=carry)


def _geometry(scene, sample, f, pallet, model):
    """Swept translated plant solids. The vehicle is locked, dock deployed and door fully open."""
    g, lot, trip = scene["geom"], sample["lot"], sample["trip"]
    dock = g["dock"][trip["bay"]]
    mouth, end = -g["truckGap"], f.rows[-1].t1
    dims = lot["envelope"]
    cargo = physics.Solid.make("load", pallet.window(0, end), dims, "pallet")
    models = model["templates"]
    moving = []
    for section in ("fork", "liftGuide", "carriage"):
        for j, part in enumerate(models[section]):
            moving.append(physics.Solid.make(f"{section}[{j}]", f.rows, part[3:6], section, part[:3],
                                             pin_x=dock if section != "carriage" else None,
                                             pin_z=0 if section == "fork" else None))
    # The same key points as View.motion. Truck-lip, tail and floors are at z=0.
    def still(name, origin, part):
        return physics.Solid.make(name, [physics.stationary(name, 0, end, origin)],
                                  part[3:6], "fixed", part[:3])

    body = models["truck_"+trip["id"]]
    vehicle = [still(f"truck[{j}]", (dock, mouth, 0), p) for j, p in enumerate(body)]
    access = [still("tail", (dock, 16, 0), [0, 240, -88, 3000, 480, 88])]
    for category, origin in (("level", (dock, mouth, 0)), ("shutter", (dock, 0, 3250)),
                             ("trailerRoll", (dock, mouth, trip["door"][1]))):
        access.extend(still(f"{category}[{j}]", origin, p) for j, p in enumerate(models[category]))
    prior = [still(f"seated[{j}]", (dock, mouth-depth, 0), [0, 0, 0, *dims])
             for j, depth in enumerate(sample["prior_depth_mm"])]
    checks = {}
    hits = []
    for name, obstacles in (("truck", vehicle), ("dock", access), ("prior_pallet", prior)):
        for solid in [cargo, *moving]:
            for obstacle in obstacles:
                try:
                    physics.conflict(solid, obstacle)
                except physics.MechanicalError as exc:
                    hits.append(str(exc))
        checks[name] = (len(moving)+1)*len(obstacles)
    grid = physics.FixedGrid(model["plant"], end)
    checks["plant_narrow"] = sum(grid.check(solid) for solid in [cargo, *moving])
    checks["plant_indexed_pairs"] = grid.indexed_pairs
    checks["fork_and_payload"] = sum(physics.tool_interference(solid, cargo, lot) for solid in moving)
    areas = physics.support_areas(scene, model["plant"], models)
    # Check continuous support through the recessed sill using the actual top faces.
    # Floor, tail, level and truck deck all cover the two tyre paths with no step.
    floors = [still("floor", (0, 0, 0), p) for p in model["plant"] if p[-1] == "floor"]
    bands = sorted(s.extent[1] for s in [*floors, *access, vehicle[0]] if s.extent[2][1] == 0
                   and s.extent[0][0] <= dock-520 and s.extent[0][1] >= dock+520)
    edge = mouth-trip["box"][0]
    for lo, hi in bands:
        if lo <= edge:
            edge = max(edge, hi)
    check(edge >= max(s.extent[1][1] for s in moving), "unsupported floor, dock bridge or truck")
    check(vehicle[0].extent[2][1] == 0 and vehicle[0].extent[1] == (mouth-trip["box"][0], mouth),
          "truck bed position")
    check(min(s.extent[2][0] for s in moving) == 0, "wheel contact")
    # Distance to the nearest actual end component overlapping the load's swept x/z envelope.
    forward = {wall.key: cargo.extent[1][0]-wall.extent[1][1] for wall in vehicle
               if mouth-trip["box"][0] <= wall.extent[1][1] < mouth-trip["box"][0]+200
               and all(min(wall.extent[j][1], cargo.extent[j][1]) >
                       max(wall.extent[j][0], cargo.extent[j][0]) for j in (0, 2))}
    front, rear = min(forward.values()), sample["depth_mm"]-dims[1]/2
    previous = max((s.extent[1][1] for s in prior), default=None)
    prev_gap = cargo.extent[1][0]-previous if prior else None
    tip = min(s.extent[1][0] for s in moving if s.material == "carriage")
    side = trip["door"][0]/2-max(max(abs(x-dock) for x in s.extent[0]) for s in [cargo, *moving])
    top = trip["door"][1]-max(s.extent[2][1] for s in [cargo, *moving])
    meets_50 = min(front, rear) >= 50 and (not prior or prev_gap >= 50)
    # S001.1 is the original 6.8 m timing control, outside the new row contract.
    if not meets_50 and sample["group"] != "control":
        hits.append("end or adjacent pallet gap below 50 mm")
    if sample["group"] == "revised" and min(trip["box"][0]-sample["depth_mm"]-dims[1]/2, rear) < 150:
        hits.append("nominal end allowance below 150 mm")
    if min(side, top) <= 0:
        hits.append("doorway envelope")
    return dict(status="FAIL" if hits else "PASS", collisions_or_violations=hits, checks=checks,
                fork_bearing_area_mm2=areas["F_mm2"], door_side_gap_mm=side, door_top_gap_mm=top,
                nominal_front_gap_mm=trip["box"][0]-sample["depth_mm"]-dims[1]/2,
                front_component_gaps_mm=forward, physical_front_gap_mm=front, rear_gap_mm=rear,
                meets_50_mm=meets_50, prior_count=len(prior),
                prior_pallet_gap_mm=prev_gap, fork_tip_to_prior_mm=tip-previous if prior else None,
                fork_tip_setback_mm=tip-cargo.extent[1][0],
                chassis_to_prior_mm=min(s.extent[1][0] for s in moving if s.material == "fork")-previous
                if prior else None)


def _review(scene, sample, row, models):
    check(sample == row["sample"], "synthetic fixture mismatch")
    f, pallet, timing = _motion(scene, row)
    result = dict(group=sample["group"], index=sample["index"], bay=sample["trip"]["bay"],
                  depth_mm=sample["depth_mm"], duration_s=row["duration_s"], timing=timing)
    for detail, level in ((False, "low_detail"), (True, "high_detail")):
        try:
            result[level] = _geometry(scene, sample, f, pallet, models[detail])
        except physics.MechanicalError as exc:
            result[level] = dict(status="FAIL", reason=str(exc))
    result["status"] = "PASS" if all(result[k]["status"] == "PASS" for k in ("low_detail", "high_detail")) else "FAIL"
    return result


def _group(cases, name):
    selection = [c for c in cases if c["group"] == name]
    first, second = selection[:7], selection[7:]
    check(len(first) == len(second) == 7 and
          all((a["bay"], b["bay"]) == (0, 1) and a["duration_s"] == b["duration_s"] and
              a["depth_mm"] == b["depth_mm"] for a, b in zip(first, second)), "bay geometry timing mismatch")
    for bay in (first, second):
        prefix = True
        for case in bay:
            prefix = prefix and case["status"] == "PASS"
            case["prefix_status"] = "PASS" if prefix else "FAIL"
    passed = sum(case["status"] == "PASS" for case in selection)
    return dict(status="PASS" if passed == len(selection) else "FAIL", passed=passed, case_count=len(selection),
                depth_mm=[c["depth_mm"] for c in first], durations_s=[c["duration_s"] for c in first],
                total_load_s=sum(c["duration_s"] for c in first), cases=selection)


def probe(out: Path) -> dict:
    """Generate raw LOAD legs and independent reviews for the two fixed seven-position rows."""
    fixture = AUTO/"scene.json"
    scene = json.loads(precision._frozen(fixture))
    samples = list(_samples(scene))
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    raw, files = _run(out, fixture, samples)
    models = {detail: clearance.assets(scene, detail) for detail in (False, True)}
    with raw.open(encoding="utf-8") as stream:
        results = [_review(scene, sample, json.loads(row), models)
                   for sample, row in zip(samples, stream, strict=True)]
    files += [fixture, DRIVER, Path(__file__), precision.TRACE, Path(precision.__file__),
              Path(clearance.__file__), Path(physics.__file__), AUTO/"building.py",
              AUTO/"machines.py", AUTO/"hall.py", AUTO/"Facility.java.txt"]
    report = dict(source="SYNTHETIC_DOCK_LOAD_ONLY", anylogic_runs=0, enterprise_runs=0,
                  nominal_end_mm=150, minimum_physical_gap_mm=50, fork_geometry=physics.minimum_geometry(scene["geom"]),
                  unit_height_mm=scene["rules"]["maxPalletMm"], stage_y_mm=9000,
                  case_count=len(results), control=results[0], requested=_group(results, "requested"),
                  revised=_group(results, "revised"), trace_file=raw.name, sha256={f.name: digest(f) for f in files},
                  limits=["Independent LOAD clocks at a deployed bridge and stationary open truck.",
                          "The 6.8 m S001.1 timing control is reported outside the 9.6 m clearance contract.",
                          "Earlier pallets are static full envelopes. Prefix status includes earlier failures.",
                          "Rigid component boxes and bearing geometry only. No rated loads, dynamic stability, "
                          "axle balance, securing, equipment certification or inter-vehicle contention."])
    write_json(out/"dockcycle.json", report)
    return report
