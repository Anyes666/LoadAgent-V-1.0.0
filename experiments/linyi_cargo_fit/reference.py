"""Replay the exact teaching kernel, not AnyLogic UI. Never send a waybill to the kernel."""
from __future__ import annotations
import csv
import os
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from experiments.linyi_automation import rotary_review as rotary
from experiments.linyi_automation.line_review import Tracks
from .inputs import AUTO, CONTRACT, HERE, ROOT, check, digest, read

# Variable services are bundled by recorded pallet, never mixed into a fictitious fastest path.
MOTION = ("ADMIT", "FEED", "CELL", "CART", "TRANSFER", "POSITION", "PRESENT", "LOAD")
SHARED = ("CHECKIN", "BACK", "PREPARE", "SECURE", "EXIT")
FIXED = ("DWS", "ISSUE", "ASSEMBLE", "RECYCLE", "FILM", "RELEASE")


def services(n, ready=False):
    check(isinstance(n, int) and n > 0, "invalid unit quantity")
    result = {"DWS": 22 + 2*n, "RELEASE": 12 if ready else 19}
    if not ready:
        result.update(ISSUE=21, ASSEMBLE=15*n+4, RECYCLE=34, FILM=67)
    return result


def wrapper(total_height):
    return 0 <= total_height-117-236 <= 3*234


def press_error(d):
    """Java floor offsets versus rotary_review._case half-mm ideal contact along y."""
    rows = 1200//d
    check(rows >= 1, "non-placeable carton")
    return ((rows-1)*d % 2 + d % 2) / 2


def execute_native(out):
    folder = Path.home() / ".m2/repository/com/fasterxml/jackson/core"
    files = [folder / f"jackson-{name}/2.15.4/jackson-{name}-2.15.4.jar"
             for name in ("annotations", "core", "databind")]
    check(all(f.is_file() for f in files), "local Jackson 2.15.4 unavailable")
    native = (AUTO / "Facility.java.txt").read_text(encoding="utf-8-sig")
    code = "public class Probe {\n" + native + "\n" + (HERE / "Probe.java.txt").read_text(encoding="utf-8") + "\n}\n"
    out.mkdir(exist_ok=False)
    (out / "Probe.java").write_text(code, encoding="utf-8")
    cp = os.pathsep.join([str(x) for x in files] + ["."])
    def run(*argv):
        result = subprocess.run(argv, cwd=out, timeout=90, capture_output=True, text=True, errors="replace")
        if result.returncode:
            # Only a synthetic fixture is supplied. Record compiler line numbers, not user paths.
            raise ValueError("native " + argv[0] + " " + result.stderr.replace(str(out),".")[:500])
        return (result.stdout or result.stderr).strip()
    meta = {"javac": run("javac", "-version"), "java": run("java", "-version").splitlines()[0],
            "dependencies": {x.name: digest(x) for x in files}, "kernel": digest(AUTO / "Facility.java.txt")}
    run("javac", "-encoding", "UTF-8", "-cp", cp, "Probe.java")
    run("java", "-cp", cp, "Probe", str(AUTO / "scene.json"), "normal.json", "film.json")
    ref = read(ROOT / CONTRACT["paper"] / "source/NORMAL.json")
    output = read(out / "normal.json")
    check(output == ref, "native output drift")
    meta.update(equal_normal=True, anylogic_ui_rerun=False, react_rerun=False, enterprise_kernel_runs=0,
                normal_records={k: len(v) for k, v in output.items() if isinstance(v, list)})
    return meta, output, read(out / "film.json")


def confirm_probes(scene, output, rows):
    models = {k: rotary._parts(v, k) for k, v in rotary.templates(scene, False).items()}
    reference = rotary.label_contact(scene, output, Tracks(output["legs"]), models)
    check(reference["label_cycles"] == 34, "label reference")
    results = []
    for row in rows:
        d,w,h = row["article"]
        check(wrapper(150+h) == row["accepted"], "native span mismatch")
        record = dict(d=d,w=w,h=h,total_mm=150+h,film=row["accepted"],error_mm=None,contact=None)
        if row["accepted"]:
            check(row["film_s"] == 67, "film service mismatch")
            leg = next(x for x in row["legs"] if x[9] == "PRINT_PRESS")
            error = leg[4] - (scene["geom"]["wrap"][1] - (1200//d)*d/2)
            check(error == press_error(d), "press target mismatch")
            # Evaluate actual native paths against the unchanged rotary contact verifier.
            fake = dict(scene["lots"][0], pieces=1, article=[d,w,h], tiers=1, envelope=[1000,1200,h+150])
            trace = {"ops":[[fake["id"], "FILM", 0, row["film_s"]]], "legs":row["legs"]}
            contact = True
            try:
                rotary.label_contact({"lots":[fake], "geom":scene["geom"]}, trace, Tracks(row["legs"]), models)
            except ValueError as exc:
                if "fails to contact carton" not in str(exc):
                    raise
                contact = False
            check(contact == (error == 0), "native contact mismatch")
            record.update(error_mm=error, contact=contact)
        results.append(record)
    check([r["film"] for r in results[:4]] == [False,True,True,False], "missing height boundary")
    check({r["error_mm"] for r in results} == {None,0,0.5,1}, "press controls")
    return dict(archived_label=reference, probes=results)


def confirm_reference(scene, ledger):
    check(scene["version"] == "LY-AUTO-2.0" and not any(scene[k] for k in ("production","optimization","realRelease"))
          and scene["source"] == "SYNTHETIC_TRAINING" and not ledger["release"]
          and scene["geom"]["slotLimit"] == 7 and not scene["rules"]["split"], "wrong reference")
    raw = defaultdict(list)
    per_lot = defaultdict(dict)
    for actor, task, begin, end, *_, tag in ledger["ops"]:
        key = tag if task in ("POSITION","PRESENT","LOAD") else actor
        raw[task].append(end-begin)
        check(task not in per_lot[key], "repeated operation")
        per_lot[key][task] = end-begin
    out = {task: dict(n=len(values),min_s=min(values),max_s=max(values),sum_s=sum(values))
           for task, values in raw.items()}
    with (ROOT / CONTRACT["paper"] / "data/steps.csv").open(encoding="utf-8-sig") as f:
        saved = {r["step"]: {k:int(r[k]) for k in ("n","min_s","max_s","sum_s")} for r in csv.DictReader(f)}
    check(saved == out, "duration ledger changed")
    moves = defaultdict(list)
    workings = Counter()
    for lot in scene["lots"]:
        op = per_lot[lot["id"]]
        path = "PREPALLET" if lot["full"] else "PACK"
        model = services(lot["pieces"], lot["full"])
        check({k:v for k,v in op.items() if k in FIXED} == model, "per-unit service mismatch")
        moves[path].append(sum(op[k] for k in MOTION))
        workings[path] += sum(model.values())
    check(len(moves["PACK"]) == 34 and len(moves["PREPALLET"]) == 12, "training path counts")
    ranges = {path:{"n":len(v), "min_s":min(v), "max_s":max(v), "sum_s":sum(v),
                    "fixed_sum_s":workings[path]} for path,v in moves.items()}
    return dict(steps=out, motion=ranges, included_motion=list(MOTION), fixed=list(FIXED),
                per_vehicle={k:out[k]["min_s"] for k in SHARED},
                stock=scene["sec"]["emptyLot"]+scene["geom"]["sparePallets"],
                single_shift_s=ledger["cut"], interpretation="service demand only, no schedule or elapsed time")
