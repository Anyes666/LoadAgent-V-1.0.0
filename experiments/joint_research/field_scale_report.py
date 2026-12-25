"""Compare paired field, split and scale experiments using saved inputs, events and ledgers."""
import argparse
import csv
import gzip
import hashlib
import json
import math
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from statistics import mean


def read_json(path):
    return json.loads(path.read_bytes())


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def records(run, name):
    with gzip.open(run / (name + ".jsonl.gz"), "rt", encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def save_csv(path, rows):
    if not rows:
        return
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        writer.writerows(rows)


def source_input(batch, manifest):
    return (batch / "raw" / manifest["run_id"] / manifest["input"]).resolve()


@lru_cache(maxsize=5)
def world_descriptors(path):
    payload = path.read_bytes()
    world = json.loads(payload)
    # Every other world field must be identical for a field-regime pair.
    hidden = {k: v for k, v in world.items() if k not in ("quality", "hus", "provenance")}
    hidden["provenance"] = {k: v for k, v in world["provenance"].items() if k != "observation_regime"}
    regime = {"observed", "observation_basis", "dimensions_certified"}
    hidden["hus"] = [{k: v for k, v in h.items() if k not in regime} for h in world["hus"]]
    lines = {ln["id"]: ln for ln in world["lines"]}
    external = []
    for order in world["orders"]:
        line = lines[order["line"]]
        external.append((order["id"], line["base_route"], line["nodes"].index(order["node"]),
                         order["due"], order["total_hus"], order.get("split")))
    for hu in world["hus"]:
        external.append({k: v for k, v in hu.items() if k != "node"})
    demand_unsplit = [(o["id"], o["line"], o["node"], o["due"], o["total_hus"])
                      for o in world["orders"]]
    physical_changed = sum(any(h["observed"][k] != h[k] for k in ("l", "w", "h")) for h in world["hus"])
    return world, digest(hidden), digest(external), digest([demand_unsplit, world["hus"]]), physical_changed, hashlib.sha256(payload).hexdigest()


def inspect(batch, job, group):
    name, spec = job["id"], job["spec"]
    run = batch / "raw" / name
    manifest = read_json(run / "manifest.json")
    if manifest["status"] != "SUCCESS":
        raise ValueError(f"{name} 未形成有效完整轨迹，不能纳入已完成报告")
    metrics = read_json(run / "metrics.json")
    world, hidden, external, split_world, changed, stored_hash = world_descriptors(source_input(batch, manifest))
    if manifest["data_hash"] != stored_hash:
        raise ValueError(f"{name} 所引用输入的实际字节与清单不一致")
    orders = list(records(run, "order_results"))
    by_order = {o["order_id"]: o for o in orders}
    hi = {h["id"]: h for h in world["hus"]}
    totals = Counter()
    cost_by_line = Counter()
    cost_by_object = defaultdict(Counter)
    with (run / "costs.csv").open(encoding="utf-8-sig", newline="") as stream:
        for cost in csv.DictReader(stream):
            amount = int(cost["amount_cents"])
            if int(cost["quantity"]) * int(cost["unit_rate_cents"]) != amount:
                raise ValueError(f"{name} 费用行重算不符")
            totals[cost["category"]] += amount
            cost_by_line[cost["line"]] += amount
            cost_by_object[cost["object_id"]][cost["category"]] += amount
    events = Counter()
    measured_hus = set()
    times = defaultdict(dict)
    for e in records(run, "events"):
        kind = e["kind"]
        events[kind] += 1
        if kind == "MEASURED":
            measured_hus.add(e["hu_id"])
        if kind in ("ARRIVAL", "STAGE_IN", "KNOWN", "HANDOFF"):
            times[e["hu_id"]][kind] = e["at"]
    cancelled = []
    reject_reasons = Counter()
    handed = {}
    for p in records(run, "plans"):
        if p["status"] == "cancelled":
            cancelled.append(p)
            reject_reasons[p.get("cancel_reason") or "unspecified"] += 1
        for s in p.get("stops_actual", []):
            for hid in s["hu_ids"]:
                handed[hid] = (p["trip_id"], p["book"], p.get("depart"), s["arrive"], s["start"], s["end"])
    diag = Counter()
    for d in records(run, "decisions"):
        x = d.get("diagnostics") or {}
        diag["timed_out_decisions"] += int(x.get("timeout_count", 0) > 0)
        diag["timeout_incumbent"] += int(x.get("timeout_count", 0) > 0 and d["action"] == "RELEASE")
        diag["timeout_wait"] += int(x.get("timeout_count", 0) > 0 and d["action"] == "WAIT")
        diag["passive_procurement"] += int(d["reason"] == "procurement_capacity")
    lags = sorted(c["ms"] for c in records(run, "cycles"))
    q = [lags[max(0, math.ceil(p * len(lags)) - 1)] if lags else 0 for p in (.5, .95, 1)]
    n, completed, ontime = len(orders), sum(o["complete_at"] is not None for o in orders), sum(o["on_time"] for o in orders)
    if (sum(totals.values()), completed, ontime, events["HANDOFF"], len(cancelled)) != (
        metrics["cash_cents"], metrics["completed_orders"], metrics["on_time_orders"],
        metrics["delivered_hus"], events["CANCEL"]
    ):
        raise ValueError(f"{name} 订单/费用/事件/计划汇总与落库指标不符")
    if any(abs(x - metrics[k]) > 0.01 for x, k in zip(q, ("cycle_ms_p50", "cycle_ms_p95", "cycle_ms_max"))):
        raise ValueError(f"{name} 单周期分位数重算不符")
    fields = spec["world"]
    row = {"group": group, "run_id": name, "method": spec["method"], **fields,
           "batch_source_id": manifest["source_digest"], "input_sha256": manifest["data_hash"],
           "hidden_sha256": hidden, "source_demand_sha256": external, "split_world_sha256": split_world,
           "cash_cents": sum(totals.values()), "orders": n, "completed": completed, "on_time": ontime,
           "delivered_hus": events["HANDOFF"], "hus": len(hi), "lines": len(world["lines"]),
           "changed_dim_hus": changed, "measure_events": events["MEASURED"], "measured_unique_hus": len(measured_hus),
           "booking_count": events["BOOK"], "cancel_count": len(cancelled), "trips": events["DEPART"],
           "cancel_reasons": json.dumps(dict(sorted(reject_reasons.items())),ensure_ascii=False),
           "orders_split": sum(o["parts"] > 1 for o in orders), "partial_orders": metrics["partial_orders"],
           "max_ready_wait_min": metrics["max_wait_min"], "stage_capacity_hu": world["settings"]["staging_slots"],
           "forklifts": world["settings"]["forklifts"], "heavy_forklifts": world["settings"]["heavy_forklifts"],
           "crews": world["settings"]["crews"], "booking_slots": world["settings"]["booking_slots"],
           "yard_slots": world["settings"]["yard_slots"], "shift_window": f"{world['settings']['shift_open']}-{world['settings']['shift_close']}",
           "node_window": f"{world['settings']['node_open']}-{world['settings']['node_close']}",
           "peak_external_hu": metrics["peak_external"], "peak_staging_hu": metrics["peak_staging"],
           "peak_yard_trucks": metrics["peak_yard"], "node_queue_min": metrics["node_queue_min"],
           "truck_wait_min": metrics["truck_wait_min"], "ready_wait_hu_hour": metrics["ready_wait_hu_min"] / 60,
           "review_period_min": world["settings"]["review_min"], "station_cycles": len(lags),
           "cycle_p50_ms": q[0], "cycle_p95_ms": q[1], "cycle_max_ms": q[2],
           "max_to_review_pct": 100 * q[2] / (world["settings"]["review_min"] * 60000),
           "peak_rss_mib": metrics["peak_rss_bytes"] / 1048576, "runtime_seconds": metrics["simulation_seconds"],
           "packing_calls": metrics["packing_calls"], "candidates": metrics["candidate_count"],
           "timeout_count": metrics["timeout_count"], "fallback_decisions": diag["timed_out_decisions"],
           "timeout_wait": diag["timeout_wait"], "timeout_incumbent": diag["timeout_incumbent"],
           "passive_procurement_decisions": diag["passive_procurement"],
           "slo_pass": q[1] <= 2000 and q[2] <= 5000 and metrics["peak_rss_bytes"] <= 512 * 1048576}
    for k in ("procurement", "booking", "stop", "origin_wait", "node_wait", "overflow", "loading",
              "unloading", "split", "cancel", "rework", "late", "exception"):
        row[k + "_cents"] = totals[k]
    by_line = defaultdict(list)
    for o in orders:
        by_line[o["line"]].append(o)
    lane_rows = []
    for line, obs in sorted(by_line.items()):
        lane_rows.append({"run_id": name, "method": spec["method"], "family": fields["family"],
                          "seed": fields["seed"], "scale": fields["scale"], "line": line, "orders": len(obs),
                          "completed": sum(o["complete_at"] is not None for o in obs),
                          "on_time": sum(o["on_time"] for o in obs), "cash_cents": cost_by_line[line],
                          "latest_late_min": max([0, *(o["complete_at"] - o["due"] for o in obs if o["complete_at"] is not None)])})
    weakest = min(lane_rows, key=lambda v: (v["on_time"] / v["orders"], v["line"]))
    row.update(weakest_line=weakest["line"], weakest_on_time=weakest["on_time"], weakest_total=weakest["orders"])
    examples = []
    if spec["method"] == "J" and cancelled and fields["quality"] == "biased":
        p = min(cancelled, key=lambda x: (x["cancelled_at"], x["trip_id"]))
        hid = next((h for h in p["hu_ids"] if any(hi[h]["observed"][k] != hi[h][k] for k in ("l", "w"))), p["hu_ids"][0])
        hu = hi[hid]
        o = by_order[hu["order_id"]]
        paid = cost_by_object[p["trip_id"]]
        examples.append({"mechanism": "template_cancel", "run_id": name, "trip": p["trip_id"],
                         "line": p["line"], "hu_id": hid, "order": o["order_id"], "cause": p.get("cancel_reason"),
                         "book": p["book"], "arrived": p.get("arrived"), "load": p.get("load_start"),
                         "end": p["cancelled_at"], "hu_count": len(p["hu_ids"]), "length_observed_mm": hu["observed"]["l"],
                         "length_truth_mm": hu["l"], "width_observed_mm": hu["observed"]["w"], "width_truth_mm": hu["w"],
                         "cancel_fee_cents": paid["cancel"], "rework_fee_cents": paid["rework"],
                         "booking_fee_cents": paid["booking"], "completed_at": o["complete_at"], "due": o["due"]})
    if spec["method"] == "J" and fields["scale"] == "stress":
        late = [o for o in orders if o["complete_at"] is not None and o["complete_at"] > o["due"]]
        if late:
            o = max(late, key=lambda r: r["complete_at"] - r["due"])
            last = max((h for h in world["hus"] if h["order_id"] == o["order_id"]),
                       key=lambda h: times[h["id"]]["HANDOFF"])
            hid = last["id"]
            trip, book, depart, arrive, start, end = handed[hid]
            examples.append({"mechanism": "capacity_late", "run_id": name, "trip": trip, "line": o["line"],
                             "order": o["order_id"], "hu_id": hid, "arrival": times[hid]["ARRIVAL"],
                             "stage_in": times[hid]["STAGE_IN"], "known": times[hid]["KNOWN"],
                             "book": book, "depart": depart, "node_arrive": arrive, "unload_start": start,
                             "completed_at": end, "due": o["due"], "late_min": end-o["due"]})
    if spec["method"] == "J" and fields["split_mode"] in ("never", "necessary", "allowed"):
        oid = "O-01-00-05"
        o = by_order[oid]
        cargo = [h for h in world["hus"] if h["order_id"] == oid]
        examples.append({"mechanism": "necessary_split", "run_id": name, "line": o["line"], "order": oid,
                         "split_mode": fields["split_mode"], "hu_count": o["total_hus"],
                         "mass_kg": sum(h["kg"] for h in cargo), "max_payload_kg": max(v["kg"] for v in world["vehicles"]),
                         "handed_hus": o["delivered_hus"], "parts": o["parts"], "completed_at": o["complete_at"],
                         "due": o["due"], "cause": "|".join(map(str, o["exception"]))})
    return row, lane_rows, examples


def partition(rows, keys):
    out = defaultdict(list)
    for row in rows:
        out[tuple(row[k] for k in keys)].append(row)
    return out


def compare_inputs(rows):
    fields = [v for v in rows if v["group"] == "field"]
    for vals in partition(fields, ("family", "method", "seed")).values():
        leases = {r["quality"]: r for r in vals}
        if set(leases) != {"accurate", "biased", "coarse"} or len({r["hidden_sha256"] for r in vals}) != 1:
            raise ValueError("信息制度缺少配对或隐藏真值不同")
        for r in vals:
            base = leases["accurate"]
            r.update(accurate_run=base["run_id"], cash_change_cents=r["cash_cents"] - base["cash_cents"],
                     ontime_change=r["on_time"] - base["on_time"], completion_change=r["completed"] - base["completed"],
                     cancel_change=r["cancel_count"] - base["cancel_count"], rework_change_cents=r["rework_cents"] - base["rework_cents"])
    splits = [v for v in rows if v["group"] == "split"]
    for vals in partition(splits, ("family", "method", "seed")).values():
        if {v["split_mode"] for v in vals} != {"never", "necessary", "allowed"} or len({v["split_world_sha256"] for v in vals}) != 1:
            raise ValueError("拆分政策未配对或需求/真值不同")
    scales = [v for v in rows if v["group"] == "scale"]
    for vals in partition(scales, ("method", "seed")).values():
        idx = {(r["scale"], r["family"]): r for r in vals}
        for left, right in ((("four","normal"),("structure","normal")), (("target","peak"),("stress","peak"))):
            l, r = idx[left], idx[right]
            if l["source_demand_sha256"] != r["source_demand_sha256"]:
                raise ValueError(f"规模对照外生订单/HU/行为时点未匹配 {l['run_id']} / {r['run_id']}")
            r["demand_matched_run"] = l["run_id"]
            r["on_time_change_count"] = r["on_time"] - l["on_time"]
            r["cash_change_cents"] = r["cash_cents"] - l["cash_cents"]
    return fields, splits, scales


def group_type(job):
    if "-scale-" in job["id"]:
        return "scale"
    if job["spec"]["world"]["split_mode"] != "mixed":
        return "split"
    return "field"


def fmt(value):
    return f"{value:,.2f}"


def render(rows, split_rows, lane_rows, examples, stage, strongest):
    fields = [v for v in rows if v["group"] == "field"]
    scales = [v for v in rows if v["group"] == "scale"]
    title = "冻结验证" if stage == "frozen" else "开发验证"
    target = [r for r in scales if r["method"] == "J" and r["scale"] == "target"]
    stress_rows = [r for r in scales if r["method"] == "J" and r["scale"] == "stress"]
    capacity_text = (f"J 在24月台同比扩容的常态与峰值下合计按时交接 {sum(r['on_time'] for r in target)}/"
                     f"{sum(r['orders'] for r in target)} 票。保持峰值到货、收紧设备和窗口后，按时交接 "
                     f"{sum(r['on_time'] for r in stress_rows)}/{sum(r['orders'] for r in stress_rows)} 票。"
                     f"这两类画像分别有 {sum(r['slo_pass'] for r in target)}/{len(target)} 与 "
                     f"{sum(r['slo_pass'] for r in stress_rows)}/{len(stress_rows)} 条 J 轨迹达到研究计算 SLO。")
    report = [
        f"# 字段质量、拆单边界与场站规模 · {title}", "",
        capacity_text, "",
        f"本报告使用 {len(fields)} 条字段制度运行、{len(scales)} 条规模运行，并保留 {len(split_rows)} 条预登记开发拆单运行。费用均为运输组织方模拟应付金额，服务分母为原订单。四线每块48票，扩容目标每块288票。", "",
        "## 外廓资料与返工", "",
        "每个种子、场景族和策略的三种制度逐一核实相同的隐藏物理世界、到货、时效、资源和价格。改变的内容是已知外廓及其证明资格。表中差额为同一轨迹与准确声明相比的平均每轨迹人民币差额，测量按实际操作次数累计，同一 HU 可被多次测量。", "",
        "| 策略 | 观察制度 | 轨迹数 | 平均费用差（元） | 准时原票差合计 | 取消次数 | 测量HU次 | 返工费合计（元） |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for (method, quality), vals in sorted(partition(fields, ("method", "quality")).items()):
        report.append(f"| {method} | {quality} | {len(vals)} | {fmt(mean(r['cash_change_cents'] for r in vals)/100)} | "
                      f"{sum(r['ontime_change'] for r in vals):+d} | {sum(r['cancel_count'] for r in vals)} | "
                      f"{sum(r['measure_events'] for r in vals)} | {fmt(sum(r['rework_cents'] for r in vals)/100)} |")
    reasons = Counter()
    for r in fields:
        if r["quality"] == "coarse" and r["method"]=="J":
            reasons.update(json.loads(r["cancel_reasons"]))
    support_fails = reasons["missing_full_footprint_support"]
    less_service = [r for r in fields if r["quality"] != "accurate" and
                    (r["ontime_change"] < 0 or r["completion_change"] < 0)]
    cheaper_with_less_service = sum(r["cash_change_cents"] < 0 for r in less_service)
    report += ["", f"J 在向上取整模板下有 {sum(reasons.values())} 次取消，其中 {support_fails} 次记录为 `missing_full_footprint_support`。"
               "这种失效说明模板尺寸能放进车厢时，实物上下层的接触面积仍需复查。"
               if support_fails else f"J 在向上取整模板下有 {sum(reasons.values())} 次取消，逐类原因保存在轨迹明细。", "",
               f"与准确制度配对后，完整票数或准时票数下降的轨迹共 {len(less_service)} 条，其中 {cheaper_with_less_service} 条同时出现较低现金成本。应将这部分金额与服务变化一起解释。", "",
               "准确声明只指本模型公开的尺寸等于合成真值。保守模板将各边向上取整至100mm。偏小制度对指定包装类别长宽各少报120mm。一次失败的试装会占用作业资源，测量、取消和返工按共同规则计入。优先采集包装后外廓、对应模板版本、实物何时完成复测，以及实际重试次数和成本。现场测量设备成本、人时、误差频率与货损概率尚无企业证据，费用差只能衡量这些信息制度下的模拟后果。", "",
               "## 三种拆单政策", "",
               "此项为单个开发场景的定向归因。相同策略使用相同订单与实物，只改变原单可拆分合同。", "",
               "| 策略 | 拆分许可 | 完整/原票 | 交接HU/应交HU | 准时票 | 实际跨车票 | 拆分费（元） | 全账成本（元） |",
               "|---|---|---:|---:|---:|---:|---:|---:|"]
    for r in sorted(split_rows, key=lambda d: (d["method"], d["split_mode"])):
        report.append(f"| {r['method']} | {r['split_mode']} | {r['completed']}/{r['orders']} | "
                      f"{r['delivered_hus']}/{r['hus']} | {r['on_time']} | {r['orders_split']} | {fmt(r['split_cents']/100)} | {fmt(r['cash_cents']/100)} |")
    heavy = {e["split_mode"]:e for e in examples if e["mechanism"] == "necessary_split"}
    if "necessary" in heavy and "never" in heavy:
        a, b = heavy["necessary"], heavy["never"]
        report.append(f"\n原票 `{a['order']}` 的 {a['hu_count']} 个完整 HU 总重 {a['mass_kg']:,} kg，最大车型载重 "
                      f"{a['max_payload_kg']:,} kg。禁拆时交接 {b['handed_hus']} 个 HU，允许必要拆分后用 {a['parts']} 个车次交接了 "
                      f"{a['handed_hus']} 个 HU。两个单票源文件分别在 `raw/{b['run_id']}/order_results.jsonl.gz` 和 `raw/{a['run_id']}/order_results.jsonl.gz`。")
    report += ["", "未完成的原票继续计入履约分母及异常费用。禁止拆分减少已承运货量时，两组费用不支持相同服务量下的成本优越性判断。", "",
               "## 24个月台与时间预算", "",
               "四线与结构组使用相同票、HU、货物/到货时点、原始线路画像和承诺时刻；24线结构组每线2票，分线后合法组货机会改变。目标负荷每线12票，共288票。压力组与同种子的目标波峰共享相同需求，联合收紧叉车/班组/采购/暂存、始发班次和节点窗口，只能估计整组变化。", "",
               "| 画像 | 月台 | 票/线 | 叉车总数（含重型） | 班组 | 采购名额 | 等待位 | 暂存HU位 | 始发/节点日窗（分钟） |",
               "|---|---:|---:|---:|---:|---:|---:|---:|---|"]
    for (scale,family), vals in sorted(partition(scales, ("scale","family")).items()):
        r = vals[0]
        report.append(f"| {scale}/{family} | {r['lines']} | {r['orders']//r['lines']} | {r['forklifts']}（{r['heavy_forklifts']}） | "
                      f"{r['crews']} | {r['booking_slots']} | {r['yard_slots']} | {r['stage_capacity_hu']} | {r['shift_window']} / {r['node_window']} |")
    report += ["", "下表服务量为各轨迹合计。P50、P95列为各轨迹站级周期分位数的最大值，Max和RSS为各轨迹峰值的最大值。SLO是每轨迹站级P95≤2,000ms、最大≤5,000ms且峰值内存≤512MiB。时效比较另核每条轨迹和每条线。", "",
               "| 策略 | 月台画像 | 轨迹 | 完整票/应交 | 准时票 | 费用均值（元/轨迹） | 外排最高HU | P50/P95/Max（ms） | RSS MiB | SLO | 超时/退化决策 |",
               "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for (method, scale, family), vals in sorted(partition(scales, ("method", "scale", "family")).items()):
        report.append(f"| {method} | {scale}/{family} | {len(vals)} | {sum(r['completed'] for r in vals)}/{sum(r['orders'] for r in vals)} | "
                      f"{sum(r['on_time'] for r in vals)} | {fmt(mean(r['cash_cents'] for r in vals)/100)} | {max(r['peak_external_hu'] for r in vals)} | "
                      + "/".join(f"{max(r[k] for r in vals):.1f}" for k in ("cycle_p50_ms","cycle_p95_ms","cycle_max_ms"))
                      + f" | {max(r['peak_rss_mib'] for r in vals):.1f} | {sum(r['slo_pass'] for r in vals)}/{len(vals)} | "
                      f"{sum(r['timeout_count'] for r in vals)}/{sum(r['fallback_decisions'] for r in vals)} |")
    review_min = "、".join(str(v) for v in sorted({r["review_period_min"] for r in scales}))
    report.append(f"\n实际配置复评上限为 {review_min} 分钟。最慢站级周期占对应复评时间的 "
                  f"{max(r['max_to_review_pct'] for r in scales):.3f}%。窗口指本研究触发节奏，真实现场响应要求待核。")
    report += ["", "各线路完整/准时票数、最大晚到分钟和费用见分线路表。下面列出 J 在各画像、全部种子和线路中的最低单线准时率，分母为该线的原订单数。", "",
               "| 画像 | 最弱轨迹/线路 | 准时/原票 | 最长晚到分 |", "|---|---|---:|---:|"]
    scale_ids = {r["run_id"] for r in scales if r["method"] == "J"}
    for (scale, family), lanes in sorted(partition([r for r in lane_rows if r["run_id"] in scale_ids],
                                                 ("scale","family")).items()):
        r = min(lanes, key=lambda v: (v["on_time"] / v["orders"], -v["latest_late_min"], v["line"]))
        report.append(f"| {scale}/{family} | {r['seed']} / {r['line']} | {r['on_time']}/{r['orders']} | {r['latest_late_min']} |")
    report += ["", "## 可追溯的失败案例", ""]
    failure = next((e for e in examples if e["mechanism"] == "template_cancel"), None)
    if failure:
        e = failure
        report += [f"**模板低估后的一次取消。** {e['line']}车次 `{e['trip']}` 第 {e['book']} 分钟预约，第 {e['load']} 分钟开始试装 "
                   f"{e['hu_count']} 个 HU，检查原因为 `{e['cause']}`，第 {e['end']} 分钟取消。同车 `{e['hu_id']}` 的可见长宽是 "
                   f"{e['length_observed_mm']}×{e['width_observed_mm']}mm，真值是 {e['length_truth_mm']}×{e['width_truth_mm']}mm。"
                   f"该预约计返工 {fmt(e['rework_fee_cents']/100)} 元、取消 {fmt(e['cancel_fee_cents']/100)} 元，另有预约费 "
                   f"{fmt(e['booking_fee_cents']/100)} 元。原单 `{e['order']}` 最终交接分钟为 {e['completed_at']}，承诺为 {e['due']}。"
                   f"该 HU 是同车误差例；诊断只定位到整车冲突。见 `raw/{e['run_id']}/plans.jsonl.gz` 与同目录费用、事件。", ""]
    stress = [e for e in examples if e["mechanism"] == "capacity_late"]
    if stress:
        e = max(stress, key=lambda v: v["late_min"])
        report += [f"**高峰原票的等待链。** `{e['order']}` 最后交接的 HU `{e['hu_id']}` 于第 {e['arrival']} 分钟到场，"
                   f"第 {e['stage_in']} 分钟入暂存，外排 {e['stage_in']-e['arrival']} 分钟。第 {e['known']} 分钟已知，第 "
                   f"{e['book']} 分钟由 `{e['trip']}` 预约，第 {e['depart']} 分钟离场；第 {e['node_arrive']} 分钟到站，"
                   f"第 {e['unload_start']} 分钟开始卸货，第 {e['completed_at']} 分钟完成整票，比承诺 {e['due']} 晚 {e['late_min']} 分钟。"
                   f"见 `raw/{e['run_id']}/events.jsonl.gz` 与同目录计划、原单结果。", ""]
    report += ["## 策略知识库与复现", "",
               f"结构化条目保留场景、方法、现场依赖、失效条件与轨迹引用。{strongest} 是本专题参照之一。结果仅覆盖模拟画像；少量专题轨迹用于机制与边界描述。", "",
               f"逐轨迹与分线明细位于 `tables/field-{stage}-runs.csv`、`tables/field-{stage}-splits.csv`、"
               f"`tables/scale-{stage}-runs.csv`、`tables/scale-{stage}-lines.csv`。反例表为 "
               f"`tables/field-{stage}-failure-cases.csv`，适用条件在 `tables/scenario-knowledge-{stage}.csv`。"
               f"输入SHA、隐藏世界SHA、运行源码身份与费用分项保留在明细行中。"]
    return "\n".join(report) + "\n"


def knowledge(fields, splits, scales, stage):
    output = []
    def add(topic, situation, method, observation, required, failure, rs, level=None):
        output.append({"topic": topic, "scenario": situation, "strategy": method, "evidence": observation,
                       "required_fields": required, "failure_or_limit": failure,
                       "evidence_level": level or ("冻结合成轨迹·描述性" if stage == "frozen" else "开发合成轨迹·描述性"),
                       "trajectory_count": len(rs), "run_ids": "|".join(r["run_id"] for r in rs)})
    for quality in ("coarse","biased"):
        for (method,), vals in sorted(partition([r for r in fields if r["quality"] == quality], ("method",)).items()):
            ds = [r["cash_change_cents"] / 100 for r in vals]
            add("尺寸观察", quality + " versus accurate", method,
                f"配对费用差范围 {min(ds):.2f}～{max(ds):.2f}元，取消数增加的轨迹 "
                f"{sum(r['cancel_change'] > 0 for r in vals)}/{len(vals)}，额外测量/取消费用按事件计。",
                "HU实测外廓、姿态、模板版本、信息发布时间、试装/复测记录及其费用",
                "样本以特定包装类别偏小120mm或全体向上取整100mm；现实误差分布和采集成本未知。",
                vals)
    for (method,), vals in partition(splits, ("method",)).items():
        by = {r["split_mode"]:r for r in vals}
        n, yes = by["never"], by["necessary"]
        add("必要拆分", "存在整票超最大车型载重且各HU可单运的订单", method,
            f"禁止/仅必要拆分完整原票 {n['completed']}/{yes['completed']}，实际交接HU "
            f"{n['delivered_hus']}/{yes['delivered_hus']}。", "有证据的总重下界、车型有效载重、HU与原单和合同/签收许可",
            "当禁拆样本漏运时，两组总费用对应不同履约量；留出没有另设拆分政策矩阵。", vals, "单轨迹开发消融")
    for (method,), vals in partition(scales, ("method",)).items():
        structure = [r for r in vals if r["scale"] == "structure"]
        stressed = [r for r in vals if r["scale"] == "stress"]
        target = [r for r in vals if r["scale"] == "target"]
        add("线路组织结构", "固定总流量从4线划分为24线", method,
            f"同货流下每线降至2票，平均应付费用变化 {mean(r['cash_change_cents'] for r in structure)/100:.2f} 元/轨迹。",
            "月台专线绑定、禁止跨线约束、报价和节点顺序", "分线改变允许合单集合，费用差含经营结构变化。", structure)
        add("扩容目标", "24线每线12原票，与4线每线票数相同", method,
            f"所测目标常态/峰值轨迹 {sum(r['slo_pass'] for r in target)}/{len(target)} 满足研究计算SLO，"
            f"原票准时 {sum(r['on_time'] for r in target)}/{sum(r['orders'] for r in target)}。",
            "每线订单量、车型目录、设备额载与班组、业务复评周期", "实际可服务需求、现场硬件与节点服务均未核实。",
            target)
        add("容量压力", "同一24线波峰，限窗和多项资源一起收紧", method,
            f"相对扩容峰值基准，准时原票总差 {sum(r['on_time_change_count'] for r in stressed)}；"
            f"场外最大排队{max(r['peak_external_hu'] for r in stressed)} HU，"
            f"站级周期最大 {max(r['cycle_max_ms'] for r in stressed):.1f} ms。",
            "外部到场、暂存/等待位、重型叉车、采购上限、网点窗口、真实交接",
            "多项资源一同变化，仅定位组合瓶颈；计算门槛通过不保证服务可达。", stressed)
    idx = {r["run_id"]: r for r in scales}
    for (scale,family), vals in partition([r for r in scales if r["method"]=="J"], ("scale","family")).items():
        ds = [(idx[r["reference_run"]]["cash_cents"]-r["cash_cents"])/idx[r["reference_run"]]["cash_cents"] for r in vals]
        passes = sum(r["ontime_noninferior_to_reference"] and r["max_wait_within_60m_of_reference"]
                     and r["completed"]==r["orders"] and r["slo_pass"] for r in vals)
        add("反馈相对强简单方法", scale + "/" + family, "J versus " + idx[vals[0]["reference_run"]]["method"],
            f"同轨迹应付成本改善范围 {min(ds):.2%}～{max(ds):.2%}；准时、最久准备后等待、完整履约与计算门槛同时满足 "
            f"{passes}/{len(vals)}。",
            "原单交接时限、车厢与卸货站序、可见资源和采购费率",
            "专题轨迹用于划定候选适用范围。总体效果与正式推断以预登记主矩阵为准。", vals)
    return output


def read_jobs(batch, fname):
    return read_json(fname if fname.is_absolute() else batch / fname)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--phase", choices=("development","frozen"), required=True)
    parser.add_argument("--development", type=Path, default=Path("special.json"))
    parser.add_argument("--freeze", type=Path, default=Path("freeze.json"))
    args = parser.parse_args()
    batch = args.batch.resolve()
    dev = read_jobs(batch, args.development)
    if args.phase == "frozen":
        frozen = read_jobs(batch, args.freeze)
        # Do not touch an ongoing holdout or inspect partial business outcomes.
        missing = [key for key in frozen["cases"] if not (batch/"raw"/key/"manifest.json").is_file()]
        if missing:
            raise ValueError(f"冻结清单仍有 {len(missing)} 条未结案")
        jobs = [job for key in frozen["batches"] if "extra" in key
                for job in read_json(batch / (key + ".json"))]
        if not jobs:
            raise ValueError("未定位冻结专题清单")
        nonfeedback = frozen["strongest"]
        jobs += [job for job in dev if group_type(job) == "split"]
    else:
        jobs = dev
        nonfeedback = next(job["spec"]["method"] for job in jobs if group_type(job)=="field" and job["spec"]["method"]!="J")
    rows, lanes, examples = [], [], []
    for j in jobs:
        row, details, issues = inspect(batch, j, group_type(j))
        if args.phase == "frozen" and j["id"] in frozen["cases"]:
            if row["batch_source_id"] != frozen["source"] or digest(j["spec"]) != frozen["cases"][j["id"]]:
                raise ValueError(f"{j['id']} 的运行源码或方法参数与冻结身份不一致")
        rows.append(row)
        if row["group"] == "scale":
            lanes.extend(details)
        examples.extend(issues)
    fields, splits, scales = compare_inputs(rows)
    sidx = {(r["seed"],r["family"],r["scale"],r["method"]):r for r in scales}
    for r in scales:
        ref = sidx[r["seed"],r["family"],r["scale"],nonfeedback]
        r.update(reference_run=ref["run_id"],
                 ontime_noninferior_to_reference=r["on_time"] >= ref["on_time"],
                 max_wait_within_60m_of_reference=r["max_ready_wait_min"] <= ref["max_ready_wait_min"] + 60)
    tables, report = batch / "tables", batch / "report"
    for dst in (tables, report):
        dst.mkdir(parents=True, exist_ok=True)
    stage = args.phase
    save_csv(tables / f"field-{stage}-runs.csv", fields)
    save_csv(tables / f"field-{stage}-splits.csv", splits)
    save_csv(tables / f"field-{stage}-failure-cases.csv", examples)
    save_csv(tables / f"scale-{stage}-runs.csv", scales)
    save_csv(tables / f"scale-{stage}-lines.csv", lanes)
    save_csv(tables / f"scenario-knowledge-{stage}.csv", knowledge(fields, splits, scales, stage))
    output = render(rows, splits, lanes, examples, stage, nonfeedback)
    output += (f"\n\n报告源码 SHA-256 为 `{hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}`。"
               f"复现命令为 `python -B -m experiments.joint_research.field_scale_report <批次目录> "
               f"--phase {stage} --development {args.development} --freeze {args.freeze}`。\n")
    (report / "字段与规模验证.md").write_text(output, encoding="utf-8")
    print(json.dumps({"phase": stage, "field": len(fields), "split": len(splits), "scale": len(scales),
                      "lines": len(lanes), "examples": len(examples)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
