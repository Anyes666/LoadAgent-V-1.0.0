"""Read-only projections of synthetic station trajectories at an event-time boundary."""
import csv
import gzip
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

CASE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,139}")
HASH = re.compile(r"[0-9a-f]{64}")
BASE = "/api/research/joint-replay"
HU_LABEL = {
    "ANNOUNCED": "已预报未到场", "ARRIVAL": "外部候位", "STAGE_IN": "入库处理中",
    "READY": "已可用待上报", "KNOWN": "待运", "LOCK": "已预约",
    "LOAD_START": "装车中", "LOAD_REJECT": "待返工", "DEPART": "在途",
    "UNLOAD_START": "卸货中", "HANDOFF": "已交接", "EXCEPTION": "异常结案",
}
TRIP_LABEL = {"BOOK": "已预约", "TRUCK_ARRIVE": "车辆已到场", "LOAD_START": "装车中",
              "LOAD_REJECT": "待返工", "CANCEL": "已取消", "DEPART": "已离场", "LEG_DEPART": "在途",
              "NODE_ARRIVE": "网点候卸", "UNLOAD_START": "网点卸货中", "NODE_DEPART": "已离开网点",
              "TRIP_CLOSE": "车次已结案"}


def _file(base, name):
    path = (base / name).resolve()
    if path.parent != base or not path.is_file():
        raise ValueError("回放文件缺失或超出该批次范围")
    return path


def _folder(base, name):
    path = (base / name).resolve()
    if path.parent != base or not path.is_dir():
        raise ValueError("回放目录未就绪或超出该批次范围")
    return path


def _metadata(case):
    return json.loads(_file(case, "manifest.json").read_text(encoding="utf-8"))


def records(case, stream):
    with gzip.open(_file(case, stream + ".jsonl.gz"), "rt", encoding="utf-8") as file:
        for row in file:
            yield json.loads(row)


def _valid(meta, cid):
    return meta.get("run_id") == cid and meta.get("mode") == "SIMULATION" and meta.get("status") == "SUCCESS"


def _catalog(raw):
    available = []
    for item in sorted(raw.iterdir()):
        if not CASE.fullmatch(item.name) or not item.is_dir() or item.resolve().parent != raw:
            continue
        if not (item / "manifest.json").is_file():
            continue
        meta = _metadata(item.resolve())
        if _valid(meta, item.name):
            available.append({"case": item.name, "method": meta["algorithm_version"], "scenario": meta["scenario"]})
    return {"enabled": True, "cases": available}


def _snapshot_minute(params):
    value = params.get("at")
    if value in (None, ""):
        return None
    if not re.fullmatch(r"[0-9]{1,12}", str(value)):
        raise ValueError("回放分钟须为非负整数")
    return int(value)


def _within(at, minute):
    return minute is None or at <= minute


def _project(events, plans_by_trip, hu_orders):
    stages, trips, complete, declared = {}, {}, {}, set()
    stops = defaultdict(dict)
    reservations = []
    procurement = {}
    for e in events:
        kind = e["kind"]
        hid = e.get("hu_id")
        trip = e.get("trip_id") or e.get("object_id")
        oid = e.get("order_id")
        at = e["at"]
        if kind == "INFO_RECEIVED":
            stages.setdefault(hid, "ANNOUNCED")
            declared.add(oid)
        elif kind in ("ARRIVAL", "STAGE_IN", "READY", "KNOWN", "HANDOFF", "HU_EXCEPTION"):
            stages[hid] = "EXCEPTION" if kind == "HU_EXCEPTION" else kind
            if kind in ("KNOWN", "HANDOFF"):
                declared.add(oid)
        elif kind in ("BOOK", "LOAD_START", "DEPART", "UNLOAD_START", "LOAD_REJECT", "CANCEL"):
            ids = e.get("hu_ids", plans_by_trip[trip]["hu_ids"])
            state = {"BOOK": "LOCK", "CANCEL": "KNOWN"}.get(kind, kind)
            for item in ids:
                stages[item] = state
                declared.add(hu_orders[item])
        if kind == "ORDER_COMPLETE":
            complete[oid] = {"at": at, "on_time": e["on_time"]}
        if kind in TRIP_LABEL:
            summary = trips.setdefault(trip, {"times": {}})
            summary["status"] = TRIP_LABEL[kind]
            if kind in ("BOOK", "TRUCK_ARRIVE", "LOAD_START", "CANCEL", "DEPART", "TRIP_CLOSE"):
                summary["times"][kind] = at
            if kind in ("CANCEL", "LOAD_REJECT") or (kind == "TRIP_CLOSE" and e.get("reason")):
                summary["reason"] = e.get("reason")
        if kind in ("NODE_ARRIVE", "UNLOAD_START", "UNLOAD_END", "NODE_DEPART"):
            stop = stops[trip].setdefault(e["node"], {"node": e["node"]})
            stop[kind] = at
            if kind == "UNLOAD_END":
                stop["remaining"] = e["remaining"]
        if kind == "BOOK":
            interval = {"trip_id": trip, "resource": e["resource"], "purpose": "purchase",
                        "recorded": at, "start": at, "end": None}
            procurement[trip] = interval
            reservations.append(interval)
        elif kind == "PROCUREMENT_RELEASE" and trip in procurement:
            procurement[trip]["end"] = at
        elif kind == "RESOURCE_RESERVED":
            reservations.append({"trip_id": trip, "resource": e["resource"], "purpose": e["purpose"],
                                 "recorded": at, "start": e["start"], "end": e["end"]})
    return stages, trips, stops, reservations, declared, complete


def _order_snapshots(stages, hu_orders, orders, declared, complete, allocations):
    by_order = defaultdict(dict)
    for hid, state in stages.items():
        by_order[hu_orders[hid]][hid] = state
    batches = defaultdict(dict)
    for a in allocations:
        by_trip = batches[a["order_id"]].setdefault(a["trip_id"], {})
        by_trip[a["hu_id"]] = a["state"]
    result = []
    for oid, hs in sorted(by_order.items()):
        contract = orders[oid]
        total = contract["total_hus"] if oid in declared else None
        n_done = sum(s == "HANDOFF" for s in hs.values())
        result.append({"order_id": oid, "line": contract["line"], "total_hus": total,
                       "target": contract.get("node") if oid in declared else None,
                       "split_policy": contract.get("split") if oid in declared else None,
                       "due": contract.get("due") if oid in declared else None,
                       "visible_hus": len(hs), "handed_hus": n_done,
                       "remaining_hus": total - n_done if total is not None else None,
                       "unseen_hus": total - len(hs) if total is not None else None,
                       "available_hus": sorted(h for h, state in hs.items() if state == "KNOWN"),
                       "hu_states": hs, "trip_allocations": batches[oid],
                       "completion": complete.get(oid)})
    return result


def query(params, directory=None):
    configured = directory or os.environ.get("LOADAGENT_JOINT_REPLAY")
    if not configured:
        return {"enabled": False, "cases": []}
    root = Path(configured).resolve()
    raw = _folder(root, "raw")
    cid = params.get("case")
    if not cid:
        return _catalog(raw)
    if not CASE.fullmatch(cid):
        raise ValueError("case ID 无效")
    minute = _snapshot_minute(params)
    case = _folder(raw, cid)
    meta = _metadata(case)
    if not _valid(meta, cid):
        raise ValueError("该批次无可回放的成功仿真轨迹")
    digest = meta.get("data_hash", "")
    if not HASH.fullmatch(digest):
        raise ValueError("输入数据标识无效")
    data = _file(_folder(root, "inputs"), digest + ".json").read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("冻结输入与该批次数据哈希不符")
    world = json.loads(data)
    line = params.get("line")
    choices = [entry["id"] for entry in world["lines"]]
    lines = {entry["id"]: entry for entry in world["lines"] if not line or entry["id"] == line}
    if not lines:
        raise ValueError("未知专线")
    orders = {o["id"]: o for o in world["orders"] if o["line"] in lines}
    hu_orders = {h["id"]: h["order_id"] for h in world["hus"] if h["order_id"] in orders}
    plans_by_trip = {p["trip_id"]: p for p in records(case, "plans") if p["line"] in lines and _within(p["book"], minute)}
    events = []
    for e in records(case, "events"):
        if not _within(e["at"], minute):
            continue
        if (e.get("line") in lines or e.get("hu_id") in hu_orders or e.get("order_id") in orders
                or e.get("trip_id") in plans_by_trip or e.get("object_id") in plans_by_trip
                or e["kind"] == "TAIL_CUTOFF"):
            events.append(e)
    allocations = [a for a in records(case, "allocations")
                   if a["order_id"] in orders and _within(a["at"], minute)]
    stages, trips, observed_stops, resources, declared, complete = _project(events, plans_by_trip, hu_orders)
    closes = {e["order_id"]: e["at"] for e in events if e["kind"] == "ORDER_CLOSE"}
    with _file(case, "costs.csv").open(encoding="utf-8-sig", newline="") as file:
        costs = []
        for row in csv.DictReader(file):
            if row["line"] not in lines:
                continue
            posted = closes.get(row["object_id"]) if row["event"] == "ORDER_CLOSE" else int(row["end"])
            if posted is not None and _within(posted, minute):
                costs.append({**row, "posted_at": posted})
    plans = []
    booked = ("trip_id", "line", "dock", "vehicle_id", "book", "eta", "hu_ids", "stops",
              "placements", "planning_checks", "order_hus", "quote_version", "route_version")
    for trip, archive in plans_by_trip.items():
        stages_at_stops = observed_stops[trip]
        for s in archive.get("stops_actual", []):
            stop = stages_at_stops.get(s["node"], {})
            if "UNLOAD_END" in stop:
                stop["after_unload"] = s["after_unload"]
        plan = dict(archive) if minute is None else {k: archive[k] for k in booked if k in archive}
        plan.update(observed=trips.get(trip, {}), observed_stops=list(stages_at_stops.values()))
        plans.append(plan)
    grouped = defaultdict(dict)
    for hid, state in stages.items():
        grouped[orders[hu_orders[hid]]["line"]][hid] = state
    line_rows = []
    for key, row in lines.items():
        by_hu = grouped[key]
        labels = {h: HU_LABEL[s] for h, s in by_hu.items()}
        line_rows.append({"line": key, "dock": row["dock"], "nodes": row["nodes"], "hu_states": labels,
                          "hu_state_codes": by_hu, "counts": dict(Counter(labels.values())),
                          "available": sorted(h for h, s in by_hu.items() if s == "KNOWN")})
    return {"enabled": True, "mode": "SIMULATION", "case": cid, "method": meta["algorithm_version"],
            "minute": minute, "line_choices": choices, "lines": line_rows, "plans": plans,
            "orders": _order_snapshots(stages, hu_orders, orders, declared, complete, allocations),
            "allocations": allocations, "resource_events": [e for e in events if "resource" in e],
            "resource_intervals": resources, "execution_events": events, "costs": costs,
            "cash_cents": sum(int(r["amount_cents"]) for r in costs),
            "verification_limits": ["采购及作业费率来自仿真合同", "节点时窗、货物尺寸与包装承载使用研究参数",
                                    "真实车辆轴荷、系固、设施净空及叉车操作空间待现场核验"]}

