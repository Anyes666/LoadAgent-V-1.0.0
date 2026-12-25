"""Inspect one trajectory's actual visible requests and candidate results, outside the solver."""
from __future__ import annotations

import argparse
import csv
import importlib
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from workbench.joint_research import execution_rules, policy
from workbench.joint_research.execution import simulate
from workbench.joint_research.packing import PACK_VERSION

from .budget import ROOT
from .reproduce import business
from .runner import encoded, filehash, load, read_rows, save, sha, source_map


def key_for(proposal):
    return proposal["vehicle"], tuple(sorted(proposal["hu_ids"]))


@dataclass(frozen=True)
class Engine:
    planner: object
    simulate: object
    rules: object
    pack_version: str
    identity: str
    provider: str


def archive_engine(batch, identity):
    """Import checked local research modules privately; external solver kernels must match."""
    if len(identity) != 64 or any(c not in "0123456789abcdef" for c in identity):
        raise ValueError("归档源码身份格式无效")
    folder = batch/"source"/identity
    manifest = load(folder/"files.json")
    if sha(encoded(manifest)) != identity:
        raise ValueError("归档源码索引摘要不匹配")
    live = source_map()
    for name, digest in manifest.items():
        if name not in live or filehash(folder/name) != digest:
            raise ValueError(f"归档源码身份无效 {name}")
        if (name.startswith("warehouse_execution/") or name.startswith("workbench/competition/")) and live[name] != digest:
            raise ValueError(f"需要使用匹配归档的外部装载或资源模块 {name}")
    if sha(encoded(live)) == identity:
        return Engine(policy, simulate, execution_rules, PACK_VERSION, identity, "workspace_matches_verified_archive")
    # A copied report can identify a previous version. Load executable history only from
    # the owning project's established research batches, never from a supplied report.
    trusted_root = (ROOT/"artifacts/joint-research").resolve()
    trusted = next((f.resolve() for f in sorted(trusted_root.glob("RUN_*/source/"+identity))
                    if f.resolve().is_relative_to(trusted_root)), None)
    if trusted is None:
        raise ValueError("当前工作树中缺少该归档的原始受控研究快照")
    for name, digest in manifest.items():
        if not (trusted/name).resolve().is_relative_to(trusted) or filehash(trusted/name) != digest:
            raise ValueError(f"受控源码副本摘要不匹配 {name}")
    package_dir = trusted/"workbench/joint_research"
    if any(path.relative_to(trusted).as_posix() not in manifest for path in package_dir.glob("*.py")):
        raise ValueError("归档研究包含未列入源码索引的模块")
    for required in ("__init__", "policy", "execution", "execution_rules", "packing", "packing_checks"):
        if f"workbench/joint_research/{required}.py" not in manifest:
            raise ValueError(f"归档缺少必要研究模块 {required}")
    alias = "_loadagent_trace_" + identity
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        if alias not in sys.modules:
            spec = importlib.util.spec_from_file_location(alias, package_dir/"__init__.py",
                                                          submodule_search_locations=[str(package_dir)])
            package = importlib.util.module_from_spec(spec)
            sys.modules[alias] = package
            spec.loader.exec_module(package)
        return Engine(importlib.import_module(alias+".policy"), importlib.import_module(alias+".execution").simulate,
                      importlib.import_module(alias+".execution_rules"), importlib.import_module(alias+".packing").PACK_VERSION,
                      identity, "verified_archive_modules")
    finally:
        sys.dont_write_bytecode = old


class Observer:
    """Retain only matched requests, after the real planner has returned its decision."""
    def __init__(self, planner, line=None, minute=None):
        self.planner = planner
        self.line = line
        self.minute = minute
        self.call_count = 0
        self.records = []

    def matches(self, line, minute):
        return (self.line is None or self.line == line) and (self.minute is None or self.minute == minute)

    def __call__(self, request, method, config):
        decision = self.planner.decide(request, method, config)
        index = self.call_count
        self.call_count += 1
        if not self.matches(request["line"]["id"], request["now"]):
            return decision
        cache = config["_state"]["pack_cache"]
        p_method = "P0" if method.startswith("P0") else "P1"
        hus = {h["id"]: h for h in request["hus"]}
        vehicles = {v["id"]: v for v in request["vehicles"]}
        retained = {}
        for item in decision["diagnostics"]["proposals"]:
            ids = item["hu_ids"]
            if ids == decision.get("hu_ids") and item["vehicle"] == decision.get("vehicle_id"):
                result, source = decision["packing"], "selected_result"
            else:
                stops = tuple(n for n in request["line"]["nodes"] if any(hus[h]["node"] == n for h in ids))
                vehicle_key = tuple((k, repr(v)) for k, v in sorted(vehicles[item["vehicle"]].items()))
                hu_key = tuple(encoded(hus[h]).decode("utf-8") for h in ids)
                result = cache.get((p_method, stops, vehicle_key, hu_key))
                if result is None:
                    # Earlier project snapshots keyed the visible packing fields directly.
                    fields = ("id","order_id","node","l","w","h","kg","rotate","top_load_kg","can_stack","group","version")
                    legacy_key = tuple(tuple(hus[h].get(k) for k in fields) for h in ids)
                    result = cache.get((p_method, stops, vehicle_key, legacy_key))
                if result and (result["status"],result["reason"]) != (item["status"],item["reason"]):
                    result = None
                source = "planner_cache_at_return" if result is not None else "unretained"
            retained[key_for(item)] = (result, source)
        self.records.append((index, *deepcopy((request, decision, retained))))
        return decision


def predeclared(request, method, config, decision, planner):
    """Reconstruct the frozen pure enumeration from the saved observation. No solver call."""
    if decision["reason"] in ("no released serviceable obligation", "active consolidation window"):
        return {}
    advanced = method in ("P0D1", "P1D1", "J")
    blocks = planner._blocks(request, advanced)
    if not blocks:
        return {}
    vehicles = sorted(request["vehicles"], key=lambda v: (planner._price(v, request["line"]), str(v["id"])))
    items = {}
    for vehicle, cargo, label in planner._options(blocks, vehicles, config.get("hu_cap", 16), advanced):
        if not cargo:
            continue
        base = {"vehicle": vehicle["id"], "hu_ids": [h["id"] for h in cargo]}
        item = items.setdefault(key_for(base), {**base, "predeclared_tags": []})
        item["predeclared_tags"].append(label)
    return items


def remaining(request, selected):
    chosen = set(selected)
    visible = defaultdict(list)
    for hu in request["hus"]:
        visible[hu["order_id"]].append(hu["id"])
    rows = {}
    for oid, o in request["orders"].items():
        assigned = [h for h in visible[oid] if h in chosen]
        rows[oid] = {
            "declared_total": o["total_hus"], "previous_parts": o["parts"],
            "previously_committed_qty": o["total_hus"] - o["remaining_hus"],
            "candidate_hus": assigned,
            "visible_hus_left": [h for h in visible[oid] if h not in chosen],
            "remaining_qty_if_committed": o["remaining_hus"] - len(assigned),
            "currently_unavailable_uncommitted_qty": o["remaining_hus"] - len(visible[oid]),
            "split_policy": o["split"], "due": o["due"], "node": o["node"],
        }
    return rows


def predict(request, item, packed, orders, rules=execution_rules):
    """Conditional trip estimates, using only records available at this request."""
    hs = {h["id"]: h for h in request["hus"]}
    line, s = request["line"], request["settings"]
    vehicle = next(v for v in request["vehicles"] if v["id"] == item["vehicle"])
    ids = item["hu_ids"]
    stops = [n for n in line["nodes"] if any(hs[h]["node"] == n for h in ids)]
    posted = {"procurement": vehicle["price"], "booking": s["booking_cents"], "stop": len(stops)*s["stop_cents"],
              "loading": len(ids)*s["load_hu_cents"], "unloading": len(ids)*s["unload_hu_cents"]}
    fork_class = "heavy" if max(hs[h]["kg"] for h in ids) > s["standard_forklift_max_kg"] else "ordinary_or_heavy"
    result = {"stops": stops, "posted_charges_if_executed_cents": posted,
              "required": {"dock": line["dock"], "forklifts": 1, "lift_class": fork_class,
                           "crew": 1, "procurement_quota": 1, "node_servers_per_stop": 1},
              "timing": None, "cash_estimate_cents": None}
    if not packed or packed["status"] != "feasible":
        result["status"] = "no_retained_feasible_layout"
        return result
    placements = packed["placements"]
    now = request["now"]
    eta = now + vehicle.get("lead_min", s["lead_min"])
    earliest = request["resources"]["earliest_by_vehicle"].get(vehicle["id"])
    load_minutes = rules.duration_for_load(placements, s)
    start = None if earliest is None else rules.at_window(max(eta, earliest), load_minutes, (s["shift_open"], s["shift_close"]))
    if start is None:
        result["status"] = "no_origin_slot_estimate"
        return result
    clock = start + load_minutes
    timing = {"reserved_if_accepted": now, "vehicle_arrival": eta, "load_start": start, "depart": clock,
              "load_minutes": load_minutes, "stops": []}
    charges = dict(posted, origin_wait=max(0,start-eta-s["origin_free_min"])*s["origin_wait_cents_per_min"], node_wait=0)
    charges["split"] = sum(bool(o["candidate_hus"]) and o["previous_parts"] > 0 for o in orders.values()) * s["split_cents"]
    prev = -1
    for node in stops:
        i = line["nodes"].index(node)
        travel = sum(line["travel"][prev+1:i+1])
        arrival = clock + travel
        here = [p for p in placements if hs[p["id"]]["node"] == node]
        service = rules.duration_for_unload(here, s)
        window = line.get("node_windows", {}).get(node, (s["node_open"], s["node_close"]))
        begin = rules.at_window(arrival, service, window)
        if begin is None:
            result.update(status="no_node_window_estimate", timing=timing)
            return result
        clock = begin + service
        charges["node_wait"] += max(0, begin-arrival-s["node_free_min"]) * s["node_wait_cents_per_min"]
        timing["stops"].append({"node":node, "travel_minutes":travel, "window":list(window), "arrival":arrival,
                                "unload_start":begin, "handoff":clock, "service_minutes":service,
                                "hu_ids":[p["id"] for p in here]})
        prev = i
    handoff = {r["node"]: r["handoff"] for r in timing["stops"]}
    order_service = {}
    for oid, order in orders.items():
        if order["candidate_hus"]:
            may_complete = order["remaining_qty_if_committed"] == 0 and order["previous_parts"] == 0
            at = handoff[order["node"]]
            order_service[oid] = {"this_part_handoff":at, "whole_order_completion":at if may_complete else None,
                                  "due":order["due"], "whole_order_on_time":at <= order["due"] if may_complete else None}
    result.update(status="conditional_no_additional_queue", timing=timing, estimated_order_service=order_service,
                  cash_estimate_cents=charges, estimated_trip_charge_subtotal_cents=sum(charges.values()))
    return result


def actual(result, d):
    trip = d.get("trip_id")
    if not trip:
        return {"trip_id": None, "commit_action": d["action"], "reason": d.get("reason"), "ledger": None}
    plan = next(p for p in result["plans"] if p["trip_id"] == trip)
    tripscope = [c for c in result["costs"] if c["object_id"] == trip or c["object_id"].startswith(trip+"/")]
    split_ids = set(plan["order_hus"])
    order_rows = [o for o in result["order_results"] if o["order_id"] in split_ids]
    closing = [c for c in result["costs"] if c["category"] in ("late","exception") and c["object_id"] in split_ids]
    totals = Counter()
    for row in tripscope:
        totals[row["category"]] += row["amount_cents"]
    return {"trip_id":trip, "commit_action":d["action"], "reason":d.get("reason"), "plan":plan,
            "ledger":tripscope, "trip_category_cents":dict(totals), "trip_charge_subtotal_cents":sum(totals.values()),
            "order_results":order_rows, "related_order_close_costs_not_allocated_to_trip":closing}


def explain(request, choice, retained, d, result, method, config, engine):
    variants = predeclared(request, method, config, choice, engine.planner)
    evaluated = {key_for(p): p for p in choice["diagnostics"]["proposals"]}
    # Keep both originally proposed and subsequently feedback-generated outer variables.
    for key, p in evaluated.items():
        variants.setdefault(key, {"vehicle":p["vehicle"], "hu_ids":p["hu_ids"], "predeclared_tags":[]})
    expanded = []
    for key, original in variants.items():
        p = evaluated.get(key)
        item = dict(original)
        if p:
            item.update(hu_ids=p["hu_ids"], evaluation=p)
        else:
            item["evaluation"] = None
        layout, source = retained.get(key, (None, "not_evaluated"))
        item["packing_source"] = source
        item["packing"] = layout
        item["candidate_id"] = sha(encoded([request["now"], request["snapshot"], key]))[:20]
        winner = (p is not None and choice.get("vehicle_id") == key[0]
                  and tuple(sorted(choice.get("hu_ids", []))) == key[1])
        item["disposition"] = ("committed" if d.get("trip_id") else "selected_then_rejected") if winner else (
            "not_evaluated" if p is None else ("feasible_not_selected" if p["status"]=="feasible" else "packing_rejected"))
        vehicle = next(v for v in request["vehicles"] if v["id"] == item["vehicle"])
        item["dependencies"] = {"snapshot":request["snapshot"], "route_version":request["line"].get("route_version"),
                                "spec_version":vehicle.get("spec_version"), "quote_version":vehicle.get("quote_version"),
                                "valid_from":vehicle["valid_from"], "valid_to":vehicle["valid_to"],
                                "packing_version":layout["version"] if layout else engine.pack_version,
                                "templates":{h["id"]:[h.get("template_id"),h.get("template_version")]
                                             for h in request["hus"] if h["id"] in item["hu_ids"]}}
        item["original_order_balance"] = remaining(request, item["hu_ids"])
        item["prediction"] = predict(request, item, layout, item["original_order_balance"], engine.rules)
        item["actual_trip_id"] = d.get("trip_id") if winner else None
        expanded.append(item)
    return {"observed_request":request, "method":method, "config":config, "decision":d,
            "feedback":choice["diagnostics"]["feedback"], "candidates":expanded,
            "realized":actual(result, d)}


def comparison(reference, result, archived=False):
    checks = {}
    for k in ("events","plans","decisions","allocations","costs","order_results"):
        observed = result[k]
        if archived and k == "costs":
            observed = [{name: "" if value is None else str(value) for name, value in row.items()} for row in observed]
        expected_hash = sha(encoded(business(reference[k])))
        actual_hash = sha(encoded(business(observed)))
        checks[k] = {"identical": expected_hash==actual_hash, "reference_sha256": expected_hash, "trace_sha256":actual_hash}
    return {"all_identical":all(c["identical"] for c in checks.values()), "checks":checks}


def trace(world, method, config, *, line=None, minute=None, trip=None, reference=None, archived=False, engine=None):
    config = dict(config)
    if engine is None:
        engine = Engine(policy, simulate, execution_rules, PACK_VERSION, sha(encoded(source_map())), "current_workspace")
    if reference is None:
        reference = engine.simulate(world, method, config)
    if trip:
        prior = next((d for d in reference["decisions"] if d.get("trip_id")==trip), None)
        if not prior or (line is not None and line!=prior["line"]) or (minute is not None and minute!=prior["at"]):
            raise ValueError(f"选定车次与查询条件不匹配 {trip}")
        line, minute = prior["line"], prior["at"]
    observer = Observer(engine.planner, line, minute)
    result = engine.simulate(world, method, {**config, "decision_fn":observer})
    active = [d for d in result["decisions"] if d["action"] != "PASSIVE_WAIT"]
    if len(active) != observer.call_count:
        raise ValueError("策略调用与执行日志长度不一致")
    findings = []
    for index, request, selected, cache in observer.records:
        d = active[index]
        if (d["at"], d["line"], d["snapshot"]) != (request["now"], request["line"]["id"], request["snapshot"]):
            raise ValueError("策略调用与执行快照不匹配")
        if trip is None or d.get("trip_id")==trip:
            findings.append(explain(request, selected, cache, d, result, method, config, engine))
    return {
        "schema_version":"J12-PROPOSAL-TRACE-1", "method":method, "query":{"line":line,"minute":minute,"trip":trip},
        "source_digest":engine.identity, "engine_source":engine.provider, "input_digest":sha(encoded(world)),
        "assessment":"业务轨迹一致性请读取 comparison。预测只使用该次策略公开观察，实际结算在轨迹结束后关联。",
        "estimate_basis":[
            "采购价、计价单位、免费段、作业分钟与场站、网点日窗口均取自本次公开规则。",
            "最早可订时刻为公共资源快照中的一分钟空档。模型估计完整服务段处于开放班次，假设无后续资源抢占、额外排队、迟到、路况变化或试装失败。",
            "拆分估计假设同票先前已承诺的车先行发运。估计小计限本车现金项目，整票违约、筛查失败、场外溢出、未来余货清运及未知效用须另行结算。",
            "缺少已核验布局的候选仅展示若实际履行的报价项目。未执行的候选没有反事实实际费用。",
            "predeclared_tags由同一版本的纯提案枚举函数离线复算。evaluation和feedback取自真实策略调用记录。"
        ],
        "comparison":comparison(reference, result, archived),
        "matched_decisions":findings,
        "passive_waits":[d for d in result["decisions"] if not trip and d["action"]=="PASSIVE_WAIT"
                         and observer.matches(d["line"],d["at"])],
    }


def read_archive(raw):
    manifest = load(raw/"manifest.json")
    if manifest["status"] != "SUCCESS":
        raise ValueError("归档轨迹未成功结束")
    engine = archive_engine(raw.parent.parent, manifest["source_digest"])
    input_file = raw.parent.parent/"inputs"/(manifest["data_hash"]+".json")
    if filehash(input_file) != manifest["data_hash"]:
        raise ValueError("归档输入摘要不匹配")
    spec = load(raw.parent.parent/"specs"/(raw.name+".json"))
    if sha(encoded(spec)) != manifest["config_hash"]:
        raise ValueError("归档配置摘要不匹配")
    if spec["method"] != manifest["algorithm_version"] or spec.get("config", {}) != manifest["config"]:
        raise ValueError("归档方法、配置与清单不一致")
    ref = {k:read_rows(raw/(k+".jsonl.gz")) for k in ("events","plans","decisions","allocations","order_results")}
    with (raw/"costs.csv").open(encoding="utf-8-sig", newline="") as f:
        ref["costs"] = list(csv.DictReader(f))
    return load(input_file), spec["method"], spec.get("config",{}), ref, engine


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path, help="一条已成功归档轨迹的 raw/<case> 目录")
    source.add_argument("--world", type=Path, help="独立输入 JSON，分别运行基线和观察重放")
    parser.add_argument("--method", choices=("P0D0","P1D0","P0D1","P1D1","J"))
    parser.add_argument("--config", type=Path, help="研究方法配置 JSON，仅用于 --world")
    parser.add_argument("--line")
    parser.add_argument("--minute", type=int)
    parser.add_argument("--trip")
    parser.add_argument("--cpu", type=int, help="本进程可用的逻辑 CPU 编号")
    parser.add_argument("--output", type=Path, help="未存在的输出 JSON，省略时使用标准输出")
    args = parser.parse_args(argv)
    if args.cpu is not None:
        import psutil
        proc = psutil.Process()
        if args.cpu not in proc.cpu_affinity():
            parser.error("--cpu 不在本进程的可用核心中")
        proc.cpu_affinity([args.cpu])
    if args.archive:
        if args.method or args.config:
            parser.error("归档路径自带方法和配置")
        world, method, config, reference, engine = read_archive(args.archive.resolve())
    else:
        from workbench.joint_research.scenarios import load_world
        if not args.method:
            parser.error("--world 需要 --method")
        world, method = load_world(args.world), args.method
        config, reference, engine = load(args.config) if args.config else {}, None, None
    report = trace(world, method, config, line=args.line, minute=args.minute, trip=args.trip,
                   reference=reference, archived=bool(args.archive), engine=engine)
    if args.output:
        save(args.output, report)
    else:
        print(json.dumps(report, ensure_ascii=False))
    return 0 if report["comparison"]["all_identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

