"""Independent single-layer, one-pallet, one-truck teaching gauges, in mm / s / g."""
from __future__ import annotations

import gzip
import json
import math
import os
import subprocess
from collections import Counter
from pathlib import Path
from types import FunctionType

from experiments.linyi_automation import (
    accounting, building, layout_review, ledger_review, line_review as line,
    physics_review as physics, rotary_review as rotary,
)
from experiments.linyi_cargo_evidence import unit_probe as unit
from experiments.linyi_cargo_fit import center_probe
from experiments.linyi_cargo_fit.inputs import AUTO, check, digest
from experiments.linyi_warehouse import precision

DRIVER = Path(__file__).with_name("ChainProbe.java.txt")
BOX_G = 10_000
SUPPORT_MM = {"cart": (314, 484), "side_forks": (500, 337.5),
              "front_forks": (287.5, 553), "nest": (500, 552.5)}
UNIT_STAGES = ("REGISTER", "ADMIT", "DWS", "FEED", "CELL", *unit.STAGES,
               "RELEASE", "CART", "TRANSFER", "RETURN")
TRUCK_STAGES = ("BOOK", "TRAVEL_IN", "CHECKIN", "BACK", "PREPARE", "POSITION",
                "PRESENT", "LOAD", "SECURE", "EXIT", "ROAD", "STOP_WAIT", "UNLOAD", "RECEIPT")


def _dimensions(article_mm, n):
    d, w, h = article_mm
    check(all(type(v) is int and v > 0 for v in (d, w, h, n)), "positive integer dimensions/count required")
    check(h <= 2**31 - 1 - 3000, "height exceeds Java coordinate range")
    check(n <= 9 and n <= (1200//d)*(1000//w), "requires 1 to 9 cartons within one layer")


def support_margins(article_mm: list[int], masses_g: list[int], tare_g: int = 27_000) -> dict:
    """Static projection in the pallet frame. Mass index j is destination carton j."""
    _dimensions(article_mm, len(masses_g))
    check(all(type(v) is int and v > 0 for v in masses_g) and type(tare_g) is int and tare_g >= 0,
          "positive integer carton masses and nonnegative centred tare required")
    d, w, _ = article_mm
    cols, rows = 1000//w, 1200//d
    # Twice the first moments keep the strict boundary decision exact at half-mm centres.
    mx = sum(m*(2*(j % cols) - (cols-1))*w for j, m in enumerate(masses_g))
    my = sum(m*(2*(j // cols) - (rows-1))*d for j, m in enumerate(masses_g))
    net = sum(masses_g)
    total = net + tare_g
    margins = {name: min(int(2*x)*total-abs(mx), int(2*y)*total-abs(my))/(2*total)
               for name, (x, y) in SUPPORT_MM.items()}
    minimum = min(margins.values())
    return dict(status="PASS" if minimum > 0 else "FAIL", centroid_mm=[mx/(2*total), my/(2*total)],
                margins_mm=margins, min_margin_mm=minimum, net_g=net, tare_g=tare_g, gross_g=total)


def _physics_review():
    """Bind only the four call sites to a private namespace, leaving the imported module intact."""
    scope = dict(vars(physics), carton_position=line._center)
    for fn in (physics.pack_contacts, physics.balance_hypothesis, physics.volumes, physics.review):
        scope[fn.__name__] = FunctionType(fn.__code__, scope, fn.__name__, fn.__defaults__, fn.__closure__)
    return scope["review"]


def _sample(teaching, index, case):
    d, w, h, n = case
    _dimensions((d, w, h), n)
    bay = index % 2
    g, rules = teaching["geom"], teaching["rules"]
    # Keep vehicle geometry and the first teaching position fixed across bays.
    trip = dict(teaching["trips"][0], units=[0], bay=bay)
    net = n*BOX_G
    lot = dict(id="S001.1", order="S001", trip=0, at=0, full=False, review=False,
               article=[d, w, h], pieces=n, tiers=1, envelope=[1000, 1200, 150+h],
               net=net, gross=net+rules["palletG"]+rules["packG"],
               slot=[g["slot"][bay], g["slotY"][0]],
               place=[g["dock"][bay]-g["offset"], 600+g["headGap"]-trip["box"][0], 0])
    order = dict(id=lot["order"], scan=lot["at"], pieces=n, net=net, trip=trip["id"])
    return dict(index=index, lot=lot, trip=trip, order=order)


def _scene(teaching, sample):
    return dict(teaching, lots=[sample["lot"]], trips=[sample["trip"]], orders=[sample["order"]],
                cases=[teaching["cases"][0]])


def _ledger(scene, row):
    # The full-shift manifest validator is inapplicable to an isolated gauge.
    # Audit the actual order, controls, wait coverage, stock and reservations.
    check(row["id"] == "NORMAL" and row["release"] is False and row["cut"] == 28800,
          "unexpected scenario, shift or release")
    scenario = scene["cases"][0]
    by, grouped = ledger_review.timeline(scene, row, scenario)
    result = ledger_review.resources(scene, row, scenario, by, grouped)
    check(result["loaded"] == result["exited"] == 1, "missing one-pallet departure")
    # Do not export the original accounting centroid (integer division).
    return {k: result[k] for k in ("loaded", "exited", "reservations", "op_count", "paths",
                                   "wait_intervals", "last_exit", "capacity_peak")}


def _speed(scene, row):
    # Match the effective Facility drives. ROLLER uses v("feed") in film().
    groups = {
        "belt": "INFEED MERGE RECEIVE INDEX BELT CHAIN",
        "feed": "SORT MAG_FEED TRAY_OUT TRAY_BRIDGE ROLLER OUTFEED PAD_IN",
        "agvEmpty": "FETCH EMPTY WEST_X_BACK PARK", "agvLoaded": "CARRY WEST_X",
        "bridge": "G_SEEK", "craneEmpty": "G_TRAVERSE G_PARK", "craneLoad": "G_CROSS",
        "craneLift": "G_DOWN G_RAISE G_HOIST G_SET G_TOUCH G_UNWEIGHT",
        "forkEmpty": "FORK_FETCH", "forkInsert": "INSERT", "forkLoaded": "FORK_CARRY",
        "shift": "SIDE_SHIFT CENTER", "forkDoor": "INSIDE CLEAR_DOOR",
    }
    limits = {action: key for key, names in groups.items() for action in names.split()}
    # Fixed-time actuators have no engineering speed rating in the fixture.
    # Independently verify the native timing and disclose their implied peak.
    sec = scene["sec"]
    durations = {
        1: "TABLE_PRIME TABLE_RESET SPLIT_CONTACT SPLIT_RELEASE SPLIT_RESET LABEL_INDEX LABEL_HOME "
           "CONTACT DISENGAGE FORK_HOME",
        2: "SPLIT_IN SPLIT_LIFT SPLIT_OUT STACK_LIFT ENGAGE LIFT_CASE SET_CASE OPEN_GRIP "
           "LABEL_APPROACH LABEL_RETRACT CART_TOUCH ALIGN",
        3: "SPLIT_LOWER STACK_LOWER CARRY_CASE AGV_PICK DECK_HOME FORK_PICK",
        4: "RESET FORK_SET", 5: "DOCK_CLAMP DOCK_RELEASE",
        7: "RETURN_LIFT_UP LIFT_UP LIFT_HOME", 8: "BRIDGE_DEPLOY BRIDGE_CLOSE",
        10: "SHUTTER_OPEN SHUTTER_CLOSE", 16: "TRAILER_OPEN TRAILER_CLOSE", 26: "FILM_UP FILM_DOWN",
    }
    timed = {action: dt for dt, names in durations.items() for action in names.split()}
    for config, names in (("chainLift", "CHAIN_UP CHAIN_DOWN"), ("armHome", "HOME_GRIP"),
                          ("padCycle", "PAD_LOWER PAD_RESET"), ("grasp", "G_CLOSE"),
                          ("openClaws", "G_OPEN"), ("gateCheck", "GATE_CHECK"), ("back", "BACK"),
                          ("dockScan", "PROFILE VERIFY"), ("leave", "EXIT ON_BOARD")):
        timed.update({name: sec[config] for name in names.split()})
    maxima, uncapped, counts = {}, {}, Counter()
    timed_legs = 0
    for raw in row["legs"]:
        leg = physics.read_leg(raw)
        check(all(type(t) is int for t in raw[1:3]) and all(2*v == round(2*v) for v in raw[3:9]),
              f"invalid time or precision grid {leg.key}/{leg.kind}")
        duration = leg.t1-leg.t0
        if leg.kind in timed:
            check(duration == timed[leg.kind], f"timed actuator duration {leg.key}/{leg.kind}")
            timed_legs += 1
        if leg.key == "FILM":
            # Film x is milliturns, not millimetres.
            dist = abs(leg.q[2]-leg.p[2])
            uncapped["film_deg_s"] = max(uncapped.get("film_deg_s", 0),
                                        abs(leg.q[0]-leg.p[0])*0.36/(0.85*duration))
        else:
            dist = math.dist(leg.p, leg.q)
        if not dist:
            continue
        peak = dist/(0.85*duration)
        if leg.kind not in limits:
            check(leg.kind in timed, f"unclassified motion {leg.key}/{leg.kind}")
            uncapped[leg.kind] = max(uncapped.get(leg.kind, 0), peak)
            continue
        group = limits[leg.kind]
        limit = scene["speed"][group]
        check(sum(a != b for a, b in zip(leg.p, leg.q)) == 1 and 100*dist <= 85*duration*limit,
              f"speed or axis {leg.key}/{leg.kind} {peak:g} mm/s > {group} {limit}")
        counts[group] += 1
        maxima[group] = max(maxima.get(group, 0), peak)
    check(set(counts) == set(groups), "missing speed-controlled movement")
    return dict(checked_legs=sum(counts.values()), timed_legs=timed_legs, counts=dict(counts), max_mm_s=maxima,
                limits_mm_s={k: scene["speed"][k] for k in groups},
                unused_speed_fields={k: v for k, v in scene["speed"].items() if k not in groups},
                film_peak_deg_s=uncapped.pop("film_deg_s"), no_independent_cap_mm_s=uncapped)


def _relay(scene, row):
    """Check the exact contact chain, including links not consumed by physics.review."""
    lot, trip, g = scene["lots"][0], scene["trips"][0], scene["geom"]
    key, bay = lot["id"], trip["bay"]
    tracks = line.Tracks(row["legs"])
    for actor in tracks.paths:
        tracks.continuous(actor)
    links = row["couplings"]
    expected = ["BOTTOM"] + ["VACUUM"]*lot["pieces"] + ["RECYCLE", "CART", "INBOUND",
                                                        "OUTBOUND", "LOAD", "EXIT"]
    check([c[6] for c in links] == expected, "missing, duplicate or out-of-order attachment")
    tray = key+"/tray"
    for actor, actions in (
        (tray, "SCAN_SLOT INFEED CHAIN_DOWN MERGE RECEIVE INDEX BELT CHAIN_UP CHAIN CHAIN_DOWN "
               "BELT CHAIN_UP CHAIN SORT CHAIN_DOWN SORT CHAIN_UP SORT CHAIN_DOWN TRAY_OUT "
               "RETURN_LIFT_UP TRAY_BRIDGE"),
        (key, "MAG_HOLD CHAIN_UP MAG_FEED CHAIN_DOWN MAG_LOCATE STACK ROLLER WRAP OUTFEED "
              "CHAIN_UP PAD_IN PAD_STOP PAD_LOWER AGV_PICK CARRY CARRY WEST_X CARRY CARRY "
              "CART_BRAKE G_HOIST G_CROSS G_SET G_HOIST G_CROSS G_SET FORK_PICK FORK_CARRY "
              "SIDE_SHIFT INSIDE FORK_SET ON_BOARD"),
        (trip["id"], "GATE_CHECK BACK EXIT"),
    ):
        check([s.action for s in tracks.paths[actor]] == actions.split(), f"{actor} incomplete motion sequence")
    for actor, move, tool, src, dest, link in (
        (key, "CHAIN_UP", f'L{g["magFirst"]}.{g["magY"]}', "EMPTY0", "NEST", links[0]),
        (tray, "RETURN_LIFT_UP", "TRAY_LIFT", "RETURN_ROLLERS", "OVERPASS", links[-6]),
    ):
        span = next(s for s in tracks.paths[actor] if s.action == move)
        check(link[:6] == [actor, tool, span.begin, span.end, src, dest], f"{actor} {move} wrong carrier")
        line.prove_relation(tracks, actor, tool, span.begin, span.end, (0, 0, 0))
    for j, link in enumerate(links[1:1+lot["pieces"]]):
        check(link[0] == f"{key}#{j}", "carton pickup order")
    cart, into, out, fork, exit_link = links[-5:]
    check(all(c[0] == key for c in links[-5:]), "carrier references a different pallet")
    drop, = [s for s in tracks.paths[key] if s.action == "PAD_LOWER"]
    check(drop.end <= cart[2] < cart[3] == into[2] < into[3] < out[2] < out[3] < fork[2]
          < fork[3] < exit_link[2] < exit_link[3], "unseated transfer or reversed handoff")
    onboard, = [s for s in tracks.paths[key] if s.action == "ON_BOARD"]
    departure, = [s for s in tracks.paths[trip["id"]] if s.action == "EXIT"]
    check(onboard.begin == departure.begin == exit_link[2] and onboard.end == departure.end == exit_link[3]
          and onboard.ref == trip["id"] and departure.p1 == (g["dock"][bay], g["gateY"], 0),
          "truck exit or onboard interval")
    offset = (lot["place"][0]-g["dock"][bay], lot["place"][1], 0)
    samples = line.prove_relation(tracks, key, trip["id"], fork[3], exit_link[3], offset)
    return dict(sequence=expected, staged_s=out[2]-into[3], landing_s=fork[2]-out[3],
                truck_offset_mm=list(offset), truck_sync_samples=samples, exit_s=exit_link[3],
                supports=[[name, left, right] for name, left, right in (
                    ("PAD", drop.begin, cart[2]), (cart[1], cart[2], cart[3]),
                    (into[1], into[2], into[3]), ("B"+key, into[3], out[2]),
                    (out[1], out[2], out[3]), (out[5], out[3], fork[2]),
                    (fork[1], fork[2], fork[3]), (trip["id"], fork[3], exit_link[3]))])


def _audit(available, fn, *args):
    try:
        return unit._review(available, fn, *args)
    except (KeyError, IndexError, TypeError, StopIteration) as exc:
        return dict(status="FAIL", reason=f"incomplete {fn.__name__}: {exc!r}", metrics=None)


def _case(teaching, sample, row):
    check(row["sample"] == sample, "native case mismatch")
    scene = _scene(teaching, sample)
    lot, trip = sample["lot"], sample["trip"]
    spec = dict(article_mm=lot["article"], pieces=lot["pieces"])
    done = [op for op in row["ops"] if op[3] <= row["clock_s"]]
    completed = [op[1] for op in done if op[0] == lot["id"]]
    vehicle = [op[1] for op in done if op[0] == trip["id"]]
    full = ("reason" not in row and tuple(completed) == UNIT_STAGES and tuple(vehicle) == TRUCK_STAGES
            and row["unit_state"] == "CYCLE_DONE" and row["truck_state"] == "DONE")
    native = dict(status="PASS" if full else "FAIL", completed=completed, truck_completed=vehicle,
                  failed_stage=None if full else row["unit_state"] if row["unit_state"] != "CYCLE_DONE"
                  else row["truck_state"], reason=row.get("reason"),
                  stage_durations_s={op[1]: op[3]-op[2] for op in done})
    # Reuse the four-stage audit against the original coordinates. Only the list
    # of operations is scoped, so even a failed FILM attempt leaves visible legs.
    subset = dict(lot=lot, ops=[op for op in done if op[1] in unit.STAGES],
                  legs=row["legs"], couplings=row["couplings"])
    subset["completed"] = [op[1] for op in subset["ops"]]
    if len(subset["completed"]) < len(unit.STAGES):
        subset.update(failed_stage=unit.STAGES[len(subset["completed"])],
                      reason=native["reason"] or "incomplete stages")
    models = {k: rotary._parts(parts, k) for k, parts in rotary.templates(scene, False).items()}
    cups = [part for part in models["vacuum"] if part.z == 0]
    check(len(cups) == 4, "expected four vacuum cup lips")
    fixed = rotary.Obstacles(rotary._parts(rotary.building(scene, False), "fixed"))
    upstream = unit._case(subset, spec, scene["geom"], models, fixed, cups)
    checks = upstream["checks"]
    for name, fn in (("ledger", _ledger), ("speed", _speed), ("relay", _relay),
                     ("conveyors", line.review), ("mechanics", _physics_review()),
                     ("components", rotary.review)):
        checks[name] = _audit(full, fn, scene, row)
    static = support_margins(lot["article"], [BOX_G]*lot["pieces"], lot["gross"]-lot["net"])
    passed = (full and upstream["status"] == static["status"] == "PASS"
              and all(r["status"] == "PASS" for r in checks.values()))
    return dict(**spec, index=sample["index"], bay=trip["bay"], status="PASS" if passed else "FAIL",
                checks=checks, native=native, static_balance=static, piece_results=upstream["piece_results"],
                label_delta_y_mm=upstream["label_delta_y_mm"])


def probe(out: Path, cases: list[tuple[int, int, int, int]]) -> dict:
    """Run new, isolated gauges of (depth, width, height, count). No AnyLogic or optimizer."""
    fixture = AUTO/"scene.json"
    teaching = json.loads(precision._frozen(fixture))
    check(teaching["cases"][0]["id"] == "NORMAL", "expected normal teaching case")
    samples = [_sample(teaching, i, case) for i, case in enumerate(cases)]
    check(bool(samples), "no gauges supplied")
    kernel = precision.source()
    jars = [Path.home()/".m2/repository/com/fasterxml/jackson/core"/
            f"jackson-{name}/2.15.4/jackson-{name}-2.15.4.jar" for name in ("annotations", "core", "databind")]
    check(all(jar.is_file() for jar in jars), "local Jackson 2.15.4 unavailable")
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    java, inputs, traces = out/"ChainProbe.java", out/"cases.json", out/"native_traces.jsonl.gz"
    java.write_text("public class ChainProbe {\n"+kernel+"\n"+DRIVER.read_text(encoding="utf-8-sig")+"\n}\n",
                    encoding="utf-8", newline="\n")
    center_probe.write_json(inputs, samples)
    cp = os.pathsep.join([str(jar) for jar in jars]+["."])
    subprocess.run(["javac", "-encoding", "UTF-8", "-cp", cp, java.name], cwd=out, check=True, timeout=60)
    subprocess.run(["java", "-cp", cp, "ChainProbe", str(fixture), inputs.name, traces.name],
                   cwd=out, check=True, timeout=90)
    with gzip.open(traces, "rt", encoding="utf-8") as stream:
        results = [_case(teaching, sample, json.loads(row))
                   for sample, row in zip(samples, stream, strict=True)]
    modules = [precision, unit, center_probe, line, physics, ledger_review, accounting, rotary,
               layout_review, building]
    files = [AUTO/"Facility.java.txt", AUTO/"hall.py", AUTO/"machines.py", fixture, precision.TRACE,
             Path(__file__), *(Path(m.__file__) for m in modules), DRIVER, java, inputs, traces, *jars]
    passed = sum(r["status"] == "PASS" for r in results)
    summary = dict(source="SYNTHETIC_MODEL_CHAIN_GAUGES", enterprise_runs=0, full_scene_runs=0,
                   anylogic_runs=0, optimization=False, real_release=False,
                   scope="One independent single-layer pallet and one teaching truck per gauge. "
                         "REGISTER through EXIT geometry. ROAD through RECEIPT are clocks only.",
                   assumptions=dict(carton_g=BOX_G, centred_tare_g=samples[0]["lot"]["gross"]-samples[0]["lot"]["net"],
                                    bay="N6/N7 alternating, zero-based bay", label_target="carton 1",
                                    centre_formula="line_review._center at half-mm precision"),
                   limits=["Rigid kinematics and static level support only. No dynamic stability, "
                           "material strength, vacuum force, film strength or axle rating.",
                           "No inter-lot competition or combined vehicle loads. No native rendering.",
                           "Only configured speed classes are bounded. Other peaks are reported.",
                           "Rotary sweeps use the original angular, time and rise sampling bounds."],
                   trace_file=traces.name, sha256={f.name: digest(f) for f in files},
                   status="PASS" if passed == len(results) else "FAIL",
                   case_count=len(results), passed=passed, cases=results)
    center_probe.write_json(out/"chain_probe.json", summary)
    return summary
