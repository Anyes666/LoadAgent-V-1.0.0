"""Generate a half-millimetre variant of the frozen teaching kernel and its view."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent

from experiments.linyi_automation import building, layout_review, line_review, rotary_review as rotary
from experiments.linyi_cargo_evidence import unit_probe as original
from experiments.linyi_cargo_fit import center_probe
from experiments.linyi_cargo_fit.inputs import AUTO, check, digest, read

TRACE = Path(__file__).with_name("PrecisionTrace.java.txt")
DRIVER = Path(original.__file__).with_name("UnitProbe.java.txt")
PINNED = {
    "Facility.java.txt": "d4433199ec4a96910e5d3a4a75f467b04a31892df4cd5aabe12540c69936900e",
    "View.java.txt": "255257b145d3b0b741ceb3bb149e9cee3986ecb5d1d8cd70a61df2e40a591442",
    "Experiment.java.txt": "e4913cfeb429cd1b699dfacb63f51a27cd8e965fde322c7d7388938a3136179a",
    "make.py": "769e5e771883aaf6bd954c63c125c50bd478b43b21886a417227268dd6f541e6",
    "UnitProbe.java.txt": "729e5bc2b0896a544048f344d07b1d10bb8b3224e4ff46491a3ed838cf335ad3",
    "unit_probe.py": "15fd16368ee2cc20cb9ab8ed8f2c80c3925647e07db837ff8f35210bb24deab7",
    "scene.json": "d1e0ed9c0ac97f913b73453c177e6328a71eca8946452dfea90d38429e37e22f",
}
# LY-AUTO-2.0 handover teaching scene. The only change is the unused L06-P02 label.
TEACHING_SCENE_SHA256 = "a4fe67ee77e5a1f2842a07c3ae72099ec4eb9dc1cda55b3b39563b0509593f49"


def _frozen(path: Path) -> str:
    data = path.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    teaching_handover = path == AUTO / "scene.json" and sha256 == TEACHING_SCENE_SHA256
    check(sha256 == PINNED[path.name] or teaching_handover, f"frozen SHA-256 mismatch: {path.name}")
    return data.decode("utf-8-sig")


def _replace(text: str, old: str, new: str, count: int = 1) -> str:
    check(text.count(old) == count, f"unexpected source anchor count: {old}")
    return text.replace(old, new)


def source() -> str:
    """Return the complete Facility fragment. Times and grid-based drives stay integral."""
    code = _frozen(AUTO / "Facility.java.txt")
    trace = indent(TRACE.read_text(encoding="utf-8-sig"), "    ")
    code = _replace(code, "    int[] centerLA(", trace + "\n    double[] centerLA(")
    code = _replace(code, 'return new int[]{xy(source?', 'return new double[]{xy(source?')
    code = _replace(code, '(cols-1)*w/2,', '(cols-1)*w/2.0,')
    code = _replace(code, 'xy("pack",1)+(index/cols%rows)*d-(rows-1)*d/2,',
                    'xy(source?"feed":"pack",1)+(index/cols%rows)*d-(rows-1)*d/2.0,')
    code = _replace(code, 'TraceLA head=route("GRIP",', 'var head=new PrecisionTraceLA("GRIP",')
    code = _replace(code, 'int[] src=centerLA(', 'double[] src=centerLA(')
    code = _replace(code, 'TraceLA box=route(ident,', 'var box=new PrecisionTraceLA(ident,')
    code = _replace(code, 'for(TraceLA part:new TraceLA[]{head,box})',
                    'for(var part:new PrecisionTraceLA[]{head,box})')
    code = _replace(code, 'int[] corner=centerLA(', 'double[] corner=centerLA(')
    code = _replace(code, 'int tx=corner[0]', 'double tx=corner[0]')
    code = _replace(code, 'int tz=corner[2]', 'double tz=corner[2]')
    for axis in (0, 2):
        term = f'coord(a.u,"article",{axis})/2'
        code = _replace(code, term, term + '.0')
    return _replace(code, 'route("LABEL",', 'new PrecisionTraceLA("LABEL",')


def view_source() -> str:
    """Read mixed Number endpoints and preserve the carton envelope, tag and film tangent."""
    code = _frozen(AUTO / "View.java.txt")
    code = _replace(code, 'result[k]=(int)p[3+k]+((int)p[6+k]-(int)p[3+k])*f;',
                    '{\n            double a=((Number)p[3+k]).doubleValue(),b=((Number)p[6+k]).doubleValue();'
                    '\n            result[k]=a+(b-a)*f;\n        }')
    code = _replace(code, 'int[] pos=site.centerLA(', 'double[] pos=site.centerLA(')
    code = _replace(code, 'base[1]+pos[1]-site.xy("pack",1)', 'base[1]+pos[1]-site.xy(loose?"feed":"pack",1)')
    code = _replace(code, 'MeshLA b(int x,int y,int z,int w,int d,int h,int color)',
                    'MeshLA b(double x,double y,double z,double w,double d,double h,int color)')
    # A half-mm face width can place its own centre on a quarter-mm coordinate.
    code = _replace(code, 'int tape=width%4==0?52:50,face=(width-tape)/2,side=(width+tape)/4;',
                    'double tape=Math.min(width/2.0,width%4==0?52:50),face=(width-tape)/2,side=(width+tape)/4;')
    for axis in (0, 2):
        term = f'coord(a.u,"article",{axis})/2'
        code = _replace(code, term, term + '.0')
    code = _replace(code, 'int bx=(j%cols)*w', 'double bx=(j%cols)*w')
    for term in ('(cols-1)*w/2', '(rows-1)*d/2'):
        code = _replace(code, term, term + '.0', 3)
    return code


def corrected_project(folder: Path) -> Path:
    """Build the original training project, changing only Facility and View in its CDATA."""
    from experiments.linyi_automation import make

    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    project, blocks = folder / (make.MODEL + ".alp"), folder / "building.json"
    for path in (project, blocks):
        if path.exists():
            raise FileExistsError(path)
    for name in ("make.py", "scene.json", "Experiment.java.txt"):
        _frozen(AUTO / name)
    kernel, view = source(), view_source()
    with TemporaryDirectory(dir=folder) as tmp:
        template = make.make(Path(tmp)).read_bytes().decode("utf-8")
        text = _replace(template, _frozen(AUTO / "Facility.java.txt"), kernel)
        # Preserve the embedded building literal, the scene, and all experiment settings byte for byte.
        old = _frozen(AUTO / "View.java.txt").split("/*BUILDING_INPUT*/")
        for fragment, replacement in zip(old, view.split("/*BUILDING_INPUT*/"), strict=True):
            text = _replace(text, fragment, replacement)
        with blocks.open("xb") as output:
            output.write((Path(tmp) / blocks.name).read_bytes())
        with project.open("xb") as output:
            output.write(text.encode("utf-8"))
    return project


def unit_probe(out: Path, cases: list[tuple[int, int, int, int]]) -> dict:
    """Use the original native four-stage driver and Python checks on unedited native traces."""
    specs = []
    for d, w, h, n in cases:
        check(all(type(v) is int and v > 0 for v in (d, w, h, n)), "positive integer dimensions/count required")
        check(n <= 9 and n <= (1200//d)*(1000//w), "requires a model gauge of 1 to 9 cartons within one layer")
        specs.append(dict(article_mm=[d, w, h], pieces=n))
    check(bool(specs), "no unit gauges supplied")
    fixture = AUTO / "scene.json"
    kernel, driver = source(), _frozen(DRIVER)
    _frozen(fixture)
    _frozen(Path(original.__file__))
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    java = out / "UnitProbe.java"
    java.write_text("public class UnitProbe {\n" + kernel + "\n" + driver + "\n}\n",
                    encoding="utf-8", newline="\n")
    jars = [Path.home()/".m2/repository/com/fasterxml/jackson/core"/
            f"jackson-{key}/2.15.4/jackson-{key}-2.15.4.jar" for key in ("annotations", "core", "databind")]
    check(all(jar.is_file() for jar in jars), "local Jackson 2.15.4 unavailable")
    cp = os.pathsep.join([str(jar) for jar in jars] + ["."])
    input_file, traces = out / "cases.json", out / "native_traces.jsonl.gz"
    center_probe.write_json(input_file, specs)
    subprocess.run(["javac", "-encoding", "UTF-8", "-cp", cp, java.name], cwd=out, check=True, timeout=60)
    subprocess.run(["java", "-cp", cp, "UnitProbe", str(fixture), input_file.name, traces.name],
                   cwd=out, check=True, timeout=90)
    teaching = read(fixture)
    models = {key: rotary._parts(parts, key) for key, parts in rotary.templates(teaching, False).items()}
    cups = [part for part in models["vacuum"] if part.z == 0]
    check(len(cups) == 4, "expected four vacuum cup lips")
    fixed = rotary.Obstacles(rotary._parts(rotary.building(teaching, False), "fixed"))
    with gzip.open(traces, "rt", encoding="utf-8") as rows:
        results = [original._case(json.loads(row), spec, teaching["geom"], models, fixed, cups)
                   for row, spec in zip(rows, specs, strict=True)]
    files = [AUTO / "Facility.java.txt", TRACE, java, fixture, DRIVER, Path(__file__), Path(original.__file__),
             Path(center_probe.__file__), Path(line_review.__file__), Path(rotary.__file__), Path(layout_review.__file__),
             Path(building.__file__), AUTO / "machines.py", AUTO / "hall.py", input_file, traces, *jars]
    result = dict(source="SYNTHETIC_MODEL_UNIT_GAUGES", enterprise_runs=0, full_scene_runs=0,
                  scope="isolated ISSUE through FILM; low-detail fixed geometry; rigid kinematics",
                  label_target="one application to carton 1 per unit",
                  mass_or_vacuum_force_tested=False, film_strength_tested=False,
                  trace_file=traces.name, sha256={f.name: digest(f) for f in files},
                  case_count=len(results), passed=sum(r["status"] == "PASS" for r in results), cases=results)
    center_probe.write_json(out / "unit_probe.json", result)
    return result
