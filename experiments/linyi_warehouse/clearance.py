"""Recess the print pedestal cap while retaining the original slides, motions and tolerances."""
from __future__ import annotations

import builtins
import gzip
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import FunctionType, SimpleNamespace

from experiments.linyi_automation import (
    building as base, layout_review as layout, line_review as line,
    physics_review as physics, rotary_review as rotary,
)
from experiments.linyi_cargo_fit.center_probe import write_json
from experiments.linyi_cargo_fit.inputs import AUTO, check, digest, read
from experiments.linyi_warehouse import chain, precision

OLD_CAP = (16200, 19220, 998, 1164, 135, 27)
CAP = (16200, 19192, 998, 1164, 135, 27)
BACK = (16200, 19210, 520, 1160, 100, 478)
RAIL = (16100, 19267, 600, 934, 14, 283)
GEOMETRY = "RECESSED_PRINT_CAP_V1"


def _index(plant, shape):
    matches = [i for i, p in enumerate(plant) if tuple(p[:6]) == shape and p[7] == "structure"]
    check(len(matches) == 1, f"unexpected number of parts for {shape}: {len(matches)}")
    return matches[0]


def building(scene, detail=False):
    """Emit fresh parts. The detailed cap moves, the native low-detail plant gains the same cap."""
    plant = base.building(scene, detail)
    cap = base.row(*CAP, base.NAVY, "structure")
    if detail:
        index = _index(plant, OLD_CAP)
        check(plant[index] == base.row(*OLD_CAP, base.NAVY, "structure"), "unexpected cap finish")
        plant[index] = cap
    else:
        check(not any(tuple(p[:6]) == OLD_CAP for p in plant), "unexpected low-detail cap")
        plant.append(cap)
    _index(plant, CAP)
    return plant


def assets(scene, detail=False):
    return dict(plant=building(scene, detail), plan=base.conveyor_plan(scene),
                templates=base.templates(scene, detail))


def _literal(blocks):
    return 'String.join("",'+','.join(json.dumps(blocks[k:k+12000]) for k in range(0, len(blocks), 12000))+')'


def corrected_project(folder: Path) -> Path:
    """Generate an independent PLE project and the exact low-detail geometry embedded in it."""
    from experiments.linyi_automation import make

    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    project, blocks = folder/(make.MODEL+".alp"), folder/"building.json"
    for target in (project, blocks):
        if target.exists():
            raise FileExistsError(target)
    scene = json.loads(precision._frozen(AUTO/"scene.json"))
    with TemporaryDirectory(dir=folder) as tmp:
        old = precision.corrected_project(Path(tmp))
        original = (Path(tmp)/blocks.name).read_text(encoding="utf-8")
        check(json.loads(original) == base.assets(scene), "precision project plant changed")
        revised = json.dumps(assets(scene), separators=(",", ":"))
        text = precision._replace(old.read_bytes().decode("utf-8"), _literal(original), _literal(revised))
        with blocks.open("xb") as output:
            output.write(revised.encode("utf-8"))
        with project.open("xb") as output:
            output.write(text.encode("utf-8"))
    return project


def _structure(scene, model):
    plant = model["plant"]
    index, rear, track = (_index(plant, shape) for shape in (CAP, BACK, RAIL))
    cap, back, rail = (layout.bounds(plant[i]) for i in (index, rear, track))
    check(cap[2] == back[5] and rail[1] == back[4] and back[0] <= rail[0] < rail[3] <= back[3]
          and back[2] <= rail[2] < rail[5] <= back[5], "unseated rear plate or detached rail")
    def overlap(a, b, axis):
        return min(a[axis+3], b[axis+3]) - max(a[axis], b[axis])
    bearing = [overlap(cap, back, j) for j in (0, 1)]
    check(min(bearing) > 0 and back[0] < CAP[0] < back[3] and back[1] < CAP[1] < back[4],
          "cap has no centred support on the rear plate")
    for i, row in enumerate(plant):
        if i == index:
            continue
        box = layout.bounds(row)
        check(layout.penetration(cap, box) is None, f"print cap penetrates fixed[{i}]")
        if i != rear:
            check(any(overlap(cap, box, axis) < 0 for axis in range(3)), f"unexpected cap contact fixed[{i}]")
    g = scene["geom"]
    stock_gap = cap[1] - (g["magY"] + g["pallet"][1]/2)
    guide_gap = rail[4] - cap[4]
    check(min(stock_gap, guide_gap) > 0, "cap intrudes into guide or magazine stroke")
    return dict(cap_index=index, fixed_parts_tested=len(plant)-1, cap_support_mm=bearing,
                cap_support_mm2=bearing[0]*bearing[1], slide_gap_mm=guide_gap, magazine_gap_mm=stock_gap,
                plate_to_rail_gap_mm=rail[1]-back[4])


def mount_review(scene, ledger):
    """Check every guide pose against its actual supporting rail and both cap positions."""
    result = {}
    for detail, name in ((False, "low_detail"), (True, "high_detail")):
        model = assets(scene, detail)
        result[name] = _structure(scene, model)
    rail = layout.bounds(RAIL)
    parts = rotary._parts(model["templates"]["pressGuide"], "pressGuide")
    guide = parts[0]
    check(19367-guide.d/2 == rail[4] and 19367+guide.d/2 == 19460, "guide or piston detached")
    tracks = line.Tracks(ledger["legs"])
    labels = tracks.paths.get("LABEL", [])
    check(bool(labels), "no applicator trajectory")
    # Every segment interpolates with a single monotone phase. Overlap on each
    # axis is concave, so its minimum occurs at one of the two endpoints.
    widths, heights, legacy, depths = [], [], [], []
    for s in labels:
        path = rotary._translated(s, "GUIDE", y=lambda p: 19367)
        for pose in (path.p0, path.p1):
            x, _, z = guide.placed(pose).bounds
            widths.append(min(x[1], rail[3])-max(x[0], rail[0]))
            heights.append(min(z[1], rail[5])-max(z[0], rail[2]))
            body = tuple(pose[j] + (guide.x, guide.y, guide.z)[j] for j in range(3))
            hit = layout.penetration(layout.bounds(OLD_CAP), layout.bounds((*body, *guide.size)))
            if hit:
                depths.append(list(hit))
        for part in parts:
            motion = part.moving(path)
            for cap in (OLD_CAP, CAP):
                static = line.Span("cap", s.begin, s.end, cap[:3], cap[:3])
                hit = line.collision(motion, part.size, static, cap[3:])
                if hit is not None:
                    check(cap == OLD_CAP, f"revised print cap strikes {part.name} at {hit:.6f}")
                    legacy.append(dict(part=part.name, action=s.action, unit=s.ref, time_s=hit))
    check(min(widths) > 0 and min(heights) > 0, "guide lost its rail contact")
    result.update(geometry=GEOMETRY, label_segments=len(labels), guide_rail_min_width_mm=min(widths),
                  guide_rail_min_height_mm=min(heights), guide_rail_min_area_bound_mm2=min(widths)*min(heights),
                  original_cap_collision_segments=len(legacy), original_first_witness=legacy[0] if legacy else None,
                  original_peak_endpoint_overlap_mm=max(depths, key=lambda p: p[2]) if depths else None,
                  revised_cap_collision_segments=0)
    return result


def _bind(module, *names, **replacements):
    """Private function globals for one review, including its local .building imports."""
    provider = SimpleNamespace(building=building, templates=base.templates)

    def local_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "building" and level == 1 and "building" in fromlist:
            return provider
        return builtins.__import__(name, globals, locals, fromlist, level)

    scope = dict(vars(module), **replacements)
    # No changes to builtins, the original modules, or sys.modules.
    scope["__builtins__"] = dict(vars(builtins), __import__=local_import)
    for name in names:
        fn = getattr(module, name)
        scope[name] = FunctionType(fn.__code__, scope, name, fn.__defaults__, fn.__closure__)
    return scope[names[-1]]


layout_review = _bind(layout, "review", assets=assets)
rotary_review = _bind(rotary, "_review", "review", building=building)
line_review = _bind(line, "structure_checks", "_review", "review")
physics_review = _bind(physics, "pack_contacts", "balance_hypothesis", "volumes", "review",
                       carton_position=line._center)
_review_case = _bind(chain, "_case", _physics_review=lambda: physics_review,
                     line=SimpleNamespace(review=line_review),
                     rotary=SimpleNamespace(**dict(vars(rotary), building=building, review=rotary_review)))


def recheck(out: Path, original: Path) -> dict:
    """Read the exact native ledgers from a chain.probe directory. No new simulation."""
    original = Path(original).resolve()
    out = Path(out).resolve()
    before = original/"chain_probe.json"
    report = read(before)
    check(report["source"] == "SYNTHETIC_MODEL_CHAIN_GAUGES"
          and report["trace_file"] == "native_traces.jsonl.gz", "expected synthetic chain probe")
    traces, inputs = original/report["trace_file"], original/"cases.json"
    fixture = AUTO/"scene.json"
    for path in (traces, inputs, fixture, Path(chain.__file__), Path(precision.__file__),
                 Path(base.__file__), Path(line.__file__), Path(rotary.__file__),
                 Path(physics.__file__), Path(layout.__file__)):
        check(report["sha256"][path.name] == digest(path), f"source identity changed: {path.name}")
    samples = read(inputs)
    teaching = json.loads(precision._frozen(fixture))
    check(len(samples) == report["case_count"] > 0, "missing sample inputs")
    out.mkdir(parents=True, exist_ok=False)
    results = []
    with gzip.open(traces, "rt", encoding="utf-8") as native:
        for i, (sample, record, old) in enumerate(zip(samples, native, report["cases"], strict=True)):
            row = json.loads(record)
            check(sample == chain._sample(teaching, i, (*old["article_mm"], old["pieces"])),
                  "synthetic sample identity changed")
            case = _review_case(teaching, sample, row)
            scene = chain._scene(teaching, sample)
            mount = chain._audit(case["native"]["status"] == "PASS", mount_review, scene, row)
            case["checks"]["mount"] = mount
            if mount["status"] != "PASS":
                case["status"] = "FAIL"
            case["before"] = dict(status=old["status"], failures={
                k: v["reason"] for k, v in old["checks"].items() if v["status"] != "PASS"})
            results.append(case)
    passed = sum(case["status"] == "PASS" for case in results)
    manifest = dict(report, geometry_version=GEOMETRY, cases=results, passed=passed,
                    status="PASS" if passed == len(results) else "FAIL",
                    geometry_change=dict(old_cap_mm=list(OLD_CAP), new_cap_mm=list(CAP),
                                         low_detail_added=True, high_detail_repositioned=True),
                    original_passed=report["passed"], native_runs_this_recheck=0,
                    sha256={**report["sha256"], before.name: digest(before), "clearance.py": digest(Path(__file__))})
    manifest["teaching_assets_sha256"] = {
        key: hashlib.sha256(json.dumps(assets(teaching, detail), separators=(",", ":")).encode()).hexdigest()
        for key, detail in (("building.json", False), ("high_detail", True))}
    # Keep paths portable without duplicating raw traces or editing prior evidence.
    manifest["trace_file"] = Path(os.path.relpath(traces, out)).as_posix()
    manifest["original_report"] = Path(os.path.relpath(before, out)).as_posix()
    write_json(out/"clearance_probe.json", manifest)
    return manifest
