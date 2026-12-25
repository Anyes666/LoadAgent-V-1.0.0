"""Freeze six independent synthetic event streams from externally committed seeds."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[2]
BATCH = "RUN_20261201_235600_prospective-booking"
REVIEWER = ROOT / "artifacts/research-initiative" / BATCH / "reviewer"
OLD = ROOT / "artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock"
BASE_ORDERS = OLD / "inputs/21d.json"
CONFIG = OLD / "factorial/1/C/world/config.json"
TARIFF = "LINYI-MARKET-20261119-v1"
COMMON_END = 48 * 3600
SETTINGS = {
    "W01": ("ordinary", 8 * 3600, (("兰州", 25),)),
    "W02": ("ordinary", 9 * 3600, (("哈尔滨", 29),)),
    "W03": ("burst", 15 * 3600, (("兰州", 32),)),
    "W04": ("burst", 16 * 3600, (("沈阳于洪", 36),)),
    "W05": ("shared", 30 * 60, (("兰州", 19), ("哈尔滨", 19))),
    "W06": ("shared", 50 * 60, (("沈阳于洪", 20), ("长春", 20))),
}
# Centimetres, reference kg. Seven archived constructed size classes, weighted by ordinal frequency.
PROFILES = ((100, 80, 100, 180), (90, 45, 38, 60), (120, 100, 145, 475),
            (62, 38, 32, 20), (160, 80, 150, 406), (145, 85, 95, 400), (120, 100, 117, 500))
PROFILE_WEIGHTS = (25, 21, 15, 12, 11, 10, 6)
MASS_PERCENT = (55, 75, 90, 100, 110, 135, 160)
UNITS = (1, 2, 3, 4)
UNIT_WEIGHTS = {"ordinary": (64, 26, 8, 2), "burst": (40, 35, 19, 6), "shared": (4, 24, 52, 20)}
OPEN_DELAYS_S = (0, 35, 55, 70, 110, 210, 420, 900)
OPEN_DELAY_WEIGHTS = (5, 14, 16, 19, 17, 14, 10, 5)


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def utc():
    return datetime.now(timezone.utc).isoformat()


def protocol():
    return dict(
        settings=SETTINGS, time_unit="seconds from simulated midnight",
        total_window_limit=6, maximum_orders_per_window=40, arms_per_world=3,
        ordinary_gap_seconds=[300, 900], burst_intervals_seconds=[[0, 1200], [3900, 6300]],
        burst_first_fraction="floor(2n/3)", shared_intervals_seconds=[[0, 6600], [180, 6780]],
        common_horizon="fixed from simulated midnight, 48 h; unrelated to actual arrival tail",
        constructed_box_profiles_cm_and_reference_kg=PROFILES, profile_weights=PROFILE_WEIGHTS,
        discrete_mass_percent=MASS_PERCENT, unit_count=UNITS, unit_profile_weights=UNIT_WEIGHTS,
        same_shape_within_ticket_probability=.65, unload_stop_weights=[52, 30, 18],
        fragile_percent=14, stack_permitted_percent_if_nonfragile=58,
        maximum_top_load_percent_choices_if_stackable=[55, 100],
        opening_delays_seconds=OPEN_DELAYS_S, opening_delay_weights=OPEN_DELAY_WEIGHTS,
        income="max(13, round(0.18 * kg + 55 * envelope_m3 + uniform(-15, 35))), constructed yuan",
        constructed_only=True, tariff_version=TARIFF,
        actual_resource_pressure="to be measured in event and held-resource counters; class name is a design condition",
        case_selection="externally committed independent seeds, no resampling and no outcome-driven changes",
    )


def times(rng, scenario, n, route_slot):
    if scenario == "ordinary":
        offsets = []
        cursor = rng.randint(0, 120)
        for _ in range(n):
            offsets.append(cursor)
            cursor += rng.randint(300, 900)
        return offsets
    if scenario == "burst":
        peak = n * 2 // 3
        return sorted([rng.randint(0, 1200) for _ in range(peak)] +
                      [rng.randint(3900, 6300) for _ in range(n - peak)])
    return sorted(route_slot * 180 + rng.randint(0, 6600) for _ in range(n))


def box(rng, identity, profile, stop):
    l, w, h, nominal = profile
    kg = max(1, round(nominal * rng.choice(MASS_PERCENT) / 100))
    fragile = rng.randrange(100) < 14
    stackable = not fragile and rng.randrange(100) < 58
    cap = round(kg * rng.choice((55, 100)) / 100) if stackable else 0
    return dict(id=identity, packaging_kind="parcel" if w <= 45 else "standard-pallet",
                pieces=1, kg=kg, l=l / 100, w=w / 100, h=h / 100, dimension_source="构造示例",
                category="general", shape="box", fragile=fragile, can_stack=stackable,
                max_top_load_kg=cap, unload_seq=stop)


def make_world(window, seed):
    scenario, start, routes = SETTINGS[window]
    rng = random.Random(seed)
    orders = []
    for slot, (route, count) in enumerate(routes):
        for rank, offset in enumerate(times(rng, scenario, count, slot), 1):
            identity = f"R05-{window}-{slot + 1}-{rank:02}"
            stop, = rng.choices((1, 2, 3), (52, 30, 18))
            count_hus, = rng.choices(UNITS, UNIT_WEIGHTS[scenario])
            common = rng.random() < .65
            first, = rng.choices(PROFILES, PROFILE_WEIGHTS)
            profiles = [first] * count_hus if common else [
                first, *rng.choices(PROFILES, PROFILE_WEIGHTS, k=count_hus - 1)]
            units = [box(rng, f"{identity}-{i + 1:02}", pr, stop) for i, pr in enumerate(profiles)]
            mass = sum(h["kg"] for h in units)
            volume = sum(h["l"] * h["w"] * h["h"] for h in units)
            ready = start + offset
            delay, = rng.choices(OPEN_DELAYS_S, OPEN_DELAY_WEIGHTS)
            orders.append(dict(id=identity, route=route, pieces=len(units), kg=mass, m3=volume,
                revenue=max(13, round(.18 * mass + 55 * volume + rng.uniform(-15, 35))),
                open=max(0, ready - delay), ready=ready, hus=units,
                hu_rule="EXPLICIT_HANDLING_UNITS_V3"))
    return sorted(orders, key=lambda o: (o["ready"], o["id"]))


def summarize(window, orders, out):
    path = out / f"{window}.json"
    save(path, orders)
    first = min(o["ready"] for o in orders)
    last = max(o["ready"] for o in orders)
    shapes = lambda o: {(h["l"], h["w"], h["h"]) for h in o["hus"]}
    return dict(
        input=path.name, sha256=checksum(path.read_bytes()), category=SETTINGS[window][0],
        total_orders=len(orders), total_hus=sum(len(o["hus"]) for o in orders),
        routes=dict(Counter(o["route"] for o in orders)),
        units_by_route={route: sum(len(o["hus"]) for o in orders if o["route"] == route)
                        for route, _ in SETTINGS[window][2]},
        first_ready=first, last_ready=last, duration_seconds=last-first, common_end_s=COMMON_END,
        orders_with_nonzero_open_delay=sum(o["open"] < o["ready"] for o in orders),
        orders_open_before_ready_by_more_than_120_s=sum(o["ready"] - o["open"] > 120 for o in orders),
        orders_with_mixed_shapes=sum(len(shapes(o)) > 1 for o in orders),
        distinct_shape_count=len(set().union(*(shapes(o) for o in orders))),
    )


def freeze(out, candidate, runner, expected_method_sha256):
    seed_data = json.load(sys.stdin)
    held = json.loads((REVIEWER / "seed-commitment.json").read_bytes())
    assert held["batch"] == BATCH and set(SETTINGS) == set(seed_data) == set(held["commitments"])
    assert held["preregister_sha256"] == checksum((REVIEWER / "preregister.md").read_bytes())
    for window, seed in seed_data.items():
        assert len(seed) == 32 and seed == seed.lower() and all(c in "0123456789abcdef" for c in seed)
        assert held["commitments"][window] == checksum(f"{BATCH}:{window}:{seed}".encode())
    cfg = json.loads(CONFIG.read_bytes())
    assert cfg["dispatch_rule"] == "ECONOMIC_20H_V1" and cfg["experiment_factors"] == "C"
    assert cfg["tariff"]["version"] == TARIFF
    effective_code = sorted((OLD / "trial_engine").glob("*.py"))
    assert checksum(candidate.read_bytes()) == expected_method_sha256
    native = Path(cfg["native_root"]) / "snapshots/S1_CROSS_DAY_V1/src/loadagent/domain"
    paths = [Path(__file__).resolve(), candidate, runner, *effective_code, BASE_ORDERS, CONFIG,
             *[Path(__file__).with_name(name) for name in ("independent_certificate.py", "manifest_run.py",
                                                        "dispatch_manifest.py", "certificate_run.py")],
             *sorted((native / "rules").rglob("*.py")), native / "packing/loading_sequence.py",
             REVIEWER / "seed-commitment.json", REVIEWER / "preregister.md"]
    out.mkdir(parents=True, exist_ok=False)
    contract = protocol() | dict(frozen_at_utc=utc(), source_sha256={
        p.relative_to(ROOT).as_posix(): checksum(p.read_bytes()) for p in paths})
    save(out / "design-freeze.json", contract)
    data = {window: summarize(window, make_world(window, int(seed_data[window], 16)), out) for window in SETTINGS}
    assert all(0 < item["total_orders"] <= 40 for item in data.values())
    assert sum(item["orders_with_nonzero_open_delay"] > 0 and item["distinct_shape_count"] > 1
               for item in data.values()) >= 2
    save(out / "input-manifest.json", dict(frozen_at_utc=utc(), design_sha256=checksum((out/"design-freeze.json").read_bytes()),
             seed_commitment_sha256=checksum((REVIEWER/"seed-commitment.json").read_bytes()),
             worlds=data, heldout_replacement_count=0,
             archive_license_scope="dimensions/weight magnitudes and contract only; generated ticket identifiers"))
    print(json.dumps({key: {"tickets": row["total_orders"], "sha256": row["sha256"]}
                      for key, row in data.items()}, ensure_ascii=False))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--method", type=Path, required=True)
    cli.add_argument("--runner", type=Path, required=True)
    cli.add_argument("--method-sha256", required=True)
    opt = cli.parse_args()
    freeze(opt.out.resolve(), opt.method.resolve(), opt.runner.resolve(), opt.method_sha256)
