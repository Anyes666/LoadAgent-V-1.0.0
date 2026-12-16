"""Point-level vehicle registration intervals for the retrospective development scenario."""

from collections import defaultdict
import csv
from datetime import datetime, timedelta
import re
from statistics import median

import openpyxl

from .batch import ENTERPRISE, FIT, FIT_PIN, ROOT, check, read


PRIOR_CUTOFF = datetime(2026, 4, 1)
VEHICLE_SOURCES = ("F09", "F10")
POINT_MAP = "acceptance/临沂V2场景审计_20261213_193154/25点证据.csv"
INVENTORY = "research/r32_real_data_audit/manifests/inventory.json"
TIME_UNIT = timedelta(microseconds=1)


def _registration_clock(value):
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str) and (" " in value.strip() or "T" in value):
        try:
            result = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    else:
        return None
    return result if result.tzinfo is None else None


def _source_files(pin, hashes):
    inventory = pin("road_inventory", ROOT / INVENTORY, hashes["r32_inventory"], "archived source registry")
    records = read(inventory)
    for source in VEHICLE_SOURCES:
        matches = [record for record in records if record["source"] == source]
        check(len(matches) == 1 and matches[0]["sha256"] == hashes[source], "invalid road source registry: " + source)
        path = (ENTERPRISE / matches[0]["file"]).resolve()
        check(path.is_relative_to(ENTERPRISE.resolve()), "invalid controlled road path: " + source)
        yield pin("road_" + source, path, hashes[source], "original vehicle registration export, controlled")


def _point_map(pin, hashes):
    path = pin("road_point_map", ROOT / POINT_MAP, hashes["stop_mapping"], "frozen candidate point map")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        points = list(csv.DictReader(stream))
    point_map = {row["到达部门原标签"]: row["研究点号"] for row in points}
    check(points and all(point_map) and len(point_map) == len(set(point_map.values())) == len(points)
          and all(re.fullmatch(r"L\d{2}-P\d{2}", point) for point in point_map.values()),
          "invalid road point map")
    return point_map


def _point_intervals(files, points):
    columns = ("发车批次", "发车部门", "到达部门", "发车时间", "到达时间", "卸车完成时间")
    by_point = defaultdict(list)
    seen = set()
    for path in files:
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            rows = book.worksheets[0].values
            header = list(next(rows))
            check(all(header.count(name) == 1 for name in columns), "invalid vehicle export headers")
            positions = [header.index(name) for name in columns]
            for values in rows:
                batch, origin, destination, departure, arrival, unload = (values[i] for i in positions)
                if batch is None or not str(batch).strip():
                    continue
                check(batch not in seen, "duplicate vehicle registration batch")
                seen.add(batch)
                point = points.get(destination)
                if point is not None:
                    by_point[point].append((origin, *map(_registration_clock, (departure, arrival, unload))))
        finally:
            book.close()
    return by_point


def _summarize(rows):
    intervals = []
    prior_departures = prior_pairs = quick_unloads = 0
    for _, departure, arrival, unload in rows:
        prior_departure = departure is not None and departure < PRIOR_CUTOFF
        prior_departures += prior_departure
        if departure is not None and arrival is not None and arrival > departure:
            intervals.append((arrival - departure) // TIME_UNIT)
            prior_pairs += prior_departure and arrival < PRIOR_CUTOFF
        if arrival is not None and unload is not None:
            quick_unloads += timedelta(0) <= unload - arrival <= timedelta(seconds=1)

    def seconds(microseconds):
        return int((microseconds + 500_000) // 1_000_000)

    return dict(
        registered_n=len(rows), n=len(intervals), missing_or_nonpositive_n=len(rows) - len(intervals),
        min_s=seconds(min(intervals)) if intervals else None,
        median_s=seconds(median(intervals)) if intervals else None,
        max_s=seconds(max(intervals)) if intervals else None,
        origin_department_n=len({origin for origin, *_ in rows if origin is not None and str(origin).strip()}),
        departure_before_cutoff_n=prior_departures, paired_before_cutoff_n=prior_pairs,
        arrival_to_unload_zero_1s_n=quick_unloads,
        unit="s", clock_timezone="Asia/Shanghai", prior_cutoff_local=PRIOR_CUTOFF.isoformat(),
        evidence="VEHICLE_REGISTRATION_INTERVAL_PROXY" if intervals else "NO_VALID_REGISTRATION_PAIR",
        source_exports=list(VEHICLE_SOURCES),
        scope="Retrospective F09/F10 departure-to-arrival registration pairs, exact arrival department mapping. "
              "Actual road time, ordered inter-stop legs, F11 ticket linkage, and delivery commitments are unavailable.",
    )


def proxies(pin) -> dict[str, dict]:
    """Recompute the frozen same-label proxies in memory using a Trial-compatible pin."""
    manifest = read(pin("road_fit_manifest", FIT / "manifest.json", FIT_PIN, "LY-CARGO-FIT-1.2"))
    check(manifest["status"] == "SUCCESS", "invalid parent for road source")
    hashes = manifest["data_hash"]
    points = _point_map(pin, hashes)
    rows = _point_intervals(_source_files(pin, hashes), points)
    return {point: _summarize(rows[point]) for point in sorted(points.values())}
