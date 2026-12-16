"""Seal inputs and new source snapshots. Only aggregates may leave the controlled tree."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import traceback
import lxml
from experiments.linyi_automation.make import PLE, ENGINE, BUILD, SHELL
from experiments.linyi_cargo_fit.inputs import ROOT, AUTO, check, read, digest
from experiments.linyi_automation.run_ple import git

HERE = Path(__file__).resolve().parent
VERSION = "LY-WH-1.0"
BASE = ROOT / "artifacts/linyi_warehouse"
ENTERPRISE = ROOT.parent / "企业数据"
CONTROL = ENTERPRISE / "LoadAgent_临沂整仓仿真_DEV"
FIT = ROOT / "artifacts/linyi_cargo_fit/RUN_20261214_160935_fit"
OLD = ROOT / "artifacts/linyi_cargo_evidence/RUN_20261214_162745_evidence"
FIT_PIN = "b1cb1b026a09d57a3220e09a255fbe24d3014ff9f867cedb9abc414c38afd2ba"
OLD_PIN = "feee34c76fcbef91399c9974a1dcac0f3c55c51e2374423026d9836fdfe70040"
ZONE = timezone(timedelta(hours=8))


def now():
    return datetime.now(ZONE)


def dump(path, value, compact=False):
    """Write once, so no upstream artifact can be replaced."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False,
                  indent=None if compact else 2, separators=(",", ":") if compact else None)
        stream.write("\n")


def canonical(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def walk(folder, exclude=()):
    return {f.relative_to(folder).as_posix(): digest(f) for f in sorted(folder.rglob("*"))
            if f.is_file() and not (set(f.relative_to(folder).parts) & set(exclude))}


def dependencies():
    base = set([HERE/"__init__.py", HERE/"batch.py", SHELL, AUTO/"scene.json",
                HERE.parent/"linyi_foundation/fixture.py", HERE.parent/"linyi_v21/inputs.py"])
    for d in ("linyi_automation", "linyi_cargo_fit", "linyi_cargo_evidence"):
        for ext in ("*.py", "*.java.txt", "*.json"):
            base.update((HERE.parent/d).glob(ext))
    return base


def parent(name):
    check(re.fullmatch(r"RUN_\d{8}_\d{6}_[a-z0-9]+(?:_\d+)?", name), "invalid batch reference")
    folder = BASE / name
    rec = read(folder/"manifest.json")
    check(rec["run_id"] == name and rec["status"] == "SUCCESS" and rec["exit_code"] == 0 and
          rec["algorithm_version"] == VERSION and rec["optimization"] is False, "batch incomplete")
    private = ROOT.parent / rec["private_output"]
    check(private.resolve() == (CONTROL/name).resolve(), "controlled path changed")
    return folder, private, rec


class Trial:
    """Small deterministic simulation batch with a public summary and a separate private ledger."""
    def __init__(self, mode, cmd, settings, src):
        self.start = now()
        stem = self.start.strftime("RUN_%Y%m%d_%H%M%S_")+mode
        self.out, self.private = BASE/stem, CONTROL/stem
        count = 1
        while self.out.exists() or self.private.exists():
            count += 1
            self.out, self.private = BASE/(stem+"_"+str(count)), CONTROL/(stem+"_"+str(count))
        self.cfg, self.src = settings, dependencies() | {Path(f) for f in src}
        self.m = dict(run_id=self.out.name, start_time=self.start.isoformat(), mode=mode, stage="snapshot",
                      command="python -B -X utf8 -m experiments.linyi_warehouse."+cmd, cwd=ROOT.name,
                      status="FAILED", exit_code=1, algorithm_version=VERSION, authority="SIMULATION_ONLY",
                      production=False, dispatch_authorized=False, optimization=False,
                      business_rules="WHOLE_ORDER_SAME_VEHICLE_V1 / SCAN48_GATE_PROXY / MARGIN_DUAL",
                      fleet=settings.get("fleet"), solver_parameters=None,
                      random_seed=settings.get("seeds"), randomness="fixed inputs; no Monte Carlo in the engine",
                      git_commit=git("rev-parse","HEAD"), git_dirty=bool(git("status","--porcelain")),
                      private_output=self.private.relative_to(ROOT.parent).as_posix(),
                      environment=dict(python=platform.python_version(), os=platform.platform(),
                                       cpu_count=os.cpu_count(), lxml=lxml.__version__, version=BUILD,
                                       edition="AnyLogic Personal Learning Edition",
                                       javac=subprocess.check_output(["javac","-version"],stderr=subprocess.STDOUT,
                                                                      errors="replace",text=True).strip()),
                      data_hash={}, source_hashes={}, inputs={}, config_hash=canonical(settings))
        self.inputs = {}

    def __enter__(self):
        self.out.mkdir(parents=True, exist_ok=False)
        self.private.mkdir(parents=True, exist_ok=False)
        print(self.out.name, flush=True)
        try:
            self.m["environment"].update(engine=digest(ENGINE), launcher=digest(PLE/"AnyLogic.exe"))
            for file in sorted(self.src):
                rel = file.resolve().relative_to(ROOT.resolve())
                target = self.out/"source"/rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, target)
                self.m["source_hashes"][rel.as_posix()] = digest(target)
            dump(self.out/"config.json", self.cfg)
            self.m["config_hash"] = digest(self.out/"config.json")
            self.m["stage"] = "input validation"
        except Exception as exc:
            self.__exit__(type(exc), exc, exc.__traceback__)
            raise
        return self

    def pin(self, alias, path, expected=None, origin="derived, controlled"):
        check(alias not in self.inputs and Path(path).is_file(), "missing/duplicate input "+alias)
        h = digest(path)
        check(expected is None or h == expected, "input hash mismatch "+alias)
        self.m["data_hash"][alias] = h
        self.inputs[alias] = path
        self.m["inputs"][alias] = {"origin":origin,"sha256":h}
        return path

    def upstream(self, name, files=()):
        pub, private, m = parent(name)
        self.pin(name, pub/"manifest.json", origin="archived summary")
        for f in files:
            if f in m["private_hashes"]:
                self.pin(name+"/"+f, private/f, m["private_hashes"][f])
            else:
                self.pin(name+"/"+f, pub/f, m["outputs"][f], "public model or summary")
        return pub,private,m

    def base_data(self):
        m = read(self.pin("fit_manifest", FIT/"manifest.json", FIT_PIN, "LY-CARGO-FIT-1.2"))
        check(m["status"] == "SUCCESS" and not m["optimization"], "parent fit")
        folder = ROOT.parent / m["private_output"]
        check(folder.resolve().is_relative_to(ENTERPRISE.resolve()), "unexpected parent")
        def records(s):
            p = self.pin(s,folder/s,m["private_hashes"][s])
            with p.open(encoding="utf-8") as f:
                return [json.loads(r) for r in f]
        return records("tickets.jsonl"), records("pallets.jsonl")

    def __exit__(self, typ, error, tb):
        failed = error
        try:
            for k, p in self.inputs.items():
                check(digest(p) == self.m["data_hash"][k], "input changed during run: "+k)
            for k, h in self.m["source_hashes"].items():
                check(digest(ROOT/k) == h, "source changed during run: "+k)
        except Exception as e:
            failed = error or e
        self.m["end_time"] = now().isoformat()
        if failed is not None:
            self.m.update(error=type(failed).__name__, missing="No verified result; see controlled failure log.")
            (self.private/"failure.log").write_text("".join(traceback.format_exception(failed)),encoding="utf-8")
        else:
            self.m.update(status="SUCCESS", exit_code=0, stage="sealed")
        self.m.update(outputs=walk(self.out),private_hashes=walk(self.private,{"profile","workspace","bin",".settings"}))
        dump(self.out/"manifest.json", self.m)
        print(self.out.name, self.m["status"],self.m["stage"],flush=True)
        if failed is not None and error is None:
            raise failed
        return False
