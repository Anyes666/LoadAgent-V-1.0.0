"""单专线五组配对计分。输入按公开票序对齐，绝对逐票等待只在内存使用。"""

import json
import re
from itertools import combinations
from pathlib import Path

from experiments.linyi_early_dispatch import effects as early
from experiments.linyi_rolling_v1 import effects as base


METHODS = ("G1", "R", "E1", "G2", "E2")
FOUR = ("G1", "G2", "E1", "E2")
PRIMARY = ("G1_E1", "R_E1", "E1_E2", "G1_G2", "G1_E2")
SWAPS = (("G1", "G2"), ("E1", "E2"))
MIN_BOTH_FILES = 10


def _validate(groups):
    if any(not isinstance(k, str) or not re.fullmatch(r"[0-9]+[AB]", k) for k in groups):
        raise ValueError("组合编号须为公开货单数字编号加 A 或 B")
    files = {k[:-1] for k in groups}
    if len(files) != len(set(map(int, files))) or len(groups) != 2 * len(files):
        raise ValueError("每份公开货单须有且仅有一组 A、B 记录")
    table = {}
    for key, scores in sorted(groups.items()):
        if not isinstance(scores, dict) or set(scores) != set(METHODS):
            raise ValueError(f"{key} 五组不全或含额外组")
        table[key] = {}
        for arm in METHODS:
            row = scores[arm]
            tag = f"{key}/{arm}"
            if not isinstance(row, dict) or any(not base._nonnegative_int(row.get(k))
                                                for k in ("trips", "unknown", "fallback", "late")):
                raise ValueError(f"{tag} 无效计数")
            if row["late"]:
                raise ValueError(f"{tag} 回放出现迟发，汇总计数无法定位到票")
            waits = row.get("waits")
            if not isinstance(waits, (list, tuple)) or not waits or any(
                    w is not None and not base._nonnegative_int(w) for w in waits):
                raise ValueError(f"{tag} 缺少有效的逐票秒数")
            missing = [i for i, w in enumerate(waits, 1) if w is None]
            if row.get("unsent", missing) != missing or row.get("full", not missing) is not (not missing):
                raise ValueError(f"{tag} 逐票履约与汇总不符")
            for field in ("used_boxes", "left_boxes", "swaps"):
                if field in row and not base._nonnegative_int(row[field]):
                    raise ValueError(f"{tag} 无效 {field}")
            actions = row.get("actions", {})
            if not isinstance(actions, dict) or any(not base._nonnegative_int(actions.get(k, 0))
                                                    for k in ("BLOCKED", "NO_BUDGET")):
                raise ValueError(f"{tag} 无效班次计数")
            table[key][arm] = base.Outcome(row["trips"], tuple(waits), row["unknown"], row["fallback"])
        if len({len(row.waits) for row in table[key].values()}) != 1:
            raise ValueError(f"{key} 各组票数不一致")
    return table


def _clean(row):
    return not (row.unknown or row.fallback)


def _ledger(groups, table):
    for record in early._combination_rows(groups, table):
        key, arm = record["combination"], record["method"]
        stats = groups[key][arm]
        actions = stats.get("actions")
        yield dict(**record, clean=_clean(table[key][arm]), swaps=stats.get("swaps"),
                   blocked_slots=actions.get("BLOCKED", 0) if actions is not None else None,
                   no_budget_slots=actions.get("NO_BUDGET", 0) if actions is not None else None)


def _arm_summary(rows):
    totals = {}
    for arm in METHODS:
        selected = [r for r in rows if r["method"] == arm]
        fields = ("complete", "ontime", "late", "unsent", "used_boxes", "left_boxes",
                  "unknown", "budget_fallback", "swaps")
        totals[arm] = {"combinations": len(selected)}
        for name in fields:
            values = [row[name] for row in selected]
            totals[arm][name] = sum(values) if None not in values else None
    return totals


def _gate(checks, scopes):
    passed = all(checks.values())
    coverage = scopes["both"]["files"] >= MIN_BOTH_FILES
    robust = all(s["files"] >= 2 and not s["leave_out_failures"] for s in scopes.values())
    return dict(checks=checks, passed=passed, both_files=scopes["both"]["files"],
                coverage_passed=coverage, leave_out_passed=robust,
                transfer_conditions_met=passed and coverage and robust)


def _pair_gate(service, scopes):
    gate = _gate({"service": service["passed"], **{s: r["passed"] for s, r in scopes.items()}}, scopes)
    overall = scopes["all"]["metrics"]["trips"]
    bounds = overall["leave_out_total_range"]
    gate["stable_trip_savings"] = bool(
        service["passed"] and bounds and bounds[0] > 0 and overall["file_mean"] > 0
        and all(s["files"] and s["metrics"]["trips"]["total"] > 0 for s in scopes.values()))
    return gate


def _sample(summary, name, cases, complete):
    clean = [k for k, row in cases.items() if row["clean"]]
    excluded = [k for k, row in cases.items() if not row["clean"]]
    summary["sensitivity"][name] = dict(
        clean_combinations=clean, excluded_combinations=excluded,
        incomplete_combinations=[k for k in cases if k not in complete],
        clean_incomplete_combinations=[k for k in clean if k not in complete],
        lost_from_complete_intersections=[k for k in excluded if k in complete])
    for mode, keys in (("all", list(cases)), ("clean", clean)):
        yield mode, summary[mode], keys, base._split([k for k in keys if k in complete])


def _pair(table, control, candidate, summary, exports):
    name = f"{control}_{candidate}"
    cases, values, deltas = early._compare(table, control, candidate, exports)
    for mode, panel, sample, split in _sample(summary, name, cases, values):
        service = early._service({k: cases[k] for k in sample})
        panel["service"][name] = service
        scopes = {}
        for scope, keys in split.items():
            section = early._scope(keys, values, deltas)
            section["trips_by_method"] = {a: sum(table[k][a].trips for k in keys) if keys else None
                                          for a in (control, candidate)}
            # 单票批的绝对最大值就是逐票等待。该范围只保留差值。
            for label, arm in (("control", control), ("candidate", candidate)):
                section[f"{label}_max_wait_s"] = base._absolute_longest(table, keys, arm)
            section["max_wait_saved_s"] = (
                max(max(table[k][control].waits) for k in keys)
                - max(max(table[k][candidate].waits) for k in keys) if keys else None)
            scopes[scope] = section
            exports["leave_out"].extend(dict(mode=mode, comparison=name, scope=scope, public_file=f, **row)
                                        for f, row in section["leave_out"].items())
        panel["pairs"][name] = scopes
        panel["gates"][name] = _pair_gate(service, scopes)


def _joint_scope(table, keys, methods, values):
    # 两个换货差值和交互必须在同一批次集合上计算，不能直接相减各自的配对总表。
    metrics = {m: base._distribution({k: values[k][m] for k in keys}) for m in base.METRICS}
    swaps = {}
    for a, b in SWAPS:
        name = f"{a}_{b}"
        swaps[name] = {}
        for m in base.METRICS:
            dist = base._distribution({k: values[k][f"{name}_{m}"] for k in keys})
            swaps[name][m] = {"total": dist["total"], "file_mean": dist["file_mean"]}
    trips = {a: sum(table[k][a].trips for k in keys) if keys else None for a in methods}
    leave = {}
    for f, row in metrics["trips"]["by_file"].items():
        remain = [k for k in keys if k[:-1] != f]
        savings = {a: sum(table[k][a].trips - table[k]["E2"].trips for k in remain)
                   if remain else None for a in ("G2", "E1")}
        mean = row["leave_out_file_mean"]
        leave[f] = dict(remaining_combinations=len(remain), interaction_file_mean=mean,
                        saved_vs_G2=savings["G2"], saved_vs_E1=savings["E1"],
                        passed=bool(remain) and mean > 0)
    return dict(combinations=keys, tickets=sum(len(table[k]["G1"].waits) for k in keys),
                files=len(leave), metrics=metrics, trips_by_method=trips, swap_savings=swaps,
                leave_out=leave, leave_out_failures=[f for f, row in leave.items() if not row["passed"]])


def _joint_gate(table, sample, methods, scopes):
    checks = {}
    for arm in methods:
        if arm != "E2":
            checks[f"service_vs_{arm}"] = bool(sample) and all(
                before is None or after is not None for k in sample
                for before, after in zip(table[k][arm].waits, table[k]["E2"].waits, strict=True))
    for label, section in scopes.items():
        checks[f"positive_file_mean_{label}"] = bool(section["files"]) and (
            section["metrics"]["trips"]["file_mean"] > 0)
    overall = scopes["all"]
    checks["every_leave_one_file_mean_positive"] = (
        overall["files"] > 1 and not overall["leave_out_failures"])
    for arm in ("G2", "E1"):
        trips = overall["trips_by_method"]
        checks[f"E2_fewer_trips_than_{arm}"] = bool(overall["files"]) and trips["E2"] < trips[arm]
    gate = _gate(checks, scopes)
    # 迁移另查两项净节车是否也不依赖单一来源。不提高原方案的开发集判据。
    robust = all(r["saved_vs_G2"] > 0 and r["saved_vs_E1"] > 0
                 for r in overall["leave_out"].values() if r["remaining_combinations"])
    gate["leave_out_passed"] &= robust
    gate["transfer_conditions_met"] &= robust
    return gate


def _interaction(table, name, methods, summary, exports):
    cases, values = {}, {}
    for key, scores in table.items():
        clean = all(_clean(scores[m]) for m in methods)
        cases[key] = {"clean": clean}
        if not all(scores[m].full for m in methods):
            continue
        row = {}
        for a, b in SWAPS:
            for m, before, after in zip(base.METRICS, scores[a].metrics(), scores[b].metrics(), strict=True):
                row[f"{a}_{b}_{m}"] = before - after
        for m in base.METRICS:
            row[m] = row[f"E1_E2_{m}"] - row[f"G1_G2_{m}"]
        values[key] = row
        terms = {f"interaction_{k}" if k in base.METRICS else k: v for k, v in row.items()}
        exports["interactions"].append(dict(group=name, combination=key, clean=clean, **terms))
    for mode, panel, sample, split in _sample(summary, name, cases, values):
        scopes = {s: _joint_scope(table, keys, methods, values) for s, keys in split.items()}
        panel["interactions"][name] = scopes
        panel["gates"][name] = _joint_gate(table, sample, methods, scopes)
        for scope, section in scopes.items():
            exports["joint_leave_out"].extend(
                dict(mode=mode, comparison=name, scope=scope, public_file=f, **row)
                for f, row in section["leave_out"].items())


def _export(folder, summary, exports):
    labels = ("mode", "comparison", "scope", "public_file")
    columns = {
        "combinations": ("combination", "method", "clean", "complete", "trips", "unknown",
                         "budget_fallback", "swaps", "ontime", "late", "unsent", "used_boxes",
                         "left_boxes", "blocked_slots", "no_budget_slots"),
        "service": (*base.PAIR_COLUMNS, "tickets", "control_full", "candidate_full", "control_unsent",
                    "candidate_unsent", "lost", "restored"),
        "paired": (*base.PAIR_COLUMNS, "tickets", *base.SAVED_METRICS, *base.TICKET_CHANGES),
        "tickets": (*base.PAIR_COLUMNS, "public_ticket", "wait_saved_s"),
        "interactions": ("group", "combination", "clean",
                         *(f"{a}_{b}_{m}" for a, b in SWAPS for m in base.METRICS), *base.INTERACTION_METRICS),
        "files": (*labels, "metric", "mean", "direction", "leave_out_total", "leave_out_file_mean"),
        "leave_out": (*labels, "remaining_combinations", "remaining_files", "remaining_tickets",
                      "saved_trips", "mean_wait_saved_s", "nonempty", "no_extra_trips",
                      "shorter_file_mean", "no_longer_max", "passed"),
        "joint_leave_out": (*labels, "remaining_combinations", "interaction_file_mean", "saved_vs_G2",
                            "saved_vs_E1", "passed"),
    }
    exports["files"] = base._file_rows({m: summary[m] for m in ("all", "clean")})
    rendered = json.dumps(summary, default=float, ensure_ascii=False, allow_nan=False, indent=2)
    for name, fields in columns.items():
        base._write_csv(folder / f"effects_{name}.csv", fields, exports[name])
    (folder / "summary.json").write_text(rendered + "\n", encoding="utf-8")
    return json.loads(rendered)


def analyze(groups, folder: Path):
    """计分单一箱型档。回放、同源去重、数据隔离、验装和时限核验由调用方负责。"""
    table = _validate(groups)
    summary = dict(
        evaluated_combinations=list(table), primary=list(PRIMARY), sensitivity={},
        positive_difference="对照减候选。交互为 (E1-E2)-(G1-G2)，四方主分析，五方另加 R。",
        clean_rule="仅对实际参比的各组要求无未定和预算回退，重新取完整交集。",
        scope_rule="all 为共同完整，A、B 分段，both 仅含两段都共同完整的货单。先段内算差，再按货单等权。",
        gate_rule="配对检验履约无损、各范围净车次不增和文件等权平均等待缩短、各批最长不增。空集不通过。",
        transfer_rule="本档门槛、双段完整至少十份、各范围整源留一稳健。迁移结论还须开发集通过、独立留样及外部核验。",
        external_checks=list(base.EXTERNAL_CHECKS))
    exports = dict(combinations=list(_ledger(groups, table)), service=[], paired=[], tickets=[],
                   interactions=[], leave_out=[], joint_leave_out=[])
    for mode in ("all", "clean"):
        rows = [r for r in exports["combinations"] if mode == "all" or r["clean"]]
        summary[mode] = dict(service_by_method=_arm_summary(rows), service={}, pairs={},
                             interactions={}, gates={})
    for control, candidate in combinations(METHODS, 2):
        _pair(table, control, candidate, summary, exports)
    for name, methods in (("four", FOUR), ("five", METHODS)):
        _interaction(table, name, methods, summary, exports)
    return _export(Path(folder), summary, exports)
