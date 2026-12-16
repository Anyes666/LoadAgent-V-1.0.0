"""Pin observed fields and join by workbook SHA, sheet and row. Never emit raw labels."""
import csv
import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import openpyxl

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def lines(path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            yield json.loads(line)


def network(scope):
    for name, value in scope["files"].items():
        check(digest(ROOT / name) == value, "frozen scope hash mismatch: " + name)
    world = read(ROOT / next(name for name in scope["files"] if name.endswith(".json")))
    for origin, field in [("business", "rules_from_discussion"), ("research", "proposed_research_defaults")]:
        check(all(world[field][k] == v for k, v in scope[origin].items()), origin)
    nodes = {s["id"]: r["id"] for r in world["lines"] for s in r["candidate_stops"]}
    check([len(set(nodes.values())), len(nodes)] == scope["network"], "network size")
    return nodes


def load_inputs(cfg, scope, hashes):
    nodes = network(scope)
    private = ROOT.parent / "企业数据"
    src = private / cfg["source_dir"]
    inventory = ROOT / "research/r32_real_data_audit/Data_Inventory.md"
    paths = {"manifest": src / "manifest.json", "clock": src / "clock_manifest.json",
             "templates": private / "企业训练数据集_v1/config/geometry_rules.json",
             "fleet": ROOT / "warehouse_execution/competition_docks/economic_20h/fleet.py",
             "inventory": inventory}
    original = {s.split("|")[1].strip(): private / s.split("|")[2].strip()
                for s in inventory.read_text(encoding="utf-8-sig").splitlines()
                if s.startswith("| F") and s.split("|")[2].strip().endswith(".xlsx")}

    def pin(table, expected):
        for ident, path in table.items():
            hashes[ident] = digest(path)
            if ident in expected:
                check(hashes[ident] == expected[ident], "source mismatch: " + ident)

    pin(paths, cfg["reference_hashes"])
    meta, clock = read(paths["manifest"]), read(paths["clock"])
    check(clock["source"] == hashes["manifest"], "clock parent")
    files = {"estimated_clock_2026_v1.jsonl": clock["sha256"],
             **{k: v for k, v in meta["outputs"].items() if k != "audit_only.jsonl"}}
    pin({name: src / name for name in files}, files)
    mapping = ROOT / "acceptance/临沂V2场景审计_20261213_193154/25点证据.csv"
    pin({"mapping": mapping}, {"mapping": meta["mapping"]})
    with mapping.open(encoding="utf-8-sig", newline="") as stream:
        stops = {a["到达部门原标签"]: a["研究点号"] for a in csv.DictReader(stream)}
    check(set(stops.values()) == set(nodes), "point map")
    orders = {}
    for year in cfg["year_sets"]:
        for e in lines(src / f"orders_{year}.jsonl"):
            check(e["id"] not in orders and nodes[e["candidate_stop_id"]] == e["lane_id"], "duplicate or lane")
            orders[e["id"]] = dict(e, year=year)
    estimates = {}
    for estimate in lines(src / "estimated_clock_2026_v1.jsonl"):
        if estimate["seed"] == cfg["clock_seed"]:
            key = estimate["id"]
            check(key not in estimates and orders[key]["year"] == 2026, "bad estimate")
            estimates[key] = estimate["scan_estimate"]
    check(set(estimates) == {k for k, v in orders.items() if v["year"] == 2026}, "clock coverage")
    refs = defaultdict(dict)
    for row in lines(src / "private_link.jsonl"):
        k, i = row["source"], row["row"]
        check(i not in refs[k], "duplicate source")
        refs[k][i] = row
    pin({key: original[key] for key in refs}, meta["inputs"])
    seen = set()
    for k, lookup in sorted(refs.items()):
        book = openpyxl.load_workbook(original[k], data_only=True, read_only=True)
        try:
            sheet = book.worksheets[0]
            data = sheet.values
            header = list(next(data))
            for i, values in enumerate(data, 2):
                if i not in lookup:
                    continue
                row = dict(zip(header, values))
                ident = hashlib.sha256(f"{hashes[k]}|{sheet.title}|{i}".encode()).hexdigest()[:20]
                check(lookup[i]["sheet"] == sheet.title and ident == lookup[i]["id"] and ident not in seen,
                      "private key mismatch")
                seen.add(ident)
                e = orders[ident]
                check(stops[row["目的网点"]] == e["candidate_stop_id"], "stop mismatch")
                check(datetime.fromisoformat(str(row["开单时间"])) == datetime.fromisoformat(e["opened"]), "open")
                for column, field in [("件数", "pieces"), ("重量" if k == "F11" else "重量(KG)", "weight_raw"),
                                      ("体积", "volume_raw"), ("合计运费", "freight_raw")]:
                    check(Decimal(str(row[column])) == Decimal(str(e[field])), "changed source: " + field)
                if k != "F11":
                    check(datetime.fromisoformat(str(row["入库时间"])) ==
                          datetime.fromisoformat(e["warehouse_in_record"]), "inbound time")
                else:
                    check(e["warehouse_in_record"] is None, "observed time overwritten")
                e["scan_proxy"] = e["warehouse_in_record"] or estimates[ident]
                e["clock_source"] = "reported_inbound_proxy" if k != "F11" else "clock-v1-estimate"
                e["name_for_rules"] = re.sub(r"\s+", "", str(row["货物名称"] or ""))
        finally:
            book.close()
        check(digest(original[k]) == hashes[k], "input changed")
    check(seen == set(orders) and sum(map(len, refs.values())) == len(seen), "lost source row")
    return list(orders.values()), read(paths["templates"]), paths["fleet"]
