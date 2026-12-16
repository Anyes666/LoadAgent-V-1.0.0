"""Run isolated synthetic carton-coordinate regressions with python -m experiments.linyi_cargo_fit.center_probe FOLDER."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

from experiments.linyi_automation import line_review as line, rotary_review as rotary
from .inputs import AUTO, HERE, check, digest, read

# Dimensions are (length along y, width along x, height). Expected signed errors
# are Java minus the independent auditor, in mm: (box x, box y, press-face y).
CASES = (
    ("no_difference", (400, 370, 260), (0, 0, 0)),
    ("grasp_x_only", (400, 371, 260), (0.5, 0, 0)),
    ("label_only", (399, 370, 260), (0, 0, 0.5)),
    ("grasp_x_and_label", (399, 371, 260), (0.5, 0, 0.5)),
    ("grasp_y_and_label", (451, 370, 260), (0, 0.5, 1)),
    ("grasp_xy_and_label", (451, 371, 260), (0.5, 0.5, 1)),
)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def review(checker, expected_error, *args):
    try:
        metrics = checker(*args)
    except ValueError as exc:
        if str(exc) != expected_error:
            raise
        return {"passed": False, "reason": str(exc), "expected_pass": False}
    check(expected_error is None, f"{checker.__name__} unexpectedly accepted {expected_error}")
    return {"passed": True, "reason": None, "expected_pass": True, "metrics": metrics}


def review_case(row, spec, scene, models):
    name, dims, (dx, dy, face_dy) = spec
    lot = row["lot"]
    check(row["case"] == name and tuple(lot["article"]) == dims and lot["pieces"] == 1, "native case identity")
    check([op[1] for op in row["ops"]] == ["ISSUE", "ASSEMBLE", "RECYCLE", "FILM"], "native stage coverage")
    key = lot["id"]
    single = {"lots": [lot], "geom": scene["geom"]}
    tracks = line.Tracks(row["legs"])
    box = tracks.paths[key + "#0"]
    check([leg.action for leg in box] == ["LIFT_CASE", "CARRY_CASE", "SET_CASE"], "carton lift and set evidence")
    check(box[0].p1[2] > box[0].p0[2] and box[-1].p0[2] > box[-1].p1[2], "carton lift/set height")
    reference = [line._center(single["geom"], lot, 0, src) for src in (True, False)]
    observed = [box[0].p0, box[-1].p1]
    deltas = [[a-b for a, b in zip(actual, ideal)] for actual, ideal in zip(observed, reference)]
    check(deltas == [[dx, dy, 0], [dx, dy, 0]], f"{name} source/destination centre displacement")

    press = next(part for part in tracks.paths["LABEL"] if part.action == "PRINT_PRESS")
    pallet = tracks.at(key, press.begin)
    carton = rotary._case(lot, 0, pallet)
    face = max(models["press"], key=lambda part: part.y + part.d / 2).placed(press.p0)
    actual_y, ideal_y = face.y + face.d / 2, carton.y - carton.d / 2
    check(actual_y - ideal_y == face_dy, f"{name} label-face displacement")

    grasp = review(line.grasp_checks, f"line source box indexing {key}#0" if dx or dy else None,
                   single, row, tracks)
    label = review(rotary.label_contact, f"rotary label face fails to contact carton {key}" if face_dy else None,
                   single, row, tracks, models)
    if grasp["passed"]:
        check(grasp["metrics"]["vacuum_cases"] == 1, "empty grasp validation")
    if label["passed"]:
        check(label["metrics"]["label_cycles"] == 1, "empty label validation")
    return dict(case=name, article_mm=list(dims), grasp=grasp, label=label,
                source_java_mm=observed[0], source_review_mm=reference[0], source_delta_mm=deltas[0],
                destination_java_mm=observed[1], destination_review_mm=reference[1], destination_delta_mm=deltas[1],
                native_press_face_y_mm=actual_y, review_carton_face_y_mm=ideal_y, label_delta_y_mm=actual_y-ideal_y,
                expected_delta_mm=dict(grasp_xy=[dx, dy], label_y=face_dy),
                stage_durations_s={op[1]: op[3] - op[2] for op in row["ops"]})


def run_probes(folder: Path) -> dict:
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    jars = [Path.home() / ".m2/repository/com/fasterxml/jackson/core" /
            f"jackson-{name}/2.15.4/jackson-{name}-2.15.4.jar" for name in ("annotations", "core", "databind")]
    check(all(jar.is_file() for jar in jars), "local Jackson 2.15.4 unavailable")
    native, driver, fixture = AUTO / "Facility.java.txt", HERE / "CenterProbe.java.txt", AUTO / "scene.json"
    java = folder / "CenterProbe.java"
    java.write_text("public class CenterProbe {\n" + native.read_text(encoding="utf-8-sig") + "\n" +
                    driver.read_text(encoding="utf-8") + "\n}\n", encoding="utf-8")
    write_json(folder / "cases.json", [dict(case=name, article_mm=dims) for name, dims, _ in CASES])
    cp = os.pathsep.join([str(jar) for jar in jars] + ["."])
    subprocess.run(["javac", "-encoding", "UTF-8", "-cp", cp, java.name], cwd=folder, check=True, timeout=60)
    subprocess.run(["java", "-cp", cp, "CenterProbe", str(fixture), "cases.json", "native_traces.json"],
                   cwd=folder, check=True, timeout=60)
    scene = read(fixture)
    models = {"press": rotary._parts(rotary.templates(scene, False)["press"], "press")}
    rows = read(folder / "native_traces.json")
    check(len(rows) == len(CASES), "native probe count")
    result = dict(source="SYNTHETIC_TRAINING_VARIANTS", scope="single carton, isolated ISSUE through FILM",
                  enterprise_runs=0, full_scene_runs=0, trace_file="native_traces.json",
                  sha256={p.name: digest(p) for p in [native, driver, fixture, Path(line.__file__),
                          Path(rotary.__file__), Path(__file__), folder / "cases.json", folder / "native_traces.json", *jars]},
                  cases=[review_case(row, spec, scene, models) for row, spec in zip(rows, CASES)])
    write_json(folder / "center_probe.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    result = run_probes(args.folder)
    print(f"{len(result['cases'])} synthetic cases verified in {args.folder}")
