"""Local read-only lineage joins. No names, waybills or raw rows in public products."""
from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal

import openpyxl

from experiments.linyi_mech.supply import fixed_world, enterprise
from experiments.linyi_v21.cargo import reconstruct
from experiments.linyi_v21.inputs import ROOT, check, digest, lines, read

HERE = ROOT / "experiments/linyi_cargo_fit"
OLD = ROOT / "experiments/linyi_mech"
V21 = ROOT / "experiments/linyi_v21"
AUTO = ROOT / "experiments/linyi_automation"
PRIVATE = ROOT.parent / "企业数据"
CONTRACT = read(HERE / "contract.json")
PROFILES = CONTRACT["profiles"]


def unique(records, key="id"):
    out = {}
    for record in records:
        value = record[key]
        check(value not in out and value is not None, "non-unique source key")
        out[value] = record
    return out


def attach(raw, digest11, links, stops, orders, estimates):
    seen, bills, backref = set(), set(), {}
    book = openpyxl.load_workbook(raw, read_only=True, data_only=True)
    try:
        sheet = book.worksheets[0]
        rows = sheet.values
        header = list(next(rows))
        for name in ("运单号", "货物名称", "目的网点", "开单时间", "件数", "重量", "体积", "合计运费"):
            check(header.count(name) == 1, "invalid header " + name)
        for i, values in enumerate(rows, 2):
            if i not in links:
                continue
            rec = dict(zip(header, values))
            key = hashlib.sha256(f"{digest11}|{sheet.title}|{i}".encode()).hexdigest()[:20]
            check(links[i]["sheet"] == sheet.title and links[i]["id"] == key
                  and key not in seen and key in orders, "source row identity")
            seen.add(key)
            bill = str(rec["运单号"] or "").strip()
            check(bill and bill not in bills, "blank or duplicate waybill in selected cohort")
            bills.add(bill)
            order = orders[key]
            check(stops.get(rec["目的网点"]) == order["candidate_stop_id"], "destination mismatch")
            opened = datetime.fromisoformat(str(rec["开单时间"]))
            check(opened == datetime.fromisoformat(order["opened"])
                  and opened.date().isoformat() == CONTRACT["date"], "wrong date or time")
            for label, col in [("件数", "pieces"), ("重量", "weight_raw"), ("体积", "volume_raw"),
                               ("合计运费", "freight_raw")]:
                check(Decimal(str(rec[label])) == Decimal(str(order[col])), "source mismatch " + label)
            check(order["warehouse_in_record"] is None and order["deadline_if_record_is_scan"] is None,
                  "unsupported scan assignment")
            order.update(year=2026, scan_proxy=estimates[key]["scan_estimate"], clock_source="clock-v1-estimate",
                         name_for_rules=re.sub(r"\s+", "", str(rec["货物名称"] or "")))
            backref[key] = dict(workbook="F11", sha256=digest11, sheet=sheet.title, row=i,
                                source_key=key, linked_by="sha256+sheet+row", waybill_unique=True)
        check(seen == set(orders) and len(bills) == len(links) == CONTRACT["sample"], "loss in attachment")
    finally:
        book.close()
    return backref


def acquire(pinned):
    cfg = read(V21 / "development.json")
    settings = read(OLD / "settings.json")
    nodes, vehicles, parent = fixed_world(settings)
    upstream = ROOT / "artifacts/linyi_v21" / settings["source"]["parent_run"]
    legacy = ROOT / "artifacts/linyi_mech" / CONTRACT["legacy_run"]
    src = PRIVATE / cfg["source_dir"]
    ext = ROOT.parent / parent["private_output"]

    def pin(name, path, sha=None):
        check(name not in pinned, "reused input alias")
        current = digest(path)
        check(sha is None or current == sha, "source mismatch " + name)
        pinned[name] = (path, current)
        return path

    for name, sha in CONTRACT["sha256"].items():
        if name != "F11":
            pin(name, ROOT / name, sha)
    pin("parent_manifest", upstream / "manifest.json", settings["source"]["parent_sha256"])
    pin("vehicles", upstream / "vehicles.json", parent["outputs"]["vehicles.json"])
    upstream_summary = read(pin("source_summary", upstream / "summary.json", parent["outputs"]["summary.json"]))["2026"]
    scope = read(pin("network", V21 / "scope.json", settings["source"]["scope_sha256"]))
    for name, sha in scope["files"].items():
        pin(name, ROOT / name, sha)
    prev = read(pin("cell_manifest", legacy / "manifest.json"))
    check(prev["status"] == "SUCCESS" and prev["outputs"]["summary.json"] == digest(legacy / "summary.json")
          and prev["source_hashes"]["experiments/linyi_mech/supply.py"] == digest(OLD / "supply.py"),
          "legacy cell reference")
    inventory = pin("inventory", ROOT / "research/r32_real_data_audit/Data_Inventory.md")
    paths = [PRIVATE / ln.split("|")[2].strip() for ln in inventory.read_text(encoding="utf-8-sig").splitlines()
             if ln.startswith("| F") and ln.split("|")[1].strip() == "F11"
             and ln.split("|")[2].strip().endswith(".xlsx")]
    check(len(paths) == 1 and paths[0].resolve().is_relative_to(PRIVATE.resolve()), "F11 location")
    hashes = cfg["reference_hashes"]
    manifest = read(pin("extension", src / "manifest.json", hashes["manifest"]))
    clock = read(pin("clock", src / "clock_manifest.json", hashes["clock"]))
    templates = read(pin("templates", PRIVATE / "企业训练数据集_v1/config/geometry_rules.json", hashes["templates"]))
    check(clock["source"] == hashes["manifest"] and cfg["clock_seed"] == CONTRACT["clock_seed"], "clock identity")
    raw = pin("F11", paths[0], CONTRACT["sha256"]["F11"])
    check(manifest["inputs"]["F11"] == pinned["F11"][1], "F11 identity")
    mapping = pin("stop_mapping", ROOT / "acceptance/临沂V2场景审计_20261213_193154/25点证据.csv", manifest["mapping"])
    with mapping.open(encoding="utf-8-sig", newline="") as f:
        stops = {r["到达部门原标签"]: r["研究点号"] for r in csv.DictReader(f)}
    check(set(stops.values()) == set(nodes), "point coverage")
    for name in ("orders_2026.jsonl", "private_link.jsonl"):
        pin(name, src / name, manifest["outputs"][name])
    estimates = unique(r for r in lines(pin("clock_2026", src / "estimated_clock_2026_v1.jsonl", clock["sha256"]))
                       if r["seed"] == CONTRACT["clock_seed"])
    orders = unique(lines(src / "orders_2026.jsonl"))
    links = unique((r for r in lines(src / "private_link.jsonl") if r["source"] == "F11"), "row")
    check(set(orders) == set(estimates) and all(nodes[o["candidate_stop_id"]] == o["lane_id"]
                                              for o in orders.values()), "source coverage")
    refs = attach(raw, pinned["F11"][1], links, stops, orders, estimates)
    shapes = {}
    for profile in PROFILES:
        name = f"2026_{profile}.jsonl"
        archived = unique(lines(pin(name, ext / name, parent["private_hashes"][name])))
        check(orders.keys() == archived.keys(), "profile cohort drift")
        for key, order in orders.items():
            result = reconstruct(order, templates, cfg["cargo"], profile)
            result["mm"] = list(result["mm"])
            check(result == archived[key] and not result["physical_execution_allowed"]
                  and not result["allow_stack"] and not result["allow_rotate"], "profile drift " + profile)
        shapes[profile] = archived
    old_orders, old_units, old_info = enterprise(settings, parent)
    controls = CONTRACT["controls"]
    check(len(old_orders) == controls["old_count"] and len(old_units) == controls["old_units"]
          and sum(x["pieces"] for x in old_units) == controls["old_pieces"]
          and old_info["partition"] == read(legacy / "summary.json")["coverage"]["partition"],
          "legacy replication failed")
    alias = {key: f"C{i:04d}" for i, key in enumerate(sorted(orders), 1)}
    return dict(orders=orders, shapes=shapes, alias=alias, refs=refs, old_keys=set(unique(old_orders)),
                old_units=unique(old_units, "order"), old_partition=old_info["partition"], nodes=nodes,
                equipment=settings["unit"], scene=read(AUTO / "scene.json"), vehicles=vehicles,
                generic_ratio=templates["templates"]["RECTANGULAR_PACKAGED_GOODS"]["ratio"],
                max_volume_rounding_pct=cfg["cargo"]["max_volume_rounding_pct"],
                comparison=upstream_summary, n_labels=len({o["name_for_rules"] for o in orders.values()}))


def verify_unchanged(pinned):
    for key, (path, sha) in pinned.items():
        check(digest(path) == sha, "input changed during run " + key)


def hashes_of(pinned):
    return {k: sha for k, (_, sha) in pinned.items()}


def dump_lines(path, rows):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        for rec in rows:
            f.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
