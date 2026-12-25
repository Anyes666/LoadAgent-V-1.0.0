"""Prove hard exclusions on the frozen booking screen and try three floor layouts."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from itertools import combinations
import csv
import json
from pathlib import Path
import time

from ortools.sat.python import cp_model

from .cohort import ENGINE, ROOT, Rejected, TRUCKS, check_geometry, ordered_check, sequence, sha
from pricing_gate import decision

ARCHIVE = ROOT / "artifacts/cost-loading-experiment/RUN_20261121_001452_four-dock/factorial/1/C"
SLACK = Decimal("0.00000001")
MEASURE_SLACK = Decimal("0.000001")
HASH_SEED = "R02-BOOKING-SCREEN-v1|"
STAGES = {"booking": 52, "final": 80}
WALL_SECONDS = 2.0
DETERMINISTIC_SECONDS = .2
MAX_SEARCHES = 3


def load(path):
    return json.loads(path.read_bytes())


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2,
                               allow_nan=False, default=str) + "\n", encoding="utf-8")


def csv_table(path):
    with path.open(newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def decimal(size):
    return Decimal(str(size))


def frozen_cases(screen):
    """Recover identities omitted from the public screen table and verify its fixed draw."""
    ordered_trips = defaultdict(list)
    for trip in csv_table(ARCHIVE / "world/trips.csv"):
        ordered_trips[trip["route"]].append(trip)
    recovered = {}
    for route, trips in ordered_trips.items():
        draw = sorted(trips, key=lambda t: sha((HASH_SEED + t["trip_id"]).encode()))[:4]
        recovered.update({(route, rank): trip for rank, trip in enumerate(draw, 1)})
    assert set(recovered) == {(item["lane"], item["rank"]) for item in screen["sample"]}
    calls = {}
    with (ARCHIVE / "world/events.jsonl").open(encoding="utf-8") as file:
        for line in file:
            e = json.loads(line)
            if e["kind"] == "CALLED":
                key = e["vehicle_id"], e["cycle"]
                assert key not in calls
                calls[key] = e
    manifest = {o["id"]: o for o in load(ARCHIVE / "orders.json")}
    config = load(ARCHIVE / "world/config.json")
    tariffs = config["tariff"]["quotes_cents"]
    allcases = []
    for row in screen["sample"]:
        lane = row["lane"]
        t = recovered[(lane, row["rank"])]
        e = calls[(t["vehicle_id"], int(t["cycle"]))]
        assert row["linked"] and row["actual_model"] == t["vehicle_type"] == e["vehicle_type"]
        assert row["actual_fare_cents"] == int(t["locked_quote_cents"]) == e["offered_quote_cents"]
        called = int(t["called"])
        assert called == e["t"]
        members = {"booking": [manifest[k] for k in e["booking_order_ids"]],
                   "final": [manifest[k] for k in json.loads(t["orders_json"])]}
        member_ids = {stage: {o["id"] for o in group} for stage, group in members.items()}
        assert len(members["booking"]) == row["booking_tickets"] and len(members["final"]) == row["final_tickets"]
        assert (member_ids["booking"] == member_ids["final"]) == row["final_membership_identical"]
        assert all(o["ready"] <= called and o["open"] <= called for o in members["booking"])
        assert sum(o["ready"] > called for o in members["final"]) == row["eventual_unready_at_booking"]
        cheaper = [(m, p) for m, p in sorted(tariffs[lane].items(), key=lambda x: x[1])
                   if p < row["actual_fare_cents"]]
        assert cheaper == [(a["model"], a["price_cents"]) for a in row["alternatives"]]
        for alternate in row["alternatives"]:
            truck = TRUCKS[alternate["model"]]
            assert all(truck[k] == config["truck_specs"][truck["type"]][k]
                       for k in ("length_cm", "width_cm", "height_cm", "max_kg", "max_m3"))
            identity = f"{lane}/{row['rank']}/{truck['type']}"
            allcases.append(dict(identity=identity, lane=lane, rank=row["rank"], called=called,
                call_lead=config["response_seconds"], alternative=alternate, truck=truck, members=members,
                same_membership=row["final_membership_identical"], final_unready=row["eventual_unready_at_booking"],
                current_model=row["actual_model"], observed_quote_cents=row["actual_fare_cents"],
                trip_sha256=sha((HASH_SEED + t["trip_id"]).encode())))
    assert len(allcases) == 43
    return allcases


def bound(group, truck, count_limit):
    """Necessary conditions for the declared upright, full-footprint support model."""
    assert group and not truck.get("reserved_x_cm")
    units = [h for o in group for h in o["hus"]]
    L, W, H = (decimal(truck[k]) / 100 for k in ("length_cm", "width_cm", "height_cm"))
    L -= decimal(truck.get("front_clearance_cm", 0)) / 100
    dims = [tuple(decimal(h[k]) for k in ("l", "w", "h")) for h in units]
    masses = [decimal(h["kg"]) for h in units]
    support = [(h.get("can_stack", True) and not h.get("fragile", False),
                min(m, decimal(h.get("max_top_load_kg", m)))) for h, m in zip(units, masses)]
    proofs = []

    def over(code, observed, maximum, tolerance=0, **context):
        if observed > maximum + tolerance:
            proofs.append(dict(code=code, observed=observed, maximum=maximum, **context))

    totals = dict(order_count=len(group), hu_count=len(units), kg=sum(masses),
                  declared_m3=sum(decimal(o["m3"]) for o in group),
                  envelope_m3=sum(l * w * h for l, w, h in dims))
    over("HU_COUNT", totals["hu_count"], count_limit)
    over("PAYLOAD_KG", totals["kg"], decimal(truck["max_kg"]), MEASURE_SLACK)
    over("DECLARED_VOLUME_M3", totals["declared_m3"], decimal(truck["max_m3"]), MEASURE_SLACK)
    over("CUBOID_VOLUME_M3", totals["envelope_m3"], decimal(truck["max_m3"]), MEASURE_SLACK)
    for index, size in enumerate(dims):
        for axis, (extent, interior) in enumerate(zip(size, (L, W, H))):
            over("FIXED_ORIENTATION_SINGLE_HU_M", extent, interior, SLACK, index=index, axis=axis)
    for (i, a), (j, b) in combinations(enumerate(dims), 2):
        if all(x + y > z + SLACK for x, y, z in zip(a, b, (L, W, H))):
            proofs.append(dict(code="NO_3D_SEPARATION_HU_PAIR", indices=[i, j],
                               actual=[x + y for x, y in zip(a, b)], limits=[L, W, H]))
            break

    def could_be_supported(i, j):
        x, y, z = dims[i]
        u, v, h = dims[j]
        stackable, capacity = support[j]
        return (i != j and stackable and masses[i] <= capacity + MEASURE_SLACK
                and x <= u + SLACK and y <= v + SLACK and z + h <= H + SLACK)

    floor = [i for i in range(len(dims)) if not any(could_be_supported(i, j) for j in range(len(dims)))]
    footprints = [dims[i][:2] for i in floor]
    totals["forced_floor_count"] = len(floor)
    totals["forced_floor_m2"] = sum(x * y for x, y in footprints)
    over("MANDATORY_FLOOR_AREA_M2", totals["forced_floor_m2"], L * W, MEASURE_SLACK)
    for axis, sizes in enumerate(((L, W), (W, L))):
        long, across = sizes
        span = sum(a[axis] for a in footprints if 2 * a[1 - axis] > across + SLACK)
        over("FORCED_FLOOR_HALF_WIDTH_STRIP_M", span, long, SLACK, axis=axis)
    for (x, y), count in Counter(footprints).items():
        over("SAME_FOOTPRINT_GRID", count, int((L + SLACK) // x * ((W + SLACK) // y)),
             footprint_m=[x, y])
    x_thresholds = sorted({x for x, _ in footprints})
    y_thresholds = sorted({y for _, y in footprints})
    strongest = None
    for x in x_thresholds:
        for y in y_thresholds:
            count = sum(u >= x and v >= y for u, v in footprints)
            limit = int((L + SLACK) // x * ((W + SLACK) // y))
            if count > limit and (strongest is None or count - limit > strongest[0] - strongest[1]):
                strongest = count, limit, x, y
    if strongest is not None:
        count, limit, x, y = strongest
        over("DOMINANCE_FOOTPRINT_GRID", count, limit, minimum_footprint_m=[x, y])
    return {"classification": "PROVEN_INFEASIBLE" if proofs else "UNKNOWN",
            "proofs": proofs, "totals": totals}


def floor_search(group, truck):
    """All-floor orthogonal packing with unload stops and longitudinal/lateral CG."""
    t0 = time.perf_counter()
    cargo = [h for o in group for h in o["hus"]]
    mm_length = int((decimal(truck["length_cm"]) * 10
                     - decimal(truck.get("front_clearance_cm", 0)) * 10).to_integral_value(rounding=ROUND_FLOOR))
    mm_width = int((decimal(truck["width_cm"]) * 10).to_integral_value(rounding=ROUND_FLOOR))
    sides = [tuple(int((decimal(h[k]) * 1000).to_integral_value(rounding=ROUND_CEILING)) for k in ("l", "w"))
             for h in cargo]
    if any(l > mm_length or w > mm_width for l, w in sides):
        return dict(status="SIMPLIFIED_GRID_CANNOT_FIT_ONE_HU", certified=False)
    model = cp_model.CpModel()
    x = [model.NewIntVar(0, mm_length - l, f"x{i}") for i, (l, _) in enumerate(sides)]
    y = [model.NewIntVar(0, mm_width - w, f"y{i}") for i, (_, w) in enumerate(sides)]
    model.AddNoOverlap2D(
        [model.NewFixedSizeIntervalVar(v, l, f"ix{i}") for i, (v, (l, _)) in enumerate(zip(x, sides))],
        [model.NewFixedSizeIntervalVar(v, w, f"iy{i}") for i, (v, (_, w)) in enumerate(zip(y, sides))],
    )
    stop = [h.get("unload_seq", 1) for h in cargo]
    for i, j in combinations(range(len(cargo)), 2):
        if stop[i] == stop[j]:
            continue
        first, second = (i, j) if stop[i] < stop[j] else (j, i)
        b1, b2, b3 = [model.NewBoolVar(f"sep{i}_{j}_{axis}") for axis in range(3)]
        model.Add(y[first] + sides[first][1] <= y[second]).OnlyEnforceIf(b1)
        model.Add(y[second] + sides[second][1] <= y[first]).OnlyEnforceIf(b2)
        model.Add(x[first] + sides[first][0] <= x[second]).OnlyEnforceIf(b3)
        model.AddBoolOr([b1, b2, b3])
    masses = [int((decimal(h["kg"]) * 1000).to_integral_value()) for h in cargo]
    mass = sum(masses)
    for axis, (choices, size, low, high) in enumerate(((x, mm_length, 3, 7), (y, mm_width, 2, 8))):
        moment = sum(m * (2 * p + sides[i][axis]) for i, (m, p) in enumerate(zip(masses, choices)))
        model.Add(moment * 10 >= 2 * mass * size * low)
        model.Add(moment * 10 <= 2 * mass * size * high)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = WALL_SECONDS
    solver.parameters.max_deterministic_time = DETERMINISTIC_SECONDS
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 0
    code = solver.Solve(model)
    status = solver.StatusName(code)
    proof = dict(status=status, certified=False, elapsed_seconds=time.perf_counter() - t0,
                 solver_seconds=solver.WallTime(), solver_response=solver.ResponseStats())
    if code not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return proof
    units = {h["id"]: h for h in cargo}
    coordinates = [dict(cargo_id=h["id"], x=solver.Value(x[i]) / 10, y=solver.Value(y[i]) / 10, z=0,
                        dim_x=h["l"] * 100, dim_y=h["w"] * 100, dim_z=h["h"] * 100, orientation=0)
                   for i, h in enumerate(cargo)]
    try:
        ordered = sequence(coordinates, units)
        ordered_check(ordered, units, truck)
    except Rejected as exc:
        proof["native_ordered"] = str(exc).split(":")[0]
        return proof
    independent = check_geometry(group, ordered, truck)
    proof.update(native_ordered="PASS", independent_status=independent["status"],
                 independent_reason=independent["reason"], certified=independent["status"] == "GEOMETRY_CERTIFIED",
                 positions=[{**p, "cargo_id": sha((HASH_SEED + p["cargo_id"]).encode())} for p in ordered])
    return proof


def run(runpath, out):
    screen_path = runpath / "raw/booking-screen/results.json"
    screen = load(screen_path)
    for path, expected in screen["sources"].items():
        assert sha((ROOT / path).read_bytes()) == expected
    cases = frozen_cases(screen)
    out.mkdir(parents=True, exist_ok=False)
    results = []
    for c in cases:
        stage_rows = {}
        for stage, limit in STAGES.items():
            stage_rows[stage] = {**bound(c["members"][stage], c["truck"], limit),
                                 "prior_screen": c["alternative"][stage]}
            assert not (stage_rows[stage]["proofs"] and c["alternative"][stage] == "GEOMETRY_CERTIFIED")
            if c["alternative"][stage] == "GEOMETRY_CERTIFIED":
                stage_rows[stage]["classification"] = "EXISTING_CERTIFICATE"
        results.append(dict(identity=c["identity"], trip_sha256=c["trip_sha256"], observed_model=c["current_model"],
                            candidate_model=c["truck"]["type"], candidate_quote_cents=c["alternative"]["price_cents"],
                            observed_quote_cents=c["observed_quote_cents"], booking_and_final_same=c["same_membership"],
                            final_unready_at_booking=c["final_unready"], stages=stage_rows))
    selected = [i for i, item in enumerate(results) if item["stages"]["booking"]["classification"] == "UNKNOWN"][:MAX_SEARCHES]
    design = dict(frozen_sample_sha256=sha(screen_path.read_bytes()), sample_size=16, paired_model_counts=43,
                  chronological_knownness="actual CALLED ready and open only; final checked retrospectively",
                  candidate_order="first UNKNOWN booking results in unchanged screen row and quote order",
                  candidates=[results[i]["identity"] for i in selected],
                  immutable_trial=dict(wall_seconds=WALL_SECONDS, max_deterministic_time=DETERMINISTIC_SECONDS,
                                       random_seed=0, workers=1, max_attempts=MAX_SEARCHES),
                  model="all-floor, upright fixed direction, 1 mm integer grid, native unload and approximate CG",
                  policy="a simplified search result without a validated layout leaves UNKNOWN",
                  sources=screen["sources"] | {str(f.relative_to(ROOT)): sha(f.read_bytes()) for f in
                       (Path(__file__), Path(__file__).with_name("independent_certificate.py"),
                        ENGINE / "constraints.py", ENGINE / "loading_sequence.py", ENGINE / "pricing_gate.py")})
    save(out / "design-freeze.json", design)
    save(out / "before-search.json", results)
    for i in selected:
        case = cases[i]
        group = case["members"]["booking"]
        actual = case["called"]
        truck = case["truck"]
        check = floor_search(group, truck)
        check["booking_tickets_ready_and_open"] = all(o["ready"] <= actual and o["open"] <= actual for o in group)
        check["prices"] = {"candidate_cents": case["alternative"]["price_cents"],
                           "observed_cents": case["observed_quote_cents"]}
        check["book_economics_gate"] = decision(group, case["lane"], actual,
                                                       truck=truck, lead=case["call_lead"])
        if check["certified"]:
            results[i]["stages"]["booking"]["classification"] = "NEW_CERTIFICATE"
        results[i]["search"] = check
        save(out / "results.json", results)
    save(out / "results.json", results)
    counts = {stage: dict(Counter(item["stages"][stage]["classification"] for item in results)) for stage in STAGES}
    proof_codes = {stage: dict(Counter(code for item in results for code in
                   {p["code"] for p in item["stages"][stage]["proofs"]})) for stage in STAGES}
    prior = {stage: dict(Counter(item["stages"][stage]["prior_screen"] for item in results)) for stage in STAGES}
    same_proven = sum(all(item["stages"][stage]["classification"] == "PROVEN_INFEASIBLE"
                          for stage in STAGES) for item in results)
    summary = dict(counts=counts, unique_reason_counts=proof_codes, prior=prior, jointly_proven=same_proven,
                   trials=[dict(identity=results[i]["identity"], status=results[i]["search"]["status"],
                                certified=results[i]["search"]["certified"]) for i in selected],
                   file_sha256={p.name: sha(p.read_bytes()) for p in sorted(out.glob("*.json"))})
    save(out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.run.resolve(), args.out.resolve())
