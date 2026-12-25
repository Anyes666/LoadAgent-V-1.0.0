"""LY-SIGNAL-1.0 配对分析。明细只保留匿名票序、履约状态和两种差值。"""

import json
import re
from fractions import Fraction
from pathlib import Path

from experiments.linyi_early_dispatch import effects as early
from experiments.linyi_rolling_v1 import effects as base


METHODS = ("R", "V", "D", "L", "J")
FOUR = ("R", "D", "L", "J")
PRIMARY = ("R_V", "R_D", "V_D", "R_L", "D_J", "R_J", "L_J")
FOUR_HOURS = 14400
CHANGES = (*base.TICKET_CHANGES, "later_one_slot", "later_exactly_4h", "later_over_4h")


def _validate_row(row, tag, registrations):
    counts = ("trips", "unknown", "fallback", "late", "used_boxes", "left_boxes")
    if not isinstance(row, dict) or any(not base._nonnegative_int(row.get(k)) for k in counts):
        raise ValueError(f"{tag} 车次、验装、迟发与票箱账必须给出非负整数")
    for field in ("waits", "exits", "slots"):
        vector = row.get(field)
        if not isinstance(vector, (tuple, list)) or not vector or any(
                v is not None and not base._nonnegative_int(v) for v in vector):
            raise ValueError(f"{tag} 无效逐票字段 {field}")
    waits, exits, slots = row["waits"], row["exits"], row["slots"]
    if len(waits) != len(exits) or len(waits) != len(slots):
        raise ValueError(f"{tag} 等待、离场、班次向量长度不一致")
    if row["late"] or any(w is not None and w > 48 * 3600 for w in waits):
        raise ValueError(f"{tag} 迟发违反回放契约，停止验收")
    missing, departures = [], {}
    for i, (wait, exit_s, slot) in enumerate(zip(waits, exits, slots, strict=True), 1):
        if (wait is None) != (exit_s is None) or (wait is None) != (slot is None):
            raise ValueError(f"{tag} 第 {i} 票未发标记不一致")
        if wait is None:
            missing.append(i)
            continue
        if registrations.setdefault(i, exit_s - wait) != exit_s - wait:
            raise ValueError(f"{tag} 第 {i} 票离场差与等待差不符")
        if departures.setdefault(slot, exit_s) != exit_s:
            raise ValueError(f"{tag} 同班车离场秒不一致")
    if len(departures) != row["trips"]:
        raise ValueError(f"{tag} 发车班次与车次不符")
    unsent = row.get("unsent")
    if (not isinstance(unsent, list) or not all(base._nonnegative_int(i) for i in unsent)
            or sorted(unsent) != missing or row.get("full") is not (not missing)):
        raise ValueError(f"{tag} 未发票序或完整标记与逐票记录不符")
    for field, tickets in (("used_boxes", len(waits) - len(missing)), ("left_boxes", len(missing))):
        if row[field] < tickets or (not tickets and row[field]):
            raise ValueError(f"{tag} {field} 与票数不符")
    if len(waits) == 60 and row["used_boxes"] + row["left_boxes"] != 400:
        raise ValueError(f"{tag} 60 票的箱数合计须为 400")
    return base.Outcome(row["trips"], tuple(waits), row["unknown"], row["fallback"])


def _validate(groups):
    if not isinstance(groups, dict) or not groups or any(
            not isinstance(k, str) or not re.fullmatch(r"[0-9]+[AB]", k) for k in groups):
        raise ValueError("需要非空面板，组合编号为公开货单数字编号加 A 或 B")
    files = {k[:-1] for k in groups}
    if len(files) != len(set(map(int, files))) or len(groups) != 2 * len(files):
        raise ValueError("同一货单必须恰有 A、B 两段")
    table, sizes, residuals = {}, {}, {}
    for key, records in sorted(groups.items()):
        if not isinstance(records, dict) or set(records) != set(METHODS):
            raise ValueError(f"{key} 缺少方法或含额外方法")
        table[key], registrations = {}, {}
        for arm in METHODS:
            row = records[arm]
            outcome = _validate_row(row, f"{key}/{arm}", registrations)
            size = len(outcome.waits), row["used_boxes"] + row["left_boxes"]
            if sizes.setdefault(key[:-1], size) != size:
                raise ValueError(f"{key}/{arm} 同源货单的票数或箱数不一致")
            remaining = key[:-1], frozenset(row["unsent"])
            if residuals.setdefault(remaining, row["left_boxes"]) != row["left_boxes"]:
                raise ValueError(f"{key}/{arm} 同源同余票的箱数不一致")
            table[key][arm] = outcome
    return table


def _clean(outcome):
    return not (outcome.unknown or outcome.fallback)


def _ledger(groups, table):
    for row in early._combination_rows(groups, table):
        outcome = table[row["combination"]][row["method"]]
        row.update(clean=_clean(outcome), tickets=len(outcome.waits))
        # 单票批的均值与极值都能直接还原该票等待。
        if outcome.full and len(outcome.waits) > 1:
            row.update(mean_wait_s=outcome.metrics()[2], longest_wait_s=max(outcome.waits))
        yield row


def _arm_totals(rows):
    fields = ("complete", "tickets", "ontime", "late", "unsent", "used_boxes", "left_boxes",
              "unknown", "budget_fallback", "trips")
    totals = {}
    for arm in METHODS:
        selected = [r for r in rows if r["method"] == arm]
        totals[arm] = {"combinations": len(selected), **{k: sum(r[k] for r in selected) for k in fields}}
    return totals


def _changes(seconds, slots):
    return dict(**base._ticket_changes(seconds), later_one_slot=slots.count(-1),
                later_exactly_4h=seconds.count(-FOUR_HOURS),
                later_over_4h=sum(v < -FOUR_HOURS for v in seconds))


def _compare(groups, table, control, candidate, exports):
    cases, values, changes = {}, {}, {}
    for key, methods in table.items():
        old, new = methods[control], methods[candidate]
        tag = dict(control=control, candidate=candidate, combination=key, clean=_clean(old) and _clean(new))
        before, after = (set(groups[key][arm]["unsent"]) for arm in (control, candidate))
        ids = dict(control_unsent=sorted(before), candidate_unsent=sorted(after),
                   lost=sorted(after - before), restored=sorted(before - after))
        case = dict(**tag, tickets=len(old.waits), control_full=old.full, candidate_full=new.full)
        cases[key] = {**case, **ids}
        exports["service"].append({**case, **{k: " ".join(map(str, v)) for k, v in ids.items()}})
        seconds, slots = [], []
        for i, (a, b) in enumerate(zip(old.waits, new.waits, strict=True)):
            wait_saved = slot_saved = None
            if a is not None and b is not None:
                wait_saved = a - b
                slot_saved = groups[key][control]["slots"][i] - groups[key][candidate]["slots"][i]
                seconds.append(wait_saved)
                slots.append(slot_saved)
            exports["tickets"].append(dict(
                **tag, public_ticket=i + 1, control_sent=a is not None, candidate_sent=b is not None,
                common_complete=old.full and new.full, wait_saved_s=wait_saved, slot_saved=slot_saved))
        if not (old.full and new.full):
            continue
        savings = [a - b for a, b in zip(old.metrics(), new.metrics(), strict=True)]
        values[key] = dict(zip(base.METRICS, savings, strict=True))
        changes[key] = _changes(seconds, slots)
        exports["paired"].append(dict(**tag, tickets=len(seconds), **changes[key],
                                      **dict(zip(base.SAVED_METRICS, savings, strict=True))))
    return cases, values, changes


def _samples(summary, name, clean, values):
    excluded = [k for k in clean if not clean[k]]
    included = [k for k in clean if clean[k]]
    summary["sensitivity"][name] = dict(
        clean_combinations=included, excluded_combinations=excluded,
        incomplete_combinations=[k for k in clean if k not in values],
        lost_from_complete_intersections=[k for k in excluded if k in values])
    for mode, sample in (("all", list(clean)), ("clean", included)):
        yield mode, summary[mode], sample, base._split([k for k in sample if k in values])


def _statistics(table, methods, keys, values):
    return dict(combinations=keys, files=len({k[:-1] for k in keys}),
                tickets=sum(len(table[k][methods[0]].waits) for k in keys),
                trips_by_method={m: sum(table[k][m].trips for k in keys) if keys else None for m in methods},
                metrics={m: base._distribution({k: values[k][m] for k in keys}) for m in base.METRICS})


def _checks(trips, wait, longer, excessive):
    safe = trips is not None and not longer and not excessive
    checks = dict(nonempty=trips is not None, no_extra_trips=trips is not None and trips >= 0,
                  shorter_file_mean=wait is not None and wait > 0, no_longer_max=not longer,
                  no_delay_over_4h=not excessive)
    return dict(checks=checks, passed=all(checks.values()), trip_passed=safe and trips > 0 and wait >= 0)


def _scope(table, methods, keys, values, changes):
    section = _statistics(table, methods, keys, values)
    metrics = section["metrics"]
    trips, waits = metrics["trips"], metrics["mean_wait_s"]
    longer = [k for k in keys if values[k]["longest_wait_s"] < 0]
    excessive = [k for k in keys if changes[k]["later_over_4h"]]
    totals = {field: sum(changes[k][field] for k in keys) for field in CHANGES if field != "max_postponement_s"}
    totals["max_postponement_s"] = max((changes[k]["max_postponement_s"] for k in keys), default=None)
    leave = {}
    for source, row in waits["by_file"].items():
        remaining = [k for k in keys if k[:-1] != source]
        saved, mean = trips["by_file"][source]["leave_out_total"], row["leave_out_file_mean"]
        result = _checks(saved, mean, any(k[:-1] != source for k in longer),
                         any(k[:-1] != source for k in excessive))
        leave[source] = dict(remaining_combinations=len(remaining), remaining_files=section["files"] - 1,
                             remaining_tickets=sum(len(table[k][methods[0]].waits) for k in remaining),
                             saved_trips=saved, mean_wait_saved_s=mean, **result["checks"],
                             passed=result["passed"], trip_passed=result["trip_passed"])
    section.update(
        ticket_changes=totals, longest_wait_increased=longer, delay_over_4h=excessive,
        ticket_weighted_mean_wait_saved_s=(
            Fraction(metrics["ticket_wait_s"]["total"], section["tickets"]) if keys else None),
        leave_out=leave, leave_out_failures=[s for s, r in leave.items() if not r["passed"]],
        trip_leave_out_failures=[s for s, r in leave.items() if not r["trip_passed"]],
        **_checks(trips["total"], waits["file_mean"], longer, excessive))
    return section


def _gate(service, scopes):
    checks = {"service": service["passed"], **{k: v["passed"] for k, v in scopes.items()}}
    passed = all(checks.values())
    robust = all(v["files"] >= 2 and not v["leave_out_failures"] for v in scopes.values())
    trip_passed = service["passed"] and all(v["trip_passed"] for v in scopes.values())
    trip_robust = all(v["files"] >= 2 and not v["trip_leave_out_failures"] for v in scopes.values())
    return dict(checks=checks, passed=passed, leave_out_passed=robust, robust_passed=passed and robust,
                trip_passed=trip_passed, trip_leave_out_passed=trip_robust,
                stable_trip_savings=trip_passed and trip_robust)


def _pair(groups, table, name, summary, exports):
    methods = name.split("_")
    cases, values, changes = _compare(groups, table, *methods, exports)
    clean = {k: row["clean"] for k, row in cases.items()}
    for mode, panel, sample, split in _samples(summary, name, clean, values):
        service = early._service({k: cases[k] for k in sample})
        panel["service"][name] = service
        scopes = {}
        for scope, keys in split.items():
            section = _scope(table, methods, keys, values, changes)
            scopes[scope] = section
            exports["leave_out"].extend(dict(mode=mode, comparison=name, scope=scope, public_file=f, **r)
                                        for f, r in section["leave_out"].items())
        panel["pairs"][name] = scopes
        panel["gates"][name] = _gate(service, scopes)


def _interaction(table, summary, exports):
    clean, values = {}, {}
    for key, scores in table.items():
        clean[key] = all(_clean(scores[m]) for m in FOUR)
        if not all(scores[m].full for m in FOUR):
            continue
        # 重取四方同批交集。直接相减两张配对总表可能混入不同货单。
        terms = zip(*(scores[m].metrics() for m in FOUR), strict=True)
        differences = [d + l - r - j for r, d, l, j in terms]
        values[key] = dict(zip(base.METRICS, differences, strict=True))
        exports["interactions"].append(dict(combination=key, clean=clean[key],
                                            **dict(zip(base.INTERACTION_METRICS, differences, strict=True))))
    for _, panel, _, split in _samples(summary, "four", clean, values):
        panel["interactions"]["four"] = {s: _statistics(table, FOUR, keys, values) for s, keys in split.items()}


def _export(folder, summary, exports):
    fields = {
        "combinations": ("combination", "method", "clean", "complete", "trips", "tickets", "ontime",
                         "late", "unsent", "used_boxes", "left_boxes", "unknown", "budget_fallback",
                         "mean_wait_s", "longest_wait_s"),
        "service": (*base.PAIR_COLUMNS, "tickets", "control_full", "candidate_full", "control_unsent",
                    "candidate_unsent", "lost", "restored"),
        "paired": (*base.PAIR_COLUMNS, "tickets", *base.SAVED_METRICS, *CHANGES),
        "tickets": (*base.PAIR_COLUMNS, "public_ticket", "control_sent", "candidate_sent",
                    "common_complete", "wait_saved_s", "slot_saved"),
        "interactions": ("combination", "clean", *base.INTERACTION_METRICS),
        "leave_out": ("mode", "comparison", "scope", "public_file", "remaining_combinations",
                      "remaining_files", "remaining_tickets", "saved_trips", "mean_wait_saved_s",
                      "nonempty", "no_extra_trips", "shorter_file_mean", "no_longer_max",
                      "no_delay_over_4h", "passed", "trip_passed"),
    }
    rendered = json.dumps(summary, default=float, ensure_ascii=False, indent=2, allow_nan=False)
    for name, columns in fields.items():
        base._write_csv(folder / f"effects_{name}.csv", columns, exports[name])
    (folder / "summary.json").write_text(rendered + "\n", encoding="utf-8")
    return json.loads(rendered)


def analyze(groups, folder: Path):
    """计分已对齐的公开票序。来源、箱号唯一性、动作与实发验装由回放方核验。"""
    folder = Path(folder)
    if not folder.is_dir() or any(folder.iterdir()):
        raise ValueError(f"计分输出须为已有空目录 {folder}")
    table = _validate(groups)
    summary = dict(
        evaluated_combinations=list(table), primary=list(PRIMARY), sensitivity={},
        positive_difference="差值为对照减候选。四方交互为 D + L − R − J，仅作描述。",
        clean_rule="仅剔除实际参比组出现未定或预算回退的组合，再核履约和共同完整交集。",
        scope_rule="all 为共同完整，A、B 分段，both 仅取两段都共同完整的货单。先在货单内平均，再对货单等权。",
        gate_rule="passed 要求履约无损、四范围非空、净车次不增、票均等待严格缩短、单批最长不增且没有单票推迟超过四小时。",
        leave_out_rule="每个范围按来源整份剔除后复算效果。robust_passed 同时要求通过原门槛与所有留一门槛。",
        trip_rule="stable_trip_savings 将净车次与等待要求改为严格节车和等待不增，仍须履约、保护与留一均通过。",
        timing_rule="later_one_slot 按班次序号差一计数。四小时门槛按逐票实际离场差判定，恰好四小时单列。",
        external_checks="面板覆盖、动作差异、装箱与真实发运约束另核。计分通过不能单独说明增量贡献。")
    exports = dict(combinations=list(_ledger(groups, table)), service=[], paired=[], tickets=[],
                   interactions=[], leave_out=[])
    for mode in ("all", "clean"):
        rows = [r for r in exports["combinations"] if mode == "all" or r["clean"]]
        summary[mode] = dict(service_by_method=_arm_totals(rows), service={}, pairs={}, gates={}, interactions={})
    for name in PRIMARY:
        _pair(groups, table, name, summary, exports)
    _interaction(table, summary, exports)
    return _export(folder, summary, exports)
