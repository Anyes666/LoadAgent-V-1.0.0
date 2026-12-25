"""Read-only join of the R32 and V2.1 controlled records. No raw names in outputs."""
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from math import prod
from pathlib import Path

from experiments.linyi_continuous import economics
from experiments.linyi_service import strip

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PRIVATE = ROOT.parent / "企业数据"
DAY = 86400


def check(ok, why):
    if not ok:
        raise ValueError(why)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def lines(path):
    with path.open(encoding="utf-8-sig") as f:
        for line in f:
            yield json.loads(line)


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def scaled(x, multiple):
    val = Decimal(str(x)) * multiple
    check(val.is_finite() and val == int(val), "unit conversion")
    return int(val)


def join(cfg, manifest):
    r32 = ROOT / "research/r32_real_data_audit"
    prior = PRIVATE / cfg["prior"]
    pack = PRIVATE / cfg["pack"]
    paths = dict(source=prior/"manifest.json", orders=r32/"data/Orders.csv", batches=r32/"data/VehicleTrips.csv",
                 shape_manifest=ROOT/"artifacts/linyi_v21"/cfg["shapes"]/"manifest.json",
                 inventory=r32/"manifests/inventory.json", warehouse=ROOT/"experiments/linyi_v21/development.json",
                 vehicles=pack/"CONT_vehicles.json", terms=pack/"priorPolicy.json",
                 strip=Path(strip.__file__), economics=Path(economics.__file__))

    def pin(name, path, value):
        key = path.relative_to(ROOT.parent).as_posix() if name[:1] != 'F' else '企业数据/' + name
        digest = sha(path)
        manifest[name] = dict(reference=key, sha256=digest)
        check(value == digest, "source mismatch " + name)
        return path

    for k, f in paths.items():
        pin(k, f, cfg["pins"][k])
    meta = read(paths["source"])
    parent = read(paths["shape_manifest"])
    check(parent["status"] == "SUCCESS", "shape batch status")
    shape_path = ROOT.parent / parent["private_output"]
    check(shape_path.parent.parent == PRIVATE and shape_path.name == cfg["shapes"], "shape reference")
    inventory = read(paths["inventory"])
    for entry in inventory[:8]:
        name = entry["source"]
        check(entry["sha256"] == meta["inputs"][name], "raw parent")
        pin(name, PRIVATE / entry["file"], entry["sha256"])

    def records(key):
        file = key + ".jsonl"
        return lines(pin(key, prior/file, meta["outputs"][file]))

    originals = {q["id"]: q for q in records("orders_2025")}
    refs = {f"{q['source']}:{q['row']}": q["id"] for q in records("private_link") if q["id"] in originals}
    audit = {q["id"]: q for q in records("audit_only") if q["id"] in originals}
    exp = cfg["expected"]
    check(len(originals) == len(refs) == len(audit) == exp["mapped"], "mapping counts")
    anchor = datetime.fromisoformat(cfg["origin"])

    def sec(text):
        dt = datetime.fromisoformat(text)
        check(dt.tzinfo is None and dt.microsecond == 0, "local seconds")
        return int((dt - anchor).total_seconds())

    found, groups, count = set(), defaultdict(list), 0
    for row in table(paths["orders"]):
        if row["ref"][:3] not in meta["inputs"] or row["ref"][:3] > "F07":
            continue
        count += 1
        if row["ref"] not in refs:
            continue
        key = refs[row["ref"]]
        q = originals[key]
        check(key not in found and row["origin"] and row["destination"], "unique source")
        found.add(key)
        check(sec(row["opened"]) == sec(q["opened"]) and sec(row["warehouse_in"]) == sec(q["warehouse_in_record"]),
              "timestamp match")
        for a, b in [("kg","weight_raw"), ("m3","volume_raw"), ("pieces","pieces"), ("ticket_freight","freight_raw")]:
            check(Decimal(row[a]) == Decimal(str(q[b])), "quantity match " + a)
        groups[row["origin"], q["candidate_stop_id"]].append((key, row))
    check(count == exp["source"] and found == originals.keys(), "coverage")
    ranked = sorted(groups.values(), key=len, reverse=True)
    selected = ranked[0]
    check(len(selected) == exp["tickets"] > len(ranked[1]), "scope not unique")
    batches = {b["trip_id"]: b for b in table(paths["batches"]) if b["ref"].startswith("F08:")}
    check(len(batches) == 2407, "F08 count")
    linked, rows = Counter(), []
    for key, row in selected:
        q = originals[key]
        scan = sec(row["warehouse_in"])
        loaded = sec(row["loaded"])
        batch = batches.get(row["line_batch"])
        check(q["candidate_stop_id"] == exp["stop"] and 0 <= scan < cfg["days"]*DAY, "date / stop")
        check((loaded < scan) == audit[key]["loaded_before_recorded_inbound"]
              and bool(batch) == audit[key]["matched_batch"], "audit match")
        if batch:
            check(row["destination"] == batch["destination"] and row["origin"] == batch["origin"], "route")
            linked[row["line_batch"]] += 1
        rows.append(dict(key=key, ref=row["ref"], scan=scan, opened=sec(row["opened"]),
                         reversed_load=loaded < scan, matched=bool(batch),
                         reversed_departure=bool(batch and sec(batch["departure"]) < scan),
                         pieces=int(q["pieces"]), grams=scaled(q["weight_raw"], 1000),
                         declared=scaled(q["volume_raw"], 10**9), freight=scaled(q["freight_raw"], 100)))
    rows.sort(key=lambda r: (r["scan"], r["key"]))
    for i, z in enumerate(rows):
        z["i"] = i
        check(min(z["pieces"], z["grams"], z["declared"]) > 0, "nonpositive dimensions")
    check([sum(z[k] for z in rows) for k in ("pieces","grams","declared")] ==
          [exp[k] for k in ("pieces","grams","volume")], "frozen totals")
    history = dict(sources=count, mapped=len(found), groups=list(map(len,ranked)),
                   linked=sum(linked.values()), batches=len(linked),
                   batch_headers=sum(int(batches[k]["tickets"]) for k in linked),
                   exact_counts=sum(int(batches[k]["tickets"]) == n for k,n in linked.items()),
                   reversed_load=sum(r["reversed_load"] for r in rows),
                   reversed_departure=sum(r["reversed_departure"] for r in rows),
                   opened_later=sum(r["opened"] > r["scan"] for r in rows),
                   recorded_transport_fen=sorted(scaled(batches[k]["transport_fee"], 100) for k in linked))
    profiles = {}
    for name in cfg["profiles"]:
        file = "2025_" + name + ".jsonl"
        items = {q["id"]: q for q in lines(pin(file, shape_path/file, parent["private_hashes"][file]))}
        check(items.keys() == originals.keys(), "geometry lineage")
        group = []
        for z in rows:
            c = items[z["key"]]
            check(not any(c[k] for k in ("measured","allow_rotate","allow_stack","physical_execution_allowed")),
                  "shape semantics")
            check((z["scan"],z["grams"],z["declared"],z["pieces"]) ==
                  (sec(c["scan_proxy"]),c["weight_g"],c["declared_mm3"],c["pieces"]), "shape quantities")
            check(c["outer_mm3"] == prod(c["mm"])*z["pieces"] >= z["declared"] and min(c["mm"]) > 0,
                  "volume enclosure")
            group.append(dict(z, mm=c["mm"], basis=c["basis"], template=c["template"], outer=c["outer_mm3"]))
        profiles[name] = group

    fleet = [q for q in read(paths["vehicles"])["templates"] if q["source"]=="CONTRACT"]
    fleet.sort(key=lambda x: x["mm"][0])
    terms = read(paths["terms"])
    cost = economics.policy()
    wh = read(paths["warehouse"])["warehouse"]
    check([v["mm"][0] for v in fleet[-2:]] == cfg["truck_mm"] and len(fleet) == 5, "fleet selection")
    check(all(v["quantity"]==2 and v["turn_s"]==172800 and v["response_s"]==terms["response"]==1800
              for v in fleet), "fleet availability")
    check([terms["ticketFenHour"], terms["vehicleFenHour"], terms["deadline"], terms["target"]] ==
          [cost["freight_wait_fen_per_ticket_hour"], cost["vehicle_wait_fen_per_truck_hour"],
           cfg["allowed_s"],cost["gross_target_fen"]], "charges")
    check((strip.END,strip.GAP,terms["gate"],terms["dock"],wh["per_unit_s"],wh["lift_g"]) ==
          (150,50,45,415,30,2000000), "inherited timings / envelope")
    settings = dict(fleet=fleet, gate=terms["gate"], dock=terms["dock"], unit=wh["per_unit_s"],
                    lift=wh["lift_g"], lift_mm=cfg["lift_mm"], cadence=cfg["waves_s"],
                    deadline=terms["deadline"], price=cost, days=cfg["days"])
    return rows, profiles, settings, history
