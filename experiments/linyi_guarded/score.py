"""八种发车策略的配对计分。共同完整批逐批核车次，逐票只导出匿名差值和状态。"""

import json
import re
from pathlib import Path

from experiments.linyi_early_dispatch import effects as early
from experiments.linyi_rolling_v1 import effects as base
from experiments.linyi_signal import score as signal


METHODS = ("R", "V", "D", "V1", "C1", "D1", "A1", "U1")
PRIMARY = ("R_V1", "R_C1", "R_D1", "R_A1", "R_U1", "V_V1", "D_D1", "V1_C1", "C1_A1", "A1_D1", "A1_U1")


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
            outcome = signal._validate_row(row, f"{key}/{arm}", registrations)
            size = len(outcome.waits), row["used_boxes"] + row["left_boxes"]
            if sizes.setdefault(key[:-1], size) != size:
                raise ValueError(f"{key}/{arm} 同源货单的票数或箱数不一致")
            remaining = key[:-1], frozenset(row["unsent"])
            if residuals.setdefault(remaining, row["left_boxes"]) != row["left_boxes"]:
                raise ValueError(f"{key}/{arm} 同源同余票的箱数不一致")
            table[key][arm] = outcome
    return table


def _arm_totals(rows):
    fields = ("complete", "tickets", "ontime", "late", "unsent", "used_boxes", "left_boxes",
              "unknown", "budget_fallback", "trips")
    totals = {}
    for arm in METHODS:
        selected = [r for r in rows if r["method"] == arm]
        totals[arm] = {"combinations": len(selected), **{k: sum(r[k] for r in selected) for k in fields}}
    return totals


def _pair(groups, table, name, summary, exports):
    methods = name.split("_")
    cases, values, changes = signal._compare(groups, table, *methods, exports)
    clean = {k: row["clean"] for k, row in cases.items()}
    for mode, panel, sample, split in signal._samples(summary, name, clean, values):
        service = early._service({k: cases[k] for k in sample})
        panel["service"][name] = service
        scopes = {}
        for scope, keys in split.items():
            section = signal._scope(table, methods, keys, values, changes)
            increased = [k for k in keys if values[k]["trips"] < 0]
            delayed = {k: changes[k]["later"] for k in keys}
            section.update(trips_increased=increased, any_ticket_delayed=[k for k in keys if delayed[k]],
                           delayed_ticket_counts=delayed)
            scopes[scope] = section
            for source, row in section["leave_out"].items():
                row["no_batch_extra_trips"] = row["nonempty"] and not any(k[:-1] != source for k in increased)
                exports["leave_out"].append(dict(mode=mode, comparison=name, scope=scope,
                                                 public_file=source, **row))
        panel["pairs"][name] = scopes
        gate = signal._gate(service, scopes)
        # 四个范围和所有去一子集都包含于当前模式的共同完整交集。
        safe = bool(split["all"]) and not scopes["all"]["trips_increased"]
        gate.update(no_batch_extra_trips=safe, stricter_passed=gate["robust_passed"] and safe)
        panel["gates"][name] = gate


def _export(folder, summary, exports):
    fields = {
        "combinations": ("combination", "method", "clean", "complete", "trips", "tickets", "ontime",
                         "late", "unsent", "used_boxes", "left_boxes", "unknown", "budget_fallback",
                         "mean_wait_s", "longest_wait_s"),
        "service": (*base.PAIR_COLUMNS, "tickets", "control_full", "candidate_full", "control_unsent",
                    "candidate_unsent", "lost", "restored"),
        "paired": (*base.PAIR_COLUMNS, "tickets", *base.SAVED_METRICS, *signal.CHANGES),
        "tickets": (*base.PAIR_COLUMNS, "public_ticket", "control_sent", "candidate_sent",
                    "common_complete", "wait_saved_s", "slot_saved"),
        "leave_out": ("mode", "comparison", "scope", "public_file", "remaining_combinations",
                      "remaining_files", "remaining_tickets", "saved_trips", "mean_wait_saved_s",
                      "nonempty", "no_extra_trips", "shorter_file_mean", "no_longer_max",
                      "no_delay_over_4h", "passed", "trip_passed", "no_batch_extra_trips"),
    }
    rendered = json.dumps(summary, default=float, ensure_ascii=False, indent=2, allow_nan=False)
    for name, columns in fields.items():
        base._write_csv(folder / f"effects_{name}.csv", columns, exports[name])
    (folder / "summary.json").write_text(rendered + "\n", encoding="utf-8")
    return json.loads(rendered)


def analyze(groups, folder: Path):
    """按已对齐的公开票序计分。来源、动作与装箱可行性由回放方另核。"""
    folder = Path(folder)
    if not folder.is_dir() or any(folder.iterdir()):
        raise ValueError(f"计分输出须为已有空目录 {folder}")
    table = _validate(groups)
    summary = dict(
        evaluated_combinations=list(table), primary=list(PRIMARY), sensitivity={},
        positive_difference="差值为对照减候选，正数表示减少。",
        clean_rule="仅剔除实际参比组出现未定或预算回退的组合，再核履约和共同完整交集。",
        scope_rule="all 为共同完整，A、B 分段，both 仅取两段都共同完整的货单。先在货单内平均，再对货单等权。",
        gate_rule="passed 要求履约无损、四范围非空、净车次不增、票均等待严格缩短、单批最长不增且没有单票推迟超过四小时。",
        leave_out_rule="每个范围按来源整份剔除后复算效果。robust_passed 同时要求通过原门槛与所有留一门槛。",
        stricter_rule="stricter_passed 要求 robust_passed 且任一共同完整批都不加车。其他批节车不能抵销加车。",
        trip_rule="stable_trip_savings 将净车次与等待要求改为严格节车和等待不增，仍须履约、保护与留一均通过。",
        timing_rule="逐票按实际离场差计推迟，恰好四小时单列。later_one_slot 按班次序号差一计数。",
        external_checks="面板覆盖、动作差异、装箱与真实发运约束另核。计分通过不能单独说明增量贡献。")
    exports = dict(combinations=list(signal._ledger(groups, table)), service=[], paired=[], tickets=[], leave_out=[])
    for mode in ("all", "clean"):
        rows = [r for r in exports["combinations"] if mode == "all" or r["clean"]]
        summary[mode] = dict(service_by_method=_arm_totals(rows), service={}, pairs={}, gates={})
    for name in PRIMARY:
        _pair(groups, table, name, summary, exports)
    return _export(folder, summary, exports)
