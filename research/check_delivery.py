"""Verify the R01-R33 handoff locally without any business data."""
import csv
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
BENCH = ROOT / "benchmarks" / "finite-fleet-v1"


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def main():
    for line in (BENCH / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines():
        digest, name = line.split()
        require(Path(name).name == name and name not in (".", ".."), name)
        require(hashlib.sha256((BENCH / name).read_bytes()).hexdigest() == digest, name)
    with ZipFile(BENCH / "finite-fleet-v1.zip") as package:
        expected = ["PAYLOAD.sha256", "README.md", "extract.py", "ledger.json",
                    "probes.py", "provenance.json", "recount.py"]
        require(sorted(package.namelist()) == sorted(expected), "archive members")
        for name in expected:
            require(package.read(name) == (BENCH / name).read_bytes(), name)
    timeline = ROOT / "round-15-return-clock" / "figure" / "车次占用事件.csv"
    with timeline.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))[1:]
    peaks = {"original": 16, "min_s": 17, "median_s": 17, "max_s": 17}
    require(len(rows) == 184, "timeline row count")
    for key, peak in peaks.items():
        points = [(int(t), int(order), int(busy)) for track, t, order, busy, _ in rows if track == key]
        require(points == sorted(points, key=lambda p: p[:2]), key)
        values = [0] + [p[2] for p in points]
        require(len(points) == 46 and values[-1] == min(values) == 0 and max(values) == peak, key)
        require(all(abs(a - b) == 1 for a, b in zip(values, values[1:])), key)
    count = 0
    for file in ROOT.rglob("*.json"):
        if file.relative_to(ROOT).parts[0] == "early_history":
            continue
        json.loads(file.read_text(encoding="utf-8-sig"))
        count += 1
    paths = re.findall(r"\]\(([^)]+)\)", (ROOT / "README.md").read_text(encoding="utf8"))
    internal = [p for p in paths if not p.startswith(("../", "http"))]
    for path in internal:
        require((ROOT / path).is_file(), path)
    for index in range(2, 32):
        require(any(p.startswith(f"round-{index:02d}-") for p in internal), str(index))
    for name in ("2026-12-01-first-round", "r32_real_data_audit", "r33_transport_chain"):
        require(any(p.startswith(name + "/") for p in internal), name)
    print("RESEARCH_DELIVERY_PASS", count, "JSON files,", len(internal), "local links")


if __name__ == "__main__":
    main()
