"""Reproduce the bounded three-day archived daily control, on a private output copy."""
import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Previously frozen cost-loading RUN directory")
    parser.add_argument("output", type=Path)
    parser.add_argument("--prepare-current", action="store_true", help="Use the current competition service preparation entry")
    args = parser.parse_args()
    archive, dest = args.archive.resolve(), args.output.resolve()
    dest.mkdir(parents=True, exist_ok=False)
    engine = dest / "engine"
    if args.prepare_current:
        from workbench.competition.input import ARCHIVE, ECONOMIC_RULE
        from workbench.competition.service import prepare_engine
        identity = json.loads((ARCHIVE/"RUN_20261118_21D_FLEET/实验条件.json").read_text(encoding="utf-8-sig"))
        prepare_engine(engine,identity,ECONOMIC_RULE)
    else:
        shutil.copytree(archive / "base_engine", engine)
    source = archive / "inputs/3d.json"
    payload = dest / "input-private.json"
    shutil.copyfile(source, payload)
    clocks = time.perf_counter()
    native = ROOT / "engines/competition/RUN_20261118_4L02/scratch/native"
    runs = [("solver", "shared_sim.py", ["--orders", str(payload), "--native-root", str(native),
                                          "--scenario", "UNLIMITED_SOCIAL", "--strategy", "S1",
                                          "--call-mode", "near_start", "--out", str(dest/"world")]),
            ("checker", "independent_check.py", ["--world", str(dest/"world"), "--orders", str(payload),
                                                  "--report", str(dest/"check.json")])]
    report = {"status": "FAILED", "preparation": "current_daily_service" if args.prepare_current else "archived_engine",
              "source": str(archive), "input_sha256": sha(payload),
              "sources": {p.name: sha(p) for p in sorted(engine.glob("*.py"))}}
    try:
        for name, script, argv in runs:
            with (dest/(name+".log")).open("wb") as stream:
                subprocess.run([sys.executable, "-B", "-X", "utf8", str(engine/script), *argv], cwd=engine,
                               stdout=stream, stderr=subprocess.STDOUT, timeout=150, check=True,
                               env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        fields = ("trips.csv", "orders.csv", "events.jsonl", "decisions.jsonl", "costs.csv")
        report["byte_parity"] = {f: sha(dest/"world"/f) == sha(archive/"baseline/3d/world"/f) for f in fields}
        passed = json.loads((dest/"check.json").read_text(encoding="utf-8"))["status"]
        if not all(report["byte_parity"].values()) or passed != "PASS":
            raise ValueError("历史控制运行逐字节或独立检查不一致")
        for key in ("orders", "trips"):
            with (dest/"world"/(key+".csv")).open(encoding="utf-8-sig", newline="") as stream:
                report[key] = sum(1 for _ in csv.DictReader(stream))
        report["status"] = "SUCCESS"
    finally:
        report["elapsed_s"] = time.perf_counter() - clocks
        (dest/"parity.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()

