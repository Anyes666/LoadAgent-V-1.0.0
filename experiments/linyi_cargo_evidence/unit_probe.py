"""Isolated Java/Python kinematic gauges for single-layer model cartons, in mm."""
from __future__ import annotations

import gzip
import json
import os
import subprocess
from itertools import combinations
from pathlib import Path

from experiments.linyi_automation import building, layout_review, line_review as line, rotary_review as rotary
from experiments.linyi_cargo_fit import center_probe
from experiments.linyi_cargo_fit.inputs import AUTO, check, digest, read

STAGES = ("ISSUE", "ASSEMBLE", "RECYCLE", "FILM")


def _review(available, function, *args):
    if not available:
        return dict(status="NOT_RUN", reason="Required native stage did not complete.", metrics=None)
    try:
        metrics = function(*args)
    except ValueError as exc:
        return dict(status="FAIL", reason=str(exc), metrics=None)
    return dict(status="PASS", reason=None, metrics=metrics)


def _piece(lot, j, geom, tracks, cups):
    key = lot["id"] + "#" + str(j)
    box = tracks.paths[key]
    check([s.action for s in box] == ["LIFT_CASE", "CARRY_CASE", "SET_CASE"], "carton trace sequence")
    check(box[0].p1[2] > box[0].p0[2] and box[-1].p0[2] > box[-1].p1[2], "carton lift/set direction")
    native_start, native_end = box[0].p0, box[-1].p1
    ideal_start = line._center(geom, lot, lot["pieces"] - 1 - j, True)
    ideal_end = line._center(geom, lot, j, False)
    head_at_pick = tracks.at("GRIP", box[0].begin)
    d, w, h = lot["article"]
    # Each lip must meet the top plane and its whole circular rim must fit in the rectangular top.
    placements = [cup.placed(head_at_pick) for cup in cups]
    centre_agrees = native_start == ideal_start and native_end == ideal_end
    top_gap = max(abs(cup.z - (native_start[2] + h)) for cup in placements)
    edge_margin = min(min(w/2 - abs(cup.x-native_start[0]) - cup.w/2,
                          d/2 - abs(cup.y-native_start[1]) - cup.d/2) for cup in placements)
    relation = _review(True, line.prove_relation, tracks, key, "GRIP", box[0].begin, box[-1].end, (0, 0, -h))
    reasons = []
    if not centre_agrees:
        reasons.append("Native carton position differs from independent source/destination indexing.")
    if top_gap > rotary.EPS or edge_margin < -rotary.EPS:
        reasons.append("Vacuum lip plane or edge exceeds the carton top.")
    if relation["status"] != "PASS":
        reasons.append(relation["reason"])
    return dict(piece=j+1, status="FAIL" if reasons else "PASS", reasons=reasons,
                source_delta_mm=[a-b for a, b in zip(native_start, ideal_start)],
                destination_delta_mm=[a-b for a, b in zip(native_end, ideal_end)],
                attachment=relation, cup_count=len(cups), max_top_gap_mm=top_gap,
                min_rim_edge_margin_mm=edge_margin)


def _carton_clearance(lot, row, tracks):
    """Check complete carton paths, with holds at their observed native pickup and set-down poses."""
    begin, end = next(op[2:4] for op in row["ops"] if op[1] == "ASSEMBLE")
    d, w, h = lot["article"]
    items = []
    for j in range(lot["pieces"]):
        key = lot["id"] + "#" + str(j)
        path = rotary._path(tracks, key, begin, end, tracks.paths[key][0].p0)
        items.append((path, rotary.Box(key, 0, 0, 0, w, d, h)))
    checked = sum(rotary._pair_paths(pa, a, pb, b, begin, end, "cartons penetrate")
                  for (pa, a), (pb, b) in combinations(items, 2))
    return dict(carton_pairs=len(items)*(len(items)-1)//2, overlapping_time_intervals=checked)


def _case(row, spec, geom, models, fixed, cups):
    lot = row["lot"]
    check(lot["article"] == spec["article_mm"] and lot["pieces"] == spec["pieces"], "native case mismatch")
    completed = row["completed"]
    check(completed == list(STAGES[:len(completed)]), "native stage order")
    check([op[1] for op in row["ops"]][:len(completed)] == completed, "missing completed stage")
    full = completed == list(STAGES)
    check(full == ("failed_stage" not in row), "native completion status")
    if not full:
        check(row["failed_stage"] == STAGES[len(completed)] and bool(row["reason"]), "native rejection witness")
    scene = dict(lots=[lot], geom=geom)
    tracks = line.Tracks(row["legs"])
    pack = "ASSEMBLE" in completed
    film = "FILM" in completed
    # During a FILM rejection the kernel can leave a partial conveyor movement.
    # Checks requiring a completed film operation must not consume it as a success.
    checks = {
        "grasp": _review("RECYCLE" in completed, line.grasp_checks, scene, row, tracks),
        "grip_boxes": _review(pack, rotary.grip_boxes, scene, row, tracks, models, fixed),
        "carton_clearance": _review(pack, _carton_clearance, lot, row, tracks),
        "film_courses": _review(film, layout_review.film_courses, scene, row),
        "label": _review(film, rotary.label_contact, scene, row, tracks, models),
        "wrapper_interlock": _review(film, rotary.entry_and_label_interlock, scene, row, tracks, models),
        "tool_fixed": _review(film, rotary.fixed_tools, tracks, fixed, models,
                              max((op[3] for op in row["ops"]), default=0)),
    }
    pieces = []
    if pack:
        for j in range(lot["pieces"]):
            try:
                pieces.append(_piece(lot, j, geom, tracks, cups))
            except ValueError as exc:
                pieces.append(dict(piece=j+1, status="FAIL", reasons=[str(exc)]))
    label_delta = None
    if film:
        presses = [s for s in tracks.paths["LABEL"] if s.action == "PRINT_PRESS"]
        if len(presses) == 1:
            press = presses[0]
            target = rotary._case(lot, 0, tracks.at(lot["id"], press.begin))
            face = max(models["press"], key=lambda p: p.y+p.d/2).placed(press.p0)
            label_delta = face.y+face.d/2 - (target.y-target.d/2)
    passed = full and all(x["status"] == "PASS" for x in checks.values()) and all(
        x["status"] == "PASS" for x in pieces)
    return dict(**spec, status="PASS" if passed else "FAIL", checks=checks, piece_results=pieces,
                label_delta_y_mm=label_delta, native=dict(status="PASS" if full else "FAIL", completed=completed,
                    failed_stage=row.get("failed_stage"), reason=row.get("reason"),
                    stage_durations_s={op[1]: op[3]-op[2] for op in row["ops"] if op[1] in completed}))


def run_probe(out: Path, cases: list[tuple[int, int, int, int]]) -> dict:
    """Create a new batch. Each input is (depth mm, width mm, height mm, carton count)."""
    specs = []
    for d, w, h, n in cases:
        check(all(type(v) is int and v > 0 for v in (d, w, h, n)), "positive integer dimensions/count required")
        check(n <= 9 and n <= (1200//d)*(1000//w), "requires a model gauge of 1 to 9 cartons within one layer")
        specs.append(dict(article_mm=[d, w, h], pieces=n))
    check(bool(specs), "no unit gauges supplied")
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    native, fixture = AUTO/"Facility.java.txt", AUTO/"scene.json"
    driver = Path(__file__).with_name("UnitProbe.java.txt")
    source = out/"UnitProbe.java"
    source.write_text("public class UnitProbe {\n" + native.read_text(encoding="utf-8-sig") + "\n" +
                      driver.read_text(encoding="utf-8") + "\n}\n", encoding="utf-8")
    jars = [Path.home()/".m2/repository/com/fasterxml/jackson/core"/
            f"jackson-{name}/2.15.4/jackson-{name}-2.15.4.jar" for name in ("annotations", "core", "databind")]
    check(all(jar.is_file() for jar in jars), "local Jackson 2.15.4 unavailable")
    cp = os.pathsep.join([str(jar) for jar in jars] + ["."])
    input_file, traces = out/"cases.json", out/"native_traces.jsonl.gz"
    center_probe.write_json(input_file, specs)
    subprocess.run(["javac", "-encoding", "UTF-8", "-cp", cp, source.name], cwd=out, check=True, timeout=60)
    subprocess.run(["java", "-cp", cp, "UnitProbe", str(fixture), input_file.name, traces.name],
                   cwd=out, check=True, timeout=90)
    teaching = read(fixture)
    models = {key: rotary._parts(parts, key) for key, parts in rotary.templates(teaching, False).items()}
    cups = [part for part in models["vacuum"] if part.z == 0]
    check(len(cups) == 4, "expected four vacuum cup lips")
    fixed = rotary.Obstacles(rotary._parts(rotary.building(teaching, False), "fixed"))
    with gzip.open(traces, "rt", encoding="utf-8") as rows:
        results = [_case(json.loads(row), spec, teaching["geom"], models, fixed, cups)
                   for row, spec in zip(rows, specs, strict=True)]
    files = [native, fixture, driver, Path(__file__), Path(center_probe.__file__), Path(line.__file__),
             Path(rotary.__file__), Path(layout_review.__file__), Path(building.__file__), AUTO/"machines.py",
             AUTO/"hall.py", input_file, traces, *jars]
    result = dict(source="SYNTHETIC_MODEL_UNIT_GAUGES", enterprise_runs=0, full_scene_runs=0,
                  scope="isolated ISSUE through FILM; low-detail fixed geometry; rigid kinematics",
                  label_target="one application to carton 1 per unit",
                  mass_or_vacuum_force_tested=False, film_strength_tested=False,
                  trace_file=traces.name, sha256={f.name: digest(f) for f in files},
                  case_count=len(results), passed=sum(r["status"] == "PASS" for r in results), cases=results)
    center_probe.write_json(out/"unit_probe.json", result)
    return result
