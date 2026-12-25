"""Probe admission and witnessed vehicle feasibility on synthetic whole tickets."""
import argparse
import base64
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import sys
import time
from uuid import uuid4

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "warehouse_execution/competition_docks/economic_20h"
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ENGINE)]

from backend import parse
from batch_pack import certify_orders
from constraints import ordered_check
from fleet import TRUCKS
from loading_sequence import sequence
from test_dispatch_safety import isolated_http
from workbench.competition.input import FIELDS, NATIVE, SHEET, orders


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def workbook(groups):
    book = Workbook()
    sheet = book.active
    sheet.title = SHEET
    sheet.append(FIELDS)
    stamp = datetime(2026, 1, 6, 8)
    for ticket, count, lane, revenue in [*groups, ("CTRL", 1, "哈尔滨", 18000)]:
        for i in range(count):
            sheet.append([ticket, f"{ticket}-{i:02d}", "纸箱", 30, 30, 30, 100, 1,
                          "否", "否", 0, 1, lane, stamp, stamp, revenue,
                          "构造示例", "普货", "长方体"])
    buffer = BytesIO()
    book.save(buffer)
    book.close()
    return buffer.getvalue()


def floor_witness(count):
    groups = [("TEST", count, "兰州", 18000)]
    plan = parse(workbook(groups), "几何见证.xlsx")
    order = next(o for o in orders(None, plan)[0] if o["id"] == "TEST")
    truck = TRUCKS["6.8米"]
    hus = {h["id"]: h for h in order["hus"]}
    # A centred floor grid of upright boxes with 1 cm between adjacent boxes.
    x0 = (truck["length_cm"] - (31 * math.ceil(count / 6) - 1)) / 2
    y0 = (truck["width_cm"] - (6 * 31 - 1)) / 2
    layout = [dict(cargo_id=hid, x=x0 + (i // 6) * 31, y=y0 + (i % 6) * 31, z=0,
                   dim_x=30, dim_y=30, dim_z=30, orientation=0)
              for i, hid in enumerate(hus)]
    placed = sequence(layout, hus)
    result = {"units": count, "truck": truck["type"], "placements": placed}
    try:
        ordered_check(placed, hus, truck)
        result["ordered"] = "PASS"
    except ValueError as exc:
        result["ordered"] = str(exc)
    try:
        _, checks = certify_orders([order], placed, "WITNESS", NATIVE, truck)
        result["native"] = {c["rule_id"]: c["status"] for c in checks}
    except ValueError as exc:
        result["native"] = str(exc)
    return result


def api_case(directory, groups):
    directory.mkdir()
    src = workbook(groups)
    (directory / "input.xlsx").write_bytes(src)
    with contextmanager(isolated_http.__wrapped__)(directory) as api:
        def call(endpoint, body=None, expected=200):
            status, payload = api(endpoint, body)
            if status != expected:
                raise RuntimeError(f"{endpoint} returned {status}: {payload}")
            return payload

        dataset = call("competition/import", dict(filename="边界构造.xlsx",
                       base64=base64.b64encode(src).decode("ascii")))
        job = call("competition/start", dict(dataset_id=dataset["dataset_id"],
                   request_id=str(uuid4())), expected=202)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            state = call("competition/state")
            if state["state"] != "running":
                break
            time.sleep(.15)
        save(directory / "state.json", state)
        if state["state"] != "ready":
            raise RuntimeError(str(state.get("error", state["state"])))
        call("competition/save", {"id": job["id"]}, expected=201)
        replay = call("warehouse/result?key=" + job["id"])
        save(directory / "replay.json", replay)
        by_ticket = Counter(load["cargo_id"] for v in replay["vehicles"] for load in v["loads"])
        blocks = Counter(e.get("reason", "") for e in replay["events"]
                         if e["kind"] == "RESOURCE_BLOCK" and e.get("route") == "兰州")
        return {"groups": groups, "input_sha256": hashlib.sha256(src).hexdigest(),
                "eligible_control_loaded": by_ticket["CTRL"], "loaded_units": dict(by_ticket),
                "summary": state["summary"], "test_lane_blocks": dict(blocks),
                "engine_source_hashes": replay["business"]["competition"].get("source_sha256", {})}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New directory for this run")
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    witnesses = [floor_witness(n) for n in (52, 53, 80, 81)]
    save(out / "witnesses.json", witnesses)
    cases = {"single52": [("TEST", 52, "兰州", 18000)],
             "single53": [("TEST", 53, "兰州", 18000)],
             "split53": [("TEST", 52, "兰州", 17900), ("TAIL", 1, "兰州", 100)]}
    results = {}
    for name, groups in cases.items():
        try:
            results[name] = api_case(out / name, groups)
        except Exception as exc:
            results[name] = {"error": f"{type(exc).__name__}: {exc}"}
        save(out / "outcomes.json", results)
    for n, w in zip((52, 53, 80, 81), witnesses):
        print("geometry", n, w["ordered"], len(w["native"]) if isinstance(w["native"], dict) else w["native"])
    for name, row in results.items():
        print(name, row.get("error") or (row["loaded_units"], row["summary"]["pending"], row["test_lane_blocks"]))
    if any("error" in row for row in results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
